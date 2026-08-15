"""CSV ingestion for the raw contract feed, with schema validation.

Guardrail boundary: nothing downstream should ever see a blank contract_id,
an unparseable date, or a contract_type that's neither Evergreen nor a
recognizable Term-<N>M -- that gets rejected here, at the edge, before any
rule evaluation runs.
"""
from __future__ import annotations

import io
import re
from datetime import datetime
from pathlib import Path

import pandas as pd

from app.core.decision import ContractRecord
from app.exceptions import DataValidationError

REQUIRED_COLUMNS = [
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
    "renewal_confirmed_date",
]

_TERM_RE = re.compile(r"^Term-\d+M$", re.IGNORECASE)


def _parse_date_or_raise(value: str, label: str, source_label: str) -> None:
    if not value:
        return
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise DataValidationError(f"{source_label}: {label} {value!r} is not a valid YYYY-MM-DD date.") from exc


def _dataframe_to_records(df: pd.DataFrame, source_label: str) -> list[ContractRecord]:
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise DataValidationError(
            f"{source_label}: missing required column(s) {missing}. Found {list(df.columns)}."
        )

    df = df.fillna("")
    for col in REQUIRED_COLUMNS:
        df[col] = df[col].astype(str).str.strip()

    blank_id_mask = df["contract_id"] == ""
    if blank_id_mask.any():
        bad_rows = (df.index[blank_id_mask] + 2).tolist()
        raise DataValidationError(f"{source_label}: blank contract_id at row(s) {bad_rows}.")

    dupes = df["contract_id"][df["contract_id"].duplicated()].unique().tolist()
    if dupes:
        raise DataValidationError(f"{source_label}: duplicate contract_id value(s): {dupes}.")

    records: list[ContractRecord] = []
    for _, row in df.iterrows():
        cid = row["contract_id"]

        if not row["customer_id"] or not row["customer_name"] or not row["product_name"]:
            raise DataValidationError(
                f"{source_label}: {cid} is missing customer_id/customer_name/product_name."
            )

        contract_type = row["contract_type"]
        is_evergreen = contract_type.strip().lower() == "evergreen"
        if not is_evergreen and not _TERM_RE.match(contract_type):
            raise DataValidationError(
                f"{source_label}: {cid} has an unrecognized contract_type {contract_type!r} "
                "(expected 'Evergreen' or 'Term-<N>M')."
            )

        if not is_evergreen:
            if not row["end_date"]:
                raise DataValidationError(f"{source_label}: {cid} is a Term contract but has no end_date.")
            if not row["start_date"]:
                raise DataValidationError(f"{source_label}: {cid} is a Term contract but has no start_date.")

        _parse_date_or_raise(row["start_date"], "start_date", f"{source_label} ({cid})")
        _parse_date_or_raise(row["end_date"], "end_date", f"{source_label} ({cid})")
        _parse_date_or_raise(row["renewal_confirmed_date"], "renewal_confirmed_date", f"{source_label} ({cid})")

        try:
            acv = float(row["annual_contract_value_usd"]) if row["annual_contract_value_usd"] else 0.0
            if acv < 0:
                raise ValueError("ACV must be non-negative")
        except ValueError as exc:
            raise DataValidationError(
                f"{source_label}: {cid} has an invalid annual_contract_value_usd "
                f"{row['annual_contract_value_usd']!r}."
            ) from exc

        renewal_term_raw = row["renewal_term_months"]
        renewal_term_months = None
        if renewal_term_raw and renewal_term_raw.upper() != "N/A":
            try:
                renewal_term_months = int(float(renewal_term_raw))
            except ValueError as exc:
                raise DataValidationError(
                    f"{source_label}: {cid} has an invalid renewal_term_months {renewal_term_raw!r}."
                ) from exc

        records.append(
            ContractRecord(
                contract_id=cid,
                customer_id=row["customer_id"],
                customer_name=row["customer_name"],
                product_name=row["product_name"],
                contract_type=contract_type,
                start_date=row["start_date"],
                end_date=row["end_date"],
                annual_contract_value_usd=acv,
                auto_renewal_enabled=row["auto_renewal_enabled"],
                renewal_term_months=renewal_term_months,
                renewal_confirmed_date=row["renewal_confirmed_date"],
            )
        )
    return records


def load_contracts_csv(path: Path, source_label: str) -> list[ContractRecord]:
    if not path.exists():
        raise DataValidationError(f"{source_label}: file not found at {path}")
    try:
        df = pd.read_csv(path, dtype=str)
    except pd.errors.EmptyDataError as exc:
        raise DataValidationError(f"{source_label}: CSV file is empty.") from exc
    except pd.errors.ParserError as exc:
        raise DataValidationError(f"{source_label}: CSV could not be parsed ({exc}).") from exc

    if df.shape[0] == 0:
        raise DataValidationError(f"{source_label}: CSV has a header but no data rows.")

    return _dataframe_to_records(df, source_label)


def load_contracts_csv_bytes(content: bytes, source_label: str) -> list[ContractRecord]:
    try:
        df = pd.read_csv(io.BytesIO(content), dtype=str)
    except pd.errors.EmptyDataError as exc:
        raise DataValidationError(f"{source_label}: uploaded CSV is empty.") from exc
    except pd.errors.ParserError as exc:
        raise DataValidationError(f"{source_label}: uploaded CSV could not be parsed ({exc}).") from exc
    except UnicodeDecodeError as exc:
        raise DataValidationError(f"{source_label}: uploaded file is not valid UTF-8 text/CSV.") from exc

    if df.shape[0] == 0:
        raise DataValidationError(f"{source_label}: uploaded CSV has a header but no data rows.")

    return _dataframe_to_records(df, source_label)
