"""HTTP level tests for the single write path (order 2817 AC1, AC2, AC3)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from crm.models import Interaction
from tests.support import (
    COMPANY_A,
    COMPANY_B,
    CONTACT_A,
    CONTACT_B,
    FAKE_BANK_CARD_16,
    FAKE_ID_CARD,
    FROZEN_NOW,
    LEAD_B,
    LEAD_FREE,
    OPP_A,
    OPP_B,
    ORG_ID,
    OTHER_ORG_ID,
    headers,
    payload,
)

URL = "/api/v1/crm/interactions"


def test_create_happy_path_strips_summary_and_returns_utc(client, seeded):
    response = client.post(URL, json=payload(), headers=headers())
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["summary"] == "电话沟通，确认续约意向。"
    assert body["occurred_at"] == "2026-12-08T03:30:00Z"
    assert body["masked_count"] == 0
    assert body["org_id"] == str(ORG_ID)
    assert body["source"] == "manual"
    assert body["created_by"] == "agent-1863"


# -- AC1 -------------------------------------------------------------------
@pytest.mark.parametrize(
    "offset,status",
    [
        (timedelta(minutes=4), 201),
        (timedelta(minutes=5), 201),
        (timedelta(minutes=5, seconds=1), 422),
        (timedelta(minutes=6), 422),
    ],
)
def test_ac1_future_boundary(client, seeded, offset, status):
    moment = (FROZEN_NOW + offset).isoformat().replace("+00:00", "Z")
    response = client.post(URL, json=payload(occurred_at=moment), headers=headers())
    assert response.status_code == status, response.text
    if status == 422:
        error = response.json()["error"]
        assert error["code"] == "CRM_OCCURRED_AT_OUT_OF_RANGE"
        assert error["details"]["upper_bound"] == "2026-12-08T12:05:00Z"


def test_ac1_past_boundary(client, seeded):
    too_old = datetime(2023, 12, 8, 11, 59, 59, tzinfo=timezone.utc)
    response = client.post(
        URL,
        json=payload(occurred_at=too_old.isoformat().replace("+00:00", "Z")),
        headers=headers(),
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_OCCURRED_AT_OUT_OF_RANGE"


def test_ac1_naive_input_is_shanghai_and_stored_as_utc(client, seeded, session_factory):
    response = client.post(
        URL, json=payload(occurred_at="2026-12-08T20:00:00"), headers=headers()
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["occurred_at"] == "2026-12-08T12:00:00Z"

    session = session_factory()
    try:
        stored = session.scalar(select(Interaction.occurred_at))
        assert stored == datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
        assert stored.tzinfo is not None
    finally:
        session.close()


def test_ac1_offset_input_is_converted_not_reinterpreted(client, seeded):
    response = client.post(
        URL, json=payload(occurred_at="2026-12-08T03:30:00-05:00"), headers=headers()
    )
    assert response.status_code == 201
    assert response.json()["occurred_at"] == "2026-12-08T08:30:00Z"


# -- AC2 -------------------------------------------------------------------
def test_ac2_id_card_and_bank_card_are_masked(client, seeded, session_factory):
    summary = "身份证 " + FAKE_ID_CARD + "，收款卡 " + FAKE_BANK_CARD_16 + "。"
    response = client.post(URL, json=payload(summary=summary), headers=headers())
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["masked_count"] == 2
    assert FAKE_ID_CARD not in body["summary"]
    assert FAKE_BANK_CARD_16 not in body["summary"]
    assert body["summary"] == "身份证 [已隐藏]，收款卡 [已隐藏]。"

    session = session_factory()
    try:
        row = session.scalar(select(Interaction))
        assert row.masked_count == 2
        assert row.summary == body["summary"]
    finally:
        session.close()


def test_ac2_masked_count_zero_when_nothing_to_mask(client, seeded):
    response = client.post(URL, json=payload(summary="普通纪要，无号码"), headers=headers())
    assert response.status_code == 201
    assert response.json()["masked_count"] == 0


def test_ac2_summary_over_limit_is_rejected(client, seeded):
    response = client.post(URL, json=payload(summary="字" * 5001), headers=headers())
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "CRM_SUMMARY_INVALID"
    assert error["details"]["reason"] == "too_long"


def test_ac2_summary_blank_is_rejected(client, seeded):
    response = client.post(URL, json=payload(summary=" \n\n "), headers=headers())
    assert response.status_code == 422
    assert response.json()["error"]["details"]["reason"] == "empty"


# -- AC3 -------------------------------------------------------------------
@pytest.mark.parametrize(
    "itype,duration,status,code",
    [
        ("call", None, 422, "CRM_DURATION_REQUIRED"),
        ("meeting", None, 422, "CRM_DURATION_REQUIRED"),
        ("call", 30, 201, None),
        ("meeting", 45, 201, None),
        ("email", 30, 422, "CRM_DURATION_NOT_ALLOWED"),
        ("email", None, 201, None),
        ("visit", None, 201, None),
        ("event", 90, 201, None),
        ("wechat", None, 201, None),
        ("other", 10, 201, None),
    ],
)
def test_ac3_duration_rules_over_http(client, seeded, itype, duration, status, code):
    body = payload(type=itype, duration_minutes=duration)
    response = client.post(URL, json=body, headers=headers())
    assert response.status_code == status, response.text
    if code is not None:
        assert response.json()["error"]["code"] == code


# -- next action -----------------------------------------------------------
def test_next_action_due_requires_action(client, seeded):
    response = client.post(
        URL,
        json=payload(next_action_due="2026-12-10", next_action=None),
        headers=headers(),
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_NEXT_ACTION_REQUIRED"


@pytest.mark.parametrize("due,status", [("2026-12-08", 201), ("2027-06-06", 201), ("2027-06-07", 422), ("2026-12-07", 422)])
def test_next_action_due_window(client, seeded, due, status):
    body = payload(next_action="寄送资料", next_action_due=due)
    response = client.post(URL, json=body, headers=headers())
    assert response.status_code == status, response.text
    if status == 422:
        assert response.json()["error"]["code"] == "CRM_NEXT_ACTION_OUT_OF_RANGE"


# -- relations -------------------------------------------------------------
@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"contact_id": str(CONTACT_B)}, "contact_id"),
        ({"opportunity_id": str(OPP_B)}, "opportunity_id"),
        ({"lead_id": str(LEAD_B)}, "lead_id"),
    ],
)
def test_relation_mismatch_over_http(client, seeded, overrides, field):
    response = client.post(URL, json=payload(**overrides), headers=headers())
    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == "CRM_RELATION_MISMATCH"
    assert error["details"]["field"] == field
    assert error["details"]["company_id"] == str(COMPANY_A)


def test_relation_consistent_full_set(client, seeded):
    body = payload(
        company_id=str(COMPANY_A),
        contact_id=str(CONTACT_A),
        opportunity_id=str(OPP_A),
        lead_id=str(LEAD_FREE),
    )
    response = client.post(URL, json=body, headers=headers())
    assert response.status_code == 201, response.text


def test_relation_unknown_contact(client, seeded):
    response = client.post(
        URL,
        json=payload(contact_id="eeeeeeee-0000-4000-8000-000000000001"),
        headers=headers(),
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_RELATION_NOT_FOUND"


def test_relation_other_organisation_is_invisible(client, seeded):
    response = client.post(
        URL, json=payload(company_id=str(COMPANY_B)), headers=headers(org_id=OTHER_ORG_ID)
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_RELATION_NOT_FOUND"


# -- transport level -------------------------------------------------------
def test_missing_identity_header_is_401(client, seeded):
    response = client.post(URL, json=payload())
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "CRM_UNAUTHENTICATED"


def test_unknown_field_is_rejected(client, seeded):
    response = client.post(URL, json=payload(unexpected="x"), headers=headers())
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_REQUEST_INVALID"


def test_unknown_type_over_http(client, seeded):
    response = client.post(URL, json=payload(type="phone"), headers=headers())
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_INTERACTION_TYPE_INVALID"


def test_read_back_and_cross_org_404(client, seeded):
    created = client.post(URL, json=payload(), headers=headers()).json()
    read = client.get(URL + "/" + created["id"], headers=headers())
    assert read.status_code == 200
    assert read.json()["id"] == created["id"]

    hidden = client.get(URL + "/" + created["id"], headers=headers(org_id=OTHER_ORG_ID))
    assert hidden.status_code == 404
    assert hidden.json()["error"]["code"] == "CRM_INTERACTION_NOT_FOUND"


def test_health_and_rules_endpoint(client):
    assert client.get("/healthz").json()["status"] == "ok"
    rules = client.get("/api/v1/crm/interactions/meta/rules").json()
    assert rules["default_tz"] == "Asia/Shanghai"
    assert rules["edit_days"] == 7
    assert rules["summary_length"] == [1, 5000]
    assert "CRM_RELATION_MISMATCH" in rules["error_codes"]
