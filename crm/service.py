"""Single and bulk write paths for CRM interactions.

Both creation paths share one preparation routine, so the single write and the
bulk write can never drift apart. Bulk creation is atomic: every item is
prepared first, and the first failing item aborts the whole batch with 422 and
the item index in details.index; nothing is inserted.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from crm.config import Settings
from crm.errors import CrmError, ErrorCode
from crm.iam import MANAGE_PERMISSION, Principal
from crm.models import Interaction
from crm.repository import SqlRelationResolver
from crm.timeutil import Clock
from crm.validation.interaction import (
    assert_editable,
    clean_summary,
    normalize_occurred_at,
    prepare_write,
    validate_duration,
    validate_next_action,
    validate_relations,
    validate_summary_length,
    validate_type,
)

RELATION_FIELDS = ("company_id", "contact_id", "opportunity_id", "lead_id")


class InteractionService:
    def __init__(
        self,
        session: Session,
        settings: Settings,
        clock: Clock,
        resolver: SqlRelationResolver | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.clock = clock
        self.resolver = resolver or SqlRelationResolver(session)

    # -- creation ---------------------------------------------------------
    def create(self, payload: Mapping[str, Any], principal: Principal) -> Interaction:
        now = self.clock.now()
        prepared = self._prepare(payload, principal, now=now)
        row = Interaction(
            org_id=principal.org_id,
            site_id=payload.get("site_id") or principal.site_id,
            created_by=principal.agent_id,
            source=payload.get("source") or "manual",
            type=prepared.type,
            summary=prepared.summary,
            masked_count=prepared.masked_count,
            occurred_at=prepared.occurred_at,
            duration_minutes=prepared.duration_minutes,
            next_action=prepared.next_action,
            next_action_due=prepared.next_action_due,
            company_id=prepared.company_id,
            contact_id=prepared.contact_id,
            opportunity_id=prepared.opportunity_id,
            lead_id=prepared.lead_id,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def create_bulk(
        self, payloads: Sequence[Mapping[str, Any]], principal: Principal
    ) -> list[Interaction]:
        now = self.clock.now()
        prepared_rows = []
        for index, payload in enumerate(payloads):
            try:
                prepared_rows.append((payload, self._prepare(payload, principal, now=now)))
            except CrmError as exc:
                exc.details.setdefault("index", index)
                raise
        rows = [
            Interaction(
                org_id=principal.org_id,
                site_id=payload.get("site_id") or principal.site_id,
                created_by=principal.agent_id,
                source=payload.get("source") or "manual",
                type=prepared.type,
                summary=prepared.summary,
                masked_count=prepared.masked_count,
                occurred_at=prepared.occurred_at,
                duration_minutes=prepared.duration_minutes,
                next_action=prepared.next_action,
                next_action_due=prepared.next_action_due,
                company_id=prepared.company_id,
                contact_id=prepared.contact_id,
                opportunity_id=prepared.opportunity_id,
                lead_id=prepared.lead_id,
                created_at=now,
                updated_at=now,
            )
            for payload, prepared in prepared_rows
        ]
        self.session.add_all(rows)
        self.session.flush()
        return rows

    # -- update -----------------------------------------------------------
    def update(
        self, interaction_id: UUID, patch: Mapping[str, Any], principal: Principal
    ) -> Interaction:
        now = self.clock.now()
        row = self.get(interaction_id, principal)
        changes = dict(patch)
        assert_editable(
            created_at=row.created_at,
            now=now,
            edit_days=self.settings.edit_days,
            has_manage=principal.has(MANAGE_PERMISSION),
            source=row.source,
            summary_changing="summary" in changes,
        )
        tz = self.settings.tzinfo

        if "summary" in changes:
            text, masked = clean_summary(changes["summary"])
            validate_summary_length(
                text,
                min_len=self.settings.summary_min_len,
                max_len=self.settings.summary_max_len,
            )
            row.summary = text
            row.masked_count = masked

        if "type" in changes:
            row.type = validate_type(changes["type"])

        if "type" in changes or "duration_minutes" in changes:
            duration = changes.get("duration_minutes", row.duration_minutes)
            validate_duration(row.type, duration)
            row.duration_minutes = duration

        if "occurred_at" in changes:
            row.occurred_at = normalize_occurred_at(
                changes["occurred_at"],
                tz=tz,
                now=now,
                future_slack_minutes=self.settings.occurred_future_minutes,
                past_years=self.settings.occurred_past_years,
            )

        if {"next_action", "next_action_due", "occurred_at"} & changes.keys():
            merged_action = changes.get("next_action", row.next_action)
            merged_due = changes.get("next_action_due", row.next_action_due)
            action = validate_next_action(
                next_action=merged_action,
                next_action_due=merged_due,
                occurred_at_utc=row.occurred_at,
                tz=tz,
                max_days=self.settings.next_action_max_days,
            )
            row.next_action = action
            row.next_action_due = merged_due

        if set(RELATION_FIELDS) & changes.keys():
            merged = {field: changes.get(field, getattr(row, field)) for field in RELATION_FIELDS}
            validate_relations(
                resolver=self.resolver,
                org_id=principal.org_id,
                company_id=merged["company_id"],
                contact_id=merged["contact_id"],
                opportunity_id=merged["opportunity_id"],
                lead_id=merged["lead_id"],
            )
            for field, value in merged.items():
                setattr(row, field, value)

        if "site_id" in changes:
            row.site_id = changes["site_id"]

        row.updated_at = now
        self.session.flush()
        return row

    # -- read -------------------------------------------------------------
    def get(self, interaction_id: UUID, principal: Principal) -> Interaction:
        row = self.session.get(Interaction, interaction_id)
        if row is None or row.deleted_at is not None or row.org_id != principal.org_id:
            raise CrmError(
                ErrorCode.NOT_FOUND,
                404,
                "interaction not found",
                {"interaction_id": str(interaction_id)},
            )
        return row

    # -- shared preparation ----------------------------------------------
    def _prepare(
        self, payload: Mapping[str, Any], principal: Principal, *, now: datetime
    ):
        return prepare_write(
            itype=payload.get("type"),
            summary=payload.get("summary"),
            occurred_at=payload.get("occurred_at"),
            duration_minutes=payload.get("duration_minutes"),
            next_action=payload.get("next_action"),
            next_action_due=payload.get("next_action_due"),
            company_id=payload.get("company_id"),
            contact_id=payload.get("contact_id"),
            opportunity_id=payload.get("opportunity_id"),
            lead_id=payload.get("lead_id"),
            org_id=principal.org_id,
            resolver=self.resolver,
            tz=self.settings.tzinfo,
            now=now,
            future_slack_minutes=self.settings.occurred_future_minutes,
            past_years=self.settings.occurred_past_years,
            summary_min_len=self.settings.summary_min_len,
            summary_max_len=self.settings.summary_max_len,
            next_action_max_days=self.settings.next_action_max_days,
        )
