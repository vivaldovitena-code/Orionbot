from __future__ import annotations

from typing import TypedDict


class FilteringSettings(TypedDict, total=False):
    enabled: bool
    blocked_words: list[str]
    block_links: bool
    anti_spam: bool
