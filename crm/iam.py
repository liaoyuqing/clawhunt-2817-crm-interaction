"""Minimal identity stub for S2-IAM (order dependency, mocked on purpose).

In the integrated platform the principal comes from the S2-IAM token. Until
that service lands, this module reads three headers and maps them to a
Principal, so the write path can be exercised end to end:

  X-Agent-Id     calling agent / user id           (default: unknown)
  X-Org-Id       organisation id, required         (UUID)
  X-Site-Id      site id, optional                 (UUID)
  X-Permissions  comma separated permission codes  (crm.interaction.manage)

Replacing this stub with the real S2-IAM dependency is a one line change in
crm/app.py; nothing else in the module reads headers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping
from uuid import UUID

from crm.errors import CrmError, ErrorCode

MANAGE_PERMISSION = "crm.interaction.manage"


@dataclass(frozen=True)
class Principal:
    agent_id: str
    org_id: UUID
    site_id: UUID | None = None
    permissions: frozenset[str] = frozenset()

    def has(self, permission: str) -> bool:
        return permission in self.permissions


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


def principal_from_headers(headers: Mapping[str, str]) -> Principal:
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
