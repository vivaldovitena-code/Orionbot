from __future__ import annotations

from discord.ext import commands

from bot.bot import OrionBot
from bot.utils.modlog import send_modlog


class MessageLogs(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message_delete(self, message) -> None:
        if message.guild is None or message.author.bot:
            return
        config = self.bot.get_config_section(message.guild.id, "supervision")
        if config.get("message_logs", True):
            await send_modlog(self.bot, message.guild, "Mensagem apagada", message.content[:500])


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(MessageLogs(bot))
