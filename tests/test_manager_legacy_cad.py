"""Regression on legacy Orchestra code with a fake backend, not a live CAD conversion."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from fastapi import HTTPException

MAIN=Path(__file__).resolve().parents[1]/"runtime_app"/"main.py"
FID="11111111-2222-4333-8444-555555555555"


@unittest.skipUnless(MAIN.exists(),"Existing Orchestra main.py not included in standalone package")
class LegacyCADTests(unittest.TestCase):
    def setUp(self):
        def module(name,**exports):
            m=types.ModuleType(name);m.__dict__.update(exports);return m
        self.file={"file_id":FID,"status":"ready","meta":{"dfm_findings":{"status_gate":"PASS"}}}
        self.session={"session_id":"session-1","state":"S0","notes":None}
        self.decision={"rule_version":"v1","mode":"brep","confidence":.9,"conflict_flags":[]}
        def save(data):
            self.session.update(data); self.session["session_id"]="session-1"
            return dict(self.session)
        stubs={
            "runtime_app.lib.backend_client":module("runtime_app.lib.backend_client",
                get_file_context=lambda *a,**kw:dict(self.file),get_session_by_file=lambda _:dict(self.session),
                get_session_by_id=lambda _:dict(self.session),upsert_session=save),
            "runtime_app.lib.ids":module("runtime_app.lib.ids",normalize_scx_id=lambda x:"scx_"+x),
            "runtime_app.lib.stell_ai_client":module("runtime_app.lib.stell_ai_client",request_decision=lambda _:dict(self.decision)),
        }
        spec=importlib.util.spec_from_file_location("legacy_orchestra_main",MAIN)
        self.main=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules,stubs):
            spec.loader.exec_module(self.main)
        self.client=TestClient(self.main.app)

    def test_legacy_flow_and_approval_gate(self):
        self.file["status"]="processing"
        r=self.client.post("/files/sync",json={"file_id":FID})
        self.assertEqual(r.json()["state"],"S0")
        self.file["status"]="ready"
        self.file["meta"]["dfm_findings"]["status_gate"]="NEEDS_APPROVAL"
        r=self.client.post("/files/sync",json={"file_id":FID})
        self.assertEqual(r.json()["state"],"S5")
        self.assertTrue(r.json()["approval_required"])
        r=self.client.post("/sessions/approve",json={"session_id":"session-1","reason":"Reviewed"})
        self.assertEqual(r.json()["state"],"S6")

    def test_legacy_ready_share_and_state_order(self):
        self.file["active_share_exists"]=True
        r=self.client.post("/files/sync",json={"file_id":FID})
        self.assertEqual(r.json()["state"],"S7")
        self.assertEqual(self.main._transition_path("S0","S7"),["S1","S2","S3","S4","S5","S6","S7"])
        with self.assertRaises(HTTPException):
            self.main._transition_path("S7","S3")
        paths={route.path for route in self.main.app.routes}
        self.assertTrue({"/health","/files/sync","/sessions/start","/sessions/decision","/sessions/required-inputs",
                         "/sessions/input","/sessions/advance","/sessions/approve"}<=paths)
        self.assertNotIn("/manager/v1/commands",paths)

if __name__=="__main__":
    unittest.main()
