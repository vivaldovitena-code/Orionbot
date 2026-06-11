from __future__ import annotations

from datetime import UTC, datetime


def utc_now() -> datetime:
    return datetime.now(UTC)


def format_dt(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()
