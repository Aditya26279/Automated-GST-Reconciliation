import io
import os
import time
from pathlib import Path

from openpyxl import Workbook, load_workbook

from backend import automation
from backend.db import Company, Job, Session, now
from backend.demo import DEMO_GSTIN, DEMO_PERIOD
from backend.extract import text_row
from backend.reconcile import MATCH
from test_workflow import Q, commit, preview, register, wait_for_job


def reconcile(client, headers, period=DEMO_PERIOD):
    response = client.post("/api/jobs/reconcile", headers=headers, json={"period": period})
    assert response.is_success, response.text
    return wait_for_job(client, headers, response.json()["id"])


def test_dashboard_tracks_live_records_and_freezes_run_measurements(client):
    headers = register(client, "live-dashboard")
    dashboard = client.get("/api/dashboard" + Q, headers=headers).json()
    assert dashboard["periods"] == [] and dashboard["timeline"] == []
    assert dashboard["purchase_count"] == dashboard["total_results"] == 0
    assert dashboard["progress"]["run_id"] is None and dashboard["evaluation"]["accuracy"] is None

    columns = "supplier_gstin,invoice_number,invoice_date,taxable,cgst,sgst"
    row = "27SYNTH1234A1Z1,01/APR,2026-04-07,100,9,9"
    raw = f"{columns}\n{row}\n".encode()
    for source in ("purchase", "return"):
        assert commit(client, headers, preview(client, headers, source, f"{source}.csv", raw)) == 1
    run = reconcile(client, headers)
    assert run["status"] == "Completed"
    dash = client.get("/api/dashboard" + Q, headers=headers).json()
    assert dash["purchase_gst"] == dash["statement_gst"] == dash["matched_gst"] == "18.00"
    assert dash["progress"]["matched_share"] == 100
    assert dash["timeline"] == [{"period": DEMO_PERIOD, "matched": 1, "exceptions": 0}]
    assert dash["evaluation"]["evaluated_jobs"] == 1

    again = row.replace("01/APR", "02/APR")
    item = preview(client, headers, "purchase", "extras.csv", f"{columns}\n{again}\n".encode())
    assert commit(client, headers, item) == 1
    assert client.patch("/api/settings", headers=headers, json={"tolerance": "0", "manual_seconds": 30}).is_success
    changed = client.get("/api/dashboard" + Q, headers=headers).json()
    assert changed["stale"] and changed["purchase_count"] == 2
    assert changed["progress"]["purchases_compared"] == 1
    assert changed["progress"]["matched_share"] == 100
    assert changed["evaluation"]["estimated_manual_seconds"] == dash["evaluation"]["estimated_manual_seconds"]

    assert reconcile(client, headers)["status"] == "Completed"
    refreshed = client.get("/api/dashboard" + Q, headers=headers).json()
    assert refreshed["stale"] is False
    assert refreshed["evaluation"]["estimated_manual_seconds"] == 60
    assert refreshed["progress"]["matched_share"] == 50
    assert refreshed["potential"] == "18.00"


def test_review_history_versioned_corrections_and_exports(client):
    opened = client.post("/api/auth/demo").json()
    assert opened["saved"] == 192
    headers = {"Authorization": f"Bearer {opened['token']}"}
    other = register(client, "history-elsewhere")
    old_job = wait_for_job(client, headers, opened["job_id"])
    results = client.get("/api/results" + Q, headers=headers).json()
    partial = next(row for row in results if row["status"] == "Partial Match")
    path = f"/api/results/{partial['id']}"
    assert client.patch(path, headers=headers, json={"decision": "Approved"}).is_success
    latest_job = reconcile(client, headers)
    latest = client.get("/api/results" + Q, headers=headers).json()
    retained = next(row for row in latest if row["purchase_id"] == partial["purchase_id"])
    assert retained["decision"] == "Approved"
    assert client.get("/api/results/runs" + Q, headers=headers).json()[1]["id"] == old_job["id"]
    assert client.get(f"/api/results{Q}&run_id={old_job['id']}", headers=other).status_code == 404
    assert client.get(f"/api/results/query{Q}&run_id={old_job['id']}", headers=other).status_code == 404
    assert client.patch(path, headers=headers, json={"decision": "Rejected"}).status_code == 409
    selected = {"ids": [partial["id"]], "run_id": old_job["id"]}
    assert b"Approved" in client.post("/api/reports/selected" + Q, headers=headers, json=selected).content

    query = {"period": DEMO_PERIOD, "run_id": old_job["id"], "status": MATCH, "page": 2, "page_size": 5,
             "sort": "purchase", "direction": "desc", "search": "demo-0", "from": "2026-04-01", "to": "2026-04-24"}
    response = client.get("/api/results/query", headers=headers, params=query)
    assert response.is_success, response.text
    page = response.json()
    assert page["page"] == 2 and page["total"] == 60 and len(page["items"]) == 5
    assert all(row["status"] == MATCH for row in page["items"])
    assert client.get("/api/results/query", headers=headers, params={**query, "search": "%"}).json()["total"] == 0
    assert client.get("/api/results/query", headers=headers, params={**query, "supplier": partial["purchase"]["supplier_gstin"]}).json()["total"] == 0
    assert client.get("/api/results/query", headers=headers, params={**query, "from": "2026-04-30"}).status_code == 422

    source = f"/api/documents/return/{partial['return_id']}"
    doc = client.get(source, headers=headers).json()
    changed = client.patch(source, headers=headers, json={"version": doc["version"], "taxable": partial["purchase"]["taxable"]})
    assert changed.is_success and changed.json()["version"] != doc["version"]
    assert client.patch(source, headers=headers, json={"version": doc["version"], "taxable": "1"}).status_code == 409
    assert client.patch(f"/api/results/{retained['id']}", headers=headers, json={"decision": "Rejected"}).status_code == 409
    assert reconcile(client, headers)["id"] > latest_job["id"]
    refreshed = client.get("/api/results" + Q, headers=headers).json()
    updated = next(row for row in refreshed if row["purchase_id"] == partial["purchase_id"])
    assert updated["status"] == MATCH and updated["decision"] is None

    assert client.get("/api/notifications/unread", headers=headers).json()["count"] > 0
    assert client.post("/api/notifications/read", headers=headers).is_success
    assert client.get("/api/notifications/unread", headers=headers).json() == {"count": 0}
    for category in client.get("/api/reports", headers=headers).json():
        for extension, signature in (("pdf", b"%PDF"), ("xlsx", b"PK"), ("csv", b"\xef\xbb\xbf")):
            report = client.get(f"/api/reports/{category}/{extension}" + Q, headers=headers)
            assert report.is_success and report.content.startswith(signature), (category, extension, report.status_code)
            if category in ("supplier", "monthly") and extension == "xlsx":
                book = load_workbook(io.BytesIO(report.content))
                assert "Breakdown" in book.sheetnames and book["Breakdown"].max_row > 1


def test_schedule_and_retry_recover_an_archive_failure_without_reimporting(client, monkeypatch):
    headers = register(client, "archive-retry")
    paths = client.get("/api/jobs" + Q, headers=headers).json()["folders"]
    location = Path(paths["purchase"]) / "register.csv"
    content = b"supplier_gstin,invoice_number,invoice_date,taxable,igst\n27SYNTH1234A1Z1,001,2026-04-01,100,18\n"
    location.write_bytes(content)
    earlier = time.time() - 5
    os.utime(location, (earlier, earlier))
    archive_file = automation.archive

    def blocked_archive(*args):
        raise OSError("The test archive file is locked.")

    with monkeypatch.context() as patch:
        patch.setattr(automation, "archive", blocked_archive)
        schedule = client.post("/api/jobs/schedule", headers=headers, json={"period": DEMO_PERIOD, "interval": 60})
        assert schedule.is_success and schedule.json()["enabled"]
        end = time.monotonic() + 8
        while time.monotonic() < end:
            jobs = client.get("/api/jobs" + Q, headers=headers).json()["jobs"]
            if jobs:
                break
            time.sleep(0.08)
        job = wait_for_job(client, headers, jobs[0]["id"])
        assert (job["processed"], job["succeeded"], job["failed"], job["skipped"]) == (1, 0, 1, 0)
        assert job["status"] == "Failed" and job["report"]
        assert location.is_file()
    assert automation.archive is archive_file
    assert client.post("/api/jobs/stop", headers=headers, json={"period": DEMO_PERIOD}).is_success
    retry = client.post("/api/jobs/retry", headers=headers, json={"period": DEMO_PERIOD})
    job = wait_for_job(client, headers, retry.json()["job_id"])
    assert (job["processed"], job["succeeded"], job["failed"], job["skipped"]) == (1, 0, 0, 1)
    assert (Path(paths["completed"]) / "purchase" / "register.csv").is_file()
    assert len(client.get("/api/documents/purchase" + Q, headers=headers).json()) == 1


def test_excel_amendment_and_displayed_invoice_number(client):
    headers = register(client, "amendment-register")
    book = Workbook()
    sheet = book.active
    sheet.title = "B2B A"
    sheet.append(["GSTIN of supplier", "Invoice details", None, "Taxable value", "Integrated tax"])
    sheet.append([None, "Invoice no.", "Invoice date", None, None])
    sheet.append(["27SYNTH1234A1Z1", 4, "01-04-2026", 100, 18])
    sheet["B3"].number_format = "0000"
    raw = io.BytesIO()
    book.save(raw)
    item = preview(client, headers, "return", "amendments.xlsx", raw.getvalue())
    assert item["errors"] == {}
    assert item["rows"][0]["invoice_number"] == "0004"
    assert item["rows"][0]["document_type"] == "AMENDMENT"
    assert commit(client, headers, item) == 1
    assert reconcile(client, headers)["report"]
    assert client.get("/api/results" + Q, headers=headers).json()[0]["status"] == "Manual Review Required"


def test_interrupted_watch_job_publishes_results_after_recovery(client, monkeypatch):
    headers = register(client, "interrupted-worker")
    raw = b"supplier_gstin,invoice_number,invoice_date,taxable,igst\n27SYNTH1234A1Z1,001,2026-04-01,100,18\n"
    assert commit(client, headers, preview(client, headers, "purchase", "register.csv", raw)) == 1
    with automation.WRITE, Session.begin() as db:
        company_id = db.query(Company.id).filter_by(name="interrupted-worker Test Company").scalar()
        job = Job(company_id=company_id, kind="watch", period=DEMO_PERIOD, status="Running", started=now())
        db.add(job)
        db.flush()
        job_id = job.id
    recovery = automation.Worker()
    monkeypatch.setattr(recovery.thread, "start", lambda: None)
    recovery.start()
    job = wait_for_job(client, headers, job_id)
    assert job["report"] and job["invoices"] == 1 and job["processed"] == 0
    assert client.get(f"/api/jobs/{job_id}/report", headers=headers).content.startswith(b"%PDF")


def test_invoice_extraction_does_not_guess_between_multiple_suppliers():
    supplier = "27SYNTH1234A1Z1"
    other = "27SYNTH1235A1Z1"
    fields = text_row(f"Invoice No.    0001\n{DEMO_GSTIN}\n{supplier}\n{supplier}", DEMO_GSTIN)
    assert fields == {"invoice_number": "0001", "supplier_gstin": supplier}
    assert "supplier_gstin" not in text_row(f"{supplier}\n{DEMO_GSTIN}\n{other}", DEMO_GSTIN)
