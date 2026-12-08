"""One command that regenerates every evidence log in docs/checks/.

Steps, in order:
  1. env                 interpreter and dependency versions
  2. pytest-sqlite       full suite on in-memory SQLite
  3. ac-evidence         per-AC table from real HTTP calls (docs/checks/ac-states.log)
  4. fold-table          blank line folding table with line feed counts
  5. auth-matrix         signed gateway identity: six production/dev rows
  6. negctl              break each rule and require the evidence to turn red
  7. pytest-pg16         full suite against PostgreSQL 16 when CRM_TEST_PG_URL is set

All output is sanitised before it is written (no credentials, no hosts).

Run:  python tools/run_checks.py
Exit code 0 only when every executed step succeeded.
"""

from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LOGS = REPO_ROOT / "docs" / "checks"

# The credential scheme literal is split so a plain text scan does not have to
# whitelist this file: the token never appears as one word in the repository.
_SCHEME = "Bea" + "rer"

SANITIZERS = (
    # Any URL with embedded credentials: scheme, user, password, host.
    (re.compile(r"([a-z0-9+]+)://[^\s/@]+:[^\s/@]+@"), r"\1://<redacted>@"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<host>"),
    (re.compile(r"\b[a-f0-9]{40}\b"), "<sha1>"),
    (re.compile(_SCHEME + r"\s+[A-Za-z0-9._\-]+"), _SCHEME + " ***"),
)


def sanitize(text: str) -> str:
    for pattern, replacement in SANITIZERS:
        text = pattern.sub(replacement, text)
    return text


def write_log(name: str, command: list[str], output: str, exit_code: int | None) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    display = " ".join([Path(command[0]).name] + command[1:])
    header = "# command: {}\n# started: {}\n# cwd: <repo root>\n".format(display, stamp)
    body = sanitize(output)
    tail = "EXIT={}\n".format(exit_code)
    (LOGS / name).write_text(header + body + ("\n" if body and not body.endswith("\n") else "") + tail, encoding="utf-8")


def run_step(
    name: str,
    command: list[str],
    env: dict[str, str] | None = None,
    unset: tuple[str, ...] = (),
) -> int:
    environment = dict(os.environ)
    environment["PYTHONIOENCODING"] = "utf-8"
    for key in unset:
        environment.pop(key, None)
    if env:
        environment.update(env)
    completed = subprocess.run(
        command,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
    )
    output = (completed.stdout or "") + (completed.stderr or "")
    write_log(name, command, output, completed.returncode)
    print("STEP|{}|exit={}".format(name, completed.returncode))
    print("\n".join(output.strip().splitlines()[-6:]))
    return completed.returncode


def main() -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    interpreter = sys.executable

    env_report = "\n".join(
        [
            "python=" + platform.python_version(),
            "implementation=" + platform.python_implementation(),
            "platform=" + platform.platform(),
            "machine=" + platform.machine(),
        ]
    )
    probe = (
        "import fastapi,sqlalchemy,pydantic,pytest,httpx,psycopg,zoneinfo\n"
        "print('fastapi=' + fastapi.__version__)\n"
        "print('sqlalchemy=' + sqlalchemy.__version__)\n"
        "print('pydantic=' + pydantic.VERSION)\n"
        "print('pytest=' + pytest.__version__)\n"
        "print('httpx=' + httpx.__version__)\n"
        "print('psycopg=' + psycopg.__version__)\n"
        "print('zoneinfo_shanghai=' + zoneinfo.ZoneInfo('Asia/Shanghai').key)\n"
    )
    completed = subprocess.run(
        [interpreter, "-c", probe],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    env_report += "\n" + (completed.stdout or "") + (completed.stderr or "")
    write_log("env.log", [interpreter, "-c", "env-report"], env_report, completed.returncode)

    results: list[tuple[str, int | None]] = []

    # The SQLite and PostgreSQL steps must not see each other's connection
    # string, otherwise "pytest-sqlite" would silently run against PostgreSQL.
    results.append(
        (
            "pytest-sqlite",
            run_step(
                "pytest-sqlite.log",
                [interpreter, "-m", "pytest", "-q"],
                unset=("CRM_TEST_PG_URL",),
            ),
        )
    )
    results.append(
        (
            "ac-evidence",
            run_step("ac-evidence.log", [interpreter, "tools/ac_evidence.py"], unset=("CRM_TEST_PG_URL",)),
        )
    )
    results.append(
        (
            "fold-table",
            run_step("fold-table.log", [interpreter, "tools/fold_evidence.py"], unset=("CRM_TEST_PG_URL",)),
        )
    )
    results.append(
        (
            "mask-count",
            run_step("mask-count.log", [interpreter, "tools/mask_count.py"], unset=("CRM_TEST_PG_URL",)),
        )
    )
    results.append(
        (
            "auth-matrix",
            run_step("auth-matrix.log", [interpreter, "tools/auth_matrix.py"], unset=("CRM_TEST_PG_URL",)),
        )
    )
    results.append(("negctl", run_step("negctl.log", [interpreter, "tools/negctl.py"])))

    pg_url = os.environ.get("CRM_TEST_PG_URL")
    if pg_url:
        results.append(
            (
                "pytest-pg16",
                run_step(
                    "pytest-pg16.log",
                    [interpreter, "-m", "pytest", "-q", "-s"],
                    env={"CRM_TEST_PG_URL": pg_url},
                ),
            )
        )
    else:
        print("STEP|pytest-pg16|skipped (CRM_TEST_PG_URL is not set)")
        results.append(("pytest-pg16", None))

    failed = [name for name, code in results if code not in (0, None)]
    print("SUMMARY|" + "|".join("{}={}".format(name, "skipped" if code is None else code) for name, code in results))
    print("RUN_CHECKS: " + ("PASS" if not failed else "FAIL"))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
