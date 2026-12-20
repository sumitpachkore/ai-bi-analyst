"""Question → SQL → validated query → rows → chart + insights. Shared by the web API and the scheduled reports."""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass, field

from app import llm, rules
from app.analyze import choose_chart, insights, label_for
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

    def to_dict(self) -> dict:
        d = asdict(self)
        d["labels"] = [label_for(c) for c in self.columns]
        return d


def _execute(sql: str) -> tuple[str, list[str], list[list]]:
    safe = validate(sql)
    try:
        cols, rows = run_query(safe)
    except Exception as e:  # SQLite errors, timeouts, authoriser refusals
        raise AskError(f"The database rejected the query: {e}") from None
    return safe, cols, rows


def ask(question: str, mode: str = "auto", summarise: bool = True) -> Answer:
    question = (question or "").strip()[:300]
    if not question:
        raise AskError("Type a question first.")
    t0 = time.monotonic()
    notes: list[str] = []
    use_ai = mode != "rules" and llm.provider() is not None

    if use_ai:
        error = None
        for attempt in range(2):  # one retry, telling the model why its query was refused
            try:
                sql, explanation = llm.question_to_sql(question, error)
            except Exception as e:
                log.warning("model call failed: %s", e)
                notes.append(f"The AI step failed ({llm.describe_error(e)}), so the rule-based engine answered instead.")
                use_ai = False
                break
            if not sql:
                raise AskError(explanation or "That question can't be answered from this data.")
            try:
                safe, cols, rows = _execute(sql)
                engine = "ai"
                break
            except (UnsafeSQL, AskError) as e:
                error = str(e)
                if attempt == 1:
                    notes.append(f"The AI's query was refused twice ({error}); the rule-based engine answered instead.")
                    use_ai = False

    if not use_ai:
        try:
            sql, explanation = rules.to_sql(question)
        except rules.NotUnderstood as e:
            raise AskError(str(e)) from None
        safe, cols, rows = _execute(sql)
        engine = "rules"

    chart = choose_chart(cols, rows)
    answer = Answer(question, engine, safe, explanation, cols, rows, chart, insights(cols, rows, chart), notes=notes)
    if engine == "ai" and summarise and rows:
        try:
            answer.summary = llm.summarise(question, safe, cols, rows)
        except Exception as e:
            log.warning("summary failed: %s", e)
    answer.elapsed_ms = int((time.monotonic() - t0) * 1000)
    return answer


def run_sql(sql: str) -> Answer:
    """For SQL typed or edited by the user. Same validation, no model."""
    t0 = time.monotonic()
    try:
        safe, cols, rows = _execute(sql)
    except UnsafeSQL as e:
        raise AskError(str(e)) from None
    chart = choose_chart(cols, rows)
    a = Answer("Edited SQL", "manual", safe, "Your own query, validated as read-only.", cols, rows, chart, insights(cols, rows, chart))
    a.elapsed_ms = int((time.monotonic() - t0) * 1000)
    return a
