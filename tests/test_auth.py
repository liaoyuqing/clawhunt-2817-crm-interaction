"""Security matrix for the signed gateway identity (default: production).

Production is the default auth mode, so a bare X-Org-Id / X-Permissions pair is
not an identity: it must carry an HMAC-SHA256 signature over the four signed
headers and a fresh timestamp. These tests pin the six matrix rows that also
appear in docs/checks/auth-matrix.log.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from crm.app import create_app
from crm.config import Settings
from crm.iam import MANAGE_PERMISSION, sign_gateway_headers
from crm.timeutil import FrozenClock
from tests.support import FROZEN_NOW, ORG_ID, headers, payload

API = "/api/v1/crm/interactions"
SECRET = secrets.token_hex(16)  # per run, never a committed credential


def signed_headers(
    *,
    secret: str = SECRET,
    permissions: str = "",
    timestamp: datetime | None = None,
    org_id=ORG_ID,
    agent_id: str = "agent-1863",
) -> dict[str, str]:
    moment = timestamp or FROZEN_NOW
    sent_at = str(int(moment.timestamp()))
    signature = sign_gateway_headers(
        secret,
        org_id=str(org_id),
        agent_id=agent_id,
        permissions=permissions,
        timestamp=sent_at,
    )
    return {
        "X-Agent-Id": agent_id,
        "X-Org-Id": str(org_id),
        "X-Permissions": permissions,
        "X-Gateway-Timestamp": sent_at,
        "X-Gateway-Signature": signature,
    }


@pytest.fixture
def prod_client(session_factory, clock, seeded):
    settings = Settings(auth_mode="production", gateway_secret=SECRET)
    app = create_app(settings=settings, session_factory=session_factory, clock=clock)
    with TestClient(app) as client:
        yield client


def test_default_mode_is_production_without_env(monkeypatch):
    monkeypatch.delenv("CRM_AUTH_MODE", raising=False)
    monkeypatch.delenv("CRM_GATEWAY_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        Settings.from_env()


def test_production_refuses_to_start_without_a_secret():
    with pytest.raises(RuntimeError):
        Settings(auth_mode="production")
    with pytest.raises(RuntimeError):
        Settings(auth_mode="production", gateway_secret="too-short")


def test_bare_headers_claiming_manage_are_rejected(prod_client):
    response = prod_client.post(API, json=payload(), headers=headers(MANAGE_PERMISSION))
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_SIGNATURE_MISSING"
    assert response.json()["error"]["details"]["header"] == "X-Gateway-Signature"


def test_forged_signature_is_rejected(prod_client):
    forged = signed_headers(secret="0" * 32)
    response = prod_client.post(API, json=payload(), headers=forged)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_SIGNATURE_INVALID"


def test_permission_tampering_after_signing_is_rejected(prod_client):
    tampered = signed_headers(permissions="crm.company.read")
    tampered["X-Permissions"] = MANAGE_PERMISSION  # self-grant after the signature
    response = prod_client.post(API, json=payload(), headers=tampered)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_SIGNATURE_INVALID"


def test_stale_timestamp_is_rejected(prod_client):
    old = signed_headers(timestamp=FROZEN_NOW - timedelta(hours=1))
    response = prod_client.post(API, json=payload(), headers=old)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_SIGNATURE_EXPIRED"
    assert response.json()["error"]["details"]["skew_seconds"] == 3600


def test_valid_signature_is_accepted(prod_client):
    response = prod_client.post(API, json=payload(), headers=signed_headers())
    assert response.status_code == 201


def test_signature_covers_org_id(prod_client):
    other = headers(MANAGE_PERMISSION, org_id=ORG_ID)
    other["X-Gateway-Timestamp"] = str(int(FROZEN_NOW.timestamp()))
    other["X-Gateway-Signature"] = hmac.new(
        SECRET.encode(),
        "\n".join([str(ORG_ID), "agent-1863", MANAGE_PERMISSION, other["X-Gateway-Timestamp"]]).encode(),
        hashlib.sha256,
    ).hexdigest()
    other["X-Org-Id"] = "11111111-1111-4111-8111-111111111112"  # swapped after signing
    response = prod_client.post(API, json=payload(), headers=other)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_SIGNATURE_INVALID"


def test_dev_mode_accepts_bare_headers(client, seeded):
    response = client.post(API, json=payload(), headers=headers())
    assert response.status_code == 201
