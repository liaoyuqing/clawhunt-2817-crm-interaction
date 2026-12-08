"""Security matrix for the gateway identity, as one log file.

Six rows, each a real request (or a real construction attempt) against the
production default. The log is what docs/checks/auth-matrix.log records:

    AUTH|case=bare_headers_claim_manage|expect=401 AUTH_SIGNATURE_MISSING|actual=401 AUTH_SIGNATURE_MISSING|PASS

Rows:
  1 bare_headers_claim_manage      bare X-Permissions=crm.interaction.manage is not an identity
  2 forged_signature               a signature made with another key is refused
  3 permission_tampered            signing as viewer then editing X-Permissions invalidates it
  4 stale_timestamp                a valid signature 1 hour old is refused (300s skew)
  5 missing_secret_fails_closed    production without a secret raises before serving
  6 dev_mode_bare_headers          CRM_AUTH_MODE=dev still accepts bare headers (local only)

Run:  python tools/auth_matrix.py [--log PATH]
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from datetime import timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from crm.app import create_app  # noqa: E402
from crm.config import Settings  # noqa: E402
from crm.iam import MANAGE_PERMISSION, sign_gateway_headers  # noqa: E402
from crm.models import Base  # noqa: E402
from crm.timeutil import FrozenClock  # noqa: E402
from tests.support import FROZEN_NOW, ORG_ID, headers, payload, seed_entities  # noqa: E402

API = "/api/v1/crm/interactions"
DEFAULT_LOG = REPO_ROOT / "docs" / "checks" / "auth-matrix.log"
SECRET = secrets.token_hex(16)  # generated per run, never committed


def signed_headers(*, secret: str = SECRET, permissions: str = "", timestamp=None) -> dict[str, str]:
    moment = timestamp or FROZEN_NOW
    sent_at = str(int(moment.timestamp()))
    return {
        "X-Agent-Id": "agent-1863",
        "X-Org-Id": str(ORG_ID),
        "X-Permissions": permissions,
        "X-Gateway-Timestamp": sent_at,
        "X-Gateway-Signature": sign_gateway_headers(
            secret,
            org_id=str(ORG_ID),
            agent_id="agent-1863",
            permissions=permissions,
            timestamp=sent_at,
        ),
    }


def build(settings: Settings):
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    seed_entities(factory)
    clock = FrozenClock(FROZEN_NOW)
    return TestClient(create_app(settings=settings, session_factory=factory, clock=clock)), engine


def describe(response) -> str:
    body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
    code = body.get("error", {}).get("code")
    return "status {}".format(response.status_code) + (" code {}".format(code) if code else "")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", default=str(DEFAULT_LOG))
    args = parser.parse_args()

    lines: list[str] = []
    failed = 0

    def emit(case: str, expected: str, actual: str) -> None:
        nonlocal failed
        ok = expected == actual
        failed += 0 if ok else 1
        line = "AUTH|case={}|expect={}|actual={}|{}".format(
            case, expected, actual, "PASS" if ok else "FAIL"
        )
        print(line)
        lines.append(line)

    production = Settings(auth_mode="production", gateway_secret=SECRET)
    client, engine = build(production)

    response = client.post(API, json=payload(), headers=headers(MANAGE_PERMISSION))
    emit(
        "bare_headers_claim_manage",
        "status 401 code AUTH_SIGNATURE_MISSING",
        describe(response),
    )

    response = client.post(API, json=payload(), headers=signed_headers(secret="0" * 32))
    emit("forged_signature", "status 401 code AUTH_SIGNATURE_INVALID", describe(response))

    tampered = signed_headers(permissions="crm.company.read")
    tampered["X-Permissions"] = MANAGE_PERMISSION
    response = client.post(API, json=payload(), headers=tampered)
    emit(
        "permission_tampered",
        "status 401 code AUTH_SIGNATURE_INVALID",
        describe(response),
    )

    old = signed_headers(timestamp=FROZEN_NOW - timedelta(hours=1))
    response = client.post(API, json=payload(), headers=old)
    emit("stale_timestamp", "status 401 code AUTH_SIGNATURE_EXPIRED", describe(response))

    saved_mode = os.environ.pop("CRM_AUTH_MODE", None)
    saved_secret = os.environ.pop("CRM_GATEWAY_SECRET", None)
    try:
        try:
            Settings.from_env()
            outcome = "started"
        except RuntimeError:
            outcome = "RuntimeError"
    finally:
        if saved_mode is not None:
            os.environ["CRM_AUTH_MODE"] = saved_mode
        if saved_secret is not None:
            os.environ["CRM_GATEWAY_SECRET"] = saved_secret
    emit("missing_secret_fails_closed", "RuntimeError", outcome)

    dev = build(Settings(auth_mode="dev"))[0]
    response = dev.post(API, json=payload(), headers=headers())
    emit("dev_mode_bare_headers", "status 201", describe(response))

    client.close()
    engine.dispose()

    print("AUTH_MATRIX: {}".format("PASS" if not failed else "FAIL"))
    print("ROWS={} FAILED={}".format(len(lines), failed))
    destination = Path(args.log)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
