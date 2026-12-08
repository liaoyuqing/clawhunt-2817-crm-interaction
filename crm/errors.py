"""Error codes and the API error envelope used by the CRM interaction module."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ErrorCode:
    """Stable machine readable codes. The first six are given by the order."""

    OCCURRED_AT_OUT_OF_RANGE = "CRM_OCCURRED_AT_OUT_OF_RANGE"
    RELATION_MISMATCH = "CRM_RELATION_MISMATCH"
    INTERACTION_LOCKED = "CRM_INTERACTION_LOCKED"

    # Codes below are the module's own extension: the order states the HTTP
    # status for these cases but does not name a code, so a stable code is
    # added and documented in README.md (rule table, "error codes").
    SUMMARY_INVALID = "CRM_SUMMARY_INVALID"
    DURATION_REQUIRED = "CRM_DURATION_REQUIRED"
    DURATION_NOT_ALLOWED = "CRM_DURATION_NOT_ALLOWED"
    DURATION_INVALID = "CRM_DURATION_INVALID"
    NEXT_ACTION_REQUIRED = "CRM_NEXT_ACTION_REQUIRED"
    NEXT_ACTION_OUT_OF_RANGE = "CRM_NEXT_ACTION_OUT_OF_RANGE"
    RELATION_NOT_FOUND = "CRM_RELATION_NOT_FOUND"
    SUMMARY_IMMUTABLE = "CRM_SUMMARY_IMMUTABLE"
    TYPE_INVALID = "CRM_INTERACTION_TYPE_INVALID"
    NOT_FOUND = "CRM_INTERACTION_NOT_FOUND"
    UNAUTHENTICATED = "CRM_UNAUTHENTICATED"
    REQUEST_INVALID = "CRM_REQUEST_INVALID"

    # Signed gateway identity (see crm/iam.py): production mode refuses an
    # unsigned request instead of trusting bare X-Org-Id / X-Permissions.
    AUTH_SIGNATURE_MISSING = "AUTH_SIGNATURE_MISSING"
    AUTH_SIGNATURE_INVALID = "AUTH_SIGNATURE_INVALID"
    AUTH_SIGNATURE_EXPIRED = "AUTH_SIGNATURE_EXPIRED"


@dataclass
class CrmError(Exception):
    """A validation or state error that maps to one HTTP status and one code."""

    code: str
    status_code: int
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        Exception.__init__(self, f"{self.code}: {self.message}")

    def to_payload(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }
