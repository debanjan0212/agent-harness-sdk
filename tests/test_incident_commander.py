import asyncio
import importlib.util

import pytest
from incident_commander import IncidentCommander
from incident_commander.sources import FixtureSource

from agent_harness_sdk import AutoApprove, DenyAll, PendingApprovals


@pytest.mark.parametrize(
    "scenario,status,action,severity",
    [
        ("bad-deploy", "mitigated", "rollback_deploy", "SEV1"),
        ("db-pool", "escalated", "escalate", "SEV2"),
        ("injection", "resolved", "no_action", "SEV4"),
    ],
)
def test_scenarios(scenario, status, action, severity):
    source = FixtureSource(scenario)
    inc = asyncio.run(IncidentCommander(source=source, approver=AutoApprove()).handle(source.alert))
    assert (inc["status"], inc["action"], inc["severity"]) == (status, action, severity)
    assert "## Timeline" in inc["postmortem"] and inc["timeline"]
    if scenario == "bad-deploy":
        assert source.actions == [{"rollback": "checkout", "to": "1.3.2"}]
    else:
        assert source.actions == []


def test_denied_rollback_is_escalated_and_paged():
    source = FixtureSource("bad-deploy")
    inc = asyncio.run(IncidentCommander(source=source, approver=DenyAll()).handle(source.alert))
    assert inc["status"] == "escalated" and source.actions == []
    assert any(e["kind"] == "paged" for e in inc["timeline"])


def test_domain_rule_blocks_rollback_without_recent_deploy():
    from incident_commander.commander import rollback_needs_recent_deploy

    class D:
        action, arguments = "rollback_deploy", {"service": "checkout"}

    class R:
        observations = []

    assert "no recent deploy" in rollback_needs_recent_deploy(D(), R())


@pytest.mark.skipif(importlib.util.find_spec("fastapi") is None, reason="fastapi not installed")
def test_api_flow_with_human_approval():
    import httpx
    from incident_commander.server import create_app

    async def go():
        approvals = PendingApprovals(timeout_s=10)
        source = FixtureSource("bad-deploy")
        app = create_app(IncidentCommander(source=source, approver=approvals), approvals, "t0k", "debanjan")
        auth = {"authorization": "Bearer t0k"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ic", headers=auth) as c:
            r = await c.post("/webhooks/alertmanager", json={"alerts": [source.alert]})
            assert r.json() == {"accepted": 1}
            for _ in range(200):
                pending = (await c.get("/approvals")).json()
                if pending:
                    break
                await asyncio.sleep(0.01)
            assert pending[0]["action"] == "rollback_deploy"
            iid = pending[0]["incident"]
            # the server's reviewer is recorded, not the name in the body
            assert (await c.post("/incidents/" + iid + "/approve", json={"by": "mallory"})).status_code == 200
            for _ in range(200):
                inc = (await c.get("/incidents/" + iid)).json()
                if inc["status"] != "investigating":
                    break
                await asyncio.sleep(0.01)
            pm = (await c.get("/incidents/" + iid + "/postmortem")).text
            return inc, pm, source

    inc, pm, source = asyncio.run(go())
    assert inc["status"] == "mitigated" and source.actions
    assert any(e["detail"] == "approved by debanjan" for e in inc["timeline"]) and "# Postmortem draft" in pm


@pytest.mark.skipif(importlib.util.find_spec("fastapi") is None, reason="fastapi not installed")
def test_api_needs_the_bearer_token():
    import httpx
    from incident_commander.server import create_app

    async def go():
        approvals = PendingApprovals(timeout_s=10)
        app = create_app(IncidentCommander(source=FixtureSource("bad-deploy"), approver=approvals), approvals, "t0k")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ic") as c:
            calls = [
                ("POST", "/webhooks/alertmanager", {"alerts": []}),
                ("POST", "/incidents", {"labels": {}}),
                ("GET", "/incidents", None),
                ("GET", "/incidents/x", None),
                ("GET", "/incidents/x/postmortem", None),
                ("GET", "/approvals", None),
                ("POST", "/incidents/x/approve", {}),
                ("POST", "/incidents/x/deny", {}),
            ]
            codes = set()
            for method, path, body in calls:
                for headers in ({}, {"authorization": "Bearer wrong"}, {"authorization": "Basic t0k"}):
                    codes.add((await c.request(method, path, json=body, headers=headers)).status_code)
            ok = await c.get("/approvals", headers={"authorization": "Bearer t0k"})
            return codes, ok.status_code, (await c.get("/healthz")).status_code, len(approvals.pending)

    codes, ok, health, pending = asyncio.run(go())
    assert codes == {401} and ok == 200 and health == 200 and pending == 0


@pytest.mark.skipif(importlib.util.find_spec("uvicorn") is None, reason="uvicorn not installed")
def test_serve_refuses_public_host_without_token(monkeypatch):
    from incident_commander.__main__ import serve

    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.delenv("IC_API_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="IC_API_TOKEN"):
        serve(8080)


def test_store_refuses_unknown_columns():
    # update() builds its column list from keyword names, so only real incident columns may get through.
    import pytest
    from incident_commander.store import IncidentStore

    store = IncidentStore()
    iid = store.open("HighErrorRate on checkout", "checkout")
    store.update(iid, severity="SEV2", status="investigating")
    assert store.get(iid)["severity"] == "SEV2"
    with pytest.raises(ValueError, match="unknown incident field"):
        store.update(iid, **{"severity = 'SEV4' --": "x"})
    assert store.get(iid)["severity"] == "SEV2"
