import csv
import io
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from backend.extract import FIELDS, ParseError, amount, clean_row
from backend.reconcile import STATUSES, reconcile
from test_workflow import commit, preview, register, wait_for_job


FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "reconciliation_cases.json").read_text(encoding="utf-8"))
CASES = FIXTURE["cases"]
PERIOD = FIXTURE["period"]
RECIPIENT = FIXTURE["recipient"]
Q = f"?period={PERIOD}"


def records(case, side):
    return {
        label: {**FIXTURE["defaults"], "recipient_gstin": RECIPIENT, "invoice_number": case["id"], **overrides}
        for label, overrides in case[side].items()
    }


def named_case(identifier):
    return next(case for case in CASES if case["id"] == identifier)


def as_invoice(label, raw, source):
    values = clean_row(raw, RECIPIENT, PERIOD, source)
    return SimpleNamespace(label=label, values=values, recipient_gstin=values["recipient_gstin"],
                           supplier_gstin=values["supplier_gstin"], invoice_key=values["invoice_number"].strip().upper(), demo=True)


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_labeled_reconciliation_case(case):
    purchases = [as_invoice(label, raw, "purchase") for label, raw in records(case, "purchase").items()]
    statements = [as_invoice(label, raw, "return") for label, raw in records(case, "statement").items()]
    tolerance = Decimal(case.get("tolerance", "1.00"))
    expected = Counter(tuple(row) for row in case["expected"])
    # Reversing inputs checks that ordering cannot turn a duplicate or an ambiguous candidate into a match.
    for left, right in ((purchases, statements), (list(reversed(purchases)), list(reversed(statements)))):
        result = reconcile(left, right, tolerance)
        actual = Counter((p.label if p else None, r.label if r else None, detail["status"], detail["difference"])
                         for p, r, detail in result)
        assert actual == expected
        assert Counter(p.label for p, _, _ in result if p) == Counter(p.label for p in purchases)
        assert Counter(r.label for _, r, _ in result if r) == Counter(r.label for r in statements)
        for p, r, detail in result:
            assert detail["reason"] and detail["action"] and 0 <= detail["confidence"] <= 100
            assert detail["purchase"] == (p.values if p else None)
            assert detail["statement"] == (r.values if r else None)


def purchase_csv(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def test_mixed_dataset_through_import_worker_results_and_excel(client):
    headers = register(client, "category-regression")
    purchases, statements, expected = {}, {}, Counter()
    for case in CASES:
        if case.get("tolerance", "1.00") != "1.00":
            continue
        key = case["id"]
        purchases.update({(key, label): row for label, row in records(case, "purchase").items()})
        statements.update({(key, label): row for label, row in records(case, "statement").items()})
        expected.update(((key, p) if p else None, (key, r) if r else None, status, delta)
                        for p, r, status, delta in case["expected"])

    assert {status for _, _, status, _ in expected} == set(STATUSES)
    purchase = preview(client, headers, "purchase", "category-suite.csv", purchase_csv(purchases.values()))
    assert not purchase["errors"], purchase["errors"]
    assert commit(client, headers, purchase) == len(purchases)
    statement_payload = {"gstin": RECIPIENT, "rtnprd": PERIOD[5:] + PERIOD[:4], "records": list(statements.values())}
    statement = preview(client, headers, "return", "category-suite-2b.json", json.dumps(statement_payload).encode())
    assert not statement["errors"], statement["errors"]
    assert commit(client, headers, statement) == len(statements)

    ids = {}
    for source, source_labels in (("purchase", purchases), ("return", statements)):
        documents = client.get(f"/api/documents/{source}" + Q, headers=headers).raise_for_status().json()
        ids[source] = {row["id"]: label for row, label in zip(documents, source_labels, strict=True)}
    queued = client.post("/api/jobs/reconcile", headers=headers, json={"period": PERIOD}).raise_for_status().json()
    job = wait_for_job(client, headers, queued["id"])
    assert job["status"] == "Completed" and job["report"]
    assert client.get(f"/api/jobs/{job['id']}/report", headers=headers).content.startswith(b"%PDF")
    rows = client.get("/api/results" + Q, headers=headers).raise_for_status().json()
    actual = Counter((ids["purchase"].get(row["purchase_id"]), ids["return"].get(row["return_id"]),
                      row["status"], row["difference"]) for row in rows)
    assert actual == expected

    totals = Counter(row["status"] for row in rows)
    dashboard = client.get("/api/dashboard" + Q, headers=headers).raise_for_status().json()
    assert dashboard["counts"] == totals
    assert dashboard["purchase_count"] == len(purchases) and dashboard["statement_count"] == len(statements)
    for status, count in totals.items():
        filtered = client.get("/api/results/query", headers=headers, params={"period": PERIOD, "status": status}).raise_for_status().json()
        assert filtered["total"] == count and all(item["status"] == status for item in filtered["items"])

    report = client.get("/api/reports/complete/xlsx" + Q, headers=headers).raise_for_status()
    with io.BytesIO(report.content) as stream:
        workbook = load_workbook(stream, read_only=True)
        try:
            exported = iter(workbook["Records"].values)
            status_column = next(exported).index("Status")
            assert Counter(row[status_column] for row in exported) == totals
        finally:
            workbook.close()


@pytest.mark.parametrize(("raw", "expected"), [
    ("₹1,23,456.70", "123456.70"), ("1,234,567.895", "1234567.90"),
    ("-₹1,000.005", "-1000.01"), ("₹ -0.004", "0.00"),
    ("+0.005", "0.01"), ("-0.005", "-0.01"),
    ("999999999999.99", "999999999999.99"), ("1E-2", "0.01"),
])
def test_monetary_normalization(raw, expected):
    assert str(amount(raw)) == expected


@pytest.mark.parametrize("raw", [
    "12,3", "1,2,3", "12,34,56", "1,234,56", "1.2,3", "1₹2",
    "1_234", "NaN", "Infinity", "1000000000000.00",
])
def test_invalid_monetary_strings_are_rejected(raw):
    with pytest.raises(ParseError, match="valid monetary amount"):
        amount(raw)


def test_derived_tax_total_cannot_exceed_the_monetary_limit():
    row = {**FIXTURE["defaults"], "invoice_number": "overflow", "cgst": "999999999999.99", "sgst": "0.01"}
    with pytest.raises(ParseError, match="valid monetary amount"):
        clean_row(row, RECIPIENT, PERIOD)


def test_existing_records_with_signed_zero_reconcile_cleanly():
    case = named_case("omitted-zero-cess")
    purchase = as_invoice("p1", records(case, "purchase")["p1"], "purchase")
    statement = as_invoice("r1", records(case, "statement")["r1"], "return")
    purchase.values["cess"] = "-0.00"
    detail = reconcile([purchase], [statement], Decimal("1.00"))[0][2]
    assert detail["status"] == "Fully Matched"
    assert detail["purchase"]["cess"] == "-0.00"


def test_invalid_row_blocks_the_entire_import(client):
    headers = register(client, "invalid-amount-batch")
    case = named_case("exact-match")
    valid = records(case, "purchase")["p1"]
    invalid = {**valid, "invoice_number": "invalid-amount", "taxable": "12,3"}
    item = preview(client, headers, "purchase", "partly-invalid.csv", purchase_csv([valid, invalid]))
    assert item["errors"] == {"1": "Enter a valid monetary amount."}
    response = client.post(f"/api/upload/{item['id']}/commit", headers=headers, json={"rows": item["rows"]})
    assert response.status_code == 422 and "Row 2" in response.json()["detail"]
    assert client.get("/api/documents/purchase" + Q, headers=headers).json() == []
    item["rows"][1]["taxable"] = "123.00"
    assert commit(client, headers, item) == 2


def run_reconciliation(client, headers, period=PERIOD):
    response = client.post("/api/jobs/reconcile", headers=headers, json={"period": period}).raise_for_status().json()
    assert wait_for_job(client, headers, response["id"], period=period)["report"]
    return client.get("/api/results", params={"period": period}, headers=headers).raise_for_status().json()


def test_tolerance_change_applies_to_new_runs(client):
    headers = register(client, "tolerance-regression")
    case = named_case("zero-tolerance")
    for source, side in (("purchase", "purchase"), ("return", "statement")):
        raw = purchase_csv(records(case, side).values())
        assert commit(client, headers, preview(client, headers, source, f"{source}.csv", raw)) == 1
    assert run_reconciliation(client, headers)[0]["status"] == "Fully Matched"
    assert client.patch("/api/settings", headers=headers, json={"tolerance": "0.00", "manual_seconds": 120}).is_success
    updated = run_reconciliation(client, headers)[0]
    assert (updated["status"], updated["difference"]) == ("Tax Amount Mismatch", "-0.01")


def test_same_identity_is_scoped_to_the_company_and_return_period(client):
    headers = register(client, "period-boundary")
    other = register(client, "same-gstin-other-company")
    case = named_case("exact-match")
    csv_data = purchase_csv([records(case, "purchase")["p1"]])
    end_period = "2026-05"
    assert commit(client, headers, preview(client, headers, "purchase", "april.csv", csv_data)) == 1
    assert commit(client, headers, preview(client, headers, "return", "may.csv", csv_data, period=end_period)) == 1
    assert commit(client, other, preview(client, other, "return", "other-tenant-april.csv", csv_data)) == 1

    assert [row["status"] for row in run_reconciliation(client, headers)] == ["Missing in GSTR-2B"]
    assert [row["status"] for row in run_reconciliation(client, other)] == ["Missing in Purchase Register"]
    assert [row["status"] for row in run_reconciliation(client, headers, end_period)] == ["Missing in Purchase Register"]
    assert commit(client, headers, preview(client, headers, "purchase", "may-register-late.csv", csv_data, period=end_period)) == 1
    assert [row["status"] for row in run_reconciliation(client, headers, end_period)] == ["Fully Matched"]


@pytest.mark.parametrize(("field", "value", "message"), [
    ("invoice_date", "2026-04-31", "valid invoice date"),
    ("invoice_date", "2026-03-31", "selected financial year"),
    ("invoice_date", "2026-05-01", "chosen period"),
    ("document_type", "unknown", "Unsupported document type"),
    ("supplier_gstin", "bad", "invalid format"),
    ("invoice_number", True, "text or a number"),
    ("recipient_gstin", "27SYNTH1235A1Z1", "differs from this workspace"),
])
def test_invalid_invoice_fields(field, value, message):
    raw = {**FIXTURE["defaults"], "invoice_number": "invalid", field: value}
    with pytest.raises(ParseError, match=message):
        clean_row(raw, RECIPIENT, PERIOD)
