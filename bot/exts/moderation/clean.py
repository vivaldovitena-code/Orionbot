from __future__ import annotations

from discord import app_commands
from discord.ext import commands

from bot.bot import OrionBot


class Clean(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="clean", description="Remove mensagens do canal atual.")
    @app_commands.default_permissions(manage_messages=True)
    @commands.has_permissions(manage_messages=True)
    async def clean(self, ctx: commands.Context[OrionBot], quantidade: int) -> None:
        if ctx.guild is None or not hasattr(ctx.channel, "purge"):
            return
        config = self.bot.get_config_section(ctx.guild.id, "clean")
        limit = int(config.get("max_limit", 100))
        amount = max(1, min(quantidade, limit))
        deleted = await ctx.channel.purge(limit=amount)
        await ctx.send(f"{len(deleted)} mensagem(ns) removida(s).", delete_after=5)


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(Clean(bot))
