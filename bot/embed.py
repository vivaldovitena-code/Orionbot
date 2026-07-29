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
    from bot.utils.appearance import resolve_embed_color

    return resolve_embed_color(bot, guild)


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
