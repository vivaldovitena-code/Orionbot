from __future__ import annotations

from discord.ext import commands

from bot.bot import OrionBot
from bot.utils.bot_permissions import bot_permission, bot_permission_app


class Clean(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_command(
        name="clean",
        aliases=("clear",),
        description="Remove mensagens do canal atual.",
    )
    @bot_permission_app("clear", default_permissions=("manage_messages",))
    @bot_permission("clear", default_permissions=("manage_messages",))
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
