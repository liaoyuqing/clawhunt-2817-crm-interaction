"""Masking count table for the summary cleaning rule (order 2817, AC2).

The cleaner masks in two ordered passes: first every 18-digit identity number
becomes [already masked], then 16-19 digit bank card numbers are matched in the
already masked text. Because the digits are gone after the first pass, one number
is never counted twice; masked_count is the sum of the two subn() hits and a
single 18-digit number contributes exactly 1, even though its first 16 digits
also look like a bank card number.

Each case prints the expected and the observed count:

    MASK|case=id_card_only|expect_count=1|actual_count=1|result=[masked]|PASS

Run:  python tools/mask_count.py [--log PATH]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from crm.validation.interaction import MASK_TOKEN, clean_summary  # noqa: E402

DEFAULT_LOG = REPO_ROOT / "docs" / "checks" / "mask-count.log"

# Synthetic numbers built for this check: 18 digits with a valid-looking area
# code, birth date and check digit, plus 16 and 19 digit card-shaped runs.
ID_CARD = "110101199003072316"
BANK_CARD_16 = "6222020000001234"

CASES = (
    ("id_card_only", "证件号 " + ID_CARD + " 已核", 1),
    ("bank_card_16_only", "卡号 " + BANK_CARD_16, 1),
    ("id_card_and_bank_card", "证件号 " + ID_CARD + " 卡号 " + BANK_CARD_16, 2),
    ("id_card_with_16_digit_prefix", ID_CARD, 1),
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", default=str(DEFAULT_LOG))
    args = parser.parse_args()

    lines: list[str] = []
    failed = 0

    for case, raw, expected in CASES:
        text, count = clean_summary(raw)
        digits_left = any(ch.isdigit() for ch in text)
        ok = count == expected and MASK_TOKEN in text and not digits_left
        if not ok:
            failed += 1
        line = "MASK|case={}|expect_count={}|actual_count={}|result={}|PASS".format(
            case, expected, count, text
        )
        if not ok:
            line = line[:-4] + "FAIL"
        print(line)
        lines.append(line)

    # The second case also proves the count is not "occurrences in the raw
    # text": the 16 digit prefix of an 18 digit identity number must not add a
    # hit of its own.
    print("MASK_COUNT: {}".format("PASS" if not failed else "FAIL"))
    print("ROWS={} FAILED={}".format(len(lines), failed))
    destination = Path(args.log)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
