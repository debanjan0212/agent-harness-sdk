# Incident Commander

An AI incident manager built on `agent-harness-sdk`. It shows what "a thin wrapper on the base SDK" looks like
when the result is a product.

**Alert in → investigate → severity + root cause → one safe action (with approval) → timeline + postmortem draft.**

| Piece | File | What it adds on top of the SDK |
|---|---|---|
| Domain schema | `domain.py` | `IncidentAnalysis`: severity SEV1–SEV4, impacted services, customer impact, suspect change; the playbook prompt |
| Domain tools | `tools.py` | read: `service_health`, `service_dependencies`, `recent_deploys`, `search_logs`, `similar_incidents` · act: `rollback_deploy`, `scale_service` · escalate: `page_oncall`, `notify` |
| Data sources | `sources.py` | `FixtureSource` (offline scenarios) or `LiveSource` (Prometheus, Loki, Harness pipelines) |
| Store | `store.py` | SQLite incidents + timeline |
| Wrapper | `commander.py` | domain policy rule *no rollback without a recent deploy*, product metrics, `incident.handle` span, timeline hook, postmortem |
| API | `server.py` | Alertmanager webhook, incidents, approvals (approve / deny), postmortem |
| Offline brain | `brain.py` | deterministic playbook model so everything runs with no API key |

## Run

```
cd examples
python -m incident_commander demo --scenario bad-deploy --approve ask
python -m incident_commander serve --port 8080
```

`serve` listens on `127.0.0.1` unless `HOST` says otherwise, and refuses any other address without `IC_API_TOKEN`.
With the token set, every route except `/healthz` needs it as a bearer token:

```
export IC_API_TOKEN=$(openssl rand -hex 32)
AUTH="authorization: Bearer $IC_API_TOKEN"
curl -X POST localhost:8080/webhooks/alertmanager -H "$AUTH" -H 'content-type: application/json' \
  -d '{"alerts":[{"status":"firing","labels":{"alertname":"HighErrorRate","service":"frontend","severity":"critical"},"annotations":{"summary":"5xx above 5%"}}]}'
curl -H "$AUTH" localhost:8080/approvals
curl -X POST localhost:8080/incidents/<id>/approve -H "$AUTH" -H 'content-type: application/json' -d '{"comment":"ok"}'
curl -H "$AUTH" localhost:8080/incidents/<id>/postmortem
```

| Env | Meaning |
|---|---|
| `IC_SOURCE=live` | Investigate the real stack (`PROMETHEUS_URL`, `LOKI_URL`, `HARNESS_*`) instead of a fixture |
| `IC_SCENARIO` | Which fixture to replay when not live: `bad-deploy`, `db-pool`, `injection` |
| `IC_DB` | SQLite path (default in-memory) |
| `HOST` | Listen address (default `127.0.0.1`; the container image sets `0.0.0.0`) |
| `IC_API_TOKEN` | Bearer token for every route except `/healthz`; required when `HOST` is not loopback |
| `IC_REVIEWER` | Name recorded on approvals and denials made through the API (default `operator`); a `by` field in the request is ignored |
| `DEEPSEEK_API_KEY` | Use DeepSeek instead of the offline playbook brain |

Deploy: `docker compose -f deploy/docker-compose.yaml up --build` locally, or the Helm chart in `deploy/helm/`.
