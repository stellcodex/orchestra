"""Local SQLite execution authority, isolated from the CAD S0–S7 state machine."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from runtime_app.manager_agents import CHECKLISTS

MAX_ATTEMPTS = 3
LEASE_SECONDS = 30
ACTIVE = ("awaiting_approval", "queued", "running", "retry")
STATES = (*ACTIVE, "completed", "rejected", "dead_letter")


class Conflict(Exception):
    pass


class Missing(Exception):
    pass


def json_text(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(prompt, tasks) -> str:
    return hashlib.sha256(json_text({"prompt": prompt, "tasks": tasks}).encode()).hexdigest()


def now_iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts is not None else None


class Queue:
    def __init__(self, path: Path | str, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS requests (
                    id TEXT PRIMARY KEY, actor TEXT NOT NULL, request_key TEXT NOT NULL,
                    prompt TEXT NOT NULL, digest TEXT NOT NULL, created REAL NOT NULL,
                    UNIQUE(actor, request_key)
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES requests(id),
                    department TEXT NOT NULL, action TEXT NOT NULL CHECK(action='prepare_brief'),
                    instruction TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN
                        ('awaiting_approval','queued','running','retry','completed','rejected','dead_letter')),
                    created REAL NOT NULL, updated REAL NOT NULL, available REAL NOT NULL,
                    attempt INTEGER NOT NULL DEFAULT 0, lease_until REAL, claim TEXT,
                    result TEXT, error TEXT, decision_by TEXT, reason TEXT
                );
                CREATE INDEX IF NOT EXISTS job_claim ON jobs(department,status,available,created);
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES jobs(id),
                    ts REAL NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS event_job ON events(job_id,seq);
            """)

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(str(self.path), timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=FULL")
            yield conn
        finally:
            conn.close()

    @contextmanager
    def tx(self):
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def event(self, conn, job_id, actor, event, detail=None):
        conn.execute("INSERT INTO events(job_id,ts,actor,event,detail) VALUES(?,?,?,?,?)",
                     (job_id, self.clock(), actor, event, json_text(detail or {})))

    @staticmethod
    def public(row):
        data = dict(row)
        data.pop("claim", None)
        if "result" in data:
            data["result"] = json.loads(data["result"]) if data["result"] else None
        for key in ("created", "updated", "available", "lease_until"):
            if key in data:
                data[key] = now_iso(data[key])
        return data

    def _request(self, conn, row):
        jobs = conn.execute("SELECT * FROM jobs WHERE request_id=? ORDER BY rowid", (row["id"],)).fetchall()
        return {"request_id": row["id"], "actor": row["actor"], "prompt": row["prompt"],
                "digest": row["digest"], "jobs": [self.public(job) for job in jobs]}

    def existing(self, actor, key, prompt):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM requests WHERE actor=? AND request_key=?", (actor, key)).fetchone()
            if row:
                if row["prompt"] != prompt:
                    raise Conflict("idempotency_key_conflict")
                return self._request(conn, row)
        return None

    def submit(self, actor, key, prompt, tasks):
        if not 1 <= len(tasks) <= 8 or any(t["department"] not in CHECKLISTS or t["action"] != "prepare_brief" for t in tasks):
            raise ValueError("invalid_plan")
        with self.tx() as conn:
            row = conn.execute("SELECT * FROM requests WHERE actor=? AND request_key=?", (actor, key)).fetchone()
            if row:
                if row["prompt"] != prompt:
                    raise Conflict("idempotency_key_conflict")
                return self._request(conn, row)
            request_id = str(uuid4())
            t = self.clock()
            digest = fingerprint(prompt, tasks)
            conn.execute("INSERT INTO requests VALUES(?,?,?,?,?,?)", (request_id, actor, key, prompt, digest, t))
            for task in tasks:
                job_id = str(uuid4())
                conn.execute("""INSERT INTO jobs(id,request_id,department,action,instruction,status,created,updated,available)
                                VALUES(?,?,?,?,?,'awaiting_approval',?,?,?)""",
                             (job_id, request_id, task["department"], task["action"], task["instruction"], t,t,t))
                self.event(conn, job_id, actor, "submitted", {"digest": digest})
            row = conn.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            return self._request(conn, row)

    def decide(self, job_id, actor, digest, approved, reason):
        with self.tx() as conn:
            row = conn.execute("""SELECT j.*,r.digest FROM jobs j JOIN requests r ON r.id=j.request_id
                                  WHERE j.id=?""", (job_id,)).fetchone()
            if not row:
                raise Missing("job_not_found")
            if not secrets.compare_digest(row["digest"], digest):
                raise Conflict("approval_digest_mismatch")
            if row["status"] != "awaiting_approval":
                raise Conflict("decision_already_made")
            status = "queued" if approved else "rejected"
            t = self.clock()
            conn.execute("UPDATE jobs SET status=?,updated=?,available=?,decision_by=?,reason=? WHERE id=?",
                         (status,t,t,actor,reason,job_id))
            self.event(conn, job_id, actor, "approved" if approved else "rejected", {"reason": reason, "digest": digest})
            return self.public(conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    def claim(self, department, actor):
        """Recover expired leases then atomically acquire one job in own department."""
        if department not in CHECKLISTS:
            raise ValueError("unknown_department")
        with self.tx() as conn:
            t = self.clock()
            expired = conn.execute("""SELECT id,attempt FROM jobs WHERE department=? AND status='running'
                                      AND lease_until<=?""", (department,t)).fetchall()
            for row in expired:
                status = "dead_letter" if row["attempt"] >= MAX_ATTEMPTS else "retry"
                conn.execute("""UPDATE jobs SET status=?,updated=?,available=?,lease_until=NULL,claim=NULL,
                                error='lease_expired' WHERE id=?""", (status,t,t,row["id"]))
                self.event(conn, row["id"], actor, "lease_expired", {"next": status})
            row = conn.execute("""SELECT * FROM jobs WHERE department=? AND status IN ('queued','retry')
                                  AND available<=? AND attempt<? ORDER BY created,rowid LIMIT 1""",
                               (department,t,MAX_ATTEMPTS)).fetchone()
            if not row:
                return None
            token = secrets.token_urlsafe(32)
            conn.execute("""UPDATE jobs SET status='running',attempt=attempt+1,updated=?,lease_until=?,claim=? WHERE id=?""",
                         (t,t+LEASE_SECONDS,token,row["id"]))
            self.event(conn, row["id"], actor, "claimed", {"attempt":row["attempt"]+1})
            return dict(conn.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone())

    def finish(self, job, actor, result=None, error=None):
        with self.tx() as conn:
            t = self.clock()
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job["id"],)).fetchone()
            if not row or row["status"] != "running" or row["claim"] != job["claim"] or row["lease_until"] <= t:
                raise Conflict("stale_claim")
            if error:
                status = "dead_letter" if row["attempt"] >= MAX_ATTEMPTS else "retry"
                available = t + min(2**row["attempt"], 30)
            else:
                status, available = "completed", t
            conn.execute("""UPDATE jobs SET status=?,updated=?,available=?,lease_until=NULL,claim=NULL,result=?,error=?
                            WHERE id=?""",
                         (status,t,available,json_text(result) if result is not None else None,error,job["id"]))
            self.event(conn, job["id"], actor, status, {"error":error} if error else {})
            return self.public(conn.execute("SELECT * FROM jobs WHERE id=?", (job["id"],)).fetchone())

    def report(self, actor, owner, limit=50, offset=0):
        where, params = ("", ()) if owner else ("WHERE r.actor=?", (actor,))
        with self.connection() as conn:
            conn.execute("BEGIN")
            counts = dict.fromkeys(STATES,0)
            for row in conn.execute(f"""SELECT j.status,COUNT(*) AS n FROM jobs j JOIN requests r ON r.id=j.request_id
                                      {where} GROUP BY j.status""",params):
                counts[row["status"]] = row["n"]
            rows = conn.execute(f"""SELECT j.*,r.actor AS requested_by,r.digest FROM jobs j
                                    JOIN requests r ON r.id=j.request_id {where}
                                    ORDER BY j.created DESC,j.rowid DESC LIMIT ? OFFSET ?""",(*params,limit,offset)).fetchall()
            return {"generated_at":now_iso(self.clock()),"counts":counts,"total":sum(counts.values()),
                    "limit":limit,"offset":offset,"jobs":[self.public(row) for row in rows],
                    "note":"Completed = yerel taslak hazır; dış sistem veya CAD başarısı anlamına gelmez."}

    def history(self, job_id, actor, owner):
        with self.connection() as conn:
            row = conn.execute("""SELECT r.actor FROM jobs j JOIN requests r ON r.id=j.request_id WHERE j.id=?""",
                               (job_id,)).fetchone()
            if not row or (not owner and row["actor"] != actor):
                raise Missing("job_not_found")
            return [{"seq":r["seq"],"time":now_iso(r["ts"]),"actor":r["actor"],"event":r["event"],
                     "detail":json.loads(r["detail"])}
                    for r in conn.execute("SELECT * FROM events WHERE job_id=? ORDER BY seq",(job_id,))]
