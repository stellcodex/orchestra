import tempfile
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from runtime_app.manager_agents import dispatch
from runtime_app.manager_queue import Queue, Conflict, MAX_ATTEMPTS, LEASE_SECONDS


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"queue.db"
        self.time=1000
        self.q=Queue(self.path,clock=lambda:self.time)
        self.prompt="QA: rapor hazırla"
        self.tasks=[{"department":"qa","action":"prepare_brief","instruction":self.prompt}]

    def submit(self,key="test-key-123"):
        return self.q.submit("operator",key,self.prompt,self.tasks)

    def approved(self,key="test-key-123"):
        req=self.submit(key)
        jid=req["jobs"][0]["id"]
        self.q.decide(jid,"owner",req["digest"],True,"Onaylandı")
        return jid

    def test_requires_approval_and_wrong_department(self):
        req=self.submit()
        self.assertIsNone(self.q.claim("qa","worker_qa"))
        with self.assertRaises(Conflict):
            self.q.decide(req["jobs"][0]["id"],"owner","0"*64,True,"Onay")
        self.q.decide(req["jobs"][0]["id"],"owner",req["digest"],True,"Onay")
        self.assertIsNone(self.q.claim("cad3d","worker_cad3d"))
        claimed=self.q.claim("qa","worker_qa")
        self.assertEqual(claimed["status"],"running")
        result=self.q.finish(claimed,"worker_qa",result=dispatch(claimed))
        self.assertEqual(result["status"],"completed")
        self.assertFalse(result["result"]["verified"])
        self.assertNotIn("claim",result)
        self.assertIsNone(self.q.claim("qa","worker_qa"))

    def test_rejected_and_no_second_decision(self):
        req=self.submit(); jid=req["jobs"][0]["id"]
        self.q.decide(jid,"owner",req["digest"],False,"Reddedildi")
        self.assertIsNone(self.q.claim("qa","worker_qa"))
        with self.assertRaises(Conflict):
            self.q.decide(jid,"owner",req["digest"],True,"İkinci karar")
        self.assertEqual(self.q.report("owner",True)["counts"]["rejected"],1)

    def test_concurrent_idempotent_submit_and_payload_conflict(self):
        with ThreadPoolExecutor(8) as pool:
            rows=list(pool.map(lambda _:self.submit(),range(16)))
        self.assertEqual(len({r["request_id"] for r in rows}),1)
        self.assertEqual(self.q.report("owner",True)["total"],1)
        with self.assertRaises(Conflict):
            self.q.submit("operator","test-key-123","farklı",self.tasks)

    def test_concurrent_claim_only_one(self):
        self.approved()
        with ThreadPoolExecutor(8) as pool:
            claims=list(pool.map(lambda _:self.q.claim("qa","worker_qa"),range(16)))
        self.assertEqual(sum(c is not None for c in claims),1)

    def test_restart_lease_recovery_and_fencing(self):
        jid=self.approved()
        old=self.q.claim("qa","worker_qa")
        self.q=Queue(self.path,clock=lambda:self.time)
        self.assertIsNone(self.q.claim("qa","worker_qa"))
        self.time+=LEASE_SECONDS+1
        newer=self.q.claim("qa","worker_qa")
        self.assertEqual(newer["id"],jid)
        self.assertEqual(newer["attempt"],2)
        self.assertNotEqual(old["claim"],newer["claim"])
        with self.assertRaises(Conflict):
            self.q.finish(old,"worker_qa",result=dispatch(old))
        self.q.finish(newer,"worker_qa",result=dispatch(newer))
        self.assertEqual([x["event"] for x in self.q.history(jid,"owner",True)],
                         ["submitted","approved","claimed","lease_expired","claimed","completed"])

    def test_worker_process_exit_after_claim(self):
        jid=self.approved()
        script=("import os,sys; from runtime_app.manager_queue import Queue; "
                "q=Queue(sys.argv[1],clock=lambda:1000); "
                "assert q.claim('qa','worker_qa'); os._exit(17)")
        child=subprocess.run([sys.executable,"-c",script,str(self.path)], timeout=15)
        self.assertEqual(child.returncode,17)
        self.q=Queue(self.path,clock=lambda:self.time)
        self.assertEqual(self.q.report("owner",True)["counts"]["running"],1)
        self.time+=LEASE_SECONDS+1
        claimed=self.q.claim("qa","worker_qa")
        self.assertEqual(claimed["id"],jid)
        self.assertEqual(claimed["attempt"],2)
        self.assertEqual(self.q.finish(claimed,"worker_qa",result=dispatch(claimed))["status"],"completed")

    def test_retry_backoff_and_dead_letter(self):
        self.approved()
        for attempt in range(1,MAX_ATTEMPTS+1):
            claimed=self.q.claim("qa","worker_qa")
            self.assertEqual(claimed["attempt"],attempt)
            result=self.q.finish(claimed,"worker_qa",error="draft_generation_failed")
            self.assertEqual(result["status"],"dead_letter" if attempt==MAX_ATTEMPTS else "retry")
            self.assertIsNone(self.q.claim("qa","worker_qa"))
            self.time+=60
        self.assertIsNone(self.q.claim("qa","worker_qa"))
        self.assertEqual(self.q.report("owner",True)["counts"]["dead_letter"],1)

    def test_expired_final_attempt_dead_letter(self):
        self.approved()
        for _ in range(MAX_ATTEMPTS):
            self.assertIsNotNone(self.q.claim("qa","worker_qa"))
            self.time+=LEASE_SECONDS+1
        self.assertIsNone(self.q.claim("qa","worker_qa"))
        self.assertEqual(self.q.report("owner",True)["counts"]["dead_letter"],1)

    def test_atomicity_on_event_failure(self):
        old=self.q.event
        self.q.event=lambda *a,**b: (_ for _ in ()).throw(RuntimeError("injected failure"))
        with self.assertRaises(RuntimeError):
            self.submit()
        self.q.event=old
        self.assertEqual(self.q.report("owner",True)["total"],0)
        self.assertEqual(len(self.submit()["jobs"]),1)

    def test_all_departments_produce_unverified_drafts(self):
        from runtime_app.manager_agents import CHECKLISTS
        for d in CHECKLISTS:
            result=dispatch({"department":d,"action":"prepare_brief","instruction":"rapor"})
            self.assertFalse(result["verified"])
            self.assertEqual(result["department"],d)
            self.assertTrue(result["checklist"])
        with self.assertRaises(ValueError):
            dispatch({"department":"qa","action":"shell","instruction":"test"})

if __name__=="__main__":
    unittest.main()
