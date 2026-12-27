"""Cross-source integration: real historical SQLite checkpoint, exact backend
API/store and Orchestra client, with synthetic model/keys/quota only."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from contextlib import closing
from runtime_app.lib.academy_bridge_client import BridgeError,Client,LOCAL
import test_academy_bridge_e2e as wire_fixture

ROOT=os.environ.get("ACADEMY_BACKEND_TEST_ROOT")
FOUNDATION=os.environ.get("ACADEMY_FOUNDATION_TEST_ROOT")
DSN=os.environ.get("ACADEMY_TEST_POSTGRES_DSN")


@unittest.skipUnless(ROOT and FOUNDATION,"explicit pinned backend and Foundation test sources required")
class FoundationPortTests(unittest.TestCase):
    def setUp(self):
        # Reuse the exact backend fixture without inheriting its test cases.
        self.wire=wire_fixture.Tests("test_two_slots_across_separate_clients")
        self.wire.setUp();self.addCleanup(self.wire.doCleanups)
        self.f=self.wire.f
        from academy_runner import foundation_step as core
        from academy_runner.foundation_checkpoint import save
        from academy_runner.foundation_exam import CASES
        from runtime_app.lib.academy_foundation_port import FoundationPort
        self.core=core;self.Port=FoundationPort;self.answers={r[0]:r[-1] for r in CASES}
        self.binding=core.Binding(self.f.binding.session_id,self.f.binding.model_digest)
        # Test fixture control must match the authentic exam version (not reset).
        old=self.f.binding
        self.f.binding=replace(old,exam_version=self.binding.exam_version)
        self.f.bridge.binding=self.f.binding
        with closing(self.f.connect()) as db:
            cur=db.cursor();cur.execute(self.f.store._sql("UPDATE academy_execution_control SET exam_version=%s WHERE account_scope=%s"),
                                        (self.binding.exam_version,old.account_scope));db.commit()
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"fixture.sqlite"
        with closing(self.connect()) as db:
            save(db,self.binding.session_id,self.binding.model_digest,self.binding.exam_version,{"p1":"B"})
            core.prepare_evidence_schema(db,self.binding)
        self.calls=[];self.actions=[];self.mode=None
        self.transport=self.wire.client.transport
        owner=self
        class Transport:
            def post(self,action,data):
                owner.actions.append(action)
                if owner.mode=="finish_before_commit" and action=="finish":
                    raise BridgeError("BRIDGE_UNAVAILABLE")
                r=owner.transport.post(action,data)
                if owner.mode=="finish_after_commit" and action=="finish":
                    raise BridgeError("BRIDGE_UNAVAILABLE")
                if owner.mode=="bad_ack" and action=="local_ack":
                    return {**r,"evidence_sha256":"0"*64}
                return r
        self.client=Client(Transport())
        self.port=self.new_port()
        self.f.plan=self.port.read_next_plan().wire()

    def connect(self):return sqlite3.connect(self.path,timeout=2)
    def candidate(self,prompt):
        self.calls.append(prompt)
        questions=json.loads(prompt)["questions"]
        self.assertEqual(len(questions),1 if len(self.calls)==1 else 2)
        return json.dumps({q["id"]:self.answers[q["id"]] for q in questions})
    def new_port(self,**kwargs):
        options=dict(client=self.client,connect=self.connect,binding=self.binding,
                     read_model_digest=lambda:self.binding.model_digest,candidate=self.candidate)
        options.update(kwargs);return self.Port(**options)
    def tick(self):return self.port.tick(read_quota_envelope=self.f.quota,enabled=True)
    def saved(self):
        with closing(self.connect()) as db:
            return json.loads(db.execute("SELECT answers FROM foundation_checkpoints").fetchone()[0])
    def pending(self):
        with closing(self.connect()) as db:return self.core.pending_attempt(db,self.binding)
    def test_actual_port_two_intervals(self):
        result=self.tick()
        self.assertEqual(result["status"],"progress_recorded")
        self.assertEqual(self.saved(),{"p1":"B","p2":"A"})
        self.assertEqual(self.actions,["challenge","reserve","challenge","begin","local_authorize","local_authorize","finish","local_ack"])
        self.assertEqual(self.f.ledger(),[(LOCAL,0,4096,"assessment_pending")])
        self.f.at+=600000;self.port=self.new_port()
        self.f.plan=self.port.read_next_plan().wire()
        self.assertEqual(self.tick()["status"],"progress_recorded")
        self.assertEqual(len(self.calls),2)
        self.assertEqual(len(self.saved()),4)
    def test_finish_response_lost_after_backend_commit(self):
        self.mode="finish_after_commit"
        self.assertEqual(self.tick()["reason"],"RECONCILIATION_REQUIRED")
        self.assertEqual(self.saved(),{"p1":"B"});self.assertEqual(self.pending()["status"],"staged")
        self.assertEqual(self.f.ledger(),[(LOCAL,0,4096,"assessment_pending")])
        self.mode=None;self.port=self.new_port();self.actions.clear()
        self.assertEqual(self.tick()["status"],"progress_recorded")
        self.assertEqual(self.actions,["local_ack"]);self.assertEqual(len(self.calls),1)
        self.assertEqual(self.saved(),{"p1":"B","p2":"A"})
    def test_lost_before_finish_commit_never_replays(self):
        self.mode="finish_before_commit"
        self.assertEqual(self.tick()["reason"],"RECONCILIATION_REQUIRED")
        self.assertEqual(self.f.statuses(),[("unknown",)])
        self.mode=None;self.port=self.new_port();self.actions.clear()
        self.assertEqual(self.tick()["reason"],"RECONCILIATION_REQUIRED")
        self.assertEqual(self.actions,["local_ack"]);self.assertEqual(len(self.calls),1)
        self.assertEqual(self.saved(),{"p1":"B"})
    def test_bogus_ack_never_advances(self):
        self.mode="bad_ack"
        self.assertEqual(self.tick()["reason"],"RECONCILIATION_REQUIRED")
        self.assertEqual(self.saved(),{"p1":"B"})
        self.assertEqual(self.pending()["status"],"staged")
        self.mode=None;self.port=self.new_port()
        self.assertEqual(self.tick()["status"],"progress_recorded")
        self.assertEqual(len(self.calls),1)
    def test_quota_expired_before_begin(self):
        n=0
        def read(nonce):
            nonlocal n
            n+=1
            if n==2:self.f.quota_patch={"remaining":0}
            return self.f.quota(nonce)
        result=self.port.tick(read_quota_envelope=read,enabled=True)
        self.assertEqual(result["status"],"blocked")
        self.assertEqual(self.calls,[]);self.assertEqual(self.saved(),{"p1":"B"})
        self.assertEqual(self.f.statuses(),[("cancelled",)])
    def test_original_digest_mismatch_no_inference(self):
        self.port=self.new_port(read_model_digest=lambda:"0"*64)
        self.assertEqual(self.tick()["status"],"blocked")
        self.assertEqual(self.calls,[]);self.assertEqual(self.saved(),{"p1":"B"})
        self.assertEqual(self.f.statuses(),[("unknown",)])
    def test_pause_between_backend_begin_and_local_call(self):
        original=self.client.transport
        f=self.f
        class PauseTransport:
            def post(self,action,data):
                r=original.post(action,data)
                if action=="begin":f.store.set_paused(f.binding)
                return r
        self.client=Client(PauseTransport());self.port=self.new_port()
        self.assertEqual(self.tick()["status"],"blocked")
        self.assertEqual(self.calls,[]);self.assertEqual(self.saved(),{"p1":"B"})
    def test_existing_session_missing_stops_without_new_record(self):
        with closing(self.connect()) as db:
            db.execute("DELETE FROM foundation_checkpoints");db.commit()
        self.assertEqual(self.tick()["reason"],"RECONCILIATION_REQUIRED")
        self.assertEqual(self.actions,[]);self.assertEqual(self.calls,[])
        with closing(self.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM foundation_checkpoints").fetchone()[0],0)
    def test_ack_after_pause_only_reconciles(self):
        self.mode="finish_after_commit"
        self.assertEqual(self.tick()["reason"],"RECONCILIATION_REQUIRED")
        self.f.store.set_paused(self.f.binding)
        self.mode=None;self.port=self.new_port();self.actions.clear()
        self.assertEqual(self.tick()["status"],"progress_recorded")
        self.assertEqual(self.actions,["local_ack"]);self.assertEqual(len(self.calls),1)
        self.f.plan=self.port.read_next_plan().wire()
        self.assertEqual(self.tick()["status"],"blocked")
        self.assertEqual(len(self.calls),1)
    def test_disabled_no_mutation_or_model_calls(self):
        self.assertEqual(self.port.tick(read_quota_envelope=self.f.quota)["reason"],"DISABLED")
        self.assertEqual(self.actions,[]);self.assertEqual(self.calls,[]);self.assertIsNone(self.pending())
