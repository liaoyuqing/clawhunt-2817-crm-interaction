"""HTTP level tests for the update path (order 2817 AC4 and the edit rules)."""

from __future__ import annotations

from datetime import timedelta

from tests.support import (
    COMPANY_A,
    COMPANY_B,
    CONTACT_A,
    CONTACT_B,
    FAKE_BANK_CARD_16,
    FAKE_ID_CARD,
    headers,
    payload,
)

URL = "/api/v1/crm/interactions"


def create(client, headers_value=None, **overrides) -> dict:
    response = client.post(
        URL, json=payload(**overrides), headers=headers_value or headers()
    )
    assert response.status_code == 201, response.text
    return response.json()


def patch(client, interaction_id: str, body: dict, headers_value=None):
    return client.patch(
        URL + "/" + interaction_id, json=body, headers=headers_value or headers()
    )


def test_update_inside_window_succeeds(client, seeded, clock):
    created = create(client)
    clock.advance(days=6, hours=23, minutes=59)
    response = patch(client, created["id"], {"summary": "  窗口内改写  "})
    assert response.status_code == 200, response.text
    assert response.json()["summary"] == "窗口内改写"


def test_update_at_exact_day_seven_still_succeeds(client, seeded, clock):
    created = create(client)
    clock.advance(days=7)
    response = patch(client, created["id"], {"summary": "第七天边界"})
    assert response.status_code == 200, response.text


def test_update_after_seven_days_is_locked(client, seeded, clock):
    created = create(client)
    clock.advance(days=7, seconds=1)
    response = patch(client, created["id"], {"summary": "超时改写"})
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "CRM_INTERACTION_LOCKED"
    assert error["details"]["edit_days"] == 7


def test_update_on_day_eight_is_locked(client, seeded, clock):
    created = create(client)
    clock.advance(days=8)
    response = patch(client, created["id"], {"duration_minutes": 60})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CRM_INTERACTION_LOCKED"


def test_manage_permission_ignores_the_window(client, seeded, clock):
    created = create(client)
    clock.advance(days=30)
    response = patch(
        client,
        created["id"],
        {"summary": "管理员改写"},
        headers_value=headers("crm.interaction.manage"),
    )
    assert response.status_code == 200, response.text
    assert response.json()["summary"] == "管理员改写"


def test_other_permission_does_not_open_the_window(client, seeded, clock):
    created = create(client)
    clock.advance(days=8)
    response = patch(
        client,
        created["id"],
        {"summary": "无关权限"},
        headers_value=headers("crm.company.read"),
    )
    assert response.status_code == 409


def test_system_summary_is_immutable(client, seeded, clock):
    created = create(client, source="system")
    response = patch(
        client,
        created["id"],
        {"summary": "系统纪要改写"},
        headers_value=headers("crm.interaction.manage"),
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "CRM_SUMMARY_IMMUTABLE"


def test_system_record_allows_other_fields(client, seeded):
    created = create(client, source="system")
    response = patch(client, created["id"], {"next_action": "安排回访"})
    assert response.status_code == 200, response.text
    assert response.json()["next_action"] == "安排回访"
    assert response.json()["summary"] == created["summary"]


def test_update_cleans_and_remasks_summary(client, seeded):
    created = create(client)
    new_summary = "  身份证 " + FAKE_ID_CARD + " 卡片 " + FAKE_BANK_CARD_16 + "  \n\n\n\n尾行  "
    response = patch(client, created["id"], {"summary": new_summary})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["masked_count"] == 2
    assert body["summary"] == "身份证 [已隐藏] 卡片 [已隐藏]  \n\n尾行"
    assert FAKE_ID_CARD not in body["summary"]


def test_update_clearing_summary_is_rejected(client, seeded):
    created = create(client)
    response = patch(client, created["id"], {"summary": "   "})
    assert response.status_code == 422
    assert response.json()["error"]["details"]["reason"] == "empty"


def test_update_occurred_at_out_of_range(client, seeded, clock):
    created = create(client)
    moment = (clock.now() + timedelta(minutes=6)).isoformat().replace("+00:00", "Z")
    response = patch(client, created["id"], {"occurred_at": moment})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_OCCURRED_AT_OUT_OF_RANGE"


def test_update_type_to_email_with_duration_is_rejected(client, seeded):
    created = create(client)
    response = patch(client, created["id"], {"type": "email"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_DURATION_NOT_ALLOWED"


def test_update_contact_across_companies_is_rejected(client, seeded):
    created = create(client, contact_id=str(CONTACT_A))
    response = patch(client, created["id"], {"contact_id": str(CONTACT_B)})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_RELATION_MISMATCH"


def test_update_company_without_moving_contact_is_rejected(client, seeded):
    created = create(client, contact_id=str(CONTACT_A))
    response = patch(
        client, created["id"], {"company_id": str(COMPANY_B)}
    )
    assert response.status_code == 422
    assert response.json()["error"]["details"]["field"] == "contact_id"


def test_update_next_action_due_window_is_enforced(client, seeded):
    created = create(client)
    response = patch(
        client,
        created["id"],
        {"next_action_due": "2027-06-07", "next_action": "越界日期"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_NEXT_ACTION_OUT_OF_RANGE"


def test_update_due_without_action_is_rejected(client, seeded):
    created = create(client)
    response = patch(client, created["id"], {"next_action_due": "2026-12-20"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_NEXT_ACTION_REQUIRED"


def test_update_clearing_next_action_pair_is_allowed(client, seeded):
    created = create(client, next_action="回访", next_action_due="2026-12-20")
    response = patch(
        client, created["id"], {"next_action": None, "next_action_due": None}
    )
    assert response.status_code == 200, response.text
    assert response.json()["next_action"] is None
    assert response.json()["next_action_due"] is None


def test_update_across_organisations_is_404(client, seeded):
    from tests.support import OTHER_ORG_ID

    created = create(client)
    response = patch(
        client,
        created["id"],
        {"summary": "越权改写"},
        headers_value=headers(org_id=OTHER_ORG_ID),
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "CRM_INTERACTION_NOT_FOUND"


def test_update_unknown_id_is_404(client, seeded):
    response = patch(
        client, "eeeeeeee-0000-4000-8000-000000000009", {"summary": "不存在"}
    )
    assert response.status_code == 404


def test_update_unknown_field_is_rejected(client, seeded):
    created = create(client)
    response = patch(client, created["id"], {"summary": "x", "owner": "someone"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CRM_REQUEST_INVALID"
