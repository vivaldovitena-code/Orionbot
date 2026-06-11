from __future__ import annotations

from collections import OrderedDict
from typing import Generic, TypeVar

T = TypeVar("T")


class MessageCache(Generic[T]):
    def __init__(self, limit: int = 500) -> None:
        self.limit = limit
        self._data: OrderedDict[int, T] = OrderedDict()

    def put(self, message_id: int, value: T) -> None:
        self._data[message_id] = value
        self._data.move_to_end(message_id)
        while len(self._data) > self.limit:
            self._data.popitem(last=False)

    def get(self, message_id: int) -> T | None:
        return self._data.get(message_id)
