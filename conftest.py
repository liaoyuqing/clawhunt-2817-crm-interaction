"""Pytest fixtures: a real database (SQLite by default, PostgreSQL 16 when the
CRM_TEST_PG_URL environment variable is set), a frozen clock and the app.

The same suite therefore runs unchanged on SQLite for speed and on PostgreSQL
16 to prove the timezone storage, which is what docs/checks records.
"""

from __future__ import annotations

import os

# Fixture downgrade: the suite runs in dev auth mode so bare identity headers are
# trusted. Production mode requires a signed gateway identity (crm/iam.py) and is
# exercised explicitly by tests/test_auth.py.
os.environ.setdefault("CRM_AUTH_MODE", "dev")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from crm.app import create_app
from crm.config import Settings
from crm.models import Base
from crm.timeutil import FrozenClock
from tests.support import FROZEN_NOW, seed_entities

PG_URL_ENV = "CRM_TEST_PG_URL"
PG_SCHEMA = "crm2817_test"


@pytest.fixture(scope="session")
def pg_engine():
    url = os.environ.get(PG_URL_ENV)
    if not url:
        yield None
        return
    admin = create_engine(url, future=True)
    with admin.begin() as connection:
        connection.execute(text("CREATE SCHEMA IF NOT EXISTS " + PG_SCHEMA))
    admin.dispose()
    engine = create_engine(
        url,
        future=True,
        pool_pre_ping=True,
        connect_args={"options": "-csearch_path=" + PG_SCHEMA},
    )
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()
    admin = create_engine(url, future=True)
    with admin.begin() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS " + PG_SCHEMA + " CASCADE"))
    admin.dispose()


@pytest.fixture
def engine(pg_engine):
    if pg_engine is not None:
        with pg_engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables):
                connection.execute(table.delete())
        yield pg_engine
        return
    sqlite_engine = create_engine(
        "sqlite+pysqlite://",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(sqlite_engine)
    yield sqlite_engine
    Base.metadata.drop_all(sqlite_engine)
    sqlite_engine.dispose()


@pytest.fixture
def session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@pytest.fixture
def clock():
    return FrozenClock(FROZEN_NOW)


@pytest.fixture
def settings():
    return Settings(auth_mode="dev")


@pytest.fixture
def app(settings, session_factory, clock):
    return create_app(settings=settings, session_factory=session_factory, clock=clock)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def seeded(session_factory):
    seed_entities(session_factory)
    return session_factory
