#!/usr/bin/env python3
"""document-evidence-engine: local PDF auditing with source-linked literal evidence."""
from __future__ import annotations
import argparse, io, logging, os, sqlite3, sys, time, json
from pathlib import Path
from collections import Counter
from html import escape
from pypdf import PdfReader, __version__ as pypdf_version
from core import *
from ocr_support import preflight,recognize,details_for
from history import Previous,compare_findings,file_changes,file_hash

logging.getLogger("pypdf").setLevel(logging.ERROR)
SCHEMA_SQL="""
PRAGMA user_version=3;
CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE documents(id INTEGER PRIMARY KEY,path TEXT UNIQUE NOT NULL,sha256 TEXT,size INTEGER,status TEXT NOT NULL,pages INTEGER,duplicate_of TEXT,reason TEXT);
CREATE TABLE pages(doc_id INTEGER NOT NULL,page INTEGER NOT NULL,status TEXT NOT NULL,text TEXT,sha256 TEXT,reason TEXT,method TEXT NOT NULL,ocr_meta TEXT,PRIMARY KEY(doc_id,page));
CREATE TABLE claims(id INTEGER PRIMARY KEY,doc_id INTEGER NOT NULL,page INTEGER NOT NULL,line INTEGER NOT NULL,record TEXT NOT NULL,field TEXT NOT NULL,unit TEXT NOT NULL,value TEXT NOT NULL,evidence TEXT NOT NULL);
CREATE INDEX idx_claim_record ON claims(record,field,unit,value);
"""
def read_rules(path):
    p=Path(path);require(p.is_file() and p.stat().st_size<=65536,"Rules missing or >64 KiB")
    data=p.read_bytes();return validate_rules(json.loads(data)),sha(data)
def safe_source(root:Path,rel:str)->Path:
    p=Path(rel);require(not p.is_absolute() and all(x not in ("..",".") for x in p.parts) and p.parts,"Unsafe relative path")
    actual=root
    for part in p.parts:
        actual=actual/part
        require(not actual.is_symlink(),"Symlink not followed")
    require(actual.resolve().is_relative_to(root) and actual.is_file(),"Source file unavailable")
    return actual
def scan(root):
    files=[];skipped=[]
    def onerror(e):raise OSError("Unable to scan source directory") from e
    for d,dirs,names in os.walk(root,followlinks=False,onerror=onerror):
        dirs.sort();names.sort()
        for name in list(dirs):
            p=Path(d)/name
            if p.is_symlink():dirs.remove(name);skipped.append(str(p.relative_to(root)))
        for name in names:
            p=Path(d)/name
            if p.suffix.lower()!=".pdf":continue
            rel=p.relative_to(root).as_posix()
            if p.is_symlink():skipped.append(rel);continue
            files.append(rel)
            require(len(files)<=LIMIT_FILES,f"More than {LIMIT_FILES} PDF files; split the corpus")
    return sorted(files),sorted(skipped)
def read_source(root,rel):
    p=safe_source(root,rel)
    # Cap read independently of pre-read stat; this is a trusted-local-file tool, not a malicious PDF sandbox.
    require(p.stat().st_size<=LIMIT_BYTES,"PDF exceeds 32 MiB limit")
    with p.open("rb") as f:data=f.read(LIMIT_BYTES+1)
    require(len(data)<=LIMIT_BYTES,"PDF exceeds 32 MiB limit")
    return data
def extracted(page):
    s=page.extract_text() or ""
    return s.encode("utf-8","replace").decode("utf-8")
def create_output(path,root=None):
    p=Path(path).resolve()
    if root is not None:require(not p.is_relative_to(root),"Output must be outside the source folder")
    p.mkdir(parents=False,exist_ok=False);return p
def dbopen(path):
    p=Path(path).resolve();require(p.is_file(),"Index not found")
    con=sqlite3.connect(p.as_uri()+"?mode=ro",uri=True);con.row_factory=sqlite3.Row
    require(con.execute("PRAGMA user_version").fetchone()[0] in (1,2,3),"Unsupported index")
    return con
def audit(root_path,rules_path,out_path,ocr_options=None,previous=None):
    root=Path(root_path).resolve();require(root.is_dir(),"Source folder not found")
    rules,rules_hash=read_rules(rules_path);files,skipped=scan(root);require(files or previous,"No PDF files found")
    out=create_output(out_path,root);start=time.monotonic()
    con=sqlite3.connect(out/"evidence.sqlite")
    con.executescript(SCHEMA_SQL)
    con.executemany("INSERT INTO meta VALUES(?,?)",[("schema","3"),("rules_sha256",rules_hash),("rules",json_dump(rules)),("engine",VERSION),("pypdf_version",pypdf_version),("ocr_options",json_dump(ocr_options))])
    docs=[];claims=[];notes=[];seen={};total_pages=0;total_chars=0;ocr_attempts=0;ocr_pages=0;reused_docs=0;reused_pages=0;reextracted_docs=0
    if ocr_options:(out/'ocr-pages').mkdir()
    for i,rel in enumerate(files,1):
        d={"id":i,"path":rel,"sha256":None,"size":None,"status":"unreadable","pages":None,"duplicate_of":None,"reason":None,"extraction":"not_attempted","cache_reason":None}
        try:
            data=read_source(root,rel);d["sha256"]=sha(data);d["size"]=len(data)
            if d["sha256"] in seen:
                d["status"]="duplicate";d["duplicate_of"]=seen[d["sha256"]];d["reason"]="Exact byte duplicate; does not count as independent evidence"
            else:
                seen[d["sha256"]]=rel
                cached,reason=previous.cached_pages(d["sha256"],d["size"]) if previous else (None,"Full audit")
                d["cache_reason"]=reason
                if cached is not None:
                    n=len(cached);pages=cached;d["extraction"]="reused_text"
                else:
                    d["extraction"]="extracted";reextracted_docs+=1
                    reader=PdfReader(io.BytesIO(data),strict=False)
                    require(not reader.is_encrypted,"Encrypted PDF not opened")
                    n=len(reader.pages);pages=reader.pages
                d["pages"]=n
                require(n>0,"PDF has no pages");require(n<=LIMIT_FILE_PAGES,"PDF exceeds 250 pages")
                require(total_pages+n<=LIMIT_PAGES,"Corpus page budget exceeded")
                total_pages+=n;good=0
                for page_index,page in enumerate(pages,1):
                    row={"status":"unreadable","text":None,"sha256":None,"reason":None,"method":"text","ocr_meta":None}
                    try:
                        try:text=page if cached is not None else extracted(page)
                        except Exception:
                            if not ocr_options:raise
                            text=""
                        method="text";ocr=None;png=None
                        if not text.strip() and ocr_options:
                            require(ocr_attempts<ocr_options["max_pages"],"OCR page budget exhausted")
                            ocr_attempts+=1
                            text,ocr,png=recognize(data,page_index,ocr_options)
                            ocr["image"]=f"ocr-pages/d{i:03d}-p{page_index:04d}.png";method="ocr"
                        require(text.strip(),"No extracted text (blank, scanned, or unreadable text layer)")
                        require(len(text)<=LIMIT_PAGE_CHARS,"Page exceeds extracted text limit")
                        require(total_chars+len(text)<=LIMIT_TOTAL_CHARS,"Corpus text budget exceeded")
                        meta={"path":rel,"file_sha256":d["sha256"],"page":page_index,"page_sha256":sha(text.encode()),"method":method}
                        page_claims,q=extract_ocr_claims(text,rules,meta,ocr) if ocr else extract_claims(text,rules,meta)
                        require(len(claims)+len(page_claims)<=LIMIT_CLAIMS,"Corpus claim budget exceeded")
                        if ocr:
                            (out/ocr["image"]).write_bytes(png);ocr_pages+=1
                        total_chars+=len(text);claims.extend(page_claims);notes.extend(q);good+=1
                        if cached is not None:reused_pages+=1
                        row={"status":"indexed","text":text,"sha256":meta["page_sha256"],"reason":None,"method":method,"ocr_meta":json_dump(ocr) if ocr else None}
                        con.executemany("INSERT INTO claims(doc_id,page,line,record,field,unit,value,evidence) VALUES(?,?,?,?,?,?,?,?)",[(i,page_index,c["line"],c["record"],c["field"],c["unit"],c["value"],json_dump(c)) for c in page_claims])
                    except Exception as e:row["reason"]=str(e)[:240]
                    con.execute("INSERT INTO pages VALUES(?,?,?,?,?,?,?,?)",(i,page_index,row["status"],row["text"],row["sha256"],row["reason"],row["method"],row["ocr_meta"]))
                d["status"]="indexed" if good==n else "partial" if good else "unreadable"
                if cached is not None and good:reused_docs+=1
                if good<n:d["reason"]=f"{n-good} page(s) had no usable text or exceeded limits"
        except Exception as e:d["reason"]=str(e)[:240]
        docs.append(d);con.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,?,?)",tuple(d[k] for k in ("id","path","sha256","size","status","pages","duplicate_of","reason")))
    con.commit()
    coverage=[{"path":r[0],"page":r[1],"status":r[2],"reason":r[3]} for r in con.execute("SELECT d.path,p.page,p.status,p.reason FROM pages p JOIN documents d ON d.id=p.doc_id WHERE p.status!='indexed' ORDER BY d.path,p.page")]
    indexed_pages=con.execute("SELECT COUNT(*) FROM pages WHERE status='indexed'").fetchone()[0];con.close()
    groups=findings(claims)
    summary={"pdf_files":len(docs),"unique_hashed_files":len(seen),"indexed_files":sum(d["status"] in ("indexed","partial") for d in docs),"duplicate_files":sum(d["status"]=="duplicate" for d in docs),"unreadable_or_partial_files":sum(d["status"] in ("unreadable","partial") for d in docs),"indexed_pages":indexed_pages,"known_pages":sum(d["pages"] or 0 for d in docs if d["status"]!="duplicate"),"unindexed_known_pages":sum(d["pages"] or 0 for d in docs if d["status"]!="duplicate")-indexed_pages,"claims":len(claims),"cross_document_differences":sum(x["kind"]=="cross_document_difference" for x in groups),"within_document_differences":sum(x["kind"]=="within_document_difference" for x in groups),"incomparable_units":sum(x["kind"]=="incomparable_units" for x in groups),"review_notes":len(notes),"skipped_symlinks":len(skipped),"ocr_pages":ocr_pages,"ocr_attempted":ocr_attempts,"ocr_claims":sum(c.get("method")=="ocr" for c in claims),"ocr_review_differences":sum(x["kind"]=="ocr_review_difference" for x in groups),"ocr_incomparable_units":sum(x["kind"]=="ocr_incomparable_units" for x in groups),"reused_documents":reused_docs,"reused_pages":reused_pages,"extraction_attempted_documents":reextracted_docs}
    report={"schema":3,"ocr_options":ocr_options,"engine":VERSION,"rules_sha256":rules_hash,"rules":rules,"summary":summary,"documents":docs,"unindexed_pages":coverage,"skipped_symlinks":skipped,"findings":groups,"review_notes":notes,"elapsed_seconds":round(time.monotonic()-start,3)}
    if previous:
        changes=compare_findings(previous.groups,groups,claims)
        inventory=file_changes(previous.docs,docs)
        count=Counter(c["status"] for c in changes);fc=Counter(x["status"] for x in inventory)
        delta={"schema":1,"previous_index_sha256":previous.sha256,"previous_report_sha256":previous.report_sha256,"current_index_sha256":file_hash(out/"evidence.sqlite"),"rules_sha256":rules_hash,"previous_coverage":previous.previous_coverage,"current_coverage":summary,"cache_eligible":previous.cache_eligible,"finding_counts":dict(count),"file_counts":dict(fc),"changes":changes,"files":inventory}
        report["history"]={k:delta[k] for k in ("previous_index_sha256","previous_report_sha256","current_index_sha256","cache_eligible","finding_counts","file_counts")}
        (out/"changes.json").write_text(json_dump(delta),encoding="utf-8");(out/"changes.html").write_text(render_changes(delta),encoding="utf-8")
    (out/"report.json").write_text(json_dump(report),encoding="utf-8");(out/"report.html").write_text(render_audit(report),encoding="utf-8")
    print(json_dump(summary));print("Report:",out/"report.html")
    return report
def search(index,terms,limit,out_path):
    require(1<=len(terms)<=8 and all(1<=len(folded(x))<=100 for x in terms),"Provide 1–8 nonempty terms, max 100 chars")
    require(1<=limit<=1000,"Limit must be 1–1000")
    con=dbopen(index);hits=[];total=0
    try:
        rows=con.execute("SELECT d.path,d.sha256 AS file_sha256,p.* FROM pages p JOIN documents d ON d.id=p.doc_id WHERE p.status='indexed' ORDER BY d.path,p.page")
        for r in rows:
            for line,raw in search_lines(r["text"],terms):
                total+=1
                if len(hits)<limit:
                    method=r["method"] if "method" in r.keys() else "text"
                    hit={"path":r["path"],"file_sha256":r["file_sha256"],"page":r["page"],"page_sha256":r["sha256"],"line":line,"excerpt":raw,"method":method}
                    if method=="ocr":hit["ocr"]=details_for(json.loads(r["ocr_meta"]),line)
                    hits.append(hit)
    finally:con.close()
    report={"terms":terms,"total_matches":total,"returned":len(hits),"truncated":total>len(hits),"hits":hits}
    out=create_output(out_path)
    for hit in hits:
        if hit.get("method")!="ocr":continue
        o=hit["ocr"]
        try:
            require(re.fullmatch(r"ocr-pages/d[0-9]{3}-p[0-9]{4}\.png",o["image"]),"Invalid OCR image path")
            src=safe_source(Path(index).resolve().parent,o["image"])
            require(src.stat().st_size<=22*1024*1024,"OCR image too large")
            png=src.read_bytes();require(sha(png)==o["image_sha256"],"OCR image hash differs")
            target=out/o["image"];target.parent.mkdir(exist_ok=True)
            if not target.exists():target.write_bytes(png)
        except Exception as e:o["image_unavailable"]=str(e)[:180]
    (out/"search.json").write_text(json_dump(report),encoding="utf-8");(out/"search.html").write_text(render_search(report),encoding="utf-8")
    print(f"{total} matching lines, {len(hits)} returned: {out/'search.html'}");return report
def verify(index,root_path):
    root=Path(root_path).resolve();require(root.is_dir(),"Source folder missing")
    con=dbopen(index);results=[]
    try:
        for d in con.execute("SELECT * FROM documents ORDER BY path"):
            status="unchanged";reason=None;pages_checked=0;claims_checked=0;ocr_checked=0
            try:
                require(d["sha256"] is not None,"Original file hash unavailable")
                data=read_source(root,d["path"]);require(sha(data)==d["sha256"],"Source SHA256 changed")
                expected=list(con.execute("SELECT * FROM pages WHERE doc_id=? AND status='indexed' ORDER BY page",(d["id"],)))
                if expected:
                    reader=PdfReader(io.BytesIO(data),strict=False)
                    for p in expected:
                        method=p["method"] if "method" in p.keys() else "text"
                        if method=="ocr":
                            ocr=json.loads(p["ocr_meta"])
                            options=preflight(ocr["languages"],ocr["confidence_min"],1)
                            require(options["tesseract_version"]==ocr["tesseract_version"],"OCR tool version differs; re-audit or use original version")
                            require(ocr["image"]==f"ocr-pages/d{d['id']:03d}-p{p['page']:04d}.png","OCR image path mismatch")
                            im=safe_source(Path(index).resolve().parent,ocr["image"])
                            require(im.stat().st_size<=22*1024*1024 and sha(im.read_bytes())==ocr["image_sha256"],"Saved OCR page image hash differs")
                            s,new,png=recognize(data,p["page"],options);new["image"]=ocr["image"]
                            require(new==ocr,"OCR re-extraction or rendered image differs")
                            ocr_checked+=1
                        else:s=extracted(reader.pages[p["page"]-1])
                        require(sha(s.encode())==p["sha256"] and s==p["text"],f"Extracted page {p['page']} differs")
                        pages_checked+=1;lines=s.splitlines()
                        for claim in con.execute("SELECT evidence FROM claims WHERE doc_id=? AND page=?",(d["id"],p["page"])):
                            c=json.loads(claim["evidence"]);a=c["anchor"]
                            require(c["path"]==d["path"] and c["file_sha256"]==d["sha256"] and c["page"]==p["page"] and c["page_sha256"]==p["sha256"],"Evidence identity mismatch")
                            require(1<=c["line"]<=len(lines) and lines[c["line"]-1]==c["excerpt"],"Evidence line mismatch")
                            require(1<=a["line"]<=len(lines) and lines[a["line"]-1]==a["excerpt"],"Anchor line mismatch")
                            require(c.get("method","text")==method,"Evidence method mismatch")
                            if method=="ocr":require(c["ocr"]==details_for(ocr,c["line"]) and a["ocr"]==details_for(ocr,a["line"]),"OCR evidence position/confidence mismatch")
                            claims_checked+=1
            except Exception as e:status="unverified";reason=str(e)[:240]
            results.append({"path":d["path"],"status":status,"reason":reason,"pages_checked":pages_checked,"claims_checked":claims_checked,"ocr_pages_checked":ocr_checked})
    finally:con.close()
    # A new PDF was not in the index; distinguish from source integrity.
    current,links=scan(root);known={r["path"] for r in results};added=sorted(set(current)-known)
    result={"unchanged_files":sum(r["status"]=="unchanged" for r in results),"unverified_files":sum(r["status"]=="unverified" for r in results),"indexed_pages_rechecked":sum(r["pages_checked"] for r in results),"claim_lines_rechecked":sum(r["claims_checked"] for r in results),"ocr_pages_rechecked":sum(r["ocr_pages_checked"] for r in results),"new_pdf_files":added,"skipped_symlinks":links,"files":results}
    print(json_dump(result));return result

def h(x):return escape(str(x if x is not None else ""),quote=True)
CSS="""
*{box-sizing:border-box}body{margin:0;background:#edf1f4;color:#162e37;font:15px/1.55 system-ui,sans-serif}main{max-width:1280px;padding:26px;margin:auto}.hero{background:#123e46;color:white;padding:28px;border-radius:16px}.hero h1{margin:0;font-size:32px}.hero p{color:#d8e9e9;margin:7px 0}.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:16px 0}.stat{background:white;border:1px solid #d5e1e3;border-radius:11px;padding:14px}.stat b{display:block;font-size:28px;color:#175b54}.alert{background:#fff0d3;border:1px solid #eed49b;padding:12px;border-radius:10px}.toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:12px 0}input{border:1px solid #b9c9cc;border-radius:8px;font:inherit;padding:10px;flex:1;min-width:160px}h2{margin:18px 0 10px}article,details.block{padding:16px;background:white;border:1px solid #d3dfe1;border-radius:12px;margin:10px 0;overflow-wrap:anywhere}article h3{margin:0;color:#1c4651}article .tag{font-size:12px;font-weight:700;color:#9a2946;background:#ffe6ed;padding:4px 9px;border-radius:99px;display:inline-block;margin:5px 0}.values{display:flex;gap:7px;flex-wrap:wrap;margin:8px 0}.value{padding:4px 10px;border-radius:8px;background:#e2f0ef;font-weight:600}.evidence{border-left:4px solid #72a09d;background:#f3f7f8;padding:10px;margin:8px 0;border-radius:5px}.evidence q{display:block;font-size:15px;white-space:pre-wrap;color:#152f37}.meta{font-size:12px;color:#576f76}code{overflow-wrap:anywhere;word-break:break-word}.hash{font-size:11px;color:#62777b}.line{font-weight:600}.doc{padding:8px;border-bottom:1px solid #dde6e8}.scan{position:relative;width:min(100%,620px);border:1px solid #c7d8d8;background:white;margin:8px 0}.scan img{display:block;width:100%;height:auto}.scan .box{position:absolute;border:2px solid #dd394a;background:#e64b451a;pointer-events:none}.scan .anchorbox{border-color:#1e7c71;background:#37a49515}.ocrbadge{color:#875811;font-weight:bold}.notes{padding:8px;background:#fff7e7;margin:6px 0}.muted{color:#678187}summary{cursor:pointer;font-weight:650}.hidden{display:none!important}footer{color:#5f747b;text-align:center;margin:20px 0}@media(max-width:650px){main{padding:12px}.hero{padding:18px}.hero h1{font-size:24px}.stats{grid-template-columns:repeat(2,minmax(0,1fr))}.stat{padding:10px}.stat b{font-size:22px}}
"""
def html_page(title,body):
    script="""document.querySelector('#filter')?.addEventListener('input',e=>{let q=e.target.value.normalize('NFKC').toLowerCase().trim();let n=0;for(let a of document.querySelectorAll('article.filterable')){let show=!q||a.textContent.normalize('NFKC').toLowerCase().includes(q);a.classList.toggle('hidden',!show);if(show)n++}let c=document.querySelector('#visible');if(c)c.textContent=n+' 条分组显示';});"""
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src \'self\' file:; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'"><title>'+h(title)+'</title><style>'+CSS+'</style><main>'+body+'<footer>本地生成 · 不联网 · 请审查报告与证据后再分享</footer></main><script>'+script+'</script></html>'
def scan_visual(o,anchor=None):
    if not o:return ""
    desc=f'OCR 最低词置信度 {o["confidence"]:.2f} / 100（不是正确概率） · 渲染图像区域 {o["bbox"]}'
    html='<div class="meta ocrbadge">'+h(desc)+'</div>'
    if o.get("image_unavailable"):return html+'<p>扫描图像不可用：'+h(o["image_unavailable"])+'</p>'
    if not re.fullmatch(r"ocr-pages/d[0-9]{3}-p[0-9]{4}\.png",o["image"]):return html
    x,y,w,hp=o["bbox"];iw=o["width"];ih=o["height"]
    if not(0<=x<iw and 0<=y<ih and 0<w<=iw-x and 0<hp<=ih-y):return html
    style=f"left:{100*x/iw:.4f}%;top:{100*y/ih:.4f}%;width:{100*w/iw:.4f}%;height:{100*hp/ih:.4f}%"
    anchor_box=""
    if anchor and anchor.get("image")==o["image"]:
        ax,ay,aw,ah=anchor["bbox"]
        if 0<=ax<iw and 0<=ay<ih and 0<aw<=iw-ax and 0<ah<=ih-ay:
            ast=f"left:{100*ax/iw:.4f}%;top:{100*ay/ih:.4f}%;width:{100*aw/iw:.4f}%;height:{100*ah/ih:.4f}%"
            anchor_box='<div class="box anchorbox" style="'+ast+'"></div>'
    return html+'<details class="ocr-page"><summary>查看扫描区域（红：字段，绿：编号锚点）</summary><div class="scan"><img loading="lazy" src="'+h(o["image"])+'" alt="原扫描页渲染">'+anchor_box+'<div class="box" style="'+style+'"></div></div><div class="hash">页图 SHA256：<code>'+h(o["image_sha256"])+'</code>；完整扫描页可能含私密内容。</div></details>' 
def cite(c,anchor=False):
    a=c.get("anchor") if anchor else None
    method=c.get("method","text")
    label="OCR 识别行（待人工复核）" if method=="ocr" else "抽取文本行"
    return '<div class="evidence"><div class="line">'+h(c["path"])+f' · PDF 第 {c["page"]} 页 · '+label+f' {c["line"]}</div><q>'+h(c["excerpt"])+'</q>'+('<div class="meta">记录锚点 · 第 '+h(a["line"])+' 行：'+h(a["excerpt"])+(f' · OCR 置信度 {a["ocr"]["confidence"]}' if a.get("ocr") else '')+'</div>' if a else '')+(scan_visual(c.get("ocr"),a.get("ocr") if a else None) if method=="ocr" else '')+'<details class="hash"><summary>来源与页文本 SHA256</summary>文件：<code>'+h(c["file_sha256"])+'</code><br>页：<code>'+h(c["page_sha256"])+'</code></details></div>'
def render_audit(r):
    s=r["summary"];body='<div class="hero"><small>DOCUMENT EVIDENCE ENGINE · LOCAL FIRST</small><h1>文档证据引擎</h1><p>批量 PDF · 可追溯字段差异 · 原文定位与覆盖率</p></div>'
    cards=[("PDF 文件",s["pdf_files"]),("可索引页",s["indexed_pages"]),("可核查字段记录",s["claims"]),("跨文档字段差异",s["cross_document_differences"])]
    body+='<div class="stats">'+''.join('<div class="stat"><b>'+h(v)+'</b>'+h(k)+'</div>' for k,v in cards)+'</div>'
    body+='<div class="alert"><b>证据边界：</b>以下差异是同记录编号、同字段、同单位的不同字面主张，不是法律或事实结论；可能来自不同版本。'+f' 仅索引 {s["indexed_pages"]}/{s["known_pages"]} 个已知页；{s["unreadable_or_partial_files"]} 个文件未读全，{s["duplicate_files"]} 个重复文件未算独立证据。未知页数的文件不计分母。'+'</div>'
    if r.get("history"):body+=f'<div class="alert"><b>增量审核</b> · 复用 {s["reused_documents"]} 份文件 / {s["reused_pages"]} 页 · <a href="changes.html">查看前后差异生命周期</a></div>'
    body+=f'<p class="alert">OCR 识别页 {s.get("ocr_pages",0)} · OCR 候选差异 {s.get("ocr_review_differences",0)} · OCR 仅用于候选提示，不能视为实际原文。完整扫描页图像可能包含敏感信息。</p>'
    body+='<h2>差异与待审阅分组</h2><div class="toolbar"><label for="filter">筛选分组</label><input id="filter" placeholder="记录编号 / 字段 / 文件名"><span id="visible">'+str(len(r["findings"]))+' 条分组显示</span></div>'
    kinds={"cross_document_difference":"跨文档字面差异","within_document_difference":"单文件内部差异","incomparable_units":"单位不同 · 不可直接比较","ocr_review_difference":"OCR 候选差异 · 必须复核","ocr_incomparable_units":"OCR 不同单位 · 必须复核"}
    for g in r["findings"]:
        body+='<article class="filterable"><span class="tag">'+h(kinds[g["kind"]])+'</span><h3>'+h(g["record"])+' / '+h(g["field"])+'</h3><div class="meta">'+h(g["documents"])+' 个不同内容来源 · '+h(g["unit"] or "单位不一致")+'</div><div class="values">'+''.join('<span class="value">'+h(v)+'</span>' for v in g["values"])+'</div>'
        body+='<details open><summary>原文证据 · '+str(len(g["evidence"]))+' 条</summary>'+''.join(cite(c,True) for c in g["evidence"])+'</details></article>'
    if not r["findings"]:body+='<p>当前规则未发现差异；不代表文档没有冲突。</p>'
    body+='<details class="block"><summary>解析疑点 / 未归属字段 · '+str(len(r["review_notes"]))+' 条</summary>'
    for n in r["review_notes"]:body+='<div class="notes">'+h(n["path"])+f' · 页 {n["page"]} · 行 {n["line"]}<br>'+h(n["excerpt"])+(' …（疑点摘要已截断）' if n.get('excerpt_truncated') else '')+'<br><b>'+h(n["reason"])+'</b>'+(scan_visual(n.get('ocr'),n.get('anchor',{}).get('ocr')) if n.get('ocr') else '')+'</div>'
    body+='</details><details class="block"><summary>未索引页、重复文件和文件完整性 · '+str(len(r["documents"]))+' 份 PDF</summary>'
    for d in r["documents"]:body+='<div class="doc"><b>'+h(d["path"])+'</b> · '+h(d["status"])+' · '+h(d["pages"])+' 页 '+h(d["reason"])+' '+h(d["duplicate_of"])+'<br><code class="hash">'+h(d["sha256"])+'</code></div>'
    for p in r["unindexed_pages"]:body+='<div class="notes">'+h(p["path"])+f' · 页 {p["page"]} · '+h(p["reason"])+'</div>'
    for p in r["skipped_symlinks"]:body+='<div class="notes">跳过符号链接：'+h(p)+'</div>'
    body+='</details><p class="meta">规则 SHA256：<code>'+h(r["rules_sha256"])+'</code> · 提取文本顺序可能不同于视觉排版；核对原 PDF 物理页（从 1 起）。</p>'
    return html_page("文档证据引擎 · 审核报告",body)
def historical_cite(c):
    # Historical OCR image paths refer to previous output, never the current folder.
    c=dict(c)
    if c.get("ocr"):c["ocr"]={**c["ocr"],"image_unavailable":"历史扫描页图保留于上一轮报告，请从旧档查看"}
    return cite(c,True)
def render_changes(r):
    c=r["finding_counts"];s=r["current_coverage"];p=r["previous_coverage"];f=r["file_counts"]
    labels={"new":"新检出","values_changed":"值集合变化","evidence_changed":"证据来源变化","not_seen":"本轮未再检出（不等于解决）","persistent":"仍存在"}
    body='<div class="hero"><small>DOCUMENT EVIDENCE ENGINE · SNAPSHOT DIFF</small><h1>证据变化追踪</h1><p>对照历史审核 · 新增、变化、未再检出与仍存在</p></div>'
    cards=[("新检出",c.get("new",0)),("值 / 证据变化",c.get("values_changed",0)+c.get("evidence_changed",0)),("未再检出",c.get("not_seen",0)),("复用文本页",s["reused_pages"])]
    body+='<div class="stats">'+''.join('<div class="stat"><b>'+h(v)+'</b>'+h(k)+'</div>' for k,v in cards)+'</div>'
    body+=f'<div class="alert"><b>不能把消失的发现直接判为已解决。</b> 文件可能被移除、变为不可读、或编号/字段发生变化。上轮 {p["indexed_pages"]}/{p["known_pages"]} 可索引页，本轮 {s["indexed_pages"]}/{s["known_pages"]}；本轮 {s["unreadable_or_partial_files"]} 份文件未读全。OCR 重识别，不复用旧 OCR 数据。</div>'
    body+=f'<p class="meta">文件新增 {f.get("added",0)} · 移除 {f.get("removed",0)} · 字节修改 {f.get("modified",0)} · 原字节相同 {f.get("same_bytes",0)} · 未验证 {f.get("unverified",0)}。<br>前一轮索引 SHA256：<code>{h(r["previous_index_sha256"])}</code></p><p><a href="report.html">返回本轮完整报告</a></p>'
    body+='<div class="toolbar"><label for="filter">筛选变化</label><input id="filter" placeholder="编号、字段、类型或文件名"><span id="visible">'+str(len(r["changes"]))+' 条分组显示</span></div>'
    for x in r["changes"]:
        a=x["before"];b=x["after"]
        title=x["record"]+" / "+x["field"]
        oldvals=" / ".join(a["values"]) if a else "（未检出）";newvals=" / ".join(b["values"]) if b else "（未再检出）"
        body+='<article class="filterable"><span class="tag">'+h(labels[x["status"]])+'</span><h3>'+h(title)+'</h3><div class="meta">'+h(x["kind"])+' · '+h(x["unit"] or "不可比单位")+'</div><div class="values"><span class="value">上轮 '+h(oldvals)+'</span><span>→</span><span class="value">本轮 '+h(newvals)+'</span></div>'
        body+='<details'+(' open' if x["status"]!="persistent" else '')+'><summary>前后证据</summary><h4>上一轮</h4>'+(''.join(historical_cite(e) for e in a["evidence"]) if a else '<p>上一轮无该分组。</p>')+'<h4>本轮</h4>'+(''.join(cite(e,True) for e in b["evidence"]) if b else '<p>未再检出该分组。以下是本轮同记录、同字段仍索引到的主张，不代表已解决。</p>'+''.join(cite(e,True) for e in x["current_field_evidence"]))+'</details></article>'
    body+='<details class="block"><summary>文件级变化与相同字节路径提示</summary>'
    for x in r["files"]:
        if x["status"]=="same_bytes" and x["before_coverage"]==x["after_coverage"]:continue
        body+='<div class="doc"><b>'+h(x["path"])+'</b> · '+h(x["status"])+' · '+h(x["before_coverage"])+' → '+h(x["after_coverage"])+('<br>相同字节的其他轮次路径（仅提示，不证明重命名）：'+h(" / ".join(x["same_byte_other_paths"])) if x["same_byte_other_paths"] else '')+'</div>'
    body+='</details>'
    return html_page("文档证据引擎 · 变化追踪",body)
def render_search(r):
    body='<div class="hero"><h1>原文证据搜索</h1><p>同抽取文本行 AND 匹配 · '+h(" / ".join(r["terms"]))+'</p></div><div class="alert">匹配 '+str(r["total_matches"])+' 行，返回 '+str(r["returned"])+' 行。'+(' 结果受 limit 限制。' if r["truncated"] else '')+' 核对原 PDF 物理页。</div>'
    for c in r["hits"]:body+='<article>'+cite(c)+'</article>'
    return html_page("文档证据引擎 · 搜索",body)
def main(argv=None):
    p=argparse.ArgumentParser(description="Document Evidence Engine v"+VERSION+" · Local PDF evidence, no network")
    sub=p.add_subparsers(dest="cmd",required=True)
    a=sub.add_parser("audit");a.add_argument("--input",required=True);a.add_argument("--rules",required=True);a.add_argument("--out",required=True);a.add_argument("--ocr",action="store_true",help="Opt-in local OCR on pages without extractable text");a.add_argument("--ocr-langs",default="eng");a.add_argument("--ocr-confidence",type=int,default=85);a.add_argument("--ocr-max-pages",type=int,default=30)
    u=sub.add_parser("update");u.add_argument("--input",required=True);u.add_argument("--rules",required=True);u.add_argument("--previous",required=True);u.add_argument("--out",required=True)
    rev=sub.add_parser("review");rev.add_argument("--audit",required=True);rev.add_argument("--out",required=True);rev.add_argument("--prior-ledger");rev.add_argument("--decisions")
    s=sub.add_parser("search");s.add_argument("--index",required=True);s.add_argument("--term",action="append",required=True);s.add_argument("--limit",type=int,default=100);s.add_argument("--out",required=True)
    v=sub.add_parser("verify");v.add_argument("--index",required=True);v.add_argument("--input",required=True)
    x=p.parse_args(argv)
    try:
        if x.cmd=="audit":
            options=preflight(x.ocr_langs,x.ocr_confidence,x.ocr_max_pages) if x.ocr else None
            audit(x.input,x.rules,x.out,options);return 0
        if x.cmd=="update":
            _,rh=read_rules(x.rules);prev=Previous(x.previous,rh,pypdf_version)
            try:
                output=Path(x.out).resolve()
                require(not output.is_relative_to(prev.folder),"New output must be outside previous audit folder")
                opts=None
                if prev.ocr_options:
                    o=prev.ocr_options;opts=preflight(o["languages"],o["confidence_min"],o["max_pages"])
                    require(opts["tesseract_version"]==o["tesseract_version"],"OCR engine version changed; start a full audit instead")
                audit(x.input,x.rules,x.out,opts,prev)
            finally:prev.close()
            return 0
        if x.cmd=="review":
            from review import review
            review(x.audit,x.out,x.prior_ledger,x.decisions);return 0
        if x.cmd=="search":search(x.index,x.term,x.limit,x.out);return 0
        if x.cmd=="verify":
            r=verify(x.index,x.input);return 2 if r["unverified_files"] or r["new_pdf_files"] else 0
    except Exception as e:print("ERROR:",str(e),file=sys.stderr);return 2
if __name__=="__main__":raise SystemExit(main())
