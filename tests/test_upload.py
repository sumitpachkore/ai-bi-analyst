from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import datasets, pipeline
from app.csv_import import ImportProblem, detect_date_format, parse_number, read_csv
from app.main import app

EXAMPLE = Path(__file__).resolve().parent.parent / "samples" / "store_sales_example.csv"
client = TestClient(app)


@pytest.fixture(autouse=True)
def tmp_uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(datasets, "UPLOAD_DIR", tmp_path / "uploads")


def upload(raw: bytes, name="sales.csv"):
    return client.post("/api/datasets", files={"file": (name, raw, "text/csv")})


# ---- reading messy files ----
@pytest.mark.parametrize("text,value", [("₹1,20,000.50", 120000.5), ("Rs. 2,500", 2500), ("(1,200)", -1200), ("500-", -500), ("12%", 12), ("  42 ", 42)])
def test_numbers(text, value):
    assert parse_number(text) == value


def test_dates_day_first_then_month_first():
    assert detect_date_format(["01/04/2024", "15/04/2024"]) == "%d/%m/%Y"
    assert detect_date_format(["04/15/2024", "12/31/2024"]) == "%m/%d/%Y"
    assert detect_date_format(["hello", "world"]) is None


def test_read_messy_csv():
    raw = (
        "Bill No;Date;Branch;Product;Net Amount\n"
        "B1;31-03-2025;Pune;Tea;₹1,250.00\n"
        "\n"
        "B2;01-04-2025;Mumbai;Coffee;\"2,000\"\n"
        "B3;02-04-2025;Pune;Tea;oops\n"
        "Total;;;;3250\n"
    ).encode("utf-8")
    cols, rows, notes = read_csv(raw)
    by = {c["header"]: c for c in cols}
    assert by["Date"]["type"] == "date" and by["Date"]["role"] == "date"
    assert by["Net Amount"]["type"] == "number" and by["Net Amount"]["role"] == "revenue" and by["Net Amount"]["unreadable"] == 1
    assert by["Branch"]["role"] == "location" and by["Bill No"]["role"] == "order_id"
    assert len(rows) == 3 and rows[0][1] == "2025-03-31" and rows[1][4] == 2000.0
    assert notes  # the Total row was dropped


@pytest.mark.parametrize("raw,msg", [(b"", "empty"), (b"PK\x03\x04xxxx", "Excel"), (b"only\n1\n2\n", "one column"), (b"a,b\n", "No data rows")])
def test_bad_files(raw, msg):
    with pytest.raises(ImportProblem, match=msg):
        read_csv(raw)


# ---- the whole flow through the API ----
def test_upload_confirm_ask_delete():
    r = upload(EXAMPLE.read_bytes(), "store_sales_example.csv")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["rows"] == 1485 and not d["confirmed"] and len(d["preview"]) == 5
    roles = {c["name"]: c["role"] for c in d["columns"]}
    assert roles["amount"] == "revenue" and roles["invoice_date"] == "date"

    assert client.put(f"/api/datasets/{d['id']}/roles", json={"roles": roles}).json()["confirmed"]
    g = client.get(f"/api/guide?dataset={d['id']}").json()
    assert g["period"] == "1 Apr 2024 to 31 Mar 2025" and "Store" in g["breakdowns"]

    a = client.post("/api/ask", json={"question": "Total sales", "mode": "rules", "dataset": d["id"]}).json()
    assert a["rows"][0][0] == 26397446.0 and a["formats"] == ["money"]  # matches the file's own Grand Total row
    a = client.post("/api/ask", json={"question": "Which store had the highest amount?", "mode": "rules", "dataset": d["id"]}).json()
    assert a["labels"] == ["Store", "Amount"] and a["chart"]["type"] == "bar"

    # Each upload sees only its own table.
    r = client.post("/api/sql", json={"sql": "SELECT COUNT(*) FROM orders", "dataset": d["id"]})
    assert r.status_code == 400 and "Unknown table" in r.json()["detail"]

    assert client.delete(f"/api/datasets/{d['id']}").json()["deleted"]
    assert client.get(f"/api/guide?dataset={d['id']}").status_code == 404


def test_role_checks():
    d = upload(EXAMPLE.read_bytes()).json()
    url = f"/api/datasets/{d['id']}/roles"
    r = client.put(url, json={"roles": {"store": "revenue"}})
    assert r.status_code == 400 and "holds text" in r.json()["detail"]
    r = client.put(url, json={"roles": {"qty": "revenue", "amount": "revenue"}})
    assert r.status_code == 400 and "Only one column" in r.json()["detail"]
    assert client.put(url, json={"roles": {"nope": "revenue"}}).status_code == 400


def test_ids_cannot_reach_other_files():
    assert client.get("/api/guide?dataset=..%2F..%2Fsales").status_code == 404
    assert client.post("/api/ask", json={"question": "x", "dataset": "../../etc/passwd"}).status_code == 422
    assert client.get("/api/guide?dataset=AAAAAAAAAAAAAAAA").status_code == 404


def test_expired_uploads_are_removed():
    d = upload(EXAMPLE.read_bytes()).json()
    datasets.cleanup(now=10**12)
    assert client.get(f"/api/datasets/{d['id']}").status_code == 404


def test_ai_gets_upload_schema(monkeypatch):
    d = upload(EXAMPLE.read_bytes()).json()
    seen = {}

    def fake(question, previous_error=None, system=None):
        seen["system"] = system
        return 'SELECT store, SUM(amount) AS amount FROM sales GROUP BY store', "ok"

    from app import llm
    monkeypatch.setattr(llm, "provider", lambda: "gemini")
    monkeypatch.setattr(llm, "question_to_sql", fake)
    monkeypatch.setattr(llm, "summarise", lambda *a: "S.")
    a = pipeline.ask("sales by store", dataset=datasets.get(d["id"]))
    assert a.engine == "ai" and 'original header "Amount"' in seen["system"] and "TABLE sales" in seen["system"]
    assert "orders" not in seen["system"].split("Rules:")[0].replace("number of orders", "")


def test_example_download():
    r = client.get("/example.csv")
    assert r.status_code == 200 and r.text.startswith("Invoice No,")
