"""The existing module services a conversation turn orchestrates, built on one database session.

Used by the background runner (and by tests). Every service is constructed
exactly as the module's own request dependency builds it (``app.ai.dependencies``):
Module 09 understanding, Module 10 generation, Module 11 validation with an
**uncached** permission engine, Module 12 execution through the Module 07
connector service, Module 13 answers and Module 15 chart recommendations. The
conversation module adds no SQL, security, execution or answer logic of its own.
"""

from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.answers.services.answer_service import AnswerGenerationService
from app.ai.config.provider_config import ProviderConfigService
from app.ai.query_execution.services.execution_service import QueryExecutionService
from app.ai.services.llm_service import LLMService
from app.ai.services.usage_service import UsageService
from app.ai.sql_generation.services.generation_service import SQLGenerationService
from app.ai.sql_security.services.validation_service import SQLSecurityValidationService
from app.ai.understanding.services.terminology_service import TerminologyService
from app.ai.understanding.services.timezone_service import BusinessTimezoneService
from app.ai.understanding.services.understanding_service import QuestionUnderstandingService
from app.ai.visualizations.services.visualization_service import VisualizationService
from app.authorization.engine import AuthorizationEngine, EngineAuthorizationPolicy
from app.connectors.adapters.execution import ConnectorExecutionAdapter
from app.core.authorization import AuthorizationPolicy
from app.core.config import Settings
from app.core.rate_limit import RateLimiter
from app.schema_registry.validation import SchemaLimits
from app.services.connector_service import ConnectorService
from app.services.schema_registry_service import SchemaRegistryService


@dataclass
class PipelineServices:
    understanding: Any  # QuestionUnderstandingService
    generation: Any  # SQLGenerationService
    validation: Any  # SQLSecurityValidationService
    executions: Any  # QueryExecutionService
    answers: Any  # AnswerGenerationService
    visualizations: Any | None  # VisualizationService
    policy: AuthorizationPolicy
    limiter: RateLimiter | None
    settings: Settings


def build_pipeline_services(state: Any, settings: Settings, session: AsyncSession) -> PipelineServices:
    schemas = SchemaRegistryService(session, limits=SchemaLimits(
        max_tables=settings.schema_max_tables, max_columns_per_table=settings.schema_max_columns_per_table,
        max_relationships=settings.schema_max_relationships))
    terminology = TerminologyService(session, schemas)
    cache = getattr(state, "authorization_cache", None)
    llm = LLMService(configs=ProviderConfigService(settings), http=getattr(state, "ai_http", None),
                     usage=UsageService(session))
    understanding = QuestionUnderstandingService(
        session, settings=settings, llm=llm, terminology=terminology, engine=AuthorizationEngine(session, cache),
        timezone=BusinessTimezoneService(session, settings))
    generation = SQLGenerationService(session, settings=settings, llm=llm, terminology=terminology,
                                      engine=AuthorizationEngine(session, cache))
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
    answers = AnswerGenerationService(session, settings=settings, llm=llm, executions=executions,
                                      terminology=terminology)
    visualizations = VisualizationService(session, settings=settings, executions=executions, terminology=terminology,
                                          engine=AuthorizationEngine(session, cache))
    policy = EngineAuthorizationPolicy(getattr(state, "database", None), cache)
    return PipelineServices(understanding=understanding, generation=generation, validation=validation,
                            executions=executions, answers=answers, visualizations=visualizations, policy=policy,
                            limiter=getattr(state, "rate_limiter", None), settings=settings)
