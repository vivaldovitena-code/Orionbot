from __future__ import annotations

import discord


async def safe_send(destination: discord.abc.Messageable, content: str | None = None, **kwargs):
    try:
        return await destination.send(content, **kwargs)
    except discord.HTTPException:
        return None
