"""Builds an ``ExportService`` on a session from the application's shared state (Module 16).

Used by both the request dependency (``get_export_service``) and the background
runner, so a queued export is generated with exactly the same services (Module
12 execution service with the Module 11 guard on uncached permissions, Module 07
connector service, Module 04 policy) as one generated during a request.
"""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.query_execution.services.execution_service import QueryExecutionService
from app.ai.sql_security.services.validation_service import SQLSecurityValidationService
from app.ai.understanding.services.terminology_service import TerminologyService
from app.authorization.engine import AuthorizationEngine, EngineAuthorizationPolicy
from app.connectors.adapters.execution import ConnectorExecutionAdapter
from app.core.config import Settings
from app.exports.service import ExportService, JobSubmitter
from app.exports.storage import ExportStorage
from app.schema_registry.validation import SchemaLimits
from app.services.connector_service import ConnectorService
from app.services.schema_registry_service import SchemaRegistryService


def build_export_service(state: Any, settings: Settings, session: AsyncSession,
                         submit: JobSubmitter | None) -> ExportService:
    schemas = SchemaRegistryService(session, limits=SchemaLimits(
        max_tables=settings.schema_max_tables, max_columns_per_table=settings.schema_max_columns_per_table,
        max_relationships=settings.schema_max_relationships))
    terminology = TerminologyService(session, schemas)
    # The guard never uses the authorization cache: every decision is resolved from the database.
    validation = SQLSecurityValidationService(session, settings=settings, terminology=terminology,
                                              engine=AuthorizationEngine(session, None),
                                              clock=getattr(state, "sql_security_clock", None))
    http = getattr(state, "connector_http", None)
    authority = state.execution_authority
    adapter = ConnectorExecutionAdapter(http, authority) if http is not None and not http.is_closed else None
    connectors = ConnectorService(session, settings=settings, cipher=state.connector_cipher,
                                  policy=state.connector_policy, adapter=adapter, authority=authority)
    executions = QueryExecutionService(session, settings=settings, validation=validation, authority=authority,
                                       connectors=connectors)
    policy = EngineAuthorizationPolicy(getattr(state, "database", None), getattr(state, "authorization_cache", None))
    storage = getattr(state, "export_storage", None) or ExportStorage(settings.export_storage_dir or None)
    return ExportService(session, settings=settings, executions=executions, policy=policy, storage=storage,
                         submit=submit, clock=getattr(state, "export_clock", None))
