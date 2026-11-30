"""FastAPI dependency providers for the AI module.

Later modules obtain the LLM through ``LLMServiceDep`` and never construct a
provider themselves. Tests replace any of these via ``app.dependency_overrides``
or install a mock HTTP transport on ``app.state.ai_transport`` before startup.
"""

from typing import Annotated

import httpx
from fastapi import Depends, Request

from app.ai.answers.services.answer_service import AnswerGenerationService
from app.ai.config.provider_config import ProviderConfigService
from app.ai.query_execution.services.execution_service import QueryExecutionService
from app.ai.services.llm_service import LLMService
from app.ai.services.provider_admin_service import ProviderAdminService
from app.ai.services.usage_service import UsageService
from app.ai.sql_generation.services.generation_service import SQLGenerationService
from app.ai.sql_security.services.validation_service import SQLSecurityValidationService
from app.ai.understanding.services.terminology_service import TerminologyService
from app.ai.understanding.services.timezone_service import BusinessTimezoneService
from app.ai.understanding.services.understanding_service import QuestionUnderstandingService
from app.ai.visualizations.services.visualization_service import VisualizationService
from app.authorization.engine import AuthorizationEngine
from app.api.deps import AuthorizationEngineDep, ConnectorServiceDep, DbSessionDep, SchemaRegistryServiceDep, SettingsDep


def get_provider_config_service(settings: SettingsDep) -> ProviderConfigService:
    return ProviderConfigService(settings)


ProviderConfigServiceDep = Annotated[ProviderConfigService, Depends(get_provider_config_service)]


def get_ai_http_client(request: Request) -> httpx.AsyncClient | None:
    return getattr(request.app.state, "ai_http", None)


AIHttpClientDep = Annotated[httpx.AsyncClient | None, Depends(get_ai_http_client)]


def get_usage_service(session: DbSessionDep) -> UsageService:
    return UsageService(session)


UsageServiceDep = Annotated[UsageService, Depends(get_usage_service)]


def get_llm_service(configs: ProviderConfigServiceDep, http: AIHttpClientDep, usage: UsageServiceDep) -> LLMService:
    return LLMService(configs=configs, http=http, usage=usage)


LLMServiceDep = Annotated[LLMService, Depends(get_llm_service)]


def get_provider_admin_service(
    session: DbSessionDep, configs: ProviderConfigServiceDep, llm: LLMServiceDep, usage: UsageServiceDep
) -> ProviderAdminService:
    return ProviderAdminService(session, configs=configs, llm=llm, usage=usage)


ProviderAdminServiceDep = Annotated[ProviderAdminService, Depends(get_provider_admin_service)]


# --- question understanding and business terminology (Module 09) ------------------------------------------


def get_terminology_service(session: DbSessionDep, schemas: SchemaRegistryServiceDep) -> TerminologyService:
    return TerminologyService(session, schemas)


TerminologyServiceDep = Annotated[TerminologyService, Depends(get_terminology_service)]


def get_business_timezone_service(session: DbSessionDep, settings: SettingsDep) -> BusinessTimezoneService:
    return BusinessTimezoneService(session, settings)


def get_question_understanding_service(
    session: DbSessionDep,
    settings: SettingsDep,
    llm: LLMServiceDep,
    terminology: TerminologyServiceDep,
    engine: AuthorizationEngineDep,
    timezone: Annotated[BusinessTimezoneService, Depends(get_business_timezone_service)],
) -> QuestionUnderstandingService:
    return QuestionUnderstandingService(
        session, settings=settings, llm=llm, terminology=terminology, engine=engine, timezone=timezone
    )


QuestionUnderstandingServiceDep = Annotated[QuestionUnderstandingService, Depends(get_question_understanding_service)]


# --- SQL generation (Module 10) ----------------------------------------------------------------------------


def get_sql_generation_service(
    session: DbSessionDep,
    settings: SettingsDep,
    llm: LLMServiceDep,
    terminology: TerminologyServiceDep,
    engine: AuthorizationEngineDep,
) -> SQLGenerationService:
    return SQLGenerationService(session, settings=settings, llm=llm, terminology=terminology, engine=engine)


SQLGenerationServiceDep = Annotated[SQLGenerationService, Depends(get_sql_generation_service)]


# --- SQL security and execution guard (Module 11) ----------------------------------------------------------


def get_sql_security_service(
    request: Request,
    session: DbSessionDep,
    settings: SettingsDep,
    terminology: TerminologyServiceDep,
) -> SQLSecurityValidationService:
    # The guard never uses the authorization cache: every decision is resolved from the database.
    engine = AuthorizationEngine(session, None)
    # Tests may install ``app.state.sql_security_clock`` to move time forward (approval expiry).
    clock = getattr(request.app.state, "sql_security_clock", None)
    return SQLSecurityValidationService(session, settings=settings, terminology=terminology, engine=engine, clock=clock)


SQLSecurityServiceDep = Annotated[SQLSecurityValidationService, Depends(get_sql_security_service)]


# --- Query execution (Module 12) ------------------------------------------------------------------------


def get_query_execution_service(
    request: Request,
    session: DbSessionDep,
    settings: SettingsDep,
    security: SQLSecurityServiceDep,
    connectors: ConnectorServiceDep,
) -> QueryExecutionService:
    """Module 11's guard (uncached permissions) and Module 07's connector service, on the request's session."""
    return QueryExecutionService(
        session, settings=settings, validation=security, authority=request.app.state.execution_authority,
        connectors=connectors,
    )


QueryExecutionServiceDep = Annotated[QueryExecutionService, Depends(get_query_execution_service)]


# --- Answer generation (Module 13) ----------------------------------------------------------------------


def get_answer_generation_service(
    session: DbSessionDep,
    settings: SettingsDep,
    llm: LLMServiceDep,
    executions: QueryExecutionServiceDep,
    terminology: TerminologyServiceDep,
) -> AnswerGenerationService:
    """Module 12's execution service (delivery re-authorization), Module 08's LLM service, on the request's session."""
    return AnswerGenerationService(session, settings=settings, llm=llm, executions=executions, terminology=terminology)


AnswerGenerationServiceDep = Annotated[AnswerGenerationService, Depends(get_answer_generation_service)]


# --- Visualizations (Module 15) --------------------------------------------------------------------------


def get_visualization_service(
    session: DbSessionDep,
    settings: SettingsDep,
    executions: QueryExecutionServiceDep,
    terminology: TerminologyServiceDep,
    engine: AuthorizationEngineDep,
) -> VisualizationService:
    """Module 12's execution service (delivery re-authorization) and Module 04's engine (drill-down checks)."""
    return VisualizationService(session, settings=settings, executions=executions, terminology=terminology,
                                engine=engine)


VisualizationServiceDep = Annotated[VisualizationService, Depends(get_visualization_service)]
