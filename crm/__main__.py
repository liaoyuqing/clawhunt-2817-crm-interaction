"""Run the service against a real database.

    CRM_DATABASE_URL=<connection string> python -m crm

Optional: CRM_HOST (bind address, defaults to the server default),
CRM_PORT (default 8080). The schema is created when missing, which is enough
for a demo or a clean test database.
"""

from __future__ import annotations

import os

import uvicorn
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from crm.app import create_app
from crm.config import Settings


def build_app():
    settings = Settings.from_env()
    if not settings.database_url:
        raise SystemExit("CRM_DATABASE_URL is required to run the service")
    engine = create_engine(settings.database_url, future=True, pool_pre_ping=True)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    return create_app(
        settings=settings,
        session_factory=factory,
        engine=engine,
        build_schema=True,
    )


def main() -> None:
    app = build_app()
    kwargs = {"port": int(os.environ.get("CRM_PORT", "8080"))}
    host = os.environ.get("CRM_HOST")
    if host:
        kwargs["host"] = host
    uvicorn.run(app, **kwargs)


if __name__ == "__main__":
    main()
