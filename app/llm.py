"""Optional language-model step. Keys come only from environment variables and never leave the server.

The model only proposes SQL and writes a short summary. The SQL is validated like any other input, and the numbers in the
summary are checked against the computed insights by the caller (the summary is shown as the model's words, labelled).
"""

from __future__ import annotations

import json
import os

import httpx

from app.db import schema_text

TIMEOUT = 20.0


def provider() -> str | None:
    if os.getenv("GEMINI_API_KEY"):
        return "gemini"
    if os.getenv("OPENAI_API_KEY"):
        return "openai"
    return None


SQL_SYSTEM = f"""You translate business questions into one SQLite SELECT query.

Schema:
{schema_text()}

Rules:
- Return JSON only: {{"sql": "...", "explanation": "one short sentence describing what the query computes"}}.
- One read-only SELECT (CTEs allowed). Never modify data. Only the tables above.
- Give every computed column a short snake_case alias. Round money and rates to 2 decimals.
- For time trends group by strftime('%Y-%m', order_date) AS month and order by month.
- For rankings order by the measure and add LIMIT when the question asks for top or bottom N.
- If the question cannot be answered from this schema, return {{"sql": "", "explanation": "why not"}}."""

SUMMARY_SYSTEM = """You are a business analyst. Given a question, the SQL that answered it and the result rows, write 2-3 plain sentences
that answer the question. Use only numbers that appear in the rows. No preamble, no markdown."""


def _call(system: str, user: str, json_mode: bool) -> str:
    p = provider()
    if p == "gemini":
        model = os.getenv("LLM_MODEL", "gemini-2.5-flash")
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0, **({"responseMimeType": "application/json"} if json_mode else {})},
        }
        r = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            json=body,
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        return r.json()["candidates"][0]["content"]["parts"][0]["text"]
    if p == "openai":
        model = os.getenv("LLM_MODEL", "gpt-4o-mini")
        base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        body = {
            "model": model,
            "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            **({"response_format": {"type": "json_object"}} if json_mode else {}),
        }
        r = httpx.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}, json=body, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    raise RuntimeError("No model key configured.")


def question_to_sql(question: str, previous_error: str | None = None) -> tuple[str, str]:
    user = f"Question: {question}"
    if previous_error:
        user += f"\nYour previous query was rejected: {previous_error}\nReturn a corrected query."
    data = json.loads(_call(SQL_SYSTEM, user, json_mode=True))
    return str(data.get("sql", "")).strip(), str(data.get("explanation", "")).strip()


def summarise(question: str, sql: str, columns: list[str], rows: list[list]) -> str:
    sample = json.dumps({"columns": columns, "rows": rows[:40]}, default=str)
    return _call(SUMMARY_SYSTEM, f"Question: {question}\nSQL: {sql}\nResult: {sample}", json_mode=False).strip()
