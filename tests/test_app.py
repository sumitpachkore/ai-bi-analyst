import pytest
from fastapi.testclient import TestClient

from app import llm, pipeline
from app.analyze import choose_chart, insights
from app.main import app
from app.rules import EXAMPLES, NotUnderstood, to_sql
from app.sql_guard import MAX_LIMIT, UnsafeSQL, validate

client = TestClient(app)


# ---- SQL validator ----
@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "DELETE FROM orders",
        "UPDATE orders SET revenue = 0",
        "INSERT INTO orders SELECT * FROM orders",
        "SELECT 1; DROP TABLE orders",
        "PRAGMA table_info(orders)",
        "ATTACH DATABASE 'x.db' AS x",
        "SELECT * FROM sqlite_master",
        "SELECT * FROM main.orders",
        "SELECT load_extension('evil')",
        "SELECT * FROM orders LIMIT (SELECT 1)",
        "",
    ],
)
def test_refuses_unsafe(sql):
    with pytest.raises(UnsafeSQL):
        validate(sql)


def test_adds_and_caps_limit():
    assert validate("SELECT * FROM orders").endswith(f"LIMIT {MAX_LIMIT}")
    assert validate("SELECT * FROM orders LIMIT 100000").endswith(f"LIMIT {MAX_LIMIT}")
    assert validate("SELECT * FROM orders LIMIT 5").endswith("LIMIT 5")


def test_allows_joins_and_ctes():
    validate("WITH t AS (SELECT region, SUM(revenue) r FROM orders GROUP BY region) SELECT * FROM t")
    validate("SELECT c.segment, COUNT(*) FROM orders o JOIN customers c ON c.customer_id = o.customer_id GROUP BY 1")


# ---- rule engine ----
@pytest.mark.parametrize("q", EXAMPLES)
def test_examples_answer(q):
    a = pipeline.ask(q, "rules")
    assert a.engine == "rules" and a.rows and a.insights


def test_rules_reject_unknown():
    with pytest.raises(NotUnderstood):
        to_sql("what's the weather tomorrow")


def test_filters_and_ranking():
    sql, _ = to_sql("top 3 products by revenue in Pune in 2025")
    assert "o.region = 'Pune'" in sql and "'2025'" in sql and sql.endswith("LIMIT 3") and "DESC" in sql


# ---- charts and insights ----
def test_chart_choice():
    assert choose_chart(["revenue"], [[10.0]])["type"] == "stat"
    assert choose_chart(["month", "revenue"], [["2024-01", 1], ["2024-02", 2], ["2024-03", 3]])["type"] == "line"
    assert choose_chart(["region", "revenue"], [["Pune", 3], ["Delhi", 1]])["type"] == "bar"
    assert choose_chart(["a", "b"], [])["type"] == "empty"
    one = choose_chart(["product", "revenue_growth"], [["Smartwatch", 407932.0]])
    assert one == {"type": "stat", "x": "product", "y": "revenue_growth"}
    assert "100.0%" not in " ".join(insights(["product", "revenue_growth"], [["Smartwatch", 407932.0]], one))


def test_insights_numbers():
    cols, rows = ["region", "revenue"], [["Pune", 300.0], ["Delhi", 100.0]]
    text = " ".join(insights(cols, rows, choose_chart(cols, rows)))
    assert "Pune" in text and "75.0%" in text and "3.0×" in text


def test_shares_are_percentages_not_money():
    from app.analyze import fmt
    assert fmt(2.8, "accessories_revenue_share") == "2.80%"
    assert fmt(2.8, "return_rate_pct") == "2.80%"
    assert fmt(1499.0, "rate", money={"rate"}) == "₹1,499"
    assert fmt(1000.0, "total_revenue") == "₹1,000"


def test_two_labels_and_indian_format():
    cols = ["region", "year", "total_revenue"]
    rows = [["Delhi", "2024", 514714.0], ["Delhi", "2025", 821228.0], ["Pune", "2024", 690909.0]]
    chart = choose_chart(cols, rows)
    assert chart == {"type": "bar", "x": "region", "y": "total_revenue", "x2": "year"}
    text = " ".join(insights(cols, rows, chart))
    assert "Delhi 2025 at ₹8,21,228" in text and "of the total" not in text
    # A numeric year is still a label, not the measure.
    assert choose_chart(["year", "orders"], [[2024, 10], [2025, 12]])["y"] == "orders"


# ---- AI path (model mocked: no network) ----
def test_ai_retry_after_refused_sql(monkeypatch):
    calls = []

    def fake(question, previous_error=None, system=None):
        calls.append(previous_error)
        return ("DROP TABLE orders", "bad") if previous_error is None else ("SELECT region, SUM(revenue) AS revenue FROM orders GROUP BY region", "ok")

    monkeypatch.setattr(llm, "provider", lambda: "gemini")
    monkeypatch.setattr(llm, "question_to_sql", fake)
    monkeypatch.setattr(llm, "summarise", lambda *a: "Summary.")
    a = pipeline.ask("revenue by region")
    assert a.engine == "ai" and len(calls) == 2 and calls[1] and a.summary == "Summary."


def test_ai_failure_falls_back_to_rules(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(llm, "provider", lambda: "gemini")
    monkeypatch.setattr(llm, "question_to_sql", boom)
    a = pipeline.ask("revenue by region")
    assert a.engine == "rules" and a.notes


# ---- API ----
def test_api():
    assert client.get("/api/status").status_code == 200
    g = client.get("/api/guide").json()
    assert "Pune" in g["lists"][0]["values"] and g["examples"]
    assert "customer_id" not in str(g) and "order_date" not in str(g)
    r = client.post("/api/ask", json={"question": "Return rate by category", "mode": "rules"})
    assert r.status_code == 200 and r.json()["chart"]["type"] == "bar"
    assert r.json()["labels"] == ["Category", "Return rate (%)"]
    assert client.post("/api/sql", json={"sql": "DELETE FROM orders"}).status_code == 400
    assert client.post("/api/sql", json={"sql": "SELECT COUNT(*) AS n FROM orders"}).json()["rows"][0][0] > 0
    assert client.post("/api/ask", json={"question": "", "mode": "rules"}).status_code == 400
    assert client.get("/").status_code == 200
