# AI Business Intelligence Analyst

[![tests](https://github.com/sumitpachkore/ai-bi-analyst/actions/workflows/tests.yml/badge.svg)](https://github.com/sumitpachkore/ai-bi-analyst/actions/workflows/tests.yml)

Ask a question about business data in plain English and get back the SQL that answers it, a chart, and the key numbers.

```
"Which region had the highest revenue in 2025?"
  → SELECT o.region AS region, ROUND(SUM(o.revenue), 2) AS revenue FROM orders o
    WHERE strftime('%Y', o.order_date) = '2025' GROUP BY region ORDER BY revenue DESC LIMIT 500
  → bar chart + "Highest revenue: Delhi at ₹3,401,081 (23.7% of the total)."
```

## What it does

- **Question → SQL.** With a Gemini or OpenAI key, a model writes the query from the schema. Without one, a rule-based engine
  handles a fixed vocabulary (revenue, orders, units, returns, return rate, average order value, customers; by region, category,
  product, segment, month, quarter, year; filters for city, category, segment, year and month; top/bottom N).
- **Every query is checked before it runs.** `app/sql_guard.py` parses the SQL and allows only one `SELECT` (CTEs and joins are fine)
  over the known tables, blocks file and extension functions, and adds or caps the `LIMIT`. If the model's query is refused, it gets
  one retry with the reason; after that the rule engine answers instead.
- **The database can't be changed anyway.** Queries run on a read-only SQLite connection with an authoriser that denies anything but
  reading, and a 3-second time limit.
- **Charts are picked automatically:** a single number, a line for time series, or a bar for categories.
- **Insights are computed, not generated:** highest and lowest, share of total, change from first to last period, recent vs previous
  periods. With a model key, a short AI summary is added and labelled as such.
- **You can see and edit the SQL** and run your edited version through the same checks.
- **Scheduled reports:** `report.py` runs the questions in `reports.json` and writes a dated HTML report.

## Your own data: CSV upload

Click **Upload your CSV** and drop in a sales export (Excel, Tally, Vyapar, Shopify…), one row per sale or invoice line.

1. **Read and cleaned.** `app/csv_import.py` handles ₹ signs and Indian commas (`₹1,20,000.50`), `Rs.`, `(1,200)` and `500-` for
   negatives, day-first dates (`31/03/2025`, with month-first as a fallback), `;` or tab separators, blank lines, Excel's
   Windows encoding, and a "Total" / "Grand Total" row at the bottom (left out so it isn't counted twice). A few unreadable values
   in a number column are left out of totals and reported.
2. **Columns checked.** Each column is read as dates, numbers or text, and the app guesses what it is from its header: date,
   sale amount, quantity, unit price, invoice number, product, category, city/store, customer. The owner confirms or changes
   these on a "Check your columns" screen with a preview of the first rows.
3. **Asked.** Questions run against that file only. Each upload is its own SQLite file with one table, `sales`; the SQL check
   only allows that table, so a query can't reach the sample data or another upload. Without AI, a rule engine
   (`app/rules_upload.py`) answers from the confirmed columns; with AI, Gemini gets the column names, meanings and a few example
   values.
4. **Deleted.** Uploads are removed after 24 hours (`UPLOAD_TTL_HOURS`), at most 50 are kept (`MAX_STORED_UPLOADS`), and the
   owner can delete theirs at any time. With AI on, column names, a few example values and each answer's result rows go to
   Gemini; the page says so before upload. Use a paid Gemini key for real business data.

Limits: 10 MB, 200,000 rows, 50 columns, one file at a time. Try it with `samples/store_sales_example.csv` (made up; regenerate
with `python samples/make_example_csv.py`), also downloadable from the upload screen.

## Run it

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m app.db          # build the sample database (also done automatically on first start)
.venv\Scripts\uvicorn app.main:app --reload --port 8010
```

Open http://localhost:8010. API docs are at `/api/docs`.

To use Gemini: copy `.env.example` to `.env`, paste your key after `GEMINI_API_KEY=`, then check it and restart the server.
`.env` is git-ignored, so the key never reaches GitHub. Keys are read only on the server.

```powershell
Copy-Item .env.example .env      # then open .env and paste the key
.venv\Scripts\python -m app.llm   # one test request; prints OK or the reason it failed
```

Model calls are limited per address (`AI_REQUESTS_PER_MINUTE`, default 10); over the limit, the rule engine answers. If a model call
fails, the page says why and the rule engine answers instead.

## Scheduled reports

```powershell
.venv\Scripts\python report.py            # AI if a key is set, otherwise rules
.venv\Scripts\python report.py --rules    # never call the model
```

Every Monday at 09:00 with Windows Task Scheduler (run from the project folder):

```powershell
schtasks /Create /TN "BI weekly report" /SC WEEKLY /D MON /ST 09:00 /TR "cmd /c cd /d %CD% && .venv\Scripts\python report.py"
```

or with cron: `0 9 * * 1 cd /path/to/ai-bi-analyst && .venv/bin/python report.py`

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

Tests cover the validator (writes, multiple statements, PRAGMA, ATTACH, system tables, schema-qualified names, extension loading,
limits), the rule engine, chart choice and insight arithmetic, the AI retry and fallback paths (with the model mocked, so no network),
the API, and CSV upload (messy numbers and dates, column checks, forged or expired upload IDs, and each upload seeing
only its own table).

## Data

`data/sales.db` is synthetic, generated with a fixed seed by `app/db.py`: about 5,100 orders from January 2024 to December 2025 across
Pune, Mumbai, Bengaluru, Delhi and Hyderabad, with growth over time, a festive-season peak in October–November, and different return
rates per category. To use your own data, replace the database and update `SCHEMA` in `app/db.py`.

## Layout

```
app/db.py          sample data, schema description, read-only query runner
app/sql_guard.py   SELECT-only validator
app/rules.py       rule-based question → SQL
app/llm.py         optional Gemini / OpenAI calls
app/analyze.py     chart choice and computed insights
app/pipeline.py    question → SQL → rows → chart + insights
app/csv_import.py  reads and cleans uploaded CSVs, detects column types and meanings
app/datasets.py    sample vs uploaded data, per-upload storage, expiry
app/rules_upload.py rule-based question → SQL for uploaded files
app/main.py        FastAPI routes and static UI
static/            the web page (plain HTML, CSS, JS; charts drawn as SVG)
report.py          scheduled HTML report
tests/             pytest suite
```
