"""
Proves the escalation-note guardrail rejects a hallucinated number/date and
falls back to the deterministic template, without needing a live Groq call.
Includes a regression test for comma-grouped dollar amounts ("$150,000"),
which a naive digit-scanner would chop into "150" and "000" and wrongly
reject as fabricated.
"""
from datetime import date

from app.core.decision import ContractRecord, evaluate_contract
from app.graph.llm import narrate_escalation
from app.guardrails.validators import (
    EscalationGuardContext,
    GuardrailValidationError,
    validate_escalation_text,
)

TODAY = date(2026, 8, 16)


class _FakeMessage:
    def __init__(self, content: str):
        self.content = content


class _FakeLLM:
    def __init__(self, responses: list[str]):
        self._responses = list(responses)

    def invoke(self, messages):
        return _FakeMessage(self._responses.pop(0))


def _urgent_contract_and_result():
    contract = ContractRecord(
        contract_id="CONT-50010",
        customer_id="CUST-1",
        customer_name="Ironclad Manufacturing",
        product_name="SIEM Log Management",
        contract_type="Term-36M",
        start_date="2023-09-15",
        end_date="2026-08-31",
        annual_contract_value_usd=150000.0,
        auto_renewal_enabled="No",
        renewal_term_months=36,
    )
    result = evaluate_contract(contract, TODAY)
    return contract, result


def test_validator_accepts_comma_grouped_dollar_amount():
    _, result = _urgent_contract_and_result()
    ctx = EscalationGuardContext(allowed_numbers=[150000.0, 15.0, 50010.0], allowed_dates=[])
    validate_escalation_text(
        "Ironclad Manufacturing's SIEM Log Management contract ($150,000 ACV) expires "
        "in 15 days with no renewal started -- renewal workflow queued.",
        ctx,
    )  # should not raise


def test_validator_rejects_fabricated_number():
    ctx = EscalationGuardContext(allowed_numbers=[150000.0, 15.0], allowed_dates=[])
    try:
        validate_escalation_text("This contract is worth $999,000 and expires soon.", ctx)
        assert False, "expected GuardrailValidationError for a fabricated ACV"
    except GuardrailValidationError:
        pass


def test_validator_rejects_fabricated_date():
    ctx = EscalationGuardContext(allowed_numbers=[150000.0, 15.0], allowed_dates=["2026-08-31"])
    try:
        validate_escalation_text("This contract expires on 2099-01-01.", ctx)
        assert False, "expected GuardrailValidationError for a fabricated date"
    except GuardrailValidationError:
        pass


def test_validator_ignores_digits_embedded_in_contract_id():
    ctx = EscalationGuardContext(allowed_numbers=[150000.0, 15.0, 50010.0], allowed_dates=["2026-08-31"])
    validate_escalation_text(
        "Contract CONT-50010 ($150,000 ACV) expires in 15 days, end date 2026-08-31.",
        ctx,
    )  # should not raise


def test_narrate_escalation_falls_back_when_llm_hallucinates():
    contract, result = _urgent_contract_and_result()
    fake_llm = _FakeLLM(
        [
            "This $999,000 contract needs urgent attention!",
            "Please renew this $500,000 deal immediately.",
        ]
    )
    text, source = narrate_escalation(fake_llm, contract, result)
    assert source == "template"
    assert text == result.template_note


def test_narrate_escalation_accepts_valid_llm_output():
    contract, result = _urgent_contract_and_result()
    fake_llm = _FakeLLM(
        ["Ironclad Manufacturing's SIEM Log Management contract expires in 15 days ($150,000 ACV)."]
    )
    text, source = narrate_escalation(fake_llm, contract, result)
    assert source == "groq_llm"
    assert "15" in text


def test_narrate_escalation_falls_back_when_llm_call_raises():
    contract, result = _urgent_contract_and_result()

    class _BrokenLLM:
        def invoke(self, messages):
            raise RuntimeError("simulated Groq outage")

    text, source = narrate_escalation(_BrokenLLM(), contract, result)
    assert source == "template"
    assert text == result.template_note
