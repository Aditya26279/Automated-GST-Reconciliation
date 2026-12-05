import hashlib
import hmac
import os
import re
import secrets
import time
from collections import OrderedDict
from threading import BoundedSemaphore, Lock
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from .automation import WRITE, enqueue
from .db import DATA, Audit, Company, Login, Session, Settings, User
from .demo import DEMO_GSTIN, DEMO_PERIOD, seed
from .extract import GSTIN

router = APIRouter(prefix="/api/auth")
bearer = HTTPBearer(auto_error=False)
TTL = 8 * 3600
PASSWORD_WORK = BoundedSemaphore(4)
RATE_WINDOW = 60
RATE_CLIENTS = 4096
RATE_LIMITS = {"login": 20, "register": 20, "demo": 5}
attempts = {action: OrderedDict() for action in RATE_LIMITS}
attempts_lock = Lock()


def signing_key():
    value = os.getenv("GST_JWT_SECRET")
    if value:
        if len(value) < 32:
            raise RuntimeError("GST_JWT_SECRET must be at least 32 characters.")
        return value
    path = DATA / ".signing-key"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as file:
            file.write(secrets.token_hex(48))
    except FileExistsError:
        pass
    key = path.read_text().strip()
    if len(key) < 32:
        raise RuntimeError("The stored signing key is invalid. Restore it or configure GST_JWT_SECRET.")
    return key


SECRET = signing_key()


def password_hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    if not PASSWORD_WORK.acquire(blocking=False):
        raise HTTPException(503, "Authentication is busy. Try again shortly.", headers={"Retry-After": "2"})
    try:
        digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=32768, r=8, p=1, maxmem=64 * 1024 * 1024)
    finally:
        PASSWORD_WORK.release()
    return f"{salt.hex()}:{digest.hex()}"


FAKE_HASH = password_hash(secrets.token_hex(20))


def verify_password(password, stored):
    return hmac.compare_digest(password_hash(password, bytes.fromhex(stored.split(":")[0])), stored)


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=1, max_length=128)


class Registration(Credentials):
    name: str = Field(min_length=1, max_length=100)
    company: str = Field(min_length=1, max_length=160)
    gstin: str = Field(min_length=15, max_length=15)


class Profile(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    current_password: str = Field(default="", max_length=128)
    new_password: str = Field(default="", max_length=128)


class Member(Credentials):
    name: str = Field(min_length=1, max_length=100)


def safe_name(value):
    value = value.strip()
    if not value or any(ord(char) < 32 for char in value):
        raise HTTPException(422, "Enter a valid name.")
    return value


def new_email(value):
    value = value.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
        raise HTTPException(422, "Enter a valid email address.")
    return value


def new_hash(password):
    if len(password) < 10:
        raise HTTPException(422, "Use at least 10 characters for your password.")
    return password_hash(password)


def limit_anonymous_request(request, action):
    client = request.client.host if request.client else "unknown"
    with attempts_lock:
        now = time.monotonic()
        bucket = attempts[action]
        while bucket:
            oldest, (start, _) = next(iter(bucket.items()))
            if now - start < RATE_WINDOW:
                break
            del bucket[oldest]
        start, count = bucket.get(client, (now, 0))
        if count >= RATE_LIMITS[action] or (count == 0 and len(bucket) >= RATE_CLIENTS):
            raise HTTPException(429, "Too many requests. Try again shortly.", headers={"Retry-After": str(RATE_WINDOW)})
        bucket[client] = (start, count + 1)


def identity(user, company):
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role,
            "company": company.name, "gstin": company.gstin}


def issue(db, user):
    stamp = int(time.time())
    db.execute(delete(Login).where(Login.expires <= stamp))
    session = Login(id=secrets.token_urlsafe(32), user_id=user.id, expires=stamp + TTL)
    db.add(session)
    token = jwt.encode({"sub": str(user.id), "jti": session.id, "iat": stamp, "exp": session.expires,
                        "iss": "gst-recon", "aud": "gst-recon-ui"}, SECRET, algorithm="HS256")
    return {"token": token, "user": identity(user, db.get(Company, user.company_id))}


def authenticated(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    error = HTTPException(401, "Sign in to continue.", headers={"WWW-Authenticate": "Bearer"})
    if not credentials:
        raise error
    try:
        claims = jwt.decode(credentials.credentials, SECRET, algorithms=["HS256"], issuer="gst-recon",
                            audience="gst-recon-ui", options={"require": ["exp", "iat", "sub", "jti"]})
        uid = int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise error from None
    with Session() as db:
        session = db.get(Login, claims["jti"])
        user = db.get(User, uid)
        if not session or not user or session.user_id != uid or session.expires <= int(time.time()):
            raise error
    return user, claims["jti"]


def current(auth: Annotated[tuple, Depends(authenticated)]):
    return auth[0]


Current = Annotated[User, Depends(current)]


def administrator(user: Current):
    if user.role != "admin":
        raise HTTPException(403, "An administrator must perform this action.")
    return user


Admin = Annotated[User, Depends(administrator)]


def audit(db, user, action, **detail):
    db.add(Audit(company_id=user.company_id, user_id=user.id, action=action, detail=detail))


def create_workspace(db, name, email, hashed, company_name, gstin, period=None):
    company = Company(name=company_name, gstin=gstin)
    db.add(company)
    db.flush()
    preferences = Settings(company_id=company.id)
    if period:
        preferences.period = period
    db.add(preferences)
    user = User(company_id=company.id, role="admin", email=email, name=name, password=hashed)
    db.add(user)
    db.flush()
    audit(db, user, "Created workspace")
    return user, company


@router.post("/register", status_code=201)
def register(data: Registration, request: Request):
    limit_anonymous_request(request, "register")
    email = new_email(data.email)
    name, company_name = safe_name(data.name), safe_name(data.company)
    gstin = data.gstin.upper()
    if not GSTIN.fullmatch(gstin):
        raise HTTPException(422, "Enter a GSTIN-format identifier.")
    hashed = new_hash(data.password)
    with WRITE, Session.begin() as db:
        if db.scalar(select(User.id).where(User.email == email)):
            raise HTTPException(409, "This email address is already registered.")
        user, _ = create_workspace(db, name, email, hashed, company_name, gstin)
        return issue(db, user)


@router.post("/demo", status_code=201)
def demo_session(request: Request):
    limit_anonymous_request(request, "demo")
    email = f"demo+{secrets.token_hex(16)}@example.test"
    hashed = password_hash(secrets.token_urlsafe(32))
    with WRITE, Session.begin() as db:
        user, company = create_workspace(db, "Demo Administrator", email, hashed, "Demo workspace", DEMO_GSTIN, DEMO_PERIOD)
        count = seed(db, company, DEMO_PERIOD)
        job, _ = enqueue(db, company.id, DEMO_PERIOD, "reconcile")
        audit(db, user, "Loaded demonstration data", period=DEMO_PERIOD, records=count, job_id=job.id)
        response = {**issue(db, user), "period": DEMO_PERIOD, "saved": count, "job_id": job.id}
    request.app.state.worker.wake.set()
    return response


@router.post("/login")
def login(data: Credentials, request: Request):
    limit_anonymous_request(request, "login")
    with Session() as db:
        user = db.scalar(select(User).where(User.email == data.email.strip().lower()))
        stored = user.password if user else FAKE_HASH
    if not verify_password(data.password, stored) or not user:
        raise HTTPException(401, "Email or password is incorrect.")
    with WRITE, Session.begin() as db:
        latest = db.get(User, user.id)
        if not latest or latest.password != stored:
            raise HTTPException(401, "Email or password is incorrect.")
        return issue(db, latest)


@router.post("/logout")
def logout(auth: Annotated[tuple, Depends(authenticated)]):
    with WRITE, Session.begin() as db:
        db.execute(delete(Login).where(Login.id == auth[1]))
    return {"ok": True}


@router.get("/me")
def me(user: Current):
    with Session() as db:
        return identity(user, db.get(Company, user.company_id))


@router.patch("/me")
def profile(data: Profile, auth: Annotated[tuple, Depends(authenticated)]):
    user, session = auth
    name = safe_name(data.name)
    hashed = None
    if data.new_password:
        if not verify_password(data.current_password, user.password):
            raise HTTPException(422, "The current password is incorrect.")
        hashed = new_hash(data.new_password)
    with WRITE, Session.begin() as db:
        record = db.get(User, user.id)
        active = db.get(Login, session)
        if not record or not active or active.expires <= int(time.time()):
            raise HTTPException(401, "Sign in to continue.", headers={"WWW-Authenticate": "Bearer"})
        if hashed:
            if record.password != user.password:
                raise HTTPException(409, "The password changed. Enter your current password and try again.")
            record.password = hashed
            db.execute(delete(Login).where(Login.user_id == user.id, Login.id != session))
        record.name = name
        audit(db, user, "Updated profile", password_changed=bool(data.new_password))
        return identity(record, db.get(Company, user.company_id))


@router.get("/members")
def members(user: Admin):
    with Session() as db:
        company = db.get(Company, user.company_id)
        return [identity(member, company) for member in db.scalars(select(User).where(User.company_id == user.company_id))]


@router.post("/members", status_code=201)
def add_member(data: Member, user: Admin):
    email, name, hashed = new_email(data.email), safe_name(data.name), new_hash(data.password)
    with WRITE, Session.begin() as db:
        if db.scalar(select(User.id).where(User.email == email)):
            raise HTTPException(409, "This email address is already registered.")
        member = User(company_id=user.company_id, name=name, role="accountant", email=email, password=hashed)
        db.add(member)
        db.flush()
        audit(db, user, "Added accountant", member_id=member.id)
        return identity(member, db.get(Company, user.company_id))
