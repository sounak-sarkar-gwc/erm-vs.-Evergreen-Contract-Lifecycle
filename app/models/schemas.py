"""
Pydantic schemas for AG-003. Field constraints are the first guardrail
layer -- a record that would violate the schema is rejected at construction
time rather than persisted or served.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ContractStatusEnum(str, Enum):
    active = "Active"
    renewed = "Renewed"
    lapsed = "Lapsed"
    decommissioned = "Decommissioned"


class RenewalDecisionEnum(str, Enum):
    trigger = "Trigger Renewal"
    decline = "Decline"


class DecommissionDecisionEnum(str, Enum):
    approve = "Approve"
    reject = "Reject"


class ContractLifecycleRecord(BaseModel):
    """Mirrors the AG-003_Contract_Lifecycle.csv schema, plus
    `escalation_note` (Groq/template narrated) and `reason_source`."""

    model_config = ConfigDict(use_enum_values=True)

    contract_id: str
    customer_id: str
    customer_name: str
    product_name: str
    contract_type: str
    start_date: str = ""
    end_date: str = ""
    annual_contract_value_usd: float = Field(ge=0)
    auto_renewal_enabled: str
    renewal_term_months: Optional[int] = None
    days_to_expiry: Optional[int] = None
    contract_status: ContractStatusEnum
    renewal_status: str
    renewal_initiated_date: str = ""
    decommission_requested: str
    decommission_approval_status: str
    decommission_date: str = ""
    alert_type: str
    escalated_to: str = ""
    agent_decision: str
    escalation_note: str
    audit_trail_id: str

    reason_source: str = Field(
        default="template",
        description="'groq_llm' if escalation_note was narrated by Groq, 'template' otherwise.",
    )


class AuditEntry(BaseModel):
    audit_trail_id: str
    contract_id: str
    action: str
    performed_by: str
    contract_status: ContractStatusEnum
    timestamp: str


class RenewalActionRequest(BaseModel):
    decision: RenewalDecisionEnum
    initiated_by: str = Field(min_length=1, max_length=120)
    renewal_term_months: Optional[int] = Field(default=None, ge=1)
    note: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("initiated_by")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("initiated_by must not be blank")
        return v


class DecommissionActionRequest(BaseModel):
    decision: DecommissionDecisionEnum
    approver: str = Field(min_length=1, max_length=120)
    note: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("approver")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("approver must not be blank")
        return v


class RunRequest(BaseModel):
    use_llm_narration: bool = True
    healthy_threshold_days: Optional[int] = Field(default=None, ge=1)
    workflow_threshold_days: Optional[int] = Field(default=None, ge=0)

    @field_validator("workflow_threshold_days")
    @classmethod
    def _check_order(cls, v, info):
        healthy = info.data.get("healthy_threshold_days")
        if v is not None and healthy is not None and v >= healthy:
            raise ValueError("workflow_threshold_days must be lower than healthy_threshold_days")
        return v


class RunSummary(BaseModel):
    contracts_processed: int
    evergreen_count: int
    healthy_count: int
    renewal_window_count: int
    renewal_workflow_count: int
    lapsed_count: int
    renewed_late_count: int
    evergreen_pct: float
    started_at: datetime
    finished_at: datetime
    llm_narration_used: bool
    llm_fallback_count: int


class RunResult(BaseModel):
    summary: RunSummary
    contracts: list[ContractLifecycleRecord]


class ErrorResponse(BaseModel):
    error: str
    detail: str
    request_id: Optional[str] = None
