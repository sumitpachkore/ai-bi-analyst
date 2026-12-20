"""Web API and static UI. Run: uvicorn app.main:app --reload"""

from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import datasets, llm
from app.csv_import import MAX_BYTES, ROLES, ImportProblem
from app.db import DB_PATH, build
from app.pipeline import AskError, ask, run_sql

STATIC = Path(__file__).resolve().parent.parent / "static"
AI_PER_MINUTE = int(os.getenv("AI_REQUESTS_PER_MINUTE", "10"))

@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not DB_PATH.exists():
        build()
    datasets.cleanup()
    yield


app = FastAPI(title="AI Business Intelligence Analyst", docs_url="/api/docs", redoc_url=None, lifespan=lifespan)
_hits: dict[str, deque] = defaultdict(deque)


def _limited(ip: str) -> bool:
    """Simple per-address limit on model calls, so a public demo can't run up the API bill."""
    now = time.monotonic()
    q = _hits[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= AI_PER_MINUTE:
        return True
    q.append(now)
    return False


DATASET_ID = r"^(sample|[A-Za-z0-9_-]{16})$"


class AskIn(BaseModel):
    question: str = Field(max_length=300)
    mode: str = Field(default="auto", pattern="^(auto|rules)$")
    dataset: str = Field(default="sample", pattern=DATASET_ID)


class SqlIn(BaseModel):
    sql: str = Field(max_length=4000)
    dataset: str = Field(default="sample", pattern=DATASET_ID)


class RolesIn(BaseModel):
    roles: dict[str, str | None]


def _dataset(ds_id: str) -> datasets.Dataset:
    try:
        return datasets.get(ds_id)
    except datasets.DatasetMissing as e:
        raise HTTPException(404, str(e)) from None


def _describe(ds: datasets.Dataset) -> dict:
    """What the column-check screen needs: headers, detected types, meanings, problems and a preview."""
    m = ds.meta
    cols = [
        {k: c.get(k) for k in ("name", "header", "type", "role", "examples", "empty", "unreadable", "date_format_words", "distinct_count")}
        for c in m["columns"]
    ]
    return {
        "id": ds.id, "name": ds.name, "rows": m["rows"], "expires": m["expires"], "confirmed": m.get("confirmed", False),
        "notes": m.get("notes", []), "columns": cols, "roles": ROLES, "preview": datasets.preview(ds),
    }


@app.middleware("http")
async def no_stale_pages(request: Request, call_next):
    # The page and its script are small: always revalidate so an update is never hidden by the browser cache.
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/api/status")
def status() -> dict:
    return {"ai": llm.provider() is not None, "provider": llm.provider()}


@app.get("/api/guide")
def guide(dataset: str = "sample") -> dict:
    """What a business user can ask about, in plain words. Table and column names stay on the server."""
    return _dataset(dataset).guide()


@app.post("/api/datasets")
async def upload(file: UploadFile = File(...)) -> dict:
    raw = await file.read(MAX_BYTES + 1)
    try:
        ds = datasets.create(raw, file.filename or "upload.csv")
    except ImportProblem as e:
        raise HTTPException(400, str(e)) from None
    return _describe(ds)


@app.get("/api/datasets/{ds_id}")
def dataset_info(ds_id: str) -> dict:
    ds = _dataset(ds_id)
    if ds.is_sample:
        raise HTTPException(404, "Unknown dataset.")
    return _describe(ds)


@app.put("/api/datasets/{ds_id}/roles")
def dataset_roles(ds_id: str, body: RolesIn) -> dict:
    try:
        ds = datasets.set_roles(ds_id, body.roles)
    except datasets.DatasetMissing as e:
        raise HTTPException(404, str(e)) from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return _describe(ds)


@app.delete("/api/datasets/{ds_id}")
def dataset_delete(ds_id: str) -> dict:
    try:
        datasets.delete(ds_id)
    except datasets.DatasetMissing as e:
        raise HTTPException(404, str(e)) from None
    return {"deleted": True}


@app.post("/api/ask")
def api_ask(body: AskIn, request: Request) -> dict:
    mode = body.mode
    if mode == "auto" and llm.provider() and _limited(request.client.host if request.client else "?"):
        mode = "rules"  # over the limit: still answer, without the model
    try:
        return ask(body.question, mode, dataset=_dataset(body.dataset)).to_dict()
    except AskError as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/sql")
def api_sql(body: SqlIn) -> dict:
    try:
        return run_sql(body.sql, _dataset(body.dataset)).to_dict()
    except AskError as e:
        raise HTTPException(400, str(e)) from None


@app.get("/example.csv")
def example_csv() -> FileResponse:
    """A made-up, deliberately messy sales export for trying the upload."""
    path = STATIC.parent / "samples" / "store_sales_example.csv"
    return FileResponse(path, media_type="text/csv", filename="store_sales_example.csv")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
