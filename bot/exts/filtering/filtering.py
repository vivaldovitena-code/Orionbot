from __future__ import annotations

from discord.ext import commands

from bot.bot import OrionBot
from bot.exts.filtering._filter_context import FilterContext
from bot.exts.filtering._utils import contains_link


class Filtering(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message) -> None:
        if message.guild is None or message.author.bot:
            return
        config = self.bot.get_config_section(message.guild.id, "filtering")
        if not config.get("enabled", True):
            return
        ctx = FilterContext(message=message, config=config)
        blocked_words = [str(word).lower() for word in config.get("blocked_words", [])]
        if any(word in ctx.content for word in blocked_words):
            await message.delete()
            return
        if config.get("block_links") and contains_link(ctx.content):
            await message.delete()


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(Filtering(bot))
