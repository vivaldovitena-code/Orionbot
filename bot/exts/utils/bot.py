from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from bot.bot import OrionBot
from bot.embed import parse_color


class BotConfiguration(commands.Cog):
    config = app_commands.Group(name="config", description="Configuracao do servidor.")
    cor = app_commands.Group(name="cor", description="Configuracao de cores do bot.")

    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @config.command(name="prefix", description="Altera o prefixo de comandos deste servidor.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(novo_prefixo="Novo prefixo. Exemplo: !, ?, .")
    async def config_prefix(self, interaction: discord.Interaction, novo_prefixo: str) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return

        if len(novo_prefixo) > 8:
            await interaction.response.send_message("O prefixo deve ter no maximo 8 caracteres.", ephemeral=True)
            return

        self.bot.update_guild_config(interaction.guild.id, "prefix", novo_prefixo)
        self.bot.update_config_section(
            interaction.guild.id,
            "appearance",
            {"prefix": novo_prefixo},
        )
        await interaction.response.send_message(
            f"Prefixo atualizado para `{novo_prefixo}` neste servidor.",
            ephemeral=True,
        )

    @cor.command(name="bot", description="Define a cor padrao dos embeds do bot.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(cor="Cor em hexadecimal. Exemplo: #FFFFFF ou 5865F2")
    async def cor_bot(self, interaction: discord.Interaction, cor: str) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
            return

        try:
            color = parse_color(cor)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return

        self.bot.update_guild_config(interaction.guild.id, "embed_color", color)
        self.bot.update_config_section(
            interaction.guild.id,
            "appearance",
            {"embed_color": f"#{color:06X}"},
        )
        await interaction.response.send_message(
            f"Cor dos embeds atualizada para `#{color:06X}`.",
            ephemeral=True,
        )


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(BotConfiguration(bot))
