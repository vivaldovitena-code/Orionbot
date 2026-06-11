from __future__ import annotations

from discord.ext import commands

from bot.bot import OrionBot
from bot.embed import make_embed


class Information(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="serverinfo", description="Mostra informacoes do servidor.")
    async def serverinfo(self, ctx: commands.Context[OrionBot]) -> None:
        if ctx.guild is None:
            return
        embed = make_embed(self.bot, ctx.guild, title=ctx.guild.name)
        embed.add_field(name="Membros", value=str(ctx.guild.member_count), inline=True)
        embed.add_field(name="ID", value=str(ctx.guild.id), inline=True)
        await ctx.send(embed=embed)


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(Information(bot))
