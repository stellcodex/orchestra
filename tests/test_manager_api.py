import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from runtime_app.manager_agents import CHECKLISTS
from runtime_app.manager_queue import Queue
from runtime_app.manager_service import create_app, credentials


class APITests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.q=Queue(Path(self.tmp.name)/"queue.db")
        self.keys={k:("a"*40+k) for k in ("owner","operator",*("worker_"+d for d in CHECKLISTS))}
        self.prompt="QA: rapor hazırla"
        self.plan={"status":"proposed","tasks":[{"department":"qa","action":"prepare_brief","instruction":self.prompt}]}
        self.client=TestClient(create_app(self.q,self.keys,lambda _:self.plan))

    def headers(self,role):
        return {"Authorization":"Bearer "+self.keys[role]}

    def submit(self,role="owner",key="key_123456"):
        return self.client.post("/manager/v1/commands",json={"prompt":self.prompt,"request_key":key},headers=self.headers(role))

    def decision(self,req,role="owner",approved=True,digest=None):
        job=req["jobs"][0]["id"]
        return self.client.post(f"/manager/v1/jobs/{job}/decision",
             json={"approved":approved,"digest":digest or req["digest"],"reason":"kontrol edildi"},headers=self.headers(role))

    def run_worker(self,role):
        return self.client.post("/manager/v1/worker/run-once",headers=self.headers(role))

    def report(self,role):
        return self.client.get("/manager/v1/report",headers=self.headers(role))

    def test_auth_and_fail_closed_roles(self):
        self.assertEqual(self.client.get("/manager/v1/report").status_code,401)
        r=self.client.post("/manager/v1/commands",json={"prompt":self.prompt,"request_key":"key_123456"},
             headers={"Authorization":"Bearer fake","X-Role":"owner"})
        self.assertEqual(r.status_code,401)
        self.assertEqual(self.submit("worker_qa").status_code,403)
        self.assertEqual(self.report("worker_qa").status_code,403)
        self.assertEqual(self.run_worker("owner").status_code,403)
        self.assertEqual(self.run_worker("operator").status_code,403)

    def test_operator_cannot_approve_and_scope(self):
        own=self.submit("owner").json(); op=self.submit("operator").json()
        self.assertEqual(self.decision(op,"operator").status_code,403)
        self.assertEqual(self.report("operator").json()["total"],1)
        self.assertEqual(self.report("owner").json()["total"],2)
        path=f"/manager/v1/jobs/{own['jobs'][0]['id']}/history"
        self.assertEqual(self.client.get(path,headers=self.headers("operator")).status_code,404)

    def test_full_api_flow(self):
        req=self.submit().json(); self.assertEqual(req["status"],"accepted")
        self.assertEqual(self.submit().json()["request_id"],req["request_id"])
        self.assertEqual(self.run_worker("worker_qa").json()["status"],"idle")
        self.assertEqual(self.decision(req,digest="0"*64).status_code,409)
        self.assertEqual(self.decision(req).status_code,200)
        self.assertEqual(self.decision(req).status_code,409)
        self.assertEqual(self.run_worker("worker_web").json()["status"],"idle")
        job=self.run_worker("worker_qa").json()
        self.assertEqual(job["status"],"completed")
        self.assertFalse(job["result"]["verified"])
        self.assertEqual(self.report("owner").json()["counts"]["completed"],1)
        self.assertEqual(self.report("owner").json()["jobs"][0]["decision_by"],"owner")
        self.assertEqual(self.run_worker("worker_qa").json()["status"],"idle")

    def test_strict_models_reject_role_spoof_and_string_boolean(self):
        req=self.submit().json()
        self.assertEqual(self.client.post("/manager/v1/commands",json={"prompt":self.prompt,"request_key":"another123","role":"owner"},headers=self.headers("operator")).status_code,422)
        self.assertEqual(self.decision(req,approved="true").status_code,422)

    def test_planner_unavailable_and_bad_payload_create_no_job(self):
        def outage(_):
            raise HTTPException(503,"offline")
        client=TestClient(create_app(self.q,self.keys,outage))
        args={"json":{"prompt":self.prompt,"request_key":"key_123456"},"headers":self.headers("owner")}
        self.assertEqual(client.post("/manager/v1/commands",**args).status_code,503)
        for plan in ({"status":"proposed","tasks":[{"department":"qa","action":"shell","instruction":self.prompt}]},
                     {"status":"proposed","tasks":[{"department":"unknown","action":"prepare_brief","instruction":self.prompt}]},
                     {"status":"proposed","tasks":[{"department":"qa","action":"prepare_brief","instruction":"changed"}]},
                     {"status":"proposed","tasks":[]}):
            c=TestClient(create_app(self.q,self.keys,lambda _,p=plan:p))
            self.assertEqual(c.post("/manager/v1/commands",**args).status_code,502)
        self.assertEqual(self.q.report("owner",True)["total"],0)

    def test_clarification_no_jobs(self):
        c=TestClient(create_app(self.q,self.keys,lambda _:{"status":"clarification","reason":"Belirsiz","tasks":[]}))
        res=c.post("/manager/v1/commands",json={"prompt":self.prompt,"request_key":"key_123456"},headers=self.headers("owner"))
        self.assertEqual(res.json()["status"],"clarification")
        self.assertEqual(self.q.report("owner",True)["total"],0)

    def test_executor_failure_persists_retry_without_secret(self):
        def fail(_):
            raise RuntimeError("sensitive internal data")
        req=self.submit().json(); self.decision(req)
        c=TestClient(create_app(self.q,self.keys,lambda _:self.plan,executor=fail))
        res=c.post("/manager/v1/worker/run-once",headers=self.headers("worker_qa"))
        self.assertEqual(res.json()["status"],"retry")
        self.assertNotIn("sensitive",res.text)

    def test_duplicate_or_missing_tokens_rejected(self):
        with self.assertRaises(ValueError): credentials({"owner":"a"*40})
        keys=dict(self.keys); keys["owner"]=keys["operator"]
        with self.assertRaises(ValueError): credentials(keys)

if __name__=="__main__":
    unittest.main()
