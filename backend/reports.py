import csv
import re
from collections import defaultdict
from decimal import Decimal
from io import BytesIO, StringIO
from itertools import chain
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.pagesizes import A4, landscape
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from .db import now
from .reconcile import DATE, DUPLICATE, GSTIN, MATCH, MISSING_PURCHASE, MISSING_RETURN, PARTIAL, REVIEW, TAX, TAXABLE, ZERO, gst, itc_delta

TITLES = {
    "complete": "Complete GST reconciliation",
    "matched": "Matched invoices",
    "mismatch": "Invoice mismatches",
    "missing": "Missing invoices",
    "duplicate": "Duplicate invoices",
    "supplier": "Supplier-wise reconciliation",
    "monthly": "Monthly reconciliation",
    "itc": "Potential ITC discrepancy",
    "automation": "RPA execution",
}
FORMATS = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
           "csv": "text/csv; charset=utf-8", "json": "application/json", "png": "image/png"}
XML_UNSAFE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
CSV_PREFIX = re.compile(r"^[\s\x00-\x1f\x7f-\x9f\u200b\ufeff]*")
CSV_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def text_cell(value):
    return XML_UNSAFE.sub("\ufffd", str(value if value is not None else ""))


def csv_cell(value):
    if isinstance(value, (int, Decimal)):
        return value
    value = text_cell(value)
    prefix = CSV_PREFIX.match(value)
    candidate = value[prefix.end():]
    if (any(char in prefix.group() for char in "\t\r\n")
            or (candidate.startswith(("+", "-", "=", "@")) and not CSV_NUMBER.fullmatch(candidate))):
        return "'" + value
    return value


def add_workbook_rows(sheet, rows):
    for row_number, row in enumerate(rows, 1):
        for column, value in enumerate(row, 1):
            cell = sheet.cell(row_number, column, text_cell(value) if isinstance(value, str) else value)
            if isinstance(value, str):
                cell.data_type = "s"


def workbook(headers, rows, metadata=(), breakdown=None):
    book = Workbook()
    sheet = book.active
    sheet.title = "Records"
    add_workbook_rows(sheet, chain([headers], rows))
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor="11253C")
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(wrap_text=True)
    for column in sheet.columns:
        sheet.column_dimensions[column[0].column_letter].width = min(42, max(14, max(len(text_cell(c.value)) for c in column) + 2))
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    if metadata:
        summary = book.create_sheet("Summary", 0)
        add_workbook_rows(summary, metadata)
        summary.column_dimensions["A"].width = 34
        summary.column_dimensions["B"].width = 82
    if breakdown:
        summary = book.create_sheet("Breakdown")
        add_workbook_rows(summary, chain([breakdown[0]], breakdown[1]))
        summary.freeze_panes = "A2"
        for cell in summary[1]:
            cell.font = Font(bold=True)
        for column in summary.columns:
            summary.column_dimensions[column[0].column_letter].width = min(45, max(len(text_cell(cell.value)) for cell in column) + 3)
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def csv_bytes(headers, rows, metadata=(), breakdown=None):
    buffer = StringIO(newline="")
    writer = csv.writer(buffer)
    if metadata:
        writer.writerows([csv_cell(v) for v in line] for line in metadata)
        writer.writerow([])
    writer.writerow(csv_cell(v) for v in headers)
    writer.writerows([csv_cell(v) for v in row] for row in rows)
    if breakdown:
        writer.writerow([])
        writer.writerow(csv_cell(v) for v in breakdown[0])
        writer.writerows([csv_cell(v) for v in line] for line in breakdown[1])
    return buffer.getvalue().encode("utf-8-sig")


def export_pdf(headers, rows, metadata, breakdown=None):
    out = BytesIO()
    paper = SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=28, rightMargin=28, topMargin=28, bottomMargin=28)
    styles = getSampleStyleSheet()
    wrap = ParagraphStyle("cell", fontName="Helvetica", fontSize=8, leading=10, alignment=TA_LEFT, splitLongWords=True)
    heading = ParagraphStyle("header", parent=wrap, textColor=colors.white, fontName="Helvetica-Bold")

    def cell(value, style):
        return Paragraph(escape(text_cell(value)), style)

    content = [cell(metadata[0][1], styles["Title"])]
    content += [cell(f"{label}: {value}", styles["BodyText"]) for label, value in metadata[1:]]
    content.append(Spacer(1, 12))
    table_style = TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#11253C")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#EFF5F6")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
    ])
    if breakdown:
        content.append(Paragraph("Breakdown", styles["Heading2"]))
    for table_headers, table_rows in ([breakdown, (headers, rows)] if breakdown else [(headers, rows)]):
        table = LongTable([[cell(h, heading) for h in table_headers]] + [[cell(v, wrap) for v in row] for row in table_rows],
                          colWidths=[paper.width / len(table_headers)] * len(table_headers), repeatRows=1, splitInRow=1)
        table.setStyle(table_style)
        content.extend([table, Spacer(1, 12)])
    paper.build(content)
    return out.getvalue()


def included(report, detail):
    filters = {
        "matched": {MATCH},
        "mismatch": {TAX, TAXABLE, DATE, GSTIN, PARTIAL, REVIEW},
        "missing": {MISSING_RETURN, MISSING_PURCHASE},
        "duplicate": {DUPLICATE},
    }
    if report == "itc":
        return itc_delta(detail) is not None
    return report not in filters or detail["status"] in filters[report]


def build_report(company, period, results, jobs, report, fmt, run=None):
    metadata = [("Report", TITLES[report]), ("Company", company.name), ("Recipient GSTIN", company.gstin),
                ("Return period", period), ("Generated (UTC)", now())]
    breakdown = None
    if report == "automation":
        headers = ("Job", "Kind", "Period", "Status", "Started", "Finished", "Seconds", "Processed", "Succeeded", "Failed", "Review", "Already imported")
        rows = [(j.id, j.kind, j.period, j.status, j.started, j.finished, f"{j.duration:.2f}", j.processed, j.succeeded, j.failed,
                 j.review, max(0, j.processed - j.succeeded - j.failed - j.review)) for j in jobs]
        metadata += [("Jobs", len(rows)), ("Processed files", sum(j.processed for j in jobs))]
    else:
        if run:
            metadata += [("Reconciliation job", f"#{run.id}"), ("Run started (UTC)", run.started)]
        headers = ("Invoice", "Supplier", "Supplier GSTIN", "Purchase date", "2B date", "Purchase GST (INR)",
                   "2B GST (INR)", "Difference (INR)", "Status", "Confidence %", "Review decision", "Data source")
        rows = []
        groups = defaultdict(lambda: [0, 0, ZERO, ZERO, ZERO])
        for r in results:
            d = r.detail
            if not included(report, d):
                continue
            p, g = d["purchase"] or {}, d["statement"] or {}
            identity = p or g
            figures = [Decimal(value) if value is not None else None for value in (p.get("gst"), g.get("gst"), d["difference"])]
            rows.append((identity["invoice_number"], identity["supplier_name"], identity["supplier_gstin"], p.get("invoice_date"),
                         g.get("invoice_date"), *figures, d["status"], d["confidence"], r.decision,
                         "Demonstration" if d["demo"] else "Uploaded"))
            if report in ("supplier", "monthly"):
                key = identity["supplier_gstin"] if report == "supplier" else (p.get("invoice_date") or g.get("invoice_date") or "")[:7] or "Unknown"
                group = groups[key]
                group[0] += 1
                group[1] += d["status"] == MATCH
                group[2] += gst(p)
                group[3] += gst(g)
                group[4] += itc_delta(d) or ZERO
        if report == "supplier":
            rows.sort(key=lambda row: (row[1], row[2], row[0]))
        if report == "monthly":
            rows.sort(key=lambda row: row[3] or row[4] or "")
        metadata += [("Results", len(rows)), ("Fully matched", sum(row[8] == MATCH for row in rows)),
                     ("ITC note", "Reconciliation results do not determine legal ITC eligibility.")]
        if groups:
            key_label = "Supplier GSTIN" if report == "supplier" else "Invoice month"
            breakdown = ((key_label, "Results", "Fully matched", "Purchase GST (INR)", "GSTR-2B GST (INR)", "Potential discrepancy (INR)"),
                         [(key, *values) for key, values in sorted(groups.items())])
        if report == "itc":
            metadata.append(("Potential discrepancy (INR)", sum((abs(row[7]) for row in rows), ZERO)))
    return {"xlsx": workbook, "csv": csv_bytes, "pdf": export_pdf}[fmt](headers, rows, metadata, breakdown)
