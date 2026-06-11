from __future__ import annotations

from collections.abc import Callable
from typing import Any

from discord.ext import commands


def has_manage_guild() -> Callable[[Any], Any]:
    return commands.has_permissions(manage_guild=True)


def guild_only_admin() -> Callable[[Any], Any]:
    return commands.guild_only()(commands.has_permissions(manage_guild=True))


def module_enabled(section: str) -> Callable[[commands.Context], bool]:
    async def predicate(ctx: commands.Context) -> bool:
        if ctx.guild is None:
            return False
        bot = ctx.bot
        config = bot.get_config_section(ctx.guild.id, section)
        return bool(config.get("enabled", True))

    return commands.check(predicate)
