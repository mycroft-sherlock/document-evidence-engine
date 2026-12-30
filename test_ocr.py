import unittest,json
from pathlib import Path
from core import validate_rules,extract_ocr_claims,findings,extract_claims
from ocr_support import parse_tsv,joined,validate_options,details_for
R=validate_rules(json.loads(Path(__file__).with_name("sample-rules.json").read_text()))
BASE={"path":"scan.pdf","file_sha256":"a"*64,"page":1,"page_sha256":"b"*64}
def meta(conf):
    return {"width":100,"height":100,"image":"ocr-pages/d001-p0001.png","image_sha256":"c"*64,"confidence_min":85,"lines":[{"confidence":x,"bbox":[0,i*10,50,10]} for i,x in enumerate(conf)]}
class OCRTests(unittest.TestCase):
    def test_tsv_lines_and_min_confidence(self):
        raw="level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t1\t1\t1\t1\t6\t10\t20\t12\t99\tTotal:\n5\t1\t1\t1\t1\t2\t28\t11\t40\t12\t82\tUSD\n"
        r=parse_tsv(raw,100,100)
        self.assertEqual(r,[{"text":"Total:USD","confidence":82.0,"bbox":[6,10,62,13],"words":2}])
    def test_bad_tsv(self):
        with self.assertRaises(ValueError):parse_tsv("garbage",100,100)
    def test_cjk_join(self):
        self.assertEqual(joined(["单","据","编号","：","OCR-1"]),"单据编号：OCR-1")
    def test_bad_language_and_limits(self):
        for args in [("eng;rm",85,3),("eng",-1,3),("eng",85,101),("eng++chi_sim",85,3)]:
            with self.assertRaises(ValueError):validate_options(*args)
    def test_low_anchor_withholds_all_claims(self):
        t="Record ID: A\nTotal: USD 10"
        c,n=extract_ocr_claims(t,R,BASE,meta([80,99]))
        self.assertFalse(c);self.assertEqual(n[0]["anchor"]["ocr"]["confidence"],80)
    def test_low_field_withholds_claim(self):
        c,n=extract_ocr_claims("Record ID: A\nTotal: USD 10",R,BASE,meta([99,70]))
        self.assertFalse(c);self.assertEqual(n[0]["ocr"]["confidence"],70)
    def test_ocr_never_text_layer_conflict(self):
        c,n=extract_ocr_claims("Record ID: A\nTotal: USD 10",R,BASE,meta([99,98]))
        a,_=extract_claims("Record ID: A\nTotal: USD 20",R,{**BASE,"file_sha256":"d"*64,"method":"text"})
        self.assertEqual(len(c),1);self.assertEqual(findings(a+c)[0]["kind"],"ocr_review_difference")
    def test_ocr_currency_incomparable(self):
        c,_=extract_ocr_claims("Record ID: A\nTotal: EUR 10",R,BASE,meta([99,98]))
        a,_=extract_claims("Record ID: A\nTotal: USD 10",R,{**BASE,"file_sha256":"d"*64})
        self.assertEqual(findings(a+c)[0]["kind"],"ocr_incomparable_units")
    def test_text_findings_preserved(self):
        a,_=extract_claims("Record ID: A\nTotal: USD 20",R,{**BASE,"file_sha256":"d"*64})
        b,_=extract_claims("Record ID: A\nTotal: USD 30",R,{**BASE,"file_sha256":"e"*64})
        c,_=extract_ocr_claims("Record ID: A\nTotal: USD 10",R,BASE,meta([99,98]))
        self.assertEqual([g["kind"] for g in findings(a+b+c)],["cross_document_difference","ocr_review_difference"])
if __name__=="__main__":unittest.main()
