"""Actual PDF snapshot change/reuse regression. All artifacts are synthetic."""
from pathlib import Path
import argparse,sys,json,shutil,subprocess,os,sqlite3
from zipfile import ZipFile
from core import sha
from history import file_hash
from demo import make_pdf
HERE=Path(__file__).resolve().parent
def run(*args,expect=0):
    p=subprocess.run([sys.executable,str(HERE/"engine.py"),*map(str,args)],capture_output=True,text=True)
    if p.returncode!=expect:raise RuntimeError(p.stderr+p.stdout)
    return p.stdout
def read(path):return json.loads(Path(path).read_text(encoding="utf-8"))
def tree_hash(path):return {str(f.relative_to(path)):file_hash(f) for f in path.rglob("*") if f.is_file()}
def main():
    a=argparse.ArgumentParser();a.add_argument("out");a.add_argument("--sample",default=str(HERE/"sample-evidence.zip"));o=a.parse_args()
    base=Path(o.out).resolve();base.mkdir(exist_ok=False)
    with ZipFile(o.sample) as z:
        for n in z.namelist():
            if n.startswith("corpus/") and n.endswith(".pdf"):z.extract(n,base)
    orig=base/"corpus";now=base/"current";shutil.copytree(orig,now);rules=HERE/"sample-rules.json"
    prev=base/"baseline";run("audit","--input",orig,"--rules",rules,"--out",prev)
    old_files=tree_hash(prev);old_source=tree_hash(orig)
    def mutate(i,amt):
        rid=f"PO-{i:03d}";p=now/"复核件"/f"{rid}-B.pdf";mtime=p.stat().st_mtime_ns
        make_pdf(p,[[f"单据编号：{rid}",f"总金额：{amt}.00 USD","截止日期：2027年1月15日","版本：V1","供应商编号：SUP-001"],["合成测试文档，不涉及真实交易。"]],True)
        os.utime(p,ns=(mtime,mtime)) # deliberately preserve mtime; bytes still detect change
    mutate(1,110);mutate(2,155);mutate(20,325)
    (now/"复核件/PO-004-B.pdf").unlink()
    (now/"original/PO-003-A.pdf").rename(now/"original/renamed-PO-003-A.pdf")
    make_pdf(now/"new-PO-150.pdf",[["Record ID: PO-150","Total: USD 50.00"]])
    update=base/"updated";run("update","--input",now,"--rules",rules,"--previous",prev,"--out",update)
    r=read(update/"report.json");d=read(update/"changes.json")
    print(r["summary"],d["finding_counts"],d["file_counts"],flush=True)
    assert r["summary"]["reused_documents"]==237,r["summary"]
    assert r["summary"]["reused_pages"]==473,r["summary"]
    assert r["summary"]["extraction_attempted_documents"]==7,r["summary"]
    assert d["finding_counts"]=={"new":1,"values_changed":1,"evidence_changed":1,"not_seen":2,"persistent":13},d["finding_counts"]
    statuses={x["record"]:x["status"] for x in d["changes"] if x["field"]=="total"}
    assert statuses["PO-001"]=="not_seen" and statuses["PO-004"]=="not_seen" and statuses["PO-002"]=="values_changed" and statuses["PO-003"]=="evidence_changed" and statuses["PO-020"]=="new",statuses
    assert d["file_counts"]=={"added":2,"removed":2,"modified":3,"same_bytes":240},d["file_counts"]
    ren=next(x for x in d["files"] if x["path"]=="original/renamed-PO-003-A.pdf");assert ren["same_byte_other_paths"]==["original/PO-003-A.pdf"]
    assert d["previous_index_sha256"]==file_hash(prev/"evidence.sqlite") and d["current_index_sha256"]==file_hash(update/"evidence.sqlite")
    assert tree_hash(prev)==old_files and tree_hash(orig)==old_source
    full=base/"full-current";run("audit","--input",now,"--rules",rules,"--out",full);f=read(full/"report.json")
    assert r["findings"]==f["findings"] and r["review_notes"]==f["review_notes"]
    assert [{k:x[k] for k in ("path","sha256","status","pages")} for x in r["documents"]]==[{k:x[k] for k in ("path","sha256","status","pages")} for x in f["documents"]]
    v=json.loads(run("verify","--index",update/"evidence.sqlite","--input",now));assert v["unverified_files"]==0 and v["unchanged_files"]==245
    (base/"verify-update.json").write_text(json.dumps(v,ensure_ascii=False,indent=2))
    # Re-run unchanged input: byte-identical full text reuses, prior failures retry.
    same=base/"same";run("update","--input",now,"--rules",rules,"--previous",update,"--out",same)
    q=read(same/"changes.json");assert q["finding_counts"]=={"persistent":16},q["finding_counts"]
    # Bad source text cache: stale page hash is detected and source re-extracted.
    bad=base/"bad-cache";shutil.copytree(prev,bad)
    with sqlite3.connect(bad/"evidence.sqlite") as con:
        did=con.execute("SELECT id FROM documents WHERE path=?",("original/PO-001-A.pdf",)).fetchone()[0]
        con.execute("UPDATE pages SET text='corrupted cached page' WHERE doc_id=? AND page=1",(did,))
    repaired=base/"cache-repaired";run("update","--input",now,"--rules",rules,"--previous",bad,"--out",repaired)
    b=read(repaired/"report.json");assert b["findings"]==f["findings"]
    entry=next(x for x in b["documents"] if x["path"]=="original/PO-001-A.pdf")
    assert entry["extraction"]=="extracted" and "inconsistent" in entry["cache_reason"],entry
    # All documents removed is not an all-clear; each historical group not_seen.
    empty=base/"empty";empty.mkdir();empty_out=base/"empty-update";run("update","--input",empty,"--rules",rules,"--previous",prev,"--out",empty_out)
    assert read(empty_out/"changes.json")["finding_counts"]=={"not_seen":17}
    wrong=base/"other-rules.json";wrong.write_text(rules.read_text()+"\n")
    run("update","--input",now,"--rules",wrong,"--previous",prev,"--out",base/"rejected",expect=2)
    assert not (base/"rejected").exists()
    # The history folder itself cannot become the output destination.
    run("update","--input",now,"--rules",rules,"--previous",prev,"--out",prev,expect=2)
    assert tree_hash(prev)==old_files
    print("UPDATE DEMO PASS: 245 PDFs, actual byte-hash reuse, full-audit parity, 5 lifecycle changes, hash-verified history, corruption fallback, empty corpus, rule mismatch rejection.")
if __name__=="__main__":main()
