"""
Assembles the AG-003 LangGraph pipeline:

    START -> ingest -> [error_end -> END]
                     -> evaluate -> narrate -> finalize -> END

`ingest` has a conditional edge: a bad/missing CSV routes to `error_end`
(empty result + the recorded error) instead of raising mid-graph.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from langgraph.graph import END, StateGraph

from app.config import Settings
from app.core.decision import ContractRecord
from app.exceptions import PipelineExecutionError
from app.graph.llm import build_llm
from app.graph.nodes import (
    error_end_node,
    evaluate_node,
    finalize_node,
    make_ingest_node,
    make_narrate_node,
    route_after_ingest,
)
from app.graph.state import PipelineState
from app.models.schemas import ContractLifecycleRecord, RunResult, RunSummary


def build_ag003_graph(settings: Settings):
    llm = build_llm(settings)

    graph = StateGraph(PipelineState)
    graph.add_node("ingest", make_ingest_node(settings.contracts_csv))
    graph.add_node("error_end", error_end_node)
    graph.add_node("evaluate", evaluate_node)
    graph.add_node("narrate", make_narrate_node(llm))
    graph.add_node("finalize", finalize_node)

    graph.set_entry_point("ingest")
    graph.add_conditional_edges(
        "ingest", route_after_ingest, {"error_end": "error_end", "evaluate": "evaluate"}
    )
    graph.add_edge("evaluate", "narrate")
    graph.add_edge("narrate", "finalize")
    graph.add_edge("error_end", END)
    graph.add_edge("finalize", END)

    return graph.compile()


def run_pipeline(
    settings: Settings,
    *,
    contracts: list[ContractRecord] | None = None,
    use_llm_narration: bool = True,
    evaluation_date: date | None = None,
    healthy_threshold_days: int | None = None,
    workflow_threshold_days: int | None = None,
) -> RunResult:
    """Compile-and-invoke convenience wrapper used by both the FastAPI router
    and any offline/CLI script. Raises PipelineExecutionError on failure;
    never raises a raw exception from inside the graph.
    """
    app = build_ag003_graph(settings)

    initial_state: PipelineState = {
        "contracts": contracts or [],
        "evaluation_date": evaluation_date or date.today(),
        "healthy_threshold_days": (
            healthy_threshold_days if healthy_threshold_days is not None else settings.healthy_threshold_days
        ),
        "workflow_threshold_days": (
            workflow_threshold_days
            if workflow_threshold_days is not None
            else settings.workflow_threshold_days
        ),
        "use_llm_narration": use_llm_narration,
    }

    started_at = datetime.now(timezone.utc)
    try:
        final_state = app.invoke(initial_state)
    except Exception as exc:  # noqa: BLE001
        raise PipelineExecutionError(f"AG-003 pipeline failed: {exc}") from exc
    finished_at = datetime.now(timezone.utc)

    if final_state.get("error"):
        raise PipelineExecutionError(final_state["error"])

    raw_records = final_state.get("records", [])
    records = [ContractLifecycleRecord(**r) for r in raw_records]

    total = len(records)
    evergreen = sum(1 for r in records if r.contract_type.strip().lower() == "evergreen")
    healthy = sum(1 for r in records if r.agent_decision == "No Action - Contract Healthy")
    renewal_window = sum(1 for r in records if r.agent_decision == "No Action - Renewal Window Open")
    renewal_workflow = sum(1 for r in records if r.agent_decision == "Start Renewal Workflow")
    lapsed = sum(1 for r in records if r.contract_status == "Lapsed")
    renewed_late = sum(1 for r in records if r.contract_status == "Renewed")
    evergreen_pct = round(100.0 * evergreen / total, 1) if total else 0.0

    llm_actually_attempted = use_llm_narration and settings.groq_enabled

    summary = RunSummary(
        contracts_processed=total,
        evergreen_count=evergreen,
        healthy_count=healthy,
        renewal_window_count=renewal_window,
        renewal_workflow_count=renewal_workflow,
        lapsed_count=lapsed,
        renewed_late_count=renewed_late,
        evergreen_pct=evergreen_pct,
        started_at=started_at,
        finished_at=finished_at,
        llm_narration_used=llm_actually_attempted,
        llm_fallback_count=final_state.get("llm_fallback_count", 0),
    )
    return RunResult(summary=summary, contracts=records)
