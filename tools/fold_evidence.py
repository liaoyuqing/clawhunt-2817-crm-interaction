"""Blank line folding table for the summary cleaning rule (order 2817, AC2).

A blank line is exactly two line feeds. The order says "three or more blank
lines collapse into one blank line": counted in line feeds that means four or
more consecutive line feeds become exactly two, while one blank line (two line
feeds) and two blank lines (three line feeds) stay untouched. The fold happens
after strip and after masking, so leading and trailing blank lines never change
the result.

Each case prints the line feed and blank line counts on both sides, so the
reading of the rule is visible in the log itself:

    FOLD|case=three_blank_lines|input_nl=4|input_blank=3|output_nl=2|output_blank=1|result=a\n\nb|PASS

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

# case name, raw text, expected text. The counts are measured, never assumed.
FOLD_CASES = (
    ("one_blank_line", "a\n\nb", "a\n\nb"),
    ("two_blank_lines", "a\n\n\nb", "a\n\n\nb"),
    ("three_blank_lines", "a\n\n\n\nb", "a\n\nb"),
    ("four_blank_lines", "a\n\n\n\n\nb", "a\n\nb"),
    ("six_line_feeds", "a\n\n\n\n\n\nb", "a\n\nb"),
)


def esc(text: str) -> str:
    return text.replace("\n", "\\n")


def blank_lines(text: str) -> int:
    """Blank lines between the text segments: a run of n line feeds has n - 1."""
    run = text.count("\n")
    return max(run - 1, 0)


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
        ok = text == expected and masked == 0
        emit(
            ok,
            "FOLD|case={}|input_nl={}|input_blank={}|output_nl={}|output_blank={}|result={}|expect={}".format(
                case,
                raw.count("\n"),
                blank_lines(raw),
                text.count("\n"),
                blank_lines(text),
                esc(text),
                esc(expected),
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
        "FOLD|case=blank_only|input_nl=4|input_blank=3|output_nl={}|output_blank={}|result={}|expect=422 empty|actual={}".format(
            blank.count("\n"), blank_lines(blank), esc(blank) or "<empty>", outcome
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
