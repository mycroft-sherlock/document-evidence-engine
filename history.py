"""Read-only previous-snapshot cache and conservative change tracking."""
from __future__ import annotations
import hashlib,json,sqlite3
from pathlib import Path
from collections import Counter,defaultdict
from core import VERSION,sha,require,findings,LIMIT_FILE_PAGES,LIMIT_PAGE_CHARS,LIMIT_TOTAL_CHARS

def file_hash(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
    return h.hexdigest()

def fingerprint(c):
    a=c.get("anchor",{});o=c.get("ocr") or {};ao=a.get("ocr") or {}
    # Storage path of an OCR image changes when document IDs change; content
    # identity, recognition, coordinates, and source path are the evidence.
    return json.dumps([c["path"],c["file_sha256"],c["page"],c["page_sha256"],c["line"],c["excerpt"],c.get("method","text"),c["unit"],c["value"],a.get("line"),a.get("excerpt"),o.get("confidence"),o.get("bbox"),o.get("image_sha256"),ao.get("confidence"),ao.get("bbox")],ensure_ascii=False,separators=(",",":"))
def group_key(g):return (g["kind"],g["record"],g["field"],g["unit"] or "")
def compare_findings(old,new,current_claims):
    before={group_key(g):g for g in old};after={group_key(g):g for g in new}
    related=defaultdict(list)
    for c in current_claims:related[(c["record"],c["field"])].append(c)
    out=[]
    for k in sorted(set(before)|set(after)):
        a,b=before.get(k),after.get(k)
        if a is None:status="new"
        elif b is None:status="not_seen"
        elif set(a["values"])!=set(b["values"]):status="values_changed"
        elif Counter(map(fingerprint,a["evidence"]))!=Counter(map(fingerprint,b["evidence"])):status="evidence_changed"
        else:status="persistent"
        out.append({"status":status,"kind":k[0],"record":k[1],"field":k[2],"unit":k[3] or None,"before":a,"after":b,"current_field_evidence":related[(k[1],k[2])] if status=="not_seen" else []})
    order={"new":0,"values_changed":1,"evidence_changed":2,"not_seen":3,"persistent":4}
    return sorted(out,key=lambda x:(order[x["status"]],x["record"],x["field"],x["kind"],x["unit"] or ""))
def file_changes(old,new):
    before={x["path"]:x for x in old};after={x["path"]:x for x in new}
    old_hash=defaultdict(list);new_hash=defaultdict(list)
    for x in old:
        if x.get("sha256"):old_hash[x["sha256"]].append(x["path"])
    for x in new:
        if x.get("sha256"):new_hash[x["sha256"]].append(x["path"])
    out=[]
    for path in sorted(set(before)|set(after)):
        a,b=before.get(path),after.get(path)
        if a is None:status="added"
        elif b is None:status="removed"
        elif not a.get("sha256") or not b.get("sha256"):status="unverified"
        elif a["sha256"]!=b["sha256"]:status="modified"
        else:status="same_bytes"
        other=[]
        if status=="added" and b.get("sha256"):other=old_hash[b["sha256"]]
        elif status=="removed" and a.get("sha256"):other=new_hash[a["sha256"]]
        out.append({"path":path,"status":status,"before_sha256":a.get("sha256") if a else None,"after_sha256":b.get("sha256") if b else None,"before_coverage":a.get("status") if a else None,"after_coverage":b.get("status") if b else None,"same_byte_other_paths":other})
    return out

class Previous:
    """Prior generated audit bundle. Never write its manifest or SQLite file."""
    def __init__(self,folder,rules_hash,pypdf_version):
        self.folder=Path(folder).resolve();self.path=self.folder/"evidence.sqlite";rp=self.folder/"report.json"
        require(self.path.is_file() and rp.is_file(),"Previous audit must contain evidence.sqlite and report.json")
        self.sha256=file_hash(self.path);self.report_sha256=file_hash(rp)
        # Avoid loading arbitrarily large previous reports; input is a trusted generated index.
        require(rp.stat().st_size<=200*1024*1024,"Previous report exceeds limit")
        prior=json.loads(rp.read_text(encoding="utf-8"))
        self.con=sqlite3.connect(self.path.as_uri()+"?mode=ro",uri=True);self.con.row_factory=sqlite3.Row
        try:
            schema=self.con.execute("PRAGMA user_version").fetchone()[0]
            require(schema in (1,2,3),"Unsupported previous index")
            self.meta=dict(self.con.execute("SELECT key,value FROM meta"))
            require(self.meta.get("rules_sha256")==rules_hash and prior.get("rules_sha256")==rules_hash,"Rules differ from previous audit; start a full audit instead")
            self.ocr_options=json.loads(self.meta.get("ocr_options","null"))
            require(prior.get("ocr_options")==self.ocr_options,"Previous report OCR settings disagree with index")
            self.docs=[dict(x) for x in self.con.execute("SELECT * FROM documents ORDER BY path")]
            db_fields=("id","path","sha256","size","status","pages","duplicate_of","reason")
            require([{k:d.get(k) for k in db_fields} for d in prior["documents"]]==[{k:d.get(k) for k in db_fields} for d in self.docs],"Previous document manifest differs from index")
            self.groups=findings([json.loads(x[0]) for x in self.con.execute("SELECT evidence FROM claims ORDER BY id")])
            require(self.groups==prior["findings"],"Previous findings differ from index; use an intact audit bundle")
            self.previous_coverage=prior["summary"]
            self.cache_eligible=(schema==3 and self.meta.get("engine")==VERSION and self.meta.get("pypdf_version")==pypdf_version)
            self.by_hash={d["sha256"]:d for d in self.docs if d["status"]=="indexed" and d.get("sha256")}
        except Exception:
            self.con.close();raise
    def cached_pages(self,digest,size):
        if not self.cache_eligible:return None,"Prior extractor version unavailable or differs"
        d=self.by_hash.get(digest)
        if not d or d["size"]!=size:return None,"No complete byte-identical prior document"
        if type(d["pages"]) is not int or not 1<=d["pages"]<=LIMIT_FILE_PAGES:return None,"Prior page count invalid"
        rows=list(self.con.execute("SELECT * FROM pages WHERE doc_id=? ORDER BY page",(d["id"],)))
        if len(rows)!=d["pages"]:return None,"Prior page count mismatch"
        texts=[]
        for k,r in enumerate(rows,1):
            if r["method"]!="text":return None,"OCR is re-run, never cached across audits"
            if r["page"]!=k or r["status"]!="indexed" or not isinstance(r["text"],str) or not r["text"].strip() or len(r["text"])>LIMIT_PAGE_CHARS or sha(r["text"].encode())!=r["sha256"]:
                return None,"Prior text page incomplete or inconsistent"
            texts.append(r["text"])
        if sum(map(len,texts))>LIMIT_TOTAL_CHARS:return None,"Prior document text exceeds budget"
        return texts,"Reused exact-byte prior text pages"
    def close(self):self.con.close()
