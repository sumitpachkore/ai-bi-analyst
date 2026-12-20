"""Sample sales database and the read-only connection every query goes through.

The data is synthetic (fixed random seed), so every run produces the same numbers.
"""

from __future__ import annotations

import random
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "sales.db"

REGIONS = ["Pune", "Mumbai", "Bengaluru", "Delhi", "Hyderabad"]
SEGMENTS = ["Retail", "Business"]
CATALOG = {
    "Electronics": [("Headphones", 2499), ("Smartwatch", 5999), ("Power bank", 1299), ("Bluetooth speaker", 3499)],
    "Apparel": [("T-shirt", 599), ("Jeans", 1799), ("Jacket", 3299), ("Sneakers", 2999)],
    "Home": [("Cookware set", 2799), ("Bedsheet", 999), ("Table lamp", 1499), ("Storage box", 449)],
    "Books": [("Novel", 399), ("Exam guide", 649), ("Comic", 299), ("Cookbook", 549)],
    "Grocery": [("Coffee", 499), ("Dry fruits", 899), ("Tea", 349), ("Spices kit", 599)],
}
# How often each category is returned (fraction of orders).
RETURN_RATE = {"Electronics": 0.08, "Apparel": 0.14, "Home": 0.05, "Books": 0.02, "Grocery": 0.01}

# Described to the model and shown in the UI. Keep in sync with build().
SCHEMA = {
    "orders": {
        "description": "One row per order line, Jan 2024 to Dec 2025.",
        "columns": {
            "order_id": "INTEGER, primary key",
            "order_date": "TEXT, ISO date YYYY-MM-DD",
            "customer_id": "INTEGER, references customers.customer_id",
            "region": f"TEXT, one of {', '.join(REGIONS)}",
            "category": f"TEXT, one of {', '.join(CATALOG)}",
            "product": "TEXT, product name",
            "quantity": "INTEGER, units ordered",
            "unit_price": "REAL, price per unit in INR",
            "revenue": "REAL, quantity * unit_price in INR",
            "returned": "INTEGER, 1 if the order was returned, else 0",
        },
    },
    "customers": {
        "description": "One row per customer.",
        "columns": {
            "customer_id": "INTEGER, primary key",
            "segment": "TEXT, Retail or Business",
            "home_region": f"TEXT, one of {', '.join(REGIONS)}",
            "signup_date": "TEXT, ISO date YYYY-MM-DD",
        },
    },
}
TABLES = set(SCHEMA)


def build(path: Path = DB_PATH, seed: int = 42) -> Path:
    """Create (or recreate) the sample database."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    rng = random.Random(seed)
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE customers (
          customer_id INTEGER PRIMARY KEY, segment TEXT NOT NULL, home_region TEXT NOT NULL, signup_date TEXT NOT NULL);
        CREATE TABLE orders (
          order_id INTEGER PRIMARY KEY, order_date TEXT NOT NULL, customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
          region TEXT NOT NULL, category TEXT NOT NULL, product TEXT NOT NULL, quantity INTEGER NOT NULL,
          unit_price REAL NOT NULL, revenue REAL NOT NULL, returned INTEGER NOT NULL);
        CREATE INDEX idx_orders_date ON orders(order_date);
        """
    )
    customers = []
    for cid in range(1, 801):
        signup = date(2023, 6, 1) + timedelta(days=rng.randint(0, 900))
        customers.append((cid, rng.choices(SEGMENTS, [0.75, 0.25])[0], rng.choice(REGIONS), signup.isoformat()))
    con.executemany("INSERT INTO customers VALUES (?,?,?,?)", customers)

    region_weight = [0.26, 0.24, 0.22, 0.16, 0.12]
    cat_weight = [0.22, 0.26, 0.18, 0.14, 0.20]
    orders = []
    oid = 1
    day = date(2024, 1, 1)
    while day <= date(2025, 12, 31):
        # Growth over the two years plus a festive-season bump in Oct–Nov.
        growth = 1 + (day - date(2024, 1, 1)).days / 730 * 0.45
        festive = 1.6 if day.month in (10, 11) else 1.0
        for _ in range(int(rng.gauss(5.5, 1.5) * growth * festive)):
            cust = rng.choice(customers)
            category = rng.choices(list(CATALOG), cat_weight)[0]
            product, price = rng.choice(CATALOG[category])
            qty = rng.choices([1, 2, 3, 4, 5], [0.55, 0.25, 0.1, 0.06, 0.04])[0]
            if cust[1] == "Business":
                qty += rng.randint(2, 8)
            region = cust[2] if rng.random() < 0.8 else rng.choices(REGIONS, region_weight)[0]
            returned = 1 if rng.random() < RETURN_RATE[category] else 0
            orders.append((oid, day.isoformat(), cust[0], region, category, product, qty, float(price), float(qty * price), returned))
            oid += 1
        day += timedelta(days=1)
    con.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?)", orders)
    con.commit()
    con.close()
    return path


_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", 33)}


def _authorizer(action, *_args):
    # Second line of defence after the SQL validator: the connection itself refuses anything but reading.
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def run_query(sql: str, max_rows: int = 500, timeout_s: float = 3.0, path: Path = DB_PATH) -> tuple[list[str], list[list]]:
    """Run an already-validated SELECT on a read-only connection with a time limit."""
    if not path.exists():
        build(path)
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        con.set_authorizer(_authorizer)
        deadline = time.monotonic() + timeout_s
        con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        cur = con.execute(sql)
        columns = [d[0] for d in cur.description or []]
        rows = [list(r) for r in cur.fetchmany(max_rows)]
        return columns, rows
    finally:
        con.close()


def schema_text() -> str:
    """Schema as plain text for the model prompt."""
    lines = []
    for table, info in SCHEMA.items():
        lines.append(f"TABLE {table} -- {info['description']}")
        for col, desc in info["columns"].items():
            lines.append(f"  {col}: {desc}")
    return "\n".join(lines)


if __name__ == "__main__":
    p = build()
    cols, rows = run_query("SELECT COUNT(*), ROUND(SUM(revenue)) FROM orders")
    print(f"Built {p} · orders={rows[0][0]} · revenue={rows[0][1]:,.0f}")
