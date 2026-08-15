"""Deterministic, sequential audit-trail ID generation, matching the
RevGuard AG-003 naming convention (AUD-C30xx style)."""
from __future__ import annotations

AUDIT_ID_START = 6001


def audit_trail_id(index: int) -> str:
    return f"AUD-C{AUDIT_ID_START + index}"
