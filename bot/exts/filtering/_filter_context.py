from __future__ import annotations

from dataclasses import dataclass

import discord


@dataclass(slots=True)
class FilterContext:
    message: discord.Message
    config: dict

    @property
    def content(self) -> str:
        return self.message.content.lower()
