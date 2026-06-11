from __future__ import annotations

from discord import app_commands
from discord.ext import commands

from bot.bot import OrionBot


class Extensions(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="reloadext", description="Recarrega uma extensao.")
    @app_commands.default_permissions(administrator=True)
    @commands.is_owner()
    async def reloadext(self, ctx: commands.Context[OrionBot], extension: str) -> None:
        extension = extension.replace("/", ".").replace("\\", ".").strip(".")
        if not extension.startswith("bot.exts."):
            extension = f"bot.exts.{extension}"
        await self.bot.reload_extension(extension)
        await ctx.send(f"Extensao `{extension}` recarregada.")


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(Extensions(bot))
