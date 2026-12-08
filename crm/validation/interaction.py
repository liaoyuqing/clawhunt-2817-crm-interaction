"""Interaction field cleaning and consistency rules (order 2817).

The module is a plain library: it takes primitives plus a small resolver
protocol for the relation lookups, and either returns cleaned values or raises
CrmError from crm.errors. It imports no web framework and no ORM, which is what
makes the rule table unit-testable without a database.

Field order inside prepare_write is fixed and documented in README.md:
occurred_at range -> summary clean/length -> type -> duration -> next action ->
relations. The first failing rule wins, so a payload with several problems
reports the earliest one deterministically.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Protocol
from uuid import UUID

from crm.errors import CrmError, ErrorCode

MASK_TOKEN = "[已隐藏]"

INTERACTION_TYPES = ("call", "meeting", "email", "visit", "event", "wechat", "other")
REQUIRED_DURATION_TYPES = ("call", "meeting")
FORBIDDEN_DURATION_TYPES = ("email",)

# Unicode Cc control characters except the line feed, which stays as the
# paragraph separator. CR is folded into LF before this rule runs.
CONTROL_CHARS_RE = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")

# A blank line is exactly two line feeds. Three or more blank lines (that is
# four or more consecutive line feeds) collapse into exactly one blank line.
BLANK_LINE_RUN_RE = re.compile(r"\n{4,}")

# 18-digit resident identity number: area code, birth date, sequence, check
# character. Digit lookarounds stop the pattern from biting into longer runs.
ID_CARD_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)

# 16-19 digit bank card number.
BANK_CARD_RE = re.compile(r"(?<!\d)\d{16,19}(?!\d)")


class RelationResolver(Protocol):
    """Lookups needed by the consistency rules.

    Implementations must raise LookupError when the referenced row does not
    exist (or is soft deleted / outside the caller organisation) and return the
    linked company id (None when the row exists but is not linked to a
    company).
    """

    def company_exists(self, company_id: UUID, org_id: UUID) -> bool: ...

    def contact_company(self, contact_id: UUID, org_id: UUID) -> UUID | None: ...

    def opportunity_company(self, opportunity_id: UUID, org_id: UUID) -> UUID | None: ...

    def lead_company(self, lead_id: UUID, org_id: UUID) -> UUID | None: ...


@dataclass(frozen=True)
class PreparedWrite:
    """Values that are safe to persist, already cleaned and normalised."""

    type: str
    summary: str
    masked_count: int
    occurred_at: datetime
    duration_minutes: int | None
    next_action: str | None
    next_action_due: date | None
    company_id: UUID
    contact_id: UUID | None
    opportunity_id: UUID | None
    lead_id: UUID | None


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def shift_years(moment: datetime, years: int) -> datetime:
    """Whole calendar years; 29 February falls back to the 28th."""
    try:
        return moment.replace(year=moment.year + years)
    except ValueError:
        return moment.replace(year=moment.year + years, day=28)


def _coerce_datetime(value: Any, tz) -> datetime:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime(value.year, value.month, value.day)
    elif isinstance(value, str):
        raw = value.strip()
        if raw.endswith("Z") or raw.endswith("z"):
            raw = raw[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise CrmError(
                ErrorCode.OCCURRED_AT_OUT_OF_RANGE,
                422,
                "occurred_at is not an ISO 8601 datetime",
                {"occurred_at": str(value)},
            ) from exc
    else:
        raise CrmError(
            ErrorCode.OCCURRED_AT_OUT_OF_RANGE,
            422,
            "occurred_at must be a datetime or an ISO 8601 string",
            {"occurred_at": repr(value)},
        )
    if moment.tzinfo is None:
        # Naive input is business-local time, never UTC by accident.
        moment = moment.replace(tzinfo=tz)
    return moment.astimezone(timezone.utc)


def normalize_occurred_at(
    value: Any,
    *,
    tz,
    now: datetime,
    future_slack_minutes: int = 5,
    past_years: int = 3,
) -> datetime:
    """Return occurred_at as aware UTC, after the range check.

    Naive input is interpreted in tz (CRM_DEFAULT_TZ, Asia/Shanghai by
    default) and converted to UTC. The accepted window is
    [now - 3 calendar years, now + 5 minutes], inclusive on both ends;
    anything outside is 422 CRM_OCCURRED_AT_OUT_OF_RANGE.
    """
    if now.tzinfo is None:
        raise ValueError("normalize_occurred_at needs an aware 'now'")
    moment = _coerce_datetime(value, tz)
    upper = now + timedelta(minutes=future_slack_minutes)
    lower = shift_years(now, -past_years)
    if moment > upper or moment < lower:
        raise CrmError(
            ErrorCode.OCCURRED_AT_OUT_OF_RANGE,
            422,
            "occurred_at is outside the accepted range",
            {
                "occurred_at": _iso(moment),
                "lower_bound": _iso(lower),
                "upper_bound": _iso(upper),
                "future_slack_minutes": future_slack_minutes,
                "past_years": past_years,
            },
        )
    return moment


def clean_summary(raw: str) -> tuple[str, int]:
    """Clean a summary and count the masked segments.

    Rules, in order: normalize line endings; strip leading and trailing
    whitespace; drop control characters except LF; collapse three or more blank
    lines (four or more line feeds) into one blank line; mask 18-digit identity
    numbers; mask 16-19 digit bank card numbers in the already masked text (so
    one number is counted once).
    """
    if raw is None:
        raise CrmError(
            ErrorCode.SUMMARY_INVALID, 422, "summary is required", {"reason": "missing"}
        )
    if not isinstance(raw, str):
        raise CrmError(
            ErrorCode.SUMMARY_INVALID,
            422,
            "summary must be a string",
            {"reason": "not_a_string"},
        )
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = text.strip()
    text = CONTROL_CHARS_RE.sub("", text)
    text = BLANK_LINE_RUN_RE.sub("\n\n", text)
    text, id_hits = ID_CARD_RE.subn(MASK_TOKEN, text)
    text, card_hits = BANK_CARD_RE.subn(MASK_TOKEN, text)
    return text, id_hits + card_hits


def validate_summary_length(text: str, *, min_len: int = 1, max_len: int = 5000) -> None:
    length = len(text)
    if length < min_len:
        raise CrmError(
            ErrorCode.SUMMARY_INVALID,
            422,
            "summary is empty after cleaning",
            {"reason": "empty", "length": length, "min_length": min_len},
        )
    if length > max_len:
        raise CrmError(
            ErrorCode.SUMMARY_INVALID,
            422,
            "summary is longer than the limit after cleaning",
            {"reason": "too_long", "length": length, "max_length": max_len},
        )


def validate_type(itype: Any) -> str:
    if not isinstance(itype, str) or itype not in INTERACTION_TYPES:
        raise CrmError(
            ErrorCode.TYPE_INVALID,
            422,
            "type is not one of the supported interaction types",
            {"type": itype, "allowed": list(INTERACTION_TYPES)},
        )
    return itype


def validate_duration(itype: str, duration_minutes: int | None) -> None:
    """call/meeting must carry a duration; email must not; the rest are free."""
    if itype in REQUIRED_DURATION_TYPES and duration_minutes is None:
        raise CrmError(
            ErrorCode.DURATION_REQUIRED,
            422,
            "duration_minutes is required for this type",
            {"type": itype},
        )
    if itype in FORBIDDEN_DURATION_TYPES and duration_minutes is not None:
        raise CrmError(
            ErrorCode.DURATION_NOT_ALLOWED,
            422,
            "duration_minutes is not allowed for this type",
            {"type": itype, "duration_minutes": duration_minutes},
        )
    if duration_minutes is not None and duration_minutes < 1:
        raise CrmError(
            ErrorCode.DURATION_INVALID,
            422,
            "duration_minutes must be at least 1 when it is present",
            {"duration_minutes": duration_minutes},
        )


def validate_next_action(
    *,
    next_action: str | None,
    next_action_due: date | None,
    occurred_at_utc: datetime,
    tz,
    max_days: int = 180,
) -> str | None:
    """With a due date, next_action is mandatory and the date is bounded.

    The window is expressed in the business calendar (CRM_DEFAULT_TZ): from the
    calendar day of occurred_at through 180 days after that day, inclusive.
    """
    if next_action_due is None:
        return (next_action or "").strip() or None
    text = (next_action or "").strip()
    if not text:
        raise CrmError(
            ErrorCode.NEXT_ACTION_REQUIRED,
            422,
            "next_action is required when next_action_due is set",
            {"next_action_due": next_action_due.isoformat()},
        )
    local_day = occurred_at_utc.astimezone(tz).date()
    earliest = local_day
    latest = local_day + timedelta(days=max_days)
    if next_action_due < earliest or next_action_due > latest:
        raise CrmError(
            ErrorCode.NEXT_ACTION_OUT_OF_RANGE,
            422,
            "next_action_due is outside the accepted window",
            {
                "next_action_due": next_action_due.isoformat(),
                "earliest": earliest.isoformat(),
                "latest": latest.isoformat(),
                "max_days": max_days,
            },
        )
    return text


def validate_relations(
    *,
    resolver: RelationResolver,
    org_id: UUID,
    company_id: UUID,
    contact_id: UUID | None = None,
    opportunity_id: UUID | None = None,
    lead_id: UUID | None = None,
) -> None:
    """Every referenced object must exist and belong to the same company."""
    if not resolver.company_exists(company_id, org_id):
        raise CrmError(
            ErrorCode.RELATION_NOT_FOUND,
            422,
            "company_id does not reference a company of this organisation",
            {"field": "company_id", "company_id": str(company_id)},
        )

    if contact_id is not None:
        try:
            linked = resolver.contact_company(contact_id, org_id)
        except LookupError as exc:
            raise CrmError(
                ErrorCode.RELATION_NOT_FOUND,
                422,
                "contact_id does not reference a contact of this organisation",
                {"field": "contact_id", "contact_id": str(contact_id)},
            ) from exc
        if linked != company_id:
            raise CrmError(
                ErrorCode.RELATION_MISMATCH,
                422,
                "contact_id belongs to a different company than company_id",
                {
                    "field": "contact_id",
                    "contact_id": str(contact_id),
                    "company_id": str(company_id),
                    "contact_company_id": str(linked) if linked else None,
                },
            )

    if opportunity_id is not None:
        try:
            linked = resolver.opportunity_company(opportunity_id, org_id)
        except LookupError as exc:
            raise CrmError(
                ErrorCode.RELATION_NOT_FOUND,
                422,
                "opportunity_id does not reference an opportunity of this organisation",
                {"field": "opportunity_id", "opportunity_id": str(opportunity_id)},
            ) from exc
        if linked != company_id:
            raise CrmError(
                ErrorCode.RELATION_MISMATCH,
                422,
                "opportunity_id belongs to a different company than company_id",
                {
                    "field": "opportunity_id",
                    "opportunity_id": str(opportunity_id),
                    "company_id": str(company_id),
                    "opportunity_company_id": str(linked) if linked else None,
                },
            )

    if lead_id is not None:
        try:
            linked = resolver.lead_company(lead_id, org_id)
        except LookupError as exc:
            raise CrmError(
                ErrorCode.RELATION_NOT_FOUND,
                422,
                "lead_id does not reference a lead of this organisation",
                {"field": "lead_id", "lead_id": str(lead_id)},
            ) from exc
        # A lead that has not been converted to a company yet is acceptable.
        if linked is not None and linked != company_id:
            raise CrmError(
                ErrorCode.RELATION_MISMATCH,
                422,
                "lead_id belongs to a different company than company_id",
                {
                    "field": "lead_id",
                    "lead_id": str(lead_id),
                    "company_id": str(company_id),
                    "lead_company_id": str(linked),
                },
            )


def edit_deadline(created_at: datetime, edit_days: int) -> datetime:
    """Last instant at which an ordinary editor may still change the record."""
    return created_at + timedelta(days=edit_days)


def assert_editable(
    *,
    created_at: datetime,
    now: datetime,
    edit_days: int,
    has_manage: bool,
    source: str,
    summary_changing: bool,
) -> None:
    """Apply the edit window and the system-record rule.

    A holder of crm.interaction.manage is exempt from the edit window only; the
    immutable summary of a source=system record applies to everyone.
    """
    if source == "system" and summary_changing:
        raise CrmError(
            ErrorCode.SUMMARY_IMMUTABLE,
            409,
            "summary of a system-sourced interaction cannot be changed",
            {"source": source},
        )
    if has_manage:
        return
    deadline = edit_deadline(created_at, edit_days)
    if now > deadline:
        raise CrmError(
            ErrorCode.INTERACTION_LOCKED,
            409,
            "the edit window for this interaction has closed",
            {
                "created_at": _iso(created_at),
                "edit_days": edit_days,
                "locked_after": _iso(deadline),
            },
        )


def prepare_write(
    *,
    itype: Any,
    summary: Any,
    occurred_at: Any,
    duration_minutes: int | None,
    next_action: str | None,
    next_action_due: date | None,
    company_id: UUID,
    contact_id: UUID | None,
    opportunity_id: UUID | None,
    lead_id: UUID | None,
    org_id: UUID,
    resolver: RelationResolver,
    tz,
    now: datetime,
    future_slack_minutes: int = 5,
    past_years: int = 3,
    summary_min_len: int = 1,
    summary_max_len: int = 5000,
    next_action_max_days: int = 180,
) -> PreparedWrite:
    """Run every write rule once and return the values that may be stored."""
    moment = normalize_occurred_at(
        occurred_at,
        tz=tz,
        now=now,
        future_slack_minutes=future_slack_minutes,
        past_years=past_years,
    )
    text, masked_count = clean_summary(summary)
    validate_summary_length(text, min_len=summary_min_len, max_len=summary_max_len)
    itype = validate_type(itype)
    validate_duration(itype, duration_minutes)
    action = validate_next_action(
        next_action=next_action,
        next_action_due=next_action_due,
        occurred_at_utc=moment,
        tz=tz,
        max_days=next_action_max_days,
    )
    validate_relations(
        resolver=resolver,
        org_id=org_id,
        company_id=company_id,
        contact_id=contact_id,
        opportunity_id=opportunity_id,
        lead_id=lead_id,
    )
    return PreparedWrite(
        type=itype,
        summary=text,
        masked_count=masked_count,
        occurred_at=moment,
        duration_minutes=duration_minutes,
        next_action=action,
        next_action_due=next_action_due,
        company_id=company_id,
        contact_id=contact_id,
        opportunity_id=opportunity_id,
        lead_id=lead_id,
    )
