"""SQLAlchemy 2 models for the CRM objects this order touches.

Every business table carries the shared columns required by the platform:
id, org_id, site_id, created_at, created_by, updated_at, deleted_at.
Amounts are not part of this order, so no integer-cent column exists here.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from crm.dbtypes import UTCDateTime


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Declarative base; create_all() is enough for this module's tests."""


class IdMixin:
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)


class AuditMixin:
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class OrgMixin:
    org_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    site_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)


class Company(IdMixin, OrgMixin, AuditMixin, Base):
    __tablename__ = "crm_companies"

    name: Mapped[str] = mapped_column(String(200), nullable=False)


class Contact(IdMixin, OrgMixin, AuditMixin, Base):
    __tablename__ = "crm_contacts"

    company_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("crm_companies.id"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)


class Opportunity(IdMixin, OrgMixin, AuditMixin, Base):
    __tablename__ = "crm_opportunities"

    company_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("crm_companies.id"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)


class Lead(IdMixin, OrgMixin, AuditMixin, Base):
    __tablename__ = "crm_leads"

    # Null while the lead is not linked to a company yet.
    company_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("crm_companies.id"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)


class Interaction(IdMixin, OrgMixin, AuditMixin, Base):
    __tablename__ = "crm_interactions"
    __table_args__ = (
        CheckConstraint(
            "type IN ('call','meeting','email','visit','event','wechat','other')",
            name="ck_crm_interactions_type",
        ),
    )

    company_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("crm_companies.id"), nullable=False, index=True
    )
    contact_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("crm_contacts.id"), nullable=True
    )
    opportunity_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("crm_opportunities.id"), nullable=True
    )
    lead_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("crm_leads.id"), nullable=True
    )

    type: Mapped[str] = mapped_column(String(16), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    masked_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, index=True)
    duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_action: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_action_due: Mapped[date | None] = mapped_column(Date, nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
