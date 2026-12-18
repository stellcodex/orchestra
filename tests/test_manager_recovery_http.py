"""Exercise the production planner HTTP client against a real loopback transport.

The planner response is a test fixture, not a real Stell AI service or CAD result.
"""
import json
import os
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from runtime_app.manager_agents import CHECKLISTS
from runtime_app.manager_queue import Queue
from runtime_app.manager_service import create_app


class HTTPRecoveryTests(unittest.TestCase):
    def test_disconnect_retry_restart_and_idempotency(self):
        prompt = "QA: rapor hazırla"
        planner_token = "test_planner_" + "x" * 40
        keys = {k: "test_" + "a" * 40 + k
                for k in ("owner", "operator", *("worker_" + d for d in CHECKLISTS))}
        calls = []
        plan = {"status": "proposed", "tasks": [
            {"department": "qa", "action": "prepare_brief", "instruction": prompt}
        ]}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.path, self.headers.get("Authorization"), request))
                if self.server.disconnect:
                    # Actual socket disconnect before a response, not mocked HTTPException.
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.connection.close()
                    return
                body = json.dumps(plan, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(
                ("127.0.0.1", 0), Handler) as server:
            server.disconnect = True
            thread = threading.Thread(target=server.serve_forever,
                                      kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ, {
                    "STELL_MANAGER_PLANNER_PORT": str(server.server_port),
                    "STELL_MANAGER_PLANNER_TOKEN": planner_token,
                }):
                    path = Path(tmp) / "queue.db"
                    queue = Queue(path)
                    owner = {"Authorization": "Bearer " + keys["owner"]}
                    worker = {"Authorization": "Bearer " + keys["worker_qa"]}
                    payload = {"prompt": prompt, "request_key": "retry_http_123"}
                    with TestClient(create_app(queue, keys)) as client:
                        response = client.post("/manager/v1/commands", json=payload, headers=owner)
                        self.assertEqual(response.status_code, 503, response.text)
                        self.assertEqual(queue.report("owner", True)["total"], 0)
                        server.disconnect = False
                        response = client.post("/manager/v1/commands", json=payload, headers=owner)
                        self.assertEqual(response.status_code, 200, response.text)
                        accepted = response.json()
                        self.assertEqual(accepted["status"], "accepted")
                        job_id = accepted["jobs"][0]["id"]
                        self.assertEqual(client.post("/manager/v1/worker/run-once",
                                                     headers=worker).json()["status"], "idle")
                        decision = client.post(
                            f"/manager/v1/jobs/{job_id}/decision", headers=owner,
                            json={"approved": True, "digest": accepted["digest"],
                                  "reason": "Test onayı"})
                        self.assertEqual(decision.status_code, 200, decision.text)

                    # Reopen the on-disk database in a fresh app. Existing request must
                    # not depend on planner availability or create a duplicate.
                    server.disconnect = True
                    with TestClient(create_app(Queue(path), keys)) as restarted:
                        repeated = restarted.post("/manager/v1/commands", json=payload,
                                                  headers=owner)
                        self.assertEqual(repeated.status_code, 200, repeated.text)
                        self.assertEqual(repeated.json()["request_id"], accepted["request_id"])
                        self.assertEqual(repeated.json()["jobs"][0]["id"], job_id)
                        finished = restarted.post("/manager/v1/worker/run-once", headers=worker)
                        self.assertEqual(finished.status_code, 200, finished.text)
                        self.assertEqual(finished.json()["status"], "completed")
                        self.assertFalse(finished.json()["result"]["verified"])
                        self.assertEqual(restarted.post("/manager/v1/worker/run-once",
                                                         headers=worker).json()["status"], "idle")
                        report = restarted.get("/manager/v1/report", headers=owner).json()
                        self.assertEqual(report["total"], 1)
                        self.assertEqual(report["counts"]["completed"], 1)
                        events = restarted.get(f"/manager/v1/jobs/{job_id}/history",
                                               headers=owner).json()["events"]
                        self.assertEqual([e["event"] for e in events],
                                         ["submitted", "approved", "claimed", "completed"])
                    self.assertEqual(calls, [
                        ("/manager/v1/plan", "Bearer " + planner_token, {"prompt": prompt}),
                        ("/manager/v1/plan", "Bearer " + planner_token, {"prompt": prompt}),
                    ])
            finally:
                server.shutdown()
                thread.join(timeout=5)
                self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
