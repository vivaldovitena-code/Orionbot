from __future__ import annotations

from datetime import datetime


def create_reminder(user_id: int, when: datetime, text: str) -> dict:
    return {"user_id": user_id, "when": when.isoformat(), "text": text}
