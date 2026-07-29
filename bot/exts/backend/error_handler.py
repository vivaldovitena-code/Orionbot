from __future__ import annotations

import logging

from discord import app_commands
from discord.ext import commands

from bot.bot import OrionBot
from bot.utils.bot_permissions import BotPermissionAppError

log = logging.getLogger(__name__)


class ErrorHandler(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_app_command_error(self, interaction, error) -> None:
        if isinstance(error, (BotPermissionAppError, app_commands.CheckFailure)):
            if interaction.response.is_done():
                await interaction.followup.send("Voce nao tem permissao para usar este comando.", ephemeral=True)
            else:
                await interaction.response.send_message(
                    "Voce nao tem permissao para usar este comando.",
                    ephemeral=True,
                )
            return

        log.exception("Erro em slash command", exc_info=error)
        if interaction.response.is_done():
            await interaction.followup.send("Ocorreu um erro ao executar o comando.", ephemeral=True)
        else:
            await interaction.response.send_message("Ocorreu um erro ao executar o comando.", ephemeral=True)


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(ErrorHandler(bot))
