from __future__ import annotations

import asyncio
from collections import defaultdict


class KeyedLocks:
    def __init__(self) -> None:
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def for_key(self, key: str) -> asyncio.Lock:
        return self._locks[key]
