from collections import Counter, defaultdict
from decimal import Decimal

from sqlalchemy import delete, select

from .db import Company, Job, Notification, Purchase, Result, ReturnRecord, RunPolicy, Settings, Supplier, Upload
from .extract import MONEY, ParseError, clean_row

MATCH = "Fully Matched"
TAX = "Tax Amount Mismatch"
TAXABLE = "Taxable Value Mismatch"
DATE = "Invoice Date Mismatch"
GSTIN = "GSTIN Mismatch — Possible Match"
MISSING_RETURN = "Missing in GSTR-2B"
MISSING_PURCHASE = "Missing in Purchase Register"
DUPLICATE = "Duplicate Invoice"
PARTIAL = "Partial Match"
REVIEW = "Manual Review Required"
STATUSES = [MATCH, TAX, TAXABLE, DATE, GSTIN, MISSING_RETURN, MISSING_PURCHASE, DUPLICATE, PARTIAL, REVIEW]
ZERO = Decimal("0.00")
TAX_COMPONENTS = ("cgst", "sgst", "igst", "cess")


def gst(row):
    return Decimal((row or {}).get("gst") or "0.00")


def itc_delta(detail):
    difference = detail["difference"]
    if (detail["purchase"] and detail["purchase"]["document_type"] == "INVOICE"
            and detail["status"] not in (MATCH, DUPLICATE) and difference is not None):
        value = abs(Decimal(difference))
        return value if value else None
    return None


def inconsistent_gst(values, tolerance):
    components = [values[field] for field in TAX_COMPONENTS]
    return (values["gst"] is not None and all(value is not None for value in components)
            and abs(gst(values) - sum(map(Decimal, components), ZERO)) > tolerance)


def key(doc):
    return doc.recipient_gstin, doc.supplier_gstin, doc.invoice_key


def candidate_key(doc):
    return doc.recipient_gstin, doc.invoice_key


def result(purchase, statement, status, reason, action, confidence):
    left = purchase.values if purchase else None
    right = statement.values if statement else None
    differences = {}
    for field in MONEY:
        a, b = (left or {}).get(field), (right or {}).get(field)
        if a is not None and b is not None:
            differences[field] = str((Decimal(a) - Decimal(b)) or ZERO)
    delta = None
    if (left is None or left.get("gst") is not None) and (right is None or right.get("gst") is not None):
        delta = str((gst(left) - gst(right)) or ZERO)
    return purchase, statement, {
        "purchase": left, "statement": right, "status": status, "reason": reason, "action": action,
        "confidence": confidence, "difference": delta, "differences": differences,
        "demo": bool((purchase and purchase.demo) or (statement and statement.demo)),
    }


def compare(purchase, statement, tolerance):
    left, right = purchase.values, statement.values
    for values, source in ((left, "purchase"), (right, "GSTR-2B")):
        if inconsistent_gst(values, tolerance):
            return result(purchase, statement, REVIEW, f"The {source} GST total differs from its tax components.",
                          "Verify the GST total and its breakdown against the source document.", 0)
    missing, changes = [], []
    for field in MONEY:
        a, b = left[field], right[field]
        if a is None or b is None:
            known = a if a is not None else b
            if field in {"taxable", "gst"} or (field in TAX_COMPONENTS and known is not None and Decimal(known) != ZERO):
                missing.append(field)
        elif abs(Decimal(a) - Decimal(b)) > tolerance:
            changes.append(field)
    if left["invoice_date"] and right["invoice_date"]:
        if left["invoice_date"] != right["invoice_date"]:
            changes.append("invoice date")
    else:
        missing.append("invoice date")
    display = {"gst": "total GST", "taxable": "taxable value", "total": "invoice value"}
    describe = lambda fields: ", ".join(display.get(field, field.upper() if field in MONEY else field) for field in fields)
    if missing:
        reason = f"Missing fields: {describe(missing)}."
        if changes:
            reason += f" Differences found in {describe(changes)}."
        return result(purchase, statement, PARTIAL, reason, "Verify the source documents and complete the missing fields.", 72)
    if changes:
        tax_fields = {*TAX_COMPONENTS, "gst"}
        status = TAX if tax_fields.intersection(changes) else TAXABLE if {"taxable", "total"}.intersection(changes) else DATE
        return result(purchase, statement, status, f"Differences in {describe(changes)}.", "Compare the source documents and confirm the correct values with the supplier.", 95)
    return result(purchase, statement, MATCH, "Compared fields agree within the configured tolerance.", "No reconciliation action required.", 100)


def corroborates_gstin_suggestion(purchase, statement, tolerance):
    left, right = purchase.values, statement.values
    if not left["invoice_date"] or left["invoice_date"] != right["invoice_date"]:
        return False
    comparable = [(Decimal(left[field]), Decimal(right[field])) for field in ("taxable", "gst")
                  if left[field] is not None and right[field] is not None]
    return (all(abs(a - b) <= tolerance for a, b in comparable)
            and any(a * b > ZERO for a, b in comparable))


def reconcile(purchases, statements, tolerance):
    left, right = defaultdict(list), defaultdict(list)
    results = []
    for documents, groups, is_purchase in ((purchases, left, True), (statements, right, False)):
        for doc in documents:
            if doc.values["document_type"] == "INVOICE":
                groups[key(doc)].append(doc)
            else:
                results.append(result(doc if is_purchase else None, None if is_purchase else doc, REVIEW,
                                      f"{doc.values['document_type'].replace('_', ' ').title()} requires a separate review.",
                                      "Verify the original document and amendment or note linkage.", 0))
    remaining_left, remaining_right = defaultdict(list), defaultdict(list)
    for k in sorted(left.keys() | right.keys()):
        a, b = left[k], right[k]
        if len(a) > 1 or len(b) > 1:
            for docs, is_purchase in ((a, True), (b, False)):
                for doc in docs:
                    results.append(result(doc if is_purchase else None, None if is_purchase else doc, DUPLICATE,
                                          f"Identity occurs {len(a)} time(s) in purchases and {len(b)} time(s) in GSTR-2B.",
                                          "Validate the original invoice and remove any verified duplicate.", 0))
        elif a and b:
            results.append(compare(a[0], b[0], tolerance))
        elif a:
            remaining_left[candidate_key(a[0])].append(a[0])
        else:
            remaining_right[candidate_key(b[0])].append(b[0])
    for k in sorted(remaining_left.keys() | remaining_right.keys()):
        a, b = remaining_left[k], remaining_right[k]
        single_candidate = len(a) == len(b) == 1
        if single_candidate and corroborates_gstin_suggestion(a[0], b[0], tolerance):
            results.append(result(a[0], b[0], GSTIN, "Invoice number, date, and available amounts agree but supplier GSTIN differs.",
                                  "Check both GSTINs and approve only if both records describe the same invoice.", 55))
            continue
        ambiguous = bool(a and b) and not single_candidate
        for docs, is_purchase in ((a, True), (b, False)):
            for doc in docs:
                status = REVIEW if ambiguous else MISSING_RETURN if is_purchase else MISSING_PURCHASE
                reason = "Multiple possible matches share this invoice number." if ambiguous else "No corresponding standard invoice was found in this period."
                action = "Compare candidates with original documents." if ambiguous else "Verify the return period and follow up with the supplier." if is_purchase else "Check the purchase register and source documents."
                results.append(result(doc if is_purchase else None, None if is_purchase else doc, status, reason, action, 0 if ambiguous else 100))
    return results


def save_documents(db, company, source, period, rows, upload_id=None, allow_partial=True):
    table = Purchase if source == "purchase" else ReturnRecord
    tolerance = Decimal(db.get(Settings, company.id).tolerance) if not allow_partial else None
    cleaned = []
    for index, row in enumerate(rows, 1):
        try:
            data = clean_row(row, company.gstin, period, source)
            if not allow_partial and any(data[x] is None or data[x] == "" for x in ("invoice_date", "taxable", "gst")):
                raise ParseError("Required accounting fields are incomplete.")
            if tolerance is not None and inconsistent_gst(data, tolerance):
                raise ParseError("The GST total differs from its tax components.")
            cleaned.append((data, str(row.get("data_source", "")).lower() == "demonstration"))
        except ParseError as exc:
            raise ParseError(f"Row {index}: {exc}") from None
    known = set(db.scalars(select(Supplier.gstin).where(Supplier.company_id == company.id)))
    records = []
    for row, demo in cleaned:
        identifier = row["supplier_gstin"]
        if identifier not in known:
            db.add(Supplier(company_id=company.id, gstin=identifier, name=row["supplier_name"] or identifier))
            known.add(identifier)
        record = table(company_id=company.id, upload_id=upload_id, period=period, recipient_gstin=company.gstin,
                       supplier_gstin=identifier, invoice_key=row["invoice_number"].strip().upper(), values=row, demo=demo)
        db.add(record)
        records.append(record)
    return records


def scoped(db, table, company, period):
    return list(db.scalars(select(table).where(table.company_id == company.id, table.period == period,
                                               table.recipient_gstin == company.gstin).order_by(table.id)))


def execute(db, job):
    company = db.get(Company, job.company_id)
    settings = db.get(Settings, company.id)
    purchases = scoped(db, Purchase, company, job.period)
    statements = scoped(db, ReturnRecord, company, job.period)
    counts = Counter()
    new_counts = Counter()
    db.add(RunPolicy(job_id=job.id, tolerance=settings.tolerance, manual_seconds=settings.manual_seconds))
    previous = db.scalar(select(Job.id).where(Job.company_id == company.id, Job.period == job.period,
                                              Job.report.is_(True)).order_by(Job.id.desc()))
    previous_rows = {(r.purchase_id, r.return_id, r.detail["status"]): r for r in
                     db.scalars(select(Result).where(Result.job_id == previous))} if previous else {}
    discrepancies = 0
    for purchase, statement, detail in reconcile(purchases, statements, Decimal(settings.tolerance)):
        purchase_id, return_id = purchase.id if purchase else None, statement.id if statement else None
        prior = previous_rows.get((purchase_id, return_id, detail["status"]))
        same_sources = prior is not None and all(prior.detail[field] == detail[field] for field in ("purchase", "statement"))
        decision = prior.decision if same_sources else None
        db.add(Result(company_id=company.id, job_id=job.id, purchase_id=purchase_id, return_id=return_id, detail=detail,
                      decision=decision))
        counts[detail["status"]] += 1
        if not same_sources:
            new_counts[detail["status"]] += 1
            discrepancies += itc_delta(detail) is not None
        for row in (purchase, statement):
            if row and row.expected:
                job.audited_total += 1
                job.audited_correct += int(row.expected == detail["status"])
    job.invoices = len(purchases)
    db.add(Notification(company_id=company.id, title="Reconciliation complete", message=f"{sum(counts.values())} results for {job.period}."))
    for title, n in (
        ("Missing invoices", new_counts[MISSING_RETURN] + new_counts[MISSING_PURCHASE]),
        ("Duplicate invoices", new_counts[DUPLICATE]),
        ("New mismatches", sum(new_counts[s] for s in (TAX, TAXABLE, DATE, GSTIN, PARTIAL, REVIEW))),
        ("Potential ITC discrepancies", discrepancies),
    ):
        if n:
            db.add(Notification(company_id=company.id, title=title, message=f"{n} result(s) for {job.period}. Review the reconciliation report."))
    return counts


def remove_period(db, company_id, period):
    job_ids = select(Job.id).where(Job.company_id == company_id, Job.period == period)
    db.execute(delete(Result).where(Result.company_id == company_id, Result.job_id.in_(job_ids)))
    for table in (Purchase, ReturnRecord, Upload):
        db.execute(delete(table).where(table.company_id == company_id, table.period == period))
