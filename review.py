"""Offline, evidence-bound human review ledger. No automatic adjudication."""
from __future__ import annotations
import json,re,datetime,copy
from pathlib import Path
from collections import Counter
from core import sha,require,json_dump
from history import Previous,group_key,fingerprint
from engine import pypdf_version,h,html_page,cite,create_output

ACTIONS={"confirmed_difference":"人工复核：确有字面差异","expected_revision":"人工复核：有意版本变化","recognition_error":"人工复核：识别/提取错误","needs_followup":"待进一步核查"}
STATES={"pending":"待审阅","stale":"证据改变 · 必须重新审阅","followup":"仍待后续核查","reviewed":"已有当前证据的人工记录","not_seen":"本轮未检出 · 历史记录"}
HEX=re.compile(r"[0-9a-f]{64}")
MAX_JSON=16*1024*1024
MAX_ENTRIES=10000
def digest(x):return sha(json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8"))
def valid_hash(x):return type(x) is str and HEX.fullmatch(x) is not None
def group_identity(g):
    return {"kind":g["kind"],"record":g["record"],"field":g["field"],"unit":g["unit"]}
def group_id(g):return digest(group_identity(g))
def evidence_token(g,rules_hash):
    return digest({"rules_sha256":rules_hash,"group":group_identity(g),"values":sorted(g["values"]),"evidence":sorted(map(fingerprint,g["evidence"]))})
def checked_text(s,label,n):
    require(type(s) is str and bool(s.strip()) and len(s.strip())<=n,"Invalid "+label)
    # Treat control characters other than normal whitespace as invalid.
    require(all(ord(c)>=32 or c in "\n\r\t" for c in s),"Invalid control character in "+label)
    return s.strip()
def fields(o,keys,label):
    require(type(o) is dict and set(o)==set(keys),"Invalid "+label+" fields")
def read_json(path):
    p=Path(path);require(p.is_file() and p.stat().st_size<=MAX_JSON,"JSON missing or too large")
    data=p.read_bytes()
    def unique(pairs):
        out={}
        for k,v in pairs:require(k not in out,"Duplicate JSON field");out[k]=v
        return out
    return json.loads(data,object_pairs_hook=unique),data
def empty_ledger(rules_hash):return {"schema":1,"rules_sha256":rules_hash,"entries":[]}
def validate_ledger(ledger,rules_hash):
    fields(ledger,["schema","rules_sha256","entries"],"ledger")
    require(type(ledger["schema"]) is int and ledger["schema"]==1 and ledger["rules_sha256"]==rules_hash and valid_hash(rules_hash),"Ledger rules or schema mismatch")
    require(type(ledger["entries"]) is list and len(ledger["entries"])<=MAX_ENTRIES,"Too many or invalid ledger entries")
    for i,x in enumerate(ledger["entries"],1):
        fields(x,["sequence","group","group_id","evidence_token","action","note","reviewer","recorded_at","audit_index_sha256","audit_report_sha256","batch_sha256"],"entry")
        require(type(x["sequence"]) is int and x["sequence"]==i,"Ledger sequence mismatch")
        fields(x["group"],["kind","record","field","unit"],"group")
        for name in ("kind","record","field"):checked_text(x["group"][name],name,120)
        require(x["group"]["unit"] is None or type(x["group"]["unit"]) is str and 1<=len(x["group"]["unit"])<=120,"Invalid group unit")
        require(x["group_id"]==group_id(x["group"]),"Ledger group ID mismatch")
        for k in ("group_id","evidence_token","audit_index_sha256","audit_report_sha256","batch_sha256"):require(valid_hash(x[k]),"Invalid ledger hash")
        require(type(x["action"]) is str and x["action"] in ACTIONS,"Unknown human action")
        require(checked_text(x["note"],"note",500)==x["note"] and checked_text(x["reviewer"],"reviewer",80)==x["reviewer"],"Ledger text not normalized")
        require(type(x["recorded_at"]) is str and len(x["recorded_at"])<=40,"Invalid ledger timestamp")
        t=datetime.datetime.fromisoformat(x["recorded_at"]);require(t.tzinfo is not None,"Ledger time must be aware")
    return ledger
def current_rows(groups,rules_hash,ledger):
    latest={x["group_id"]:x for x in ledger["entries"]}
    rows=[];seen=set()
    for g in groups:
        gid=group_id(g);token=evidence_token(g,rules_hash);require(gid not in seen,"Duplicate group identity")
        seen.add(gid);entry=latest.get(gid)
        if not entry:state="pending"
        elif entry["evidence_token"]!=token:state="stale"
        elif entry["action"]=="needs_followup":state="followup"
        else:state="reviewed"
        rows.append({"group":group_identity(g),"group_id":gid,"evidence_token":token,"state":state,"finding":g,"latest":entry})
    for gid,entry in latest.items():
        if gid not in seen:rows.append({"group":entry["group"],"group_id":gid,"evidence_token":None,"state":"not_seen","finding":None,"latest":entry})
    priority={"stale":0,"pending":1,"followup":2,"reviewed":3,"not_seen":4}
    return sorted(rows,key=lambda r:(priority[r["state"]],r["group"]["record"],r["group"]["field"],r["group"]["kind"]))
def apply_batch(ledger,ledger_sha,batch,batch_sha,index_sha,report_sha,rows):
    fields(batch,["schema","audit_index_sha256","audit_report_sha256","ledger_sha256","reviewer","decisions"],"decision batch")
    require(type(batch["schema"]) is int and batch["schema"]==1,"Unsupported decision schema")
    require(batch["audit_index_sha256"]==index_sha and batch["audit_report_sha256"]==report_sha,"Batch belongs to a different audit snapshot; regenerate")
    require(batch["ledger_sha256"]==ledger_sha,"Batch is stale relative to ledger; regenerate before applying")
    reviewer=checked_text(batch["reviewer"],"reviewer",80)
    ds=batch["decisions"];require(type(ds) is list and 1<=len(ds)<=1000,"Provide 1–1000 decisions")
    require(len(ledger["entries"])+len(ds)<=MAX_ENTRIES,"Ledger entry budget exceeded")
    lookup={r["group_id"]:r for r in rows if r["finding"] is not None}
    seen=set();pending=[]
    # All rows are validated before constructing the new ledger. No partial commit.
    for x in ds:
        fields(x,["group_id","evidence_token","action","note"],"decision")
        gid=x["group_id"]
        require(valid_hash(gid) and gid in lookup and gid not in seen,"Unknown or duplicate decision group")
        seen.add(gid);r=lookup[gid]
        require(x["evidence_token"]==r["evidence_token"],"Evidence fingerprint changed; regenerate")
        require(type(x["action"]) is str and x["action"] in ACTIONS,"Invalid human action")
        note=checked_text(x["note"],"note",500)
        pending.append((r,x["action"],note))
    entries=list(ledger["entries"]);stamp=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    for r,action,note in pending:
        entries.append({"sequence":len(entries)+1,"group":r["group"],"group_id":r["group_id"],"evidence_token":r["evidence_token"],"action":action,"note":note,"reviewer":reviewer,"recorded_at":stamp,"audit_index_sha256":index_sha,"audit_report_sha256":report_sha,"batch_sha256":batch_sha})
    return {"schema":1,"rules_sha256":ledger["rules_sha256"],"entries":entries}
def review(audit_folder,out_folder,prior_ledger=None,decisions=None):
    audit=Path(audit_folder).resolve();outp=Path(out_folder).resolve()
    require(not outp.is_relative_to(audit),"Review output must be outside audit folder")
    if prior_ledger:require(not outp.is_relative_to(Path(prior_ledger).resolve().parent),"Review output must be outside prior ledger folder")
    rp=audit/"report.json";require(rp.is_file() and rp.stat().st_size<=200*1024*1024,"Audit report missing or oversized")
    raw=json.loads(rp.read_text(encoding="utf-8"));rh=raw["rules_sha256"]
    snap=Previous(audit,rh,pypdf_version)
    try:
        if prior_ledger:
            ledger,ledger_bytes=read_json(prior_ledger)
        else:
            ledger=empty_ledger(rh);ledger_bytes=(json_dump(ledger)+"\n").encode()
        validate_ledger(ledger,rh);old_sha=sha(ledger_bytes)
        rows=current_rows(snap.groups,rh,ledger)
        added=0
        if decisions:
            require(prior_ledger is not None,"Apply decisions using the ledger.json from the exported review")
            batch,bdata=read_json(decisions)
            ledger=apply_batch(ledger,old_sha,batch,sha(bdata),snap.sha256,snap.report_sha256,rows)
            validate_ledger(ledger,rh);added=len(batch["decisions"]);ledger_bytes=(json_dump(ledger)+"\n").encode()
            require(len(ledger_bytes)<=MAX_JSON,"Result ledger exceeds size limit")
            rows=current_rows(snap.groups,rh,ledger)
        lh=sha(ledger_bytes);counts=Counter(r["state"] for r in rows)
        require(file_unchanged(snap),"Audit snapshot changed during review; regenerate")
        report={"schema":1,"audit_index_sha256":snap.sha256,"audit_report_sha256":snap.report_sha256,"rules_sha256":rh,"ledger_sha256":lh,"added_entries":added,"ledger_entries":len(ledger["entries"]),"coverage":snap.previous_coverage,"counts":dict(counts),"rows":rows}
        out=create_output(out_folder)
        (out/"ledger.json").write_bytes(ledger_bytes)
        (out/"review-status.json").write_text(json_dump(report),encoding="utf-8")
        (out/"review.html").write_text(render_review(report),encoding="utf-8")
        print(json_dump({"counts":dict(counts),"added_entries":added,"ledger_entries":len(ledger["entries"])}));print("Review:",out/"review.html")
        return report
    finally:snap.close()
def file_unchanged(snap):
    from history import file_hash
    return file_hash(snap.path)==snap.sha256 and file_hash(snap.folder/"report.json")==snap.report_sha256
OPTIONS=''.join('<option value="'+h(k)+'">'+h(v)+'</option>' for k,v in ACTIONS.items())
REVIEW_CSS="""
.review-controls{padding:14px;border:1px solid #ccdcdd;background:#fff;border-radius:12px;margin:12px 0;display:flex;gap:10px;flex-wrap:wrap;align-items:center}.review-controls label{font-size:13px;font-weight:650}.review-controls input{max-width:330px;min-width:100px}button,select,textarea{font:inherit;border:1px solid #a9c8c6;border-radius:8px;padding:9px;background:white;color:#183740;min-width:0}button{cursor:pointer;background:#19635c;color:white;font-weight:650;border:0}button:disabled{opacity:.5;cursor:not-allowed}textarea{width:100%;min-height:64px;resize:vertical}.review-editor{border-top:1px solid #d9e6e6;margin-top:10px;padding-top:10px}.review-row[data-state=stale]{border-left:6px solid #dc6b35}.review-row[data-state=reviewed]{border-left:6px solid #398b75}.review-row[data-state=not_seen]{border-left:6px solid #85939a}.review-row .state{display:inline-block;color:#80501d;background:#fae9d0;padding:4px 8px;border-radius:8px;font-weight:700}.review-row[data-state=reviewed] .state{background:#e3f5e9;color:#216446}.review-row .previous{background:#eff4f3;padding:10px;border-radius:8px;margin:10px 0;white-space:pre-wrap;overflow-wrap:anywhere}.review-row[data-state=stale] .previous{background:#fff2e5}.review-row .select-box{display:flex;gap:7px;align-items:center;margin-top:5px}.review-row .select-box input{flex:0 0 18px;width:18px;height:18px;min-width:18px;padding:0;accent-color:#19635c}.review-summary{font-weight:bold;color:#174a45}#message{white-space:pre-wrap;overflow-wrap:anywhere;font-weight:bold;color:#875811}.selection-status{font-size:13px;color:#607d7b}@media(max-width:650px){.review-controls>*{max-width:100%;flex:0 1 auto}.review-controls input{max-width:100%}.review-editor select{width:100%}}
"""
JS=r"""
(()=>{const root=document.querySelector('#review-session'), rows=[...document.querySelectorAll('.review-row')], msg=document.querySelector('#message'),filter=document.querySelector('#status-filter'),q=document.querySelector('#review-search');
const current=()=>rows.filter(r=>r.dataset.token);
const chosen=()=>current().filter(r=>r.querySelector('.batch-check').checked);
// Index the snapshot once. Choices offered by the editor are not recorded decisions.
const searchText=new Map(rows.map(row=>{
    const fields=Array.from(row.children).filter(el=>!el.classList.contains('review-editor'));
    return [row,fields.map(el=>el.textContent).join(' ').normalize('NFKC').toLowerCase()];
}));
function refresh(){
    const term=q.value.normalize('NFKC').toLowerCase().trim();
    let n=0;
    for(const r of rows){
        const show=(filter.value==='all'||filter.value===r.dataset.state)&&(!term||searchText.get(r).includes(term));
        r.classList.toggle('hidden',!show);
        n+=show?1:0;
    }
    document.querySelector('#review-visible').textContent=n+' 个分组显示';
    document.querySelector('#selected-count').textContent=chosen().length+' 个分组已选；'+current().filter(r=>r.querySelector('.decision').value).length+' 项草稿';
}
filter.addEventListener('change',refresh);q.addEventListener('input',refresh);for(const r of current()){r.querySelector('.batch-check').addEventListener('change',refresh);r.querySelector('.decision').addEventListener('change',refresh)}
document.querySelector('#select-visible').addEventListener('click',()=>{for(const r of current())if(!r.classList.contains('hidden'))r.querySelector('.batch-check').checked=true;refresh()})
document.querySelector('#clear-selected').addEventListener('click',()=>{for(const r of current())r.querySelector('.batch-check').checked=false;refresh()})
document.querySelector('#bulk-apply').addEventListener('click',()=>{const a=document.querySelector('#bulk-action').value,n=document.querySelector('#bulk-note').value.trim(),selected=chosen();if(selected.some(r=>r.classList.contains('hidden'))){msg.textContent='有隐藏的已选分组，请清除选择或调整筛选再批量填写。';return}if(!a||!n||n.length>500||!selected.length){msg.textContent='请选择分组、人工结论，填写理由（1–500字符）。';return}for(const r of selected){r.querySelector('.decision').value=a;r.querySelector('.note').value=n}msg.textContent='已填入 '+selected.length+' 项草稿（尚未保存台账）。';refresh()})
document.querySelector('#export-decisions').addEventListener('click',()=>{const reviewer=document.querySelector('#reviewer').value.trim(),ds=[];if(!reviewer||reviewer.length>80){msg.textContent='请填写审阅者名称（1–80字符）。';return}for(const r of current()){const a=r.querySelector('.decision').value,n=r.querySelector('.note').value.trim();if(!a){if(n){msg.textContent='存在已填写理由但未选择结论的分组；请完善或清空。';return}continue}if(!n||n.length>500){msg.textContent='每个决定须包含理由（1–500字符）。';return}ds.push({group_id:r.dataset.gid,evidence_token:r.dataset.token,action:a,note:n})}if(!ds.length||ds.length>1000){msg.textContent='请录入1–1000项决定。';return}const batch={schema:1,audit_index_sha256:root.dataset.index,audit_report_sha256:root.dataset.report,ledger_sha256:root.dataset.ledger,reviewer,decisions:ds};const blob=new Blob([JSON.stringify(batch,null,2)+'\n'],{type:'application/json'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='review-decisions.json';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);msg.textContent='已请求导出 '+ds.length+' 项决定。请用 review 命令导入 JSON 与当前 ledger.json 到新的输出目录；未自动保存。';});refresh();
})();
"""
def review_cite(e):
    c=dict(e)
    if c.get("ocr"):c["ocr"]={**c["ocr"],"image_unavailable":"扫描页图保留于本轮 audit/report.html，请查看原审核报告"}
    return cite(c,True)
def render_review(r):
    counts=r["counts"];src=r["coverage"];body='<div class="hero"><small>DOCUMENT EVIDENCE ENGINE · HUMAN REVIEW QUEUE</small><h1>证据复核台账</h1><p>人工作出结论 · 与证据指纹绑定 · 变化自动重新排队</p></div>'
    cards=[("待审阅",counts.get("pending",0)),("证据改变",counts.get("stale",0)),("当前人工记录",counts.get("reviewed",0)),("待后续 / 未再检出",counts.get("followup",0)+counts.get("not_seen",0))]
    body+='<div class="stats">'+''.join('<div class="stat"><b>'+h(v)+'</b>'+h(k)+'</div>' for k,v in cards)+'</div>'
    body+=f'<div class="alert">本轮可索引 {src["indexed_pages"]}/{src["known_pages"]} 页，{src["unreadable_or_partial_files"]} 份文件未读全。人工结论不是系统判定；OCR 候选须目视原扫描页。未再检出不代表已解决。旧的审阅记录只有在规则与每条证据指纹完全一致时才适用于当前分组。</div>'
    body+='<section id="review-session" data-index="'+h(r["audit_index_sha256"])+'" data-report="'+h(r["audit_report_sha256"])+'" data-ledger="'+h(r["ledger_sha256"])+'">'
    body+='<div class="review-controls"><label for="status-filter">状态</label><select id="status-filter"><option value="all">全部</option>'+''.join('<option value="'+h(k)+'">'+h(v)+'</option>' for k,v in STATES.items())+'</select><label for="review-search">查询</label><input id="review-search" placeholder="编号、来源、字段"><span id="review-visible"></span></div>'
    body+='<div class="review-controls"><label for="reviewer">审阅者（自行填写）</label><input id="reviewer" maxlength="80" placeholder="名称/代号"><button id="select-visible">选中可见分组</button><button id="clear-selected">清除选择</button><span id="selected-count" class="selection-status"></span></div><div class="review-controls"><label for="bulk-action">批量结论</label><select id="bulk-action"><option value="">选择...</option>'+OPTIONS+'</select><label for="bulk-note">统一理由</label><input id="bulk-note" maxlength="500" placeholder="仅在理由适用于所有选中分组时使用"><button id="bulk-apply">填入草稿</button><button id="export-decisions">导出决定 JSON</button></div><p id="message" role="status">草稿仅在当前浏览器页面内，关页前需导出，导出后再用 CLI 写入新台账。</p>'
    for x in r["rows"]:
        g=x["group"];state=x["state"];old=x["latest"];f=x["finding"]
        body+='<article class="review-row" data-state="'+h(state)+'" data-gid="'+h(x["group_id"])+'" data-token="'+h(x["evidence_token"] or "")+'"><span class="state">'+h(STATES[state])+'</span><h3>'+h(g["record"])+' / '+h(g["field"])+'</h3><div class="meta">'+h(g["kind"])+' · '+h(g["unit"] or "不可比单位")+'</div>'
        if f:body+='<div class="values">'+''.join('<span class="value">'+h(v)+'</span>' for v in f["values"])+'</div><details><summary>本轮证据 · '+str(len(f["evidence"]))+' 条</summary>'+''.join(review_cite(e) for e in f["evidence"])+'</details>'
        if old:body+='<div class="previous"><b>'+h("历史记录（已过期）" if state in ("stale","not_seen") else "当前人工作出记录")+'</b> · '+h(ACTIONS[old["action"]])+'\n'+h(old["reviewer"])+' · '+h(old["recorded_at"])+'\n'+h(old["note"])+'</div>'
        if f:
            body+='<div class="review-editor"><label class="select-box"><input class="batch-check" type="checkbox">加入批量选择</label><label>人工结论 <select class="decision"><option value="">不修改</option>'+OPTIONS+'</select></label><label>理由（必填）<textarea class="note" maxlength="500" placeholder="说明依据、预期变更或待核查事项"></textarea></label></div>'
        else:body+='<p>本轮没有该差异分组，不可为缺失证据创建新的当前审阅结论。</p>'
        body+='<details class="hash"><summary>证据指纹</summary><code>'+h(x["evidence_token"] or old["evidence_token"])+'</code></details></article>'
    body+=f'<p class="meta">台账记录 {r["ledger_entries"]} 条 · 当前台账 SHA256 <code>{h(r["ledger_sha256"])}</code></p></section>'
    page=html_page("文档证据引擎 · 复核台账",body)
    return page.replace("</style>",REVIEW_CSS+"</style>").replace("</html>","<script>"+JS+"</script></html>")
