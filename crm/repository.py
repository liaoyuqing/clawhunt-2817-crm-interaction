"""SQLAlchemy implementation of the relation resolver protocol.

Lookups are organisation scoped and ignore soft deleted rows, so a foreign id
from another tenant behaves exactly like an unknown id.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from crm.models import Company, Contact, Lead, Opportunity


class SqlRelationResolver:
    def __init__(self, session: Session) -> None:
        self.session = session

    def company_exists(self, company_id: UUID, org_id: UUID) -> bool:
        stmt = select(Company.id).where(
            Company.id == company_id,
            Company.org_id == org_id,
            Company.deleted_at.is_(None),
        )
        return self.session.scalar(stmt) is not None

    def _linked_company(self, model, row_id: UUID, org_id: UUID) -> UUID | None:  # noqa: ANN001
        stmt = select(model.company_id).where(
            model.id == row_id,
            model.org_id == org_id,
            model.deleted_at.is_(None),
        )
        row = self.session.execute(stmt).first()
        if row is None:
            raise LookupError(model.__tablename__)
        return row[0]

    def contact_company(self, contact_id: UUID, org_id: UUID) -> UUID | None:
        return self._linked_company(Contact, contact_id, org_id)

    def opportunity_company(self, opportunity_id: UUID, org_id: UUID) -> UUID | None:
        return self._linked_company(Opportunity, opportunity_id, org_id)

    def lead_company(self, lead_id: UUID, org_id: UUID) -> UUID | None:
        return self._linked_company(Lead, lead_id, org_id)
