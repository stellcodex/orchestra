import unittest
from dataclasses import replace
from runtime_app.lib.academy_bridge_client import Client,Plan,EvaluationReceipt,BridgeError,PrivateTLS,run_due,dec

class Fixture:
    def __init__(self):
        self.actions=[];self.n=0;self.fail={};self.bad={}
    def post(self,action,body):
        self.actions.append((action,body))
        if action in self.fail:raise self.fail[action]
        if action in self.bad:return self.bad[action]
        if action=="challenge":
            self.n+=1;return {"nonce":f"{self.n:032x}"}
        return {"reserve":{"reservation":"b"*64},"begin":{"status":"inflight"},"finish":{"status":"assessment_pending"},"abort":{"status":"recorded"}}[action]

class Tests(unittest.TestCase):
    def setUp(self):
        self.f=Fixture();self.client=Client(self.f);self.plan=Plan("step-1","a"*64,"specialist","qwen-provider");self.evals=[];self.nonces=[]
    def quota(self,n):
        self.nonces.append(n);return {"payload":"synthetic","signature":"synthetic"}
    def execute(self,p,r):
        self.evals.append((p,r));return EvaluationReceipt("c"*64,123,"qwen-provider")
    def tick(self,**kwargs):
        opts=dict(client=self.client,read_next_plan=lambda:self.plan,read_quota_envelope=self.quota,execute_one=self.execute,enabled=True);opts.update(kwargs)
        return run_due(**opts)
    def names(self):return [a for a,_ in self.f.actions]
    def test_one_evaluation_with_two_nonces(self):
        self.assertEqual(self.tick()["status"],"assessment_pending")
        self.assertEqual(self.names(),["challenge","reserve","challenge","begin","finish"])
        self.assertEqual(len(self.evals),1);self.assertEqual(len(set(self.nonces)),2)
    def test_disabled(self):
        self.assertEqual(self.tick(enabled=False)["reason"],"DISABLED");self.assertEqual(self.names(),[])
    def test_quota_read_failure_never_reserves(self):
        def bad(_):raise OSError()
        self.assertEqual(self.tick(read_quota_envelope=bad)["status"],"blocked");self.assertEqual(self.names(),["challenge"]);self.assertEqual(self.evals,[])
    def test_definitive_reserve_rejection(self):
        self.f.fail["reserve"]=BridgeError("LOW_QUOTA",True)
        self.assertEqual(self.tick()["reason"],"LOW_QUOTA");self.assertEqual(self.evals,[])
    def test_reserve_response_lost(self):
        self.f.fail["reserve"]=BridgeError("BRIDGE_UNAVAILABLE")
        self.assertEqual(self.tick()["reason"],"RECONCILIATION_REQUIRED");self.assertEqual(self.names(),["challenge","reserve"])
    def test_begin_rejection_cancels_without_call(self):
        self.f.fail["begin"]=BridgeError("FREE_QUOTA_UNVERIFIED",True)
        self.assertEqual(self.tick()["reason"],"FREE_QUOTA_UNVERIFIED");self.assertEqual(self.evals,[])
        self.assertFalse(self.f.actions[-1][1]["uncertain"])
    def test_begin_response_lost_marks_uncertain(self):
        self.f.fail["begin"]=BridgeError("BRIDGE_UNAVAILABLE")
        self.assertEqual(self.tick()["status"],"blocked");self.assertEqual(self.evals,[])
        self.assertTrue(self.f.actions[-1][1]["uncertain"])
    def test_lost_evaluation_no_replay(self):
        def fail(p,r):self.evals.append(r);raise TimeoutError()
        self.assertEqual(self.tick(execute_one=fail)["status"],"blocked");self.assertEqual(len(self.evals),1)
        self.assertTrue(self.f.actions[-1][1]["uncertain"])
    def test_checkpoint_changes(self):
        plans=iter([self.plan,replace(self.plan,step_id="changed")])
        self.assertEqual(self.tick(read_next_plan=lambda:next(plans))["reason"],"CHECKPOINT_CHANGED")
        self.assertEqual(self.names(),["challenge","reserve","abort"]);self.assertFalse(self.f.actions[-1][1]["uncertain"])
    def test_second_quota_failure_no_call(self):
        def q(n):
            if self.nonces:raise OSError()
            return self.quota(n)
        self.assertEqual(self.tick(read_quota_envelope=q)["status"],"blocked")
        self.assertEqual(self.names(),["challenge","reserve","challenge","abort"])
    def test_bad_usage_stays_uncertain(self):
        self.assertEqual(self.tick(execute_one=lambda *_:EvaluationReceipt("a"*64,4097,"qwen-provider"))["reason"],"EVALUATION_UNVERIFIED")
        self.assertTrue(self.f.actions[-1][1]["uncertain"])
    def test_malformed_begin_stays_uncertain(self):
        self.f.bad["begin"]={"status":"other"}
        self.assertEqual(self.tick()["status"],"blocked");self.assertEqual(self.evals,[])
        self.assertTrue(self.f.actions[-1][1]["uncertain"])
    def test_kind_mismatch_no_finish(self):
        self.assertEqual(self.tick(execute_one=lambda *_:EvaluationReceipt("a"*64,0,"foundation-local-smoke"))["reason"],"EVIDENCE_KIND_MISMATCH")
        self.assertNotIn("finish",self.names())
    def test_local_requires_ack_before_dispatch(self):
        self.plan=Plan("foundation.provenance","a"*64,"foundation","foundation-local-smoke")
        self.assertEqual(self.tick()["reason"],"LOCAL_ACK_REQUIRED")
        self.assertEqual(self.names(),[])
    def test_local_zero_receipt_and_verified_ack(self):
        self.plan=Plan("foundation.provenance","a"*64,"foundation","foundation-local-smoke")
        result=self.tick(execute_one=lambda *_:EvaluationReceipt("c"*64,0,"foundation-local-smoke"),
                         after_finish=lambda *_:{"status":"progress_recorded","certified":False})
        self.assertEqual(result["status"],"progress_recorded")
        self.assertEqual(self.f.actions[-1][1]["actual_tokens"],0)
    def test_local_invalid_ack_blocks(self):
        self.plan=Plan("foundation.provenance","a"*64,"foundation","foundation-local-smoke")
        result=self.tick(execute_one=lambda *_:EvaluationReceipt("c"*64,0,"foundation-local-smoke"),
                         after_finish=lambda *_:{"status":"progress_recorded","certified":True})
        self.assertEqual(result["reason"],"RECONCILIATION_REQUIRED")
    def test_private_tls_rejects_invalid_urls(self):
        for u in ("http://example.invalid/api/v1/internal/academy","https://a:b@example.invalid/api/v1/internal/academy",
                  "https://example.invalid/api/v1/internal/academy?x=1","https://example.invalid/other"):
            with self.assertRaises(BridgeError):PrivateTLS(u,"a"*64)
    def test_strict_response(self):
        for raw in (b'{"status":1,"status":2}',b'x'*32769):
            with self.assertRaises(BridgeError):dec(raw)
    def test_abort_failure_requires_reconciliation(self):
        self.f.fail["begin"]=BridgeError("FREE_QUOTA_UNVERIFIED",True)
        self.f.fail["abort"]=BridgeError("BRIDGE_UNAVAILABLE")
        self.assertEqual(self.tick()["reason"],"RECONCILIATION_REQUIRED")
if __name__=="__main__":unittest.main()
