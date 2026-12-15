"""SQLite queue baseline. Trusted coordinator only; no remote execution."""
import sqlite3
import json

def initialize(db):
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS compute_jobs (id TEXT PRIMARY KEY, capability TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending')")

def enqueue(db, job_id, capability, payload):
    if not isinstance(job_id,str) or not job_id or len(job_id)>128 or not isinstance(capability,str) or not capability or len(capability)>128:
        raise ValueError("Invalid job identity")
    raw=json.dumps(payload,sort_keys=True,allow_nan=False)
    if len(raw.encode("utf-8"))>65536:
        raise ValueError("Payload too large")
    initialize(db)
    with db:
        db.execute("INSERT OR IGNORE INTO compute_jobs(id,capability,payload) VALUES (?,?,?)",(job_id,capability,raw))
        row=db.execute("SELECT capability,payload,state FROM compute_jobs WHERE id=?",(job_id,)).fetchone()
        if tuple(row[:2])!=(capability,raw):
            raise ValueError("Job identity conflict")
        return row[2]

def pending(db, limit=20):
    if type(limit) is not int or not 1<=limit<=100:
        raise ValueError("Invalid limit")
    initialize(db)
    return [{"id":r[0],"capability":r[1],"payload":json.loads(r[2])} for r in db.execute("SELECT id,capability,payload FROM compute_jobs WHERE state='pending' ORDER BY rowid LIMIT ?",(limit,))]
