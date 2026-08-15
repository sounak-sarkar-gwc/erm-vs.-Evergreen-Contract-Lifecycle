"""In-memory, thread-safe repository for contract lifecycle records and the
audit trail. Single-process POC store -- swap for a real DB later without
touching any other layer.
"""
from __future__ import annotations

import csv
import io
import threading
from datetime import datetime, timezone

from app.exceptions import InvalidActionStateError, RecordNotFoundError
from app.models.schemas import AuditEntry, ContractLifecycleRecord

CSV_COLUMNS = [
    "contract_id",
    "customer_id",
    "customer_name",
    "product_name",
    "contract_type",
    "start_date",
    "end_date",
    "annual_contract_value_usd",
    "auto_renewal_enabled",
    "renewal_term_months",
    "days_to_expiry",
    "contract_status",
    "renewal_status",
    "renewal_initiated_date",
    "decommission_requested",
    "decommission_approval_status",
    "decommission_date",
    "alert_type",
    "escalated_to",
    "agent_decision",
    "escalation_note",
    "audit_trail_id",
]

_RENEWABLE_STATUSES = {"Renewal Not Started", "Renewal Window Open", "Auto-Renewal Scheduled"}


class ContractStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: dict[str, ContractLifecycleRecord] = {}
        self._audit: list[AuditEntry] = []
        self._insertion_order: list[str] = []

    def clear(self) -> None:
        with self._lock:
            self._records.clear()
            self._audit.clear()
            self._insertion_order.clear()

    def bulk_upsert(self, records: list[ContractLifecycleRecord]) -> None:
        with self._lock:
            for record in records:
                if record.contract_id not in self._records:
                    self._insertion_order.append(record.contract_id)
                self._records[record.contract_id] = record

    def add_audit_entry(self, entry: AuditEntry) -> None:
        with self._lock:
            self._audit.append(entry)

    def get(self, contract_id: str) -> ContractLifecycleRecord:
        with self._lock:
            record = self._records.get(contract_id)
            if record is None:
                raise RecordNotFoundError(f"No contract with contract_id={contract_id!r}")
            return record

    def replace(self, contract_id: str, updated: ContractLifecycleRecord) -> None:
        with self._lock:
            if contract_id not in self._records:
                raise RecordNotFoundError(f"No contract with contract_id={contract_id!r}")
            self._records[contract_id] = updated

    def list(
        self,
        contract_status: str | None = None,
        agent_decision: str | None = None,
    ) -> list[ContractLifecycleRecord]:
        with self._lock:
            records = [self._records[cid] for cid in self._insertion_order if cid in self._records]
        if contract_status:
            records = [r for r in records if r.contract_status == contract_status]
        if agent_decision:
            records = [r for r in records if r.agent_decision == agent_decision]
        return records

    def list_audit(self) -> list[AuditEntry]:
        with self._lock:
            return list(self._audit)

    def assert_renewable(self, contract_id: str) -> ContractLifecycleRecord:
        record = self.get(contract_id)
        if record.renewal_status not in _RENEWABLE_STATUSES:
            raise InvalidActionStateError(
                f"contract_id={contract_id!r} has renewal_status={record.renewal_status!r}; "
                f"only {sorted(_RENEWABLE_STATUSES)} contracts can have a renewal action taken."
            )
        return record

    def assert_pending_decommission(self, contract_id: str) -> ContractLifecycleRecord:
        record = self.get(contract_id)
        if record.contract_status != "Lapsed" or record.decommission_requested != "Yes":
            raise InvalidActionStateError(
                f"contract_id={contract_id!r} has contract_status={record.contract_status!r} / "
                f"decommission_requested={record.decommission_requested!r}; only lapsed contracts "
                "with an open decommission request can be decommission-actioned."
            )
        return record

    def export_csv(self) -> str:
        with self._lock:
            records = [self._records[cid] for cid in self._insertion_order if cid in self._records]
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for record in records:
            writer.writerow(record.model_dump())
        return buffer.getvalue()


contract_store = ContractStore()


def now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return datetime.now(timezone.utc).date().isoformat()
