import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import ForeignKey, Index, UniqueConstraint, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.types import JSON


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def current_period():
    return datetime.now().strftime("%Y-%m")


DATA = Path(os.getenv("GST_DATA_DIR", "data")).resolve()
DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
engine = create_engine(f"sqlite:///{DATA / 'gst.sqlite3'}", connect_args={"timeout": 30})


@event.listens_for(engine, "connect")
def sqlite_config(connection, _):
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")


Session = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    gstin: Mapped[str]
    created: Mapped[str] = mapped_column(default=now)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str]
    email: Mapped[str] = mapped_column(unique=True)
    password: Mapped[str]
    role: Mapped[str]
    created: Mapped[str] = mapped_column(default=now)


class Login(Base):
    __tablename__ = "login_sessions"
    id: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    expires: Mapped[int] = mapped_column(index=True)


class TenantRow:
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    created: Mapped[str] = mapped_column(default=now)


class Settings(Base):
    __tablename__ = "application_settings"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    tolerance: Mapped[str] = mapped_column(default="1.00")
    manual_seconds: Mapped[int] = mapped_column(default=120)
    bot_enabled: Mapped[bool] = mapped_column(default=False)
    interval: Mapped[int] = mapped_column(default=60)
    next_run: Mapped[str | None]
    period: Mapped[str] = mapped_column(default=current_period)
    ocr_correct: Mapped[int | None]
    ocr_total: Mapped[int | None]
    ocr_duration: Mapped[float | None]


class Supplier(TenantRow, Base):
    __tablename__ = "suppliers"
    __table_args__ = (UniqueConstraint("company_id", "gstin"),)
    gstin: Mapped[str]
    name: Mapped[str]
    email: Mapped[str] = mapped_column(default="")
    phone: Mapped[str] = mapped_column(default="")


class Upload(TenantRow, Base):
    __tablename__ = "uploaded_files"
    __table_args__ = (UniqueConstraint("company_id", "source", "period", "digest"),)
    source: Mapped[str]
    period: Mapped[str]
    digest: Mapped[str]
    filename: Mapped[str]
    rows: Mapped[list] = mapped_column(JSON, default=list)
    state: Mapped[str]
    method: Mapped[str] = mapped_column(default="")
    confidence: Mapped[int | None]


class Document:
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("uploaded_files.id"))
    period: Mapped[str]
    recipient_gstin: Mapped[str]
    supplier_gstin: Mapped[str]
    invoice_key: Mapped[str]
    values: Mapped[dict] = mapped_column(JSON)
    demo: Mapped[bool] = mapped_column(default=False)
    expected: Mapped[str | None]


class Purchase(Document, TenantRow, Base):
    __tablename__ = "purchase_invoices"
    __table_args__ = (Index("ix_purchase_scope", "company_id", "period", "recipient_gstin", "supplier_gstin", "invoice_key"),)


class ReturnRecord(Document, TenantRow, Base):
    __tablename__ = "gstr2b_records"
    __table_args__ = (Index("ix_return_scope", "company_id", "period", "recipient_gstin", "supplier_gstin", "invoice_key"),)


class Job(TenantRow, Base):
    __tablename__ = "automation_jobs"
    period: Mapped[str]
    kind: Mapped[str]
    status: Mapped[str] = mapped_column(default="Queued", index=True)
    started: Mapped[str | None]
    finished: Mapped[str | None]
    duration: Mapped[float] = mapped_column(default=0)
    processed: Mapped[int] = mapped_column(default=0)
    succeeded: Mapped[int] = mapped_column(default=0)
    failed: Mapped[int] = mapped_column(default=0)
    review: Mapped[int] = mapped_column(default=0)
    cancel: Mapped[bool] = mapped_column(default=False)
    report: Mapped[bool] = mapped_column(default=False)
    invoices: Mapped[int] = mapped_column(default=0)
    audited_correct: Mapped[int] = mapped_column(default=0)
    audited_total: Mapped[int] = mapped_column(default=0)


class JobRetry(Base):
    __tablename__ = "automation_job_retries"
    job_id: Mapped[int] = mapped_column(ForeignKey("automation_jobs.id"), primary_key=True)
    attempts: Mapped[int]
    next_attempt: Mapped[str]


class Result(TenantRow, Base):
    __tablename__ = "reconciliation_results"
    __table_args__ = (
        UniqueConstraint("job_id", "purchase_id"),
        UniqueConstraint("job_id", "return_id"),
    )
    job_id: Mapped[int] = mapped_column(ForeignKey("automation_jobs.id"), index=True)
    purchase_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_invoices.id", ondelete="SET NULL"))
    return_id: Mapped[int | None] = mapped_column(ForeignKey("gstr2b_records.id", ondelete="SET NULL"))
    detail: Mapped[dict] = mapped_column(JSON)
    decision: Mapped[str | None]


class RunPolicy(Base):
    __tablename__ = "reconciliation_run_policy"
    job_id: Mapped[int] = mapped_column(ForeignKey("automation_jobs.id"), primary_key=True)
    tolerance: Mapped[str]
    manual_seconds: Mapped[int]


class ExecutionLog(TenantRow, Base):
    __tablename__ = "automation_logs"
    job_id: Mapped[int] = mapped_column(ForeignKey("automation_jobs.id"), index=True)
    message: Mapped[str]
    level: Mapped[str] = mapped_column(default="info")


class Notification(TenantRow, Base):
    __tablename__ = "notifications"
    title: Mapped[str]
    message: Mapped[str]
    read: Mapped[bool] = mapped_column(default=False)


class Audit(TenantRow, Base):
    __tablename__ = "audit_logs"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str]
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
