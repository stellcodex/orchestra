"""Review-only wiring to the original Foundation checkpoint implementation.

The caller provides an explicitly reviewed source package, existing database
connection factory, measured immutable local-model identity and bounded local
candidate. No imports from a remote service, automatic migration, new session,
scheduler, provider access, credential creation or certification here.
"""
from contextlib import closing
from academy_runner import foundation_step as foundation
from runtime_app.lib.academy_bridge_client import (Client, Plan, EvaluationReceipt,
                                                  LOCAL, BridgeError, require, run_due)


class FoundationPort:
    def __init__(self, *, client:Client, connect, binding, read_model_digest, candidate):
        binding.validate()
        self.client=client
        self.connect=connect
        self.binding=binding
        self.read_model_digest=read_model_digest
        self.candidate=candidate

    @staticmethod
    def _to_wire(plan):
        if plan is None:return None
        require(type(plan) is foundation.Plan,"PLAN_UNAVAILABLE")
        return Plan(plan.step_id,plan.checkpoint_digest,plan.stage,LOCAL)

    @staticmethod
    def _to_foundation(plan):
        require(type(plan) is Plan and plan.execution_kind==LOCAL,"EVIDENCE_KIND_MISMATCH")
        plan.wire()
        return foundation.Plan(plan.step_id,plan.checkpoint_digest,plan.stage)

    def _authorize(self,binding,plan,rid,phase,evidence_sha=None):
        require(binding==self.binding,"SESSION_BINDING_CHANGED")
        p=self._to_wire(plan)
        if phase=="begin" and evidence_sha is None:
            self.client.local_authorize(p,rid,binding.wire())
        elif phase=="accept" and evidence_sha is not None:
            self.client.local_ack(p,rid,binding.wire(),evidence_sha)
        else:return False
        # True is derived only from successful exact authenticated wire
        # response; no caller-supplied approval flag is accepted.
        return True

    def read_next_plan(self):
        with closing(self.connect()) as db:
            return self._to_wire(foundation.read_next_plan(db,self.binding))

    def execute_one(self,plan,rid):
        with closing(self.connect()) as db:
            receipt=foundation.execute_one(db,self.binding,self._to_foundation(plan),rid,
                authorize=self._authorize,read_model_digest=self.read_model_digest,candidate=self.candidate)
        require(type(receipt) is foundation.Receipt and receipt.reservation==rid
                and receipt.kind==LOCAL and receipt.provider_tokens==0 and receipt.certified is False
                and receipt.status=="assessment_pending","EVALUATION_UNVERIFIED")
        return EvaluationReceipt(receipt.evidence_sha256,0,LOCAL)

    def accept_finished(self,plan,rid,receipt):
        require(type(receipt) is EvaluationReceipt and receipt.execution_kind==LOCAL
                and receipt.actual_tokens==0,"EVIDENCE_KIND_MISMATCH")
        with closing(self.connect()) as db:
            return foundation.accept_staged(db,self.binding,self._to_foundation(plan),
                foundation.Receipt(rid,receipt.evidence_sha256),authorize=self._authorize)

    def reconcile_staged(self):
        """Read-only backend lookup followed by one local commit; no model call.

        If a crash left a merely attempted/unknown reservation, or the backend
        cannot prove matching committed evidence, stop for owner reconciliation.
        This never resends finish, starts a new evaluation, or overrides pause.
        """
        try:
            with closing(self.connect()) as db:
                pending=foundation.pending_attempt(db,self.binding)
                if pending is None:return {"status":"no_pending"}
                if pending["status"]!="staged" or pending["receipt"] is None:
                    return {"status":"blocked","reason":"RECONCILIATION_REQUIRED"}
                result=foundation.accept_staged(db,self.binding,pending["plan"],
                                               pending["receipt"],authorize=self._authorize)
            require(result["certified"] is False and result["status"]=="progress_recorded","EVALUATION_UNVERIFIED")
            return {"status":"progress_recorded","reservation":pending["reservation"]}
        except Exception:
            return {"status":"blocked","reason":"RECONCILIATION_REQUIRED"}

    def tick(self,*,read_quota_envelope,enabled=False):
        """One existing Orchestra tick, not a loop or a new scheduler."""
        if enabled is not True:return {"status":"blocked","reason":"DISABLED"}
        # A prior interrupted stage is reconciled instead of doing new work
        # on this invocation. Even successful reconciliation never dispatches.
        result=self.reconcile_staged()
        if result["status"]!="no_pending":return result
        return run_due(client=self.client,read_next_plan=self.read_next_plan,
                       read_quota_envelope=read_quota_envelope,execute_one=self.execute_one,
                       after_finish=self.accept_finished,enabled=True)
