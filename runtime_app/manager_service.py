"""Opt-in local execution service, separate process from Orchestra's CAD app."""
from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
from dataclasses import dataclass
from typing import Annotated, Callable, Literal
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, ValidationError

from runtime_app.manager_agents import CHECKLISTS, dispatch
from runtime_app.manager_queue import Conflict, Missing, Queue


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Submit(StrictModel):
    prompt: StrictStr = Field(min_length=2, max_length=2000)
    request_key: StrictStr = Field(pattern=r"^[a-zA-Z0-9_-]{8,128}$")


class Task(StrictModel):
    department: StrictStr
    action: Literal["prepare_brief"]
    instruction: StrictStr = Field(min_length=2, max_length=500)


class Decision(StrictModel):
    approved: StrictBool
    digest: StrictStr = Field(pattern=r"^[0-9a-f]{64}$")
    reason: StrictStr = Field(min_length=2, max_length=500)


@dataclass(frozen=True)
class Principal:
    id: str
    role: str
    department: str | None = None


def credentials(keys: dict):
    """Only trusted local configuration assigns principals. No role/body headers."""
    if not isinstance(keys, dict):
        raise ValueError("invalid_credentials")
    principals = {"owner": Principal("owner", "owner"), "operator": Principal("operator", "operator")}
    principals.update({"worker_" + d: Principal("worker_" + d,"worker",d) for d in CHECKLISTS})
    if set(keys) != set(principals):
        raise ValueError("owner, operator and all department worker credentials required")
    tokens = list(keys.values())
    if any(not isinstance(t,str) or len(t)<32 or len(t)>256 or not re.fullmatch(r"[A-Za-z0-9_-]+",t) for t in tokens) or len(set(tokens)) != len(tokens):
        raise ValueError("credentials must be distinct strong ASCII tokens")
    return [(keys[name], principal) for name, principal in principals.items()]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def planner_client(prompt: str):
    port = int(os.getenv("STELL_MANAGER_PLANNER_PORT", "7220"))
    token = os.getenv("STELL_MANAGER_PLANNER_TOKEN", "")
    if not 1 <= port <= 65535 or len(token) < 32:
        raise HTTPException(503,"planner_not_configured")
    req = Request(f"http://127.0.0.1:{port}/manager/v1/plan",
                  data=json.dumps({"prompt":prompt},ensure_ascii=False).encode(),
                  headers={"Authorization":f"Bearer {token}","Content-Type":"application/json"},
                  method="POST")
    try:
        with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=5) as response:
            raw = response.read(65537)
            if len(raw)>65536:
                raise ValueError("planner_response_too_large")
            return json.loads(raw)
    except (URLError,TimeoutError,OSError,ValueError) as exc:
        raise HTTPException(503,"planner_unavailable; retry with same request_key") from exc


def validate_plan(payload, prompt):
    if not isinstance(payload,dict):
        raise ValueError("invalid_plan")
    if payload.get("status") == "clarification":
        reason = payload.get("reason")
        if not isinstance(reason,str) or not reason or len(reason)>500 or payload.get("tasks") != []:
            raise ValueError("invalid_clarification")
        return {"status":"clarification","reason":reason,"tasks":[]}
    if payload.get("status") != "proposed" or set(payload) != {"status","tasks"} or not isinstance(payload["tasks"],list):
        raise ValueError("invalid_plan")
    clauses = [p.strip() for p in re.split(r"[;\n]+",prompt) if p.strip()]
    tasks = [Task.model_validate(task).model_dump() for task in payload["tasks"]]
    if not 1 <= len(tasks) <= 8 or [t["instruction"] for t in tasks] != clauses:
        raise ValueError("plan_instruction_mismatch")
    if any(t["department"] not in CHECKLISTS for t in tasks):
        raise ValueError("unknown_department")
    return {"status":"proposed","tasks":tasks}


def create_app(queue: Queue | None = None, keys: dict | None = None,
               planner: Callable = planner_client, executor: Callable = dispatch):
    keys = keys if keys is not None else json.loads(os.environ["STELL_MANAGER_KEYS"])
    auth = credentials(keys)
    planner_token = os.getenv("STELL_MANAGER_PLANNER_TOKEN")
    if planner_token and planner_token in keys.values():
        raise ValueError("planner credential must be distinct")
    queue = queue if queue is not None else Queue(os.environ["STELL_MANAGER_DB"])
    app = FastAPI(title="Orchestra Manager (local prototype)", docs_url=None,redoc_url=None,openapi_url=None)

    def identity(authorization: Annotated[str | None,Header()] = None) -> Principal:
        value = authorization or ""
        found = None
        if value.isascii() and len(value) <= 300:
            for token, principal in auth:
                if secrets.compare_digest(value,f"Bearer {token}"):
                    found = principal
        if found is None:
            raise HTTPException(401,"unauthorized")
        return found

    def allow(*roles):
        def check(user: Principal = Depends(identity)):
            if user.role not in roles:
                raise HTTPException(403,"forbidden")
            return user
        return check

    @app.exception_handler(Conflict)
    async def conflict_handler(request, exc):
        return JSONResponse(status_code=409,content={"detail":str(exc)})

    @app.exception_handler(Missing)
    async def missing_handler(request, exc):
        return JSONResponse(status_code=404,content={"detail":str(exc)})

    @app.exception_handler(sqlite3.OperationalError)
    async def database_handler(request, exc):
        return JSONResponse(status_code=503,content={"detail":"queue_unavailable; retry safely"})

    @app.post("/manager/v1/commands")
    def submit(data: Submit, user: Principal = Depends(allow("owner","operator"))):
        prompt = data.prompt.strip()
        if len(prompt)<2:
            raise HTTPException(422,"empty_prompt")
        previous = queue.existing(user.id,data.request_key,prompt)
        if previous:
            return {"status":"accepted",**previous}
        try:
            plan = validate_plan(planner(prompt),prompt)
        except (ValueError,ValidationError,TypeError) as exc:
            raise HTTPException(502,"invalid_planner_response") from exc
        if plan["status"] == "clarification":
            return plan
        return {"status":"accepted",**queue.submit(user.id,data.request_key,prompt,plan["tasks"])}

    @app.post("/manager/v1/jobs/{job_id}/decision")
    def decision(job_id: UUID,data: Decision,user: Principal = Depends(allow("owner"))):
        if len(data.reason.strip())<2:
            raise HTTPException(422,"reason_required")
        return queue.decide(str(job_id),user.id,data.digest,data.approved,data.reason.strip())

    @app.post("/manager/v1/worker/run-once")
    def run_once(user: Principal = Depends(allow("worker"))):
        job = queue.claim(user.department,user.id)
        if job is None:
            return {"status":"idle"}
        try:
            result = executor(job)
            if not isinstance(result,dict) or result.get("verified") is not False or result.get("kind") != "local_draft":
                raise ValueError("invalid_draft")
        except Exception:
            return queue.finish(job,user.id,error="draft_generation_failed")
        return queue.finish(job,user.id,result=result)

    @app.get("/manager/v1/report")
    def report(limit: int = Query(50,ge=1,le=100), offset: int = Query(0,ge=0,le=1000000),
               user: Principal = Depends(allow("owner","operator"))):
        return queue.report(user.id,user.role=="owner",limit,offset)

    @app.get("/manager/v1/jobs/{job_id}/history")
    def history(job_id: UUID,user: Principal = Depends(allow("owner","operator"))):
        return {"events":queue.history(str(job_id),user.id,user.role=="owner")}

    return app
