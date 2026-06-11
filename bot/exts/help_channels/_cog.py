from __future__ import annotations

from discord.ext import commands

from bot.bot import OrionBot


class HelpChannels(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="helpchannel", description="Mostra o estado do sistema de ajuda.")
    async def helpchannel(self, ctx: commands.Context[OrionBot]) -> None:
        if ctx.guild is None:
            return
        config = self.bot.get_config_section(ctx.guild.id, "help_channels")
        status = "ativo" if config.get("enabled", True) else "inativo"
        await ctx.send(f"Sistema de help channels: `{status}`")


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(HelpChannels(bot))
