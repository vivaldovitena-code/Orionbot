"""
config_cargo_call.py - Sistema de Cargo em Call (OrionBot)

Comandos para gerenciar cargos em calls de voz.
"""
from __future__ import annotations

import copy
from typing import Any

import discord
from discord.ext import commands

from bot.utils.bot_permissions import bot_permission

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Cargo em Call",
    "description": "Gerenciar cargos automaticamente em calls de voz.",
}

SECTION = "config_cargo_call"
TITLE = "Cargo em Call"
DESCRIPTION = "Gerenciar cargos automaticamente em calls de voz."

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "cargo_id": None,
    "log_channel_id": None,
}

_COR_PAINEL = 0xFFFFFF

# ---------------------------------------------------------------------------
# Helpers de config
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = copy.deepcopy(value)
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _info_embed(text: str, *, title: str | None = None, color: int = _COR_PAINEL) -> discord.Embed:
    embed = discord.Embed(description=text, color=color)
    if title:
        embed.title = title
    return embed


def _fmt_cargo(guild: discord.Guild, cargo_id: int | None) -> str:
    if not cargo_id:
        return "Nao configurado."
    role = guild.get_role(cargo_id)
    return role.mention if role else f"Cargo removido (`{cargo_id}`)"


def _fmt_canal(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id:
        return "Nao configurado."
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else "Canal removido."

# ---------------------------------------------------------------------------
# Painel — build_panel
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)

    embed = discord.Embed(title=TITLE, color=_COR_PAINEL)

    status = "🟢 **Ativado**" if cfg.get("enabled", False) else "🔴 **Desativado**"
    embed.add_field(name="Status", value=status, inline=False)
    embed.add_field(name="Cargo", value=_fmt_cargo(guild, cfg.get("cargo_id")), inline=False)
    embed.add_field(name="Canal de Logs", value=_fmt_canal(guild, cfg.get("log_channel_id")), inline=False)
    embed.add_field(
        name="Observacoes",
        value=(
            "O cargo configurado sera automaticamente adicionado aos membros que entrarem em calls de voz.\n"
            "Comandos: `!cargocall <cargo>` para configurar o cargo."
        ),
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    if guild.icon:
        embed.set_footer(text=f"{guild.name}  |  ID: {guild.id}", icon_url=guild.icon.url)
    else:
        embed.set_footer(text=f"{guild.name}  |  ID: {guild.id}")

    view = ConfigView(bot, owner_id or 0, guild_id=guild.id)
    return embed, view


class ConfigView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, *, guild_id: int | None = None) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild_id = guild_id

        cfg = _cfg(bot, guild_id) if guild_id else copy.deepcopy(DEFAULTS)

        self.add_item(_ToggleButton(cfg.get("enabled", False)))
        self.add_item(_SetCargoButton())
        self.add_item(_ConfigLogsButton())
        self.add_item(_ResetButton())

    def _perm_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id


class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(v.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await interaction.message.edit(embed=embed, view=nv)


class _SetCargoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Cargo", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = _info_embed(
            "Mencione o **cargo** que sera adicionado aos membros em calls.\n\n"
            "Para remover o cargo configurado, escreva:\n`remover`\n\n"
            "Voce tem **30 segundos** para responder.",
            title="Configurar Cargo",
        )
        await interaction.response.send_message(embed=instrucoes, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await v.bot.wait_for("message", timeout=30.0, check=check)
        except Exception:
            return
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        cfg = _cfg(v.bot, interaction.guild_id)
        if msg.content.strip().lower() == "remover":
            cfg["cargo_id"] = None
        elif msg.role_mentions:
            cfg["cargo_id"] = msg.role_mentions[0].id
        else:
            content = msg.content.strip().strip("<@&>")
            if content.isdigit():
                cfg["cargo_id"] = int(content)

        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await panel_message.edit(embed=embed, view=nv)


class _ConfigLogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = _info_embed(
            "Mencione o **canal** onde os logs serao enviados.\n\n"
            "Para remover o canal configurado, escreva:\n`remover`\n\n"
            "Voce tem **30 segundos** para responder.",
            title="Configurar Canal de Logs",
        )
        await interaction.response.send_message(embed=instrucoes, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await v.bot.wait_for("message", timeout=30.0, check=check)
        except Exception:
            return
        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        cfg = _cfg(v.bot, interaction.guild_id)
        if msg.content.strip().lower() == "remover":
            cfg["log_channel_id"] = None
        elif msg.channel_mentions:
            cfg["log_channel_id"] = msg.channel_mentions[0].id
        else:
            content = msg.content.strip().strip("<#>")
            if content.isdigit():
                cfg["log_channel_id"] = int(content)

        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await panel_message.edit(embed=embed, view=nv)


class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(v.bot, interaction.guild_id)
        for key, value in DEFAULTS.items():
            cfg[key] = copy.deepcopy(value)
        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await interaction.message.edit(embed=embed, view=nv)


# ---------------------------------------------------------------------------
# Cog — comandos
# ---------------------------------------------------------------------------

class CargoCallCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.command(name="cargocall")
    @commands.guild_only()
    @bot_permission("cargo_call", default_permissions=("manage_roles",))
    async def cmd_cargocall(
        self,
        ctx: commands.Context,
        cargo: discord.Role,
    ) -> None:
        cfg = _cfg(self.bot, ctx.guild.id)
        cfg["cargo_id"] = cargo.id
        _save(self.bot)
        await ctx.reply(f"Cargo configurado para {cargo.mention}.")

    @commands.hybrid_command(name="cargocallpanel", description="Abre o painel de configuracao de Cargo em Call.")
    async def cmd_panel(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        embed, view = await build_panel(ctx.guild, self.bot, ctx.bot.get_guild_config(ctx.guild.id), owner_id=ctx.author.id)
        await ctx.send(embed=embed, view=view, ephemeral=True)


async def setup(bot: Any) -> None:
    await bot.add_cog(CargoCallCog(bot))