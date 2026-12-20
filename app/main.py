"""Web API and static UI. Run: uvicorn app.main:app --reload"""

from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import llm
from app.db import CATALOG, DB_PATH, REGIONS, build
from app.pipeline import AskError, ask, run_sql
from app.rules import EXAMPLES

STATIC = Path(__file__).resolve().parent.parent / "static"
AI_PER_MINUTE = int(os.getenv("AI_REQUESTS_PER_MINUTE", "10"))

@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not DB_PATH.exists():
        build()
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


class AskIn(BaseModel):
    question: str = Field(max_length=300)
    mode: str = Field(default="auto", pattern="^(auto|rules)$")


class SqlIn(BaseModel):
    sql: str = Field(max_length=4000)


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
def guide() -> dict:
    """What a business user can ask about, in plain words. Table and column names stay on the server."""
    return {
        "period": "January 2024 to December 2025",
        "measures": ["Revenue", "Orders", "Units sold", "Returns and return rate", "Average order value", "Customers"],
        "breakdowns": ["City", "Category", "Product", "Customer type (Retail or Business)", "Month, quarter or year"],
        "cities": REGIONS,
        "categories": list(CATALOG),
        "examples": EXAMPLES,
    }


@app.post("/api/ask")
def api_ask(body: AskIn, request: Request) -> dict:
    mode = body.mode
    if mode == "auto" and llm.provider() and _limited(request.client.host if request.client else "?"):
        mode = "rules"  # over the limit: still answer, without the model
    try:
        return ask(body.question, mode).to_dict()
    except AskError as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/sql")
def api_sql(body: SqlIn) -> dict:
    try:
        return run_sql(body.sql).to_dict()
    except AskError as e:
        raise HTTPException(400, str(e)) from None


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
