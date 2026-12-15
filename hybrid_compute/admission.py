"""Pure execution routing policy; no remote calls or resource provisioning."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Worker:
    worker_id: str
    capabilities: frozenset
    available_ram_mb: int
    busy: bool
    trusted: bool
    zero_cost: bool

def select_worker(workers, capability, required_ram_mb):
    if type(required_ram_mb) is not int or required_ram_mb < 0:
        raise ValueError("Invalid RAM requirement")
    eligible = [w for w in workers if w.trusted is True and w.zero_cost is True
                and w.busy is False and capability in w.capabilities
                and w.available_ram_mb >= required_ram_mb]
    return min(eligible,key=lambda w:(-w.available_ram_mb,w.worker_id),default=None)
