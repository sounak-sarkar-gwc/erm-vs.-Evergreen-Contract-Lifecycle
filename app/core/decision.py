"""
Deterministic rule engine for AG-003: given one contract and today's date,
decide its lifecycle state -- pure date arithmetic and if/else, no LLM, no
confidence score. Evergreen contracts are excluded from expiry logic
entirely (by design, not an oversight); everything else buckets by
days_to_expiry against two configurable thresholds, with two extra real-world
wrinkles: auto-renewal changes whether the urgent window needs a human, and
a contract can be past its end_date but already confirmed-renewed (the CLM
record just hasn't caught up yet) -- which is a very different situation
from actually lapsed.

`today` is an explicit parameter (not date.today() baked in) specifically so
tests can pin a reference date and assert exact bucket boundaries without
flaking as real time passes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Optional

ContractStatus = Literal["Active", "Renewed", "Lapsed"]


@dataclass
class ContractRecord:
    contract_id: str
    customer_id: str
    customer_name: str
    product_name: str
    contract_type: str  # "Evergreen" or "Term-<N>M"
    start_date: str
    end_date: str  # "" for Evergreen
    annual_contract_value_usd: float
    auto_renewal_enabled: str  # "Yes" | "No" | "N/A"
    renewal_term_months: Optional[int]
    renewal_confirmed_date: str = ""  # "" if no renewal has been confirmed yet

    @property
    def is_evergreen(self) -> bool:
        return self.contract_type.strip().lower() == "evergreen"

    @property
    def term_months(self) -> Optional[int]:
        match = re.match(r"Term-(\d+)M$", self.contract_type.strip(), re.IGNORECASE)
        return int(match.group(1)) if match else None


@dataclass
class ContractResult:
    days_to_expiry: Optional[int]
    contract_status: ContractStatus
    renewal_status: str
    alert_type: str
    escalated_to: str
    agent_decision: str
    decommission_requested: str  # "Yes" | "No"
    decommission_approval_status: str  # "N/A" | "Pending" | "Approved" | "Rejected"
    template_note: str


def _parse_date(iso_date: str, field_name: str, contract_id: str) -> date:
    try:
        return datetime.strptime(iso_date, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"{contract_id}: {field_name} {iso_date!r} is not a valid YYYY-MM-DD date.") from exc


def evaluate_contract(
    contract: ContractRecord,
    today: date,
    healthy_threshold_days: int = 90,
    workflow_threshold_days: int = 30,
) -> ContractResult:
    if contract.is_evergreen:
        return ContractResult(
            days_to_expiry=None,
            contract_status="Active",
            renewal_status="N/A - Evergreen",
            alert_type="None",
            escalated_to="",
            agent_decision="No Action - Evergreen Contract",
            decommission_requested="No",
            decommission_approval_status="N/A",
            template_note=(
                f"{contract.customer_name}'s {contract.product_name} contract "
                f"({contract.contract_id}) is Evergreen -- excluded from expiry monitoring."
            ),
        )

    end = _parse_date(contract.end_date, "end_date", contract.contract_id)
    days_to_expiry = (end - today).days
    auto_renew = contract.auto_renewal_enabled.strip().lower() == "yes"
    renewal_confirmed = bool(contract.renewal_confirmed_date.strip())

    if days_to_expiry < 0:
        if renewal_confirmed:
            return ContractResult(
                days_to_expiry=days_to_expiry,
                contract_status="Renewed",
                renewal_status="Renewed - Late" + (" (Auto)" if auto_renew else ""),
                alert_type="Renewed After Expiry",
                escalated_to="Account Management",
                agent_decision="Continue Workflow - Renewal Confirmed",
                decommission_requested="No",
                decommission_approval_status="N/A",
                template_note=(
                    f"{contract.customer_name}'s {contract.product_name} contract "
                    f"({contract.contract_id}) lapsed {abs(days_to_expiry)} day(s) ago but a renewal "
                    "was confirmed after expiry -- no decommission needed."
                ),
            )
        if auto_renew:
            # Auto-renewal was supposed to fire and didn't -- an anomaly, not
            # a normal lapse, and it needs a different kind of attention.
            return ContractResult(
                days_to_expiry=days_to_expiry,
                contract_status="Lapsed",
                renewal_status="Auto-Renewal Failed",
                alert_type="Auto-Renewal Failure",
                escalated_to="Finance / Account Management",
                agent_decision="Escalate - Auto-Renewal Failure",
                decommission_requested="No",
                decommission_approval_status="N/A",
                template_note=(
                    f"{contract.customer_name}'s {contract.product_name} contract "
                    f"({contract.contract_id}) was set to auto-renew but lapsed "
                    f"{abs(days_to_expiry)} day(s) ago anyway -- needs investigation, not a "
                    "standard decommission."
                ),
            )
        return ContractResult(
            days_to_expiry=days_to_expiry,
            contract_status="Lapsed",
            renewal_status="Lapsed - Decommission Pending Approval",
            alert_type="Lapsed Without Renewal",
            escalated_to="Finance / Account Management",
            agent_decision="Request Decommission Approval",
            decommission_requested="Yes",
            decommission_approval_status="Pending",
            template_note=(
                f"{contract.customer_name}'s {contract.product_name} contract "
                f"({contract.contract_id}, ${contract.annual_contract_value_usd:,.0f} ACV) lapsed "
                f"{abs(days_to_expiry)} day(s) ago with no renewal -- decommission approval requested."
            ),
        )

    if days_to_expiry <= workflow_threshold_days:
        if auto_renew:
            return ContractResult(
                days_to_expiry=days_to_expiry,
                contract_status="Active",
                renewal_status="Auto-Renewal Scheduled",
                alert_type=f"Expiring in {workflow_threshold_days} Days",
                escalated_to="",
                agent_decision="No Action - Auto-Renewal Enabled",
                decommission_requested="No",
                decommission_approval_status="N/A",
                template_note=(
                    f"{contract.customer_name}'s {contract.product_name} contract "
                    f"({contract.contract_id}) expires in {days_to_expiry} day(s); auto-renewal is "
                    "enabled, so no action is needed."
                ),
            )
        return ContractResult(
            days_to_expiry=days_to_expiry,
            contract_status="Active",
            renewal_status="Renewal Not Started",
            alert_type=f"Expiring in {workflow_threshold_days} Days",
            escalated_to="Account Management",
            agent_decision="Start Renewal Workflow",
            decommission_requested="No",
            decommission_approval_status="N/A",
            template_note=(
                f"{contract.customer_name}'s {contract.product_name} contract "
                f"({contract.contract_id}, ${contract.annual_contract_value_usd:,.0f} ACV) expires in "
                f"{days_to_expiry} day(s) with no renewal started -- renewal workflow queued."
            ),
        )

    if days_to_expiry <= healthy_threshold_days:
        return ContractResult(
            days_to_expiry=days_to_expiry,
            contract_status="Active",
            renewal_status="Renewal Window Open",
            alert_type=f"Expiring in {healthy_threshold_days} Days",
            escalated_to="",
            agent_decision="No Action - Renewal Window Open",
            decommission_requested="No",
            decommission_approval_status="N/A",
            template_note=(
                f"{contract.customer_name}'s {contract.product_name} contract "
                f"({contract.contract_id}) expires in {days_to_expiry} day(s) -- within the renewal "
                "window, but not yet urgent."
            ),
        )

    return ContractResult(
        days_to_expiry=days_to_expiry,
        contract_status="Active",
        renewal_status="N/A - Not Yet Due",
        alert_type="None",
        escalated_to="",
        agent_decision="No Action - Contract Healthy",
        decommission_requested="No",
        decommission_approval_status="N/A",
        template_note=(
            f"{contract.customer_name}'s {contract.product_name} contract "
            f"({contract.contract_id}) is healthy -- {days_to_expiry} days remaining."
        ),
    )
