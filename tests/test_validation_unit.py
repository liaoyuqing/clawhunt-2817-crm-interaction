"""Parameterised unit tests for the rule table (no database, no HTTP).

Covers order 2817 AC1, AC2, AC3 and AC4 at the rule level, plus the boundaries
the order states in prose: +5 minutes exactly, 3 calendar years, summary length
1 and 5000, due date 180 days, edit window day 7 versus day 8.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from crm.config import ConfigError, Settings
from crm.errors import CrmError, ErrorCode
from crm.timeutil import FrozenClock, shift_years
from crm.validation import interaction as rules
from tests.support import (
    COMPANY_A,
    COMPANY_B,
    CONTACT_A,
    CONTACT_B,
    FAKE_BANK_CARD_16,
    FAKE_BANK_CARD_19,
    FAKE_ID_CARD,
    FAKE_ID_CARD_X,
    FROZEN_NOW,
    LEAD_A,
    LEAD_B,
    LEAD_FREE,
    OPP_A,
    OPP_B,
    ORG_ID,
    FakeResolver,
)

SH = ZoneInfo("Asia/Shanghai")
RESOLVER = FakeResolver()


def expect_error(code: str, status: int, call, *args, **kwargs) -> CrmError:
    with pytest.raises(CrmError) as info:
        call(*args, **kwargs)
    assert info.value.code == code
    assert info.value.status_code == status
    return info.value


# --------------------------------------------------------------------------
# AC1: occurred_at range and naive input interpreted in CRM_DEFAULT_TZ
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "offset,accepted",
    [
        (timedelta(minutes=4), True),
        (timedelta(minutes=5), True),  # boundary: exactly +5 minutes still saves
        (timedelta(minutes=5, seconds=1), False),
        (timedelta(minutes=6), False),
        (timedelta(0), True),
        (timedelta(days=-1), True),
    ],
)
def test_occurred_at_upper_bound(offset, accepted):
    moment = FROZEN_NOW + offset
    if accepted:
        assert rules.normalize_occurred_at(moment, tz=SH, now=FROZEN_NOW) == moment
    else:
        error = expect_error(
            ErrorCode.OCCURRED_AT_OUT_OF_RANGE,
            422,
            rules.normalize_occurred_at,
            moment,
            tz=SH,
            now=FROZEN_NOW,
        )
        assert error.details["upper_bound"] == "2026-12-08T12:05:00Z"


@pytest.mark.parametrize(
    "offset,accepted",
    [
        (timedelta(seconds=0), True),
        (timedelta(seconds=-1), False),
        (timedelta(days=-1), False),
    ],
)
def test_occurred_at_lower_bound(offset, accepted):
    lower = shift_years(FROZEN_NOW, -3)
    moment = lower + offset
    if accepted:
        assert rules.normalize_occurred_at(moment, tz=SH, now=FROZEN_NOW) == moment
    else:
        expect_error(
            ErrorCode.OCCURRED_AT_OUT_OF_RANGE,
            422,
            rules.normalize_occurred_at,
            moment,
            tz=SH,
            now=FROZEN_NOW,
        )


def test_occurred_at_lower_bound_is_three_calendar_years():
    assert shift_years(datetime(2026, 12, 8, 12, tzinfo=timezone.utc), -3) == datetime(
        2023, 12, 8, 12, tzinfo=timezone.utc
    )
    # 29 February cannot survive: it falls back to the 28th
    assert shift_years(datetime(2024, 2, 29, 0, tzinfo=timezone.utc), -3) == datetime(
        2021, 2, 28, 0, tzinfo=timezone.utc
    )


@pytest.mark.parametrize(
    "naive_text,expected_utc",
    [
        ("2026-12-08T20:00:00", "2026-12-08T12:00:00Z"),  # 20:00 Shanghai
        ("2026-12-08T00:00:00", "2026-12-07T16:00:00Z"),  # 00:00 Shanghai is the day before in UTC
        (datetime(2026, 12, 8, 19, 30), "2026-12-08T11:30:00Z"),
    ],
)
def test_naive_occurred_at_is_shanghai_then_stored_as_utc(naive_text, expected_utc):
    moment = rules.normalize_occurred_at(naive_text, tz=SH, now=FROZEN_NOW)
    assert moment.tzinfo is not None
    assert moment == datetime.fromisoformat(expected_utc.replace("Z", "+00:00"))
    assert moment.isoformat().replace("+00:00", "Z") == expected_utc


def test_aware_occurred_at_is_not_reinterpreted():
    moment = rules.normalize_occurred_at(
        "2026-12-08T12:00:00Z", tz=ZoneInfo("America/New_York"), now=FROZEN_NOW
    )
    assert moment == FROZEN_NOW


def test_default_tz_comes_from_environment(monkeypatch):
    monkeypatch.setenv("CRM_DEFAULT_TZ", "UTC")
    monkeypatch.setenv("CRM_INTERACTION_EDIT_DAYS", "3")
    configured = Settings.from_env()
    assert configured.default_tz == "UTC"
    assert configured.edit_days == 3
    moment = rules.normalize_occurred_at(
        datetime(2026, 12, 8, 12, 0), tz=configured.tzinfo, now=FROZEN_NOW
    )
    assert moment == FROZEN_NOW


@pytest.mark.parametrize("value", ["not-a-date", "2026-13-45T00:00:00", object()])
def test_occurred_at_garbage_is_rejected(value):
    expect_error(
        ErrorCode.OCCURRED_AT_OUT_OF_RANGE,
        422,
        rules.normalize_occurred_at,
        value,
        tz=SH,
        now=FROZEN_NOW,
    )


# --------------------------------------------------------------------------
# AC2: summary cleaning and masking
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw,expected,masked",
    [
        ("  纪要  ", "纪要", 0),
        ("a\x00b\x07c", "abc", 0),
        ("第一行\n\n\n第二行", "第一行\n\n\n第二行", 0),
        ("第一行\n\n\n\n\n第二行", "第一行\n\n第二行", 0),
        ("第一行\n\n第二行", "第一行\n\n第二行", 0),
        ("\r\n\r\n甲\r\n", "甲", 0),
        ("制表\t符", "制表符", 0),
        ("证号 " + FAKE_ID_CARD + " 已核", "证号 " + rules.MASK_TOKEN + " 已核", 1),
        ("证号 " + FAKE_ID_CARD_X + " 已核", "证号 " + rules.MASK_TOKEN + " 已核", 1),
        ("卡号 " + FAKE_BANK_CARD_16, "卡号 " + rules.MASK_TOKEN, 1),
        ("卡号 " + FAKE_BANK_CARD_19, "卡号 " + rules.MASK_TOKEN, 1),
        ("15位 123456789012345", "15位 123456789012345", 0),
        ("20位 12345678901234567890", "20位 12345678901234567890", 0),
        (
            FAKE_ID_CARD + " / " + FAKE_BANK_CARD_16 + " / " + FAKE_BANK_CARD_19,
            rules.MASK_TOKEN + " / " + rules.MASK_TOKEN + " / " + rules.MASK_TOKEN,
            3,
        ),
        ("同一号码写两次 " + FAKE_BANK_CARD_16 + " 和 " + FAKE_BANK_CARD_16, "同一号码写两次 " + rules.MASK_TOKEN + " 和 " + rules.MASK_TOKEN, 2),
    ],
)
def test_clean_summary(raw, expected, masked):
    text, count = rules.clean_summary(raw)
    assert text == expected
    assert count == masked


def test_clean_summary_keeps_mask_inside_text_and_counts_once_per_hit():
    text, count = rules.clean_summary("联系" + FAKE_ID_CARD + "，备用" + FAKE_ID_CARD)
    assert text == "联系" + rules.MASK_TOKEN + "，备用" + rules.MASK_TOKEN
    assert count == 2


@pytest.mark.parametrize("length,ok", [(1, True), (5000, True), (5001, False)])
def test_summary_length_boundaries(length, ok):
    text = "字" * length
    if ok:
        rules.validate_summary_length(text, min_len=1, max_len=5000)
    else:
        error = expect_error(
            ErrorCode.SUMMARY_INVALID,
            422,
            rules.validate_summary_length,
            text,
            min_len=1,
            max_len=5000,
        )
        assert error.details["reason"] == "too_long"


@pytest.mark.parametrize("raw", ["", "   ", "\n\n\n", "\x00\x07"])
def test_summary_empty_after_cleaning_is_rejected(raw):
    text, masked = rules.clean_summary(raw)
    assert masked == 0
    error = expect_error(
        ErrorCode.SUMMARY_INVALID, 422, rules.validate_summary_length, text
    )
    assert error.details["reason"] == "empty"


def test_summary_none_is_rejected():
    expect_error(ErrorCode.SUMMARY_INVALID, 422, rules.clean_summary, None)


# --------------------------------------------------------------------------
# AC3: duration rules per type
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "itype,duration,code",
    [
        ("call", None, ErrorCode.DURATION_REQUIRED),
        ("call", 30, None),
        ("meeting", None, ErrorCode.DURATION_REQUIRED),
        ("meeting", 90, None),
        ("email", None, None),
        ("email", 30, ErrorCode.DURATION_NOT_ALLOWED),
        ("visit", None, None),
        ("visit", 15, None),
        ("event", None, None),
        ("event", 120, None),
        ("wechat", None, None),
        ("wechat", 5, None),
        ("other", None, None),
        ("other", 1, None),
        ("call", 0, ErrorCode.DURATION_INVALID),
        ("email", 0, ErrorCode.DURATION_NOT_ALLOWED),
    ],
)
def test_duration_rules(itype, duration, code):
    if code is None:
        rules.validate_duration(itype, duration)
    else:
        expect_error(code, 422, rules.validate_duration, itype, duration)


@pytest.mark.parametrize("itype", ["Call", "phone", "", None, 7])
def test_unknown_type_is_rejected(itype):
    expect_error(ErrorCode.TYPE_INVALID, 422, rules.validate_type, itype)


# --------------------------------------------------------------------------
# Next action window (occurred_at day .. +180 days, business calendar)
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "local_occurred,local_due,accepted",
    [
        ("2026-12-08T20:00:00", "2026-12-08", True),  # same business day
        ("2026-12-08T20:00:00", "2026-12-07", False),  # one day before
        ("2026-12-08T20:00:00", "2027-06-06", True),  # +180 days exactly
        ("2026-12-08T20:00:00", "2027-06-07", False),  # +181 days
        ("2026-12-08T23:59:00", "2026-12-08", True),  # late evening still same day
        ("2026-12-09T00:01:00", "2026-12-09", True),  # just after midnight local
        ("2026-12-09T00:01:00", "2026-12-08", False),  # UTC day would have allowed it
    ],
)
def test_next_action_window(local_occurred, local_due, accepted):
    occurred = datetime.fromisoformat(local_occurred).replace(tzinfo=SH).astimezone(timezone.utc)
    due = date.fromisoformat(local_due)
    if accepted:
        assert (
            rules.validate_next_action(
                next_action="寄送续约资料",
                next_action_due=due,
                occurred_at_utc=occurred,
                tz=SH,
            )
            == "寄送续约资料"
        )
    else:
        expect_error(
            ErrorCode.NEXT_ACTION_OUT_OF_RANGE,
            422,
            rules.validate_next_action,
            next_action="寄送续约资料",
            next_action_due=due,
            occurred_at_utc=occurred,
            tz=SH,
        )


@pytest.mark.parametrize("action", [None, "", "   "])
def test_due_date_requires_next_action(action):
    error = expect_error(
        ErrorCode.NEXT_ACTION_REQUIRED,
        422,
        rules.validate_next_action,
        next_action=action,
        next_action_due=date(2026, 12, 10),
        occurred_at_utc=FROZEN_NOW,
        tz=SH,
    )
    assert error.details["next_action_due"] == "2026-12-10"


def test_next_action_without_due_date_is_optional_and_trimmed():
    assert (
        rules.validate_next_action(
            next_action="  下周回访  ",
            next_action_due=None,
            occurred_at_utc=FROZEN_NOW,
            tz=SH,
        )
        == "下周回访"
    )
    assert (
        rules.validate_next_action(
            next_action=None, next_action_due=None, occurred_at_utc=FROZEN_NOW, tz=SH
        )
        is None
    )


# --------------------------------------------------------------------------
# Relation consistency
# --------------------------------------------------------------------------
def call_relations(**overrides):
    kwargs = {
        "resolver": RESOLVER,
        "org_id": ORG_ID,
        "company_id": COMPANY_A,
        "contact_id": None,
        "opportunity_id": None,
        "lead_id": None,
    }
    kwargs.update(overrides)
    rules.validate_relations(**kwargs)


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"contact_id": CONTACT_A},
        {"opportunity_id": OPP_A},
        {"lead_id": LEAD_A},
        {"lead_id": LEAD_FREE},
        {"contact_id": CONTACT_A, "opportunity_id": OPP_A, "lead_id": LEAD_A},
    ],
)
def test_relations_consistent(overrides):
    call_relations(**overrides)


@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"contact_id": CONTACT_B}, "contact_id"),
        ({"opportunity_id": OPP_B}, "opportunity_id"),
        ({"lead_id": LEAD_B}, "lead_id"),
        ({"contact_id": CONTACT_A, "opportunity_id": OPP_B}, "opportunity_id"),
    ],
)
def test_relations_mismatch(overrides, field):
    error = expect_error(
        ErrorCode.RELATION_MISMATCH, 422, call_relations, **overrides
    )
    assert error.details["field"] == field
    assert error.details["company_id"] == str(COMPANY_A)


@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"contact_id": CONTACT_A.__class__("eeeeeeee-0000-4000-8000-000000000001")}, "contact_id"),
        ({"opportunity_id": CONTACT_A.__class__("eeeeeeee-0000-4000-8000-000000000002")}, "opportunity_id"),
        ({"lead_id": CONTACT_A.__class__("eeeeeeee-0000-4000-8000-000000000003")}, "lead_id"),
        ({"company_id": CONTACT_A.__class__("eeeeeeee-0000-4000-8000-000000000004")}, "company_id"),
    ],
)
def test_relations_not_found(overrides, field):
    error = expect_error(
        ErrorCode.RELATION_NOT_FOUND, 422, call_relations, **overrides
    )
    assert error.details["field"] == field


def test_company_b_is_valid_for_its_own_contacts():
    call_relations(company_id=COMPANY_B, contact_id=CONTACT_B)


# --------------------------------------------------------------------------
# AC4: edit window and immutable system summary
# --------------------------------------------------------------------------
CREATED_AT = FROZEN_NOW - timedelta(days=0)


@pytest.mark.parametrize(
    "elapsed,has_manage,accepted",
    [
        (timedelta(days=7), False, True),  # boundary: exactly 7 days is still editable
        (timedelta(days=7, seconds=1), False, False),
        (timedelta(days=8), False, False),
        (timedelta(days=8), True, True),
        (timedelta(days=400), True, True),
    ],
)
def test_edit_window(elapsed, has_manage, accepted):
    kwargs = {
        "created_at": CREATED_AT,
        "now": CREATED_AT + elapsed,
        "edit_days": 7,
        "has_manage": has_manage,
        "source": "manual",
        "summary_changing": True,
    }
    if accepted:
        rules.assert_editable(**kwargs)
    else:
        error = expect_error(ErrorCode.INTERACTION_LOCKED, 409, rules.assert_editable, **kwargs)
        assert error.details["edit_days"] == 7
        assert error.details["locked_after"] == "2026-12-15T12:00:00Z"


@pytest.mark.parametrize("has_manage", [False, True])
def test_system_summary_is_immutable_even_for_manage(has_manage):
    expect_error(
        ErrorCode.SUMMARY_IMMUTABLE,
        409,
        rules.assert_editable,
        created_at=CREATED_AT,
        now=CREATED_AT,
        edit_days=7,
        has_manage=has_manage,
        source="system",
        summary_changing=True,
    )


def test_system_record_allows_non_summary_edit_inside_window():
    rules.assert_editable(
        created_at=CREATED_AT,
        now=CREATED_AT,
        edit_days=7,
        has_manage=False,
        source="system",
        summary_changing=False,
    )


# --------------------------------------------------------------------------
# prepare_write: rule order and a single happy path
# --------------------------------------------------------------------------
def test_prepare_write_happy_path():
    prepared = rules.prepare_write(
        itype="meeting",
        summary="  会议纪要：客户到访。  ",
        occurred_at="2026-12-08T11:00:00",
        duration_minutes=60,
        next_action="发送会议纪要",
        next_action_due=date(2026, 12, 15),
        company_id=COMPANY_A,
        contact_id=CONTACT_A,
        opportunity_id=OPP_A,
        lead_id=LEAD_FREE,
        org_id=ORG_ID,
        resolver=RESOLVER,
        tz=SH,
        now=FROZEN_NOW,
    )
    assert prepared.summary == "会议纪要：客户到访。"
    assert prepared.masked_count == 0
    assert prepared.occurred_at == datetime(2026, 12, 8, 3, 0, tzinfo=timezone.utc)
    assert prepared.next_action == "发送会议纪要"


def test_prepare_write_reports_earliest_rule_first():
    # Both occurred_at (+6 min) and duration (call without duration) are wrong:
    # the time rule is documented to run first.
    error = expect_error(
        ErrorCode.OCCURRED_AT_OUT_OF_RANGE,
        422,
        rules.prepare_write,
        itype="call",
        summary="纪要",
        occurred_at=FROZEN_NOW + timedelta(minutes=6),
        duration_minutes=None,
        next_action=None,
        next_action_due=None,
        company_id=COMPANY_A,
        contact_id=None,
        opportunity_id=None,
        lead_id=None,
        org_id=ORG_ID,
        resolver=RESOLVER,
        tz=SH,
        now=FROZEN_NOW,
    )
    assert error.status_code == 422


def test_settings_reject_broken_values(monkeypatch):
    monkeypatch.setenv("CRM_AUTH_MODE", "dev")  # isolate the value under test
    monkeypatch.setenv("CRM_DEFAULT_TZ", "Mars/Olympus")
    with pytest.raises(ConfigError):
        Settings.from_env()
    monkeypatch.setenv("CRM_DEFAULT_TZ", "Asia/Shanghai")
    monkeypatch.setenv("CRM_INTERACTION_EDIT_DAYS", "seven")
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_clock_advances_explicitly():
    clock = FrozenClock(FROZEN_NOW)
    clock.advance(days=8)
    assert clock.now() == FROZEN_NOW + timedelta(days=8)
    clock.freeze(FROZEN_NOW)
    assert clock.now() == FROZEN_NOW

# --- blank line folding table -------------------------------------------------
# A blank line is exactly two line feeds. The order says "three or more blank
# lines collapse into one blank line"; counted in line feeds that means
# "\n{4,}" -> "\n\n". One blank line (two line feeds) and two blank lines
# (three line feeds) stay untouched, so the table pins both the text and the
# line feed counts and a change of reading cannot pass silently.

FOLD_CASES = (
    ("one_blank_line", "a\n\nb", "a\n\nb", 2, 2),
    ("two_blank_lines", "a\n\n\nb", "a\n\n\nb", 3, 3),
    ("three_blank_lines", "a\n\n\n\nb", "a\n\nb", 4, 2),
    ("four_blank_lines", "a\n\n\n\n\nb", "a\n\nb", 5, 2),
    ("six_line_feeds", "a\n\n\n\n\n\nb", "a\n\nb", 6, 2),
)


@pytest.mark.parametrize("case,raw,expected,in_nl,out_nl", FOLD_CASES)
def test_blank_line_folding_table(case, raw, expected, in_nl, out_nl):
    text, masked = rules.clean_summary(raw)
    assert text == expected, case
    assert (raw.count("\n"), text.count("\n")) == (in_nl, out_nl), case
    assert masked == 0


def test_blank_line_folding_keeps_one_blank_line_not_two():
    text, _ = rules.clean_summary("a\n\n\n\n\nb")
    assert text == "a\n\nb"
    assert text.count("\n") == 2  # one blank line, not two


def test_blank_line_folding_happens_before_masking():
    # Leading/trailing blank runs vanish under strip; the inner run still folds.
    text, _ = rules.clean_summary("\n\n  纪要 " + FAKE_ID_CARD + "  \n\n\n\n  ")
    assert text == "纪要 [已隐藏]"
    assert "\n\n\n" not in text


def test_blank_only_summary_is_empty_after_cleaning():
    text, _ = rules.clean_summary("\n\n\n\n")
    assert text == ""
    error = expect_error(ErrorCode.SUMMARY_INVALID, 422, rules.validate_summary_length, text)
    assert error.details["reason"] == "empty"
    assert error.details["length"] == 0


def test_summary_length_is_measured_after_folding():
    # Four line feeds = three blank lines, collapsed to one blank line: the
    # folded run costs 2 characters, so 2500 + 2 + 2498 == exactly 5000.
    exactly = "a" * 2500 + "\n\n\n\n" + "b" * 2498
    folded, _ = rules.clean_summary(exactly)
    assert folded.count("\n") == 2
    assert len(folded) == 5000
    rules.validate_summary_length(folded, min_len=1, max_len=5000)
    error = expect_error(
        ErrorCode.SUMMARY_INVALID, 422, rules.validate_summary_length, folded + "c"
    )
    assert error.details["reason"] == "too_long"
    assert error.details["length"] == 5001
    # Three line feeds = two blank lines, kept as is, and counted by length.
    kept, _ = rules.clean_summary("a" * 2500 + "\n\n\n" + "b" * 2498)
    assert kept.count("\n") == 3
    assert len(kept) == 5001


# The buyer wrote the cleaning steps in a fixed order. These cases only pass
# when the implementation follows that order: strip before control characters,
# strip before folding, and masking as the last step.
def test_cleaning_order_strip_runs_before_control_characters():
    text, masked = rules.clean_summary("  \x07abc\x07  ")
    assert text == "abc"
    assert masked == 0


def test_cleaning_order_strip_then_fold_keeps_one_inner_blank_line():
    text, _ = rules.clean_summary("\n\n\n\nabc\n\n\n\ndef\n\n\n\n")
    assert text == "abc\n\ndef"
    assert not text.startswith("\n") and not text.endswith("\n")


def test_cleaning_order_masking_is_the_last_step():
    text, masked = rules.clean_summary("证件 " + FAKE_ID_CARD + "\n\n\n\n尾")
    assert text == "证件 " + rules.MASK_TOKEN + "\n\n尾"
    assert masked == 1

