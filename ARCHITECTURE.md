# AG-003 — Architecture & Design Notes

Deep-dive companion to [`README.md`](README.md). Read this if you're
modifying the rule engine or reviewing why a contract's lifecycle state
came out the way it did.

## Design principle: the lifecycle bucket is computed, never "reasoned"

Every bucket a contract lands in — healthy, renewal-window-open,
renewal-workflow-triggered, lapsed, renewed-late, auto-renewal-failed — is
decided by plain date arithmetic in `app/core/decision.py`: subtract two
dates, compare the result to two thresholds, check two boolean-ish string
fields. None of it is a judgment call, so none of it goes through an LLM.
The one Groq-touching step (`app/graph/llm.py`) only phrases an escalation
note around a decision that's already final — in the style of the RevGuard
dashboard's recommendation cards ("Ironclad Manufacturing's SIEM contract
expires in 15 days with no renewal started.") — and a guardrail
(`app/guardrails/validators.py`) rejects any generated note that cites a
number or date it wasn't given.

## Rule engine (`app/core/decision.py`)

`evaluate_contract(contract, today, healthy_threshold_days=90, workflow_threshold_days=30)`
takes `today` as an explicit parameter rather than calling `date.today()`
internally — this is what lets the test suite assert exact bucket
boundaries (`test_boundary_exactly_90_days_is_healthy_not_window`, etc.)
without flaking as real time passes. The FastAPI layer calls it with the
real current date by default.

```
Evergreen?
  └─ yes → Active / "N/A - Evergreen" / No Action - Evergreen Contract
           (excluded from everything below, entirely, by design)
  └─ no  → days_to_expiry = (end_date - today).days
           │
           ├─ < 0 (past end_date)
           │    ├─ renewal_confirmed_date present?
           │    │    └─ yes → Renewed / Continue Workflow - Renewal Confirmed
           │    │             (CLM record just hasn't caught up to the new term yet)
           │    ├─ auto_renewal_enabled = Yes (and no renewal_confirmed_date)?
           │    │    └─ yes → Lapsed / Escalate - Auto-Renewal Failure
           │    │             (an ANOMALY: auto-renewal should have fired and didn't --
           │    │              needs investigation, not a decommission sign-off)
           │    └─ otherwise → Lapsed / Request Decommission Approval
           │                   (decommission_requested = Yes, escalated to Finance/AM)
           │
           ├─ <= workflow_threshold_days (default 30)
           │    ├─ auto_renewal_enabled = Yes → No Action - Auto-Renewal Enabled
           │    └─ auto_renewal_enabled = No  → Start Renewal Workflow
           │                                    (escalated to Account Management)
           │
           ├─ <= healthy_threshold_days (default 90)
           │    └─ No Action - Renewal Window Open (informational only)
           │
           └─ > healthy_threshold_days
                └─ No Action - Contract Healthy
```

Two wrinkles worth calling out explicitly, because they're not obvious from
the original RevGuard dataset design note ("healthy/renewal-not-started/
workflow-triggered/lapsed→decommission") and were added deliberately:

- **`auto_renewal_enabled` changes whether the urgent window needs a
  human.** A contract inside the workflow window that will renew itself
  doesn't need Account Management's attention — only the ones that won't
  auto-renew do.
- **A contract can be past its end_date but already renewed.** Real CLM/CRM
  systems have record-processing lag; `renewal_confirmed_date` models "AM
  already confirmed this renewed, the system just hasn't updated
  `end_date` yet" — a very different situation from an actual lapse, and
  checked *before* the lapse/decommission path, not after.
- **Auto-renewal can fail.** If `auto_renewal_enabled = Yes` but the
  contract is past `end_date` with no confirmed renewal, that's not a
  normal lapse — something broke (expired payment method, etc.), and it's
  routed as an anomaly (`decommission_requested = No`) rather than into the
  standard decommission-approval flow, which is why
  `POST /decommission-action` correctly refuses to act on it (409) — see
  `test_decommission_action_on_auto_renewal_failure_is_rejected`.

## No live source dataset — the synthetic contracts feed

Same situation as AG-002: no external raw source was provided, so
`scripts/generate_sample_contracts.py` is a **seeded, reproducible**
generator standing in for "the CLM/CRM export". It's anchored to a fixed
`REFERENCE_DATE` (2026-08-16, matching this project's "current as of Aug
2026" framing) so the seeded `end_date`s land in the intended day-count
buckets *as of that date*, with targets kept well clear of the 90/30/0-day
boundaries so the sample data's story survives some real-time drift.

| Case | Count (of 34) | Design |
|---|---:|---|
| Evergreen | 12 (35.3%) | Matches the original RevGuard dataset's documented ~35% |
| Healthy (> 90 days) | 8 | Targets 103–412 days out |
| Renewal window (31–90 days) | 4 | Targets 45–75 days out |
| Urgent, no auto-renewal | 4 | Targets 6–25 days out → `Start Renewal Workflow` |
| Urgent, auto-renewal enabled | 2 | Targets 9–20 days out → `No Action - Auto-Renewal Enabled` |
| Lapsed, unrenewed | 2 | Targets 15/48 days past → `Request Decommission Approval` |
| Lapsed, renewed late | 1 | Past end_date, `renewal_confirmed_date` 9 days ago |
| Lapsed, auto-renewal failed | 1 | Past end_date, `auto_renewal_enabled=Yes`, no confirmation |

Re-running the script (`python scripts/generate_sample_contracts.py`)
reproduces the exact same file — it's seeded, not meant for normal
operation, just documented for transparency.

Important: **the pipeline itself always evaluates against the real current
date**, not `REFERENCE_DATE` — that's correct behavior for a lifecycle
monitor (a contract genuinely gets closer to expiry as real time passes).
The table above describes the dataset's designed story as of the reference
date; run `GET /api/v1/contracts/meta/summary` to see the actual live
bucket counts, which will drift slowly as today's real date moves past
2026-08-16.

## Guardrail details (`app/guardrails/validators.py`)

Same two-pass approach as AG-001/AG-002 (dates matched against an allowlist
and stripped out first, then remaining digit runs checked against an
allowed-number list with a word-boundary guard so a number embedded in an
ID like `CONT-50010` isn't misread as a separate figure) — plus one new
wrinkle: **dollar amounts are often comma-grouped** ("$150,000"), which a
plain digit-scanner would chop into "150" and "000" and wrongly flag as
fabricated. The number regex here matches a comma-grouped run as a single
token first, then falls back to a plain digit run
(`test_validator_accepts_comma_grouped_dollar_amount`).

Groq being unreachable, unauthenticated, timing out, or rate-limited (HTTP
429 — expect this on Groq's free tier narrating 34 contracts in a row) all
degrade the same way: log a warning, fall back to the deterministic
template already sitting in `ContractResult.template_note`. `reason_source`
on every record says which path actually produced it.

## Known assumptions / POC limitations

- In-memory store — restarting the API resets to the startup seed run.
- No auth layer.
- Renewal/decommission actions are single-step (no multi-approver
  workflow) — a real Finance sign-off process might require two approvers
  above a certain ACV threshold; this POC models one `approver` field.
- `renewal_term_months` on a `Trigger Renewal` action is accepted as given
  by the caller (e.g. from a CPQ quote) rather than validated against a
  product catalog — there's no equivalent of AG-002's SKU/term catalog
  here, since contract terms are a commercial negotiation, not a fixed
  product rule.
