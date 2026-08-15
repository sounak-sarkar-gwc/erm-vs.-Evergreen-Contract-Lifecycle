"""
Output guardrails for the Groq escalation-note narration step.

The LLM is only ever asked to phrase a sentence around facts we already
computed deterministically (days_to_expiry, annual_contract_value_usd,
end_date/renewal_confirmed_date, contract_id) -- see app/core/decision.py.
It must never introduce a number or date of its own. Same two-pass approach
proven out in AG-001/AG-002: dates are matched against the allowed-date list
first and stripped out, then remaining digit runs are checked against the
allowed-number list, with a word-boundary check so a number embedded in an
ID (e.g. "50019" in "CONT-50019") isn't double-counted as a separate stray
figure.

New here vs. AG-002: dollar amounts are often written with thousands
separators ("$150,000"), which a naive digit-scanner would chop into "150"
and "000" and reject as fabricated. The number regex here matches
comma-grouped numbers as a single token before falling back to a plain
digit run.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")

# Comma-grouped numbers ("150,000" / "1,234.56") are tried first as a single
# token; the second alternative is the same word-boundary-guarded plain
# digit run used in AG-001/AG-002.
_NUMBER_RE = re.compile(r"(?<!\w)-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<!\w)-?\d+(?:\.\d+)?")

_FORBIDDEN_PHRASES = (
    "as an ai",
    "i cannot",
    "i can't",
    "i recommend",
    "i suggest",
    "disclaimer",
    "note:",
    "i'm not able",
    "language model",
    "guaranteed",
)

MAX_NOTE_LENGTH = 500
MIN_NOTE_LENGTH = 15


class GuardrailValidationError(ValueError):
    """Raised when a generated escalation_note fails a guardrail check.
    Callers must catch this and fall back to the deterministic template --
    it must never propagate up as an unhandled 500.
    """


@dataclass
class EscalationGuardContext:
    allowed_numbers: list[float] = field(default_factory=list)
    allowed_dates: list[str] = field(default_factory=list)


def extract_numbers(text: str) -> list[float]:
    return [float(m.replace(",", "")) for m in _NUMBER_RE.findall(text)]


def validate_escalation_text(text: str, ctx: EscalationGuardContext) -> None:
    if not text or not text.strip():
        raise GuardrailValidationError("Generated escalation note is empty.")

    cleaned = text.strip()

    if len(cleaned) < MIN_NOTE_LENGTH:
        raise GuardrailValidationError(
            f"Generated note is too short ({len(cleaned)} chars, min {MIN_NOTE_LENGTH})."
        )
    if len(cleaned) > MAX_NOTE_LENGTH:
        raise GuardrailValidationError(
            f"Generated note is too long ({len(cleaned)} chars, max {MAX_NOTE_LENGTH})."
        )

    lowered = cleaned.lower()
    for phrase in _FORBIDDEN_PHRASES:
        if phrase in lowered:
            raise GuardrailValidationError(f"Generated note contains a disallowed phrase: {phrase!r}.")

    found_dates = _DATE_RE.findall(cleaned)
    for d in found_dates:
        if d not in ctx.allowed_dates:
            raise GuardrailValidationError(
                f"Generated note cites a date ({d}) that isn't one of the pre-computed "
                f"dates {ctx.allowed_dates}. The LLM may not invent a date."
            )

    text_without_dates = _DATE_RE.sub(" ", cleaned)
    found_numbers = extract_numbers(text_without_dates)
    for n in found_numbers:
        if not any(abs(n - allowed) <= 1e-6 for allowed in ctx.allowed_numbers):
            raise GuardrailValidationError(
                f"Generated note cites a number ({n}) that does not match any pre-computed "
                f"value {ctx.allowed_numbers}. The LLM may not invent a figure."
            )
