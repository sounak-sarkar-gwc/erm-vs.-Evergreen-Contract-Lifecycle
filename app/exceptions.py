"""Custom exception hierarchy for the AG-003 agent.

Distinct exception types let the FastAPI layer map each failure mode to the
right HTTP status and a clear, non-leaky message instead of a generic 500
for everything.
"""
from __future__ import annotations


class AG003Error(Exception):
    """Base class for all AG-003-specific errors."""


class DataValidationError(AG003Error):
    """Raised when the contracts CSV/upload fails schema validation."""


class RecordNotFoundError(AG003Error):
    """Raised when a requested contract_id / audit_trail_id doesn't exist."""


class InvalidActionStateError(AG003Error):
    """Raised when a renewal/decommission action is attempted on a contract
    that isn't currently in the right state for that action."""


class PipelineExecutionError(AG003Error):
    """Raised when the LangGraph pipeline fails in a way that isn't
    recoverable by the built-in guardrail fallbacks."""


class GroqUnavailableError(AG003Error):
    """Raised internally when the Groq narration call fails; callers should
    catch this and fall back to the deterministic template, never surface it
    as a hard failure to the end user."""
