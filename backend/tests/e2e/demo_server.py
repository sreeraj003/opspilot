"""Run the real backend with a simulated AI provider and company GET API, for browser walkthroughs.

Not used by the test suite and never part of a deployment. It lets a person (or
a headless browser) click through the whole business-question workflow on a
development machine without an AI key or a company API:

    cd backend
    DATABASE_URL=postgresql+psycopg://... SECRET_KEY=... \\
    DEMO_ADMIN_PASSWORD='choose a long password' \\
        .venv/bin/python -m tests.e2e.demo_server

then start the frontend (``npm run dev``) and sign in as ``admin@example.com``.

* The company API is ``CompanySqlApi``: it really runs approved SQL on a small
  sample database (``sales.customers``, ``sales.orders``, ``sales.products``,
  ``hr.payroll``). Register the schema with ``tests/e2e/sample_schema.json`` and
  create a connector for ``https://company-backend.example.com`` with the
  path ``/api/sql/execute``, API key authentication and the key printed at start.
* The AI provider answers by recognising which OpsPilot component is asking: it
  interprets every question as "revenue by region", writes the matching SQL and
  explains the result with the values it was given.
"""

import asyncio
import json
import os
import re
from typing import Any

import httpx
import uvicorn

from app.core.config import Settings
from app.main import create_app
from app.repositories.user_repository import UserRepository
from tests.connectors.conftest import COMPANY_HOST, FakeDns
from tests.e2e.company_api import CompanySqlApi

COMPANY_KEY = "demo-company-api-key-000000000000"
ENCRYPTION_KEY = "ZGVtby1lbmNyeXB0aW9uLWtleS0zMi1ieXRlcy0hISE="

INTERPRETATION: dict[str, Any] = {
    "intent_type": "ranking", "normalized_question": "Which regions have the highest revenue?", "confidence": 0.9,
    "metrics": [{"concept": "revenue", "business_term": None, "table": "sales.orders", "column": "total_amount",
                 "aggregation": "sum"}],
    "dimensions": [{"concept": "region", "business_term": None, "table": "sales.customers", "column": "region",
                    "time_granularity": None}],
    "attributes": [], "filters": [], "time": None, "comparison": None, "time_granularity": None,
    "sorting": [{"target": "revenue", "direction": "desc"}], "limit": 5, "unmapped_concepts": [], "ambiguities": [],
    "assumptions": [], "business_context": None,
    "clarification": {"needed": False, "missing_information": [], "question": None},
}
SQL = {
    "status": "generated",
    "sql": "SELECT c.region, SUM(o.total_amount) AS revenue FROM sales.orders AS o JOIN sales.customers AS c "
           "ON o.customer_id = c.id GROUP BY c.region ORDER BY revenue DESC LIMIT 5",
    "referenced_tables": ["sales.orders", "sales.customers"],
    "referenced_columns": ["sales.orders.total_amount", "sales.customers.region"],
    "joins_used": [{"from": "sales.orders.customer_id", "to": "sales.customers.id"}],
    "assumptions": ["Revenue is the sum of order totals."], "explanation": "Sums order totals per region.",
    "clarification_question": None,
}


def _completion(content: str) -> httpx.Response:
    return httpx.Response(200, json={
        "id": "demo", "object": "chat.completion", "model": "demo/model",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
    })


def demo_provider(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/models"):
        return httpx.Response(200, json={"object": "list", "data": [{"id": "demo/model"}]})
    messages = json.loads(request.content)["messages"]
    system = messages[0]["content"]
    if "question-understanding component" in system:
        return _completion(json.dumps(INTERPRETATION))
    if "SQL generation component" in system:
        return _completion(json.dumps(SQL))
    if "business data explanation" in system:
        prompt = messages[-1]["content"]
        match = re.search(r'"region":\s*"([^"]+)"', prompt)
        region = match.group(1) if match else "The first region"
        return _completion(json.dumps({
            "status": "answered", "direct_answer": f"{region} has the highest revenue in your data.",
            "summary": "Revenue was summed per region you have access to.", "key_findings": [], "caveats": [],
        }))
    return _completion("OK")


def main() -> None:
    admin_password = os.environ["DEMO_ADMIN_PASSWORD"]
    settings = Settings(  # type: ignore[call-arg]
        app_env="development", nvidia_api_key="nvapi-demo-not-a-real-key-000000", nvidia_model="demo/model",
        connector_encryption_key=os.environ.get("CONNECTOR_ENCRYPTION_KEY", ENCRYPTION_KEY),
        connector_allowed_hosts=[COMPANY_HOST], ai_max_retries=0,
    )
    app = create_app(settings)
    app.state.ai_transport = httpx.MockTransport(demo_provider)
    app.state.connector_transport = httpx.MockTransport(CompanySqlApi(api_key=COMPANY_KEY))
    app.state.connector_policy.resolver = FakeDns()

    async def ensure_admin() -> None:
        from app.database.session import Database, create_engine_from_settings
        from app.services.password_service import PasswordService

        database = Database(create_engine_from_settings(settings))
        async with database.session() as session:
            users = UserRepository(session)
            if await users.get_by_email_for_update("admin@example.com") is None:
                await users.create(email="admin@example.com", username=None, full_name="Demo Administrator",
                                   password_hash=PasswordService().hash_unchecked(admin_password),
                                   is_active=True, is_superuser=True)
                await session.commit()
        await database.dispose()

    asyncio.run(ensure_admin())
    print(f"Company API key for the connector: {COMPANY_KEY}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()
