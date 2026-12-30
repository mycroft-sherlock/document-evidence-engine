"""Image-only PDF test suite. Optional --cn-font + --langs eng+chi_sim for Chinese."""
import argparse,sys,json,subprocess,shutil
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
from reportlab.pdfgen import canvas
from pypdf import PdfReader
from core import sha
HERE=Path(__file__).resolve().parent
def run(*args,expect=0):
    p=subprocess.run([sys.executable,str(HERE/"engine.py"),*map(str,args)],capture_output=True,text=True)
    if p.returncode!=expect:raise RuntimeError(f"Exit {p.returncode}, expected {expect}: {p.stderr}\n{p.stdout}")
    return p.stdout
def image_pdf(path,lines,font):
    im=Image.new("RGB",(1600,2000),"white");d=ImageDraw.Draw(im)
    for i,line in enumerate(lines):d.text((100,120+i*120),line,fill="black",font=font)
    im.save(path,"PDF",resolution=150)
    assert not (PdfReader(path).pages[0].extract_text() or "").strip(),"Fixture accidentally has text layer"
def main():
    a=argparse.ArgumentParser();a.add_argument("out");a.add_argument("--langs",default="eng");a.add_argument("--font");a.add_argument("--cn-font")
    o=a.parse_args();base=Path(o.out).resolve();base.mkdir(exist_ok=False);src=base/"corpus";src.mkdir()
    f=ImageFont.truetype(o.font,58) if o.font else ImageFont.load_default(size=58)
    # Original text layer includes two explicit record anchors on one page.
    c=canvas.Canvas(str(src/"a-text.pdf"),pagesize=(595,842),invariant=1);c.setFont("Helvetica",16)
    for j,line in enumerate(["Record ID: OCR-101","Total: USD 110.00","Due date: 2027-01-15","Revision: V1","Record ID: OCR-103","Total: CNY 100.00","Due date: 2027-01-15","Revision: V1"]):c.drawString(44,790-j*25,line)
    c.save()
    image_pdf(src/"b-scan-english.pdf",["Record ID: OCR-101","Total: USD 135.00","Due date: 2027-01-15","Revision: V1"],f)
    if o.cn_font:
        cn=ImageFont.truetype(o.cn_font,58)
        image_pdf(src/"c-scan-chinese.pdf",["单据编号：OCR-103","总金额：CNY 150.00","截止日期：2027年1月15日","版本：V1"],cn)
    image_pdf(src/"d-scan-only-a.pdf",["Record ID: OCR-202","Total: USD 40.00"],f)
    image_pdf(src/"e-scan-only-b.pdf",["Record ID: OCR-202","Total: USD 60.00"],f)
    image_pdf(src/"z-blank.pdf",[],f)
    rules=HERE/"sample-rules.json"
    args=["--input",src,"--rules",rules]
    no=base/"without-ocr";run("audit",*args,"--out",no)
    no_report=json.loads((no/"report.json").read_text());assert no_report["summary"]["ocr_attempted"]==0 and no_report["summary"]["indexed_pages"]==1
    audit=base/"audit"
    run("audit",*args,"--out",audit,"--ocr","--ocr-langs",o.langs,"--ocr-confidence","85","--ocr-max-pages","20")
    r=json.loads((audit/"report.json").read_text());s=r["summary"];expected={"OCR-101","OCR-202"}
    if o.cn_font:expected.add("OCR-103")
    print("summary",s,flush=True)
    actual={(g["record"],g["field"]) for g in r["findings"] if g["kind"]=="ocr_review_difference"}
    assert {(x,"total") for x in expected}.issubset(actual),(actual,expected)
    assert s["cross_document_differences"]==0 and s["within_document_differences"]==0,s
    assert s["ocr_pages"]==len(expected)+1 and s["ocr_attempted"]==len(expected)+2,s
    for g in r["findings"]:
        assert g["kind"].startswith("ocr_")
        for e in g["evidence"]:
            if e["method"]=="ocr":
                z=e["ocr"];assert z["confidence"]>=85 and e["anchor"]["ocr"]["confidence"]>=85
                assert sha((audit/z["image"]).read_bytes())==z["image_sha256"]
    search=base/"search";db=audit/"evidence.sqlite"
    run("search","--index",db,"--term","Total","--term","USD","--out",search)
    sr=json.loads((search/"search.json").read_text());hit=[x for x in sr["hits"] if x["method"]=="ocr"]
    assert hit and all((search/x["ocr"]["image"]).is_file() for x in hit)
    v=json.loads(run("verify","--index",db,"--input",src));assert v["ocr_pages_rechecked"]==s["ocr_pages"] and v["unverified_files"]==0,v
    (base/"verify.json").write_text(json.dumps(v,ensure_ascii=False,indent=2))
    # In a separate audit, enforce maximum confidence and a one-page OCR budget.
    strict=base/"strict"
    run("audit",*args,"--out",strict,"--ocr","--ocr-langs",o.langs,"--ocr-confidence","100","--ocr-max-pages","1")
    q=json.loads((strict/"report.json").read_text());assert q["summary"]["ocr_attempted"]==1 and q["summary"]["ocr_claims"]==0
    assert any("confidence below" in n["reason"] for n in q["review_notes"])
    assert any("budget exhausted" in n["reason"] for n in q["unindexed_pages"])
    # Detect an altered saved scan page, not only changed PDF bytes.
    image=next((audit/"ocr-pages").glob("*.png"));original=image.read_bytes();image.write_bytes(original+b"tamper")
    try:
        changed=json.loads(run("verify","--index",db,"--input",src,expect=2))
        assert changed["unverified_files"]==1 and any("image hash differs" in (x["reason"] or "") for x in changed["files"])
    finally:image.write_bytes(original)
    print("OCR DEMO PASS: scanner-only PDFs, text/OCR and OCR/OCR discrepancy separation, confidence refusal, page budget, search images, re-extraction and image tamper detection.")
if __name__=="__main__":main()
