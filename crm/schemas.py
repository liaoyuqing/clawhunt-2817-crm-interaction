"""Request and response models for the interaction endpoints.

Pydantic only checks shape here (types, required keys, unknown keys). All
business rules live in crm.validation.interaction, so a rule change never
touches the transport layer.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

InteractionSource = Literal["manual", "import", "system"]


class InteractionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(description="call | meeting | email | visit | event | wechat | other")
    summary: str
    occurred_at: datetime
    duration_minutes: int | None = None
    next_action: str | None = None
    next_action_due: date | None = None
    company_id: UUID
    contact_id: UUID | None = None
    opportunity_id: UUID | None = None
    lead_id: UUID | None = None
    site_id: UUID | None = None
    source: InteractionSource = "manual"


class InteractionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str | None = None
    summary: str | None = None
    occurred_at: datetime | None = None
    duration_minutes: int | None = None
    next_action: str | None = None
    next_action_due: date | None = None
    company_id: UUID | None = None
    contact_id: UUID | None = None
    opportunity_id: UUID | None = None
    lead_id: UUID | None = None
    site_id: UUID | None = None


class BulkCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[InteractionCreate] = Field(min_length=1, max_length=200)


class InteractionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    site_id: UUID | None
    company_id: UUID
    contact_id: UUID | None
    opportunity_id: UUID | None
    lead_id: UUID | None
    type: str
    summary: str
    masked_count: int
    occurred_at: datetime
    duration_minutes: int | None
    next_action: str | None
    next_action_due: date | None
    source: str
    created_by: str | None
    created_at: datetime
    updated_at: datetime


class BulkCreateResponse(BaseModel):
    count: int
    masked_total: int
    items: list[InteractionOut]
