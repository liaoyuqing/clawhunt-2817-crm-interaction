"""Identity for the interaction endpoints: signed gateway headers.

Production (the default) trusts nothing that arrives unsigned. The API is
deployed behind the platform gateway, which authenticates the caller and then
forwards these headers:

  X-Org-Id             organisation id, required          (UUID)
  X-Agent-Id           calling agent / user id            (default: unknown)
  X-Site-Id            site id, optional                  (UUID)
  X-Permissions        comma separated permission codes   (crm.interaction.manage)
  X-Gateway-Timestamp  unix seconds, required             (part of the signature)
  X-Gateway-Signature  hex HMAC-SHA256(secret, payload)   required

The signed payload is the raw header values joined by newlines:

  org_id + "\n" + agent_id + "\n" + permissions + "\n" + timestamp

Because X-Permissions is inside the signature, a caller that rewrites the
header to grant itself crm.interaction.manage invalidates the signature and
gets AUTH_SIGNATURE_INVALID instead of an escalation. Verification order is
missing -> invalid -> expired; the timestamp may be at most
CRM_GATEWAY_SKEW_SECONDS (300 by default) away from the server clock.

CRM_AUTH_MODE=dev accepts bare headers for local tests and is never the
default; crm/app.py logs a one line warning when it is active.

Replacing this module with the real S2-IAM client is a one line change in
crm/app.py (the get_principal dependency); nothing else reads headers.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime
from typing import Mapping
from uuid import UUID

from crm.config import Settings
from crm.errors import CrmError, ErrorCode

MANAGE_PERMISSION = "crm.interaction.manage"
SIGNATURE_HEADER = "X-Gateway-Signature"
TIMESTAMP_HEADER = "X-Gateway-Timestamp"


@dataclass(frozen=True)
class Principal:
    agent_id: str
    org_id: UUID
    site_id: UUID | None = None
    permissions: frozenset[str] = frozenset()

    def has(self, permission: str) -> bool:
        return permission in self.permissions


def signature_payload(org_id: str, agent_id: str, permissions: str, timestamp: str) -> str:
    return "\n".join([org_id, agent_id, permissions, timestamp])


def sign_gateway_headers(
    secret: str,
    *,
    org_id: str,
    agent_id: str,
    permissions: str,
    timestamp: str,
) -> str:
    """Hex HMAC-SHA256 over the four signed header values (used by tests)."""
    body = signature_payload(org_id, agent_id, permissions, timestamp)
    return hmac.new(secret.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_gateway_signature(
    headers: Mapping[str, str],
    *,
    settings: Settings,
    now: datetime,
) -> None:
    """Reject unsigned, forged or stale identity headers in production mode."""
    if settings.dev_mode:
        return

    signature = (headers.get("x-gateway-signature") or "").strip()
    timestamp = (headers.get("x-gateway-timestamp") or "").strip()
    if not signature or not timestamp:
        missing = SIGNATURE_HEADER if not signature else TIMESTAMP_HEADER
        raise CrmError(
            ErrorCode.AUTH_SIGNATURE_MISSING,
            401,
            "signed gateway identity is required",
            {"header": missing, "auth_mode": settings.auth_mode},
        )

    org_raw = (headers.get("x-org-id") or "").strip()
    agent_raw = (headers.get("x-agent-id") or "unknown").strip() or "unknown"
    permissions_raw = (headers.get("x-permissions") or "").strip()
    expected = sign_gateway_headers(
        settings.gateway_secret or "",
        org_id=org_raw,
        agent_id=agent_raw,
        permissions=permissions_raw,
        timestamp=timestamp,
    )
    if not hmac.compare_digest(expected, signature.lower()):
        raise CrmError(
            ErrorCode.AUTH_SIGNATURE_INVALID,
            401,
            "gateway signature does not match the request headers",
            {
                "signed_fields": [
                    "X-Org-Id",
                    "X-Agent-Id",
                    "X-Permissions",
                    "X-Gateway-Timestamp",
                ]
            },
        )

    try:
        sent_at = int(timestamp)
    except ValueError as exc:
        raise CrmError(
            ErrorCode.AUTH_SIGNATURE_INVALID,
            401,
            "X-Gateway-Timestamp is not unix seconds",
            {"header": TIMESTAMP_HEADER},
        ) from exc
    skew = abs(int(now.timestamp()) - sent_at)
    if skew > settings.gateway_skew_seconds:
        raise CrmError(
            ErrorCode.AUTH_SIGNATURE_EXPIRED,
            401,
            "gateway timestamp is outside the accepted clock skew",
            {"skew_seconds": skew, "max_skew_seconds": settings.gateway_skew_seconds},
        )


def _uuid_or_401(raw: str | None, header: str, required: bool) -> UUID | None:
    if raw is None or not raw.strip():
        if required:
            raise CrmError(
                ErrorCode.UNAUTHENTICATED,
                401,
                "identity headers are missing",
                {"header": header},
            )
        return None
    try:
        return UUID(raw.strip())
    except ValueError as exc:
        raise CrmError(
            ErrorCode.UNAUTHENTICATED,
            401,
            "identity header is not a UUID",
            {"header": header},
        ) from exc


def principal_from_headers(
    headers: Mapping[str, str],
    *,
    settings: Settings,
    now: datetime,
) -> Principal:
    """Verify the gateway identity, then map it to a Principal."""
    verify_gateway_signature(headers, settings=settings, now=now)
    org_id = _uuid_or_401(headers.get("x-org-id"), "X-Org-Id", True)
    site_id = _uuid_or_401(headers.get("x-site-id"), "X-Site-Id", False)
    permissions = frozenset(
        part.strip() for part in (headers.get("x-permissions") or "").split(",") if part.strip()
    )
    return Principal(
        agent_id=(headers.get("x-agent-id") or "unknown").strip() or "unknown",
        org_id=org_id,  # type: ignore[arg-type]
        site_id=site_id,
        permissions=permissions,
    )
