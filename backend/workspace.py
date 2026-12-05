import hashlib
import json
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from starlette.datastructures import UploadFile

from .auth import Admin, Current, audit, safe_name
from .automation import ACTIVE, WRITE, enqueue, folders, make_upload, uploaded
from .db import Audit, Company, Job, Notification, Purchase, ReturnRecord, Session, Settings, Supplier, Upload
from .demo import dataset, sample_invoice, seed
from .extract import FIELDS, GSTIN, LIMIT, MAX_ROWS, ParseError, amount, clean_row, parse_file, period_valid
from .reconcile import remove_period, save_documents, scoped
from .reports import FORMATS, csv_bytes, workbook
from starlette.responses import Response

router = APIRouter(prefix="/api")
Source = Literal["purchase", "return"]
TABLES = {"purchase": Purchase, "return": ReturnRecord}


def dump(row, *fields):
    return {field: getattr(row, field) for field in fields}


def owned(db, table, company_id, identifier):
    row = db.get(table, identifier)
    if row is None or row.company_id != company_id:
        raise HTTPException(404, "This record was not found.")
    return row


def validate_period(period):
    if not period_valid(period):
        raise HTTPException(422, "Select a valid return period.")
    return period


def file_response(raw, fmt, name):
    return Response(raw, media_type=FORMATS[fmt], headers={"Content-Disposition": f'attachment; filename="{name}.{fmt}"'})


def document_view(row):
    return {"id": row.id, "period": row.period, "demo": row.demo, "version": document_version(row), **row.values}


def document_version(row):
    raw = json.dumps(row.values, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def preview_view(upload, gstin, details=True):
    info = dump(upload, "id", "filename", "state", "period", "method", "confidence", "created")
    if details:
        errors = {}
        for i, row in enumerate(upload.rows):
            try:
                clean_row(row, gstin, upload.period, upload.source)
            except ParseError as exc:
                errors[i] = str(exc)
        info.update(rows=upload.rows, errors=errors)
    return info


@router.get("/documents/{source}")
def documents(source: Source, period: str, user: Current):
    with Session() as db:
        company = db.get(Company, user.company_id)
        rows = scoped(db, TABLES[source], company, validate_period(period))
        return [document_view(row) for row in rows]


@router.get("/documents/{source}/{identifier}")
def get_document(source: Source, identifier: int, user: Current):
    with Session() as db:
        return document_view(owned(db, TABLES[source], user.company_id, identifier))


@router.get("/uploads/{source}")
def uploads(source: Source, period: str, user: Current):
    with Session() as db:
        company = db.get(Company, user.company_id)
        validate_period(period)
        table = TABLES[source]
        counts = dict(db.execute(select(table.upload_id, func.count(table.id)).where(
            table.company_id == company.id, table.period == period, table.upload_id.is_not(None)
        ).group_by(table.upload_id)).all())
        records = db.scalars(select(Upload).where(Upload.company_id == company.id, Upload.source == source,
                                                  Upload.period == period).order_by(Upload.id.desc()))
        return [{**preview_view(u, company.gstin, False), "record_count": counts.get(u.id, len(u.rows))} for u in records]


def stage(company_id, source, period, name, raw):
    digest = hashlib.sha256(raw).hexdigest()
    with Session() as db:
        company = db.get(Company, company_id)
        existing = uploaded(db, company_id, source, period, digest)
        if existing:
            return preview_view(existing, company.gstin)
    rows, method, confidence = parse_file(name, raw, source, period, company.gstin)
    with WRITE, Session.begin() as db:
        upload = uploaded(db, company.id, source, period, digest)
        if not upload:
            upload = make_upload(company.id, source, period, name, digest, rows, method, confidence)
            db.add(upload)
            db.flush()
            if confidence is not None and confidence < 75:
                db.add(Notification(company_id=company.id, title="Low-confidence OCR extraction",
                                    message=f"Review the extracted rows in import #{upload.id}."))
        return preview_view(upload, company.gstin)


@router.post("/uploads/{source}", openapi_extra={"requestBody": {
    "required": True, "content": {"multipart/form-data": {"schema": {
        "type": "object", "required": ["period", "files"], "properties": {
            "period": {"type": "string"},
            "files": {"type": "array", "minItems": 1, "maxItems": 10, "items": {"type": "string", "format": "binary"}},
        },
    }}},
}})
async def upload(source: Source, request: Request, user: Current):
    # Resolve authentication before parsing or spooling any multipart files.
    async with request.form(max_files=10, max_fields=1) as form:
        period = validate_period(form.get("period"))
        files = form.getlist("files")
        if not files or any(not isinstance(file, UploadFile) for file in files):
            raise HTTPException(422, "Upload between one and ten files at once.")
        previews = []
        for file in files:
            name = Path((file.filename or "").replace("\\", "/")).name[:160]
            try:
                raw = await file.read(LIMIT + 1)
                previews.append(await run_in_threadpool(stage, user.company_id, source, period, name, raw))
            except ParseError as exc:
                previews.append({"filename": name, "error": str(exc)})
        return previews


@router.get("/upload/{identifier}")
def get_upload(identifier: int, user: Current):
    with Session() as db:
        return preview_view(owned(db, Upload, user.company_id, identifier), db.get(Company, user.company_id).gstin)


class Rows(BaseModel):
    rows: list[dict] = Field(min_length=1, max_length=MAX_ROWS)


@router.post("/upload/{identifier}/commit")
def commit_upload(identifier: int, data: Rows, user: Current):
    with WRITE, Session.begin() as db:
        upload = owned(db, Upload, user.company_id, identifier)
        if upload.state == "Imported":
            raise HTTPException(409, "This file has already been imported.")
        if len(data.rows) > len(upload.rows):
            raise HTTPException(422, "The preview cannot add rows to a file.")
        company = db.get(Company, user.company_id)
        saved = save_documents(db, company, upload.source, upload.period, data.rows, upload.id)
        upload.state = "Imported"
        upload.rows = []
        audit(db, user, "Confirmed file import", upload_id=identifier, record_count=len(saved), source=upload.source)
        return {"saved": len(saved)}


@router.delete("/upload/{identifier}")
def delete_preview(identifier: int, user: Current):
    with WRITE, Session.begin() as db:
        upload = owned(db, Upload, user.company_id, identifier)
        if upload.state == "Imported":
            raise HTTPException(409, "Imported files are managed under period data controls.")
        db.delete(upload)
        audit(db, user, "Discarded file preview", upload_id=identifier)
        return {"ok": True}


@router.patch("/documents/{source}/{identifier}")
def correction(source: Source, identifier: int, values: dict, user: Current):
    with WRITE, Session.begin() as db:
        doc = owned(db, TABLES[source], user.company_id, identifier)
        if "version" in values and values["version"] != document_version(doc):
            raise HTTPException(409, "This invoice changed after you opened it. Reopen the correction to review the latest values.")
        merged = clean_row({**doc.values, **values}, doc.recipient_gstin, doc.period, source)
        changed = [key for key, value in merged.items() if value != doc.values.get(key)]
        if changed:
            doc.expected = None
        doc.values = merged
        doc.supplier_gstin, doc.invoice_key = merged["supplier_gstin"], merged["invoice_number"].strip().upper()
        if not db.scalar(select(Supplier.id).where(Supplier.company_id == user.company_id, Supplier.gstin == doc.supplier_gstin)):
            db.add(Supplier(company_id=user.company_id, gstin=doc.supplier_gstin, name=merged["supplier_name"] or doc.supplier_gstin))
        if changed:
            audit(db, user, "Corrected invoice fields", source=source, document_id=identifier, fields=changed)
        return document_view(doc)


@router.get("/notifications")
def notifications(user: Current):
    with Session() as db:
        return [dump(item, "id", "title", "message", "read", "created")
                for item in db.scalars(select(Notification).where(Notification.company_id == user.company_id).order_by(Notification.id.desc()))]


@router.get("/notifications/unread")
def unread_notifications(user: Current):
    with Session() as db:
        return {"count": db.scalar(select(func.count(Notification.id)).where(
            Notification.company_id == user.company_id, Notification.read.is_(False)))}


@router.post("/notifications/read")
def mark_read(user: Current, identifier: int | None = None):
    with WRITE, Session.begin() as db:
        rows = [owned(db, Notification, user.company_id, identifier)] if identifier is not None else db.scalars(
            select(Notification).where(Notification.company_id == user.company_id, Notification.read.is_(False)))
        for row in rows:
            row.read = True
    return {"ok": True}


@router.get("/audit")
def audit_log(user: Admin):
    with Session() as db:
        return [dump(row, "id", "user_id", "action", "detail", "created")
                for row in db.scalars(select(Audit).where(Audit.company_id == user.company_id).order_by(Audit.id.desc()))]


class SupplierInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    gstin: str = Field(min_length=15, max_length=15)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=160)


@router.post("/suppliers")
def add_supplier(data: SupplierInput, user: Current):
    return save_supplier(data, user, None)


@router.put("/suppliers/{identifier}")
def edit_supplier(identifier: int, data: SupplierInput, user: Current):
    return save_supplier(data, user, identifier)


def save_supplier(data, user, identifier):
    gstin = data.gstin.upper()
    if not GSTIN.fullmatch(gstin):
        raise HTTPException(422, "Enter a valid supplier GSTIN format.")
    with WRITE, Session.begin() as db:
        existing = db.scalar(select(Supplier).where(Supplier.company_id == user.company_id, Supplier.gstin == gstin))
        if existing and existing.id != identifier:
            raise HTTPException(409, "A supplier already uses this GSTIN.")
        row = owned(db, Supplier, user.company_id, identifier) if identifier else Supplier(company_id=user.company_id, gstin=gstin)
        if identifier and row.gstin != gstin:
            for table in TABLES.values():
                if db.scalar(select(table.id).where(table.company_id == user.company_id, table.supplier_gstin == row.gstin).limit(1)):
                    raise HTTPException(409, "Correct linked invoice GSTINs before changing this supplier's GSTIN.")
        row.gstin, row.name, row.phone, row.email = gstin, safe_name(data.name), data.phone.strip(), data.email.strip()
        db.add(row)
        db.flush()
        audit(db, user, "Updated supplier" if identifier else "Created supplier", supplier_id=row.id)
        return dump(row, "id", "name", "gstin", "phone", "email")


@router.get("/settings")
def get_settings(user: Current):
    with Session() as db:
        row = db.get(Settings, user.company_id)
        return dump(row, "tolerance", "manual_seconds", "period", "interval", "bot_enabled", "next_run")


class Preferences(BaseModel):
    tolerance: str = Field(max_length=24)
    manual_seconds: int = Field(ge=5, le=3600)


@router.patch("/settings")
def update_settings(data: Preferences, user: Admin):
    tolerance = amount(data.tolerance)
    if not 0 <= tolerance <= 10000:
        raise HTTPException(422, "Set a tolerance between 0 and 10,000 INR.")
    with WRITE, Session.begin() as db:
        row = db.get(Settings, user.company_id)
        row.tolerance, row.manual_seconds = str(tolerance), data.manual_seconds
        audit(db, user, "Updated reconciliation settings")
    return {"ok": True}


@router.delete("/period/{period}")
def delete_data(period: str, user: Admin):
    validate_period(period)
    with WRITE, Session.begin() as db:
        config = db.get(Settings, user.company_id)
        if (config.bot_enabled and config.period == period) or db.scalar(select(Job.id).where(
            Job.company_id == user.company_id, Job.period == period, Job.status.in_(ACTIVE)
        )):
            raise HTTPException(409, "Stop automation for this period before deleting its data.")
        try:
            paths = folders(user.company_id, period)
        except (OSError, RuntimeError):
            raise HTTPException(409, "The automation folders for this period are unavailable.") from None
        archives = [paths[folder] / source for folder in ("completed", "failed") for source in TABLES]
        targets = [paths["reports"], paths["purchase"], paths["gstr2b"], *archives]
        if any(folder.resolve() != folder for folder in targets):
            raise HTTPException(409, "An archive folder is outside the configured automation workspace.")
        for folder in targets:
            if folder.exists():
                for file in folder.iterdir():
                    if file.is_file() and not file.is_symlink():
                        try:
                            file.unlink()
                        except OSError:
                            raise HTTPException(409, "A period file could not be removed. Close any open files and retry.") from None
        for job in db.scalars(select(Job).where(Job.company_id == user.company_id, Job.period == period)):
            job.report = False
        remove_period(db, user.company_id, period)
        audit(db, user, "Deleted period records and files", period=period)
    return {"ok": True}


@router.post("/demo")
def load_demo(period: str, user: Current, request: Request):
    validate_period(period)
    with WRITE, Session.begin() as db:
        if db.scalar(select(Job.id).where(Job.company_id == user.company_id, Job.status.in_(ACTIVE))):
            raise HTTPException(409, "Wait for the active automation job before loading demo records.")
        company = db.get(Company, user.company_id)
        contaminated = any(db.scalar(select(table.id).where(table.company_id == company.id, table.period == period,
                                                            table.upload_id.is_not(None)).limit(1))
                           for table in TABLES.values())
        if contaminated:
            raise HTTPException(409, "Select an empty period for demo records.")
        count = seed(db, company, period)
        job, _ = enqueue(db, user.company_id, period, "reconcile")
        audit(db, user, "Loaded demonstration data", period=period, records=count, job_id=job.id)
    request.app.state.worker.wake.set()
    return {"saved": count, "job_id": job.id}


@router.get("/samples/{sample}")
def samples(sample: Literal["invoice-pdf", "invoice-png", "purchase-xlsx", "purchase-csv", "return-json", "return-xlsx",
                            "matching-return-json"], period: str, user: Current):
    validate_period(period)
    with Session() as db:
        gstin = db.get(Company, user.company_id).gstin
    name, fmt = sample.rsplit("-", 1)
    if name == "invoice":
        raw, _ = sample_invoice(gstin, period, scanned=fmt == "png")
    elif name == "matching-return":
        row = dict(dataset(gstin, period)[1][0][0], data_source="Demonstration")
        raw = json.dumps({"gstin": gstin, "rtnprd": period[5:] + period[:4], "records": [row]}, indent=2).encode()
    else:
        labels = dataset(gstin, period)[name == "return"]
        rows = [dict(row, data_source="Demonstration") for row, _ in labels]
        if fmt == "json":
            raw = json.dumps({"gstin": gstin, "rtnprd": period[5:] + period[:4], "records": rows}, indent=2).encode()
        else:
            columns = (*FIELDS, "data_source")
            raw = (workbook if fmt == "xlsx" else csv_bytes)(columns, [[row[field] for field in columns] for row in rows])
    return file_response(raw, fmt, f"demo-{name}-{period}")


@router.post("/evaluation/ocr")
def benchmark_ocr(period: str, user: Current):
    validate_period(period)
    with Session() as db:
        gstin = db.get(Company, user.company_id).gstin
    raw, reference = sample_invoice(gstin, period, scanned=True)
    started = time.monotonic()
    rows, _, confidence = parse_file("sample.png", raw, "purchase", period, gstin)
    duration = time.monotonic() - started
    matches = sum(str(rows[0].get(field, "")).strip() == str(reference[field]) for field in FIELDS)
    with WRITE, Session.begin() as db:
        config = db.get(Settings, user.company_id)
        config.ocr_correct, config.ocr_total, config.ocr_duration = matches, len(FIELDS), duration
    return {"correct": matches, "total": len(FIELDS), "seconds": duration, "confidence": confidence}
