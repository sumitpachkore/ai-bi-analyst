"""Rule-based question → SQL for an uploaded file, driven by the meanings the owner confirmed for its columns.

Same idea as rules.py, but nothing is hard-coded: measures come from the revenue / quantity / order / customer columns,
breakdowns from any text column named in the question, filters from values that appear in the question.
"""

from __future__ import annotations

import re

from app.rules import MONTHS, NotUnderstood

TABLE = "sales"


def _q(name: str) -> str:
    return '"' + name.replace('"', "") + '"'


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _words(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _mentions(q: str, phrase: str) -> bool:
    phrase = _words(phrase)
    return bool(phrase) and re.search(rf"\b{re.escape(phrase)}s?\b", q) is not None


def to_sql(question: str, meta: dict) -> tuple[str, str]:
    q = _words(question)
    if not q:
        raise NotUnderstood("Type a question first.")
    cols = meta["columns"]
    role = {c["role"]: c for c in cols if c.get("role")}
    rev, qty, oid, cust, date = (role.get(r) for r in ("revenue", "quantity", "order_id", "customer", "date"))

    # ---- what to measure ----
    count_expr = f"COUNT(DISTINCT {_q(oid['name'])})" if oid else "COUNT(*)"
    count_word = "orders" if oid else "rows"
    measure = None
    if re.search(r"average order|avg order|aov|order value", q) and rev:
        measure = (f"ROUND(SUM({_q(rev['name'])}) * 1.0 / {count_expr}, 2)" if oid else f"ROUND(AVG({_q(rev['name'])}), 2)",
                   "avg_order_value", "average order value")
    if not measure and re.search(r"\bcustomers?\b|\bclients?\b|\bbuyers?\b", q) and cust and re.search(r"how many|number of|count", q):
        measure = (f"COUNT(DISTINCT {_q(cust['name'])})", "customers", "customers")
    if not measure and qty and (re.search(r"\b(units?|quantity|qty|items sold|pieces)\b", q) or _mentions(q, qty["header"])):
        measure = (f"SUM({_q(qty['name'])})", qty["name"], qty["header"].lower())
    if not measure and rev and (re.search(r"\b(revenue|sales|turnover|earn\w*|income|money|amount|value|billing)\b", q) or _mentions(q, rev["header"])):
        measure = (f"ROUND(SUM({_q(rev['name'])}), 2)", rev["name"], rev["header"].lower())
    if not measure:
        # Any other numeric column named in the question.
        for c in cols:
            if c["type"] == "number" and c.get("role") not in ("order_id",) and _mentions(q, c["header"]):
                measure = (f"ROUND(SUM({_q(c['name'])}), 2)", c["name"], c["header"].lower())
                break
    if not measure and re.search(r"\b(orders?|how many|number of|count|transactions?|invoices?|bills?)\b", q):
        measure = (count_expr, count_word, f"number of {count_word}")
    if not measure:
        hint = ", ".join(c["header"] for c in cols if c["type"] == "number")[:120]
        raise NotUnderstood(
            "I couldn't tell what to measure. Name a number column"
            + (f" ({hint})" if hint else "")
            + ", or ask how many orders. With AI on, free-form questions work too."
        )
    m_expr, m_alias, m_label = measure

    # ---- breakdown ----
    dim = None
    if date:
        d = _q(date["name"])
        if re.search(r"by month|per month|monthly|each month|over time|trend|month wise|month by month", q):
            dim = (f"strftime('%Y-%m', {d})", "month", "month", True)
        elif re.search(r"by quarter|quarterly|per quarter", q):
            dim = (f"strftime('%Y', {d}) || '-Q' || ((CAST(strftime('%m', {d}) AS INTEGER) + 2) / 3)", "quarter", "quarter", True)
        elif re.search(r"by year|per year|yearly|each year|year wise|year over year", q):
            dim = (f"strftime('%Y', {d})", "year", "year", True)
        elif re.search(r"by (day of week|weekday)|weekdays", q):
            dim = (f"strftime('%w', {d})", "weekday", "day of week (0 = Sunday)", True)
        elif re.search(r"daily|by day|per day|each day", q):
            dim = (f"date({d})", "day", "day", True)
    filters_values: list[tuple[dict, str]] = []
    for c in cols:
        if c["type"] == "text" and c.get("values"):
            for v in sorted(c["values"], key=len, reverse=True):
                if len(v) >= 2 and _mentions(q, v):
                    filters_values.append((c, v))
                    break
    if not dim:
        # "by store", "which product", "top 5 customers", or the header itself in plural ("stores").
        best = None
        for c in cols:
            if c["type"] != "text" or c.get("role") == "order_id":
                continue
            names = [c["header"]] + {"location": ["city", "region", "store", "branch", "location"], "product": ["product", "item"],
                                     "category": ["category"], "customer": ["customer", "client"]}.get(c.get("role"), [])
            for n in names:
                w = _words(n)
                if w and re.search(rf"\b(by|per|each|which|what|top \d+|bottom \d+|across|every)\s+(the\s+)?{re.escape(w)}s?\b|\b{re.escape(w)}s\b|\b{re.escape(w)} wise\b", q):
                    if any(fc is c for fc, _ in filters_values) and not re.search(rf"\b(by|per|which|each)\s+{re.escape(w)}", q):
                        continue  # "revenue in Pune" filters on the city; it doesn't split by it
                    best = best or c
        if best:
            dim = (_q(best["name"]), best["name"], best["header"].lower(), False)

    # ---- filters ----
    where, explain = [], []
    for c, v in filters_values:
        if dim and dim[1] == c["name"]:
            continue
        where.append(f"{_q(c['name'])} = {_lit(v)}")
        explain.append(f"{c['header']} is {v}")
    if date:
        years = sorted(set(re.findall(r"\b(20\d\d)\b", q)))
        if len(years) == 1:
            where.append(f"strftime('%Y', {_q(date['name'])}) = '{years[0]}'")
            explain.append(f"in {years[0]}")
        for name, num in MONTHS.items():
            if re.search(rf"\b(in|during) {name}\b", q):
                where.append(f"CAST(strftime('%m', {_q(date['name'])}) AS INTEGER) = {num}")
                explain.append(f"in {name.title()}")

    top = re.search(r"\b(top|bottom|lowest|worst|least)\s+(\d{1,2})\b", q)
    limit = int(top.group(2)) if top else None
    ascending = bool(re.search(r"\b(lowest|least|worst|bottom|fewest|minimum)\b", q))
    ranked = bool(re.search(r"\b(highest|most|top|best|largest|biggest|maximum|lowest|least|worst|bottom|fewest|minimum|rank)\b", q))

    if dim:
        d_expr, d_alias, d_label, is_time = dim
        alias = d_alias if d_alias != m_alias else d_alias + "_group"
        sql = f"SELECT {d_expr} AS {_q(alias)}, {m_expr} AS {_q(m_alias)} FROM {TABLE}"
        null_guard = f"{d_expr} IS NOT NULL"
        where_all = where + [null_guard]
        sql += " WHERE " + " AND ".join(where_all)
        sql += f" GROUP BY {_q(alias)}"
        sql += f" ORDER BY {_q(alias)}" if is_time and not ranked else f" ORDER BY {_q(m_alias)} {'ASC' if ascending else 'DESC'}"
        text = f"{m_label} by {d_label}"
    else:
        sql = f"SELECT {m_expr} AS {_q(m_alias)} FROM {TABLE}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        text = f"total {m_label}"
    if limit:
        sql += f" LIMIT {limit}"
    return sql, "Showing " + ", ".join([text] + explain) + "."
