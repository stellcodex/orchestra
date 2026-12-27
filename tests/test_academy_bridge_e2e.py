"""Cross-repository wire contract against exact reviewed backend test fixture.
No model calls. TestClient traverses the real FastAPI route and transactional
store. The production TLS path is not exercised by this fixture.
"""
import importlib.util
import os
from pathlib import Path
import unittest
from runtime_app.lib.academy_bridge_client import Client,Plan,EvaluationReceipt,BridgeError,run_due
ROOT=os.environ.get("ACADEMY_BACKEND_TEST_ROOT")
DSN=os.environ.get("ACADEMY_TEST_POSTGRES_DSN")

@unittest.skipUnless(ROOT,"explicit pinned backend test checkout required")
class Tests(unittest.TestCase):
    def setUp(self):
        root=Path(ROOT).resolve()
        spec=importlib.util.spec_from_file_location("fixture_backend",root/"tests/test_academy_internal.py")
        self.mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.mod)
        cls=self.mod.PostgresTests if DSN else self.mod.SQLiteTests
        self.f=cls("test_two_intervals_resume")
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.calls=[]
        f=self.f
        class ASGITransport:
            def post(self,action,data):
                r=f.post(action,data)
                if r.status_code!=200:raise BridgeError(r.json().get("detail","BRIDGE_UNAVAILABLE"),r.status_code in (403,404,409,415))
                return r.json()
        self.client=Client(ASGITransport())
    def execute(self,p,r):
        self.calls.append(r);return EvaluationReceipt("b"*64,128,"qwen-provider")
    def tick(self,**kw):
        args=dict(client=self.client,read_next_plan=lambda:Plan(**self.f.plan),
                  read_quota_envelope=self.f.quota,execute_one=self.execute,enabled=True)
        args.update(kw);return run_due(**args)
    def test_two_slots_across_separate_clients(self):
        self.assertEqual(self.tick()["status"],"assessment_pending")
        self.f.advance();self.client=Client(self.client.transport)
        self.assertEqual(self.tick()["status"],"assessment_pending")
        self.assertEqual(len(set(self.calls)),2)
        self.assertEqual(self.f.statuses(),[("assessment_pending",),("assessment_pending",)])
    def test_free_only_off_before_call(self):
        self.f.quota_patch={"freeQuotaOnly":False}
        self.assertEqual(self.tick()["status"],"blocked")
        self.assertEqual(self.calls,[]);self.assertEqual(self.f.statuses(),[])
    def test_free_only_revoked_after_reserve(self):
        n=0
        def read(nonce):
            nonlocal n
            n+=1
            if n==2:self.f.quota_patch={"freeQuotaOnly":False}
            return self.f.quota(nonce)
        self.assertEqual(self.tick(read_quota_envelope=read)["status"],"blocked")
        self.assertEqual(self.calls,[]);self.assertEqual(self.f.statuses(),[("cancelled",)])
    def test_unknown_blocks_next_slot(self):
        def lost(*args):raise TimeoutError("synthetic")
        self.assertEqual(self.tick(execute_one=lost)["status"],"blocked")
        self.f.advance()
        self.assertEqual(self.tick()["reason"],"UNRECONCILED_REQUEST")
        self.assertEqual(self.f.statuses(),[("unknown",)])
    def test_stop_after_reserve(self):
        n=0
        def q(nonce):
            nonlocal n
            n+=1
            if n==2:self.f.store.set_paused(self.f.binding)
            return self.f.quota(nonce)
        self.assertEqual(self.tick(read_quota_envelope=q)["status"],"blocked")
        self.assertEqual(self.calls,[]);self.assertEqual(self.f.statuses(),[("cancelled",)])
