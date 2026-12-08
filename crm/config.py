"""Runtime settings, read from environment variables only.

Every knob of the interaction write path is configurable and the defaults are
the values named by the order:

  CRM_DEFAULT_TZ            Asia/Shanghai   time zone used for naive datetime input
  CRM_INTERACTION_EDIT_DAYS 7               edit window, in days, after creation
  CRM_DATABASE_URL          (unset)         SQLAlchemy URL; only read by the app wiring

Secrets are never read from files and never logged.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ConfigError(RuntimeError):
    """Raised when an environment value cannot be used."""


def _int_env(name: str, default: int, minimum: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}, got {value}")
    return value


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConfigError(f"unknown time zone in CRM_DEFAULT_TZ: {name!r}") from exc


@dataclass(frozen=True)
class Settings:
    """Immutable snapshot of the rules that are configurable."""

    default_tz: str = "Asia/Shanghai"
    edit_days: int = 7
    occurred_future_minutes: int = 5
    occurred_past_years: int = 3
    summary_min_len: int = 1
    summary_max_len: int = 5000
    next_action_max_days: int = 180
    database_url: str | None = None

    @property
    def tzinfo(self) -> ZoneInfo:
        return _zone(self.default_tz)

    @classmethod
    def from_env(cls) -> "Settings":
        tz = (os.environ.get("CRM_DEFAULT_TZ") or "Asia/Shanghai").strip() or "Asia/Shanghai"
        _zone(tz)  # fail fast on a broken value instead of on the first request
        return cls(
            default_tz=tz,
            edit_days=_int_env("CRM_INTERACTION_EDIT_DAYS", 7, 0),
            database_url=(os.environ.get("CRM_DATABASE_URL") or "").strip() or None,
        )
