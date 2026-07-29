from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord
from discord.ext import commands

from bot.utils.appearance import apply_guild_embed_color, apply_guild_embed_colors

if TYPE_CHECKING:
    from bot.bot import OrionBot


class OrionContext(commands.Context["OrionBot"]):
    async def send(
        self,
        content: str | None = None,
        **kwargs: Any,
    ) -> discord.Message:
        guild = self.guild
        if guild is not None:
            apply_guild_embed_color(self.bot, guild, kwargs.get("embed"))
            apply_guild_embed_colors(self.bot, guild, kwargs.get("embeds"))
        return await super().send(content, **kwargs)
