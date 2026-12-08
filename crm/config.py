"""Runtime settings, read from environment variables only.

Every knob of the interaction write path is configurable and the defaults are
the values named by the order:

  CRM_DEFAULT_TZ             Asia/Shanghai   time zone used for naive datetime input
  CRM_INTERACTION_EDIT_DAYS  7               edit window, in days, after creation
  CRM_DATABASE_URL           (unset)         SQLAlchemy URL; only read by the app wiring
  CRM_AUTH_MODE              production      production (signed gateway headers) or dev
  CRM_GATEWAY_SECRET         (unset)         HMAC-SHA256 key, at least 16 characters
  CRM_GATEWAY_SKEW_SECONDS   300             allowed clock skew for the signed timestamp
  CRM_ENV                    development     production refuses dev auth mode at startup

Production is the default and it fails closed: a Settings object that cannot
verify its gateway secret raises at construction time, so a misconfigured
process stops before it serves a single request. Dev mode accepts bare identity
headers, exists for local tests only, logs a warning at startup, and is refused
outright when CRM_ENV=production.

Secrets are never read from files and never logged.
"""

from __future__ import annotations

import os
import logging
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

AUTH_MODES = ("production", "dev")
MIN_SECRET_LENGTH = 16

_log = logging.getLogger("crm.auth")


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
    auth_mode: str = "production"
    gateway_secret: str | None = None
    gateway_skew_seconds: int = 300
    environment: str = "development"

    def __post_init__(self) -> None:
        mode = (self.auth_mode or "").strip().lower()
        if mode not in AUTH_MODES:
            raise ConfigError(
                "CRM_AUTH_MODE must be one of production, dev; got {!r}".format(self.auth_mode)
            )
        object.__setattr__(self, "auth_mode", mode)
        secret = (self.gateway_secret or "").strip()
        object.__setattr__(self, "gateway_secret", secret or None)
        environment = (self.environment or "").strip().lower()
        object.__setattr__(self, "environment", environment)
        if mode == "dev":
            if environment == "production":
                raise ConfigError("refusing dev auth in production environment")
            _log.warning(
                "dev auth mode: bare identity headers are trusted; never run this "
                "mode in production"
            )
        if mode == "production" and len(secret) < MIN_SECRET_LENGTH:
            raise ConfigError(
                "CRM_AUTH_MODE=production requires CRM_GATEWAY_SECRET with at least "
                "{} characters; refusing to start with unsigned identity headers".format(
                    MIN_SECRET_LENGTH
                )
            )

    @property
    def tzinfo(self) -> ZoneInfo:
        return _zone(self.default_tz)

    @property
    def dev_mode(self) -> bool:
        return self.auth_mode == "dev"

    @classmethod
    def from_env(cls) -> "Settings":
        tz = (os.environ.get("CRM_DEFAULT_TZ") or "Asia/Shanghai").strip() or "Asia/Shanghai"
        _zone(tz)  # fail fast on a broken value instead of on the first request
        return cls(
            default_tz=tz,
            edit_days=_int_env("CRM_INTERACTION_EDIT_DAYS", 7, 0),
            database_url=(os.environ.get("CRM_DATABASE_URL") or "").strip() or None,
            auth_mode=(os.environ.get("CRM_AUTH_MODE") or "production").strip() or "production",
            gateway_secret=(os.environ.get("CRM_GATEWAY_SECRET") or "").strip() or None,
            gateway_skew_seconds=_int_env("CRM_GATEWAY_SKEW_SECONDS", 300, 1),
            environment=(os.environ.get("CRM_ENV") or "development").strip()
            or "development",
        )
