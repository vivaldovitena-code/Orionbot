from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import discord

from bot.bot import OrionBot
from bot.embed import make_embed
from bot.exts.backend.menu import BackToModuleButton, ConfigPanelView, HomeButton


def section_embed(
    bot: OrionBot,
    guild: discord.Guild | None,
    *,
    section: str,
    title: str,
    description: str,
    config: Mapping[str, Any],
) -> discord.Embed:
    section_config = config.get(section, {})
    if not isinstance(section_config, Mapping):
        section_config = {}

    embed = make_embed(bot, guild, title=title, description=description)
    if section_config:
        formatted = json.dumps(section_config, indent=2, ensure_ascii=False)
        embed.add_field(name="Configuracao atual", value=f"```json\n{formatted[:950]}\n```", inline=False)
    else:
        embed.add_field(name="Configuracao atual", value="Nenhuma configuracao definida.", inline=False)
    return embed


class JsonConfigModal(discord.ui.Modal):
    def __init__(
        self,
        view: "SectionConfigView",
        current: Mapping[str, Any],
    ) -> None:
        super().__init__(title=f"Editar {view.title_text}")
        self.panel_view = view
        self.payload = discord.ui.TextInput(
            label="JSON da configuracao",
            style=discord.TextStyle.paragraph,
            required=True,
            default=json.dumps(current, indent=2, ensure_ascii=False),
            max_length=3000,
        )
        self.add_item(self.payload)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Configuracao disponivel apenas em servidores.", ephemeral=True)
            return

        try:
            data = json.loads(str(self.payload.value))
        except json.JSONDecodeError as exc:
            await interaction.response.send_message(f"JSON invalido: {exc}", ephemeral=True)
            return

        if not isinstance(data, dict):
            await interaction.response.send_message("A configuracao precisa ser um objeto JSON.", ephemeral=True)
            return

        self.panel_view.bot.update_guild_config(interaction.guild.id, self.panel_view.section, data)
        config = self.panel_view.bot.get_guild_config(interaction.guild.id)
        embed = section_embed(
            self.panel_view.bot,
            interaction.guild,
            section=self.panel_view.section,
            title=self.panel_view.title_text,
            description=self.panel_view.description,
            config=config,
        )
        view = SectionConfigView(
            self.panel_view.bot,
            self.panel_view.owner_id,
            self.panel_view.module_slug,
            section=self.panel_view.section,
            title=self.panel_view.title_text,
            description=self.panel_view.description,
            defaults=self.panel_view.defaults,
        )
        await interaction.response.edit_message(embed=embed, view=view)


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
        embed = section_embed(
            view.bot,
            interaction.guild,
            section=view.section,
            title=view.title_text,
            description=view.description,
            config=view.bot.get_guild_config(interaction.guild.id),
        )
        await interaction.response.edit_message(embed=embed, view=view)


class EditJsonButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Editar JSON", style=discord.ButtonStyle.secondary)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SectionConfigView = self.view
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        current = view.bot.get_config_section(interaction.guild.id, view.section)
        await interaction.response.send_modal(JsonConfigModal(view, current))


class ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar", style=discord.ButtonStyle.danger)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SectionConfigView = self.view
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return

        view.bot.update_guild_config(interaction.guild.id, view.section, dict(view.defaults))
        embed = section_embed(
            view.bot,
            interaction.guild,
            section=view.section,
            title=view.title_text,
            description=view.description,
            config=view.bot.get_guild_config(interaction.guild.id),
        )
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
    ) -> None:
        super().__init__(bot, owner_id, module_slug)
        self.section = section
        self.title_text = title
        self.description = description
        self.defaults = dict(defaults or {"enabled": True})
        self.add_item(ToggleEnabledButton())
        self.add_item(EditJsonButton())
        self.add_item(ResetButton())
        self.add_item(BackToModuleButton(module_slug))
        self.add_item(HomeButton())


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
