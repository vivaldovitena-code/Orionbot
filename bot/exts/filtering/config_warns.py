"""
config_warns.py - Modulo de Advertencias (OrionBot)

Sistema de advertencias com 3 cargos progressivos.
Apos 3 advertencias o membro e punido com a acao definida.
"""
from __future__ import annotations

import asyncio
import copy
import re
from datetime import datetime, timezone
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------
MENU_INFO = {
    "name": "Advertencias",
    "description": "Sistema de advertencias com cargos progressivos e acao automatica.",
}

SECTION     = "config_warns"
TITLE       = "Advertencias"
DESCRIPTION = "Sistema de advertencias com cargos progressivos e acao automatica."

DEFAULTS: dict[str, Any] = {
    "enabled":      False,
    "cargo_adv1":   None,   # ID do cargo da 1a advertencia
    "cargo_adv2":   None,   # ID do cargo da 2a advertencia
    "cargo_adv3":   None,   # ID do cargo da 3a advertencia
    "acao":         None,   # "kick" | "ban" | "timeout" | None
    "log_channel":  None,   # ID do canal de logs
    "warns":        {},     # { "user_id": int (0-3) }
}

ACOES_VALIDAS = ["kick", "ban", "timeout"]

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


# ---------------------------------------------------------------------------
# Helpers de UI
# ---------------------------------------------------------------------------

def _footer(embed: discord.Embed, guild: discord.Guild, bot: Any) -> None:
    icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=guild.name, icon_url=icon or discord.Embed.Empty)
    if bot.user and bot.user.avatar:
        embed.set_thumbnail(url=bot.user.avatar.url)
    embed.timestamp = datetime.now(timezone.utc)


async def _update(i: discord.Interaction, embed: discord.Embed, view: discord.ui.View) -> None:
    try:
        if i.response.is_done():
            await i.message.edit(embed=embed, view=view)
        else:
            await i.response.edit_message(embed=embed, view=view)
    except Exception:
        try:
            await i.message.edit(embed=embed, view=view)
        except Exception:
            pass


def _role_val(guild: discord.Guild, role_id: int | None) -> str:
    if not role_id:
        return "`Nao definido.`"
    r = guild.get_role(role_id)
    return r.mention if r else "`Nao definido.`"


def _acao_val(acao: str | None) -> str:
    return f"`{acao}`" if acao else "`Nao definido.`"


def _ch_val(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id:
        return "`Nao definido.`"
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else "`Nao definido.`"


# ---------------------------------------------------------------------------
# Embeds
# ---------------------------------------------------------------------------

def _build_main_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    enabled = cfg.get("enabled", False)
    color   = 0x248046 if enabled else 0xED4245

    cargos_val = (
        f"{_role_val(guild, cfg.get('cargo_adv1'))} | "
        f"{_role_val(guild, cfg.get('cargo_adv2'))} | "
        f"{_role_val(guild, cfg.get('cargo_adv3'))}"
    )

    embed = discord.Embed(
        title=f"Painel de Advertencias — {guild.name}",
        color=color,
    )
    embed.add_field(
        name="ℹ️ Informacoes",
        value=(
            f"Cargos: {cargos_val}\n"
            f"Acao: {_acao_val(cfg.get('acao'))}\n"
            f"Canal de Logs: {_ch_val(guild, cfg.get('log_channel'))}"
        ),
        inline=False,
    )
    embed.add_field(
        name="📋 Observacoes",
        value=(
            "Defina os cargos de advertencia e a acao. Apos o membro\n"
            "acumular 3 advertencias, sera punido de acordo com a acao\n"
            "definida!"
        ),
        inline=False,
    )
    _footer(embed, guild, bot)
    return embed


def _build_cargos_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    embed = discord.Embed(
        title=f"Cargos de Advertencia — {guild.name}",
        description=(
            "E necessario definir todos os cargos de advertencia antes de usar o sistema.\n"
            "Lembre-se de colocar o cargo do bot acima dos cargos de advertencia!!"
        ),
        color=0xFFFFFF,
    )
    embed.add_field(
        name="Cargo Adv1",
        value=_role_val(guild, cfg.get("cargo_adv1")),
        inline=True,
    )
    embed.add_field(
        name="Cargo Adv2",
        value=_role_val(guild, cfg.get("cargo_adv2")),
        inline=True,
    )
    embed.add_field(
        name="Cargo Adv3",
        value=_role_val(guild, cfg.get("cargo_adv3")),
        inline=True,
    )
    _footer(embed, guild, bot)
    return embed


def _build_acao_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    embed = discord.Embed(
        title=f"Acao de Advertencia — {guild.name}",
        description=(
            "Defina a acao que sera executada quando o membro atingir 3 advertencias.\n\n"
            "**Acoes disponiveis:**\n"
            "`kick` — Expulsa o membro do servidor\n"
            "`ban`  — Bane permanentemente o membro\n"
            "`timeout` — Silencia o membro por 7 dias"
        ),
        color=0xFFFFFF,
    )
    embed.add_field(
        name="Acao Atual",
        value=_acao_val(cfg.get("acao")),
        inline=False,
    )
    _footer(embed, guild, bot)
    return embed


def _build_logs_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    embed = discord.Embed(
        title=f"Canal de Logs — {guild.name}",
        description=(
            "Configure o canal onde as advertencias e punicoes serao registadas.\n"
            "Para remover o canal, envie: `remover`"
        ),
        color=0xFFFFFF,
    )
    embed.add_field(
        name="Canal Atual",
        value=_ch_val(guild, cfg.get("log_channel")),
        inline=False,
    )
    _footer(embed, guild, bot)
    return embed


# ---------------------------------------------------------------------------
# Builders de (embed, view)
# ---------------------------------------------------------------------------

def _build_menu_principal(bot: Any, owner_id: int, guild: discord.Guild):
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id, guild)
    return embed, view


def _build_cargos_panel(bot: Any, owner_id: int, guild: discord.Guild):
    cfg   = _cfg(bot, guild.id)
    embed = _build_cargos_embed(guild, bot, cfg)
    view  = CargosView(bot, owner_id, guild)
    return embed, view


def _build_acao_panel(bot: Any, owner_id: int, guild: discord.Guild):
    cfg   = _cfg(bot, guild.id)
    embed = _build_acao_embed(guild, bot, cfg)
    view  = AcaoView(bot, owner_id, guild)
    return embed, view


def _build_logs_panel(bot: Any, owner_id: int, guild: discord.Guild):
    cfg   = _cfg(bot, guild.id)
    embed = _build_logs_embed(guild, bot, cfg)
    view  = LogsView(bot, owner_id, guild)
    return embed, view


# ---------------------------------------------------------------------------
# Alias de compatibilidade com o OrionBot
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot: Any, config: Any, owner_id: int | None = None):
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id or 0, guild)
    return embed, view


class ConfigView:
    pass


# ---------------------------------------------------------------------------
# MENU PRINCIPAL
# Linha 0: Voltar | Definir Cargos | Definir Acao | Definir Logs | Resetar
# ---------------------------------------------------------------------------

class MenuPrincipalView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.primary, row=0)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        if hasattr(self.bot, "open_module_menu"):
            await self.bot.open_module_menu(i)
        else:
            await i.message.delete()
            self.stop()

    @discord.ui.button(label="Definir Cargos", style=discord.ButtonStyle.secondary, row=0)
    async def btn_cargos(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_cargos_panel(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Definir Acao", style=discord.ButtonStyle.secondary, row=0)
    async def btn_acao(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_acao_panel(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Definir Logs", style=discord.ButtonStyle.secondary, row=0)
    async def btn_logs(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_logs_panel(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=0)
    async def btn_resetar(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_resetar(self.bot, i, self.owner_id)


# ---------------------------------------------------------------------------
# PAINEL DE CARGOS
# Linha 0: Cargo Adv1 | Cargo Adv2 | Cargo Adv3
# Linha 1: Voltar
# ---------------------------------------------------------------------------

class CargosView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    @discord.ui.button(label="Cargo Adv1", style=discord.ButtonStyle.primary, row=0)
    async def btn_adv1(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_cargo(self.bot, i, self.owner_id, slot=1)

    @discord.ui.button(label="Cargo Adv2", style=discord.ButtonStyle.primary, row=0)
    async def btn_adv2(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_cargo(self.bot, i, self.owner_id, slot=2)

    @discord.ui.button(label="Cargo Adv3", style=discord.ButtonStyle.primary, row=0)
    async def btn_adv3(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_cargo(self.bot, i, self.owner_id, slot=3)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)


# ---------------------------------------------------------------------------
# PAINEL DE ACAO
# Botoes: Kick | Ban | Timeout | Remover Acao
# Linha 1: Voltar
# ---------------------------------------------------------------------------

class AcaoView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    async def _set_acao(self, i: discord.Interaction, acao: str | None) -> None:
        cfg = _cfg(self.bot, i.guild.id)
        cfg["acao"] = acao
        _save(self.bot)
        embed, view = _build_acao_panel(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Kick", style=discord.ButtonStyle.secondary, row=0)
    async def btn_kick(self, i: discord.Interaction, b: discord.ui.Button):
        await self._set_acao(i, "kick")

    @discord.ui.button(label="Ban", style=discord.ButtonStyle.secondary, row=0)
    async def btn_ban(self, i: discord.Interaction, b: discord.ui.Button):
        await self._set_acao(i, "ban")

    @discord.ui.button(label="Timeout", style=discord.ButtonStyle.secondary, row=0)
    async def btn_timeout(self, i: discord.Interaction, b: discord.ui.Button):
        await self._set_acao(i, "timeout")

    @discord.ui.button(label="Remover Acao", style=discord.ButtonStyle.danger, row=0)
    async def btn_remover(self, i: discord.Interaction, b: discord.ui.Button):
        await self._set_acao(i, None)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)


# ---------------------------------------------------------------------------
# PAINEL DE LOGS
# ---------------------------------------------------------------------------

class LogsView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    @discord.ui.button(label="Definir Canal", style=discord.ButtonStyle.primary, row=0)
    async def btn_definir(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_logs(self.bot, i, self.owner_id)

    @discord.ui.button(label="Remover Canal", style=discord.ButtonStyle.danger, row=0)
    async def btn_remover(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        cfg["log_channel"] = None
        _save(self.bot)
        embed, view = _build_logs_panel(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)


# ---------------------------------------------------------------------------
# FLUXO: Definir Cargo (slot 1, 2 ou 3)
# ---------------------------------------------------------------------------

async def _fluxo_definir_cargo(
    bot: Any, i: discord.Interaction, owner_id: int, slot: int
) -> None:
    panel_msg = i.message
    guild     = i.guild
    key       = f"cargo_adv{slot}"

    await i.followup.send(
        f"Mencione ou envie o ID do cargo para a **{slot}a advertencia**.\n"
        "Para remover o cargo, envie: `remover`\n"
        "*(60 segundos para responder)*",
        ephemeral=True,
    )

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg: discord.Message | None = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=60)
    except asyncio.TimeoutError:
        await i.followup.send("Tempo esgotado. Nenhuma entrada recebida.", ephemeral=True)
        return
    finally:
        if msg:
            try:
                await msg.delete()
            except Exception:
                pass

    texto = msg.content.strip()
    cfg   = _cfg(bot, guild.id)

    if texto.lower() == "remover":
        cfg[key] = None
        _save(bot)
        embed, view = _build_cargos_panel(bot, owner_id, guild)
        try:
            await panel_msg.edit(embed=embed, view=view)
        except Exception:
            pass
        await i.followup.send(f"Cargo Adv{slot} removido.", ephemeral=True)
        return

    # Resolver mencao ou ID
    raw = texto.strip().lstrip("<@&").rstrip(">")
    role: discord.Role | None = None
    try:
        role = guild.get_role(int(raw))
    except ValueError:
        # Tentar por nome
        role = discord.utils.get(guild.roles, name=texto)

    if role is None:
        await i.followup.send(
            "Cargo nao encontrado. Mencione o cargo, envie o ID ou o nome exato.",
            ephemeral=True,
        )
        return

    cfg[key] = role.id
    _save(bot)

    embed, view = _build_cargos_panel(bot, owner_id, guild)
    try:
        await panel_msg.edit(embed=embed, view=view)
    except Exception:
        pass
    await i.followup.send(
        f"Cargo Adv{slot} definido para {role.mention}.",
        ephemeral=True,
    )


# ---------------------------------------------------------------------------
# FLUXO: Definir Canal de Logs
# ---------------------------------------------------------------------------

async def _fluxo_definir_logs(bot: Any, i: discord.Interaction, owner_id: int) -> None:
    panel_msg = i.message
    guild     = i.guild

    await i.followup.send(
        "Mencione ou envie o ID do canal de logs.\n"
        "*(60 segundos para responder)*",
        ephemeral=True,
    )

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg: discord.Message | None = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=60)
    except asyncio.TimeoutError:
        await i.followup.send("Tempo esgotado. Nenhuma entrada recebida.", ephemeral=True)
        return
    finally:
        if msg:
            try:
                await msg.delete()
            except Exception:
                pass

    texto = msg.content.strip().lstrip("<#").rstrip(">")
    cfg   = _cfg(bot, guild.id)

    ch: discord.TextChannel | None = None
    try:
        ch = guild.get_channel(int(texto))
    except ValueError:
        ch = discord.utils.get(guild.text_channels, name=texto)

    if not isinstance(ch, discord.TextChannel):
        await i.followup.send(
            "Canal nao encontrado ou nao e um canal de texto.",
            ephemeral=True,
        )
        return

    cfg["log_channel"] = ch.id
    _save(bot)

    embed, view = _build_logs_panel(bot, owner_id, guild)
    try:
        await panel_msg.edit(embed=embed, view=view)
    except Exception:
        pass
    await i.followup.send(
        f"Canal de logs definido para {ch.mention}.",
        ephemeral=True,
    )


# ---------------------------------------------------------------------------
# FLUXO: Resetar Tudo
# ---------------------------------------------------------------------------

async def _fluxo_resetar(bot: Any, i: discord.Interaction, owner_id: int) -> None:
    panel_msg = i.message
    guild     = i.guild

    await i.followup.send(
        "Tem certeza que deseja resetar todas as configuracoes de advertencias?\n"
        "**Atencao: os warns dos membros serao mantidos.**\n"
        "Digite `sim` para confirmar ou qualquer outra coisa para cancelar.\n"
        "*(30 segundos para responder)*",
        ephemeral=True,
    )

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg: discord.Message | None = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=30)
    except asyncio.TimeoutError:
        await i.followup.send("Tempo esgotado. Operacao cancelada.", ephemeral=True)
        return
    finally:
        if msg:
            try:
                await msg.delete()
            except Exception:
                pass

    if msg.content.strip().lower() != "sim":
        await i.followup.send("Operacao cancelada.", ephemeral=True)
        return

    cfg  = _cfg(bot, guild.id)
    warns = cfg.get("warns", {})   # preservar warns

    for key, value in DEFAULTS.items():
        cfg[key] = copy.deepcopy(value)
    cfg["warns"] = warns           # restaurar warns
    _save(bot)

    embed, view = _build_menu_principal(bot, owner_id, guild)
    try:
        await panel_msg.edit(embed=embed, view=view)
    except Exception:
        pass
    await i.followup.send(
        "Configuracoes resetadas. Os warns dos membros foram mantidos.",
        ephemeral=True,
    )


# ---------------------------------------------------------------------------
# Logica de advertencia
# ---------------------------------------------------------------------------

async def _aplicar_cargo(
    guild: discord.Guild,
    member: discord.Member,
    cfg: dict[str, Any],
    warns: int,
) -> None:
    """Atribui o cargo correspondente ao numero de warns e remove os anteriores."""
    slots = {
        1: cfg.get("cargo_adv1"),
        2: cfg.get("cargo_adv2"),
        3: cfg.get("cargo_adv3"),
    }
    for slot, role_id in slots.items():
        if not role_id:
            continue
        role = guild.get_role(role_id)
        if not role:
            continue
        if slot == warns:
            try:
                await member.add_roles(role, reason=f"Advertencia {slot}/3")
            except discord.HTTPException:
                pass
        else:
            try:
                await member.remove_roles(role, reason="Remocao de advertencia anterior")
            except discord.HTTPException:
                pass


async def _executar_acao(
    guild: discord.Guild,
    member: discord.Member,
    acao: str | None,
    motivo: str,
) -> str:
    """Executa a acao de punicao e retorna descricao do que foi feito."""
    if not acao:
        return "Nenhuma acao configurada."
    try:
        if acao == "kick":
            await member.kick(reason=motivo)
            return "Membro expulso do servidor."
        elif acao == "ban":
            await member.ban(reason=motivo, delete_message_days=0)
            return "Membro banido permanentemente."
        elif acao == "timeout":
            from datetime import timedelta
            until = discord.utils.utcnow() + timedelta(days=7)
            await member.timeout(until, reason=motivo)
            return "Membro silenciado por 7 dias."
    except discord.Forbidden:
        return "Sem permissao para executar a acao."
    except discord.HTTPException as exc:
        return f"Erro: {exc.text}"
    return "Acao desconhecida."


async def _enviar_log(
    guild: discord.Guild,
    bot: Any,
    cfg: dict[str, Any],
    moderador: discord.Member,
    alvo: discord.Member,
    warns: int,
    motivo: str,
    acao_resultado: str | None,
) -> None:
    log_id = cfg.get("log_channel")
    if not log_id:
        return
    ch = guild.get_channel(log_id)
    if not isinstance(ch, discord.TextChannel):
        return

    color = 0xED4245 if warns >= 3 else (0xFEE75C if warns == 2 else 0xEB459E)
    embed = discord.Embed(
        title="Registro de Advertencia",
        color=color,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Membro",     value=f"{alvo.mention} (`{alvo}`)",     inline=True)
    embed.add_field(name="Moderador",  value=f"{moderador.mention}",           inline=True)
    embed.add_field(name="Advertencias", value=f"`{warns}/3`",                 inline=True)
    embed.add_field(name="Motivo",     value=motivo or "Sem motivo.",           inline=False)
    if acao_resultado:
        embed.add_field(name="Acao Executada", value=acao_resultado,           inline=False)
    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)
    if alvo.avatar:
        embed.set_thumbnail(url=alvo.avatar.url)

    try:
        await ch.send(embed=embed)
    except Exception:
        pass


async def _notificar_membro(
    alvo: discord.Member,
    guild: discord.Guild,
    warns: int,
    motivo: str,
    acao_resultado: str | None,
) -> None:
    """Tenta enviar DM ao membro advertido."""
    color = 0xED4245 if warns >= 3 else (0xFEE75C if warns == 2 else 0xEB459E)
    embed = discord.Embed(
        title=f"Voce recebeu uma advertencia em {guild.name}",
        color=color,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Advertencias", value=f"`{warns}/3`", inline=True)
    embed.add_field(name="Motivo",       value=motivo or "Sem motivo.", inline=False)
    if acao_resultado:
        embed.add_field(name="Consequencia", value=acao_resultado, inline=False)
    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    try:
        await alvo.send(embed=embed)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Cog — comandos /warn /unwarn /warns
# ---------------------------------------------------------------------------

class WarnsListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    # ── /warn ────────────────────────────────────────────────────
    @discord.app_commands.command(name="warn", description="Advertir um membro.")
    @discord.app_commands.describe(
        membro="Membro a ser advertido",
        motivo="Motivo da advertencia",
    )
    @discord.app_commands.default_permissions(moderate_members=True)
    async def cmd_warn(
        self,
        interaction: discord.Interaction,
        membro: discord.Member,
        motivo: str = "Sem motivo.",
    ) -> None:
        guild = interaction.guild
        cfg   = _cfg(self.bot, guild.id)

        if not cfg.get("enabled", False):
            await interaction.response.send_message(
                "O sistema de advertencias esta desativado. Ative-o no painel de configuracoes.",
                ephemeral=True,
            )
            return

        if membro.bot:
            await interaction.response.send_message(
                "Nao e possivel advertir bots.",
                ephemeral=True,
            )
            return

        if membro.top_role >= interaction.user.top_role and interaction.user.id != guild.owner_id:
            await interaction.response.send_message(
                "Voce nao pode advertir um membro com cargo igual ou superior ao seu.",
                ephemeral=True,
            )
            return

        warns_db  = cfg.setdefault("warns", {})
        atual     = warns_db.get(str(membro.id), 0)

        if atual >= 3:
            await interaction.response.send_message(
                f"{membro.mention} ja possui 3 advertencias. Use `/unwarn` para remover antes de adicionar novas.",
                ephemeral=True,
            )
            return

        novo = atual + 1
        warns_db[str(membro.id)] = novo
        _save(self.bot)

        await interaction.response.defer(ephemeral=True)

        # Atribuir cargo
        await _aplicar_cargo(guild, membro, cfg, novo)

        # Executar acao se chegou a 3
        acao_resultado: str | None = None
        if novo >= 3:
            acao_resultado = await _executar_acao(
                guild, membro, cfg.get("acao"),
                f"3 advertencias acumuladas. Ultima: {motivo}"
            )

        # Log + DM
        await _enviar_log(guild, self.bot, cfg, interaction.user, membro, novo, motivo, acao_resultado)
        await _notificar_membro(membro, guild, novo, motivo, acao_resultado)

        # Resposta ao moderador
        embed = discord.Embed(
            title="Advertencia Aplicada",
            color=0xED4245 if novo >= 3 else (0xFEE75C if novo == 2 else 0xEB459E),
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Membro",       value=f"{membro.mention} (`{membro}`)", inline=True)
        embed.add_field(name="Advertencias", value=f"`{novo}/3`",                    inline=True)
        embed.add_field(name="Motivo",       value=motivo,                           inline=False)
        if acao_resultado:
            embed.add_field(name="Acao Executada", value=acao_resultado, inline=False)
        if guild.icon:
            embed.set_footer(text=guild.name, icon_url=guild.icon.url)
        if membro.avatar:
            embed.set_thumbnail(url=membro.avatar.url)

        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /unwarn ───────────────────────────────────────────────────
    @discord.app_commands.command(name="unwarn", description="Remover uma advertencia de um membro.")
    @discord.app_commands.describe(membro="Membro a ter advertencia removida")
    @discord.app_commands.default_permissions(moderate_members=True)
    async def cmd_unwarn(
        self,
        interaction: discord.Interaction,
        membro: discord.Member,
    ) -> None:
        guild    = interaction.guild
        cfg      = _cfg(self.bot, guild.id)
        warns_db = cfg.setdefault("warns", {})
        atual    = warns_db.get(str(membro.id), 0)

        if atual <= 0:
            await interaction.response.send_message(
                f"{membro.mention} nao possui advertencias.",
                ephemeral=True,
            )
            return

        novo = atual - 1
        if novo == 0:
            warns_db.pop(str(membro.id), None)
        else:
            warns_db[str(membro.id)] = novo
        _save(self.bot)

        await interaction.response.defer(ephemeral=True)

        # Remover todos os cargos de advertencia e reatribuir o correto
        if novo == 0:
            # Remover todos
            for slot in [1, 2, 3]:
                role_id = cfg.get(f"cargo_adv{slot}")
                if role_id:
                    role = guild.get_role(role_id)
                    if role and role in membro.roles:
                        try:
                            await membro.remove_roles(role, reason="Advertencia removida")
                        except Exception:
                            pass
        else:
            await _aplicar_cargo(guild, membro, cfg, novo)

        embed = discord.Embed(
            title="Advertencia Removida",
            color=0x248046,
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Membro",       value=f"{membro.mention} (`{membro}`)", inline=True)
        embed.add_field(name="Advertencias", value=f"`{novo}/3`",                    inline=True)
        if guild.icon:
            embed.set_footer(text=guild.name, icon_url=guild.icon.url)
        if membro.avatar:
            embed.set_thumbnail(url=membro.avatar.url)

        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /warns ────────────────────────────────────────────────────
    @discord.app_commands.command(name="warns", description="Ver advertencias de um membro.")
    @discord.app_commands.describe(membro="Membro a consultar (deixe vazio para ver as suas)")
    async def cmd_warns(
        self,
        interaction: discord.Interaction,
        membro: discord.Member | None = None,
    ) -> None:
        guild  = interaction.guild
        alvo   = membro or interaction.user
        cfg    = _cfg(self.bot, guild.id)
        warns  = cfg.get("warns", {}).get(str(alvo.id), 0)

        # Verificar cargos atribuidos
        cargos_ativos = []
        for slot in [1, 2, 3]:
            role_id = cfg.get(f"cargo_adv{slot}")
            if role_id:
                role = guild.get_role(role_id)
                if role and role in alvo.roles:
                    cargos_ativos.append(role.mention)

        color = 0xED4245 if warns >= 3 else (0xFEE75C if warns >= 1 else 0x248046)
        embed = discord.Embed(
            title=f"Advertencias de {alvo.display_name}",
            color=color,
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Total",        value=f"`{warns}/3`",                    inline=True)
        embed.add_field(
            name="Cargos Ativos",
            value=", ".join(cargos_ativos) if cargos_ativos else "`Nenhum`",
            inline=True,
        )
        if guild.icon:
            embed.set_footer(text=guild.name, icon_url=guild.icon.url)
        if alvo.avatar:
            embed.set_thumbnail(url=alvo.avatar.url)

        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ── Comando de painel (fallback) ──────────────────────────────
    @commands.hybrid_command(name="warnpanel", description="Abre o painel de configuracao de advertencias.")
    async def cmd_panel(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Sem permissao.", ephemeral=True)
            return
        embed, view = _build_menu_principal(self.bot, ctx.author.id, ctx.guild)
        await ctx.send(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
async def setup(bot: Any) -> None:
    await bot.add_cog(WarnsListener(bot))
