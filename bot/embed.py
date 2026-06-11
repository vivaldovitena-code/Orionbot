from __future__ import annotations

from typing import Any

import discord

from bot import constants


def parse_color(value: str) -> int:
    cleaned = value.strip().lower().replace("#", "0x")
    if not cleaned.startswith("0x"):
        cleaned = f"0x{cleaned}"
    color = int(cleaned, 16)
    if color < 0 or color > 0xFFFFFF:
        raise ValueError("A cor deve estar entre #000000 e #FFFFFF.")
    return color


def get_embed_color(bot: Any, guild: discord.Guild | None) -> int:
    if guild is None:
        return constants.DEFAULT_EMBED_COLOR
    config = bot.get_guild_config(guild.id)
    return int(config.get("embed_color", constants.DEFAULT_EMBED_COLOR))


def make_embed(
    bot: Any,
    guild: discord.Guild | None,
    *,
    title: str | None = None,
    description: str | None = None,
    **kwargs: Any,
) -> discord.Embed:
    return discord.Embed(
        title=title,
        description=description,
        color=discord.Color(get_embed_color(bot, guild)),
        **kwargs,
    )
