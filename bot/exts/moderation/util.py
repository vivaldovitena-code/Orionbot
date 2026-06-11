from __future__ import annotations

from discord import app_commands
from discord.ext import commands

from bot.bot import OrionBot


class ModerationUtil(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="slowmode", description="Define slowmode do canal atual.")
    @app_commands.default_permissions(manage_channels=True)
    @commands.has_permissions(manage_channels=True)
    async def slowmode(self, ctx: commands.Context[OrionBot], segundos: int) -> None:
        if ctx.guild is None or not hasattr(ctx.channel, "edit"):
            return
        await ctx.channel.edit(slowmode_delay=max(0, min(segundos, 21600)))
        await ctx.send(f"Slowmode definido para `{segundos}` segundo(s).")


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(ModerationUtil(bot))
