from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from bot import constants
from bot.embed import parse_color

if TYPE_CHECKING:
    from bot.bot import OrionBot

SECTION = "appearance"


def _appearance_section(bot: Any, guild_id: int | str) -> dict[str, Any]:
    return bot.get_config_section(guild_id, SECTION)


def appearance_enabled(bot: Any, guild_id: int | str) -> bool:
    return bool(_appearance_section(bot, guild_id).get("enabled", True))


def get_guild_prefix(bot: Any, guild_id: int | str) -> str:
    """Prefixo efectivo do servidor (painel Aparencia > legado > default)."""
    config = bot.get_guild_config(guild_id)
    default = constants.DEFAULT_PREFIX

    if appearance_enabled(bot, guild_id):
        custom = _appearance_section(bot, guild_id).get("prefix")
        if custom:
            return str(custom)

    legacy = config.get("prefix")
    if legacy:
        return str(legacy)

    return default


def get_guild_embed_color_int(bot: Any, guild_id: int | str) -> int | None:
    """
    Cor personalizada dos embeds, se configurada.
    None = manter a cor que cada embed ja define.
    """
    if not appearance_enabled(bot, guild_id):
        return _legacy_embed_color_int(bot.get_guild_config(guild_id))

    appearance = _appearance_section(bot, guild_id)
    hex_val = appearance.get("embed_color")
    if hex_val:
        try:
            return parse_color(str(hex_val))
        except ValueError:
            pass

    return _legacy_embed_color_int(bot.get_guild_config(guild_id))


def _legacy_embed_color_int(config: dict[str, Any]) -> int | None:
    raw = config.get("embed_color")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return parse_color(raw)
        except ValueError:
            return None
    return None


def resolve_embed_color(bot: Any, guild: discord.Guild | None) -> int:
    if guild is None:
        return constants.DEFAULT_EMBED_COLOR
    custom = get_guild_embed_color_int(bot, guild.id)
    if custom is not None:
        return custom
    return constants.DEFAULT_EMBED_COLOR


def apply_guild_embed_color(
    bot: Any,
    guild: discord.Guild | None,
    embed: discord.Embed | None,
) -> discord.Embed | None:
    if embed is None or guild is None:
        return embed
    custom = get_guild_embed_color_int(bot, guild.id)
    if custom is not None:
        embed.colour = discord.Colour(custom)
    return embed


def apply_guild_embed_colors(
    bot: Any,
    guild: discord.Guild | None,
    embeds: list[discord.Embed] | None,
) -> list[discord.Embed] | None:
    if not embeds or guild is None:
        return embeds
    for embed in embeds:
        apply_guild_embed_color(bot, guild, embed)
    return embeds
