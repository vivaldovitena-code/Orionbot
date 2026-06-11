from __future__ import annotations

import discord

from bot.embed import make_embed
from bot.utils.channel import resolve_text_channel


async def send_modlog(bot, guild: discord.Guild, title: str, description: str) -> None:
    config = bot.get_config_section(guild.id, "mod_log")
    channel = resolve_text_channel(guild, config.get("channel_id"))
    if channel is None:
        return
    await channel.send(embed=make_embed(bot, guild, title=title, description=description))
