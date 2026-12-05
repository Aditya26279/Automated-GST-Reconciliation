from decimal import Decimal
from types import SimpleNamespace

from backend.demo import DEMO_GSTIN, DEMO_PERIOD, dataset, sample_invoice
from backend.extract import clean_row, parse_file
from backend.reconcile import DATE, DUPLICATE, GSTIN, MATCH, MISSING_PURCHASE, MISSING_RETURN, PARTIAL, REVIEW, TAX, TAXABLE, reconcile

PERIOD = DEMO_PERIOD
SUPPLIER = "27SYNTH1234A1Z1"
OTHER = "27SYNTH1235A1Z1"
THIRD = "27SYNTH1236A1Z1"


def document(supplier=SUPPLIER, **changes):
    data = clean_row({"supplier_gstin": supplier, "invoice_number": " Ab-22 ", "invoice_date": PERIOD + "-01",
                      "taxable": "100", "cgst": "9", "sgst": "9", "igst": "0", "total": "118", **changes}, DEMO_GSTIN, PERIOD)
    return SimpleNamespace(values=data, recipient_gstin=DEMO_GSTIN, supplier_gstin=supplier,
                           invoice_key=data["invoice_number"].strip().upper(), demo=False)


def statuses(purchases, returns, tolerance="1"):
    return [detail["status"] for _, _, detail in reconcile(purchases, returns, Decimal(tolerance))]


def test_normalization_preserves_original_and_separator():
    original = document()
    assert original.values["invoice_number"] == " Ab-22 "
    assert statuses([original], [document(invoice_number="ab-22")]) == [MATCH]
    assert set(statuses([original], [document(invoice_number="AB22")])) == {MISSING_RETURN, MISSING_PURCHASE}


def test_exact_decimal_tolerance_and_amounts():
    original = document()
    assert statuses([original], [document(cgst="9.00")], "0") == [MATCH]
    assert statuses([original], [document(cgst="10.00")]) == [MATCH]
    assert statuses([original], [document(cgst="10.01")]) == [TAX]
    assert statuses([original], [document(cess="1.01")]) == [PARTIAL]
    assert statuses([original], [document(taxable="101.01")]) == [TAXABLE]
    assert statuses([original], [document(invoice_date=PERIOD + "-02")]) == [DATE]
    assert statuses([original], [document(igst="9", cgst="0", sgst="9")]) == [TAX]


def test_duplicates_missing_ambiguous_and_special_documents():
    original = document()
    assert statuses([original, document()], [document()]) == [DUPLICATE] * 3
    assert statuses([original], []) == [MISSING_RETURN]
    assert statuses([], [original]) == [MISSING_PURCHASE]
    assert statuses([original], [document(OTHER)]) == [GSTIN]
    assert statuses([original, document(THIRD)], [document(OTHER)]) == [REVIEW] * 3
    assert statuses([document(document_type="credit note")], [document()]) == [REVIEW, MISSING_PURCHASE]
    results = reconcile([original, document(THIRD)], [document()], Decimal("1"))
    assert len([rhs for _, rhs, _ in results if rhs is not None]) == 1


def test_synthetic_label_distribution():
    left, right = dataset(DEMO_GSTIN, PERIOD)
    assert len(left) == 100
    assert [label for _, label in left].count(MATCH) == 60
    assert [label for _, label in left].count(TAX) == 15
    assert [label for _, label in left].count(MISSING_RETURN) == 10
    assert [label for _, label in left].count(DATE) == 5
    assert [label for _, label in left].count(DUPLICATE) == 5
    assert [label for _, label in left].count(PARTIAL) == 5
    assert [label for _, label in right].count(MISSING_PURCHASE) == 5


def test_pdf_extraction():
    raw, known = sample_invoice(DEMO_GSTIN, PERIOD)
    rows, method, confidence = parse_file("sample.pdf", raw, "purchase", PERIOD, DEMO_GSTIN)
    assert method == "PDF text" and confidence is None
    assert clean_row(rows[0], DEMO_GSTIN, PERIOD) == known
