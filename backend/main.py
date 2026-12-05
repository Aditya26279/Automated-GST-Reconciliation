import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from . import auth, operations, workspace
from .automation import Worker
from .db import Base, engine
from .extract import LIMIT, ParseError


@asynccontextmanager
async def lifespan(app):
    Base.metadata.create_all(engine)
    app.state.worker = Worker()
    app.state.worker.start()
    try:
        yield
    finally:
        app.state.worker.shutdown()
        engine.dispose()


app = FastAPI(title="GST Recon", version="1.0.0", lifespan=lifespan)


def body_limit(path):
    if path.startswith("/api/uploads/"):
        return 10 * LIMIT + 1024 * 1024
    if path.startswith("/api/auth/"):
        return 16 * 1024
    return 30 * 1024 * 1024


class BoundedBody:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        total = 0
        limit = body_limit(scope["path"])

        async def bounded_receive():
            nonlocal total
            event = await receive()
            total += len(event.get("body", b""))
            if total > limit:
                raise HTTPException(413, "The request exceeds the upload limit.")
            return event

        await self.app(scope, bounded_receive, send)


app.add_middleware(BoundedBody)


@app.middleware("http")
async def common_headers(request: Request, call_next):
    length = request.headers.get("content-length", "0").lstrip("0") or "0"
    limit = str(body_limit(request.url.path))
    if length.isascii() and length.isdecimal() and (len(length), length) > (len(limit), limit):
        response = JSONResponse({"detail": "The request exceeds the upload limit."}, status_code=413)
    else:
        response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    elif request.url.path not in {"/docs", "/redoc"}:
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'"
    return response


@app.exception_handler(ParseError)
def invalid_input(_request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.exception_handler(RequestValidationError)
def invalid_request(_request, exc):
    errors = [{"loc": issue["loc"], "msg": issue["msg"], "type": issue["type"]} for issue in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422)


@app.exception_handler(SQLAlchemyError)
def database_error(_request, _exc):
    return JSONResponse({"detail": "The database could not complete this operation."}, status_code=503)


app.include_router(auth.router)
app.include_router(workspace.router)
app.include_router(operations.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "worker": app.state.worker.thread.is_alive()}


dist = Path(os.getenv("GST_FRONTEND_DIR", Path(__file__).resolve().parents[1] / "frontend" / "dist"))
if (dist / "index.html").is_file():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="frontend-assets")

    @app.get("/", include_in_schema=False)
    def frontend():
        return FileResponse(dist / "index.html")
