from __future__ import annotations

import logging

from discord.ext import commands

from bot.bot import OrionBot

log = logging.getLogger(__name__)


class StartupLogging(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        log.info("Backend logging ativo em %s servidor(es)", len(self.bot.guilds))


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(StartupLogging(bot))
