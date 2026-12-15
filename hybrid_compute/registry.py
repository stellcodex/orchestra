"""Coordinator-side registry. Caller must authenticate worker identity."""
import math
import time
from hybrid_compute.admission import Worker

class Registry:
    def __init__(self, approved):
        # Operator-provided mapping: worker ID -> allowed capabilities.
        self.approved = {k:frozenset(v) for k,v in approved.items()}
        self.reports = {}

    def report(self, authenticated_id, ram_mb, cpu_percent, busy, now=None):
        now = time.monotonic() if now is None else now
        if authenticated_id not in self.approved:
            raise PermissionError("Unknown worker")
        if (type(ram_mb) is not int or ram_mb < 0 or
            not math.isfinite(cpu_percent) or not 0 <= cpu_percent <= 100 or
            type(busy) is not bool or not math.isfinite(now)):
            raise ValueError("Invalid resource report")
        previous = self.reports.get(authenticated_id)
        if previous and now < previous[0]:
            raise ValueError("Stale report")
        self.reports[authenticated_id] = (now, ram_mb, cpu_percent, busy)

    def available(self, now=None):
        now = time.monotonic() if now is None else now
        if not math.isfinite(now):
            raise ValueError("Invalid clock")
        return [Worker(wid, self.approved[wid], ram, busy or cpu >= 60, True, True)
                for wid,(stamp,ram,cpu,busy) in self.reports.items()
                if wid in self.approved and 0 <= now-stamp <= 30]
