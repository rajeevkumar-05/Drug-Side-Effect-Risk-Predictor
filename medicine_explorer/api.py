"""Read-only API. Account databases and private history are never exposed."""
from contextlib import asynccontextmanager
from functools import lru_cache
import logging
import time
import uuid
from fastapi import FastAPI, HTTPException, Query, Request
from . import __version__
from .catalog import Catalog
from .config import Settings

log = logging.getLogger("medicine_explorer.api")


@lru_cache(maxsize=1)
def get_catalog():
    service = Catalog(Settings.from_env())
    service.ensure_ready()
    return service


@asynccontextmanager
async def lifespan(app):
    get_catalog()
    yield


app = FastAPI(title="Medicine Explorer API", version=__version__, lifespan=lifespan,
              description="Educational catalogue lookup. Not personal medical advice. Public read-only records; no account endpoints.")


@app.middleware("http")
async def request_metrics(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = uuid.uuid4().hex
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Server-Timing"] = f"app;dur={(time.perf_counter() - started) * 1000:.2f}"
    log.info("%s %s %s %.1fms", request.method, request.url.path, response.status_code,
             (time.perf_counter() - started) * 1000)
    return response


@app.get("/health")
def health():
    metadata = get_catalog().metadata()
    return {"status": "ok", "version": __version__, "records": metadata["records"], "catalogue_version": metadata["sha256"][:12]}


@app.get("/v1/catalogue")
def catalogue():
    return get_catalog().metadata()


@app.get("/v1/medicines")
def search(q: str = Query("", max_length=200), manufacturer: str = Query("", max_length=200),
           limit: int = Query(12, ge=1, le=100), offset: int = Query(0, ge=0, le=1_000_000)):
    return get_catalog().search(q, manufacturer, limit, offset)


@app.get("/v1/medicines/{medicine_id}")
def medicine(medicine_id: str):
    result = get_catalog().get(medicine_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Medicine record not found.")
    return result
