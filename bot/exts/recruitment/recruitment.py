from __future__ import annotations

from discord.ext import commands

from bot.bot import OrionBot


class Recruitment(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="recruitment", description="Mostra o estado do recrutamento.")
    async def recruitment(self, ctx: commands.Context[OrionBot]) -> None:
        if ctx.guild is None:
            return
        config = self.bot.get_config_section(ctx.guild.id, "recruitment")
        status = "ativo" if config.get("enabled", True) else "inativo"
        await ctx.send(f"Recrutamento: `{status}`")


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(Recruitment(bot))
