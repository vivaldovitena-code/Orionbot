from __future__ import annotations

from collections.abc import Iterable


def human_join(values: Iterable[str], *, final: str = "e") -> str:
    items = list(values)
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} {final} {items[-1]}"


def clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, value))
