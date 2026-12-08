"""HTTP level tests for the bulk write path: atomicity and per-item rules."""

from __future__ import annotations

from sqlalchemy import func, select

from crm.models import Interaction
from tests.support import (
    COMPANY_A,
    CONTACT_B,
    FAKE_BANK_CARD_16,
    FAKE_ID_CARD,
    OPP_B,
    headers,
    payload,
)

URL = "/api/v1/crm/interactions/bulk"


def count_rows(session_factory) -> int:
    session = session_factory()
    try:
        return session.scalar(select(func.count()).select_from(Interaction))
    finally:
        session.close()


def test_bulk_creates_every_item_and_totals_masks(client, seeded, session_factory):
    items = [
        payload(summary="批量一 " + FAKE_ID_CARD),
        payload(summary="批量二 " + FAKE_BANK_CARD_16, type="meeting", duration_minutes=45),
        payload(summary="批量三，无号码", type="email", duration_minutes=None),
    ]
    response = client.post(URL, json={"items": items}, headers=headers())
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["count"] == 3
    assert body["masked_total"] == 2
    assert [item["masked_count"] for item in body["items"]] == [1, 1, 0]
    assert sum(item["summary"].count("[已隐藏]") for item in body["items"]) == 2
    assert count_rows(session_factory) == 3


def test_bulk_type_error_in_second_item_aborts_whole_batch(client, seeded, session_factory):
    items = [
        payload(summary="第一条合法"),
        payload(summary="第二条缺时长", type="call", duration_minutes=None),
    ]
    response = client.post(URL, json={"items": items}, headers=headers())
    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == "CRM_DURATION_REQUIRED"
    assert error["details"]["index"] == 1
    assert count_rows(session_factory) == 0


def test_bulk_relation_error_in_third_item_reports_index(client, seeded, session_factory):
    items = [
        payload(summary="一"),
        payload(summary="二"),
        payload(summary="三", opportunity_id=str(OPP_B)),
    ]
    response = client.post(URL, json={"items": items}, headers=headers())
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "CRM_RELATION_MISMATCH"
    assert error["details"]["index"] == 2
    assert error["details"]["field"] == "opportunity_id"
    assert count_rows(session_factory) == 0


def test_bulk_time_error_aborts_batch(client, seeded, session_factory):
    items = [payload(occurred_at="2020-01-01T00:00:00Z")]
    response = client.post(URL, json={"items": items}, headers=headers())
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_OCCURRED_AT_OUT_OF_RANGE"
    assert count_rows(session_factory) == 0


def test_bulk_is_organisation_scoped(client, seeded, session_factory):
    from tests.support import OTHER_ORG_ID

    items = [payload(company_id=str(COMPANY_A))]
    response = client.post(URL, json={"items": items}, headers=headers(org_id=OTHER_ORG_ID))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_RELATION_NOT_FOUND"
    assert count_rows(session_factory) == 0


def test_bulk_rejects_empty_list(client, seeded):
    response = client.post(URL, json={"items": []}, headers=headers())
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_REQUEST_INVALID"


def test_bulk_rejects_more_than_200_items(client, seeded):
    items = [payload(summary="上限" + str(index)) for index in range(201)]
    response = client.post(URL, json={"items": items}, headers=headers())
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_REQUEST_INVALID"


def test_bulk_accepts_200_items(client, seeded, session_factory):
    items = [payload(summary="上限内" + str(index)) for index in range(200)]
    response = client.post(URL, json={"items": items}, headers=headers())
    assert response.status_code == 201, response.text
    assert response.json()["count"] == 200
    assert count_rows(session_factory) == 200


def test_bulk_contact_of_other_company_is_rejected(client, seeded, session_factory):
    items = [payload(summary="联系人越界", contact_id=str(CONTACT_B))]
    response = client.post(URL, json={"items": items}, headers=headers())
    assert response.status_code == 422
    assert response.json()["error"]["details"]["field"] == "contact_id"
    assert count_rows(session_factory) == 0
