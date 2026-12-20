"""Question → SQL → validated query → rows → chart + insights. Shared by the web API and the scheduled reports."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field, fields

from app import llm, rules
from app.analyze import choose_chart, formats, insights, label_for
from app.datasets import SAMPLE, Dataset
from app.db import run_query
from app.sql_guard import UnsafeSQL, validate

log = logging.getLogger("bi")


class AskError(ValueError):
    """A problem the user can fix (shown as-is)."""


@dataclass
class Answer:
    question: str
    engine: str  # "ai" or "rules" or "manual"
    sql: str
    explanation: str
    columns: list[str]
    rows: list[list]
    chart: dict
    insights: list[str]
    summary: str | None = None
    notes: list[str] = field(default_factory=list)
    elapsed_ms: int = 0
    dataset: Dataset = field(default_factory=lambda: SAMPLE, repr=False)

    def to_dict(self) -> dict:
        ds = self.dataset
        d = {f.name: getattr(self, f.name) for f in fields(self) if f.name != "dataset"}
        d["dataset_id"] = ds.id
        d["labels"] = [ds.label(c) or label_for(c) for c in self.columns]
        d["formats"] = formats(self.columns, self.rows, _money(ds, self.columns))
        return d


def _money(ds: Dataset, columns: list[str]) -> set[str]:
    """Money columns: the uploaded revenue/price columns and anything the query computed from them under a money-like name."""
    base = ds.money_columns()
    derived = {c for c in columns if any(re.search(rf"(^|_){re.escape(b)}(_|$)", c) for b in base)}
    return base | {c for c in derived if not re.search(r"pct|percent|share|ratio|rate", c)}


def _analyse(ds: Dataset, cols: list[str], rows: list[list]) -> tuple[dict, list[str]]:
    chart = choose_chart(cols, rows)
    labels = {c: ds.label(c) for c in cols if ds.label(c)}
    return chart, insights(cols, rows, chart, labels, _money(ds, cols))


def _execute(sql: str, ds: Dataset = SAMPLE) -> tuple[str, list[str], list[list]]:
    safe = validate(sql, ds.tables)
    try:
        cols, rows = run_query(safe, path=ds.path)
    except Exception as e:  # SQLite errors, timeouts, authoriser refusals
        raise AskError(f"The database rejected the query: {e}") from None
    return safe, cols, rows


def ask(question: str, mode: str = "auto", summarise: bool = True, dataset: Dataset = SAMPLE) -> Answer:
    ds = dataset
    question = (question or "").strip()[:300]
    if not question:
        raise AskError("Type a question first.")
    t0 = time.monotonic()
    notes: list[str] = []
    use_ai = mode != "rules" and llm.provider() is not None

    if use_ai:
        error = None
        system = None if ds.is_sample else llm.sql_system(ds.schema_text(), ds.date_column())
        for attempt in range(2):  # one retry, telling the model why its query was refused
            try:
                sql, explanation = llm.question_to_sql(question, error, system=system)
            except Exception as e:
                log.warning("model call failed: %s", e)
                notes.append(f"The AI step failed ({llm.describe_error(e)}), so the rule-based engine answered instead.")
                use_ai = False
                break
            if not sql:
                raise AskError(explanation or "That question can't be answered from this data.")
            try:
                safe, cols, rows = _execute(sql, ds)
                engine = "ai"
                break
            except (UnsafeSQL, AskError) as e:
                error = str(e)
                if attempt == 1:
                    notes.append(f"The AI's query was refused twice ({error}); the rule-based engine answered instead.")
                    use_ai = False

    if not use_ai:
        try:
            sql, explanation = ds.rules_sql(question)
        except rules.NotUnderstood as e:
            raise AskError(str(e)) from None
        safe, cols, rows = _execute(sql, ds)
        engine = "rules"

    chart, facts = _analyse(ds, cols, rows)
    answer = Answer(question, engine, safe, explanation, cols, rows, chart, facts, notes=notes, dataset=ds)
    if engine == "ai" and summarise and rows:
        try:
            answer.summary = llm.summarise(question, safe, cols, rows)
        except Exception as e:
            log.warning("summary failed: %s", e)
    answer.elapsed_ms = int((time.monotonic() - t0) * 1000)
    return answer


def run_sql(sql: str, dataset: Dataset = SAMPLE) -> Answer:
    """For SQL typed or edited by the user. Same validation, no model."""
    t0 = time.monotonic()
    try:
        safe, cols, rows = _execute(sql, dataset)
    except UnsafeSQL as e:
        raise AskError(str(e)) from None
    chart, facts = _analyse(dataset, cols, rows)
    a = Answer("Edited SQL", "manual", safe, "Your own query, validated as read-only.", cols, rows, chart, facts, dataset=dataset)
    a.elapsed_ms = int((time.monotonic() - t0) * 1000)
    return a
