from __future__ import annotations

import discord


async def create_help_channel(guild: discord.Guild, name: str, category_id: int | None = None):
    category = guild.get_channel(category_id) if category_id else None
    return await guild.create_text_channel(name=name, category=category)
