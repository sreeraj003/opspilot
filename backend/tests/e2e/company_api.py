"""A realistic mock of a company's external GET SQL API, for end-to-end tests.

The real product never connects to the company database: it sends approved SQL
to the company's own HTTP endpoint (``GET <path>?sql=...``, ``X-API-Key``
header) and reads a JSON envelope back. This mock behaves like such an
endpoint, without a network:

* it refuses requests without the expected API key (401) or without ``sql``;
* it accepts only ``GET`` and only a single read statement;
* it **really executes** the SQL it receives, transpiled from PostgreSQL to
  SQLite, against an in-memory sample database (``sales`` and ``hr``
  schemas), so tests see the rows the approved SQL actually selects. Row
  filters injected by the SQL guard therefore change the result, exactly as
  they would on the company database;
* it answers with the documented envelope
  ``{"success": true, "data": [...], "metadata": {"execution_time_ms": n}}``.

Use it as an ``httpx.MockTransport`` handler (``app.state.connector_transport``).
"""

import json
import sqlite3
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import httpx
import sqlglot

CUSTOMERS = [
    (1, "Anand Traders", "Kerala", "anand@example.com"),
    (2, "Beta Foods", "Kerala", "beta@example.com"),
    (3, "Coastal Retail", "Goa", "coastal@example.com"),
    (4, "Delhi Mart", "Delhi", "delhi@example.com"),
]
PRODUCTS = [(1, "Tea", "Beverages"), (2, "Coffee", "Beverages"), (3, "Rice", "Groceries")]
# (id, customer_id, product_id, total_amount, status, placed_at)
ORDERS = [
    (1, 1, 1, 1200.50, "paid", "2026-10-02T10:00:00+00:00"),
    (2, 1, 2, 800.00, "paid", "2026-10-15T10:00:00+00:00"),
    (3, 2, 3, 2500.25, "paid", "2026-11-03T10:00:00+00:00"),
    (4, 3, 1, 4000.00, "paid", "2026-11-04T10:00:00+00:00"),
    (5, 4, 2, 9999.99, "paid", "2026-11-05T10:00:00+00:00"),
    (6, 2, 1, 300.00, "deleted", "2026-11-06T10:00:00+00:00"),
]
PAYROLL = [(1, 150000.00), (2, 98000.00)]


def _database() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute("ATTACH DATABASE ':memory:' AS sales")
    db.execute("ATTACH DATABASE ':memory:' AS hr")
    db.executescript(
        """
        CREATE TABLE sales.customers (id INTEGER PRIMARY KEY, name TEXT, region TEXT, email TEXT);
        CREATE TABLE sales.products (id INTEGER PRIMARY KEY, name TEXT, category TEXT);
        CREATE TABLE sales.orders (id INTEGER PRIMARY KEY, customer_id INTEGER, product_id INTEGER,
                                   total_amount NUMERIC, status TEXT, placed_at TEXT);
        CREATE TABLE hr.payroll (id INTEGER PRIMARY KEY, salary NUMERIC);
        """
    )
    db.executemany("INSERT INTO sales.customers VALUES (?, ?, ?, ?)", CUSTOMERS)
    db.executemany("INSERT INTO sales.products VALUES (?, ?, ?)", PRODUCTS)
    db.executemany("INSERT INTO sales.orders VALUES (?, ?, ?, ?, ?, ?)", ORDERS)
    db.executemany("INSERT INTO hr.payroll VALUES (?, ?)", PAYROLL)
    return db


def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, float):
        return round(value, 2)
    return value


@dataclass
class CompanySqlApi:
    api_key: str
    path: str = "/api/sql/execute"
    requests: list[httpx.Request] = field(default_factory=list)
    executed_sql: list[str] = field(default_factory=list)
    db: sqlite3.Connection = field(default_factory=_database)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method != "GET":
            return self._error(405, "Only GET is supported.")
        if request.url.path != self.path:
            return self._error(404, "Not found.")
        if request.headers.get("x-api-key") != self.api_key:
            return self._error(401, "Invalid API key.")
        sql = request.url.params.get("sql")
        if not sql:
            return self._error(400, "The sql parameter is required.")
        try:
            statements = sqlglot.parse(sql, read="postgres")
        except sqlglot.errors.SqlglotError:
            return self._error(400, "SQL could not be parsed.")
        if len(statements) != 1 or not isinstance(statements[0], sqlglot.exp.Query):
            return self._error(400, "Exactly one SELECT statement is accepted.")
        sqlite_sql = statements[0].sql(dialect="sqlite")
        started = time.perf_counter()
        try:
            cursor = self.db.execute(sqlite_sql)
        except sqlite3.Error as exc:
            return self._error(400, f"Query failed: {exc}")
        columns = [d[0] for d in cursor.description or []]
        rows = [{c: _json_value(v) for c, v in zip(columns, row, strict=True)} for row in cursor.fetchall()]
        self.executed_sql.append(sql)
        elapsed = int((time.perf_counter() - started) * 1000)
        body = {"success": True, "data": rows, "metadata": {"execution_time_ms": elapsed, "row_count": len(rows)}}
        return httpx.Response(200, content=json.dumps(body).encode(), headers={"content-type": "application/json"})

    @staticmethod
    def _error(status: int, message: str) -> httpx.Response:
        body = {"success": False, "error": {"message": message}}
        return httpx.Response(status, content=json.dumps(body).encode(), headers={"content-type": "application/json"})

    def query_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if "opspilot_connection_test" not in str(r.url)]
