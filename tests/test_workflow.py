import io
import json
import os
import subprocess
import time
from pathlib import Path

import pytest
import pytesseract
from openpyxl import load_workbook

from backend.demo import DEMO_GSTIN, DEMO_PERIOD
from backend.extract import FIELDS

PERIOD = DEMO_PERIOD
Q = f"?period={PERIOD}"
PASSWORD = "a test password 123"


def register(client, name):
    response = client.post("/api/auth/register", json={
        "name": name, "company": f"{name} Test Company", "gstin": DEMO_GSTIN,
        "email": f"{name}@example.test", "password": PASSWORD,
    })
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["user"]["role"] == "admin" and "password" not in data["user"]
    return {"Authorization": f"Bearer {data['token']}"}


def wait_for_job(client, headers, job_id, period=PERIOD):
    end = time.monotonic() + 20
    while time.monotonic() < end:
        response = client.get("/api/jobs", params={"period": period}, headers=headers)
        assert response.is_success, response.text
        match = next((row for row in response.json()["jobs"] if row["id"] == job_id), None)
        if match and match["status"] not in ("Queued", "Running"):
            return match
        time.sleep(.08)
    raise AssertionError(f"Job {job_id} never finished")


def preview(client, headers, source, name, data, period=PERIOD):
    response = client.post(f"/api/uploads/{source}", data={"period": period}, files=[("files", (name, data))], headers=headers)
    assert response.status_code == 200, response.text
    return response.json()[0]


def commit(client, headers, item):
    response = client.post(f"/api/upload/{item['id']}/commit", headers=headers, json={"rows": item["rows"]})
    assert response.is_success, response.text
    return response.json()["saved"]


def test_authentication_profile_logout_and_roles(client):
    admin = register(client, "auth")
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/login", json={"email": "auth@example.test", "password": "bad"}).status_code == 401
    member = client.post("/api/auth/members", headers=admin, json={
        "name": "Analyst", "email": "analyst@example.test", "password": PASSWORD,
    })
    assert member.status_code == 201 and member.json()["role"] == "accountant"
    signed_in = client.post("/api/auth/login", json={"email": "analyst@example.test", "password": PASSWORD})
    assert signed_in.is_success, signed_in.text
    accountant = {"Authorization": f"Bearer {signed_in.json()['token']}"}
    assert client.get("/api/audit", headers=accountant).status_code == 403
    assert client.post("/api/jobs/start", headers=accountant, json={"period": PERIOD}).status_code == 403
    assert client.patch("/api/auth/me", headers=accountant, json={"name": "Updated Analyst"}).json()["name"] == "Updated Analyst"
    assert client.post("/api/auth/logout", headers=accountant).is_success
    assert client.get("/api/auth/me", headers=accountant).status_code == 401


def test_upload_isolation_reconciliation_correction_and_reports(client):
    admin, stranger = register(client, "workflow"), register(client, "stranger")
    pdf = client.get("/api/samples/invoice-pdf" + Q, headers=admin).content
    assert pdf.startswith(b"%PDF")
    assert "error" in preview(client, admin, "purchase", "invoice.exe", pdf)
    item = preview(client, admin, "purchase", "invoice.pdf", pdf)
    assert item["rows"][0]["invoice_number"] == "DEMO-001"
    assert client.get(f"/api/upload/{item['id']}", headers=stranger).status_code == 404
    assert commit(client, admin, item) == 1
    assert client.get("/api/documents/purchase" + Q, headers=admin).json()[0]["demo"]
    assert preview(client, admin, "purchase", "copy.pdf", pdf)["state"] == "Imported"
    assert client.get("/api/documents/purchase" + Q, headers=stranger).json() == []
    data = client.get("/api/samples/return-json" + Q, headers=admin).json()
    data["records"] = data["records"][:1]
    item = preview(client, admin, "return", "2b.json", json.dumps(data).encode())
    assert commit(client, admin, item) == 1
    run = client.post("/api/jobs/reconcile", headers=admin, json={"period": PERIOD})
    assert run.is_success, run.text
    job = wait_for_job(client, admin, run.json()["id"])
    assert job["status"] == "Completed" and job["report"], job
    result = client.get("/api/results" + Q, headers=admin).json()[0]
    assert result["status"] == "Fully Matched"
    assert client.get("/api/results" + Q, headers=stranger).json() == []
    assert client.get(f"/api/jobs/{job['id']}/logs", headers=stranger).status_code == 404
    workbook = client.get("/api/reports/complete/xlsx" + Q, headers=admin)
    assert workbook.is_success
    book = load_workbook(io.BytesIO(workbook.content))
    assert book["Records"]["A2"].value == "DEMO-001"
    assert book["Summary"]["B2"].value == "workflow Test Company"
    assert client.get("/api/reports/complete/pdf" + Q, headers=admin).content.startswith(b"%PDF")
    assert b"DEMO-001" in client.get("/api/reports/complete/csv" + Q, headers=admin).content
    assert client.post("/api/reports/selected" + Q, headers=stranger, json={"ids": [result["id"]]}).status_code == 404
    assert client.patch(f"/api/documents/purchase/{result['purchase_id']}", headers=stranger, json={"gst": "88"}).status_code == 404
    changed = client.patch(f"/api/documents/purchase/{result['purchase_id']}", headers=admin, json={"gst": "188"})
    assert changed.is_success
    assert client.get("/api/dashboard" + Q, headers=admin).json()["stale"]
    assert any(row["action"] == "Corrected invoice fields" for row in client.get("/api/audit", headers=admin).json())
    assert client.delete(f"/api/period/{PERIOD}", headers=admin).is_success
    assert client.get("/api/documents/purchase" + Q, headers=admin).json() == []
    assert client.get("/api/results" + Q, headers=admin).json() == []
    assert client.get(f"/api/jobs/{job['id']}/report", headers=admin).status_code == 404


def test_demo_labels_and_review_decisions(client):
    headers = register(client, "demo")
    response = client.post("/api/demo" + Q, headers=headers)
    assert response.json()["saved"] == 192
    job = wait_for_job(client, headers, response.json()["job_id"])
    assert job["status"] == "Completed" and job["audited_correct"] == job["audited_total"] == 192
    stats = client.get("/api/dashboard" + Q, headers=headers).json()
    assert stats["purchase_count"] == 100 and stats["statement_count"] == 92
    assert stats["counts"]["Fully Matched"] == 60
    assert stats["evaluation"]["accuracy"] == 100.0
    records = client.get("/api/results" + Q, headers=headers).json()
    partial = next(row for row in records if row["status"] == "Partial Match")
    assert client.patch(f"/api/results/{partial['id']}", headers=headers, json={"decision": "Approved"}).json() == {"decision": "Approved"}
    assert client.post("/api/reports/selected" + Q, headers=headers, json={"ids": [partial["id"]]}).content.count(b"Approved") == 1
    assert client.post("/api/demo" + Q, headers=headers).json()["saved"] == 0


def test_portal_shaped_json_and_workbook_preview(client):
    headers = register(client, "formats")
    payload = {"data": {"gstin": DEMO_GSTIN, "rtnprd": "042026", "docdata": {
        "b2b": [{"ctin": "27SYNTH1234A1Z1", "trdnm": "Synthetic Supplier", "inv": [
            {"inum": "001-A", "dt": "01-04-2026", "val": 118.0, "itms": [
                {"itm_det": {"txval": 100, "camt": 9, "samt": 9}},
            ]},
        ]}],
        "cdnr": [{"ctin": "27SYNTH1234A1Z1", "nt": [{"ntnum": "001-C", "dt": "03-04-2026", "typ": "C", "txval": 100, "igst": 18}]}],
    }}}
    item = preview(client, headers, "return", "statement.json", json.dumps(payload).encode())
    assert len(item["rows"]) == 2 and item["errors"] == {}
    assert commit(client, headers, item) == 2
    rows = client.get("/api/documents/return" + Q, headers=headers).json()
    assert rows[0]["invoice_number"] == "001-A" and rows[0]["gst"] == "18.00"
    assert rows[1]["document_type"] == "CREDIT_NOTE"
    payload["data"]["rtnprd"] = "052026"
    assert "period differs" in preview(client, headers, "return", "other-month.json", json.dumps(payload).encode())["error"]
    sample = client.get("/api/samples/purchase-xlsx" + Q, headers=headers).content
    item = preview(client, headers, "purchase", "sample.xlsx", sample)
    assert len(item["rows"]) == 100 and item["rows"][0]["data_source"] == "Demonstration"


def test_folder_bot_archives_retries_and_prevents_duplicate_processing(client):
    headers = register(client, "automation")
    settings = client.get("/api/jobs" + Q, headers=headers).json()
    purchase_file = Path(settings["folders"]["purchase"]) / "purchase.csv"
    return_file = Path(settings["folders"]["gstr2b"]) / "return.json"
    bad = purchase_file.with_name("bad.exe")
    data = client.get("/api/samples/purchase-csv" + Q, headers=headers).content
    purchase_file.write_bytes(data)
    return_file.write_bytes(client.get("/api/samples/return-json" + Q, headers=headers).content)
    bad.write_bytes(b"unsupported")
    earlier = time.time() - 5
    for path in (purchase_file, return_file, bad):
        os.utime(path, (earlier, earlier))
    first = client.post("/api/jobs/start", headers=headers, json={"period": PERIOD, "interval": 60})
    assert first.is_success, first.text
    job = wait_for_job(client, headers, first.json()["job_id"])
    assert job["processed"] == 3 and job["succeeded"] == 1 and job["failed"] == 1 and job["review"] == 1, job
    assert job["status"] == "Awaiting Manual Review"
    assert (Path(settings["folders"]["completed"]) / "purchase" / "purchase.csv").is_file()
    assert (Path(settings["folders"]["failed"]) / "purchase" / "bad.exe").is_file()
    assert client.get(f"/api/jobs/{job['id']}/report", headers=headers).content.startswith(b"%PDF")
    item = client.get("/api/uploads/return" + Q, headers=headers).json()[0]
    inspected = client.get(f"/api/upload/{item['id']}", headers=headers).json()
    assert commit(client, headers, inspected) == 92
    retry = client.post("/api/jobs/retry", headers=headers, json={"period": PERIOD})
    job = wait_for_job(client, headers, retry.json()["job_id"])
    assert job["processed"] == 2 and job["failed"] == 1
    assert (Path(settings["folders"]["completed"]) / "return" / "return.json").is_file()
    assert client.post("/api/jobs/stop", headers=headers, json={"period": PERIOD}).is_success
    duplicate = purchase_file.with_name("copy.csv")
    duplicate.write_bytes(data)
    os.utime(duplicate, (earlier, earlier))
    again = client.post("/api/jobs/start", headers=headers, json={"period": PERIOD, "interval": 60})
    job = wait_for_job(client, headers, again.json()["job_id"])
    assert job["processed"] == 1 and job["succeeded"] == 0 and job["failed"] == 0
    assert len(client.get("/api/documents/purchase" + Q, headers=headers).json()) == 100
    client.post("/api/jobs/stop", headers=headers, json={"period": PERIOD})


def test_scanned_invoice_when_tesseract_available(client):
    try:
        subprocess.run([pytesseract.pytesseract.tesseract_cmd, "--version"], check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("Tesseract OCR is not installed.")
    headers = register(client, "ocr")
    response = client.post("/api/evaluation/ocr" + Q, headers=headers)
    assert response.is_success, response.text
    assert response.json()["total"] == len(FIELDS)
    assert response.json()["correct"] >= 9
    raw = client.get("/api/samples/invoice-png" + Q, headers=headers).content
    item = preview(client, headers, "purchase", "scan.png", raw)
    assert item["method"] == "OCR" and item["rows"][0]["invoice_number"] == "DEMO-001"
