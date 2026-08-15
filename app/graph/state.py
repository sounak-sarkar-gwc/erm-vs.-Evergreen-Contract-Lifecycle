"""LangGraph state definition for the AG-003 pipeline.

Linear DAG over the whole batch, same shape as AG-001/AG-002:
`ingest -> evaluate -> narrate -> finalize`, with `ingest` having a
conditional edge to `error_end` on bad/missing input.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional, TypedDict

from app.core.decision import ContractRecord, ContractResult


class EvaluatedContract(TypedDict):
    contract: ContractRecord
    result: ContractResult


class NarratedContract(TypedDict):
    contract: ContractRecord
    result: ContractResult
    final_note: str
    reason_source: str


class PipelineState(TypedDict, total=False):
    contracts_csv_path: Optional[str]
    contracts: list[ContractRecord]

    evaluation_date: date
    healthy_threshold_days: int
    workflow_threshold_days: int
    use_llm_narration: bool

    evaluated: list[EvaluatedContract]
    narrated: list[NarratedContract]

    records: list[dict[str, Any]]
    llm_fallback_count: int
    error: Optional[str]
