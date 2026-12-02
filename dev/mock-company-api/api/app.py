"""Mock company GET SQL API for testing OpsPilot locally.

Implements the reference contract in docs/CONNECTORS.md:

    GET /api/sql/execute?sql=<url-encoded SELECT>
    X-API-Key: <key>

    200 {"success": true,  "data": [{...}, ...], "metadata": {"execution_time_ms": 12, "row_count": 3}}
    4xx {"success": false, "error": {"code": "SQL_REJECTED", "message": "..."}}

    GET /api/health   (same key)  ->  {"success": true, "data": [{"status": "ok"}]}

Only a single SELECT (or WITH ... SELECT) is accepted, and it runs in a
read-only transaction as a database role that has SELECT permission only.
SQL text is never written to the log.

Standard library plus psycopg 3. Settings come from environment variables:
MOCK_API_KEY, DATABASE_URL, MOCK_MAX_ROWS, PORT.
"""

from __future__ import annotations

import datetime as dt
import decimal
import hmac
import json
import logging
import os
import re
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import psycopg
from psycopg.rows import dict_row

API_KEY = os.environ.get("MOCK_API_KEY", "opspilot-mock-key-2026")
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://opspilot_reader:reader-local-only@db:5432/company"
)
MAX_ROWS = int(os.environ.get("MOCK_MAX_ROWS", "5000"))
PORT = int(os.environ.get("PORT", "8090"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("mock-company-api")

_COMMENTS = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
_STARTS_READ = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)
_WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|copy|call|do|vacuum|"
    r"reindex|cluster|lock|comment|refresh|set|reset|listen|notify|prepare|execute)\b",
    re.IGNORECASE,
)
_STRINGS = re.compile(r"'(?:[^']|'')*'")


def check_sql(sql: str) -> str | None:
    """Return an error code if the SQL is not a single read-only SELECT, else None."""
    if not sql or not sql.strip():
        return "SQL_MISSING"
    if len(sql) > 20000:
        return "SQL_TOO_LONG"
    body = _COMMENTS.sub(" ", sql).strip().rstrip(";").strip()
    without_strings = _STRINGS.sub("''", body)
    if ";" in without_strings:
        return "MULTIPLE_STATEMENTS"
    if not _STARTS_READ.match(without_strings):
        return "ONLY_SELECT_ALLOWED"
    if _WRITE_WORDS.search(without_strings):
        return "ONLY_SELECT_ALLOWED"
    return None


def to_json_value(value):
    if isinstance(value, decimal.Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, dt.timedelta):
        return value.total_seconds()
    return value


def run_query(sql: str) -> tuple[list[dict], bool]:
    with psycopg.connect(DATABASE_URL, row_factory=dict_row, autocommit=False) as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            cur.execute(sql.strip().rstrip(";"), prepare=False)
            if cur.description is None:
                return [], False
            rows = cur.fetchmany(MAX_ROWS + 1)
        conn.rollback()
    truncated = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    return [{k: to_json_value(v) for k, v in row.items()} for row in rows], truncated


class Handler(BaseHTTPRequestHandler):
    server_version = "MockCompanyAPI/1.0"
    sys_version = ""

    # The default handler logs the full request line, which contains the SQL.
    def log_request(self, code="-", size="-"):  # noqa: D401
        path = urlsplit(self.path).path
        log.info("%s %s -> %s (execution id %s)", self.command, path, code,
                 self.headers.get("X-OpsPilot-Execution-Id", "-"))

    def log_message(self, format, *args):  # noqa: A002
        pass

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _fail(self, status: int, code: str, message: str) -> None:
        # Query-level failures use HTTP 200 with "success": false, so OpsPilot reports
        # them as external_api_error with this code. 401 is kept for a wrong key.
        self._send(status, {"success": False, "error": {"code": code, "message": message}})

    def _authorized(self) -> bool:
        given = self.headers.get("X-API-Key", "")
        return hmac.compare_digest(given.encode(), API_KEY.encode())

    def do_GET(self) -> None:  # noqa: N802
        parts = urlsplit(self.path)
        if parts.path not in ("/api/sql/execute", "/api/health"):
            return self._fail(404, "NOT_FOUND", "Unknown path.")
        if not self._authorized():
            return self._fail(401, "UNAUTHORIZED", "Missing or wrong X-API-Key header.")

        if parts.path == "/api/health":
            try:
                run_query("SELECT 1 AS ok")
            except Exception:  # noqa: BLE001
                return self._fail(503, "DATABASE_UNAVAILABLE", "The database is not reachable.")
            return self._send(200, {"success": True, "data": [{"status": "ok"}]})

        params = parse_qs(parts.query, keep_blank_values=True)
        values = params.get("sql", [])
        if len(values) != 1:
            return self._fail(200, "SQL_MISSING", "Pass exactly one 'sql' query parameter.")
        sql = values[0]
        problem = check_sql(sql)
        if problem:
            return self._fail(200, problem, "Only a single read-only SELECT statement is accepted.")

        started = time.perf_counter()
        try:
            rows, truncated = run_query(sql)
        except psycopg.errors.QueryCanceled:
            return self._fail(200, "QUERY_TIMEOUT", "The query took too long.")
        except psycopg.errors.ReadOnlySqlTransaction:
            return self._fail(200, "ONLY_SELECT_ALLOWED", "The database refused a write.")
        except psycopg.errors.InsufficientPrivilege:
            return self._fail(200, "PERMISSION_DENIED", "The read-only account cannot read that.")
        except psycopg.OperationalError:
            return self._fail(200, "DATABASE_UNAVAILABLE", "The database is not reachable.")
        except psycopg.Error as exc:
            code = getattr(exc, "sqlstate", None) or "QUERY_ERROR"
            log.info("query failed with SQLSTATE %s", code)
            return self._fail(200, "QUERY_ERROR", f"The database rejected the query (SQLSTATE {code}).")
        elapsed = int((time.perf_counter() - started) * 1000)
        self._send(200, {
            "success": True,
            "data": rows,
            "metadata": {"execution_time_ms": elapsed, "row_count": len(rows), "truncated": truncated},
        })


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    log.info("Mock company API listening on port %s", PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
