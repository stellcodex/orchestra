"""Trusted coordinator lease store for retry-safe computation only."""
import secrets
import math
from hybrid_compute.queue import initialize

def claim(db, job_id, worker_id, now, ttl=120):
    if not worker_id or not math.isfinite(now) or not 0<ttl<=600:
        raise ValueError("Invalid lease")
    initialize(db)
    token=secrets.token_hex(32)
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS compute_leases (job_id TEXT PRIMARY KEY, worker_id TEXT NOT NULL, token TEXT NOT NULL, expires REAL NOT NULL)")
        db.execute("DELETE FROM compute_leases WHERE job_id=? AND expires<=?",(job_id,now))
        changed=db.execute("INSERT OR IGNORE INTO compute_leases SELECT id,?,?,? FROM compute_jobs WHERE id=? AND state='pending'",(worker_id,token,now+ttl,job_id)).rowcount
    return token if changed else None

def complete(db, job_id, worker_id, token, now):
    if not math.isfinite(now):
        raise ValueError("Invalid clock")
    with db:
        changed=db.execute("UPDATE compute_jobs SET state='completed' WHERE id=? AND state='pending' AND EXISTS (SELECT 1 FROM compute_leases WHERE job_id=? AND worker_id=? AND token=? AND expires>?)",(job_id,job_id,worker_id,token,now)).rowcount
        if changed:
            db.execute("DELETE FROM compute_leases WHERE job_id=?",(job_id,))
    return bool(changed)
