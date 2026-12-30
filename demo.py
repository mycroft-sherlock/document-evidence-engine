"""Create and audit a fully synthetic 245-PDF corpus, plus exact assertions."""
from pathlib import Path
import sys, json, subprocess, shutil, time, sqlite3
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from pypdf import PdfWriter, PdfReader
from core import sha

HERE=Path(__file__).resolve().parent
pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
def make_pdf(path,pages,cn=False):
    c=canvas.Canvas(str(path),pagesize=(595,842),pageCompression=1,invariant=1)
    for lines in pages:
        c.setFont("STSong-Light" if cn else "Helvetica",14)
        for i,line in enumerate(lines):c.drawString(44,790-25*i,line)
        c.showPage()
    c.save()
def run(*args,expect=0):
    p=subprocess.run([sys.executable,str(HERE/"engine.py"),*map(str,args)],capture_output=True,text=True)
    if p.returncode!=expect:raise RuntimeError(p.stderr+p.stdout)
    return p.stdout
def main():
    base=Path(sys.argv[1] if len(sys.argv)>1 else "demo-evidence").resolve();base.mkdir(exist_ok=False)
    corpus=base/"corpus";corpus.mkdir();(corpus/"original").mkdir();(corpus/"复核件").mkdir()
    for i in range(1,121):
        rid=f"PO-{i:03d}";n=100+i*10
        a=[f"Record ID: {rid}",f"Total: USD {n}.00","Due date: 2027-01-15","Revision: V1","Supplier ID: SUP-001"]
        amt=f"{n+25 if i<=8 else n}.00 USD"
        date="2027年1月16日" if 9<=i<=12 else "2027年1月15日"
        rev="V2" if 13<=i<=14 else "V1"
        supplier="SUP-002" if i==15 else "SUP-001"
        if i==16:amt=f"EUR {n}.00"
        if i==17:amt=f"¥{n}.00"
        if i==18:date="01/15/27"
        b=[f"单据编号：{rid}",f"总金额：{amt}",f"截止日期：{date}",f"版本：{rev}",f"供应商编号：{supplier}"]
        make_pdf(corpus/"original"/f"{rid}-A.pdf",[a,["Synthetic procurement training sheet."]])
        make_pdf(corpus/"复核件"/f"{rid}-B.pdf",[b,["合成测试文档，不涉及真实交易。"]+(['总金额：USD 300.00'] if i==19 else [])],True)
    make_pdf(corpus/"within.pdf",[["Record ID: SOLO-1","Total: USD 20.00","Total: USD 21.00"]])
    # A duplicate is byte-identical and should not create a second independent source.
    dup=corpus/"zz-same-bytes.pdf";shutil.copyfile(corpus/"original/PO-001-A.pdf",dup)
    make_pdf(corpus/"partial.pdf",[["Record ID: BLANK-1","Total: USD 1.00"],[]])
    writer=PdfWriter();writer.add_blank_page(595,842);writer.encrypt("synthetic-demo-password");writer.write(corpus/"encrypted.pdf")
    (corpus/"invalid.pdf").write_bytes(b"not a PDF; intentional invalid fixture")
    rules=HERE/"sample-rules.json";audit=base/"audit";started=time.monotonic()
    run("audit","--input",corpus,"--rules",rules,"--out",audit)
    report=json.loads((audit/"report.json").read_text())
    s=report["summary"]
    assert s["pdf_files"]==245,s
    assert s["duplicate_files"]==1,s
    assert s["cross_document_differences"]==15,s
    assert s["within_document_differences"]==1,s
    assert s["incomparable_units"]==1,s
    assert s["review_notes"]==3,s
    assert s["unreadable_or_partial_files"]==3,s
    assert s["indexed_pages"]==482,s
    assert s["unindexed_known_pages"]==1,s # encrypted and invalid page counts are unknown
    assert s["claims"]==961,s # 960 minus two parse errors, plus two SOLO and one partial
    expected={(f"PO-{i:03d}","total") for i in range(1,9)}|{(f"PO-{i:03d}","due_date") for i in range(9,13)}|{(f"PO-{i:03d}","revision") for i in range(13,15)}|{("PO-015","supplier")}
    actual={(x["record"],x["field"]) for x in report["findings"] if x["kind"]=="cross_document_difference"}
    assert actual==expected,(actual,expected)
    db=audit/"evidence.sqlite";search=base/"search"
    run("search","--index",db,"--term","总金额","--term","USD","--limit","6","--out",search)
    r=json.loads((search/"search.json").read_text());assert r["total_matches"]==119 and r["returned"]==6 and r["truncated"],r
    verify=json.loads(run("verify","--index",db,"--input",corpus));assert verify["unchanged_files"]==245 and verify["claim_lines_rechecked"]==961 and verify["indexed_pages_rechecked"]==482,verify
    # Verify source changes are surfaced, then restore the synthetic file exactly.
    original=dup.read_bytes();dup.write_bytes(original+b"\nsynthetic mutation")
    bad=json.loads(run("verify","--index",db,"--input",corpus,expect=2));assert bad["unverified_files"]==1 and any(x["path"]==dup.name and "SHA256 changed" in x["reason"] for x in bad["files"])
    dup.write_bytes(original)
    added=corpus/"new.pdf";shutil.copyfile(dup,added)
    new=json.loads(run("verify","--index",db,"--input",corpus,expect=2));assert new["new_pdf_files"]==["new.pdf"]
    added.unlink()
    tampered=base/"test-tampered.sqlite";shutil.copyfile(db,tampered)
    with sqlite3.connect(tampered) as con:
        cid,text=con.execute("SELECT id,evidence FROM claims ORDER BY id LIMIT 1").fetchone()
        c=json.loads(text);c["excerpt"]="TAMPERED";con.execute("UPDATE claims SET evidence=? WHERE id=?",(json.dumps(c),cid))
    r=json.loads(run("verify","--index",tampered,"--input",corpus,expect=2));assert r["unverified_files"]==1 and any("Evidence line mismatch" in (x["reason"] or "") for x in r["files"])
    tampered.unlink()
    (base/"verify.json").write_text(json.dumps(verify,ensure_ascii=False,indent=2))
    # Every cited finding evidence is independently checked directly against original page extraction.
    for g in report["findings"]:
        for c in g["evidence"]:
            p=corpus/c["path"];assert sha(p.read_bytes())==c["file_sha256"]
            t=PdfReader(p).pages[c["page"]-1].extract_text()
            assert sha(t.encode())==c["page_sha256"] and t.splitlines()[c["line"]-1]==c["excerpt"]
    print("DEMO PASS: 245 real synthetic PDFs, 15 exact cross-document differences, 1 within-document, 1 incomparable currency group; source changes and altered evidence rejected.")
    print(f"Audit indexed {s['indexed_pages']} pages and {s['claims']} claims in {report['elapsed_seconds']}s; demo verification elapsed {round(time.monotonic()-started,3)}s.")
    print("Reports:",audit/"report.html",search/"search.html")
if __name__=="__main__":main()
