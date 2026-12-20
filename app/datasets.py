"""Datasets the app can answer from: the built-in sample, or a CSV the owner uploaded.

Each upload gets its own SQLite file with one table, `sales`, and a JSON description next to it. A query can only ever see the
file of the dataset it was asked about. Uploads are deleted after UPLOAD_TTL_HOURS (default 24).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app import db, rules
from app.csv_import import ROLE_TYPES, ROLES, read_csv

UPLOAD_DIR = db.ROOT / "data" / "uploads"
TTL_HOURS = float(os.getenv("UPLOAD_TTL_HOURS", "24"))
MAX_STORED = int(os.getenv("MAX_STORED_UPLOADS", "50"))
TABLE = "sales"
_ID = re.compile(r"^[A-Za-z0-9_-]{16}$")


class DatasetMissing(LookupError):
    pass


@dataclass
class Dataset:
    id: str
    name: str
    path: Path
    tables: set[str]
    meta: dict | None = None  # None for the sample

    @property
    def is_sample(self) -> bool:
        return self.meta is None

    # ---- what the model is told ----
    def schema_text(self) -> str:
        if self.is_sample:
            return db.schema_text()
        lines = [f"TABLE {TABLE} -- the owner's uploaded file '{self.name}', one row per line of the file ({self.meta['rows']:,} rows)."]
        for c in self.meta["columns"]:
            desc = {"number": "REAL", "date": "TEXT, ISO date YYYY-MM-DD", "text": "TEXT"}[c["type"]]
            if c["type"] == "date" and "H" in c.get("date_format", ""):
                desc = "TEXT, ISO datetime YYYY-MM-DD HH:MM:SS"
            extra = []
            if c.get("role"):
                extra.append(f"meaning: {ROLES[c['role']].lower()}")
            extra.append(f'original header "{c["header"]}"')
            if c["type"] == "text" and c.get("values") is not None and len(c["values"]) <= 25:
                extra.append("values: " + ", ".join(c["values"]))
            elif c.get("examples"):
                extra.append("e.g. " + ", ".join(str(e) for e in c["examples"][:3]))
            if c["type"] in ("number", "date") and "min" in c:
                extra.append(f"range {c['min']} to {c['max']}")
            lines.append(f"  {c['name']}: {desc}; " + "; ".join(extra))
        return "\n".join(lines)

    def date_column(self) -> str | None:
        if self.is_sample:
            return "order_date"
        return self.role_col("date")

    def role_col(self, role: str) -> str | None:
        return next((c["name"] for c in (self.meta or {}).get("columns", []) if c.get("role") == role), None)

    # ---- how answers are shown ----
    def label(self, col: str) -> str | None:
        if self.is_sample:
            return None
        return next((c["header"] for c in self.meta["columns"] if c["name"] == col), None)

    def money_columns(self) -> set[str]:
        if self.is_sample:
            return set()
        return {c["name"] for c in self.meta["columns"] if c.get("role") in ("revenue", "price")}

    # ---- answering without AI ----
    def rules_sql(self, question: str) -> tuple[str, str]:
        if self.is_sample:
            return rules.to_sql(question)
        from app import rules_upload

        return rules_upload.to_sql(question, self.meta)

    def guide(self) -> dict:
        if self.is_sample:
            return {
                "dataset": {"id": "sample", "name": "Sample shop data (made up)", "sample": True},
                "period": "January 2024 to December 2025",
                "measures": ["Revenue", "Orders", "Units sold", "Returns and return rate", "Average order value", "Customers"],
                "breakdowns": ["City", "Category", "Product", "Customer type (Retail or Business)", "Month, quarter or year"],
                "lists": [{"title": "Cities", "values": db.REGIONS}, {"title": "Categories", "values": list(db.CATALOG)}],
                "examples": rules.EXAMPLES,
            }
        m = self.meta
        cols = m["columns"]
        by_role = {c["role"]: c for c in cols if c.get("role")}
        measures = [c["header"] for c in cols if c["type"] == "number" and c.get("role") not in ("order_id", "price")]
        measures.append("Number of orders" if "order_id" in by_role else "Number of rows")
        if "customer" in by_role:
            measures.append("Number of customers")
        breakdowns = [c["header"] for c in cols if c["type"] == "text" and c.get("role") != "order_id" and (c.get("distinct_count") or 0) > 1]
        if "date" in by_role:
            breakdowns.append("Month, quarter or year")
        lists = [{"title": c["header"], "values": c["values"][:12]} for c in cols
                 if c.get("role") in ("location", "category") and c.get("values")]
        period = None
        if "date" in by_role and "min" in by_role["date"]:
            period = f"{_nice_date(by_role['date']['min'])} to {_nice_date(by_role['date']['max'])}"
        return {
            "dataset": {"id": self.id, "name": self.name, "sample": False, "rows": m["rows"], "expires": m["expires"]},
            "period": period,
            "measures": measures[:8],
            "breakdowns": breakdowns[:8],
            "lists": lists,
            "examples": _examples(by_role),
        }


def _nice_date(iso: str) -> str:
    try:
        return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%d %b %Y").lstrip("0")
    except ValueError:
        return iso


def _examples(by_role: dict) -> list[str]:
    rev = by_role.get("revenue") or by_role.get("quantity")
    m = rev["header"].lower() if rev else "orders"
    out = []
    if "location" in by_role:
        out.append(f"Which {by_role['location']['header'].lower()} had the highest {m}?")
    if "date" in by_role:
        out.append(f"Show the monthly {m} trend")
    if "product" in by_role:
        out.append(f"Top 5 {by_role['product']['header'].lower()}s by {m}")
    if "category" in by_role:
        out.append(f"{m.capitalize()} by {by_role['category']['header'].lower()}")
    if "customer" in by_role:
        out.append(f"Top 5 {by_role['customer']['header'].lower()}s by {m}")
    if not out:
        out.append("How many rows are there?")
    return out[:6]


SAMPLE = Dataset("sample", "Sample shop data", db.DB_PATH, db.TABLES)


# ---- storage ----
def _paths(ds_id: str) -> tuple[Path, Path]:
    if not _ID.match(ds_id or ""):
        raise DatasetMissing("Unknown dataset.")
    return UPLOAD_DIR / f"{ds_id}.db", UPLOAD_DIR / f"{ds_id}.json"


def cleanup(now: float | None = None) -> None:
    """Delete expired uploads, and the oldest ones beyond MAX_STORED."""
    if not UPLOAD_DIR.exists():
        return
    now = now or time.time()
    metas = sorted(UPLOAD_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime)
    for i, meta in enumerate(metas):
        expired = now - meta.stat().st_mtime > TTL_HOURS * 3600
        if expired or len(metas) - i > MAX_STORED:
            _delete_files(meta.stem)
    for orphan in UPLOAD_DIR.glob("*.db"):
        if not orphan.with_suffix(".json").exists() and now - orphan.stat().st_mtime > 600:
            orphan.unlink(missing_ok=True)


def _delete_files(ds_id: str) -> None:
    for p in (UPLOAD_DIR / f"{ds_id}.db", UPLOAD_DIR / f"{ds_id}.json"):
        p.unlink(missing_ok=True)


def create(raw: bytes, filename: str) -> Dataset:
    columns, rows, notes = read_csv(raw)
    cleanup()
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    ds_id = secrets.token_urlsafe(12)
    db_path, meta_path = _paths(ds_id)

    con = sqlite3.connect(db_path)
    try:
        defs = ", ".join(f'"{c["name"]}" {"REAL" if c["type"] == "number" else "TEXT"}' for c in columns)
        con.execute(f"CREATE TABLE {TABLE} ({defs})")
        marks = ", ".join("?" for _ in columns)
        con.executemany(f"INSERT INTO {TABLE} VALUES ({marks})", rows)
        date_col = next((c["name"] for c in columns if c.get("role") == "date"), None)
        if date_col:
            con.execute(f'CREATE INDEX idx_date ON {TABLE}("{date_col}")')
        con.commit()
    finally:
        con.close()

    name = re.sub(r"[^\w .()-]+", "_", Path(filename or "upload.csv").name)[:80] or "upload.csv"
    meta = {
        "id": ds_id, "name": name, "rows": len(rows), "columns": columns, "notes": notes,
        "created": datetime.now().isoformat(timespec="seconds"),
        "expires": datetime.fromtimestamp(time.time() + TTL_HOURS * 3600).isoformat(timespec="minutes"),
        "confirmed": False,
    }
    meta_path.write_text(json.dumps(meta, default=str), encoding="utf-8")
    return Dataset(ds_id, name, db_path, {TABLE}, meta)


def get(ds_id: str | None) -> Dataset:
    if not ds_id or ds_id == "sample":
        return SAMPLE
    db_path, meta_path = _paths(ds_id)
    if not meta_path.exists() or not db_path.exists():
        raise DatasetMissing("This upload has expired or was deleted. Upload the file again, or use the sample data.")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    return Dataset(ds_id, meta["name"], db_path, {TABLE}, meta)


def set_roles(ds_id: str, roles: dict[str, str | None]) -> Dataset:
    """Save the owner's choices of what each column means. One column per role; the role must fit the column type."""
    ds = get(ds_id)
    if ds.is_sample:
        raise DatasetMissing("The sample data can't be changed.")
    cols = {c["name"]: c for c in ds.meta["columns"]}
    seen: dict[str, str] = {}
    for name, role in roles.items():
        if name not in cols:
            raise ValueError(f"Unknown column {name!r}.")
        if role in (None, "", "none"):
            continue
        if role not in ROLES:
            raise ValueError(f"Unknown meaning {role!r}.")
        col = cols[name]
        if col["type"] not in ROLE_TYPES[role]:
            kind = {"date": "dates", "number": "numbers", "text": "text"}
            raise ValueError(f"“{col['header']}” holds {kind[col['type']]}, so it can't be the {ROLES[role].lower()}.")
        if role in seen:
            raise ValueError(f"Only one column can be the {ROLES[role].lower()} (you picked “{cols[seen[role]]['header']}” and “{col['header']}”).")
        seen[role] = name
    for name, col in cols.items():
        r = roles.get(name, col.get("role"))
        col["role"] = None if r in (None, "", "none") else r
    ds.meta["confirmed"] = True
    _, meta_path = _paths(ds_id)
    meta_path.write_text(json.dumps(ds.meta, default=str), encoding="utf-8")
    return ds


def preview(ds: Dataset, n: int = 5) -> list[list]:
    con = sqlite3.connect(f"file:{ds.path.as_posix()}?mode=ro", uri=True)
    try:
        return [list(r) for r in con.execute(f"SELECT * FROM {TABLE} LIMIT {int(n)}")]
    finally:
        con.close()


def delete(ds_id: str) -> None:
    _paths(ds_id)  # validates the id
    _delete_files(ds_id)
