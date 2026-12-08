"""PostgreSQL 16 checks; skipped unless CRM_TEST_PG_URL points at a database.

These tests exist because the order fixes the stack on PostgreSQL 16 with
timezone aware storage: they prove the column type, the round trip and that the
stored instant is really UTC, not just told to be.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from tests.support import FAKE_ID_CARD, headers, payload

pytestmark = pytest.mark.skipif(
    not os.environ.get("CRM_TEST_PG_URL"),
    reason=(
        "PG-only checks are skipped offline: timestamp with time zone storage and "
        "cross-database foreign key behaviour need a real PostgreSQL 16; set "
        "CRM_TEST_PG_URL to run them"
    ),
)

URL = "/api/v1/crm/interactions"


def test_pg16_type_and_utc_storage(client, seeded, engine):
    with engine.connect() as connection:
        version = connection.execute(text("select version()")).scalar()
        data_type = connection.execute(
            text(
                "select data_type from information_schema.columns "
                "where table_schema = current_schema() "
                "and table_name = 'crm_interactions' and column_name = 'occurred_at'"
            )
        ).scalar()
    assert version.startswith("PostgreSQL 16"), version
    assert data_type == "timestamp with time zone", data_type

    response = client.post(
        URL, json=payload(occurred_at="2026-12-08T20:00:00"), headers=headers()
    )
    assert response.status_code == 201, response.text
    assert response.json()["occurred_at"] == "2026-12-08T12:00:00Z"

    with engine.connect() as connection:
        # Pin the session time zone so the textual offset is deterministic
        # whatever the server default is; the instant check below is what
        # proves the value is stored as UTC.
        connection.execute(text("set time zone 'UTC'"))
        stored = connection.execute(
            text("select occurred_at from crm_interactions")
        ).scalar()
        offset = connection.execute(
            text("select to_char(occurred_at, 'OF') from crm_interactions")
        ).scalar()
    assert stored == datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    assert offset == "+00"
    print("pg_version=" + version.split(" on ")[0])
    print("occurred_at.data_type=" + data_type)
    print("stored=" + stored.isoformat())
    print("stored_offset=" + offset)


def test_pg16_masked_text_round_trip(client, seeded, engine):
    response = client.post(
        URL, json=payload(summary="证件 " + FAKE_ID_CARD), headers=headers()
    )
    assert response.status_code == 201, response.text
    with engine.connect() as connection:
        stored_summary, stored_count = connection.execute(
            text("select summary, masked_count from crm_interactions")
        ).first()
    assert "[已隐藏]" in stored_summary
    assert FAKE_ID_CARD not in stored_summary
    assert stored_count == 1
    print("stored_summary=" + stored_summary)
    print("stored_masked_count=" + str(stored_count))
