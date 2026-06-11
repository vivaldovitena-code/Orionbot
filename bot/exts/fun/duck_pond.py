from __future__ import annotations

from random import choice

from discord.ext import commands

from bot.bot import OrionBot

DUCKS = ["quack", "quack quack", "pato encontrado"]


class DuckPond(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="duck", description="Mensagem aleatoria do duck pond.")
    async def duck(self, ctx: commands.Context[OrionBot]) -> None:
        await ctx.send(choice(DUCKS))


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(DuckPond(bot))
