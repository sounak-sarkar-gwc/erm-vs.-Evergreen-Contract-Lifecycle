from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import PlainTextResponse

from app.config import Settings, get_settings
from app.graph.build_graph import run_pipeline
from app.models.schemas import (
    AuditEntry,
    ContractLifecycleRecord,
    DecommissionActionRequest,
    RenewalActionRequest,
    RunRequest,
    RunResult,
)
from app.storage.loaders import load_contracts_csv_bytes
from app.storage.store import contract_store, now_str, today_str

logger = logging.getLogger("ag003.api")
router = APIRouter(prefix="/api/v1/contracts", tags=["AG-003 Term vs. Evergreen Contract Lifecycle"])


@router.post("/run", response_model=RunResult)
def run_default_dataset(
    body: RunRequest | None = None, settings: Settings = Depends(get_settings)
) -> RunResult:
    """Re-run the pipeline over the bundled contracts feed and replace the
    current store."""
    body = body or RunRequest()
    result = run_pipeline(
        settings,
        use_llm_narration=body.use_llm_narration,
        healthy_threshold_days=body.healthy_threshold_days,
        workflow_threshold_days=body.workflow_threshold_days,
    )
    contract_store.clear()
    contract_store.bulk_upsert(result.contracts)
    return result


@router.post("/upload", response_model=RunResult)
async def run_uploaded_dataset(
    contracts_file: UploadFile = File(..., description="Contract feed CSV"),
    use_llm_narration: bool = True,
    settings: Settings = Depends(get_settings),
) -> RunResult:
    """Run the pipeline against an uploaded contracts CSV. Validated
    (required columns, recognizable contract_type, parseable dates) before
    any rule evaluation runs.
    """
    content = await contracts_file.read()
    contracts = load_contracts_csv_bytes(content, "contracts (uploaded)")

    result = run_pipeline(settings, contracts=contracts, use_llm_narration=use_llm_narration)
    contract_store.clear()
    contract_store.bulk_upsert(result.contracts)
    return result


@router.get("", response_model=list[ContractLifecycleRecord])
def list_contracts(
    contract_status: str | None = Query(default=None),
    agent_decision: str | None = Query(default=None),
) -> list[ContractLifecycleRecord]:
    return contract_store.list(contract_status=contract_status, agent_decision=agent_decision)


@router.get("/{contract_id}", response_model=ContractLifecycleRecord)
def get_contract(contract_id: str) -> ContractLifecycleRecord:
    return contract_store.get(contract_id)


@router.post("/{contract_id}/renewal-action", response_model=ContractLifecycleRecord)
def renewal_action(contract_id: str, body: RenewalActionRequest) -> ContractLifecycleRecord:
    """Account Management acting on a contract that's due for renewal --
    only valid when renewal_status indicates the renewal window is actually
    open (409 otherwise, e.g. don't let a UI trigger a renewal on an
    Evergreen or already-lapsed contract).
    """
    record = contract_store.assert_renewable(contract_id)

    if body.decision == "Trigger Renewal":
        updated = record.model_copy(
            update={
                "renewal_status": "Renewal In Progress",
                "renewal_initiated_date": today_str(),
                "renewal_term_months": body.renewal_term_months or record.renewal_term_months,
                "agent_decision": "Renewal Workflow Triggered",
            }
        )
        action = "Renewal Workflow Triggered"
    else:
        updated = record.model_copy(
            update={
                "renewal_status": "Renewal Declined",
                "agent_decision": "Renewal Declined - Awaiting Customer Decision",
            }
        )
        action = "Renewal Declined"

    contract_store.replace(contract_id, updated)
    contract_store.add_audit_entry(
        AuditEntry(
            audit_trail_id=record.audit_trail_id,
            contract_id=contract_id,
            action=f"{action} ({body.initiated_by})",
            performed_by=body.initiated_by,
            contract_status=updated.contract_status,
            timestamp=now_str(),
        )
    )
    return updated


@router.post("/{contract_id}/decommission-action", response_model=ContractLifecycleRecord)
def decommission_action(contract_id: str, body: DecommissionActionRequest) -> ContractLifecycleRecord:
    """Finance/Account Management sign-off on a lapsed contract's
    decommission request -- only valid on lapsed contracts with an open
    decommission request (409 otherwise; an 'Auto-Renewal Failed' anomaly
    has decommission_requested=No and needs investigation instead, not a
    decommission sign-off).
    """
    record = contract_store.assert_pending_decommission(contract_id)

    if body.decision == "Approve":
        updated = record.model_copy(
            update={
                "decommission_approval_status": "Approved",
                "decommission_date": today_str(),
                "contract_status": "Decommissioned",
                "agent_decision": "Decommission Approved",
            }
        )
        action = "Decommission Approved"
    else:
        updated = record.model_copy(
            update={
                "decommission_approval_status": "Rejected",
                "agent_decision": "Decommission Rejected - Pending Further Action",
            }
        )
        action = "Decommission Rejected"

    contract_store.replace(contract_id, updated)
    contract_store.add_audit_entry(
        AuditEntry(
            audit_trail_id=record.audit_trail_id,
            contract_id=contract_id,
            action=f"{action} ({body.approver})",
            performed_by=body.approver,
            contract_status=updated.contract_status,
            timestamp=now_str(),
        )
    )
    return updated


@router.get("/meta/audit", response_model=list[AuditEntry])
def list_audit() -> list[AuditEntry]:
    return contract_store.list_audit()


@router.get("/meta/summary")
def summary() -> dict:
    records = contract_store.list()
    total = len(records)
    evergreen = sum(1 for r in records if r.contract_type.strip().lower() == "evergreen")
    healthy = sum(1 for r in records if r.agent_decision == "No Action - Contract Healthy")
    renewal_workflow = sum(1 for r in records if r.agent_decision == "Start Renewal Workflow")
    lapsed = sum(1 for r in records if r.contract_status == "Lapsed")
    evergreen_pct = round(100.0 * evergreen / total, 1) if total else 0.0
    return {
        "contracts_processed": total,
        "evergreen_count": evergreen,
        "healthy_count": healthy,
        "renewal_workflow_count": renewal_workflow,
        "lapsed_count": lapsed,
        "evergreen_pct": evergreen_pct,
    }


@router.get("/meta/export.csv", response_class=PlainTextResponse)
def export_csv() -> str:
    return contract_store.export_csv()
