"""Chart choice and trend insights, computed from the result rows with plain arithmetic (no model involved)."""

from __future__ import annotations

import re

_TIME_NAMES = {"month", "quarter", "year", "date", "day", "week", "weekday", "order_date", "period"}
_TIME_VALUE = re.compile(r"^\d{4}(-(\d{2}|Q[1-4]))?(-\d{2})?$")


_LABELS = {
    "revenue": "Revenue", "orders": "Orders", "units": "Units sold", "returns": "Returns",
    "return_rate_pct": "Return rate (%)", "avg_order_value": "Average order value", "customers": "Customers",
    "region": "City", "category": "Category", "product": "Product", "segment": "Customer type",
    "month": "Month", "quarter": "Quarter", "year": "Year", "weekday": "Day of week",
}


def label_for(col: str) -> str:
    """Plain-English name for a result column (model-written aliases get a readable fallback)."""
    if col in _LABELS:
        return _LABELS[col]
    words = col.replace("_pct", " (%)").replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _indian(n: float) -> str:
    """12345678 -> 1,23,45,678 (Indian digit grouping, as the page shows it)."""
    sign, s = ("-" if n < 0 else ""), str(int(round(abs(n))))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join(([head] if head else []) + groups) + "," + tail
    return sign + s


def fmt(v: float, col: str = "") -> str:
    if "pct" in col or "rate" in col:
        return f"{v:.2f}%"
    if any(k in col for k in ("revenue", "value", "price", "sales", "amount")):
        return "₹" + _indian(v)
    return _indian(v) if float(v).is_integer() else f"{v:,.2f}"


def choose_chart(columns: list[str], rows: list[list]) -> dict:
    """Pick the simplest chart that fits: a single number, a line over time, a bar per category, or just the table."""
    if not rows:
        return {"type": "empty"}
    if len(rows) == 1 and len(columns) == 1 and _is_num(rows[0][0]):
        return {"type": "stat", "y": columns[0]}
    if len(rows) == 1 and len(columns) == 2 and not _is_num(rows[0][0]) and _is_num(rows[0][1]):
        return {"type": "stat", "x": columns[0], "y": columns[1]}  # one winner: show it as a headline, not a lone bar
    if len(columns) >= 2:
        # A year or month column is a label even when it holds numbers.
        num_cols = [
            i for i in range(len(columns))
            if columns[i].lower() not in _TIME_NAMES and all(_is_num(r[i]) or r[i] is None for r in rows)
        ]
        label_cols = [i for i in range(len(columns)) if i not in num_cols]
        if label_cols and num_cols:
            x, y = label_cols[0], num_cols[0]
            xs = [str(r[x]) for r in rows]
            is_time = columns[x].lower() in _TIME_NAMES or all(_TIME_VALUE.match(v) for v in xs)
            if len(label_cols) == 1 and is_time and len(rows) >= 3:
                return {"type": "line", "x": columns[x], "y": columns[y]}
            if len(rows) <= 30:
                chart = {"type": "bar", "x": columns[x], "y": columns[y]}
                if len(label_cols) > 1:  # e.g. city and year: name each bar "Delhi 2025"
                    chart["x2"] = columns[label_cols[1]]
                return chart
    return {"type": "table"}


def insights(columns: list[str], rows: list[list], chart: dict) -> list[str]:
    """A few factual sentences about the result. Every number here is computed, never generated."""
    t = chart.get("type")
    if t == "empty":
        return ["The query returned no rows."]
    if t == "stat":
        if "x" in chart:
            return [f"{rows[0][0]}: {label_for(chart['y']).lower()} of {fmt(rows[0][1], chart['y'])}."]
        return [f"{label_for(columns[0])}: {fmt(rows[0][0], columns[0])}."]
    if t not in ("bar", "line"):
        return [f"{len(rows)} rows returned."]

    xi, yi = columns.index(chart["x"]), columns.index(chart["y"])
    x2 = columns.index(chart["x2"]) if chart.get("x2") else None
    pts = [(str(r[xi]) + (f" {r[x2]}" if x2 is not None else ""), float(r[yi])) for r in rows if r[yi] is not None]
    if not pts:
        return ["No numeric values to summarise."]
    y = chart["y"]
    label = label_for(y).replace(" (%)", "").lower()
    total = sum(v for _, v in pts)
    hi = max(pts, key=lambda p: p[1])
    lo = min(pts, key=lambda p: p[1])
    additive = len(pts) > 1 and x2 is None and not any(k in y for k in ("pct", "rate", "avg", "average", "growth", "change", "diff", "share", "ratio"))
    out: list[str] = []

    if t == "bar":
        out.append(f"Highest {label}: {hi[0]} at {fmt(hi[1], y)}" + (f" ({hi[1] / total * 100:.1f}% of the total)." if additive and total else "."))
        if len(pts) > 1:
            out.append(f"Lowest: {lo[0]} at {fmt(lo[1], y)}." + (f" The highest is {hi[1] / lo[1]:.1f}× the lowest." if lo[1] > 0 else ""))
        if additive and len(pts) > 2:
            out.append(f"Total across {len(pts)} groups: {fmt(total, y)}.")
    else:
        first, last = pts[0], pts[-1]
        if first[1]:
            change = (last[1] - first[1]) / abs(first[1]) * 100
            direction = "up" if change > 0 else "down"
            out.append(f"{label[:1].upper() + label[1:]} went {direction} {abs(change):.1f}% from {first[0]} ({fmt(first[1], y)}) to {last[0]} ({fmt(last[1], y)}).")
        out.append(f"Peak: {hi[0]} at {fmt(hi[1], y)}. Lowest: {lo[0]} at {fmt(lo[1], y)}.")
        # Compare the most recent 3 periods with the 3 before them, when there is enough data.
        if len(pts) >= 6:
            recent = sum(v for _, v in pts[-3:]) / 3
            before = sum(v for _, v in pts[-6:-3]) / 3
            if before:
                d = (recent - before) / abs(before) * 100
                out.append(f"Last 3 periods averaged {fmt(recent, y)}, {abs(d):.1f}% {'higher' if d >= 0 else 'lower'} than the 3 before.")
    return out
