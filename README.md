# RevGuard AG-003 — Term vs. Evergreen Contract Lifecycle Agent

A FastAPI service that watches term-based contracts toward expiry and
routes them to renewal or decommission — Evergreen contracts are excluded
from expiry monitoring entirely, by design. Built with **LangGraph**
(pipeline orchestration), **Groq** via **LangChain** (writes the escalation
note only — never decides the lifecycle bucket), and **FastAPI**.

This document is for the **fullstack team** wiring a frontend (e.g. the
RevGuard dashboard's Contract Lifecycle page) to this service. For the
deeper "how the rule engine and guardrails actually work" writeup, see
[`ARCHITECTURE.md`](ARCHITECTURE.md).

Third agent in the RevGuard suite — see sibling
[`ag001_dedup_agent`](../ag001_dedup_agent) (Customer Data Migration &
Deduplication, port 8001) and
[`ag002_activation_agent`](../ag002_activation_agent) (Product Activation &
Entitlement, port 8002). Each agent is its own standalone service on its
own port.

---

## 1. Quick start (local)

Requires **Python 3.11**.

```bash
git clone <this-repo-url>
cd ag003_contract_lifecycle_agent

python3.11 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -r requirements.txt
cp .env.example .env             # then add your own GROQ_API_KEY (optional, see below)

python run.py                    # serves on http://localhost:8003
```

On startup it automatically runs the pipeline once over the bundled sample
data (`app/data/contracts_raw.csv`), so `GET /api/v1/contracts` returns data
immediately.

**Heads up on startup time with Groq enabled:** same caveat as AG-002 — the
seed run narrates all 34 contracts through Groq sequentially, which can trip
the free tier's rate limit and take ~60–90 seconds before the server
accepts requests (it always finishes; rate-limited calls just fall back to
the template). Without `GROQ_API_KEY`, startup is near-instant.

Interactive OpenAPI/Swagger docs: **http://localhost:8003/docs**

### Environment variables

| Variable | Default | Notes |
|---|---|---|
| `GROQ_API_KEY` | *(empty)* | Optional. Without it, every `escalation_note` comes from a deterministic template — check `reason_source` on a record. |
| `GROQ_MODEL` | `llama-3.1-8b-instant` | |
| `AG003_HEALTHY_THRESHOLD_DAYS` | `90` | Above this many days to expiry, a contract is "healthy". |
| `AG003_WORKFLOW_THRESHOLD_DAYS` | `30` | At or below this many days, the renewal workflow triggers (or the auto-renewal note, if enabled). |
| `AG003_CONTRACTS_CSV` | `app/data/contracts_raw.csv` | Bundled sample data. |
| `CORS_ORIGINS` | `*` | **Set this to your frontend's real origin(s) before deploying.** |
| `API_HOST` / `API_PORT` | `0.0.0.0` / `8003` | AG-001 uses 8001, AG-002 uses 8002 — keep all three on separate ports if running together. |

---

## 2. Integration guide

### Base URL & auth

Local dev: `http://localhost:8003`. **No authentication layer yet** — POC
only, same caveat as AG-001/AG-002.

### Error contract

Same shape across all three agents:

```json
{
  "error": "record_not_found",
  "detail": "No contract with contract_id='CONT-99999'",
  "request_id": "8a12cb7f-3ada-48f4-ae32-215d0af3af4a"
}
```

| HTTP status | `error` value | When |
|---|---|---|
| 400 | `data_validation_error` | Bad/malformed contracts CSV on upload |
| 404 | `record_not_found` | Unknown `contract_id` |
| 409 | `invalid_action_state` | A renewal/decommission action attempted on a contract not currently in the right state for it |
| 422 | `request_validation_error` | Request body failed schema validation |
| 502 | `pipeline_execution_error` | The LangGraph pipeline itself failed |
| 500 | `internal_server_error` | Unexpected error (logged with `request_id`) |

### Endpoints

#### `GET /health`
```json
{ "status": "ok", "groq_narration_enabled": true, "healthy_threshold_days": 90, "workflow_threshold_days": 30 }
```

#### `GET /api/v1/contracts`
The queue table's data source. Optional filters:
`?contract_status=Lapsed`, `?agent_decision=Start Renewal Workflow`.

```json
{
  "contract_id": "CONT-50006",
  "customer_id": "CUST-30003",
  "customer_name": "Northwind MSP Solutions",
  "product_name": "DNS Filtering",
  "contract_type": "Term-24M",
  "start_date": "2024-09-10",
  "end_date": "2026-09-10",
  "annual_contract_value_usd": 90000.0,
  "auto_renewal_enabled": "No",
  "renewal_term_months": 24,
  "days_to_expiry": 25,
  "contract_status": "Active",
  "renewal_status": "Renewal Not Started",
  "renewal_initiated_date": "",
  "decommission_requested": "No",
  "decommission_approval_status": "N/A",
  "decommission_date": "",
  "alert_type": "Expiring in 30 Days",
  "escalated_to": "Account Management",
  "agent_decision": "Start Renewal Workflow",
  "escalation_note": "Northwind MSP Solutions' DNS Filtering contract (CONT-50006) expires in 25 days with no renewal started, valued at $90,000.",
  "audit_trail_id": "AUD-C6006",
  "reason_source": "groq_llm"
}
```

`contract_status` is one of `Active` / `Renewed` / `Lapsed` /
`Decommissioned`. For `Evergreen` contracts, `days_to_expiry` is `null` and
`renewal_status` is `"N/A - Evergreen"` — they're excluded from every bucket
below entirely. For Term contracts, `agent_decision` is one of:

| `agent_decision` | Meaning |
|---|---|
| `No Action - Contract Healthy` | > 90 days to expiry |
| `No Action - Renewal Window Open` | 31–90 days, informational only |
| `Start Renewal Workflow` | ≤ 30 days, no auto-renewal — escalated to Account Management |
| `No Action - Auto-Renewal Enabled` | ≤ 30 days, but auto-renewal is on |
| `Request Decommission Approval` | Past end_date, no renewal — escalated to Finance / Account Management |
| `Continue Workflow - Renewal Confirmed` | Past end_date, but a renewal was already confirmed (CLM record lag) |
| `Escalate - Auto-Renewal Failure` | Past end_date, auto-renewal was enabled but didn't fire — an anomaly, not a normal lapse |

#### `GET /api/v1/contracts/{contract_id}`
Same shape as above. 404 if unknown.

#### `POST /api/v1/contracts/{contract_id}/renewal-action`
Account Management acting on a contract that's due for renewal — **only
valid when `renewal_status` is `Renewal Not Started`, `Renewal Window Open`,
or `Auto-Renewal Scheduled`** (409 otherwise — e.g. don't let a UI trigger a
renewal on an Evergreen or already-lapsed contract).

```json
{ "decision": "Trigger Renewal", "initiated_by": "A. Grant", "renewal_term_months": 24, "note": "Customer confirmed verbally, sending CPQ quote." }
```
`decision` is `"Trigger Renewal"` or `"Decline"`. Response is the updated
contract record.

#### `POST /api/v1/contracts/{contract_id}/decommission-action`
Finance/Account Management sign-off on a lapsed contract — **only valid
when `contract_status === "Lapsed"` and `decommission_requested === "Yes"`**
(409 otherwise). Note: an `Escalate - Auto-Renewal Failure` contract has
`decommission_requested: "No"` on purpose — it needs investigation, not a
decommission sign-off, so this endpoint correctly refuses it too.

```json
{ "decision": "Approve", "approver": "R. Patel (Finance)", "note": "Customer confirmed non-renewal, no objection." }
```
`decision` is `"Approve"` or `"Reject"`.

#### `GET /api/v1/contracts/meta/audit`
```json
[
  {
    "audit_trail_id": "AUD-C6013",
    "contract_id": "CONT-50013",
    "action": "Decommission Approved (R. Patel (Finance))",
    "performed_by": "R. Patel (Finance)",
    "contract_status": "Decommissioned",
    "timestamp": "2026-08-15 19:27:27"
  }
]
```

#### `GET /api/v1/contracts/meta/summary`
```json
{ "contracts_processed": 34, "evergreen_count": 12, "healthy_count": 8, "renewal_workflow_count": 4, "lapsed_count": 3, "evergreen_pct": 35.3 }
```

#### `POST /api/v1/contracts/run`
Re-runs the pipeline over the bundled data and replaces the store. Body
optional: `{ "use_llm_narration": true, "healthy_threshold_days": 90, "workflow_threshold_days": 30 }`.

#### `POST /api/v1/contracts/upload`
`multipart/form-data` with one file, `contracts_file` — same columns as
`app/data/contracts_raw.csv`. Optional query param `?use_llm_narration=false`.

#### `GET /api/v1/contracts/meta/export.csv`
`text/plain` CSV of the current store, matching the AG-003 column layout.

A ready-to-import Postman collection covering every endpoint (including the
404/409/422 error demos) is in
[`postman/AG-003_Contract_Lifecycle_Agent.postman_collection.json`](postman/AG-003_Contract_Lifecycle_Agent.postman_collection.json).

### Wiring this into the RevGuard dashboard (worked example)

Same pattern as AG-001/AG-002: replace the Contract Lifecycle page's
hardcoded `var ag3 = [...]` array with a fetch, and its modal's renewal /
decommission buttons with real POSTs.

```js
const API_BASE = "http://localhost:8003";

let ag3 = [];

async function loadAg3FromApi() {
  const res = await fetch(`${API_BASE}/api/v1/contracts`);
  if (!res.ok) {
    const err = await res.json();
    toast(`Failed to load contracts: ${err.detail}`);
    return;
  }
  const records = await res.json();

  ag3 = records.map(r => ({
    id: r.contract_id,
    cust: r.customer_name,
    prod: r.product_name,
    end: r.end_date,
    days: r.days_to_expiry,          // null for Evergreen
    acv: r.annual_contract_value_usd,
    status: r.renewal_status,
    alert: r.alert_type,
    dec: r.agent_decision,
    esc: r.escalated_to || undefined,
    note: r.escalation_note,
  }));

  renderAg3Table(); // existing render function needs no changes
}

loadAg3FromApi();

// Modal's "Trigger Renewal Workflow" button
async function triggerRenewal(contractId, initiatedBy, renewalTermMonths) {
  const res = await fetch(`${API_BASE}/api/v1/contracts/${contractId}/renewal-action`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision: "Trigger Renewal", initiated_by: initiatedBy, renewal_term_months: renewalTermMonths }),
  });
  if (!res.ok) { const err = await res.json(); toast(`Failed: ${err.detail}`); return; }
  toast(`Renewal workflow triggered for ${contractId}.`);
  await loadAg3FromApi();
}

// Modal's "Approve Decommission" button (destructive -- confirm in the UI before calling)
async function approveDecommission(contractId, approver, note) {
  const res = await fetch(`${API_BASE}/api/v1/contracts/${contractId}/decommission-action`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision: "Approve", approver, note }),
  });
  if (!res.ok) { const err = await res.json(); toast(`Failed: ${err.detail}`); return; }
  toast(`Decommission approved for ${contractId}.`);
  await loadAg3FromApi();
}
```

---

## 3. Testing

```bash
python -m pytest       # 35 tests: the rule engine (Evergreen exclusion,
                        # healthy/window/urgent/lapsed buckets incl. exact
                        # boundary days, auto-renewal handling, late-renewal
                        # handling, auto-renewal-failure anomaly), CSV
                        # loader validation, guardrails (incl. a
                        # comma-grouped-dollar-amount regression test), and
                        # the full API surface incl. both HITL action flows
```

## 4. Project structure

```
app/
  config.py         Settings (env vars), validated at startup
  core/              Deterministic engine — no LLM here
    decision.py         Evergreen exclusion + day-count bucket rules
    ids.py                Audit-trail ID generation
  graph/             LangGraph pipeline + the one Groq-touching node
  guardrails/        Rejects any note citing a fabricated number/date
                     (including comma-grouped dollar amounts)
  models/schemas.py  Pydantic request/response contracts
  storage/           CSV ingestion + in-memory contract/audit store
  routers/           FastAPI endpoints
  main.py            App wiring, CORS, global error handlers
scripts/
  generate_sample_contracts.py   Reproducible generator for the bundled sample data
tests/               pytest suite
postman/             Importable Postman collection
samples/             Example output for reference
```

## 5. Known limitations

- In-memory store — restarting the process resets to the startup seed run.
- No auth layer yet.
- Day counts are computed against the real current date at evaluation
  time — the bundled sample data's healthy/urgent/lapsed *story* was
  designed around a specific reference date (see ARCHITECTURE.md) and will
  drift slowly as real time passes, same as any real lifecycle monitor.
