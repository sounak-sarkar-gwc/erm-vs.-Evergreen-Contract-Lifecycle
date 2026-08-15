"""
Groq-backed narration step (LangChain + LangGraph) for AG-003.

Scope of the LLM's job, deliberately narrow: turn ALREADY-DECIDED facts
(days to/past expiry, ACV, alert type, escalation target) into one short
escalation note for Account Management / Finance -- in the style of the
RevGuard dashboard's recommendation cards ("Ironclad Manufacturing's SIEM
contract expires in 15 days with no renewal started."). The LLM never
decides the lifecycle bucket, the escalation target, or the day count --
that's all app/core/decision.py. Its output is guardrail-checked to reject
any number or date it wasn't given.

If GROQ_API_KEY is unset, the Groq call errors out, or the guardrail
rejects the output twice, the caller falls back to the deterministic
template already computed in ContractResult.template_note.
"""
from __future__ import annotations

import logging

from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.config import Settings
from app.core.decision import ContractRecord, ContractResult
from app.exceptions import GroqUnavailableError
from app.guardrails.validators import (
    EscalationGuardContext,
    GuardrailValidationError,
    validate_escalation_text,
)

logger = logging.getLogger("ag003.llm")

_SYSTEM_PROMPT = (
    "You are a RevOps assistant writing a SHORT internal escalation note about a "
    "customer contract's renewal/lifecycle status, for an Account Management or "
    "Finance audience.\n"
    "You will be given pre-decided facts: the customer and product, whether the "
    "contract is healthy/in a renewal window/needs a renewal workflow/lapsed/renewed "
    "late, the day count, the annual contract value, and who it's escalated to (if "
    "anyone).\n"
    "Rules you MUST follow:\n"
    "1. Use ONLY the facts given to you. Never invent, calculate, or restate a "
    "different number or date.\n"
    "2. Write ONE plain sentence, no preamble, no markdown, no disclaimers.\n"
    "3. State the situation and the action plainly, the way a terse ops dashboard "
    "card would (e.g. \"X's Y contract expires in N days with no renewal started.\").\n"
    "4. Keep it under 300 characters."
)


def build_llm(settings: Settings):
    if not settings.groq_enabled:
        return None
    try:
        from langchain_groq import ChatGroq
    except ImportError:
        logger.warning("langchain-groq not installed; narration will use templates only.")
        return None

    return ChatGroq(
        api_key=settings.groq_api_key,
        model=settings.groq_model,
        temperature=0.0,
        timeout=settings.groq_timeout_seconds,
        max_retries=0,
    )


def _contract_number_suffix(contract_id: str) -> float | None:
    digits = "".join(ch for ch in contract_id if ch.isdigit())
    return float(digits) if digits else None


def _build_user_prompt(contract: ContractRecord, result: ContractResult) -> str:
    if contract.is_evergreen:
        return (
            f"contract_id = {contract.contract_id}\n"
            f"customer_name = {contract.customer_name}\n"
            f"product_name = {contract.product_name}\n"
            f"status = Evergreen (excluded from expiry monitoring)\n\n"
            "Write the escalation note now."
        )
    return (
        f"contract_id = {contract.contract_id}\n"
        f"customer_name = {contract.customer_name}\n"
        f"product_name = {contract.product_name}\n"
        f"days_to_expiry = {result.days_to_expiry}\n"
        f"annual_contract_value_usd = {contract.annual_contract_value_usd:.0f}\n"
        f"contract_status = {result.contract_status}\n"
        f"renewal_status = {result.renewal_status}\n"
        f"alert_type = {result.alert_type}\n"
        f"escalated_to = {result.escalated_to or 'nobody (no action needed)'}\n"
        f"agent_decision = {result.agent_decision}\n\n"
        "Write the escalation note now."
    )


@retry(
    reraise=True,
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
    retry=retry_if_exception_type(Exception),
)
def _invoke_llm(llm, messages) -> str:
    result = llm.invoke(messages)
    content = getattr(result, "content", None)
    if not content or not isinstance(content, str):
        raise GroqUnavailableError("Groq returned an empty/non-text response.")
    return content.strip()


def narrate_escalation(
    llm,
    contract: ContractRecord,
    result: ContractResult,
) -> tuple[str, str]:
    """Returns (note, source) where source is 'groq_llm' or 'template'.
    Never raises -- any failure degrades to the deterministic template.
    """
    if llm is None:
        return result.template_note, "template"

    from langchain_core.messages import HumanMessage, SystemMessage

    allowed_numbers: list[float] = [contract.annual_contract_value_usd]
    if result.days_to_expiry is not None:
        allowed_numbers.append(float(abs(result.days_to_expiry)))
    contract_number = _contract_number_suffix(contract.contract_id)
    if contract_number is not None:
        allowed_numbers.append(contract_number)

    allowed_dates = [d for d in (contract.end_date, contract.renewal_confirmed_date) if d]

    ctx = EscalationGuardContext(allowed_numbers=allowed_numbers, allowed_dates=allowed_dates)
    user_prompt = _build_user_prompt(contract, result)
    messages = [SystemMessage(content=_SYSTEM_PROMPT), HumanMessage(content=user_prompt)]

    for attempt in range(2):  # initial attempt + 1 corrective retry
        try:
            text = _invoke_llm(llm, messages)
        except Exception as exc:  # noqa: BLE001 - any Groq/network failure degrades gracefully
            logger.warning(
                "Groq narration call failed for %s (%s); falling back to template.",
                contract.contract_id,
                exc,
            )
            return result.template_note, "template"

        try:
            validate_escalation_text(text, ctx)
            return text, "groq_llm"
        except GuardrailValidationError as exc:
            logger.warning(
                "Groq narration for %s failed guardrail check (attempt %d): %s",
                contract.contract_id,
                attempt + 1,
                exc,
            )
            messages.append(
                HumanMessage(
                    content=(
                        f"That response was rejected: {exc}. "
                        "Rewrite as ONE compliant sentence using only the facts given."
                    )
                )
            )

    logger.warning(
        "Groq narration for %s failed guardrail checks twice; falling back to template.",
        contract.contract_id,
    )
    return result.template_note, "template"
