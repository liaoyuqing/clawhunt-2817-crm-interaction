"""FastAPI wiring for the interaction endpoints.

The app is a thin adapter: identity stub -> service -> validation rules ->
database. Errors are rendered as one envelope:

    {"error": {"code": "...", "message": "...", "details": {...}}}

Run it with a database configured in CRM_DATABASE_URL:

    python -m crm

Tests build the app with their own engine and never touch the environment.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from fastapi import Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from crm import __version__
from crm.config import ConfigError, Settings
from crm.errors import CrmError, ErrorCode
from crm.iam import MANAGE_PERMISSION, Principal, principal_from_headers
from crm.schemas import (
    BulkCreateRequest,
    BulkCreateResponse,
    InteractionCreate,
    InteractionOut,
    InteractionUpdate,
)
from crm.service import InteractionService
from crm.timeutil import Clock, SystemClock


def create_app(
    *,
    settings: Settings | None = None,
    session_factory: sessionmaker | None = None,
    clock: Clock | None = None,
    engine=None,  # noqa: ANN001
    build_schema: bool = False,
) -> FastAPI:
    settings = settings or Settings.from_env()
    clock = clock or SystemClock()

    if settings.dev_mode:
        logging.getLogger("crm.auth").warning(
            "dev auth mode: bare identity headers are trusted; never run this mode in production"
        )

    if session_factory is None:
        if engine is None:
            if not settings.database_url:
                raise ConfigError(
                    "CRM_DATABASE_URL is not set; the app needs a SQLAlchemy database URL"
                )
            engine = create_engine(settings.database_url, pool_pre_ping=True, future=True)
        if build_schema:
            from crm.models import Base

            Base.metadata.create_all(engine)
        session_factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)

    app = FastAPI(title="CRM interaction validation", version=__version__)
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.clock = clock

    def get_session():
        session: Session = session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_principal(request: Request) -> Principal:
        return principal_from_headers(
            request.headers,
            settings=request.app.state.settings,
            now=request.app.state.clock.now(),
        )

    def get_service(request: Request, session: Session = Depends(get_session)) -> InteractionService:
        return InteractionService(session, request.app.state.settings, request.app.state.clock)

    @app.exception_handler(CrmError)
    async def handle_crm_error(request: Request, exc: CrmError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())

    @app.exception_handler(RequestValidationError)
    async def handle_schema_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": ErrorCode.REQUEST_INVALID,
                    "message": "request body or path failed schema validation",
                    "details": {"errors": jsonable_encoder(exc.errors())},
                }
            },
        )

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/v1/crm/interactions/meta/rules")
    def rules(request: Request) -> dict[str, Any]:
        current: Settings = request.app.state.settings
        return {
            "default_tz": current.default_tz,
            "edit_days": current.edit_days,
            "occurred_future_minutes": current.occurred_future_minutes,
            "occurred_past_years": current.occurred_past_years,
            "summary_length": [current.summary_min_len, current.summary_max_len],
            "next_action_max_days": current.next_action_max_days,
            "mask_token": "[已隐藏]",
            "interaction_types": ["call", "meeting", "email", "visit", "event", "wechat", "other"],
            "duration_required_types": ["call", "meeting"],
            "duration_forbidden_types": ["email"],
            "manage_permission": MANAGE_PERMISSION,
            "auth_mode": current.auth_mode,
            "auth_signed_headers": [
                "X-Org-Id",
                "X-Agent-Id",
                "X-Permissions",
                "X-Gateway-Timestamp",
            ],
            "error_codes": sorted(
                value
                for name, value in vars(ErrorCode).items()
                if not name.startswith("_") and isinstance(value, str)
            ),
        }

    @app.post("/api/v1/crm/interactions", status_code=201, response_model=InteractionOut)
    def create_interaction(
        payload: InteractionCreate,
        principal: Principal = Depends(get_principal),
        service: InteractionService = Depends(get_service),
    ) -> InteractionOut:
        row = service.create(payload.model_dump(), principal)
        return InteractionOut.model_validate(row)

    @app.post(
        "/api/v1/crm/interactions/bulk",
        status_code=201,
        response_model=BulkCreateResponse,
    )
    def create_interactions_bulk(
        payload: BulkCreateRequest,
        principal: Principal = Depends(get_principal),
        service: InteractionService = Depends(get_service),
    ) -> BulkCreateResponse:
        rows = service.create_bulk([item.model_dump() for item in payload.items], principal)
        return BulkCreateResponse(
            count=len(rows),
            masked_total=sum(row.masked_count for row in rows),
            items=[InteractionOut.model_validate(row) for row in rows],
        )

    @app.patch("/api/v1/crm/interactions/{interaction_id}", response_model=InteractionOut)
    def update_interaction(
        interaction_id: UUID,
        payload: InteractionUpdate,
        principal: Principal = Depends(get_principal),
        service: InteractionService = Depends(get_service),
    ) -> InteractionOut:
        row = service.update(
            interaction_id, payload.model_dump(exclude_unset=True), principal
        )
        return InteractionOut.model_validate(row)

    @app.get("/api/v1/crm/interactions/{interaction_id}", response_model=InteractionOut)
    def read_interaction(
        interaction_id: UUID,
        principal: Principal = Depends(get_principal),
        service: InteractionService = Depends(get_service),
    ) -> InteractionOut:
        return InteractionOut.model_validate(service.get(interaction_id, principal))

    return app
