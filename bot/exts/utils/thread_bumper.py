from __future__ import annotations


def should_bump(last_message_seconds: int, threshold_seconds: int) -> bool:
    return last_message_seconds >= threshold_seconds
