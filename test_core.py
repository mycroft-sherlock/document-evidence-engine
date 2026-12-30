import unittest, tempfile, hashlib, json
from pathlib import Path
from core import *
from engine import safe_source,scan,create_output
RULES=validate_rules(json.loads(Path(__file__).with_name("sample-rules.json").read_text()))
META={"path":"a.pdf","file_sha256":"a"*64,"page":2,"page_sha256":"b"*64}
class CoreTests(unittest.TestCase):
    def test_amount_decimal_normalization(self):
        self.assertEqual(normalize_value("USD 1,234.5000","amount"),("USD","1234.5"))
        self.assertEqual(normalize_value("1234.50 usd","amount"),("USD","1234.5"))
    def test_amount_cn_fullwidth_and_zero(self):
        self.assertEqual(normalize_value("ＣＮＹ －０．００","amount"),("CNY","0"))
    def test_ambiguous_amounts(self):
        for x in ["¥100","100","USD 1,23","USD 1.000,20","USD 1e3","RMB 100","USD NaN","USD 1.1234567"]:
            with self.subTest(x=x),self.assertRaises(ValueError):normalize_value(x,"amount")
    def test_dates(self):
        self.assertEqual(normalize_value("2026年12月3日","date"),("date","2026-12-03"))
        self.assertEqual(normalize_value("2026-12-03","date"),("date","2026-12-03"))
    def test_bad_date(self):
        for x in ["12/03/26","2026-02-30","2026-2-3"]:
            with self.assertRaises(ValueError):normalize_value(x,"date")
    def test_record_identity(self):
        self.assertEqual(record_id("ＰＯ-００１"),"PO-001")
        for x in ["", "A B","ABC:2"]:
            with self.assertRaises(ValueError):record_id(x)
    def test_evidence_exact_line_and_anchor(self):
        t="Title\nRecord ID: PO-1\n  Total: USD 10.00  \nRevision: V1"
        c,n=extract_claims(t,RULES,META);self.assertEqual(n,[])
        self.assertEqual(c[0]["excerpt"],"  Total: USD 10.00  ");self.assertEqual(c[0]["line"],3)
        self.assertEqual(c[0]["anchor"],{"line":2,"excerpt":"Record ID: PO-1"});self.assertEqual(c[0]["page"],2)
    def test_chinese_labels(self):
        c,n=extract_claims("单据编号：PO-1\n总金额：CNY 100.00\n截止日期：2026年12月3日",RULES,META)
        self.assertEqual([(x["field"],x["value"]) for x in c],[("total","100"),("due_date","2026-12-03")]);self.assertFalse(n)
    def test_page_boundary_never_infers_record(self):
        c,n=extract_claims("Total: USD 10",RULES,META);self.assertFalse(c);self.assertEqual(len(n),1)
    def test_invalid_anchor_resets(self):
        c,n=extract_claims("Record ID: A\nTotal: USD 1\nRecord ID: bad record\nTotal: USD 2",RULES,META)
        self.assertEqual(len(c),1);self.assertEqual(len(n),2)
    def test_multiple_records_one_page(self):
        c,n=extract_claims("Record ID: A\nTotal: USD 1\nRecord ID: B\nTotal: USD 2",RULES,META)
        self.assertEqual([x["record"] for x in c],["A","B"]);self.assertEqual(findings(c),[])
    def test_unparseable_value_is_review_note(self):
        c,n=extract_claims("Record ID: A\nTotal: ¥10",RULES,META);self.assertFalse(c);self.assertEqual(len(n),1)
    def test_equal_numeric_format_no_difference(self):
        a,_=extract_claims("Record ID: A\nTotal: USD 10.00",RULES,META)
        b,_=extract_claims("Record ID: A\nTotal: 10 usd",RULES,{**META,"file_sha256":"c"*64})
        self.assertEqual(findings(a+b),[])
    def test_cross_difference(self):
        a,_=extract_claims("Record ID: A\nTotal: USD 10",RULES,META)
        b,_=extract_claims("Record ID: A\nTotal: USD 11",RULES,{**META,"file_sha256":"c"*64})
        f=findings(a+b);self.assertEqual(f[0]["kind"],"cross_document_difference");self.assertEqual(f[0]["documents"],2)
    def test_within_document_not_cross(self):
        a,_=extract_claims("Record ID: A\nTotal: USD 10\nTotal: USD 11",RULES,META)
        self.assertEqual(findings(a)[0]["kind"],"within_document_difference")
    def test_different_currencies_not_comparable(self):
        a,_=extract_claims("Record ID: A\nTotal: USD 10",RULES,META)
        b,_=extract_claims("Record ID: A\nTotal: EUR 10",RULES,{**META,"file_sha256":"c"*64})
        f=findings(a+b);self.assertEqual(len(f),1);self.assertEqual(f[0]["kind"],"incomparable_units")
    def test_duplicate_label_rejected(self):
        raw=json.loads(Path(__file__).with_name("sample-rules.json").read_text());raw["fields"][0]["labels"].append("Ｒｅｃｏｒｄ　ＩＤ")
        with self.assertRaises(ValueError):validate_rules(raw)
    def test_unknown_rule_rejected(self):
        raw=json.loads(Path(__file__).with_name("sample-rules.json").read_text());raw["fields"][0]["regex"]=".*"
        with self.assertRaises(ValueError):validate_rules(raw)
    def test_unicode_search_exact_excerpt(self):
        self.assertEqual(list(search_lines("ＡＢＣ  供应商\nOther line",["abc","供应商"])),[(1,"ＡＢＣ  供应商")])
        self.assertEqual(list(search_lines("one\ntwo",["one","two"])),[])
    def test_safe_paths_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);root=p/"src";root.mkdir();(root/"a.pdf").write_bytes(b"x")
            self.assertEqual(safe_source(root,"a.pdf"),root/"a.pdf")
            with self.assertRaises(ValueError):safe_source(root,"../outside.pdf")
            with self.assertRaises(ValueError):create_output(root/"out",root)
            out=p/"out";create_output(out,root)
            with self.assertRaises(FileExistsError):create_output(out,root)
    def test_symlinks_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/"a.pdf").write_bytes(b"x");(p/"link.pdf").symlink_to(p/"a.pdf")
            self.assertEqual(scan(p),(["a.pdf"],["link.pdf"]))
            with self.assertRaises(ValueError):safe_source(p,"link.pdf")
    def test_html_escapes(self):
        from engine import render_search
        c={**META,"line":1,"excerpt":"<script>alert(1)</script>","path":"<img src=x onerror=bad>.pdf"}
        h=render_search({"terms":["<x>"],"total_matches":1,"returned":1,"truncated":False,"hits":[c]})
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;",h);self.assertNotIn("<img src=x",h)
if __name__=="__main__":unittest.main()
