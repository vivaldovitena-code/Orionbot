from __future__ import annotations


def normalize_nickname(name: str) -> str:
    return name.strip()[:32]
