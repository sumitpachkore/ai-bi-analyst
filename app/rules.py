"""Rule-based question-to-SQL, used when no model key is set or when the user picks "rules only".

It understands a fixed vocabulary: one measure, an optional breakdown, simple filters and top/bottom N.
"""

from __future__ import annotations

import re

from app.db import CATALOG, REGIONS, SEGMENTS

MEASURES = [
    # (pattern, SQL expression, column alias, label)
    (r"return rate|% returned|percent(age)? returned", "ROUND(100.0 * SUM(o.returned) / COUNT(*), 2)", "return_rate_pct", "return rate (%)"),
    (r"average order|avg order|aov|order value", "ROUND(AVG(o.revenue), 2)", "avg_order_value", "average order value"),
    (r"\breturns?\b|returned", "SUM(o.returned)", "returns", "returns"),
    (r"units|quantity|items sold", "SUM(o.quantity)", "units", "units sold"),
    (r"customers?", "COUNT(DISTINCT o.customer_id)", "customers", "customers"),
    (r"\borders?\b|how many|number of|count", "COUNT(*)", "orders", "orders"),
    (r"revenue|sales|turnover|earn|income|money", "ROUND(SUM(o.revenue), 2)", "revenue", "revenue"),
]

DIMENSIONS = [
    # (pattern, SQL expression, alias, needs customers join)
    (r"by month|per month|monthly|each month|over time|trend|month by month|month-wise", "strftime('%Y-%m', o.order_date)", "month", False),
    (r"by quarter|quarterly|per quarter", "strftime('%Y', o.order_date) || '-Q' || ((CAST(strftime('%m', o.order_date) AS INTEGER) + 2) / 3)", "quarter", False),
    (r"by year|per year|yearly|each year|year over year|year-wise", "strftime('%Y', o.order_date)", "year", False),
    (r"(by|per|each|which|what) (region|city)|regions|cities|region-wise", "o.region", "region", False),
    (r"(by|per|each|which|what) category|categories|category-wise", "o.category", "category", False),
    (r"(by|per|each|which|what) product|products|best.?sell", "o.product", "product", False),
    (r"(by|per|each|which|what) segment|segments|retail vs business|business vs retail", "c.segment", "segment", True),
    (r"(by|per|on) (day of week|weekday)|weekdays", "CASE CAST(strftime('%w', o.order_date) AS INTEGER) WHEN 0 THEN '7 Sun' WHEN 1 THEN '1 Mon' WHEN 2 THEN '2 Tue' WHEN 3 THEN '3 Wed' WHEN 4 THEN '4 Thu' WHEN 5 THEN '5 Fri' ELSE '6 Sat' END", "weekday", False),
]

DIM_WORDS = {"region": "city", "segment": "customer type", "weekday": "day of week"}

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}

EXAMPLES = [
    "Which region had the highest revenue?",
    "Show the monthly revenue trend",
    "Return rate by category",
    "Top 5 products by units sold in 2025",
    "Revenue by segment",
    "Monthly orders in Pune for Electronics",
]


class NotUnderstood(ValueError):
    pass


def to_sql(question: str) -> tuple[str, str]:
    """Return (sql, explanation). Raises NotUnderstood with a hint if the question is outside the vocabulary."""
    q = question.lower().strip()
    if not q:
        raise NotUnderstood("Type a question first.")

    measure = next((m for m in MEASURES if re.search(m[0], q)), None)
    if measure is None:
        raise NotUnderstood(
            "I couldn't tell what to measure. Ask about revenue, orders, units, returns, return rate, average order value or customers, "
            "optionally by region, category, product, segment, month, quarter or year."
        )
    _, m_expr, m_alias, m_label = measure

    # Words that name a filter value should not also trigger a breakdown ("revenue in Pune" ≠ "revenue by region").
    dim = next((d for d in DIMENSIONS if re.search(d[0], q)), None)

    where, explain, join = [], [], False
    for region in REGIONS:
        if re.search(rf"\b{region.lower()}\b", q):
            where.append(f"o.region = '{region}'")
            explain.append(f"in {region}")
    for cat in CATALOG:
        if re.search(rf"\b{cat.lower()}\b", q):
            where.append(f"o.category = '{cat}'")
            explain.append(f"{cat} only")
    for seg in SEGMENTS:
        if re.search(rf"\b{seg.lower()}\b", q) and not (dim and dim[2] == "segment"):
            where.append(f"c.segment = '{seg}'")
            explain.append(f"{seg} customers")
            join = True
    years = re.findall(r"\b(2024|2025)\b", q)
    if len(years) == 1:
        where.append(f"strftime('%Y', o.order_date) = '{years[0]}'")
        explain.append(f"in {years[0]}")
    for name, num in MONTHS.items():
        if re.search(rf"\b(in|during) {name}\b", q):
            where.append(f"CAST(strftime('%m', o.order_date) AS INTEGER) = {num}")
            explain.append(f"in {name.title()}")

    top = re.search(r"\b(top|bottom|lowest|worst|least)\s+(\d{1,2})\b", q)
    limit = int(top.group(2)) if top else None
    ascending = bool(re.search(r"\b(lowest|least|worst|bottom|fewest|minimum)\b", q))
    ranked = bool(re.search(r"\b(highest|most|top|best|largest|biggest|maximum|lowest|least|worst|bottom|fewest|minimum|rank)\b", q))

    if dim:
        d_pat, d_expr, d_alias, d_join = dim
        join = join or d_join
        select = f"SELECT {d_expr} AS {d_alias}, {m_expr} AS {m_alias}"
        group = f" GROUP BY {d_alias}"
        is_time = d_alias in ("month", "quarter", "year", "weekday")
        order = f" ORDER BY {d_alias}" if is_time and not ranked else f" ORDER BY {m_alias} {'ASC' if ascending else 'DESC'}"
        explain.insert(0, f"{m_label} by {DIM_WORDS.get(d_alias, d_alias)}")
    else:
        select = f"SELECT {m_expr} AS {m_alias}"
        group = order = ""
        explain.insert(0, f"total {m_label}")

    sql = select + " FROM orders o"
    if join:
        sql += " JOIN customers c ON c.customer_id = o.customer_id"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += group + order
    if limit:
        sql += f" LIMIT {limit}"
    text = ", ".join(explain)
    return sql, "Showing " + text + "."
