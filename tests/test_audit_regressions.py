import csv
from collections import OrderedDict
from io import BytesIO, StringIO

import pytest
from openpyxl import DEFUSEDXML, Workbook, load_workbook
from starlette.requests import Request

from backend import auth, automation, operations
from backend.db import Company, Job, Session, Settings
from backend.extract import ParseError, parse_file
from backend.reports import csv_bytes, workbook
from test_workflow import PERIOD, Q, register, wait_for_job


@pytest.mark.parametrize(("raw", "error"), [
    (b"gstin,invoice_number\n27ABCDE1234F1Z5,001,extra\n", "different number of fields"),
    (b"gstin,invoice_number\n27ABCDE1234F1Z5\n", "different number of fields"),
    (b"gstin,invoice_number,invoice no\n27ABCDE1234F1Z5,001,002\n", "same invoice field"),
])
def test_csv_rejects_shifted_columns_and_duplicate_aliases(raw, error):
    with pytest.raises(ParseError, match=error):
        parse_file("register.csv", raw, "purchase", PERIOD, "29ABCDE1234F1Z5")


def test_csv_preserves_quoted_fields_and_exact_invoice_number():
    raw = '\ufeffgstin,invoice_number,supplier,taxable\r\n27ABCDE1234F1Z5,0001,"Vendor, Ltd","10,000.50"\r\n'.encode()
    rows, method, _ = parse_file("register.csv", raw, "purchase", PERIOD, "29ABCDE1234F1Z5")
    assert method == "CSV"
    assert rows == [{"supplier_gstin": "27ABCDE1234F1Z5", "invoice_number": "0001",
                     "supplier_name": "Vendor, Ltd", "taxable": "10,000.50"}]


def test_workbook_rejects_duplicate_invoice_columns():
    book = Workbook()
    book.active.append(["GSTIN", "Invoice number", "Invoice no"])
    book.active.append(["27ABCDE1234F1Z5", "001", "002"])
    raw = BytesIO()
    book.save(raw)
    with pytest.raises(ParseError, match="same invoice field"):
        parse_file("register.xlsx", raw.getvalue(), "purchase", PERIOD, "29ABCDE1234F1Z5")


def test_workbook_preserves_text_and_exports_handle_invalid_characters():
    assert DEFUSEDXML
    headers = ("Invoice", "Supplier", "Amount")
    records = [("+123A", "Supplier\x01 Ltd", -13), ("00012", "Supplier B", 5)]
    book = load_workbook(BytesIO(workbook(headers, records)))
    sheet = book.active
    assert sheet["A2"].value == "+123A" and sheet["A2"].data_type == "s"
    assert sheet["B2"].value == "Supplier\ufffd Ltd"
    assert sheet["C2"].value == -13 and sheet["C2"].data_type == "n"
    assert sheet["A3"].value == "00012"
    exported = list(csv.reader(StringIO(csv_bytes(headers, records).decode("utf-8-sig"))))
    assert exported[1] == ["'+123A", "Supplier\ufffd Ltd", "-13"]


def test_login_rate_limit_resets_without_affecting_other_auth_actions(client, monkeypatch):
    headers = register(client, "rate-limit-audit")
    bucket = OrderedDict()
    monkeypatch.setitem(auth.attempts, "login", bucket)
    monkeypatch.setitem(auth.RATE_LIMITS, "login", 1)
    credentials = {"email": "rate-limit-audit@example.test", "password": "incorrect"}
    assert client.post("/api/auth/login", json=credentials).status_code == 401
    limited = client.post("/api/auth/login", json=credentials)
    assert limited.status_code == 429 and limited.headers["Retry-After"] == "60"
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    for key, (start, count) in bucket.items():
        bucket[key] = (start - auth.RATE_WINDOW, count)
    assert client.post("/api/auth/login", json=credentials).status_code == 401


def test_api_rejects_invalid_calendar_filters_and_non_ascii_periods(client):
    headers = register(client, "period-validation-audit")
    assert client.get("/api/dashboard", params={"period": "20٢٦-04"}, headers=headers).status_code == 422
    assert client.get("/api/results/query" + Q + "&from=2026-02-30", headers=headers).status_code == 422


def test_api_rejects_oversized_authentication_request(client):
    response = client.post("/api/auth/login", json={"email": "audit@example.test", "password": "a" * 16384})
    assert response.status_code == 413
    assert response.headers["Cache-Control"] == "no-store"


def test_upload_authenticates_before_parsing_the_form(client, monkeypatch):
    def unexpected_parse(*args, **kwargs):
        pytest.fail("An unauthenticated request reached the form parser")

    monkeypatch.setattr(Request, "form", unexpected_parse)
    response = client.post("/api/uploads/purchase", data={"period": PERIOD}, files={"files": ("invoice.csv", b"test")})
    assert response.status_code == 401


def test_archived_report_endpoint_handles_unavailable_storage(client, monkeypatch):
    headers = register(client, "archive-storage-audit")
    created = client.post("/api/jobs/reconcile", headers=headers, json={"period": PERIOD})
    assert created.is_success
    job_id = created.json()["id"]
    assert wait_for_job(client, headers, job_id)["report"]
    path = f"/api/jobs/{job_id}/report"
    assert client.get(path, headers=headers).content.startswith(b"%PDF")

    def unavailable(*args):
        raise OSError("Storage unavailable")

    monkeypatch.setattr(operations, "folders", unavailable)
    assert client.get(path, headers=headers).status_code == 409


def test_service_stop_leaves_incomplete_job_recoverable():
    with automation.WRITE, Session.begin() as db:
        company = Company(name="Recovery test", gstin="29ABCDE1234F1Z5")
        db.add(company)
        db.flush()
        db.add(Settings(company_id=company.id))
        job = Job(company_id=company.id, period=PERIOD, kind="watch", status="Running", started="2026-04-01")
        db.add(job)
        db.flush()
        job_id = job.id
    automation.run_job(job_id, stopping=lambda: True)
    with Session() as db:
        job = db.get(Job, job_id)
        assert job.status == "Running" and not job.cancel and not job.report
    automation.run_job(job_id, resumed=True)
    with Session() as db:
        job = db.get(Job, job_id)
        assert job.status == "Completed" and job.report
