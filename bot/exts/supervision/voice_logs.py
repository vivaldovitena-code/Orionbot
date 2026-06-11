from __future__ import annotations


def voice_state_summary(before, after) -> str:
    return f"{before.channel} -> {after.channel}"
