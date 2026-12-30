import unittest,copy
from history import compare_findings,file_changes,fingerprint
def e(path,value,digest='a',method='text',**extra):
    return {"path":path,"file_sha256":digest*64,"page":1,"page_sha256":"0"*64,"line":2,"excerpt":"Total: USD "+value,"method":method,"unit":"USD","value":value,"record":"A","field":"total","anchor":{"line":1,"excerpt":"Record ID: A"},**extra}
def g(record="A",values=("1","2"),rows=None,kind="cross_document_difference"):
    return {"kind":kind,"record":record,"field":"total","unit":"USD","values":list(values),"documents":2,"evidence":rows or [e("one.pdf",values[0]),e("two.pdf",values[1],"b")]}
class HistoryTests(unittest.TestCase):
    def test_new_and_not_seen_are_not_resolution(self):
        r=compare_findings([g("old")],[g("new")],[])
        self.assertEqual([x["status"] for x in r],["new","not_seen"])
    def test_values_changed(self):
        r=compare_findings([g()],[g(values=("1","3"))],[])
        self.assertEqual(r[0]["status"],"values_changed")
    def test_source_path_and_hash_changes(self):
        old=g();new=copy.deepcopy(old);new["evidence"][0]["path"]="renamed.pdf"
        self.assertEqual(compare_findings([old],[new],[])[0]["status"],"evidence_changed")
        new=copy.deepcopy(old);new["evidence"][0]["file_sha256"]="c"*64
        self.assertEqual(compare_findings([old],[new],[])[0]["status"],"evidence_changed")
    def test_evidence_order_irrelevant_but_multiplicity_matters(self):
        a=g();b=copy.deepcopy(a);b["evidence"].reverse()
        self.assertEqual(compare_findings([a],[b],[])[0]["status"],"persistent")
        b["evidence"].append(b["evidence"][0]);self.assertEqual(compare_findings([a],[b],[])[0]["status"],"evidence_changed")
    def test_not_seen_includes_present_claims(self):
        current=[e("one.pdf","1")]
        self.assertEqual(compare_findings([g()],[],current)[0]["current_field_evidence"],current)
    def test_method_changes_are_separate_groups(self):
        self.assertEqual({x["status"] for x in compare_findings([g()],[g(kind="ocr_review_difference")],[])},{"new","not_seen"})
    def test_ocr_storage_path_not_an_evidence_change(self):
        a=e("scan.pdf","2",method="ocr",ocr={"confidence":91,"bbox":[1,2,3,4],"image":"ocr-pages/d001-p0001.png","image_sha256":"3"*64})
        b=copy.deepcopy(a);b["ocr"]["image"]="ocr-pages/d002-p0001.png"
        self.assertEqual(fingerprint(a),fingerprint(b));b["ocr"]["bbox"]=[2,2,3,4];self.assertNotEqual(fingerprint(a),fingerprint(b))
    def test_file_changes_hash_not_name_or_mtime(self):
        old=[{"path":"rename.pdf","sha256":"a","status":"indexed"},{"path":"change.pdf","sha256":"b","status":"indexed"},{"path":"unknown.pdf","sha256":None,"status":"unreadable"}]
        new=[{"path":"moved.pdf","sha256":"a","status":"indexed"},{"path":"change.pdf","sha256":"c","status":"indexed"},{"path":"unknown.pdf","sha256":None,"status":"unreadable"}]
        d={x["path"]:x for x in file_changes(old,new)}
        self.assertEqual(d["moved.pdf"]["same_byte_other_paths"],["rename.pdf"]);self.assertEqual(d["rename.pdf"]["status"],"removed");self.assertEqual(d["change.pdf"]["status"],"modified");self.assertEqual(d["unknown.pdf"]["status"],"unverified")
if __name__=="__main__":unittest.main()
