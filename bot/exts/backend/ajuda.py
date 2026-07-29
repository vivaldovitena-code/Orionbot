from __future__ import annotations

import discord
from discord.ext import commands

from bot.bot import OrionBot
from bot.utils.prefix_help import build_help_embeds


class Ajuda(commands.Cog):
    """Comando de ajuda dinâmico com todos os comandos de prefixo por categoria."""

    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.command(name="ajuda", aliases=("help", "comandos"))
    async def ajuda(self, ctx: commands.Context[OrionBot]) -> None:
        embeds = build_help_embeds(self.bot, ctx.guild)
        if not embeds:
            await ctx.send("Nenhum comando de prefixo encontrado.")
            return

        await ctx.send(embeds=embeds[:10])


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(Ajuda(bot))
