from __future__ import annotations

from discord.ext import commands

from bot.bot import OrionBot


class Ping(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="ping", description="Mostra a latencia do bot.")
    async def ping(self, ctx: commands.Context[OrionBot]) -> None:
        await ctx.send(f"Pong! `{self.bot.latency * 1000:.0f}ms`")


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(Ping(bot))
