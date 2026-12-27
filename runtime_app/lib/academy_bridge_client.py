"""Orchestra-side client for the existing backend Academy execution authority.
No provider calls or new scheduler. The only external transport is the
explicitly provisioned private TLS backend, never a user-supplied URL.
"""
from __future__ import annotations
from dataclasses import dataclass
import json
import re
import ssl
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPSHandler, HTTPRedirectHandler, ProxyHandler
from urllib.error import HTTPError
from typing import Callable

ACTIONS=frozenset(("challenge","reserve","begin","finish","abort"))
HEX32=re.compile(r"^[a-f0-9]{32}$")
HEX64=re.compile(r"^[a-f0-9]{64}$")
ID=re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
CODE=re.compile(r"^[A-Z_]{1,64}$")
MAX_BODY=32768


class BridgeError(Exception):
    def __init__(self,code,definitive=False):
        self.code=code
        self.definitive=definitive
        super().__init__(code)


def require(ok,code):
    if not ok:raise BridgeError(code)


def dec(raw):
    require(isinstance(raw,bytes) and len(raw)<=MAX_BODY,"BRIDGE_BODY_LIMIT")
    def unique(pairs):
        out={}
        for k,v in pairs:
            require(k not in out,"BRIDGE_RESPONSE_INVALID");out[k]=v
        return out
    try:return json.loads(raw.decode("utf-8"),object_pairs_hook=unique,
                          parse_constant=lambda _:(_ for _ in ()).throw(BridgeError("BRIDGE_RESPONSE_INVALID")))
    except BridgeError:raise
    except Exception:raise BridgeError("BRIDGE_RESPONSE_INVALID") from None


def safe_code(value):
    return value if isinstance(value,str) and CODE.fullmatch(value) else "BRIDGE_REJECTED"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


class PrivateTLS:
    def __init__(self,base_url,token):
        require(isinstance(base_url,str),"BRIDGE_NOT_CONFIGURED")
        try:u=urlsplit(base_url)
        except Exception:raise BridgeError("BRIDGE_NOT_CONFIGURED") from None
        require(u.scheme=="https" and bool(u.hostname) and not u.username and not u.password
                and not u.query and not u.fragment and u.path.rstrip("/")=="/api/v1/internal/academy",
                "PRIVATE_TLS_REQUIRED")
        require(isinstance(token,str) and HEX64.fullmatch(token),"BRIDGE_NOT_CONFIGURED")
        self.base=base_url.rstrip("/")
        self.token=token
        # No proxy inherited from environment, no redirects, system trust store.
        self.opener=build_opener(ProxyHandler({}),HTTPSHandler(context=ssl.create_default_context()),NoRedirect())

    def post(self,action,data):
        require(action in ACTIONS,"UNKNOWN_ACTION")
        try:raw=json.dumps(data,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
        except Exception:raise BridgeError("BRIDGE_REQUEST_INVALID") from None
        require(len(raw)<=MAX_BODY,"BRIDGE_BODY_LIMIT")
        request=Request(self.base+"/"+action,data=raw,method="POST",
                        headers={"Content-Type":"application/json","Accept":"application/json",
                                 "X-Academy-Token":self.token})
        try:
            with self.opener.open(request,timeout=8) as response:
                require(response.status==200,"BRIDGE_RESPONSE_INVALID")
                return dec(response.read(MAX_BODY+1))
        except HTTPError as exc:
            # 409 is a definitive authenticated rejection at the target.
            # Treat timeouts, redirects and 5xx as uncertain, never replay.
            if exc.code==409:
                try:
                    body=dec(exc.read(MAX_BODY+1));code=safe_code(body.get("detail")) if isinstance(body,dict) else "BRIDGE_REJECTED"
                except Exception:code="BRIDGE_REJECTED"
                raise BridgeError(code,definitive=True) from None
            if exc.code in (403,404,415):
                raise BridgeError("BRIDGE_REJECTED",definitive=True) from None
            raise BridgeError("BRIDGE_UNAVAILABLE") from None
        except BridgeError:raise
        except Exception:raise BridgeError("BRIDGE_UNAVAILABLE") from None


@dataclass(frozen=True)
class Plan:
    step_id:str
    checkpoint_digest:str
    stage:str
    def wire(self):
        require(isinstance(self.step_id,str) and ID.fullmatch(self.step_id)
                and isinstance(self.checkpoint_digest,str) and HEX64.fullmatch(self.checkpoint_digest)
                and self.stage in ("foundation","specialist"),"INVALID_PLAN")
        return dict(step_id=self.step_id,checkpoint_digest=self.checkpoint_digest,stage=self.stage)


@dataclass(frozen=True)
class EvaluationReceipt:
    evidence_sha256:str
    actual_tokens:int
    def wire(self):
        require(isinstance(self.evidence_sha256,str) and HEX64.fullmatch(self.evidence_sha256)
                and type(self.actual_tokens) is int and 0<self.actual_tokens<=4096,"EVALUATION_UNVERIFIED")
        return dict(evidence_sha256=self.evidence_sha256,actual_tokens=self.actual_tokens)


class Client:
    def __init__(self,transport):
        self.transport=transport
    def response(self,action,payload,keys):
        row=self.transport.post(action,payload)
        require(type(row) is dict and set(row)==set(keys),"BRIDGE_RESPONSE_INVALID")
        return row
    def challenge(self,plan,phase,rid=None):
        n=self.response("challenge",dict(plan=plan.wire(),phase=phase,reservation=rid),("nonce",))["nonce"]
        require(isinstance(n,str) and HEX32.fullmatch(n),"BRIDGE_RESPONSE_INVALID")
        return n
    def reserve(self,plan,nonce,envelope):
        rid=self.response("reserve",dict(plan=plan.wire(),nonce=nonce,quota_envelope=envelope),("reservation",))["reservation"]
        require(isinstance(rid,str) and HEX64.fullmatch(rid),"BRIDGE_RESPONSE_INVALID")
        return rid
    def begin(self,plan,rid,nonce,envelope):
        row=self.response("begin",dict(plan=plan.wire(),reservation=rid,nonce=nonce,quota_envelope=envelope),("status",))
        require(row["status"]=="inflight","BRIDGE_RESPONSE_INVALID")
    def finish(self,rid,receipt):
        row=self.response("finish",dict(reservation=rid,**receipt.wire()),("status",))
        require(row["status"]=="assessment_pending","BRIDGE_RESPONSE_INVALID")
    def abort(self,rid,uncertain):
        row=self.response("abort",dict(reservation=rid,uncertain=uncertain),("status",))
        require(row["status"]=="recorded","BRIDGE_RESPONSE_INVALID")


def run_due(*,client:Client,read_next_plan:Callable,read_quota_envelope:Callable,
            execute_one:Callable,enabled=False):
    """Execute at most ONE reviewed evaluation per external scheduler tick.
    The backend independently owns admission, quota signature and reservation.
    No auto-loop, no direct DB, no model API key, no fallback or auto-retry.
    The trusted executor must itself implement one bounded model invocation
    and an independent assessment receipt; this client never certifies learning.
    """
    if enabled is not True:return {"status":"blocked","reason":"DISABLED"}
    rid=None
    reservation_attempted=False
    begin_attempted=False
    try:
        p=read_next_plan()
        require(type(p) is Plan,"PLAN_UNAVAILABLE");p.wire()
        n=client.challenge(p,"reserve")
        e=read_quota_envelope(n)
        reservation_attempted=True
        try:rid=client.reserve(p,n,e)
        except BridgeError as exc:
            if exc.definitive:reservation_attempted=False
            raise
        require(read_next_plan()==p,"CHECKPOINT_CHANGED")
        n=client.challenge(p,"begin",rid)
        e=read_quota_envelope(n)
        begin_attempted=True
        try:client.begin(p,rid,n,e)
        except BridgeError as exc:
            if exc.definitive:begin_attempted=False
            raise
        receipt=execute_one(p,rid)
        require(type(receipt) is EvaluationReceipt,"EVALUATION_UNVERIFIED")
        client.finish(rid,receipt)
        return {"status":"assessment_pending","reservation":rid}
    except Exception as exc:
        code=safe_code(getattr(exc,"code",None))
        if rid is None and reservation_attempted:
            # The server may have committed a reservation; never blindly replay.
            return {"status":"blocked","reason":"RECONCILIATION_REQUIRED"}
        if rid is not None:
            try:client.abort(rid,begin_attempted)
            except Exception:return {"status":"blocked","reason":"RECONCILIATION_REQUIRED"}
        return {"status":"blocked","reason":code}
