from __future__ import annotations

import re
from datetime import timedelta

from discord.ext import commands


class Snowflake(commands.Converter[int]):
    async def convert(self, ctx: commands.Context, argument: str) -> int:
        if not argument.isdigit() or len(argument) < 15:
            raise commands.BadArgument("ID Discord invalido.")
        return int(argument)


class Duration(commands.Converter[timedelta]):
    pattern = re.compile(r"(?P<value>\d+)(?P<unit>[smhd])", re.IGNORECASE)
    multipliers = {"s": 1, "m": 60, "h": 3600, "d": 86400}

    async def convert(self, ctx: commands.Context, argument: str) -> timedelta:
        seconds = 0
        for match in self.pattern.finditer(argument):
            seconds += int(match.group("value")) * self.multipliers[match.group("unit").lower()]
        if seconds <= 0:
            raise commands.BadArgument("Duracao invalida. Exemplo: 10m, 2h, 7d.")
        return timedelta(seconds=seconds)


class ExtensionName(commands.Converter[str]):
    async def convert(self, ctx: commands.Context, argument: str) -> str:
        cleaned = argument.replace("/", ".").replace("\\", ".").strip(".")
        if cleaned.startswith("bot.exts."):
            return cleaned
        return f"bot.exts.{cleaned}"
