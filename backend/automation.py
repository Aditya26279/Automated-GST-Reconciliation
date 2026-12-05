import hashlib
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, RLock, Thread
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from .db import DATA, Company, ExecutionLog, Job, JobRetry, Notification, Result, Session, Settings, Upload, now
from .extract import EXTENSIONS, LIMIT, ParseError, parse_file
from .reconcile import execute, save_documents
from .reports import build_report

WRITE = RLock()
ACTIVE = ("Queued", "Running")
WATCH_ROOT = Path(os.environ.get("GST_WATCH_DIR", DATA / "automation")).resolve()
TEMP_SUFFIXES = {".tmp", ".part", ".partial", ".crdownload", ".download"}
RETRY_DELAYS = (5, 10, 20)


class InputPending(Exception):
    pass


def folders(company_id, period):
    root = WATCH_ROOT / str(company_id) / period
    paths = {name: root / name for name in ("purchase", "gstr2b", "completed", "failed", "reports")}
    with WRITE:
        for path in paths.values():
            if path.resolve() != path:
                raise OSError("Unsafe automation folder.")
            path.mkdir(parents=True, exist_ok=True)
    return paths


def log(db, job, message, level="info"):
    db.add(ExecutionLog(company_id=job.company_id, job_id=job.id, message=message, level=level))


def enqueue(db, company_id, period, kind):
    active = db.scalar(select(Job).where(Job.company_id == company_id, Job.status.in_(ACTIVE)).order_by(Job.id))
    if active:
        return active, False
    job = Job(company_id=company_id, period=period, kind=kind)
    db.add(job)
    db.flush()
    log(db, job, "Job queued.")
    return job, True


def uploaded(db, company_id, source, period, digest):
    return db.scalar(select(Upload).where(Upload.company_id == company_id, Upload.source == source,
                                         Upload.period == period, Upload.digest == digest))


def make_upload(company_id, source, period, name, digest, rows, method, confidence, state="Preview"):
    return Upload(company_id=company_id, source=source, period=period, digest=digest,
                  filename=Path(name.replace("\\", "/")).name[:160], rows=rows, method=method,
                  confidence=confidence, state=state)


def is_cancelled(job_id):
    with Session() as db:
        return db.get(Job, job_id).cancel


def input_files(paths, retry):
    for source, directory in (("purchase", "purchase"), ("return", "gstr2b")):
        incoming = paths[directory]
        for folder in ([incoming, paths["failed"] / source] if retry else [incoming]):
            if folder.resolve() != folder:
                raise OSError("Unsafe automation folder.")
            if not folder.exists():
                continue
            for path in sorted(folder.iterdir()):
                try:
                    if path.is_symlink() or not path.is_file() or path.name.startswith(".") or path.suffix.lower() in TEMP_SUFFIXES:
                        continue
                    if folder == incoming and abs(time.time() - path.stat().st_mtime) < 2:
                        continue
                    yield source, path
                except FileNotFoundError:
                    continue


def archive(path, destination, source):
    folder = destination / source
    if folder.resolve() != folder:
        raise OSError("Unsafe archive folder.")
    folder.mkdir(exist_ok=True)
    # Preserve the file if an identically named file is already archived.
    target = folder / path.name
    if target != path:
        if target.exists():
            target = folder / f"{uuid4().hex[:12]}-{path.stem[:150]}{path.suffix}"
        path.replace(target)


def file_version(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def verify_input(path, original):
    if path.is_symlink() or file_version(path.stat()) != original:
        raise InputPending


def defer_input(job_id):
    with WRITE, Session.begin() as db:
        job = db.get(Job, job_id)
        log(db, job, "A file is still being copied or is locked. It will be checked again.", "warning")


def handle_file(job_id, source, path, paths, stopping):
    with Session() as db:
        job = db.get(Job, job_id)
        company = db.get(Company, job.company_id)
    error, parsed, digest, original = None, None, None, None
    try:
        original = file_version(path.stat())
        verify_input(path, original)
        if path.suffix.lower() not in EXTENSIONS[source] or original[2] > LIMIT:
            raise ParseError("Unsupported file type or file size.")
        with path.open("rb") as stream:
            if file_version(os.fstat(stream.fileno())) != original:
                raise InputPending
            raw = stream.read(LIMIT + 1)
            if len(raw) != original[2] or file_version(os.fstat(stream.fileno())) != original:
                raise InputPending
        digest = hashlib.sha256(raw).hexdigest()
        with Session() as db:
            known = uploaded(db, company.id, source, job.period, digest)
        if known and known.state == "Preview":
            parsed = known.rows, known.method, known.confidence
        elif not known:
            parsed = parse_file(path.name, raw, source, job.period, company.gstin,
                                cancelled=lambda: stopping() or is_cancelled(job_id))
    except (InputPending, FileNotFoundError):
        defer_input(job_id)
        return
    except (ParseError, OSError) as exc:
        if isinstance(exc, OSError) and getattr(exc, "winerror", None) in (32, 33):
            defer_input(job_id)
            return
        error = str(exc) if isinstance(exc, ParseError) else "The input file could not be read."
    if stopping() or is_cancelled(job_id):
        return
    outcome, note, title = "failed", error, "Automation task failed"
    with WRITE, Session.begin() as db:
        job = db.get(Job, job_id)
        if job.cancel:
            return
        if original is not None:
            try:
                verify_input(path, original)
            except (InputPending, FileNotFoundError):
                log(db, job, "The input changed during extraction. It will be checked again.", "warning")
                return
        if not error:
            known = uploaded(db, company.id, source, job.period, digest)
            if known and known.state == "Imported":
                outcome, note = "skipped", "Previously imported file skipped."
            else:
                if not known:
                    rows, method, confidence = parsed
                    known = make_upload(company.id, source, job.period, path.name, digest, rows, method, confidence)
                    db.add(known)
                    db.flush()
                    if confidence is None or confidence >= 75:
                        try:
                            save_documents(db, company, source, job.period, rows, known.id, allow_partial=False)
                            known.state = "Imported"
                            known.rows = []
                        except ParseError as exc:
                            log(db, job, str(exc), "warning")
                if known.state == "Imported":
                    outcome, note = "succeeded", "File extracted, validated, and imported."
                else:
                    outcome, note = "review", "An extracted file is awaiting manual review."
                    title = "Low-confidence OCR extraction" if known.confidence is not None and known.confidence < 75 else "Import awaiting review"
    destination = "completed" if outcome in ("skipped", "succeeded") else "failed"
    try:
        if original is not None:
            verify_input(path, original)
        archive(path, paths[destination], source)
    except (InputPending, FileNotFoundError):
        note = f"{note} The original path changed before archiving."
    except OSError:
        outcome, title = "failed", "Automation task failed"
        note = f"{note} The file could not be moved to its archive folder."
    with WRITE, Session.begin() as db:
        job = db.get(Job, job_id)
        job.processed += 1
        if outcome != "skipped":
            setattr(job, outcome, getattr(job, outcome) + 1)
        log(db, job, note, "error" if outcome == "failed" else "warning" if outcome == "review" else "info")
        if outcome in ("failed", "review"):
            db.add(Notification(company_id=job.company_id, title=title, message=f"Job #{job.id}: {note}"))


def run_job(job_id, resumed=False, stopping=lambda: False):
    start = time.monotonic()
    report_tmp = None
    try:
        with Session() as db:
            snapshot = db.get(Job, job_id)
        paths = folders(snapshot.company_id, snapshot.period)
        if snapshot.kind in ("watch", "retry"):
            for source, path in input_files(paths, snapshot.kind == "retry"):
                if stopping() or is_cancelled(job_id):
                    break
                handle_file(job_id, source, path, paths, stopping)
        with WRITE, Session.begin() as db:
            job = db.get(Job, job_id)
            if job.cancel:
                job.status = "Cancelled"
                log(db, job, "Job stopped at a safe boundary.")
            elif stopping():
                job.duration += time.monotonic() - start
                log(db, job, "Service stopped at a safe boundary. Processing will resume on restart.")
                return
            elif snapshot.kind == "watch" and job.processed == 0 and not resumed:
                job.status = "Completed"
                log(db, job, "No input files were ready.")
            else:
                counts = execute(db, job)
                db.flush()
                results = list(db.scalars(select(Result).where(Result.job_id == job.id).order_by(Result.id)))
                company = db.get(Company, job.company_id)
                report_path = paths["reports"] / f"reconciliation-{job.id}.pdf"
                raw = build_report(company, job.period, results, [], "complete", "pdf", run=job)
                with NamedTemporaryFile(dir=report_path.parent, suffix=".tmp", delete=False) as stream:
                    report_tmp = Path(stream.name)
                    stream.write(raw)
                report_tmp.replace(report_path)
                job.report = True
                job.status = "Awaiting Manual Review" if job.review else "Failed" if job.failed else "Completed"
                log(db, job, f"Reconciled {sum(counts.values())} results and generated the PDF report.")
            job.duration += time.monotonic() - start
            job.finished = now()
    except Exception as exc:
        if report_tmp:
            try:
                report_tmp.unlink(missing_ok=True)
            except OSError:
                pass
        with WRITE, Session.begin() as db:
            job = db.get(Job, job_id)
            job.duration += time.monotonic() - start
            if job.cancel:
                job.status, job.finished = "Cancelled", now()
                log(db, job, "Job stopped at a safe boundary.")
                return
            config = db.get(Settings, job.company_id)
            retry = db.get(JobRetry, job.id)
            attempts = retry.attempts if retry else 0
            if (isinstance(exc, OSError) and job.kind == "watch" and config.bot_enabled
                    and config.period == job.period and attempts < len(RETRY_DELAYS)):
                delayed = (datetime.now(timezone.utc) + timedelta(seconds=RETRY_DELAYS[attempts])).isoformat(timespec="seconds")
                if not retry:
                    retry = JobRetry(job_id=job.id)
                    db.add(retry)
                retry.attempts, retry.next_attempt = attempts + 1, delayed
                job.status = "Queued"
                log(db, job, f"Folder or report storage unavailable. Automatic retry {retry.attempts} scheduled.", "warning")
                return
            job.finished, job.status = now(), "Failed"
            log(db, job, "The job failed while reconciling or writing the report.", "error")
            db.add(Notification(company_id=job.company_id, title="Automation job failed", message=f"Review job #{job.id} and verify the report folder is writable."))


class Worker:
    def __init__(self):
        self.stop = Event()
        self.wake = Event()
        self.thread = Thread(target=self.loop, name="gst-automation", daemon=True)

    def start(self):
        with WRITE, Session.begin() as db:
            for job in db.scalars(select(Job).where(Job.status == "Running")):
                if job.cancel:
                    job.status, job.finished = "Cancelled", now()
                    log(db, job, "Pending cancellation completed during restart.", "warning")
                else:
                    job.status = "Queued"
                    log(db, job, "Interrupted job queued for recovery. Previously imported files are deduplicated.", "warning")
                    db.add(Notification(company_id=job.company_id, title="Automation recovery", message=f"Job #{job.id} will resume after restart."))
        self.thread.start()

    def loop(self):
        while not self.stop.is_set():
            job_id = None
            resumed = False
            try:
                with WRITE, Session.begin() as db:
                    stamp = now()
                    for config in db.scalars(select(Settings).where(Settings.bot_enabled.is_(True), Settings.next_run <= stamp)):
                        config.next_run = (datetime.now(timezone.utc) + timedelta(seconds=config.interval)).isoformat(timespec="seconds")
                        try:
                            paths = folders(config.company_id, config.period)
                            pending = next(input_files(paths, False), None)
                        except OSError:
                            db.add(Notification(company_id=config.company_id, title="Automation folder unavailable",
                                                message="Check that the bot's input folders are accessible."))
                            continue
                        if pending:
                            enqueue(db, config.company_id, config.period, "watch")
                    job = db.scalar(select(Job).outerjoin(JobRetry, JobRetry.job_id == Job.id).where(
                        Job.status == "Queued", or_(JobRetry.next_attempt.is_(None), JobRetry.next_attempt <= stamp)
                    ).order_by(Job.id))
                    if job:
                        resumed = job.started is not None
                        job.status, job.started = "Running", job.started or stamp
                        job_id = job.id
                        log(db, job, "Started processing.")
                if job_id:
                    run_job(job_id, resumed=resumed, stopping=self.stop.is_set)
                    continue
            except (OSError, SQLAlchemyError):
                pass
            self.wake.wait(1)
            self.wake.clear()

    def shutdown(self):
        self.stop.set()
        self.wake.set()
        self.thread.join(timeout=35)
