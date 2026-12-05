from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

import pymupdf as fitz
from reportlab.pdfgen import canvas
from sqlalchemy import select

from .db import Purchase, ReturnRecord
from .extract import FIELDS
from .reconcile import DATE, DUPLICATE, MATCH, MISSING_PURCHASE, MISSING_RETURN, PARTIAL, TAX, save_documents

DEMO_PERIOD = "2026-04"
DEMO_GSTIN = "27DEMOX1234A1Z9"
SUPPLIERS = ("Cedar Office Supply", "Indigo Freight", "Northstar Components", "Quartz Packaging",
             "Riverbend Services", "Juniper Industrial", "Blue Finch Systems", "Maple Paperworks")


def dataset(recipient, period):
    purchases, returns = [], []
    for i in range(100):
        band = min(i // 15, 7)
        taxable = Decimal(1000 + i * 172)
        charge = taxable * Decimal(".09")
        row = {
            "supplier_name": SUPPLIERS[band],
            "supplier_gstin": f"27DEMOB{3000 + band}A1Z8",
            "recipient_gstin": recipient,
            "invoice_number": f"DEMO-{i + 1:03}",
            "invoice_date": f"{period}-{i % 24 + 1:02}",
            "document_type": "INVOICE",
            "taxable": f"{taxable:.2f}",
            "cgst": f"{charge:.2f}",
            "sgst": f"{charge:.2f}",
            "igst": "0.00",
            "cess": "0.00",
            "gst": f"{charge * 2:.2f}",
            "total": f"{taxable + charge * 2:.2f}",
        }
        reference = row.copy()
        status = MATCH
        if 60 <= i < 75:
            reference.update(cgst=f"{charge + 35:.2f}", gst=f"{charge * 2 + 35:.2f}", total=f"{taxable + charge * 2 + 35:.2f}")
            status = TAX
        elif 75 <= i < 85:
            reference = None
            status = MISSING_RETURN
        elif 85 <= i < 90:
            reference["invoice_date"] = (date.fromisoformat(row["invoice_date"]) + timedelta(days=2)).isoformat()
            status = DATE
        elif 90 <= i < 95:
            row.update(supplier_name=SUPPLIERS[6], supplier_gstin="27DEMOB3006A1Z8",
                       invoice_number="DEMO-DUP-A" if i < 93 else "DEMO-DUP-B")
            reference = row.copy() if i in (90, 93) else None
            status = DUPLICATE
        elif i >= 95:
            reference["taxable"] = None
            status = PARTIAL
        purchases.append((row, status))
        if reference:
            returns.append((reference, status))
    for i, (row, _) in enumerate(purchases[:5], 1):
        returns.append((dict(row, invoice_number=f"DEMO-2B-ONLY-{i}"), MISSING_PURCHASE))
    return purchases, returns


def seed(db, company, period):
    existing = []
    for source, table, labels in zip(("purchase", "return"), (Purchase, ReturnRecord), dataset(company.gstin, period)):
        if db.scalar(select(table.id).where(table.company_id == company.id, table.period == period,
                                            table.demo, table.upload_id.is_(None)).limit(1)):
            continue
        rows = save_documents(db, company, source, period, [row for row, _ in labels])
        for doc, (_, expected) in zip(rows, labels):
            doc.demo, doc.expected = True, expected
        existing.extend(rows)
    return len(existing)


def sample_invoice(recipient, period, scanned=False):
    data = dataset(recipient, period)[0][0][0]
    out = BytesIO()
    page = canvas.Canvas(out, pagesize=(595, 842))
    page.setFont("Helvetica-Bold", 23)
    page.drawString(65, 773, "Demonstration Tax Invoice")
    page.setFont("Helvetica", 15)
    for i, field in enumerate(FIELDS):
        page.drawString(65, 725 - i * 33, f"{field.replace('_', ' ').title()}: {data[field]}")
    page.save()
    raw = out.getvalue()
    if scanned:
        with fitz.open(stream=raw) as doc:
            raw = doc[0].get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False).tobytes("png")
    return raw, data
