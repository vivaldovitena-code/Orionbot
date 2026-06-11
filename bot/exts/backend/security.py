from __future__ import annotations

from discord.ext import commands

from bot.bot import OrionBot


class Security(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message) -> None:
        if message.author.bot:
            return


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(Security(bot))
