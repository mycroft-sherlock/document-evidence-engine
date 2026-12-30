import unittest,copy
from review import *
from test_history import e,g
H="a"*64;I="b"*64;R="c"*64;L="d"*64;B="e"*64
def batch(rows,reviewer="Tester",note="Synthetic review"):
    return {"schema":1,"audit_index_sha256":I,"audit_report_sha256":R,"ledger_sha256":L,"reviewer":reviewer,"decisions":[{"group_id":x["group_id"],"evidence_token":x["evidence_token"],"action":"confirmed_difference","note":note} for x in rows]}
class ReviewTests(unittest.TestCase):
    def test_token_rules_source_and_values(self):
        a=g();b=copy.deepcopy(a);b["evidence"].reverse()
        self.assertEqual(evidence_token(a,H),evidence_token(b,H))
        self.assertNotEqual(evidence_token(a,H),evidence_token(a,"f"*64))
        b["evidence"][0]["path"]="renamed.pdf"
        self.assertNotEqual(evidence_token(a,H),evidence_token(b,H));self.assertEqual(group_id(a),group_id(b))
    def test_current_stale_and_not_seen(self):
        a=g();ledger=empty_ledger(H);r=current_rows([a],H,ledger)
        self.assertEqual(r[0]["state"],"pending")
        new=apply_batch(ledger,L,batch(r),B,I,R,r)
        self.assertEqual(current_rows([a],H,new)[0]["state"],"reviewed")
        self.assertEqual(current_rows([g(values=("1","3"))],H,new)[0]["state"],"stale")
        self.assertEqual(current_rows([],H,new)[0]["state"],"not_seen")
        self.assertEqual(len(ledger["entries"]),0)
    def test_followup_action(self):
        l=empty_ledger(H);r=current_rows([g()],H,l);b=batch(r);b["decisions"][0]["action"]="needs_followup"
        updated=apply_batch(l,L,b,B,I,R,r);self.assertEqual(current_rows([g()],H,updated)[0]["state"],"followup")
    def test_old_historical_does_not_override_latest(self):
        l=empty_ledger(H);r=current_rows([g()],H,l);l=apply_batch(l,L,batch(r),B,I,R,r)
        changed=g(values=("1","3"));r2=current_rows([changed],H,l);l=apply_batch(l,L,batch(r2),B,I,R,r2)
        self.assertEqual(current_rows([g()],H,l)[0]["state"],"stale")
        self.assertEqual(len(l["entries"]),2)
    def test_stale_snapshot_and_ledger_rejected(self):
        l=empty_ledger(H);r=current_rows([g()],H,l);b=batch(r)
        with self.assertRaisesRegex(ValueError,"different audit"):apply_batch(l,L,b,B,"f"*64,R,r)
        with self.assertRaisesRegex(ValueError,"stale relative"):apply_batch(l,"f"*64,b,B,I,R,r)
    def test_tampered_fingerprint_duplicate_and_empty_reason(self):
        l=empty_ledger(H);r=current_rows([g()],H,l)
        for edit in [lambda b:b["decisions"][0].update(evidence_token="f"*64),lambda b:b["decisions"].append(copy.deepcopy(b["decisions"][0])),lambda b:b["decisions"][0].update(note=" "),lambda b:b["decisions"][0].update(action="resolve_automatically")]:
            b=batch(r);edit(b)
            with self.assertRaises(ValueError):apply_batch(l,L,b,B,I,R,r)
            self.assertEqual(l["entries"],[])
    def test_review_removed_cannot_be_decided(self):
        l=empty_ledger(H);r=current_rows([g()],H,l);l=apply_batch(l,L,batch(r),B,I,R,r);absent=current_rows([],H,l)
        with self.assertRaises(ValueError):apply_batch(l,L,batch(r),B,I,R,absent)
    def test_ledger_validation(self):
        l=empty_ledger(H);r=current_rows([g()],H,l);l=apply_batch(l,L,batch(r),B,I,R,r)
        self.assertEqual(validate_ledger(l,H),l)
        with self.assertRaises(ValueError):validate_ledger(l,"f"*64)
        bad=copy.deepcopy(l);bad["entries"][0]["sequence"]=3
        with self.assertRaises(ValueError):validate_ledger(bad,H)
    def test_render_review_note_escapes(self):
        l=empty_ledger(H);r=current_rows([g()],H,l);l=apply_batch(l,L,batch(r,note="<script>alert(1)</script>"),B,I,R,r)
        a={"counts":{"reviewed":1},"coverage":{"indexed_pages":1,"known_pages":1,"unreadable_or_partial_files":0},"audit_index_sha256":I,"audit_report_sha256":R,"ledger_sha256":L,"ledger_entries":1,"rows":current_rows([g()],H,l)}
        html=render_review(a);self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;",html);self.assertNotIn("<script>alert(1)</script>",html)
if __name__=="__main__":unittest.main()
