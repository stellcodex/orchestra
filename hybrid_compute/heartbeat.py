"""Renew only an existing, unexpired lease using coordinator time."""
import math

def renew(db, job_id, worker_id, token, now, ttl=120):
    if not math.isfinite(now) or not math.isfinite(ttl) or not 0<ttl<=600:
        raise ValueError("Invalid lease timing")
    with db:
        changed=db.execute(
            "UPDATE compute_leases SET expires=MAX(expires,?) WHERE job_id=? AND worker_id=? AND token=? AND expires>? AND EXISTS (SELECT 1 FROM compute_jobs WHERE id=? AND state='pending')",
            (now+ttl,job_id,worker_id,token,now,job_id)).rowcount
    return bool(changed)
