from __future__ import annotations

import asyncio
import re
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------



MENU_INFO = {

    "name": "Auto Cargo",

    "description": "Atribuicao automatica de cargos para membros, bots e boosters.",

}



SECTION = "config_help_autocargo"

TITLE = "Auto Cargo"

DESCRIPTION = "Atribuicao automatica de cargos para membros, bots e boosters."



DEFAULTS: dict[str, Any] = {

    "enabled": False,

    "member_role_id": None,

    "bot_role_id": None,

    "booster_role_id": None,

}




# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = value
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _role_display(guild: discord.Guild, role_id: int | None) -> str:
    if not role_id:
        return "`Nenhum`"
    role = guild.get_role(role_id)
    return role.mention if role else "`Cargo removido`"


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


# ---------------------------------------------------------------------------
# Panel builder
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)
    enabled = cfg.get("enabled", False)

    status_icon = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"
    status_text = "(Ativado)" if enabled else "(Desativado)"

    embed = discord.Embed(
        title="Auto Cargo",
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Informacoes",
        value=(
            f"Status: {status_icon} **{status_text}**\n"
            f"Cargo Membros:  {_role_display(guild, cfg.get('member_role_id'))}\n"
            f"Cargo Bots:  {_role_display(guild, cfg.get('bot_role_id'))}\n"
            f"Cargo Boosters:  {_role_display(guild, cfg.get('booster_role_id'))}"
        ),
        inline=False,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Observacoes",
        value=(
            "> Cargo de membros sera dado apenas **para (pessoas)** ao entrar no servidor.\n"
            "> Cargo de bots sera dado apenas **para bots**, ao entrar no servidor.\n"
            "> Cargo de Booster sera dado quando alguem impulsionar seu servidor!"
        ),
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)

    view = ConfigView(bot, owner_id or 0, "help_channels", guild_id=guild.id)
    return embed, view


# ---------------------------------------------------------------------------
# Config View
# ---------------------------------------------------------------------------

class ConfigView(discord.ui.View):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        module_slug: str,
        *,
        guild_id: int | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

        cfg = _cfg(bot, guild_id) if guild_id else dict(DEFAULTS)
        enabled = cfg.get("enabled", False)

        # Row 0 — navegacao e acoes principais
        self.add_item(_BackButton(module_slug))
        self.add_item(_ToggleButton(enabled))
        self.add_item(_SetRoleButton("member_role_id", "Definir Cargo Membro", discord.ButtonStyle.secondary, row=0))
        self.add_item(_SetRoleButton("bot_role_id", "Definir Cargo Bot", discord.ButtonStyle.secondary, row=0))
        self.add_item(_SetRoleButton("booster_role_id", "Definir Cargo Booster", discord.ButtonStyle.secondary, row=0))

        # Row 1 — reset
        self.add_item(_ResetButton())


class _BackButton(discord.ui.Button):
    def __init__(self, module_slug: str) -> None:
        super().__init__(
            label="Voltar",
            style=discord.ButtonStyle.primary,
            row=0,
        )
        self.module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        from bot.exts.backend.menu import go_back_to_module
        await go_back_to_module(interaction, self.module_slug)


class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(view.bot)
        await _refresh(interaction, view)


class _SetRoleButton(discord.ui.Button):
    def __init__(self, key: str, label: str, style: discord.ButtonStyle, row: int) -> None:
        super().__init__(label=label, style=style, row=row)
        self.key = key

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"Definir — {self.label}",
            description="Mencione o cargo no chat ou envie o ID. Escreva `resetar` para limpar.",
            color=0x3498DB,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return (
                m.author.id == interaction.user.id
                and m.channel.id == interaction.channel_id
            )

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "resetar":
            cfg[self.key] = None
            _save(view.bot)
            await interaction.followup.send("Cargo removido.", ephemeral=True)
        else:
            # Tenta extrair ID de mencao ou numero direto
            match = re.search(r"\d{17,20}", val)
            if match:
                role_id = int(match.group())
                role = interaction.guild.get_role(role_id)
                if role:
                    cfg[self.key] = role_id
                    _save(view.bot)
                    await interaction.followup.send(
                        f"Cargo definido: {role.mention}", ephemeral=True
                    )
                else:
                    await interaction.followup.send("Cargo nao encontrado.", ephemeral=True)
            else:
                await interaction.followup.send("Mencione o cargo ou envie um ID valido.", ephemeral=True)

        await _refresh(interaction, view)


class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Resetar Tudo",
            style=discord.ButtonStyle.danger,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        for k, v in DEFAULTS.items():
            cfg[k] = v
        _save(view.bot)
        await _refresh(interaction, view)


# ---------------------------------------------------------------------------
# Refresh helper
# ---------------------------------------------------------------------------

async def _refresh(interaction: discord.Interaction, view: ConfigView) -> None:
    embed, new_view = await build_panel(
        interaction.guild,
        view.bot,
        view.bot.get_guild_config(interaction.guild_id),
        owner_id=view.owner_id,
    )
    await interaction.message.edit(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# Listener Cog
# ---------------------------------------------------------------------------

class AutoCargoListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return

        if member.bot:
            role_id = cfg.get("bot_role_id")
        else:
            role_id = cfg.get("member_role_id")

        if not role_id:
            return
        role = member.guild.get_role(role_id)
        if role:
            try:
                await member.add_roles(role, reason="Auto Cargo")
            except Exception:
                pass

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        cfg = _cfg(self.bot, after.guild.id)
        if not cfg.get("enabled", False):
            return

        booster_role_id = cfg.get("booster_role_id")
        if not booster_role_id:
            return

        # Detecta quando o membro comeca a impulsionar
        if before.premium_since is None and after.premium_since is not None:
            role = after.guild.get_role(booster_role_id)
            if role and role not in after.roles:
                try:
                    await after.add_roles(role, reason="Auto Cargo Booster")
                except Exception:
                    pass

        # Detecta quando o membro para de impulsionar
        if before.premium_since is not None and after.premium_since is None:
            role = after.guild.get_role(booster_role_id)
            if role and role in after.roles:
                try:
                    await after.remove_roles(role, reason="Auto Cargo Booster removido")
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(AutoCargoListener(bot))