"""Produce the per-AC evidence table from real HTTP calls.

Every row is one request against the FastAPI app with a frozen clock and a real
SQLite database, printed as:

    AC1|case=now_plus_4min|expect=status 201|actual=status 201|PASS

The same rows are written to docs/checks/ac-states.log in the five column form
(AC | item | expected | actual | evidence file). Exit code is 0 only when every
recorded row matches; on the first mismatch the exit code is 1.

Run:  python tools/ac_evidence.py [--only AC1] [--states PATH]
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, func, select, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from crm.app import create_app  # noqa: E402
from crm.config import Settings  # noqa: E402
from crm.models import Base, Interaction  # noqa: E402
from crm.timeutil import FrozenClock, shift_years  # noqa: E402
from tests.support import (  # noqa: E402
    COMPANY_A,
    CONTACT_A,
    CONTACT_B,
    FAKE_BANK_CARD_16,
    FAKE_ID_CARD,
    FAKE_ID_CARD_X,
    FROZEN_NOW,
    LEAD_B,
    LEAD_FREE,
    OPP_B,
    headers,
    payload,
    seed_entities,
)

API = "/api/v1/crm/interactions"
MANAGE = "crm.interaction.manage"


class Recorder:
    def __init__(self) -> None:
        self.rows: list[dict[str, str]] = []

    def record(self, ac: str, case: str, expected: str, actual: str) -> bool:
        ok = expected == actual
        self.rows.append(
            {"ac": ac, "case": case, "expected": expected, "actual": actual, "ok": ok}
        )
        print("{}|case={}|expect={}|actual={}|{}".format(
            ac, case, expected, actual, "PASS" if ok else "FAIL"
        ))
        return ok

    def status_of(self, response) -> str:
        body = response.json()
        if response.status_code >= 400:
            code = body.get("error", {}).get("code", "?")
            return "status {} code {}".format(response.status_code, code)
        return "status {}".format(response.status_code)


def build_harness():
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
    app = create_app(settings=Settings(auth_mode="dev"), session_factory=factory, clock=clock)
    return app, factory, clock, engine


def row_count(factory) -> int:
    session = factory()
    try:
        return session.scalar(select(func.count()).select_from(Interaction))
    finally:
        session.close()


def ac1(client, rec: Recorder, factory, engine) -> None:
    lower = shift_years(FROZEN_NOW, -3)
    for label, moment, expected in (
        ("now_plus_4min", FROZEN_NOW + timedelta(minutes=4), "status 201"),
        ("now_plus_5min", FROZEN_NOW + timedelta(minutes=5), "status 201"),
        ("now_plus_5min_1s", FROZEN_NOW + timedelta(minutes=5, seconds=1), "status 422 code CRM_OCCURRED_AT_OUT_OF_RANGE"),
        ("now_plus_6min", FROZEN_NOW + timedelta(minutes=6), "status 422 code CRM_OCCURRED_AT_OUT_OF_RANGE"),
        ("minus_3_calendar_years", lower, "status 201"),
        ("minus_3_calendar_years_1s", lower - timedelta(seconds=1), "status 422 code CRM_OCCURRED_AT_OUT_OF_RANGE"),
    ):
        response = client.post(
            API,
            json=payload(summary="时间边界 " + label, occurred_at=moment.isoformat().replace("+00:00", "Z")),
            headers=headers(),
        )
        rec.record("AC1", label, expected, rec.status_of(response))

    # Naive input: 20:00 in Asia/Shanghai must land as 12:00Z.
    response = client.post(
        API, json=payload(summary="时区换算", occurred_at="2026-12-08T20:00:00"), headers=headers()
    )
    body = response.json()
    rec.record("AC1", "naive_shanghai_20_00_to_utc", "2026-12-08T12:00:00Z", body.get("occurred_at", "?"))

    with engine.connect() as connection:
        raw = connection.execute(
            text("select occurred_at from crm_interactions where id = :id"),
            {"id": body["id"].replace("-", "")},
        ).scalar()
    rec.record("AC1", "db_raw_stored_wall_clock", "2026-12-08 12:00:00", str(raw)[:19])


def ac2(client, rec: Recorder) -> None:
    summary = "身份证 " + FAKE_ID_CARD + "，收款卡 " + FAKE_BANK_CARD_16 + "。"
    response = client.post(API, json=payload(summary=summary), headers=headers())
    body = response.json()
    rec.record("AC2", "id_and_bank_masked_count", "2", str(body.get("masked_count")))
    rec.record(
        "AC2",
        "masked_summary_text",
        "身份证 [已隐藏]，收款卡 [已隐藏]。",
        body.get("summary", "?"),
    )
    rec.record(
        "AC2",
        "raw_digits_left_in_summary",
        "no",
        "no" if body.get("summary", "").isdigit() is False and FAKE_ID_CARD not in body.get("summary", "") and FAKE_BANK_CARD_16 not in body.get("summary", "") else "yes",
    )
    # An 18 character ID ending in X cannot be caught by the 16..19 digit bank
    # rule, so this row isolates the ID rule: disabling it must turn this red.
    x_summary = client.post(
        API, json=payload(summary="证件号 " + FAKE_ID_CARD_X), headers=headers()
    ).json()
    rec.record("AC2", "id_card_with_x_masked", "证件号 [已隐藏]", x_summary.get("summary", "?"))

    repeated = client.post(
        API,
        json=payload(summary="两次 " + FAKE_ID_CARD + " / " + FAKE_ID_CARD),
        headers=headers(),
    ).json()
    rec.record("AC2", "same_number_twice_counts_two", "2", str(repeated.get("masked_count")))
    plain = client.post(API, json=payload(summary="普通纪要，没有号码"), headers=headers()).json()
    rec.record("AC2", "no_number_counts_zero", "0", str(plain.get("masked_count")))


def ac3(client, rec: Recorder) -> None:
    cases = (
        ("call_without_duration", {"type": "call", "duration_minutes": None}, "status 422 code CRM_DURATION_REQUIRED"),
        ("meeting_without_duration", {"type": "meeting", "duration_minutes": None}, "status 422 code CRM_DURATION_REQUIRED"),
        ("email_with_duration", {"type": "email", "duration_minutes": 30}, "status 422 code CRM_DURATION_NOT_ALLOWED"),
        ("call_with_duration", {"type": "call", "duration_minutes": 30}, "status 201"),
        ("visit_without_duration", {"type": "visit", "duration_minutes": None}, "status 201"),
        ("event_with_duration", {"type": "event", "duration_minutes": 90}, "status 201"),
    )
    for label, overrides, expected in cases:
        response = client.post(API, json=payload(summary="类型规则 " + label, **overrides), headers=headers())
        rec.record("AC3", label, expected, rec.status_of(response))


def next_action(client, rec: Recorder) -> None:
    cases = (
        ("due_without_action", {"next_action": None, "next_action_due": "2026-12-10"}, "status 422 code CRM_NEXT_ACTION_REQUIRED"),
        ("due_on_occurred_day", {"next_action": "当天回访", "next_action_due": "2026-12-08"}, "status 201"),
        ("due_plus_180_days", {"next_action": "半年后回访", "next_action_due": "2027-06-06"}, "status 201"),
        ("due_plus_181_days", {"next_action": "超窗回访", "next_action_due": "2027-06-07"}, "status 422 code CRM_NEXT_ACTION_OUT_OF_RANGE"),
        ("due_before_occurred_day", {"next_action": "昨天", "next_action_due": "2026-12-07"}, "status 422 code CRM_NEXT_ACTION_OUT_OF_RANGE"),
    )
    for label, overrides, expected in cases:
        response = client.post(API, json=payload(summary="下一步 " + label, **overrides), headers=headers())
        rec.record("R-NEXT", label, expected, rec.status_of(response))


def relations(client, rec: Recorder) -> None:
    cases = (
        ("contact_same_company", {"contact_id": str(CONTACT_A)}, "status 201"),
        ("contact_other_company", {"contact_id": str(CONTACT_B)}, "status 422 code CRM_RELATION_MISMATCH"),
        ("opportunity_other_company", {"opportunity_id": str(OPP_B)}, "status 422 code CRM_RELATION_MISMATCH"),
        ("lead_other_company", {"lead_id": str(LEAD_B)}, "status 422 code CRM_RELATION_MISMATCH"),
        ("lead_not_linked", {"lead_id": str(LEAD_FREE)}, "status 201"),
        ("unknown_contact", {"contact_id": "eeeeeeee-0000-4000-8000-000000000001"}, "status 422 code CRM_RELATION_NOT_FOUND"),
    )
    for label, overrides, expected in cases:
        response = client.post(API, json=payload(summary="关联 " + label, company_id=str(COMPANY_A), **overrides), headers=headers())
        rec.record("R-REL", label, expected, rec.status_of(response))


def bulk(client, rec: Recorder, factory) -> None:
    before = row_count(factory)
    good = {"items": [payload(summary="批量一"), payload(summary="批量二 " + FAKE_ID_CARD, type="email", duration_minutes=None)]}
    response = client.post(API + "/bulk", json=good, headers=headers())
    body = response.json()
    rec.record("R-BULK", "two_items_created", "status 201", rec.status_of(response))
    rec.record("R-BULK", "bulk_count", "2", str(body.get("count")))
    rec.record("R-BULK", "bulk_masked_total", "1", str(body.get("masked_total")))

    before_bad = row_count(factory)
    bad = {"items": [payload(summary="原子一"), payload(summary="原子二", type="call", duration_minutes=None)]}
    response = client.post(API + "/bulk", json=bad, headers=headers())
    rec.record("R-BULK", "bad_item_status", "status 422 code CRM_DURATION_REQUIRED", rec.status_of(response))
    rec.record("R-BULK", "bad_item_index", "1", str(response.json().get("error", {}).get("details", {}).get("index")))
    rec.record("R-BULK", "rows_inserted_by_failed_batch", "0", str(row_count(factory) - before_bad))
    rec.record("R-BULK", "total_rows_after_good_batch_only", str(before + 2), str(row_count(factory)))


def ac4(client, rec: Recorder, clock) -> None:
    created = client.post(API, json=payload(summary="编辑窗口"), headers=headers()).json()
    url = API + "/" + created["id"]

    clock.advance(days=7)
    response = client.patch(url, json={"summary": "第七天边界改写"}, headers=headers())
    rec.record("AC4", "day_7_exact_edit", "status 200", rec.status_of(response))

    clock.advance(seconds=1)
    response = client.patch(url, json={"summary": "第七天加一秒改写"}, headers=headers())
    rec.record("AC4", "day_7_plus_1s_edit", "status 409 code CRM_INTERACTION_LOCKED", rec.status_of(response))

    clock.advance(days=1)
    response = client.patch(url, json={"summary": "第八天改写"}, headers=headers())
    rec.record("AC4", "day_8_edit", "status 409 code CRM_INTERACTION_LOCKED", rec.status_of(response))
    rec.record(
        "AC4",
        "day_8_locked_after",
        "2026-12-15T12:00:00Z",
        response.json().get("error", {}).get("details", {}).get("locked_after", "?"),
    )

    response = client.patch(url, json={"summary": "管理员第八天改写"}, headers=headers(MANAGE))
    rec.record("AC4", "day_8_edit_with_manage", "status 200", rec.status_of(response))

    clock.freeze(FROZEN_NOW)
    system = client.post(API, json=payload(summary="系统生成纪要", source="system"), headers=headers()).json()
    response = client.patch(
        API + "/" + system["id"], json={"summary": "改写系统纪要"}, headers=headers(MANAGE)
    )
    rec.record("AC4", "system_summary_immutable", "status 409 code CRM_SUMMARY_IMMUTABLE", rec.status_of(response))


SCENARIOS = (
    ("AC1", ac1),
    ("AC2", ac2),
    ("AC3", ac3),
    ("R-NEXT", next_action),
    ("R-REL", relations),
    ("R-BULK", bulk),
    ("AC4", ac4),
)


def main() -> int:
    parser = argparse.ArgumentParser(description="per-AC evidence table")
    parser.add_argument("--only", default=None, help="AC1, AC2, AC3, AC4, R-NEXT, R-REL, R-BULK")
    parser.add_argument("--states", default=str(REPO_ROOT / "docs" / "checks" / "ac-states.log"))
    args = parser.parse_args()

    app, factory, clock, engine = build_harness()
    rec = Recorder()
    with TestClient(app) as client:
        for name, scenario in SCENARIOS:
            if args.only and name != args.only:
                continue
            if name == "AC1":
                scenario(client, rec, factory, engine)
            elif name == "AC4":
                scenario(client, rec, clock)
            elif name == "R-BULK":
                scenario(client, rec, factory)
            else:
                scenario(client, rec)

    failed = [row for row in rec.rows if not row["ok"]]
    if args.states:
        states = Path(args.states)
        if states.parent.exists() or not args.only:
            states.parent.mkdir(parents=True, exist_ok=True)
            with states.open("w", encoding="utf-8") as handle:
                handle.write("AC|状态项|期望值|实测值|证据文件\n")
                for row in rec.rows:
                    handle.write(
                        "{}|{}|{}|{}|docs/checks/ac-evidence.log\n".format(
                            row["ac"], row["case"], row["expected"], row["actual"]
                        )
                    )
    print("ROWS={} FAILED={}".format(len(rec.rows), len(failed)))
    print("AC_EVIDENCE: " + ("PASS" if not failed and rec.rows else "FAIL"))
    return 0 if not failed and rec.rows else 1


if __name__ == "__main__":
    raise SystemExit(main())
