"""HTTP API: Alertmanager webhook in, incidents and approvals out.

POST /webhooks/alertmanager     Alertmanager payload (each firing alert becomes an incident)
POST /incidents                 any JSON alert {labels, annotations}
GET  /incidents                 recent incidents
GET  /incidents/{id}            incident with analysis and timeline
GET  /incidents/{id}/postmortem markdown draft
GET  /approvals                 actions waiting for a human
POST /incidents/{id}/approve    {"comment": ""}
POST /incidents/{id}/deny       {"comment": ""}
GET  /healthz                   the only route open without the token

With IC_API_TOKEN set, every other route needs "Authorization: Bearer <token>". Approvals are recorded as
IC_REVIEWER (default "operator"), never as a name the caller sends.
"""

from __future__ import annotations

import asyncio
import hmac
import os
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from agent_harness_sdk import PendingApprovals, get_logger

from .commander import IncidentCommander

log = get_logger("incident_commander.api")
bearer = HTTPBearer(auto_error=False)


class Review(BaseModel):
    comment: str = ""  # a "by" field from older clients is ignored


def create_app(
    commander: IncidentCommander | None = None,
    approvals: PendingApprovals | None = None,
    token: str | None = None,
    reviewer: str | None = None,
) -> FastAPI:
    approvals = approvals or PendingApprovals(timeout_s=900)
    commander = commander or IncidentCommander(approver=approvals)
    token = token or os.getenv("IC_API_TOKEN") or None
    reviewer = reviewer or os.getenv("IC_REVIEWER") or "operator"

    def authorized(cred: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> None:
        given = cred.credentials.encode() if cred else b""
        if token and not hmac.compare_digest(given, token.encode()):
            raise HTTPException(401, "missing or wrong bearer token", headers={"WWW-Authenticate": "Bearer"})

    app = FastAPI(title="Incident Commander", version="0.1.0")
    api = APIRouter(dependencies=[Depends(authorized)])
    tasks: set[asyncio.Task] = set()

    def start(alert: dict) -> None:
        task = asyncio.create_task(commander.handle(alert))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    @app.get("/healthz")
    async def healthz():
        return {"ok": True, "running": len(tasks)}

    @api.post("/webhooks/alertmanager", status_code=202)
    async def alertmanager(payload: dict):
        firing = [a for a in payload.get("alerts", []) if a.get("status", "firing") == "firing"]
        for alert in firing:
            start(alert)
        log.info("accepted %d firing alert(s)", len(firing))
        return {"accepted": len(firing)}

    @api.post("/incidents", status_code=202)
    async def new_incident(alert: dict):
        start(alert)
        return {"accepted": 1}

    @api.get("/incidents")
    async def incidents():
        return commander.store.list()

    @api.get("/incidents/{iid}")
    async def incident(iid: str):
        inc = commander.store.get(iid)
        if inc is None:
            raise HTTPException(404, "no such incident")
        inc.pop("postmortem", None)
        return inc

    @api.get("/incidents/{iid}/postmortem", response_class=PlainTextResponse)
    async def postmortem(iid: str):
        inc = commander.store.get(iid)
        if inc is None or not inc.get("postmortem"):
            raise HTTPException(404, "no postmortem yet")
        return inc["postmortem"]

    @api.get("/approvals")
    async def pending():
        return [
            {
                "incident": rid,
                "action": req.action,
                "arguments": req.arguments,
                "rationale": req.rationale,
                "risk": req.risk,
                "confidence": req.confidence,
            }
            for rid, (req, _) in approvals.pending.items()
        ]

    @api.post("/incidents/{iid}/approve")
    async def approve(iid: str, review: Review):
        if not approvals.resolve(iid, True, reviewer, review.comment):
            raise HTTPException(404, "nothing waiting for approval on this incident")
        return {"approved": True}

    @api.post("/incidents/{iid}/deny")
    async def deny(iid: str, review: Review):
        if not approvals.resolve(iid, False, reviewer, review.comment):
            raise HTTPException(404, "nothing waiting for approval on this incident")
        return {"approved": False}

    app.include_router(api)
    return app
