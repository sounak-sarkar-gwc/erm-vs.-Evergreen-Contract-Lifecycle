"""
One-off, reproducible generator for app/data/contracts_raw.csv -- the
synthetic "raw CLM/CRM contract feed" this agent's pipeline reads.

Anchored to REFERENCE_DATE (2026-08-16, matching this project's "current as
of Aug 2026" framing) so the seeded end_dates land in the intended
day-count buckets *as of that date*. Since the pipeline itself always uses
the real current date at evaluation time (not this reference date), the
bucket a contract falls into will drift slowly as real time passes -- that
is correct, realistic behavior for a lifecycle monitor, not a bug. Targets
below are deliberately set with margin away from the 90/30/0-day bucket
boundaries so the sample data's *story* (which contracts are healthy vs.
urgent vs. lapsed) stays intact for a long while after generation.

Run: python scripts/generate_sample_contracts.py
"""
from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 20260816
REFERENCE_DATE = date(2026, 8, 16)
OUT_PATH = Path(__file__).resolve().parent.parent / "app" / "data" / "contracts_raw.csv"

CUSTOMERS = [
    ("CUST-30001", "Meridian Manufacturing Co."),
    ("CUST-30002", "Sterling Capital Advisors"),
    ("CUST-30003", "Northwind MSP Solutions"),
    ("CUST-30004", "Cobalt Endpoint Security"),
    ("CUST-30005", "Vertex Data Systems"),
    ("CUST-30006", "Glenview Health Partners"),
    ("CUST-30007", "Silverline IT Group"),
    ("CUST-30008", "Lumina Healthcare Systems"),
    ("CUST-30009", "Fairmont Property Group"),
    ("CUST-30010", "Horizon Biotech Labs"),
    ("CUST-30011", "Cobblestone Law Group"),
    ("CUST-30012", "Pinegrove Real Estate Trust"),
    ("CUST-30013", "Ironclad Manufacturing"),
    ("CUST-30014", "Willowbrook School District"),
    ("CUST-30015", "Tidewater Marine Logistics"),
    ("CUST-30016", "Oakridge Municipal Services"),
    ("CUST-30017", "Falcon Point Energy"),
    ("CUST-30018", "Crestpoint Retail Holdings"),
    ("CUST-30019", "Cascade Freight Systems"),
    ("CUST-30020", "Harborview Legal Partners"),
]

PRODUCTS = [
    "Secure VPN Access", "DNS Filtering", "Cloud Backup Standard",
    "Patch Management", "Remote Monitoring & Management", "Email Security Gateway",
    "Managed Detection & Response", "Endpoint Detection & Response", "SIEM Log Management",
]

COLUMNS = [
    "contract_id", "customer_id", "customer_name", "product_name", "contract_type",
    "start_date", "end_date", "annual_contract_value_usd", "auto_renewal_enabled",
    "renewal_term_months", "renewal_confirmed_date",
]


def build_rows() -> list[dict]:
    rng = random.Random(SEED)
    rows: list[dict] = []
    next_id = 50001

    def new_row(**overrides) -> dict:
        nonlocal next_id
        cust_id, cust_name = rng.choice(CUSTOMERS)
        product = rng.choice(PRODUCTS)
        acv = rng.choice([24000, 36000, 48000, 60000, 75000, 90000, 120000, 150000, 180000])
        row = {
            "contract_id": f"CONT-{next_id}",
            "customer_id": cust_id,
            "customer_name": cust_name,
            "product_name": product,
            "contract_type": "Evergreen",
            "start_date": "",
            "end_date": "",
            "annual_contract_value_usd": acv,
            "auto_renewal_enabled": "N/A",
            "renewal_term_months": "N/A",
            "renewal_confirmed_date": "",
        }
        row.update(overrides)
        next_id += 1
        return row

    def term_row(days_to_expiry: int, term_months: int, auto_renew: bool, renewal_confirmed_days_ago: int | None = None):
        end_date = REFERENCE_DATE + timedelta(days=days_to_expiry)
        start_date = end_date - timedelta(days=365 * (term_months // 12))
        renewal_confirmed_date = ""
        if renewal_confirmed_days_ago is not None:
            renewal_confirmed_date = (REFERENCE_DATE - timedelta(days=renewal_confirmed_days_ago)).isoformat()
        return new_row(
            contract_type=f"Term-{term_months}M",
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            auto_renewal_enabled="Yes" if auto_renew else "No",
            renewal_term_months=term_months,
            renewal_confirmed_date=renewal_confirmed_date,
        )

    # 12 Evergreen (~35% of 34 total)
    for _ in range(12):
        rows.append(new_row())

    # 8 healthy (well clear of the 90-day boundary)
    for days in [412, 340, 275, 240, 210, 180, 150, 103]:
        rows.append(term_row(days, rng.choice([12, 24, 36]), auto_renew=rng.choice([True, False])))

    # 4 renewal-window-open (31-89 days, kept away from both edges)
    for days in [75, 62, 50, 45]:
        rows.append(term_row(days, rng.choice([12, 24, 36]), auto_renew=False))

    # 4 urgent, no auto-renewal -> Start Renewal Workflow
    for days in [25, 18, 12, 6]:
        rows.append(term_row(days, rng.choice([12, 24, 36]), auto_renew=False))

    # 2 urgent, auto-renewal enabled -> No Action - Auto-Renewal Enabled
    for days in [20, 9]:
        rows.append(term_row(days, rng.choice([12, 24, 36]), auto_renew=True))

    # 2 lapsed, unrenewed -> Request Decommission Approval
    for days in [-15, -48]:
        rows.append(term_row(days, rng.choice([12, 24, 36]), auto_renew=False))

    # 1 lapsed but renewed late (renewal_confirmed_date present)
    rows.append(term_row(-15, 24, auto_renew=False, renewal_confirmed_days_ago=9))

    # 1 lapsed with auto-renewal enabled but it failed to fire
    rows.append(term_row(-20, 36, auto_renew=True))

    rng.shuffle(rows)
    for i, row in enumerate(rows, start=1):
        row["contract_id"] = f"CONT-{50000 + i}"
    return rows


def main() -> None:
    rows = build_rows()
    with OUT_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows to {OUT_PATH}")


if __name__ == "__main__":
    main()
