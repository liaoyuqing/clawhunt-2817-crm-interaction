"""Shared fixtures data, payload builders and a fake relation resolver.

Nothing here is random: every id and instant is fixed so an evidence log can be
compared line by line between runs.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from crm.validation.interaction import RelationResolver

# 2026-12-08 20:00:00 +08:00 == 2026-12-08T12:00:00Z
FROZEN_NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)
SHANGHAI_OFFSET = timedelta(hours=8)

ORG_ID = UUID("11111111-1111-4111-8111-111111111111")
OTHER_ORG_ID = UUID("11111111-1111-4111-8111-111111111112")

COMPANY_A = UUID("aaaaaaaa-0000-4000-8000-000000000001")
COMPANY_B = UUID("aaaaaaaa-0000-4000-8000-000000000002")

CONTACT_A = UUID("bbbbbbbb-0000-4000-8000-000000000001")
CONTACT_B = UUID("bbbbbbbb-0000-4000-8000-000000000002")

OPP_A = UUID("cccccccc-0000-4000-8000-000000000001")
OPP_B = UUID("cccccccc-0000-4000-8000-000000000002")

LEAD_A = UUID("dddddddd-0000-4000-8000-000000000001")
LEAD_B = UUID("dddddddd-0000-4000-8000-000000000002")
LEAD_FREE = UUID("dddddddd-0000-4000-8000-000000000003")

# Fictional, obviously fake personal data (no real person is described).
FAKE_ID_CARD = "110101199003072316"
FAKE_ID_CARD_X = "11010119900307231X"
FAKE_BANK_CARD_16 = "6222020000001234"
FAKE_BANK_CARD_19 = "6222020000001234567"


def headers(*permissions: str, org_id: UUID = ORG_ID, agent_id: str = "agent-1863") -> dict[str, str]:
    values = {"X-Agent-Id": agent_id, "X-Org-Id": str(org_id)}
    if permissions:
        values["X-Permissions"] = ",".join(permissions)
    return values


def payload(**overrides) -> dict:
    """A valid call interaction; override any field for a specific case."""
    base = {
        "type": "call",
        "summary": "  电话沟通，确认续约意向。  ",
        "occurred_at": "2026-12-08T11:30:00+08:00",
        "duration_minutes": 30,
        "company_id": str(COMPANY_A),
    }
    base.update(overrides)
    return base


def seed_entities(session_factory) -> None:
    """Insert two companies, their contacts, opportunities and three leads."""
    from crm.models import Company, Contact, Lead, Opportunity

    session = session_factory()
    created = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
    try:
        session.add_all(
            [
                Company(id=COMPANY_A, org_id=ORG_ID, name="虚构会员企业甲", created_at=created, updated_at=created),
                Company(id=COMPANY_B, org_id=ORG_ID, name="虚构会员企业乙", created_at=created, updated_at=created),
                Contact(id=CONTACT_A, org_id=ORG_ID, company_id=COMPANY_A, name="虚构联系人甲一", created_at=created, updated_at=created),
                Contact(id=CONTACT_B, org_id=ORG_ID, company_id=COMPANY_B, name="虚构联系人乙一", created_at=created, updated_at=created),
                Opportunity(id=OPP_A, org_id=ORG_ID, company_id=COMPANY_A, name="虚构商机甲", created_at=created, updated_at=created),
                Opportunity(id=OPP_B, org_id=ORG_ID, company_id=COMPANY_B, name="虚构商机乙", created_at=created, updated_at=created),
                Lead(id=LEAD_A, org_id=ORG_ID, company_id=COMPANY_A, name="虚构线索甲", created_at=created, updated_at=created),
                Lead(id=LEAD_B, org_id=ORG_ID, company_id=COMPANY_B, name="虚构线索乙", created_at=created, updated_at=created),
                Lead(id=LEAD_FREE, org_id=ORG_ID, company_id=None, name="虚构线索未关联", created_at=created, updated_at=created),
            ]
        )
        session.commit()
    finally:
        session.close()


class FakeResolver(RelationResolver):
    """In-memory resolver: dicts of id -> linked company id."""

    def __init__(self) -> None:
        self.companies = {COMPANY_A, COMPANY_B}
        self.contacts = {CONTACT_A: COMPANY_A, CONTACT_B: COMPANY_B}
        self.opportunities = {OPP_A: COMPANY_A, OPP_B: COMPANY_B}
        self.leads = {LEAD_A: COMPANY_A, LEAD_B: COMPANY_B, LEAD_FREE: None}

    def company_exists(self, company_id, org_id=ORG_ID) -> bool:
        return company_id in self.companies

    def contact_company(self, contact_id, org_id=ORG_ID):
        if contact_id not in self.contacts:
            raise LookupError("contact")
        return self.contacts[contact_id]

    def opportunity_company(self, opportunity_id, org_id=ORG_ID):
        if opportunity_id not in self.opportunities:
            raise LookupError("opportunity")
        return self.opportunities[opportunity_id]

    def lead_company(self, lead_id, org_id=ORG_ID):
        if lead_id not in self.leads:
            raise LookupError("lead")
        return self.leads[lead_id]
