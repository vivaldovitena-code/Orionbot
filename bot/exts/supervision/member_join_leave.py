from __future__ import annotations

from discord.ext import commands

from bot.bot import OrionBot
from bot.utils.modlog import send_modlog


class MemberJoinLeave(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_remove(self, member) -> None:
        await send_modlog(self.bot, member.guild, "Membro saiu", f"{member} saiu do servidor.")


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(MemberJoinLeave(bot))
