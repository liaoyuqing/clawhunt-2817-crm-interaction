"""Mutation check: break each rule and prove the AC evidence turns red.

For every mutation the tool copies the repository to a temporary directory,
applies one exact textual change to the implementation, runs the AC evidence
scenario that must notice it, and requires a non zero exit code. It never
touches the working tree.

Run:  python tools/negctl.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
COPY_ITEMS = ("crm", "tests", "tools", "conftest.py", "pyproject.toml", "requirements.txt")

MUTATIONS = (
    {
        "name": "future_slack_default_5_to_60",
        "ac": "AC1",
        "file": "crm/config.py",
        "old": "    occurred_future_minutes: int = 5",
        "new": "    occurred_future_minutes: int = 60",
    },
    {
        "name": "id_card_masking_disabled",
        "ac": "AC2",
        "file": "crm/validation/interaction.py",
        "old": "    text, id_hits = ID_CARD_RE.subn(MASK_TOKEN, text)",
        "new": "    text, id_hits = text, 0",
    },
    {
        "name": "duration_required_removed",
        "ac": "AC3",
        "file": "crm/validation/interaction.py",
        "old": "    if itype in REQUIRED_DURATION_TYPES and duration_minutes is None:",
        "new": "    if False and duration_minutes is None:",
    },
    {
        "name": "edit_window_doubled",
        "ac": "AC4",
        "file": "crm/validation/interaction.py",
        "old": "    deadline = edit_deadline(created_at, edit_days)",
        "new": "    deadline = edit_deadline(created_at, edit_days * 2)",
    },
)


def copy_repository(target: Path) -> None:
    for item in COPY_ITEMS:
        source = REPO_ROOT / item
        if source.is_dir():
            shutil.copytree(
                source,
                target / item,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
            )
        else:
            shutil.copy2(source, target / item)


def run_one(mutation: dict[str, str]) -> bool:
    with tempfile.TemporaryDirectory(prefix="negctl-") as raw:
        workdir = Path(raw)
        copy_repository(workdir)
        target = workdir / mutation["file"]
        original = target.read_text(encoding="utf-8")
        hits = original.count(mutation["old"])
        if hits != 1:
            print(
                "MUTATION|name={}|file={}|applied=NO ({} matches)|result=FAIL".format(
                    mutation["name"], mutation["file"], hits
                )
            )
            return False
        target.write_text(original.replace(mutation["old"], mutation["new"]), encoding="utf-8")

        environment = dict(os.environ)
        environment["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            [sys.executable, "tools/ac_evidence.py", "--only", mutation["ac"], "--states", ""],
            cwd=str(workdir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )
        output = (completed.stdout or "") + (completed.stderr or "")
        failing = [line for line in output.splitlines() if line.endswith("FAIL")]
        detected = completed.returncode != 0 and bool(failing)
        print(
            "MUTATION|name={}|target={}|file={}|exit={}|expected=nonzero|detected={}".format(
                mutation["name"],
                mutation["ac"],
                mutation["file"],
                completed.returncode,
                "PASS" if detected else "FAIL",
            )
        )
        for line in failing[:3]:
            print("  first failure: " + line)
        if not detected:
            print(output[-1500:])
        return detected


def main() -> int:
    results = [run_one(mutation) for mutation in MUTATIONS]
    passed = sum(1 for ok in results if ok)
    print("NEGCTL: {} ({}/{})".format("PASS" if passed == len(results) else "FAIL", passed, len(results)))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
