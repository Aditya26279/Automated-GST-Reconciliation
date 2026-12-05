import time
from pathlib import Path

from backend import automation
from test_workflow import PERIOD, Q, register, wait_for_job


def wait_for_automatic_report(client, headers, after=0):
    end = time.monotonic() + 20
    while time.monotonic() < end:
        rows = client.get("/api/jobs" + Q, headers=headers).json()["jobs"]
        job = next((row for row in rows if row["id"] > after and row["kind"] == "watch" and row["report"]), None)
        if job:
            return job
        time.sleep(0.1)
    raise AssertionError("The folder watcher did not publish a reconciliation report.")


def deliver(folder, filename, contents):
    target = Path(folder) / filename
    temporary = target.with_suffix(".part")
    temporary.write_bytes(contents)
    temporary.replace(target)


def test_watch_continues_after_start_and_reconciles_a_later_statement(client):
    headers = register(client, "unattended-folders")
    folders = client.get("/api/jobs" + Q, headers=headers).json()["folders"]
    invoice = client.get("/api/samples/invoice-pdf" + Q, headers=headers).content
    statement = client.get("/api/samples/matching-return-json" + Q, headers=headers).content
    start = client.post("/api/jobs/start", headers=headers, json={"period": PERIOD, "interval": 5})
    initial = wait_for_job(client, headers, start.json()["job_id"])
    assert initial["processed"] == 0 and not initial["report"]
    try:
        deliver(folders["purchase"], "invoice.pdf", invoice)
        first = wait_for_automatic_report(client, headers, after=initial["id"])
        assert first["succeeded"] == 1 and first["review"] == 0
        rows = client.get("/api/results" + Q, headers=headers).json()
        assert [row["status"] for row in rows] == ["Missing in GSTR-2B"]

        deliver(folders["gstr2b"], "statement.json", statement)
        second = wait_for_automatic_report(client, headers, after=first["id"])
        assert second["status"] == "Completed" and second["succeeded"] == 1 and second["review"] == 0
        assert [row["status"] for row in client.get("/api/results" + Q, headers=headers).json()] == ["Fully Matched"]
        assert (Path(folders["completed"]) / "purchase" / "invoice.pdf").is_file()
        assert (Path(folders["completed"]) / "return" / "statement.json").is_file()
        report = Path(folders["reports"]) / f"reconciliation-{second['id']}.pdf"
        assert report.read_bytes().startswith(b"%PDF")
        assert client.get(f"/api/jobs/{second['id']}/report", headers=headers).content == report.read_bytes()
    finally:
        client.post("/api/jobs/stop", headers=headers, json={"period": PERIOD})


def test_watcher_retries_report_storage_error_on_the_same_job(client, monkeypatch):
    headers = register(client, "unattended-report-retry")
    paths = client.get("/api/jobs" + Q, headers=headers).json()["folders"]
    raw = client.get("/api/samples/invoice-pdf" + Q, headers=headers).content
    original_open = automation.NamedTemporaryFile
    errors = []

    def temporary_storage_error(*args, **kwargs):
        if kwargs.get("dir") == Path(paths["reports"]) and not errors:
            errors.append(kwargs["dir"])
            raise OSError("Report folder temporarily unavailable.")
        return original_open(*args, **kwargs)

    monkeypatch.setattr(automation, "NamedTemporaryFile", temporary_storage_error)
    start = client.post("/api/jobs/start", headers=headers, json={"period": PERIOD, "interval": 5})
    initial = wait_for_job(client, headers, start.json()["job_id"])
    try:
        deliver(paths["purchase"], "retry-invoice.pdf", raw)
        job = wait_for_automatic_report(client, headers, after=initial["id"])
        logs = client.get(f"/api/jobs/{job['id']}/logs", headers=headers).json()
        assert len(errors) == 1 and any("Automatic retry 1" in row["message"] for row in logs)
        assert job["processed"] == job["succeeded"] == len(client.get("/api/documents/purchase" + Q, headers=headers).json()) == 1
        assert job["status"] == "Completed"
    finally:
        client.post("/api/jobs/stop", headers=headers, json={"period": PERIOD})


def test_changed_input_is_deferred_before_import(client, monkeypatch):
    headers = register(client, "unattended-changing-file")
    paths = client.get("/api/jobs" + Q, headers=headers).json()["folders"]
    raw = client.get("/api/samples/invoice-pdf" + Q, headers=headers).content
    original_parse = automation.parse_file
    input_path = Path(paths["purchase"]) / "changing.pdf"
    changed = []

    def changing_input(name, *args, **kwargs):
        parsed = original_parse(name, *args, **kwargs)
        if name == input_path.name and not changed:
            input_path.write_bytes(raw + b"\n")
            changed.append(True)
        return parsed

    monkeypatch.setattr(automation, "parse_file", changing_input)
    start = client.post("/api/jobs/start", headers=headers, json={"period": PERIOD, "interval": 5})
    initial = wait_for_job(client, headers, start.json()["job_id"])
    try:
        deliver(paths["purchase"], input_path.name, raw)
        job = wait_for_automatic_report(client, headers, after=initial["id"])
        assert changed and job["succeeded"] == 1
        assert (Path(paths["completed"]) / "purchase" / input_path.name).read_bytes() == raw + b"\n"
        rows = client.get("/api/jobs" + Q, headers=headers).json()["jobs"]
        deferred = next(row for row in rows if initial["id"] < row["id"] < job["id"])
        assert deferred["processed"] == 0 and not deferred["report"]
    finally:
        client.post("/api/jobs/stop", headers=headers, json={"period": PERIOD})
