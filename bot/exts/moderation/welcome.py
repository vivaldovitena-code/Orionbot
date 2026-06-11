from __future__ import annotations

from discord.ext import commands

from bot.bot import OrionBot
from bot.embed import make_embed
from bot.utils.channel import resolve_text_channel


class Welcome(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member) -> None:
        config = self.bot.get_config_section(member.guild.id, "welcome")
        if not config.get("enabled", True):
            return
        message = str(config.get("message") or "Bem-vindo(a), {member}!").format(member=member.mention)
        channel = resolve_text_channel(member.guild, config.get("channel_id"))
        if channel:
            await channel.send(embed=make_embed(self.bot, member.guild, description=message))
        if config.get("send_dm"):
            await member.send(message)


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(Welcome(bot))
