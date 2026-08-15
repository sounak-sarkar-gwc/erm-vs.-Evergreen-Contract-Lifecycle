from pathlib import Path

import pytest

from app.exceptions import DataValidationError
from app.storage.loaders import load_contracts_csv

DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "data"


def test_loads_bundled_contracts_feed():
    contracts = load_contracts_csv(DATA_DIR / "contracts_raw.csv", "contracts")
    assert len(contracts) == 34
    evergreen = [c for c in contracts if c.is_evergreen]
    term = [c for c in contracts if not c.is_evergreen]
    assert len(evergreen) == 12
    assert len(term) == 22


def test_missing_file_raises(tmp_path):
    with pytest.raises(DataValidationError):
        load_contracts_csv(tmp_path / "nope.csv", "contracts")


def test_unrecognized_contract_type_raises(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "contract_id,customer_id,customer_name,product_name,contract_type,start_date,end_date,"
        "annual_contract_value_usd,auto_renewal_enabled,renewal_term_months,renewal_confirmed_date\n"
        "CONT-1,CUST-1,Acme,VPN,Monthly,2024-01-01,2026-01-01,10000,No,12,\n",
        encoding="utf-8",
    )
    with pytest.raises(DataValidationError):
        load_contracts_csv(bad, "contracts")


def test_term_contract_missing_end_date_raises(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "contract_id,customer_id,customer_name,product_name,contract_type,start_date,end_date,"
        "annual_contract_value_usd,auto_renewal_enabled,renewal_term_months,renewal_confirmed_date\n"
        "CONT-1,CUST-1,Acme,VPN,Term-12M,2024-01-01,,10000,No,12,\n",
        encoding="utf-8",
    )
    with pytest.raises(DataValidationError):
        load_contracts_csv(bad, "contracts")


def test_duplicate_contract_id_raises(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "contract_id,customer_id,customer_name,product_name,contract_type,start_date,end_date,"
        "annual_contract_value_usd,auto_renewal_enabled,renewal_term_months,renewal_confirmed_date\n"
        "CONT-1,CUST-1,Acme,VPN,Evergreen,,,10000,N/A,N/A,\n"
        "CONT-1,CUST-2,Acme2,VPN,Evergreen,,,20000,N/A,N/A,\n",
        encoding="utf-8",
    )
    with pytest.raises(DataValidationError):
        load_contracts_csv(bad, "contracts")
