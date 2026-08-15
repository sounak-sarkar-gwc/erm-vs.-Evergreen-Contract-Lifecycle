from datetime import date

from app.core.decision import ContractRecord, evaluate_contract

TODAY = date(2026, 8, 16)


def _contract(**overrides) -> ContractRecord:
    base = dict(
        contract_id="CONT-1",
        customer_id="CUST-1",
        customer_name="Acme Co",
        product_name="Secure VPN Access",
        contract_type="Term-24M",
        start_date="2024-08-16",
        end_date="2026-11-16",  # 92 days out by default
        annual_contract_value_usd=60000.0,
        auto_renewal_enabled="No",
        renewal_term_months=24,
        renewal_confirmed_date="",
    )
    base.update(overrides)
    return ContractRecord(**base)


def test_evergreen_excluded_from_expiry_logic():
    c = _contract(contract_type="Evergreen", end_date="", start_date="2022-01-01")
    result = evaluate_contract(c, TODAY)
    assert result.days_to_expiry is None
    assert result.contract_status == "Active"
    assert result.renewal_status == "N/A - Evergreen"
    assert result.agent_decision == "No Action - Evergreen Contract"
    assert result.escalated_to == ""


def test_healthy_contract_over_90_days():
    c = _contract(end_date=(TODAY.replace(year=TODAY.year + 1)).isoformat())  # ~365 days out
    result = evaluate_contract(c, TODAY)
    assert result.days_to_expiry > 90
    assert result.agent_decision == "No Action - Contract Healthy"
    assert result.renewal_status == "N/A - Not Yet Due"


def test_renewal_window_open_30_to_90_days():
    from datetime import timedelta

    c = _contract(end_date=(TODAY + timedelta(days=60)).isoformat())
    result = evaluate_contract(c, TODAY)
    assert result.days_to_expiry == 60
    assert result.agent_decision == "No Action - Renewal Window Open"
    assert result.escalated_to == ""


def test_urgent_workflow_under_30_days_no_auto_renewal():
    from datetime import timedelta

    c = _contract(end_date=(TODAY + timedelta(days=15)).isoformat(), auto_renewal_enabled="No")
    result = evaluate_contract(c, TODAY)
    assert result.days_to_expiry == 15
    assert result.agent_decision == "Start Renewal Workflow"
    assert result.renewal_status == "Renewal Not Started"
    assert result.escalated_to == "Account Management"


def test_urgent_window_with_auto_renewal_needs_no_action():
    from datetime import timedelta

    c = _contract(end_date=(TODAY + timedelta(days=15)).isoformat(), auto_renewal_enabled="Yes")
    result = evaluate_contract(c, TODAY)
    assert result.agent_decision == "No Action - Auto-Renewal Enabled"
    assert result.escalated_to == ""


def test_lapsed_without_renewal_requests_decommission():
    from datetime import timedelta

    c = _contract(end_date=(TODAY - timedelta(days=15)).isoformat(), auto_renewal_enabled="No")
    result = evaluate_contract(c, TODAY)
    assert result.days_to_expiry == -15
    assert result.contract_status == "Lapsed"
    assert result.agent_decision == "Request Decommission Approval"
    assert result.decommission_requested == "Yes"
    assert result.decommission_approval_status == "Pending"
    assert result.escalated_to == "Finance / Account Management"


def test_lapsed_but_renewed_late():
    from datetime import timedelta

    c = _contract(
        end_date=(TODAY - timedelta(days=15)).isoformat(),
        auto_renewal_enabled="No",
        renewal_confirmed_date=(TODAY - timedelta(days=9)).isoformat(),
    )
    result = evaluate_contract(c, TODAY)
    assert result.contract_status == "Renewed"
    assert result.agent_decision == "Continue Workflow - Renewal Confirmed"
    assert result.decommission_requested == "No"


def test_lapsed_with_auto_renewal_enabled_but_failed():
    from datetime import timedelta

    c = _contract(end_date=(TODAY - timedelta(days=20)).isoformat(), auto_renewal_enabled="Yes")
    result = evaluate_contract(c, TODAY)
    assert result.contract_status == "Lapsed"
    assert result.agent_decision == "Escalate - Auto-Renewal Failure"
    assert result.decommission_requested == "No"  # this is an anomaly, not a normal decommission
    assert result.escalated_to == "Finance / Account Management"


def test_boundary_exactly_90_days_is_healthy_not_window():
    from datetime import timedelta

    c = _contract(end_date=(TODAY + timedelta(days=90)).isoformat())
    result = evaluate_contract(c, TODAY)
    assert result.agent_decision == "No Action - Renewal Window Open"  # 90 <= 90, inclusive


def test_boundary_exactly_30_days_triggers_workflow():
    from datetime import timedelta

    c = _contract(end_date=(TODAY + timedelta(days=30)).isoformat(), auto_renewal_enabled="No")
    result = evaluate_contract(c, TODAY)
    assert result.agent_decision == "Start Renewal Workflow"  # 30 <= 30, inclusive


def test_custom_thresholds_are_respected():
    from datetime import timedelta

    c = _contract(end_date=(TODAY + timedelta(days=50)).isoformat(), auto_renewal_enabled="No")
    result = evaluate_contract(c, TODAY, healthy_threshold_days=120, workflow_threshold_days=60)
    assert result.agent_decision == "Start Renewal Workflow"  # 50 <= 60 under custom thresholds
