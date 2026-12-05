from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from os import fstat
from stat import S_ISREG
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Numeric, case, cast, func, or_, select

from .auth import Admin, Current, audit
from .automation import ACTIVE, WRITE, enqueue, folders, log
from .db import Company, ExecutionLog, Job, JobRetry, Purchase, Result, ReturnRecord, RunPolicy, Session, Settings, Supplier, Upload, now
from .reconcile import GSTIN, MATCH, PARTIAL, STATUSES, ZERO, gst, itc_delta, scoped
from .reports import TITLES, build_report
from .workspace import dump, file_response, owned, validate_period

router = APIRouter(prefix="/api")
JOB_FIELDS = ("id", "period", "kind", "status", "created", "started", "finished", "duration", "processed",
              "succeeded", "failed", "review", "cancel", "report", "invoices", "audited_correct", "audited_total")


def latest(db, company_id, period):
    return db.scalar(select(Job).where(Job.company_id == company_id, Job.period == period, Job.report.is_(True)).order_by(Job.id.desc()))


def result_rows(db, job):
    return list(db.scalars(select(Result).where(Result.job_id == job.id).order_by(Result.id))) if job else []


def jobs_in(db, company_id, period, limit=None):
    query = select(Job).where(Job.company_id == company_id, Job.period == period).order_by(Job.id.desc())
    return list(db.scalars(query.limit(limit)))


def job_view(job):
    return {**dump(job, *JOB_FIELDS), "skipped": max(0, job.processed - job.succeeded - job.failed - job.review)}


def known_periods(db, company_id):
    periods = set()
    for table in (Purchase, ReturnRecord, Job, Upload):
        periods.update(db.scalars(select(table.period).where(table.company_id == company_id).distinct()))
    return sorted(periods)


def latest_jobs(company_id, periods):
    return select(Job.period, func.max(Job.id).label("run_id")).where(
        Job.company_id == company_id, Job.report.is_(True), Job.period.in_(periods)
    ).group_by(Job.period).subquery()


def trailing_periods(period):
    year, month = map(int, period.split("-"))
    end = year * 12 + month - 1
    return [f"{index // 12:04}-{index % 12 + 1:02}" for index in range(end - 11, end + 1)]


def trend(db, company_id, period):
    runs = latest_jobs(company_id, trailing_periods(period))
    status = Result.detail["status"].as_string()
    query = select(runs.c.period, func.sum(case((status == MATCH, 1), else_=0)), func.count(Result.id)).outerjoin(
        Result, Result.job_id == runs.c.run_id).group_by(runs.c.period).order_by(runs.c.period)
    return [{"period": month, "matched": matched, "exceptions": total - matched} for month, matched, total in db.execute(query)]


def publishable_job(db, company_id, period, run_id):
    if run_id is None:
        return latest(db, company_id, period)
    job = owned(db, Job, company_id, run_id)
    if not job.report or job.period != period:
        raise HTTPException(404, "This reconciliation run was not found in the selected period.")
    return job


@router.get("/dashboard")
def dashboard(period: str, user: Current):
    validate_period(period)
    with Session() as db:
        company = db.get(Company, user.company_id)
        config = db.get(Settings, user.company_id)
        purchases = scoped(db, Purchase, company, period)
        statements = scoped(db, ReturnRecord, company, period)
        job = latest(db, company.id, period)
        policy = db.get(RunPolicy, job.id) if job else None
        rows = result_rows(db, job)
        counts = Counter(row.detail["status"] for row in rows)
        supplier = Counter()
        names = dict(db.execute(select(Supplier.gstin, Supplier.name).where(Supplier.company_id == company.id)).all())
        for row in rows:
            if row.detail["status"] != MATCH:
                doc = row.detail["purchase"] or row.detail["statement"]
                identifier = doc["supplier_gstin"]
                supplier[identifier] += 1
                names.setdefault(identifier, doc["supplier_name"] or identifier)
        purchase_gst, statement_gst = sum((gst(r.values) for r in purchases), ZERO), sum((gst(r.values) for r in statements), ZERO)
        matched_gst = sum((gst(r.detail["purchase"]) for r in rows if r.detail["status"] == MATCH), ZERO)
        potential = sum((itc_delta(row.detail) or ZERO for row in rows), ZERO)
        jobs = jobs_in(db, company.id, period, 6)
        outcomes = dict(db.execute(select(Job.status, func.count(Job.id)).where(
            Job.company_id == company.id, Job.period == period,
            (Job.status == "Failed") | ((Job.status == "Completed") & Job.report.is_(True))
        ).group_by(Job.status)).all())
        evaluated = sum(outcomes.values())
        manual = job.invoices * (policy.manual_seconds if policy else config.manual_seconds) if job else None
        # Import time can precede a manual reconciliation job and is only measured by the watch or retry job that ran it.
        stale = bool(job and ({d.id for d in purchases} != {r.purchase_id for r in rows if r.purchase_id is not None}
                             or {d.id for d in statements} != {r.return_id for r in rows if r.return_id is not None}))
        if job:
            current_purchase = {d.id: d.values for d in purchases}
            current_statement = {d.id: d.values for d in statements}
            stale = stale or any((r.purchase_id is not None and r.detail["purchase"] != current_purchase.get(r.purchase_id))
                                 or (r.return_id is not None and r.detail["statement"] != current_statement.get(r.return_id))
                                 for r in rows)
        policy_changed = policy is not None and Decimal(policy.tolerance) != Decimal(config.tolerance)
        matched_share = round(counts[MATCH] * 100 / job.invoices, 1) if job and job.invoices else None
        active = next((row for row in jobs if row.status in ACTIVE), None)
        return {
            "counts": dict(counts), "purchase_count": len(purchases), "statement_count": len(statements),
            "purchase_gst": str(purchase_gst), "statement_gst": str(statement_gst), "matched_gst": str(matched_gst),
            "potential": str(potential), "demo": any(d.demo for d in purchases) or any(d.demo for d in statements),
            "total_results": len(rows), "periods": known_periods(db, company.id), "stale": stale or policy_changed,
            "suppliers": [{"gstin": identifier, "name": names[identifier], "count": n} for identifier, n in supplier.most_common(6)],
            "timeline": trend(db, company.id, period), "jobs": [job_view(j) for j in jobs],
            "progress": {"run_id": job.id if job else None, "active_job_id": active.id if active else None,
                         "active_status": active.status if active else None, "purchases_compared": job.invoices if job else None,
                         "matched_share": matched_share},
            "evaluation": {
                "processed": job.invoices if job else 0, "automation_seconds": job.duration if job else None,
                "estimated_manual_seconds": manual, "estimated_saved_seconds": max(0, manual - job.duration) if job else None,
                "accuracy": round(job.audited_correct * 100 / job.audited_total, 1) if job and job.audited_total else None,
                "labeled_records": job.audited_total if job else 0,
                "ocr_accuracy": round(config.ocr_correct * 100 / config.ocr_total, 1) if config.ocr_total else None,
                "ocr_total": config.ocr_total, "ocr_seconds": config.ocr_duration,
                "evaluated_jobs": evaluated,
                "success_rate": round(outcomes.get("Completed", 0) * 100 / evaluated, 1) if evaluated else None,
                "failure_rate": round(outcomes.get("Failed", 0) * 100 / evaluated, 1) if evaluated else None,
            }
        }


@router.get("/results")
def results(period: str, user: Current, run_id: int | None = None):
    with Session() as db:
        job = publishable_job(db, user.company_id, validate_period(period), run_id)
        return [result_view(row) for row in result_rows(db, job)]


def result_view(row):
    return {"id": row.id, "purchase_id": row.purchase_id, "return_id": row.return_id, "decision": row.decision, **row.detail}


@router.get("/results/query")
def query_results(
    period: str, user: Current, run_id: int | None = None, search: str = Query("", max_length=160),
    status: str = Query("", max_length=80), supplier: str = Query("", max_length=15),
    date_from: str = Query("", alias="from", pattern=r"^(?:|\d{4}-\d{2}-\d{2})$"),
    date_to: str = Query("", alias="to", pattern=r"^(?:|\d{4}-\d{2}-\d{2})$"),
    page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
    sort: Literal["id", "invoice", "supplier", "identifier", "date", "purchase", "statement", "difference", "status", "confidence"] = "id",
    direction: Literal["asc", "desc"] = "asc",
):
    validate_period(period)
    if status and status not in STATUSES:
        raise HTTPException(422, "Choose a recognized reconciliation status.")
    try:
        for value in (date_from, date_to):
            if value:
                date.fromisoformat(value)
    except ValueError:
        raise HTTPException(422, "Use valid dates for the reconciliation filter.") from None
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "The start date must be on or before the end date.")
    with Session() as db:
        job = publishable_job(db, user.company_id, period, run_id)
        if job is None:
            return {"run_id": None, "page": 1, "page_size": page_size, "total": 0, "unfiltered_total": 0, "items": [], "suppliers": []}

        detail = Result.detail
        invoice = func.coalesce(detail[("purchase", "invoice_number")].as_string(), detail[("statement", "invoice_number")].as_string())
        name = func.coalesce(detail[("purchase", "supplier_name")].as_string(), detail[("statement", "supplier_name")].as_string())
        gstin = func.coalesce(detail[("purchase", "supplier_gstin")].as_string(), detail[("statement", "supplier_gstin")].as_string())
        dated = func.coalesce(func.nullif(detail[("purchase", "invoice_date")].as_string(), ""),
                              func.nullif(detail[("statement", "invoice_date")].as_string(), ""))
        state = detail["status"].as_string()
        base_filter = Result.job_id == job.id
        filters = [base_filter]
        if search.strip():
            text_fields = (invoice, name, gstin, state, detail[("statement", "supplier_gstin")].as_string())
            filters.append(or_(*(col.icontains(search.strip(), autoescape=True) for col in text_fields)))
        if status:
            filters.append(state == status)
        if supplier:
            filters.append(gstin == supplier)
        if date_from:
            filters.append(dated >= date_from)
        if date_to:
            filters.append(dated <= date_to)
        order = {
            "id": Result.id, "invoice": invoice.collate("NOCASE"), "supplier": name.collate("NOCASE"),
            "identifier": gstin, "date": dated, "status": state.collate("NOCASE"),
            "purchase": cast(detail[("purchase", "gst")].as_string(), Numeric(14, 2)),
            "statement": cast(detail[("statement", "gst")].as_string(), Numeric(14, 2)),
            "difference": cast(detail["difference"].as_string(), Numeric(14, 2)), "confidence": detail["confidence"].as_integer(),
        }[sort]
        supplier_rows = list(db.execute(
            select(gstin, func.max(name), func.count(Result.id)).where(base_filter).group_by(gstin).order_by(func.max(name), gstin)
        ))
        total = db.scalar(select(func.count(Result.id)).where(*filters))
        page = min(page, max(1, (total + page_size - 1) // page_size))
        ordering = order.desc() if direction == "desc" else order.asc()
        results = db.scalars(select(Result).where(*filters).order_by(ordering.nulls_last(), Result.id).offset(
            (page - 1) * page_size).limit(page_size))
        return {"run_id": job.id, "page": page, "page_size": page_size, "total": total,
                "unfiltered_total": sum(count for _, _, count in supplier_rows), "items": [result_view(row) for row in results],
                "suppliers": [{"gstin": code, "name": label or code} for code, label, _ in supplier_rows]}


@router.get("/results/runs")
def runs(period: str, user: Current):
    validate_period(period)
    with Session() as db:
        query = select(Job).where(Job.company_id == user.company_id, Job.period == period, Job.report.is_(True)).order_by(Job.id.desc())
        return [dump(job, "id", "finished", "kind", "status") for job in db.scalars(query)]


class Decision(BaseModel):
    decision: Literal["Approved", "Rejected"]


@router.patch("/results/{identifier}")
def decide(identifier: int, data: Decision, user: Current):
    with WRITE, Session.begin() as db:
        row = owned(db, Result, user.company_id, identifier)
        job = db.get(Job, row.job_id)
        recent = latest(db, user.company_id, job.period)
        if recent is None or recent.id != job.id:
            raise HTTPException(409, "Review the result from the most recent run.")
        if row.detail["status"] not in (GSTIN, PARTIAL) or not row.purchase_id or not row.return_id:
            raise HTTPException(422, "This result does not contain a suggested pair.")
        for table, identifier, field in ((Purchase, row.purchase_id, "purchase"), (ReturnRecord, row.return_id, "statement")):
            if owned(db, table, user.company_id, identifier).values != row.detail[field]:
                raise HTTPException(409, "Source records changed. Rerun reconciliation before reviewing this pair.")
        row.decision = data.decision
        audit(db, user, "Reviewed suggested invoice pair", result_id=row.id, decision=data.decision)
        return {"decision": row.decision}


@router.get("/suppliers")
def suppliers(period: str, user: Current):
    validate_period(period)
    with Session() as db:
        rows = list(db.scalars(select(Supplier).where(Supplier.company_id == user.company_id).order_by(Supplier.name)))
        company = db.get(Company, user.company_id)
        stats = defaultdict(Counter)
        for doc in scoped(db, Purchase, company, period):
            stats[doc.supplier_gstin]["invoices"] += 1
            stats[doc.supplier_gstin]["gst"] += gst(doc.values)
        history = defaultdict(list)
        month_stats = defaultdict(Counter)
        latest_runs = latest_jobs(user.company_id, known_periods(db, user.company_id))
        for month, rs in db.execute(select(latest_runs.c.period, Result).join(Result, Result.job_id == latest_runs.c.run_id)):
            detail = rs.detail
            identity = detail["purchase"] or detail["statement"]
            counter = month_stats[month, identity["supplier_gstin"]]
            if detail["status"] == MATCH:
                counter["matched"] += 1
            else:
                counter["unmatched"] += bool(detail["purchase"])
                counter["outstanding"] += (rs.decision != "Approved" or itc_delta(detail) is not None)
        for (month, identifier), counter in sorted(month_stats.items(), reverse=True):
            history[identifier].append({"period": month, **dict(counter)})
            if month == period:
                stats[identifier].update(counter)
        return [{**dump(row, "id", "name", "gstin", "email", "phone"),
                 "invoices": stats[row.gstin]["invoices"], "gst": str(stats[row.gstin]["gst"]),
                 "matched": stats[row.gstin]["matched"], "unmatched": stats[row.gstin]["unmatched"],
                 "outstanding": stats[row.gstin]["outstanding"], "history": history[row.gstin]} for row in rows]


@router.get("/jobs")
def get_jobs(period: str, user: Current):
    validate_period(period)
    with Session() as db:
        config = db.get(Settings, user.company_id)
        rows = jobs_in(db, user.company_id, period)
        active = db.scalar(select(Job).where(Job.company_id == user.company_id, Job.status.in_(ACTIVE)).order_by(Job.id))
        try:
            paths = folders(user.company_id, period)
        except OSError:
            raise HTTPException(409, "The automation folders for this period are unavailable.") from None
        retry = db.get(JobRetry, active.id) if active and active.status == "Queued" else None
        return {"jobs": [job_view(j) for j in rows],
                "active": job_view(active) if active else None,
                "retry_at": retry.next_attempt if retry else None,
                "status": active.status if active else rows[0].status if rows else "Idle",
                "schedule": dump(config, "bot_enabled", "period", "interval", "next_run"),
                "folders": {name: str(path) for name, path in paths.items()}}


class JobRequest(BaseModel):
    period: str
    interval: int = Field(default=60, ge=5, le=86400)


@router.post("/jobs/reconcile")
def run_reconciliation(data: JobRequest, user: Current, request: Request):
    validate_period(data.period)
    with WRITE, Session.begin() as db:
        job, created = enqueue(db, user.company_id, data.period, "reconcile")
        if not created:
            raise HTTPException(409, "An automation job is already active.")
        audit(db, user, "Queued reconciliation", job_id=job.id, period=data.period)
    request.app.state.worker.wake.set()
    return dump(job, *JOB_FIELDS)


@router.post("/jobs/{action}")
def bot_control(action: Literal["start", "stop", "schedule", "retry"], data: JobRequest, user: Admin, request: Request):
    validate_period(data.period)
    with WRITE, Session.begin() as db:
        config = db.get(Settings, user.company_id)
        active = db.scalar(select(Job).where(Job.company_id == user.company_id, Job.status.in_(ACTIVE)).order_by(Job.id))
        job = None
        if action == "stop":
            config.bot_enabled, config.next_run = False, None
            if active:
                active.cancel = True
                if active.status == "Queued":
                    active.status, active.finished = "Cancelled", now()
                    log(db, active, "Queued job cancelled.")
                else:
                    log(db, active, "Cancellation requested.")
        elif action == "retry":
            if active:
                raise HTTPException(409, "Wait for the active job before retrying.")
            job, _ = enqueue(db, user.company_id, data.period, "retry")
        else:
            if active and active.period != data.period:
                raise HTTPException(409, "Wait for automation in the other period.")
            config.bot_enabled, config.period, config.interval, config.next_run = True, data.period, data.interval, now()
            if action == "start" and not active:
                job, _ = enqueue(db, user.company_id, data.period, "watch")
        audit(db, user, f"Automation {action}", period=data.period, job_id=job.id if job else None)
    request.app.state.worker.wake.set()
    return {"job_id": job.id if job else None, "enabled": config.bot_enabled}


@router.get("/jobs/{identifier}/logs")
def job_logs(identifier: int, user: Current):
    with Session() as db:
        owned(db, Job, user.company_id, identifier)
        rows = db.scalars(select(ExecutionLog).where(ExecutionLog.company_id == user.company_id,
                                                     ExecutionLog.job_id == identifier).order_by(ExecutionLog.id))
        return [dump(row, "id", "created", "message", "level") for row in rows]


@router.get("/jobs/{identifier}/report")
def job_report(identifier: int, user: Current):
    with WRITE, Session() as db:
        job = owned(db, Job, user.company_id, identifier)
        if not job.report:
            raise HTTPException(404, "This job has no archived report.")
        try:
            path = folders(user.company_id, job.period)["reports"] / f"reconciliation-{job.id}.pdf"
            if path.resolve() != path or not path.is_file():
                raise HTTPException(404, "This job has no archived report.")
            with path.open("rb") as stream:
                entry = path.lstat()
                opened = fstat(stream.fileno())
                if (not S_ISREG(entry.st_mode) or opened.st_nlink != 1
                        or (entry.st_dev, entry.st_ino) != (opened.st_dev, opened.st_ino) or path.resolve() != path):
                    raise HTTPException(404, "This job has no archived report.")
                raw = stream.read()
        except FileNotFoundError:
            raise HTTPException(404, "This job has no archived report.") from None
        except (OSError, RuntimeError):
            raise HTTPException(409, "The report archive is unavailable.") from None
        return file_response(raw, "pdf", f"reconciliation-{job.id}")


@router.get("/reports")
def report_types(user: Current):
    return TITLES


def generate(db, user, period, category, fmt, selected=None, run_id=None):
    if category not in TITLES:
        raise HTTPException(404, "Unknown report type.")
    company = db.get(Company, user.company_id)
    job = publishable_job(db, company.id, validate_period(period), run_id)
    rows = result_rows(db, job)
    if selected is not None:
        rows = [row for row in rows if row.id in selected]
        if len(rows) != len(selected):
            raise HTTPException(404, "One or more selected results were not found in this period.")
    jobs = jobs_in(db, company.id, period) if category == "automation" else []
    raw = build_report(company, period, rows, jobs, category, fmt, run=job)
    return file_response(raw, fmt, f"gst-recon-{category}-{period}")


@router.get("/reports/{category}/{fmt}")
def report(category: str, fmt: Literal["pdf", "xlsx", "csv"], period: str, user: Current):
    with Session() as db:
        return generate(db, user, period, category, fmt)


class Selected(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=20000)
    run_id: int | None = None


@router.post("/reports/selected")
def report_selected(data: Selected, period: str, user: Current):
    with Session() as db:
        return generate(db, user, period, "complete", "csv", set(data.ids), data.run_id)
