import io

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
client.__enter__()  # forces the lifespan (startup seed run) to execute for the whole test module


def test_health():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_contracts_seeded_on_startup():
    resp = client.get("/api/v1/contracts")
    assert resp.status_code == 200
    contracts = resp.json()
    assert len(contracts) == 34


def test_summary_counts_match_dataset_design():
    summary = client.get("/api/v1/contracts/meta/summary").json()
    assert summary["contracts_processed"] == 34
    assert summary["evergreen_count"] == 12
    assert summary["healthy_count"] == 8
    assert summary["renewal_workflow_count"] == 4
    assert summary["lapsed_count"] == 3  # 2 unrenewed + 1 auto-renewal-failed anomaly
    assert summary["evergreen_pct"] == round(100 * 12 / 34, 1)


def test_get_unknown_contract_returns_404():
    resp = client.get("/api/v1/contracts/CONT-DOES-NOT-EXIST")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"] == "record_not_found"
    assert "request_id" in body


def test_filter_by_contract_status():
    lapsed = client.get("/api/v1/contracts?contract_status=Lapsed").json()
    assert len(lapsed) == 3
    for r in lapsed:
        assert r["contract_status"] == "Lapsed"


def test_renewal_action_wrong_state_returns_409():
    contracts = client.get("/api/v1/contracts").json()
    evergreen = next(c for c in contracts if c["contract_type"] == "Evergreen")
    resp = client.post(
        f"/api/v1/contracts/{evergreen['contract_id']}/renewal-action",
        json={"decision": "Trigger Renewal", "initiated_by": "Test AM"},
    )
    assert resp.status_code == 409
    assert resp.json()["error"] == "invalid_action_state"


def test_renewal_action_trigger_succeeds():
    contracts = client.get("/api/v1/contracts").json()
    target = next(c for c in contracts if c["agent_decision"] == "Start Renewal Workflow")

    resp = client.post(
        f"/api/v1/contracts/{target['contract_id']}/renewal-action",
        json={
            "decision": "Trigger Renewal",
            "initiated_by": "A. Grant",
            "renewal_term_months": 24,
            "note": "Customer confirmed verbally, sending CPQ quote.",
        },
    )
    assert resp.status_code == 200
    updated = resp.json()
    assert updated["renewal_status"] == "Renewal In Progress"
    assert updated["renewal_initiated_date"] != ""
    assert updated["agent_decision"] == "Renewal Workflow Triggered"

    audit = client.get("/api/v1/contracts/meta/audit").json()
    assert any(a["contract_id"] == target["contract_id"] for a in audit)


def test_decommission_action_wrong_state_returns_409():
    contracts = client.get("/api/v1/contracts").json()
    healthy = next(c for c in contracts if c["agent_decision"] == "No Action - Contract Healthy")
    resp = client.post(
        f"/api/v1/contracts/{healthy['contract_id']}/decommission-action",
        json={"decision": "Approve", "approver": "Finance Test"},
    )
    assert resp.status_code == 409


def test_decommission_action_on_auto_renewal_failure_is_rejected():
    # This anomaly has decommission_requested=No by design -- it needs
    # investigation, not a decommission sign-off.
    contracts = client.get("/api/v1/contracts").json()
    anomaly = next(c for c in contracts if c["agent_decision"] == "Escalate - Auto-Renewal Failure")
    resp = client.post(
        f"/api/v1/contracts/{anomaly['contract_id']}/decommission-action",
        json={"decision": "Approve", "approver": "Finance Test"},
    )
    assert resp.status_code == 409


def test_decommission_action_approve_succeeds():
    contracts = client.get("/api/v1/contracts").json()
    target = next(c for c in contracts if c["agent_decision"] == "Request Decommission Approval")

    resp = client.post(
        f"/api/v1/contracts/{target['contract_id']}/decommission-action",
        json={"decision": "Approve", "approver": "R. Patel (Finance)", "note": "Customer confirmed non-renewal."},
    )
    assert resp.status_code == 200
    updated = resp.json()
    assert updated["decommission_approval_status"] == "Approved"
    assert updated["contract_status"] == "Decommissioned"
    assert updated["decommission_date"] != ""


def test_upload_rejects_bad_csv():
    bad_csv = b"not,a,valid,contracts,csv\n1,2,3,4,5\n"
    files = {"contracts_file": ("bad.csv", io.BytesIO(bad_csv), "text/csv")}
    resp = client.post("/api/v1/contracts/upload", files=files)
    assert resp.status_code == 400
    assert resp.json()["error"] == "data_validation_error"


def test_export_csv_has_header_and_rows():
    resp = client.get("/api/v1/contracts/meta/export.csv")
    assert resp.status_code == 200
    lines = resp.text.strip().splitlines()
    assert lines[0].startswith("contract_id,customer_id")
    assert len(lines) > 1
