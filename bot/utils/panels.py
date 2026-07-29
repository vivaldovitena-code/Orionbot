from __future__ import annotations

from collections.abc import Awaitable, Mapping
from typing import Any, Callable, Optional

import discord

from bot.bot import OrionBot
from bot.embed import make_embed
from bot.exts.backend.menu import BackToModuleButton, ConfigPanelView, HomeButton

# Assinatura esperada para um "embed_builder" customizado de um modulo:
#   async def build_panel(guild: discord.Guild, bot: OrionBot, config: Mapping) -> discord.Embed
EmbedBuilder = Callable[[discord.Guild, OrionBot, Mapping[str, Any]], Awaitable[discord.Embed]]


def section_embed(
    bot: OrionBot,
    guild: discord.Guild | None,
    *,
    section: str,
    title: str,
    description: str,
    config: Mapping[str, Any],
) -> discord.Embed:
    embed = make_embed(bot, guild, title=title, description=description)
    return embed


# ---------------------------------------------------------------------------
# EditJsonButton mantido apenas para compatibilidade de import nos outros modulos.
# NAO e adicionado em nenhuma view — nao faz nada ao ser clicado.
# ---------------------------------------------------------------------------

class EditJsonButton(discord.ui.Button):
    """Stub de compatibilidade — removido funcionalmente, mantido para nao quebrar imports."""

    def __init__(self, *args, **kwargs) -> None:
        # Ignora qualquer argumento legado
        super().__init__(label="Editar JSON", style=discord.ButtonStyle.secondary)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            "Esta funcao foi desativada.", ephemeral=True
        )


class ToggleEnabledButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ativar/Desativar", style=discord.ButtonStyle.primary)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SectionConfigView = self.view
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return

        section = view.bot.get_config_section(interaction.guild.id, view.section)
        section["enabled"] = not bool(section.get("enabled", True))
        view.bot.save_guild_config()

        embed = await view.build_embed(interaction.guild)
        view.panel_message = interaction.message
        await interaction.response.edit_message(embed=embed, view=view)


class ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar", style=discord.ButtonStyle.danger)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SectionConfigView = self.view
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return

        view.bot.update_guild_config(interaction.guild.id, view.section, dict(view.defaults))
        embed = await view.build_embed(interaction.guild)
        view.panel_message = interaction.message
        await interaction.response.edit_message(embed=embed, view=view)


class SectionConfigView(ConfigPanelView):
    def __init__(
        self,
        bot: OrionBot,
        owner_id: int,
        module_slug: str,
        *,
        section: str,
        title: str,
        description: str,
        defaults: Mapping[str, Any] | None = None,
        embed_builder: Optional[EmbedBuilder] = None,
    ) -> None:
        super().__init__(bot, owner_id, module_slug)
        self.section = section
        self.title_text = title
        self.description = description
        self.defaults = dict(defaults or {"enabled": True})

        # Callback opcional, especifico de cada modulo, para construir um
        # embed "rico" (com status, contadores, etc). Se nao for passado,
        # cai no comportamento antigo (section_embed simples). Isso mantem
        # 100% de compatibilidade com modulos que nao passam embed_builder.
        self.embed_builder = embed_builder

        # Mensagem do painel principal. E preenchida automaticamente pelos
        # botoes nativos (Ativar/Desativar, Resetar) e pode ser preenchida
        # manualmente por sub-paineis para permitir refresh em tempo real
        # (ver refresh_panel() nos modulos que precisam disso).
        self.panel_message: Optional[discord.Message] = None

        self.add_item(ToggleEnabledButton())
        # EditJsonButton NAO e adicionado aqui
        self.add_item(ResetButton())
        self.add_item(BackToModuleButton(module_slug))
        self.add_item(HomeButton())

    async def build_embed(self, guild: discord.Guild) -> discord.Embed:
        """Constroi o embed atual do painel, usando o embed_builder do
        modulo se houver, ou o section_embed simples como fallback."""
        config = self.bot.get_guild_config(guild.id)
        if self.embed_builder is not None:
            return await self.embed_builder(guild, self.bot, config)
        return section_embed(
            self.bot,
            guild,
            section=self.section,
            title=self.title_text,
            description=self.description,
            config=config,
        )


async def build_section_panel(
    guild: discord.Guild,
    bot: OrionBot,
    config: Mapping[str, Any],
    *,
    section: str,
    title: str,
    description: str,
    defaults: Mapping[str, Any] | None = None,
) -> discord.Embed:
    current = bot.get_config_section(guild.id, section)
    if not current and defaults:
        current.update(defaults)
        bot.save_guild_config()
    return section_embed(bot, guild, section=section, title=title, description=description, config=config)