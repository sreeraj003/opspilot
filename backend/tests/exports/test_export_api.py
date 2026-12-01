"""Module 16 API tests: real executions, answers and charts on PostgreSQL, mocked company API and model."""

import csv
import io
import json
import logging
import os
import time
import uuid
from typing import Any

import pytest

from tests.exports.conftest import EXPORT_KEYS, EXPORT_POLICY, Exports
from tests.exports.helpers import pdf_text, workbook_rows

pytestmark = pytest.mark.postgres

SECRET_ROWS = [{"region": "Kerala", "revenue": 125000.5, "customer_email": "ceo@kerala.example"},
               {"region": "Goa", "revenue": None, "customer_email": "cfo@goa.example"}]


def _csv(body: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(body.decode("utf-8"))))


# --- generation and download ------------------------------------------------------------------------------------


def test_csv_xlsx_and_pdf_of_a_query_result(exports: Exports) -> None:
    _, headers, execution_id = exports.result()
    csv_job = exports.created(headers, source_type="query_result", format="csv", execution_id=execution_id)
    assert csv_job["status"] == "completed" and csv_job["processing_mode"] == "immediate"
    assert csv_job["row_count"] == 3 and csv_job["column_count"] == 2 and csv_job["downloadable"] is True
    assert csv_job["file_name"].startswith("opspilot-query-result-") and csv_job["file_name"].endswith(".csv")
    response = exports.download(csv_job["export_id"], headers)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store" and response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"].startswith(f"attachment; filename=\"{csv_job['file_name']}\"")
    assert _csv(response.content) == [["region", "revenue"], ["Kerala", "125000.5"], ["Goa", "42000"],
                                      ["Delhi", "18000"]]

    xlsx_job = exports.created(headers, source_type="query_result", format="xlsx", execution_id=execution_id)
    rows = workbook_rows(exports.download(xlsx_job["export_id"], headers).content)
    assert rows == [["region", "revenue"], ["Kerala", 125000.5], ["Goa", 42000], ["Delhi", 18000]]

    pdf_job = exports.created(headers, source_type="query_result", format="pdf", execution_id=execution_id)
    text = pdf_text(exports.download(pdf_job["export_id"], headers).content)
    assert "Which regions have the highest revenue?" in text and "125,000.5" in text and "Analyst" in text

    assert len(exports.files()) == 3
    names = {p.name for p in exports.files()}
    assert all(len(n.split(".")[0]) == 64 for n in names)  # random server-generated names only
    generated = exports.events("export_generated")
    assert len(generated) == 3 and all(e.details["bytes"] > 0 for e in generated)
    assert len(exports.events("export_downloaded")) == 3
    assert exports.g.ok(exports.job(csv_job["export_id"], headers))["download_count"] == 1


def test_answer_pdf_report_pdf_and_chart_png(exports: Exports) -> None:
    _, headers, execution_id = exports.result()
    answer_id = exports.answer_for(execution_id, headers)
    answer = exports.created(headers, source_type="answer", format="pdf", answer_id=answer_id)
    assert answer["execution_id"] == execution_id and answer["answer_id"] == answer_id
    text = pdf_text(exports.download(answer["export_id"], headers).content)
    assert "Kerala has the highest revenue at 125,000.50" in text and "Key metrics" in text
    assert "Result data" not in text  # an answer export carries the answer, not the table

    report = exports.created(headers, source_type="report", format="pdf", execution_id=execution_id)
    text = pdf_text(exports.download(report["export_id"], headers).content)
    for part in ("Which regions have the highest revenue?", "Answer", "Kerala leads", "Chart", "Result data", "Delhi"):
        assert part in text, part

    chart = exports.created(headers, source_type="visualization", format="png", execution_id=execution_id)
    response = exports.download(chart["export_id"], headers)
    assert response.headers["content-type"] == "image/png" and response.content.startswith(b"\x89PNG")

    config = exports.visuals(execution_id, headers)["visualizations"][0]
    saved = exports.g.ok(exports.save(execution_id, config, headers), 201)
    saved_pdf = exports.created(headers, source_type="visualization", format="pdf",
                                visualization_id=saved["visualization_id"])
    assert saved_pdf["visualization_id"] == saved["visualization_id"]
    assert pdf_text(exports.download(saved_pdf["export_id"], headers).content).startswith("Revenue by region")
    report = exports.created(headers, source_type="report", format="pdf", execution_id=execution_id,
                             visualization_ids=[saved["visualization_id"]],
                             report={"include_answer": False, "include_charts": True, "include_table": False})
    text = pdf_text(exports.download(report["export_id"], headers).content)
    assert "Revenue by region" in text and "Result data" not in text and "Kerala leads" not in text


def test_formats_must_suit_the_content(exports: Exports) -> None:
    _, headers, execution_id = exports.result()
    response = exports.create(headers, source_type="query_result", format="png", execution_id=execution_id)
    assert response.status_code == 422 and response.json()["error"]["code"] == "EXPORT_FORMAT_NOT_SUPPORTED"
    response = exports.create(headers, source_type="visualization", format="png", execution_id=execution_id,
                              chart_type="table")
    assert response.status_code == 422 and response.json()["error"]["code"] == "EXPORT_FORMAT_NOT_SUPPORTED"
    response = exports.create(headers, source_type="report", format="csv", execution_id=execution_id)
    assert response.status_code == 422


def test_requests_never_accept_rows_sql_or_paths(exports: Exports) -> None:
    _, headers, execution_id = exports.result()
    base = {"source_type": "query_result", "format": "csv", "execution_id": execution_id}
    for extra in ({"rows": [{"region": "Fake", "revenue": 1}]}, {"sql": "SELECT * FROM users"},
                  {"file_name": "../../etc/passwd"}, {"path": "/tmp/x"}):
        assert exports.create(headers, **base, **extra).status_code == 422
    assert exports.jobs() == []


def test_empty_result_and_missing_values(exports: Exports) -> None:
    _, headers, execution_id = exports.result([])
    job = exports.created(headers, source_type="query_result", format="csv", execution_id=execution_id)
    assert job["row_count"] == 0
    # The company API sent no rows, so it named no columns: the CSV is empty rather than invented headers.
    assert exports.download(job["export_id"], headers).content == b""
    pdf = exports.created(headers, source_type="query_result", format="pdf", execution_id=execution_id)
    assert "not the same as zero" in pdf_text(exports.download(pdf["export_id"], headers).content)
    _, headers, execution_id = exports.result([{"region": "Goa", "revenue": None}])
    xlsx = exports.created(headers, source_type="query_result", format="xlsx", execution_id=execution_id)
    assert workbook_rows(exports.download(xlsx["export_id"], headers).content)[1] == ["Goa", None]


# --- permissions ------------------------------------------------------------------------------------------------


def test_export_permission_is_separate_from_view_permission(exports: Exports) -> None:
    viewer = exports.exporter(keys=tuple(k for k in EXPORT_KEYS if k != "ai.sql.result.export"))
    _, headers, execution_id = exports.result(user=viewer)
    assert exports.g.ok(exports.g.get(f"/ai/sql/executions/{execution_id}", headers=headers))["delivery"] == "delivered"
    response = exports.create(headers, source_type="query_result", format="csv", execution_id=execution_id)
    assert response.status_code == 403 and response.json()["error"]["code"] == "EXPORT_PERMISSION_DENIED"
    denied = exports.events("export_denied")[0]
    assert denied.details["missing_permissions"] == ["ai.sql.result.export"] and denied.user_id == viewer[0]
    assert exports.g.ok(exports.g.get("/exports/options", headers=headers))["can_export"] is False
    assert exports.g.get("/exports", headers=headers).status_code == 403

    # The system permission without the data permission's export flag is not enough either.
    no_data_export = exports.exporter(policy={**EXPORT_POLICY, "allow_export": False})
    _, headers, execution_id = exports.result(user=no_data_export)
    response = exports.create(headers, source_type="query_result", format="xlsx", execution_id=execution_id)
    assert response.status_code == 403 and response.json()["error"]["code"] == "EXPORT_DATA_NOT_PERMITTED"
    assert exports.events("export_denied")[-1].details["reason"] == "data_export_not_allowed"
    assert exports.jobs() == [] and exports.files() == []

    # Answers and charts need their own permissions too.
    no_viz = exports.exporter(keys=tuple(k for k in EXPORT_KEYS if k != "ai.visualization.use"))
    _, headers, execution_id = exports.result(user=no_viz)
    response = exports.create(headers, source_type="visualization", format="png", execution_id=execution_id)
    assert response.status_code == 403
    options = exports.g.ok(exports.g.get("/exports/options", headers=headers))
    assert "visualization" not in [s["source_type"] for s in options["sources"]]
    # Even an administrator cannot export another user's execution: it is not theirs (404, never 403).
    assert exports.g.post("/exports", {"source_type": "query_result", "format": "csv",
                                       "execution_id": execution_id}).status_code == 404
    anonymous = exports.g.client.post("/api/v1/exports", json={"source_type": "query_result", "format": "csv",
                                                               "execution_id": execution_id})
    assert anonymous.status_code == 401


def test_hidden_columns_and_restricted_rows_are_never_exported(exports: Exports) -> None:
    _, headers, execution_id = exports.result(SECRET_ROWS)
    for fmt in ("csv", "xlsx", "pdf"):
        job = exports.created(headers, source_type="query_result", format=fmt, execution_id=execution_id)
        body = exports.download(job["export_id"], headers).content
        text = body.decode("utf-8") if fmt == "csv" else (
            json.dumps(workbook_rows(body)) if fmt == "xlsx" else pdf_text(body))
        assert "customer_email" not in text and "example" not in text
        assert job["column_count"] == 2
    # The query that produced the exported rows carried the user's row-level restriction.
    sql = exports.g.sql_requests()[-1].url.params.get("sql") or ""
    assert "Kerala" in sql
    report = exports.created(headers, source_type="report", format="pdf", execution_id=execution_id)
    assert "example" not in pdf_text(exports.download(report["export_id"], headers).content)


def test_other_users_cannot_export_or_download(exports: Exports) -> None:
    # Both users exist first: any permission change (even a new user's role) withholds earlier results, as in Module 12.
    other_id, other = exports.exporter()
    _, headers, execution_id = exports.result()
    answer_id = exports.answer_for(execution_id, headers)
    job = exports.created(headers, source_type="query_result", format="csv", execution_id=execution_id)
    for body in ({"source_type": "query_result", "format": "csv", "execution_id": execution_id},
                 {"source_type": "answer", "format": "pdf", "answer_id": answer_id},
                 {"source_type": "report", "format": "pdf", "execution_id": execution_id}):
        response = exports.create(other, **body)
        assert response.status_code == 404 and response.json()["error"]["code"] == "EXPORT_SOURCE_NOT_FOUND"
    export_id = job["export_id"]
    for response in (exports.download(export_id, other), exports.job(export_id, other),
                     exports.g.get(f"/exports/{export_id}/status", headers=other),
                     exports.g.post(f"/exports/{export_id}/cancel", None, headers=other)):
        assert response.status_code == 404 and response.json()["error"]["code"] == "EXPORT_NOT_FOUND"
        assert "Kerala" not in response.text
    assert exports.g.ok(exports.g.get("/exports", headers=other))["total"] == 0
    denied = exports.events("download_denied")
    assert denied[0].user_id == other_id and denied[0].details["reason"] == "not_found_or_not_owner"
    assert exports.download(export_id, headers).status_code == 200  # the owner still can


def test_permission_revocation_between_generation_and_download(exports: Exports) -> None:
    _, headers, execution_id = exports.result()
    job = exports.created(headers, source_type="query_result", format="xlsx", execution_id=execution_id)
    assert len(exports.files()) == 1
    exports.revoke_export()
    response = exports.download(job["export_id"], headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "EXPORT_ACCESS_REVOKED"
    assert exports.files() == []  # the file is deleted, not just hidden
    view = exports.g.ok(exports.job(job["export_id"], headers))
    assert view["status"] == "revoked" and view["downloadable"] is False
    assert exports.events("export_revoked") and exports.events("download_denied")
    assert exports.download(job["export_id"], headers).status_code == 403


def test_system_permission_removed_before_download(exports: Exports) -> None:
    user_id, headers, execution_id = exports.result()
    job = exports.created(headers, source_type="query_result", format="csv", execution_id=execution_id)
    exports.g.api.sql("DELETE FROM role_permissions WHERE permission_id = (SELECT id FROM permissions WHERE key = "
                      "'ai.sql.result.export') AND role_id IN (SELECT role_id FROM user_roles WHERE user_id = :u)",
                      u=user_id)
    exports.g.api.sql("UPDATE authorization_state SET revision = revision + 1")
    response = exports.download(job["export_id"], headers)
    assert response.status_code == 403 and response.json()["error"]["code"] == "EXPORT_PERMISSION_DENIED"
    assert exports.events("download_denied")[-1].details["missing_permissions"] == ["ai.sql.result.export"]


# --- expiry, ids, limits, background, cancel, cleanup --------------------------------------------------------------


def test_expired_exports_and_invalid_ids(exports: Exports) -> None:
    _, headers, execution_id = exports.result()
    job = exports.created(headers, source_type="query_result", format="csv", execution_id=execution_id)
    exports.clock.advance(25 * 3600)
    response = exports.download(job["export_id"], headers)
    assert response.status_code == 410 and response.json()["error"]["code"] == "EXPORT_EXPIRED"
    assert exports.files() == [] and exports.g.ok(exports.job(job["export_id"], headers))["status"] == "expired"
    assert exports.events("export_expired")
    assert exports.g.get("/exports/not-a-uuid/download", headers=headers).status_code == 422
    assert exports.g.get("/exports/..%2F..%2Fetc%2Fpasswd/download", headers=headers).status_code in (404, 422)
    response = exports.download(str(uuid.uuid4()), headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "EXPORT_NOT_FOUND"


def test_expired_result_rows_cannot_be_exported(exports: Exports) -> None:
    _, headers, execution_id = exports.result()
    exports.g.api.sql("UPDATE sql_query_result_payloads SET created_at = now() - interval '2 hours', "
                      "expires_at = now() - interval '1 minute' WHERE execution_id = :id", id=execution_id)
    response = exports.create(headers, source_type="query_result", format="csv", execution_id=execution_id)
    assert response.status_code == 409 and response.json()["error"]["code"] == "EXPORT_RESULT_EXPIRED"


def test_row_limit_is_enforced_before_generation(exports_factory: Any) -> None:
    exports = exports_factory(export_max_rows=2)
    _, headers, execution_id = exports.result()
    response = exports.create(headers, source_type="query_result", format="csv", execution_id=execution_id)
    assert response.status_code == 422 and response.json()["error"]["code"] == "EXPORT_TOO_MANY_ROWS"
    assert exports.jobs() == [] and exports.files() == []


def test_file_size_limit_fails_the_job_and_leaves_no_file(exports_factory: Any) -> None:
    exports = exports_factory(export_max_file_bytes=10_240)
    rows = [{"region": f"Region {i:04d} " + "x" * 40, "revenue": i} for i in range(400)]
    _, headers, execution_id = exports.result(rows)
    job = exports.created(headers, source_type="query_result", format="csv", execution_id=execution_id)
    assert job["status"] == "failed" and job["error"]["code"] == "EXPORT_FILE_TOO_LARGE"
    assert exports.files() == [] and exports.events("export_failed")[0].error_code == "EXPORT_FILE_TOO_LARGE"
    assert exports.download(job["export_id"], headers).status_code == 409


def test_large_exports_run_in_the_background(exports_factory: Any) -> None:
    exports = exports_factory(export_background_threshold_rows=1)
    _, headers, execution_id = exports.result()
    job = exports.created(headers, 202, source_type="query_result", format="xlsx", execution_id=execution_id)
    assert job["status"] in ("pending", "running") and job["processing_mode"] == "background"
    status = exports.wait(job["export_id"], headers)
    assert status["status"] == "completed" and status["downloadable"] is True
    assert workbook_rows(exports.download(job["export_id"], headers).content)[1] == ["Kerala", 125000.5]


def test_background_generation_rechecks_permissions_and_cancel(exports_factory: Any) -> None:
    exports = exports_factory(export_background_threshold_rows=0)
    runner = exports.g.api.client.app.state.export_runner  # type: ignore[attr-defined]
    queued: list[uuid.UUID] = []
    runner.submit = queued.append  # hold jobs so the test decides when they run
    _, headers, execution_id = exports.result()
    first = exports.created(headers, 202, source_type="query_result", format="csv", execution_id=execution_id)
    second = exports.created(headers, 202, source_type="query_result", format="pdf", execution_id=execution_id)
    cancelled = exports.g.ok(exports.g.post(f"/exports/{second['export_id']}/cancel", None, headers=headers))
    assert cancelled["status"] == "cancelled" and cancelled["cancellable"] is False
    response = exports.g.post(f"/exports/{second['export_id']}/cancel", None, headers=headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "EXPORT_NOT_CANCELLABLE"
    exports.revoke_export()
    for export_id in queued:
        exports.g.api.run(runner._run, export_id)
    failed = exports.g.ok(exports.job(first["export_id"], headers))
    assert failed["status"] == "failed" and failed["error"]["code"] in ("EXPORT_DATA_NOT_PERMITTED",
                                                                        "EXPORT_SOURCE_WITHHELD")
    assert exports.g.ok(exports.job(second["export_id"], headers))["status"] == "cancelled"
    assert exports.files() == [] and exports.events("export_cancelled")


def test_active_export_limit(exports_factory: Any) -> None:
    exports = exports_factory(export_background_threshold_rows=0, export_max_active_per_user=1)
    exports.g.api.client.app.state.export_runner.submit = lambda _id: None  # type: ignore[attr-defined]
    _, headers, execution_id = exports.result()
    exports.created(headers, 202, source_type="query_result", format="csv", execution_id=execution_id)
    response = exports.create(headers, source_type="query_result", format="csv", execution_id=execution_id)
    assert response.status_code == 429 and response.json()["error"]["code"] == "EXPORT_ACTIVE_LIMIT"


def test_cleanup_expires_files_ends_interrupted_jobs_and_removes_orphans(exports_factory: Any) -> None:
    exports = exports_factory(export_background_threshold_rows=0)
    exports.g.api.client.app.state.export_runner.submit = lambda _id: None  # type: ignore[attr-defined]
    _, headers, execution_id = exports.result()
    stuck = exports.created(headers, 202, source_type="query_result", format="csv", execution_id=execution_id)
    exports.g.api.sql("UPDATE export_jobs SET processing_mode = 'immediate' WHERE id = :id", id=stuck["export_id"])
    exports.g.api.client.app.state.export_runner.submit = None  # type: ignore[attr-defined]
    exports2 = exports  # same app: generate one completed export immediately
    exports2.g.api.sql("SELECT 1")
    orphan = exports.storage / f"{'a' * 64}.csv"
    exports.storage.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"left over")
    os.utime(orphan, (time.time() - 3600, time.time() - 3600))
    stray = exports.storage / "notes.txt"
    stray.write_text("not ours")
    exports.clock.advance(3600)
    result = exports.g.ok(exports.g.post("/exports/cleanup", None))
    assert result["failed_interrupted"] == 1 and result["files_deleted"] >= 1
    assert not orphan.exists() and stray.exists()  # only files with our naming pattern are touched
    view = exports.g.ok(exports.job(stuck["export_id"], headers))
    assert view["status"] == "failed" and view["error"]["code"] == "EXPORT_INTERRUPTED"
    _, member = exports.exporter()
    assert exports.g.post("/exports/cleanup", None, headers=member).status_code == 403


def test_cleanup_deletes_expired_files(exports: Exports) -> None:
    _, headers, execution_id = exports.result()
    exports.created(headers, source_type="query_result", format="csv", execution_id=execution_id)
    assert len(exports.files()) == 1
    exports.clock.advance(24 * 3600 + 60)
    result = exports.g.ok(exports.g.post("/exports/cleanup", None))
    assert result["expired"] == 1 and exports.files() == []


# --- configuration ------------------------------------------------------------------------------------------------


def test_admin_configuration(exports: Exports) -> None:
    config = exports.g.ok(exports.g.get("/exports/config"))
    assert config["values"]["retention_hours"] == 24 and config["customized"] is False
    _, member = exports.exporter()
    assert exports.g.get("/exports/config", headers=member).status_code == 403
    values = {**config["values"], "enabled_formats": ["csv", "pdf"], "retention_hours": 2}
    assert exports.g.put("/exports/config", values, headers=member).status_code == 403
    updated = exports.g.ok(exports.g.put("/exports/config", values))
    assert updated["customized"] is True and updated["values"]["enabled_formats"] == ["csv", "pdf"]
    assert exports.events("config_updated")[0].details["changed"] == ["enabled_formats", "retention_hours"]
    assert exports.g.put("/exports/config", {**values, "retention_hours": 0}).status_code == 422
    assert exports.g.put("/exports/config", {**values, "unknown": 1}).status_code == 422

    _, headers, execution_id = exports.result()
    response = exports.create(headers, source_type="query_result", format="xlsx", execution_id=execution_id)
    assert response.status_code == 422 and response.json()["error"]["code"] == "EXPORT_FORMAT_DISABLED"
    options = exports.g.ok(exports.g.get("/exports/options", headers=headers))
    assert next(s for s in options["sources"] if s["source_type"] == "query_result")["formats"] == ["csv", "pdf"]
    job = exports.created(headers, source_type="query_result", format="csv", execution_id=execution_id)
    assert job["expires_at"] is not None
    exports.clock.advance(3 * 3600)
    assert exports.download(job["export_id"], headers).status_code == 410  # the new 2-hour retention applies


# --- history and audit --------------------------------------------------------------------------------------------


def test_history_is_paginated_and_filtered(exports: Exports) -> None:
    _, headers, execution_id = exports.result()
    for fmt in ("csv", "xlsx", "pdf"):
        exports.created(headers, source_type="query_result", format=fmt, execution_id=execution_id)
    page = exports.g.ok(exports.g.get("/exports?limit=2", headers=headers))
    assert page["total"] == 3 and len(page["items"]) == 2 and page["items"][0]["format"] == "pdf"
    assert exports.g.ok(exports.g.get("/exports?format=csv", headers=headers))["total"] == 1
    assert exports.g.ok(exports.g.get("/exports?status=expired", headers=headers))["total"] == 0
    assert exports.g.get("/exports?status=bogus", headers=headers).status_code == 422


def test_audit_and_logs_hold_no_result_values(exports: Exports, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    _, headers, execution_id = exports.result(SECRET_ROWS)
    job = exports.created(headers, source_type="query_result", format="csv", execution_id=execution_id)
    exports.download(job["export_id"], headers)
    exports.revoke_export()
    exports.download(job["export_id"], headers)
    events = exports.events()
    kinds = [e.event_type for e in events]
    for kind in ("export_requested", "export_generated", "export_downloaded", "export_revoked", "download_denied"):
        assert kind in kinds
    stored = json.dumps([e.details for e in events]) + json.dumps([dict(r._mapping) for r in exports.jobs()],
                                                                 default=str)
    for secret in ("Kerala", "125000", "example", str(exports.storage)):
        assert secret not in stored
    logged = "\n".join(r.getMessage() + json.dumps(r.__dict__, default=str) for r in caplog.records
                       if r.name == "app.exports")
    assert "exports.generated" in logged
    for secret in ("Kerala", "125000", "example", str(exports.storage)):
        assert secret not in logged
