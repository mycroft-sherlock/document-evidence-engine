"""Exercise actual audit snapshots with synthetic manual review decisions."""
import argparse,sys,json,shutil,subprocess,copy
from pathlib import Path
from zipfile import ZipFile
from history import file_hash
HERE=Path(__file__).resolve().parent
def run(*args,expect=0):
    p=subprocess.run([sys.executable,str(HERE/"engine.py"),*map(str,args)],capture_output=True,text=True)
    if p.returncode!=expect:raise RuntimeError(f"exit {p.returncode}: {p.stderr} {p.stdout}")
    return p.stdout
def load(p):return json.loads(Path(p).read_text(encoding="utf-8"))
def make_batch(report,choices,reviewer="Synthetic reviewer"):
    selected=[]
    for record,action,note in choices:
        row=[x for x in report["rows"] if x["group"]["record"]==record and x["group"]["field"]=="total"][0]
        selected.append({"group_id":row["group_id"],"evidence_token":row["evidence_token"],"action":action,"note":note})
    return {"schema":1,"audit_index_sha256":report["audit_index_sha256"],"audit_report_sha256":report["audit_report_sha256"],"ledger_sha256":report["ledger_sha256"],"reviewer":reviewer,"decisions":selected}
def write(p,o):p.write_text(json.dumps(o,ensure_ascii=False,indent=2),encoding="utf-8");return p
def hashes(p):return {str(f.relative_to(p)):file_hash(f) for f in p.rglob("*") if f.is_file()}
def main():
    a=argparse.ArgumentParser();a.add_argument("out");a.add_argument("--sample",default=str(HERE/"sample-evidence.zip"));o=a.parse_args()
    base=Path(o.out).resolve();base.mkdir(exist_ok=False);samples=base/"samples";samples.mkdir()
    with ZipFile(o.sample) as z:
        for n in z.namelist():
            if n.startswith(("history-demo/baseline/","history-demo/updated/","ocr-history-demo/baseline/","ocr-history-demo/renamed/")):z.extract(n,samples)
    A=samples/"history-demo/baseline";B=samples/"history-demo/updated";before=hashes(samples)
    init=base/"initial";run("review","--audit",A,"--out",init)
    r=load(init/"review-status.json");assert r["counts"]=={"pending":17}
    choices=[("PO-001","expected_revision","Synthetic scenario expected revision"),("PO-002","confirmed_difference","Synthetic amount checked"),("PO-003","confirmed_difference","Synthetic original page checked"),("PO-004","needs_followup","Synthetic missing clarification"),("PO-005","confirmed_difference","Synthetic source confirmed"),("PO-006","needs_followup","Synthetic followup")]
    b=make_batch(r,choices);batch=write(base/"decisions.json",b)
    reviewed=base/"reviewed";run("review","--audit",A,"--prior-ledger",init/"ledger.json","--decisions",batch,"--out",reviewed)
    rv=load(reviewed/"review-status.json");assert rv["counts"]=={"pending":11,"followup":2,"reviewed":4},rv["counts"]
    oldledger=hashes(reviewed);l=load(reviewed/"ledger.json");assert len(l["entries"])==6
    updated=base/"updated";run("review","--audit",B,"--prior-ledger",reviewed/"ledger.json","--out",updated)
    u=load(updated/"review-status.json");assert u["counts"]=={"stale":2,"pending":12,"followup":1,"reviewed":1,"not_seen":2},u["counts"]
    assert (reviewed/"ledger.json").read_bytes()==(updated/"ledger.json").read_bytes()
    states={x["group"]["record"]:x["state"] for x in u["rows"] if x["group"]["field"]=="total"}
    assert states["PO-001"]=="not_seen" and states["PO-004"]=="not_seen" and states["PO-002"]=="stale" and states["PO-003"]=="stale" and states["PO-005"]=="reviewed" and states["PO-006"]=="followup" and states["PO-020"]=="pending"
    run("review","--audit",B,"--prior-ledger",reviewed/"ledger.json","--decisions",batch,"--out",base/"rejected-snapshot",expect=2)
    run("review","--audit",A,"--prior-ledger",reviewed/"ledger.json","--decisions",batch,"--out",base/"rejected-ledger",expect=2)
    for name,bad in [("bad-token",copy.deepcopy(b)),("duplicate",copy.deepcopy(b)),("empty-note",copy.deepcopy(b))]:
        if name=="bad-token":bad["decisions"][-1]["evidence_token"]="0"*64
        if name=="duplicate":bad["decisions"].append(bad["decisions"][0])
        if name=="empty-note":bad["decisions"][-1]["note"]=""
        f=write(base/(name+".json"),bad)
        run("review","--audit",A,"--prior-ledger",init/"ledger.json","--decisions",f,"--out",base/("rejected-"+name),expect=2)
        assert not (base/("rejected-"+name)).exists()
    assert not (base/"rejected-snapshot").exists() and not (base/"rejected-ledger").exists()
    again=write(base/"new-decisions.json",make_batch(u,[("PO-002","confirmed_difference","Synthetic new value rechecked")]))
    final=base/"final";run("review","--audit",B,"--prior-ledger",updated/"ledger.json","--decisions",again,"--out",final)
    r=load(final/"review-status.json");assert r["counts"]=={"stale":1,"pending":12,"followup":1,"reviewed":2,"not_seen":2},r["counts"]
    ll=load(final/"ledger.json");assert len(ll["entries"])==7 and ll["entries"][:6]==l["entries"]
    # OCR review bound to evidence path/geometry, even when amount stays unchanged.
    O=samples/"ocr-history-demo/baseline";N=samples/"ocr-history-demo/renamed"
    oi=base/"ocr-initial";run("review","--audit",O,"--out",oi);ro=load(oi/"review-status.json")
    ob=write(base/"ocr-decisions.json",make_batch(ro,[("OCR-101","needs_followup","Synthetic scan needs visual check")]))
    orv=base/"ocr-reviewed";run("review","--audit",O,"--prior-ledger",oi/"ledger.json","--decisions",ob,"--out",orv)
    on=base/"ocr-new";run("review","--audit",N,"--prior-ledger",orv/"ledger.json","--out",on)
    assert load(on/"review-status.json")["counts"]=={"stale":1}
    assert hashes(samples)==before and hashes(reviewed)==oldledger
    print("REVIEW DEMO PASS: 17 prior groups; six synthetic human decisions; updated 16 groups + two not-seen; stale/current/followup/pending separation, stale batch refusals, evidence invalidation, OCR move, preserved history.")
if __name__=="__main__":main()
