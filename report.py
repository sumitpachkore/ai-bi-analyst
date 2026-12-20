"""Scheduled report: runs the saved questions in reports.json and writes a dated HTML report to reports/.

    python report.py                # uses AI if a key is set, otherwise the rule-based engine
    python report.py --rules        # never call the model

Schedule it with Windows Task Scheduler or cron (see README).
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from datetime import datetime
from pathlib import Path

from app.analyze import fmt
from app.pipeline import AskError, ask

ROOT = Path(__file__).resolve().parent


def render(title: str, answers: list[dict], failures: list[tuple[str, str]]) -> str:
    parts = [
        "<!doctype html><meta charset='utf-8'>",
        f"<title>{html.escape(title)}</title>",
        "<style>body{font-family:system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#111}"
        "h1{margin-bottom:.2rem}section{border-top:1px solid #ddd;padding:1rem 0}code{display:block;background:#f4f4f2;padding:.6rem;"
        "white-space:pre-wrap;font-size:.8rem}table{border-collapse:collapse;font-size:.85rem;margin-top:.6rem}td,th{border:1px solid #ddd;"
        "padding:.3rem .6rem;text-align:left}.muted{color:#666;font-size:.85rem}</style>",
        f"<h1>{html.escape(title)}</h1><p class='muted'>Generated {datetime.now():%d %b %Y, %H:%M}</p>",
    ]
    for a in answers:
        parts.append(f"<section><h2>{html.escape(a['question'])}</h2>")
        parts.append(f"<p class='muted'>{'AI' if a['engine'] == 'ai' else 'Rule-based'} · {html.escape(a['explanation'])}</p>")
        if a.get("summary"):
            parts.append(f"<p><strong>Summary (AI):</strong> {html.escape(a['summary'])}</p>")
        parts.append("<ul>" + "".join(f"<li>{html.escape(i)}</li>" for i in a["insights"]) + "</ul>")
        rows = a["rows"][:25]
        parts.append("<table><tr>" + "".join(f"<th>{html.escape(c)}</th>" for c in a["columns"]) + "</tr>")
        for r in rows:
            cells = (fmt(v, a["columns"][i]) if isinstance(v, (int, float)) else str(v) for i, v in enumerate(r))
            parts.append("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in cells) + "</tr>")
        parts.append("</table>")
        if len(a["rows"]) > 25:
            parts.append(f"<p class='muted'>First 25 of {len(a['rows'])} rows.</p>")
        parts.append(f"<code>{html.escape(a['sql'])}</code></section>")
    for q, err in failures:
        parts.append(f"<section><h2>{html.escape(q)}</h2><p>Could not answer: {html.escape(err)}</p></section>")
    return "\n".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rules", action="store_true", help="use only the rule-based engine")
    ap.add_argument("--config", default=str(ROOT / "reports.json"))
    args = ap.parse_args()

    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    answers, failures = [], []
    for q in config["questions"]:
        try:
            answers.append(ask(q, "rules" if args.rules else "auto").to_dict())
        except AskError as e:
            failures.append((q, str(e)))
    out_dir = ROOT / "reports"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / f"report-{datetime.now():%Y-%m-%d}.html"
    out.write_text(render(config.get("title", "Sales report"), answers, failures), encoding="utf-8")
    print(f"Wrote {out} ({len(answers)} answered, {len(failures)} failed)")
    return 1 if failures and not answers else 0


if __name__ == "__main__":
    sys.exit(main())
