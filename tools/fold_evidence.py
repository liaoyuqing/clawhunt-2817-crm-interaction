"""Blank line folding table for the summary cleaning rule (order 2817, AC2).

The order says "three or more consecutive blank lines collapse into one blank
line". This module fixes the reading in code and in the log: one blank line is
exactly two line feeds, a run of three or more line feeds collapses to exactly
two, and runs of two or one stay untouched. The fold happens after strip and
after masking, so leading and trailing blank lines never change the result.

Each case prints one line and the script exits 1 on the first mismatch:

    FOLD|case=four_newlines|input_nl=4|output_nl=2|result=a\n\nb|PASS

Run:  python tools/fold_evidence.py [--log PATH]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from crm.errors import CrmError  # noqa: E402
from crm.validation.interaction import clean_summary, validate_summary_length  # noqa: E402

DEFAULT_LOG = REPO_ROOT / "docs" / "checks" / "fold-table.log"

FOLD_CASES = (
    ("three_newlines", "a\n\n\nb", "a\n\nb"),
    ("four_newlines", "a\n\n\n\nb", "a\n\nb"),
    ("six_newlines", "a\n\n\n\n\n\nb", "a\n\nb"),
    ("two_newlines_unchanged", "a\n\nb", "a\n\nb"),
    ("single_newline_unchanged", "a\nb", "a\nb"),
)


def esc(text: str) -> str:
    return text.replace("\n", "\\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", default=str(DEFAULT_LOG))
    args = parser.parse_args()

    lines: list[str] = []
    failed = 0

    def emit(ok: bool, body: str) -> None:
        nonlocal failed
        failed += 0 if ok else 1
        line = body + ("|PASS" if ok else "|FAIL")
        print(line)
        lines.append(line)

    for case, raw, expected in FOLD_CASES:
        text, masked = clean_summary(raw)
        emit(
            text == expected and masked == 0,
            "FOLD|case={}|input_nl={}|output_nl={}|result={}|expect={}".format(
                case, raw.count("\n"), text.count("\n"), esc(text), esc(expected)
            ),
        )

    # A summary that is only blank lines is empty after cleaning, which the
    # length rule turns into 422 CRM_SUMMARY_INVALID with reason=empty.
    blank, _ = clean_summary("\n\n\n\n")
    try:
        validate_summary_length(blank)
        outcome = "accepted"
    except CrmError as exc:
        outcome = "{} {}".format(exc.status_code, exc.details.get("reason"))
    emit(
        blank == "" and outcome == "422 empty",
        "FOLD|case=blank_only|input_nl=4|output_nl={}|result={}|expect=422 empty|actual={}".format(
            blank.count("\n"), esc(blank) or "<empty>", outcome
        ),
    )

    # Length is measured on the folded text: exactly 5000 passes, 5001 is 422.
    exactly = "a" * 2500 + "\n\n\n" + "b" * 2498
    folded, _ = clean_summary(exactly)
    validate_summary_length(folded)
    emit(
        len(folded) == 5000,
        "FOLD|case=length_after_fold_5000|input_len={}|output_len={}|expect=accepted|actual=accepted".format(
            len(exactly), len(folded)
        ),
    )
    too_long = folded + "c"
    try:
        validate_summary_length(too_long)
        outcome = "accepted"
    except CrmError as exc:
        outcome = "{} {}".format(exc.status_code, exc.details.get("reason"))
    emit(
        len(too_long) == 5001 and outcome == "422 too_long",
        "FOLD|case=length_after_fold_5001|input_len={}|output_len={}|expect=422 too_long|actual={}".format(
            len(too_long), len(too_long), outcome
        ),
    )

    passed = len(lines) - failed
    print("FOLD_TABLE: {}".format("PASS" if not failed else "FAIL"))
    print("ROWS={} FAILED={}".format(len(lines), failed))
    destination = Path(args.log)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
