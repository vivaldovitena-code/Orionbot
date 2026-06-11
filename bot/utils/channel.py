from __future__ import annotations

import discord


def resolve_text_channel(guild: discord.Guild, channel_id: int | None) -> discord.TextChannel | None:
    if channel_id is None:
        return None
    channel = guild.get_channel(channel_id)
    return channel if isinstance(channel, discord.TextChannel) else None
