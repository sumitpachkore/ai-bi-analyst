"""Reads a sales CSV the way people actually export them: ₹ signs and Indian commas in amounts, day-first dates, blank rows,
odd headers. Detects each column's type and guesses what it is (date, revenue, product, city…) for the owner to confirm.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from datetime import datetime

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 200_000
MAX_COLUMNS = 50

# Tried in order. Day-first comes before month-first because most files here are Indian; a file that only fits
# month-first (a "13" in the second place) still falls through to it.
DATE_FORMATS = [
    "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d",
    "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d-%m-%Y %H:%M",
    "%d/%m/%y", "%d-%m-%y",
    "%d-%b-%Y", "%d %b %Y", "%d-%b-%y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y",
    "%m/%d/%Y", "%m-%d-%Y", "%m/%d/%y", "%m/%d/%Y %H:%M",
]
DATE_FORMAT_WORDS = {
    "%d/%m": "day/month/year", "%d-%m": "day-month-year", "%d.%m": "day.month.year",
    "%m/%d": "month/day/year", "%m-%d": "month-day-year", "%Y": "year-month-day", "%d-%b": "day-month name-year",
    "%d %b": "day month name year", "%d %B": "day month name year", "%b %d": "month name day, year", "%B %d": "month name day, year",
}

ROLES = {
    "date": "Date",
    "revenue": "Revenue / sale amount",
    "quantity": "Quantity / units",
    "price": "Unit price",
    "order_id": "Order / invoice number",
    "product": "Product",
    "category": "Category",
    "location": "City / store / region",
    "customer": "Customer",
}
ROLE_TYPES = {"date": {"date"}, "revenue": {"number"}, "quantity": {"number"}, "price": {"number"},
              "order_id": {"text", "number"}, "product": {"text"}, "category": {"text"}, "location": {"text"}, "customer": {"text"}}
# Header words that suggest a role, strongest first. Matching is on whole words of the cleaned header.
ROLE_HINTS = [
    ("order_id", r"\b(order|invoice|inv|bill|receipt|txn|transaction)\b.*\b(id|no|num|number)\b|^(order|invoice|bill|receipt)( id| no)?$"),
    ("date", r"\b(date|day|dt|time|timestamp|created|ordered)\b"),
    ("price", r"\b(unit price|price|rate|mrp)\b"),
    ("revenue", r"\b(revenue|sales|sale|amount|amt|total|net|gross|value|turnover|billing)\b"),
    ("quantity", r"\b(qty|quantity|units|unit|pcs|pieces|count|volume)\b"),
    ("product", r"\b(product|item|sku|article|description|model)\b"),
    ("category", r"\b(category|cat|type|group|department|dept|segment|class|brand)\b"),
    ("location", r"\b(city|region|state|store|branch|location|outlet|zone|area|shop|territory|warehouse)\b"),
    ("customer", r"\b(customer|client|buyer|party|account)\b"),
]

_NUM_CLEAN = re.compile(r"(₹|rs\.?|inr|\$|€|£|,|\s)", re.I)
_SQL_WORDS = {"select", "from", "where", "group", "order", "by", "limit", "table", "index", "join", "union", "case", "when", "end", "and", "or", "not", "null", "values", "date", "time"}


class ImportProblem(ValueError):
    """Shown to the owner as-is."""


def parse_number(s: str) -> float | None:
    s = s.strip()
    if not s or s in {"-", "—", "NA", "N/A", "na", "n/a", "null", "NULL", "None"}:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = _NUM_CLEAN.sub("", s.strip("()")).rstrip("%")
    if s.endswith("-"):  # some accounting exports write 500- for -500
        neg, s = True, s[:-1]
    try:
        v = float(s)
    except ValueError:
        raise ValueError from None
    return -v if neg else v


def _try_date(value: str, fmt: str) -> datetime | None:
    try:
        return datetime.strptime(value.strip(), fmt)
    except ValueError:
        return None


def detect_date_format(values: list[str]) -> str | None:
    """The first format that reads at least 95% of the non-empty values."""
    sample = [v for v in values if v.strip()][:2000]
    if not sample or not any(ch.isdigit() for ch in sample[0]):
        return None
    head = sample[:50]
    for fmt in DATE_FORMATS:
        # Check a small sample first: most columns fail every format quickly.
        if sum(1 for v in head if _try_date(v, fmt)) < 0.95 * len(head):
            continue
        if sum(1 for v in sample if _try_date(v, fmt)) >= 0.95 * len(sample):
            return fmt
    return None


def sql_name(header: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", header.lower()).strip("_")[:40] or "column"
    if base[0].isdigit() or base in _SQL_WORDS:
        base = "c_" + base
    name, n = base, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    taken.add(name)
    return name


def guess_roles(columns: list[dict]) -> None:
    used: set[str] = set()
    for role, pattern in ROLE_HINTS:
        for col in columns:
            if col.get("role") or role in used or col["type"] not in ROLE_TYPES[role]:
                continue
            words = re.sub(r"[^a-z0-9]+", " ", col["header"].lower()).strip()
            if re.search(pattern, words):
                col["role"] = role
                used.add(role)
                break
    # A file with exactly one date column: that is the date, whatever it is called.
    dates = [c for c in columns if c["type"] == "date"]
    if "date" not in used and len(dates) == 1:
        dates[0]["role"] = "date"


def decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16"):
        try:
            text = raw.decode(enc)
            if enc == "utf-16" and not raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1252", errors="replace")  # Excel on Windows


def read_csv(raw: bytes) -> tuple[list[dict], list[list], list[str]]:
    """Returns (columns, typed rows, notes). Raises ImportProblem with a plain message."""
    if not raw.strip():
        raise ImportProblem("The file is empty.")
    if len(raw) > MAX_BYTES:
        raise ImportProblem(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    if raw[:4] == b"PK\x03\x04":
        raise ImportProblem("This looks like an Excel file. In Excel use File › Save As › CSV, then upload that.")
    text = decode(raw)
    try:
        dialect = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)

    header: list[str] | None = None
    body: list[list[str]] = []
    for row in reader:
        if not any(c.strip() for c in row):
            continue  # blank line
        if header is None:
            header = [c.strip() for c in row]
            continue
        body.append(row)
        if len(body) > MAX_ROWS:
            raise ImportProblem(f"The file has more than {MAX_ROWS:,} rows. Upload a shorter period.")
    if header is None or not body:
        raise ImportProblem("No data rows were found under the header row.")
    while header and not header[-1]:
        header.pop()  # trailing empty columns from Excel
    if len(header) < 2:
        raise ImportProblem("Only one column was found. Check that the file is comma-separated, with a header row.")
    if len(header) > MAX_COLUMNS:
        raise ImportProblem(f"The file has more than {MAX_COLUMNS} columns.")

    n = len(header)
    body = [(r + [""] * n)[:n] for r in body]
    # Drop totals rows that spreadsheets add at the bottom ("Total", "Grand Total").
    notes: list[str] = []
    while body and re.match(r"^\s*(grand\s+)?totals?\b", " ".join(body[-1][:2]), re.I):
        body.pop()
        notes.append("A totals row at the bottom of the file was left out, so it isn't counted twice.")

    taken: set[str] = set()
    columns: list[dict] = []
    for i, h in enumerate(header):
        header_text = h or f"Column {i + 1}"
        values = [r[i].strip() for r in body]
        filled = [v for v in values if v]
        col = {"name": sql_name(header_text, taken), "header": header_text, "type": "text", "role": None,
               "empty": len(values) - len(filled), "unreadable": 0}
        numeric = 0
        for v in filled[:5000]:
            try:
                parse_number(v)
                numeric += 1
            except ValueError:
                pass
        sample_size = min(len(filled), 5000)
        date_fmt = detect_date_format(filled)
        if filled and date_fmt and not re.fullmatch(r"\d+(\.\d+)?", filled[0]):
            col["type"], col["date_format"] = "date", date_fmt
        elif filled and numeric > sample_size - numeric and sample_size - numeric <= max(2, 0.05 * sample_size):
            # Numbers, allowing a few stray values ("oops", "N/A ") that are left out of totals and reported.
            col["type"] = "number"
        columns.append(col)

    rows: list[list] = []
    for r in body:
        out = []
        for col, v in zip(columns, r):
            v = v.strip()
            if not v:
                out.append(None)
            elif col["type"] == "number":
                try:
                    out.append(parse_number(v))
                except ValueError:
                    out.append(None)
                    col["unreadable"] += 1
            elif col["type"] == "date":
                d = _try_date(v, col["date_format"])
                if d is None:
                    out.append(None)
                    col["unreadable"] += 1
                else:
                    has_time = any(t in col["date_format"] for t in ("%H", "%M"))
                    out.append(d.strftime("%Y-%m-%d %H:%M:%S" if has_time else "%Y-%m-%d"))
            else:
                out.append(v[:500])
        rows.append(out)

    for i, col in enumerate(columns):
        vals = [r[i] for r in rows if r[i] is not None]
        if col["type"] == "text":
            counts = Counter(vals)
            col["distinct_count"] = len(counts)
            col["examples"] = [v for v, _ in counts.most_common(3)]
            col["values"] = sorted(counts) if len(counts) <= 50 else None
        else:
            col["examples"] = [str(int(v)) if isinstance(v, float) and v.is_integer() else str(v) for v in vals[:3]]
            if vals:
                col["min"], col["max"] = min(vals), max(vals)
        if col["type"] == "date":
            fmt = col["date_format"]
            col["date_format_words"] = next((w for k, w in DATE_FORMAT_WORDS.items() if fmt.startswith(k)), fmt)
    guess_roles(columns)
    return columns, rows, notes
