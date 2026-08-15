"""LangGraph node implementations for the AG-003 pipeline."""
from __future__ import annotations

import logging
from pathlib import Path

from app.core import ids as id_gen
from app.core.decision import evaluate_contract
from app.exceptions import DataValidationError
from app.graph.llm import narrate_escalation
from app.graph.state import PipelineState
from app.storage.loaders import load_contracts_csv

logger = logging.getLogger("ag003.graph")


def make_ingest_node(default_contracts_path: str):
    def ingest_node(state: PipelineState) -> dict:
        try:
            if not state.get("contracts"):
                path = Path(state.get("contracts_csv_path") or default_contracts_path)
                contracts = load_contracts_csv(path, "contract feed")
            else:
                contracts = state["contracts"]

            if not contracts:
                raise DataValidationError("Contracts dataset has zero usable rows.")

            return {"contracts": contracts, "error": None}
        except DataValidationError as exc:
            logger.error("Ingest failed: %s", exc)
            return {"error": str(exc)}

    return ingest_node


def route_after_ingest(state: PipelineState) -> str:
    return "error_end" if state.get("error") else "evaluate"


def error_end_node(state: PipelineState) -> dict:
    return {"records": []}


def evaluate_node(state: PipelineState) -> dict:
    today = state["evaluation_date"]
    healthy = state["healthy_threshold_days"]
    workflow = state["workflow_threshold_days"]
    evaluated = [
        {"contract": c, "result": evaluate_contract(c, today, healthy, workflow)}
        for c in state["contracts"]
    ]
    return {"evaluated": evaluated}


def make_narrate_node(llm):
    def narrate_node(state: PipelineState) -> dict:
        use_llm = state.get("use_llm_narration", True) and llm is not None
        narrated = []
        fallback_count = 0
        for item in state["evaluated"]:
            contract, result = item["contract"], item["result"]
            if use_llm:
                text, source = narrate_escalation(llm, contract, result)
                if source == "template":
                    fallback_count += 1
            else:
                text, source = result.template_note, "template"
            narrated.append({**item, "final_note": text, "reason_source": source})
        return {"narrated": narrated, "llm_fallback_count": fallback_count}

    return narrate_node


def finalize_node(state: PipelineState) -> dict:
    records: list[dict] = []
    for i, item in enumerate(state["narrated"]):
        contract, result = item["contract"], item["result"]
        records.append(
            {
                "contract_id": contract.contract_id,
                "customer_id": contract.customer_id,
                "customer_name": contract.customer_name,
                "product_name": contract.product_name,
                "contract_type": contract.contract_type,
                "start_date": contract.start_date,
                "end_date": contract.end_date,
                "annual_contract_value_usd": contract.annual_contract_value_usd,
                "auto_renewal_enabled": contract.auto_renewal_enabled,
                "renewal_term_months": contract.renewal_term_months,
                "days_to_expiry": result.days_to_expiry,
                "contract_status": result.contract_status,
                "renewal_status": result.renewal_status,
                "renewal_initiated_date": "",
                "decommission_requested": result.decommission_requested,
                "decommission_approval_status": result.decommission_approval_status,
                "decommission_date": "",
                "alert_type": result.alert_type,
                "escalated_to": result.escalated_to,
                "agent_decision": result.agent_decision,
                "escalation_note": item["final_note"],
                "audit_trail_id": id_gen.audit_trail_id(i),
                "reason_source": item["reason_source"],
            }
        )
    return {"records": records}
