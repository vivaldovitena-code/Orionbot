"""
config_mention.py - Modulo de Mencao de Cargos (OrionBot)
"""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import discord
from discord.ext import commands

# ─────────────────────────────────────────────────────────────
MENU_INFO = {
    "name": "Mencao de Cargos",
    "description": "Monitora mencoes a cargos importantes e notifica a equipa.",
}

SECTION     = "config_mention"
TITLE       = "Mencao de Cargos"
DESCRIPTION = "Monitora mencoes a cargos importantes e notifica a equipa."

DEFAULTS: dict[str, Any] = {
    "enabled":                  False,
    "roles_monitored":          [],
    "exempt_users":             [],
    "exempt_roles":             [],
    "ignored_channels":         [],
    "log_channel_id":           None,
    "alert_channel_id":         None,
    "alert_message":            "",
    "action":                   "delete",
    "user_limit_count":         3,
    "user_limit_seconds":       60,
    "channel_limit_count":      10,
    "channel_limit_seconds":    60,
    "auto_timeout_seconds":     300,
}

_ACOES_LABEL = {
    "delete": "Apagar Mensagem",
    "mute":   "Mute (Timeout)",
    "ban":    "Ban",
    "kick":   "Expulsar",
}

# ─────────────────────────────────────────────────────────────
# Helpers de config
# ─────────────────────────────────────────────────────────────

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    import copy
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

# ─────────────────────────────────────────────────────────────
# Embed builders
# ─────────────────────────────────────────────────────────────

def _footer(embed: discord.Embed, guild: discord.Guild, bot: Any) -> None:
    icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=guild.name, icon_url=icon or discord.Embed.Empty)
    if bot.user and bot.user.avatar:
        embed.set_thumbnail(url=bot.user.avatar.url)
    embed.timestamp = datetime.now(timezone.utc)

def _build_main_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    status    = "<a:38899greenloading:1513667812088873073>" if cfg.get("enabled") else "<a:31830redloading:1513667612230418494>"
    roles_mon = ", ".join(f"<@&{r}>" for r in cfg.get("roles_monitored", [])) or "Nenhum"
    exempt_u  = len(cfg.get("exempt_users", []))
    exempt_r  = len(cfg.get("exempt_roles", []))
    log_ch    = f"<#{cfg['log_channel_id']}>"   if cfg.get("log_channel_id")   else "Nao definido"
    alert_ch  = f"<#{cfg['alert_channel_id']}>" if cfg.get("alert_channel_id") else "Nao definido"
    acao      = _ACOES_LABEL.get(cfg.get("action", "delete"), "Apagar Mensagem")
    color     = 0x248046 if cfg.get("enabled") else 0xED4245

    # -------------------------------------------------------------------------
    # UNIFICAÇÃO DO BLOCO DE CONFIGURAÇÃO
    # Colocar tudo na 'description' elimina completamente as margens vazias do Discord
    # -------------------------------------------------------------------------
    embed_description = (
        "Monitora mencoes a cargos importantes do servidor e notifica a equipa.\n\n"
        f"**Status:** {status}\n"
        f"**Cargos Monitorados:** {roles_mon}\n"
        f"**Imunes:** {exempt_u} usuario |  {exempt_r} cargo\n"
        f"**Acao ao Exceder:** {acao}\n"
        f"**Canal de Logs:** {log_ch}\n"
        f"**Canal de Alertas:** {alert_ch}"
    )

    embed = discord.Embed(
        title="Menção de Cargos",
        description=embed_description,
        color=color,
    )
    
    # -------------------------------------------------------------------------
    # OBSERVAÇÃO FINAL: Sobre o módulo (4 linhas)
    # Separado por um field para dar uma divisão elegante de seção no final
    # -------------------------------------------------------------------------
    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "Este sistema atua na linha da frente para evitar o abuso de menções,"
            "protegendo a staff de notificações desnecessárias. Os infratores"
            "são processados automaticamente com base na ação que foi definida."
            "Lembra-te de manter as isenções atualizadas para membros e bots aliados."
        ),
        inline=False
    )
    
    _footer(embed, guild, bot)
    return embed

async def build_panel(guild: discord.Guild, bot: Any, config: Any, owner_id: int | None = None):
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id or 0, guild)
    return embed, view

class ConfigView:
    """Alias de compatibilidade."""
    pass

# ─────────────────────────────────────────────────────────────
# Helpers de UI
# ─────────────────────────────────────────────────────────────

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

def _parse_channel(guild: discord.Guild, text: str) -> discord.TextChannel | None:
    text = text.strip().lstrip("<#").rstrip(">")
    try:
        return guild.get_channel(int(text))  # type: ignore
    except (ValueError, AttributeError):
        return None

def _parse_member(guild: discord.Guild, text: str) -> discord.Member | None:
    text = text.strip().lstrip("<@!").lstrip("<@").rstrip(">")
    try:
        return guild.get_member(int(text))
    except (ValueError, AttributeError):
        return None

def _parse_role(guild: discord.Guild, text: str) -> discord.Role | None:
    text = text.strip().lstrip("<@&").rstrip(">")
    try:
        return guild.get_role(int(text))
    except (ValueError, AttributeError):
        return None

# ─────────────────────────────────────────────────────────────
# Helper generico: aguarda mensagem no chat e processa
# ─────────────────────────────────────────────────────────────

async def _aguardar_mensagem(
    bot: Any,
    i: discord.Interaction,
    instrucao: str,
    callback,           # async fn(inter, texto) -> None
    timeout: int = 60,
) -> None:
    """
    Envia instrucao ephemeral, aguarda mensagem do utilizador,
    deleta a mensagem e chama o callback com o texto digitado.
    """
    panel_message = i.message

    if i.response.is_done():
        await i.followup.send(instrucao, ephemeral=True)
    else:
        await i.response.send_message(instrucao, ephemeral=True)

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg: discord.Message | None = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=timeout)
    except asyncio.TimeoutError:
        try:
            await i.followup.send("Tempo esgotado. Nenhuma entrada recebida.", ephemeral=True)
        except Exception:
            pass
        return
    finally:
        if msg is not None:
            try:
                await msg.delete()
            except Exception:
                pass

    await callback(i, msg.content.strip(), panel_message)

# ─────────────────────────────────────────────────────────────
# Modals numericos
# ─────────────────────────────────────────────────────────────

class NumeroModal(discord.ui.Modal):
    numero: discord.ui.TextInput

    def __init__(self, titulo: str, label: str, callback_fn):
        super().__init__(title=titulo)
        self.numero = discord.ui.TextInput(
            label=label, placeholder="Ex: 5", required=True, max_length=5
        )
        self.add_item(self.numero)
        self._cb = callback_fn

    async def on_submit(self, i: discord.Interaction) -> None:  # type: ignore[override]
        raw = self.numero.value.strip()
        try:
            val = int(raw)
        except ValueError:
            await i.response.send_message("Valor invalido. Digite um numero inteiro.", ephemeral=True)
            return
        await self._cb(i, val)

# ─────────────────────────────────────────────────────────────
# Menus auxiliares de dois numeros (contagem + segundos)
# ─────────────────────────────────────────────────────────────

class DoisNumerosModal(discord.ui.Modal):
    campo1: discord.ui.TextInput
    campo2: discord.ui.TextInput

    def __init__(self, titulo: str, label1: str, label2: str, callback_fn):
        super().__init__(title=titulo)
        self.campo1 = discord.ui.TextInput(
            label=label1, placeholder="Ex: 3", required=True, max_length=5
        )
        self.campo2 = discord.ui.TextInput(
            label=label2, placeholder="Ex: 60", required=True, max_length=6
        )
        self.add_item(self.campo1)
        self.add_item(self.campo2)
        self._cb = callback_fn

    async def on_submit(self, i: discord.Interaction) -> None:  # type: ignore[override]
        try:
            v1 = int(self.campo1.value.strip())
            v2 = int(self.campo2.value.strip())
        except ValueError:
            await i.response.send_message("Valores invalidos. Digite numeros inteiros.", ephemeral=True)
            return
        await self._cb(i, v1, v2)

# ─────────────────────────────────────────────────────────────
# MENU PRINCIPAL  (3 botoes: Configuracao | Protecao | Logs)
# ─────────────────────────────────────────────────────────────

def _build_menu_principal(bot, owner_id, guild):
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    return embed, MenuPrincipalView(bot, owner_id, guild)

class MenuPrincipalView(discord.ui.View):
    def __init__(self, bot, owner_id, guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    @discord.ui.button(label="Configuracao", style=discord.ButtonStyle.primary, row=0)
    async def btn_config(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_configuracao(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Protecao", style=discord.ButtonStyle.secondary, row=0)
    async def btn_prot(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_protecao(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Logs", style=discord.ButtonStyle.secondary, row=0)
    async def btn_logs(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_logs(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Ativar / Desativar", style=discord.ButtonStyle.success, row=1)
    async def btn_toggle(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(self.bot)
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Fechar", style=discord.ButtonStyle.danger, row=1)
    async def btn_fechar(self, i: discord.Interaction, b: discord.ui.Button):
        await i.message.delete()
        self.stop()

# ─────────────────────────────────────────────────────────────
# CONFIGURACAO
# Botoes: Setar Cargo | Remover Cargo | Setar Isento | Remover Isento | Voltar
# ─────────────────────────────────────────────────────────────

def _build_configuracao(bot, owner_id, guild):
    cfg        = _cfg(bot, guild.id)
    roles      = ", ".join(f"<@&{r}>" for r in cfg.get("roles_monitored", [])) or "Nenhum"
    exempt_u   = ", ".join(f"<@{u}>"  for u in cfg.get("exempt_users",    [])) or "Nenhum"
    exempt_r   = ", ".join(f"<@&{r}>" for r in cfg.get("exempt_roles",    [])) or "Nenhum"

    embed = discord.Embed(
        title="Configuracao — Menção de Cargos",
        description=(
            "Gerencie os cargos monitorados e as isencoes.\n"
            "Ao clicar em um botao, o bot solicitara a mencao diretamente no chat."
        ),
        color=0x5865F2,
    )
    embed.add_field(name="Cargos Monitorados", value=roles,    inline=False)
    embed.add_field(name="Usuarios Isentos",   value=exempt_u, inline=True)
    embed.add_field(name="Cargos Isentos",     value=exempt_r, inline=True)
    _footer(embed, guild, bot)
    return embed, ConfiguracaoView(bot, owner_id, guild)

class ConfiguracaoView(discord.ui.View):
    def __init__(self, bot, owner_id, guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    def _rebuild(self, guild):
        return _build_configuracao(self.bot, self.owner_id, guild)

    # ── Setar Cargo ──────────────────────────────────────────────
    @discord.ui.button(label="Setar Cargo", style=discord.ButtonStyle.primary, row=0)
    async def setar_cargo(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter, texto, panel_msg):
            role = _parse_role(inter.guild, texto)
            if role is None:
                await inter.followup.send("Cargo nao encontrado. Verifique a mencao e tente novamente.", ephemeral=True)
                return
            c = _cfg(self.bot, inter.guild.id)
            if role.id not in c["roles_monitored"]:
                c["roles_monitored"].append(role.id)
                _save(self.bot)
            embed, view = self._rebuild(inter.guild)
            try:
                await panel_msg.edit(embed=embed, view=view)
            except Exception:
                pass
            await inter.followup.send(f"Cargo {role.mention} adicionado ao monitoramento.", ephemeral=True)

        await _aguardar_mensagem(
            self.bot, i,
            "Mencione o **cargo** que deseja monitorar (ex: `@Moderador`).\n*(60 segundos para responder)*",
            cb,
        )

    # ── Remover Cargo ─────────────────────────────────────────────
    @discord.ui.button(label="Remover Cargo", style=discord.ButtonStyle.danger, row=0)
    async def remover_cargo(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter, texto, panel_msg):
            role = _parse_role(inter.guild, texto)
            if role is None:
                await inter.followup.send("Cargo nao encontrado. Verifique a mencao e tente novamente.", ephemeral=True)
                return
            c = _cfg(self.bot, inter.guild.id)
            c["roles_monitored"] = [r for r in c["roles_monitored"] if r != role.id]
            _save(self.bot)
            embed, view = self._rebuild(inter.guild)
            try:
                await panel_msg.edit(embed=embed, view=view)
            except Exception:
                pass
            await inter.followup.send(f"Cargo {role.mention} removido do monitoramento.", ephemeral=True)

        await _aguardar_mensagem(
            self.bot, i,
            "Mencione o **cargo** que deseja remover do monitoramento (ex: `@Moderador`).\n*(60 segundos para responder)*",
            cb,
        )

    # ── Setar Isento ─────────────────────────────────────────────
    @discord.ui.button(label="Setar Isento", style=discord.ButtonStyle.primary, row=1)
    async def setar_isento(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter, texto, panel_msg):
            # Tenta usuario primeiro, depois cargo
            membro = _parse_member(inter.guild, texto)
            role   = _parse_role(inter.guild, texto) if membro is None else None

            if membro is None and role is None:
                await inter.followup.send("Usuario ou cargo nao encontrado. Verifique a mencao e tente novamente.", ephemeral=True)
                return

            c = _cfg(self.bot, inter.guild.id)
            if membro:
                if membro.id not in c["exempt_users"]:
                    c["exempt_users"].append(membro.id)
                    _save(self.bot)
                nome = membro.mention
            else:
                if role.id not in c["exempt_roles"]:
                    c["exempt_roles"].append(role.id)
                    _save(self.bot)
                nome = role.mention

            embed, view = self._rebuild(inter.guild)
            try:
                await panel_msg.edit(embed=embed, view=view)
            except Exception:
                pass
            await inter.followup.send(f"{nome} adicionado(a) a lista de isentos.", ephemeral=True)

        await _aguardar_mensagem(
            self.bot, i,
            "Mencione o **usuario** (`@Usuario`) ou **cargo** (`@Cargo`) que deseja isentar.\n*(60 segundos para responder)*",
            cb,
        )

    # ── Remover Isento ────────────────────────────────────────────
    @discord.ui.button(label="Remover Isento", style=discord.ButtonStyle.danger, row=1)
    async def remover_isento(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter, texto, panel_msg):
            membro = _parse_member(inter.guild, texto)
            role   = _parse_role(inter.guild, texto) if membro is None else None

            if membro is None and role is None:
                await inter.followup.send("Usuario ou cargo nao encontrado. Verifique a mencao e tente novamente.", ephemeral=True)
                return

            c = _cfg(self.bot, inter.guild.id)
            if membro:
                c["exempt_users"] = [u for u in c["exempt_users"] if u != membro.id]
                _save(self.bot)
                nome = membro.mention
            else:
                c["exempt_roles"] = [r for r in c["exempt_roles"] if r != role.id]
                _save(self.bot)
                nome = role.mention

            embed, view = self._rebuild(inter.guild)
            try:
                await panel_msg.edit(embed=embed, view=view)
            except Exception:
                pass
            await inter.followup.send(f"{nome} removido(a) da lista de isentos.", ephemeral=True)

        await _aguardar_mensagem(
            self.bot, i,
            "Mencione o **usuario** (`@Usuario`) ou **cargo** (`@Cargo`) que deseja remover das isencoes.\n*(60 segundos para responder)*",
            cb,
        )

    # ── Voltar ────────────────────────────────────────────────────
    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=2)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

# ─────────────────────────────────────────────────────────────
# PROTECAO
# Botoes: Limite Usuario | Limite Canal | Acao | Voltar
# ─────────────────────────────────────────────────────────────

def _build_protecao(bot, owner_id, guild):
    cfg     = _cfg(bot, guild.id)
    ul_c    = cfg.get("user_limit_count",    3)
    ul_s    = cfg.get("user_limit_seconds",  60)
    cl_c    = cfg.get("channel_limit_count", 10)
    cl_s    = cfg.get("channel_limit_seconds", 60)
    acao    = _ACOES_LABEL.get(cfg.get("action", "delete"), "Apagar Mensagem")
    t_secs  = cfg.get("auto_timeout_seconds", 300)

    embed = discord.Embed(
        title="Proteção — Menção de Cargos",
        description=(
            "Configure os limites de mencao e as acoes automaticas.\n"
            "Use os botoes abaixo para ajustar cada parametro."
        ),
        color=0x5865F2,
    )
    embed.add_field(name="Limite por Usuario",       value=f"{ul_c} mencoe(s) por {ul_s}s", inline=True)
    embed.add_field(name="Limite por Canal",          value=f"{cl_c} mencoe(s) por {cl_s}s", inline=True)
    embed.add_field(name="Acao ao Exceder",           value=acao,                             inline=True)
    embed.add_field(name="Duracao do Mute/Timeout",   value=f"{t_secs}s",                     inline=True)
    _footer(embed, guild, bot)
    return embed, ProtecaoView(bot, owner_id, guild)

class AcaoSelect(discord.ui.Select):
    def __init__(self, bot, owner_id, guild):
        self._bot      = bot
        self._owner_id = owner_id
        self._guild    = guild
        options = [
            discord.SelectOption(label="Apagar Mensagem", value="delete", description="Remove apenas a mensagem"),
            discord.SelectOption(label="Mute (Timeout)",  value="mute",   description="Silencia o usuario temporariamente"),
            discord.SelectOption(label="Ban",             value="ban",    description="Bane permanentemente o usuario"),
            discord.SelectOption(label="Expulsar",        value="kick",   description="Expulsa o usuario do servidor"),
        ]
        super().__init__(
            placeholder="Escolha a acao ao exceder o limite...",
            min_values=1, max_values=1, options=options, row=0,
        )

    async def callback(self, i: discord.Interaction) -> None:
        c = _cfg(self._bot, i.guild.id)
        c["action"] = self.values[0]
        _save(self._bot)
        embed, view = _build_protecao(self._bot, self._owner_id, i.guild)
        await _update(i, embed, view)

class ProtecaoView(discord.ui.View):
    def __init__(self, bot, owner_id, guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild
        self.add_item(AcaoSelect(bot, owner_id, guild))

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    def _rebuild(self, guild):
        return _build_protecao(self.bot, self.owner_id, guild)

    # ── Limite Usuario ────────────────────────────────────────────
    @discord.ui.button(label="Limite Usuario", style=discord.ButtonStyle.primary, row=1)
    async def limite_usuario(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter, contagem, segundos):
            c = _cfg(self.bot, inter.guild.id)
            c["user_limit_count"]   = max(1, contagem)
            c["user_limit_seconds"] = max(1, segundos)
            _save(self.bot)
            embed, view = self._rebuild(inter.guild)
            await _update(inter, embed, view)

        await i.response.send_modal(
            DoisNumerosModal(
                "Limite por Usuario",
                "Mencoes permitidas (contagem)",
                "Janela de tempo (segundos)",
                cb,
            )
        )

    # ── Limite Canal ──────────────────────────────────────────────
    @discord.ui.button(label="Limite Canal", style=discord.ButtonStyle.primary, row=1)
    async def limite_canal(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter, contagem, segundos):
            c = _cfg(self.bot, inter.guild.id)
            c["channel_limit_count"]   = max(1, contagem)
            c["channel_limit_seconds"] = max(1, segundos)
            _save(self.bot)
            embed, view = self._rebuild(inter.guild)
            await _update(inter, embed, view)

        await i.response.send_modal(
            DoisNumerosModal(
                "Limite por Canal",
                "Mencoes permitidas (contagem)",
                "Janela de tempo (segundos)",
                cb,
            )
        )

    # ── Duracao do Mute ───────────────────────────────────────────
    @discord.ui.button(label="Duracao do Mute (seg)", style=discord.ButtonStyle.secondary, row=2)
    async def duracao_mute(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter, val):
            c = _cfg(self.bot, inter.guild.id)
            c["auto_timeout_seconds"] = max(10, val)
            _save(self.bot)
            embed, view = self._rebuild(inter.guild)
            await _update(inter, embed, view)

        await i.response.send_modal(
            NumeroModal("Duracao do Mute/Timeout", "Duracao em segundos", cb)
        )

    # ── Voltar ────────────────────────────────────────────────────
    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=4)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

# ─────────────────────────────────────────────────────────────
# LOGS
# Botoes: Canal de Logs | Setar Alerta | Remover Alerta | Voltar
# ─────────────────────────────────────────────────────────────

def _build_logs(bot, owner_id, guild):
    cfg      = _cfg(bot, guild.id)
    log_ch   = f"<#{cfg['log_channel_id']}>"   if cfg.get("log_channel_id")   else "Nao definido"
    alert_ch = f"<#{cfg['alert_channel_id']}>" if cfg.get("alert_channel_id") else "Nao definido"
    alerta   = cfg.get("alert_message") or "Nao configurado"

    embed = discord.Embed(
        title="Logs — Menção de Cargos",
        description=(
            "Configure os canais de registro e a mensagem de alerta.\n\n"
            "**Variaveis disponiveis na mensagem de alerta:**\n"
            "`{user}` — usuario que mencionou\n"
            "`{role}` — cargo mencionado\n"
            "`{channel}` — canal da mencao\n"
            "`{message}` — conteudo da mensagem"
        ),
        color=0x5865F2,
    )
    embed.add_field(name="Canal de Logs",     value=log_ch,             inline=True)
    embed.add_field(name="Canal de Alertas",  value=alert_ch,           inline=True)
    embed.add_field(name="Mensagem de Alerta", value=f"`{alerta[:200]}`", inline=False)
    _footer(embed, guild, bot)
    return embed, LogsView(bot, owner_id, guild)

class LogsView(discord.ui.View):
    def __init__(self, bot, owner_id, guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    def _rebuild(self, guild):
        return _build_logs(self.bot, self.owner_id, guild)

    # ── Canal de Logs ─────────────────────────────────────────────
    @discord.ui.button(label="Canal de Logs", style=discord.ButtonStyle.primary, row=0)
    async def canal_logs(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter, texto, panel_msg):
            ch = _parse_channel(inter.guild, texto)
            if ch is None:
                await inter.followup.send("Canal nao encontrado. Verifique a mencao e tente novamente.", ephemeral=True)
                return
            c = _cfg(self.bot, inter.guild.id)
            c["log_channel_id"] = ch.id
            _save(self.bot)
            embed, view = self._rebuild(inter.guild)
            try:
                await panel_msg.edit(embed=embed, view=view)
            except Exception:
                pass
            await inter.followup.send(f"Canal de logs definido para {ch.mention}.", ephemeral=True)

        await _aguardar_mensagem(
            self.bot, i,
            "Mencione o **canal** que sera usado para registrar os logs (ex: `#logs`).\n*(60 segundos para responder)*",
            cb,
        )

    # ── Setar Alerta ──────────────────────────────────────────────
    @discord.ui.button(label="Setar Alerta", style=discord.ButtonStyle.primary, row=0)
    async def setar_alerta(self, i: discord.Interaction, b: discord.ui.Button):
        """
        Fluxo de dois passos:
        1. Bot pede a mensagem de alerta no chat.
        2. Bot pede o canal de alertas no chat.
        """
        panel_msg = i.message

        # Passo 1: mensagem de alerta
        await i.response.send_message(
            "Digite a **mensagem de alerta** que sera enviada quando um cargo monitorado for mencionado.\n"
            "Variaveis: `{user}` `{role}` `{channel}` `{message}`\n"
            "*(60 segundos para responder)*",
            ephemeral=True,
        )

        def check(m): return m.author.id == i.user.id and m.channel.id == i.channel.id

        msg1: discord.Message | None = None
        try:
            msg1 = await self.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            await i.followup.send("Tempo esgotado ao aguardar a mensagem de alerta.", ephemeral=True)
            return
        finally:
            if msg1:
                try:
                    await msg1.delete()
                except Exception:
                    pass

        alert_text = msg1.content.strip()

        # Passo 2: canal de alertas
        await i.followup.send(
            f"Mensagem salva.\n\nAgora mencione o **canal** onde os alertas serao enviados (ex: `#alertas`).\n*(60 segundos para responder)*",
            ephemeral=True,
        )

        msg2: discord.Message | None = None
        try:
            msg2 = await self.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            await i.followup.send("Tempo esgotado ao aguardar o canal de alertas.", ephemeral=True)
            return
        finally:
            if msg2:
                try:
                    await msg2.delete()
                except Exception:
                    pass

        ch = _parse_channel(i.guild, msg2.content.strip())
        if ch is None:
            await i.followup.send("Canal nao encontrado. Salve a mensagem de alerta e configure o canal manualmente.", ephemeral=True)
            return

        c = _cfg(self.bot, i.guild.id)
        c["alert_message"]    = alert_text
        c["alert_channel_id"] = ch.id
        _save(self.bot)

        embed, view = self._rebuild(i.guild)
        try:
            await panel_msg.edit(embed=embed, view=view)
        except Exception:
            pass

        await i.followup.send(
            f"Alerta configurado com sucesso.\nCanal: {ch.mention}",
            ephemeral=True,
        )

    # ── Remover Alerta ────────────────────────────────────────────
    @discord.ui.button(label="Remover Alerta", style=discord.ButtonStyle.danger, row=1)
    async def remover_alerta(self, i: discord.Interaction, b: discord.ui.Button):
        c = _cfg(self.bot, i.guild.id)
        c["alert_message"]    = ""
        c["alert_channel_id"] = None
        _save(self.bot)
        embed, view = self._rebuild(i.guild)
        await _update(i, embed, view)
        await i.followup.send("Mensagem de alerta e canal de alertas removidos.", ephemeral=True)

    # ── Voltar ────────────────────────────────────────────────────
    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=4)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

# ─────────────────────────────────────────────────────────────
# Anti-spam tracking
# ─────────────────────────────────────────────────────────────

_user_timestamps:    dict[int, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
_channel_timestamps: dict[int, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))

# ─────────────────────────────────────────────────────────────
# Cog
# ─────────────────────────────────────────────────────────────

class MencaoCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    def _tem_permissao(self, member: discord.Member) -> bool:
        return member.guild_permissions.administrator or member.guild_permissions.manage_messages

    @commands.hybrid_command(name="menção", description="Abre o painel de Menção de Cargos.")
    async def mencao(self, ctx: commands.Context):
        if not self._tem_permissao(ctx.author):
            await ctx.send("Voce nao tem permissao para usar este comando.", ephemeral=True)
            return
        embed, view = _build_menu_principal(self.bot, ctx.author.id, ctx.guild)
        await ctx.send(embed=embed, view=view, ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return

        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled"):
            return

        # Canal ignorado
        if message.channel.id in cfg.get("ignored_channels", []):
            return

        roles_monitored: list[int] = cfg.get("roles_monitored", [])
        if not roles_monitored:
            return

        mentioned = [r.id for r in message.role_mentions if r.id in roles_monitored]
        if not mentioned:
            return

        member = message.author
        if not isinstance(member, discord.Member):
            return

        # Verificar isencoes
        if member.id in cfg.get("exempt_users", []):
            return
        if any(r.id in cfg.get("exempt_roles", []) for r in member.roles):
            return

        now = time.time()

        # Limite por usuario
        ul_count = cfg.get("user_limit_count", 3)
        ul_secs  = cfg.get("user_limit_seconds", 60)
        u_ts = _user_timestamps[message.guild.id][member.id]
        u_ts[:] = [t for t in u_ts if now - t < ul_secs]
        u_ts.append(now)
        if len(u_ts) > ul_count:
            await self._aplicar_acao(message, cfg)
            return

        # Limite por canal
        cl_count = cfg.get("channel_limit_count", 10)
        cl_secs  = cfg.get("channel_limit_seconds", 60)
        c_ts = _channel_timestamps[message.guild.id][message.channel.id]
        c_ts[:] = [t for t in c_ts if now - t < cl_secs]
        c_ts.append(now)
        if len(c_ts) > cl_count:
            await self._aplicar_acao(message, cfg)
            return

        await self._notificar(message, cfg, mentioned)

    async def _aplicar_acao(self, message: discord.Message, cfg: dict) -> None:
        import datetime as dt
        acao   = cfg.get("action", "delete")
        member = message.author
        guild  = message.guild
        secs   = cfg.get("auto_timeout_seconds", 300)
        try:
            if acao == "delete":
                await message.delete()
            elif acao in ("mute", "timeout"):
                until = discord.utils.utcnow() + dt.timedelta(seconds=secs)
                await member.timeout(until, reason="Limite de mencoes excedido")
                await message.delete()
            elif acao == "ban":
                await guild.ban(member, reason="Limite de mencoes excedido")
                await message.delete()
            elif acao == "kick":
                await guild.kick(member, reason="Limite de mencoes excedido")
                await message.delete()
        except Exception:
            pass
        await self._enviar_log(message, cfg, acao=acao)

    async def _notificar(self, message: discord.Message, cfg: dict, role_ids: list[int]) -> None:
        guild               = message.guild
        mentioned_roles_str = ", ".join(f"<@&{r}>" for r in role_ids)
        custom              = cfg.get("alert_message", "")

        texto = (
            custom
            .replace("{user}",    message.author.mention)
            .replace("{channel}", message.channel.mention)
            .replace("{role}",    mentioned_roles_str)
            .replace("{message}", message.content[:200])
        ) if custom else (
            f"O cargo {mentioned_roles_str} foi mencionado por "
            f"{message.author.mention} em {message.channel.mention}."
        )

        alert_id = cfg.get("alert_channel_id")
        if alert_id:
            ch = guild.get_channel(alert_id)
            if isinstance(ch, discord.TextChannel):
                embed = discord.Embed(
                    title="Alerta de Mencao",
                    description=texto,
                    color=0xF0B232,
                    timestamp=datetime.now(timezone.utc),
                )
                embed.add_field(name="Canal",  value=message.channel.mention, inline=True)
                embed.add_field(name="Autor",  value=message.author.mention,  inline=True)
                embed.add_field(name="Cargos", value=mentioned_roles_str,     inline=True)
                if guild.icon:
                    embed.set_footer(text=guild.name, icon_url=guild.icon.url)
                else:
                    embed.set_footer(text=guild.name)
                if self.bot.user and self.bot.user.avatar:
                    embed.set_thumbnail(url=self.bot.user.avatar.url)
                try:
                    await ch.send(embed=embed)
                except Exception:
                    pass

        await self._enviar_log(message, cfg, role_ids=role_ids)

    async def _enviar_log(
        self,
        message: discord.Message,
        cfg: dict,
        role_ids: list[int] | None = None,
        acao: str | None = None,
    ) -> None:
        log_id = cfg.get("log_channel_id")
        if not log_id:
            return
        ch = message.guild.get_channel(log_id)
        if not isinstance(ch, discord.TextChannel):
            return

        embed = discord.Embed(
            title="Registro de Mencao",
            color=0x248046 if not acao else 0xED4245,
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Usuario", value=message.author.mention,  inline=True)
        embed.add_field(name="Canal",   value=message.channel.mention, inline=True)
        embed.add_field(name="Data",    value=discord.utils.format_dt(datetime.now(timezone.utc), "F"), inline=False)
        if role_ids:
            embed.add_field(
                name="Cargos Mencionados",
                value=", ".join(f"<@&{r}>" for r in role_ids),
                inline=False,
            )
        if acao:
            embed.add_field(name="Acao Aplicada", value=_ACOES_LABEL.get(acao, acao), inline=True)
        guild = message.guild
        if guild.icon:
            embed.set_footer(text=guild.name, icon_url=guild.icon.url)
        else:
            embed.set_footer(text=guild.name)
        if self.bot.user and self.bot.user.avatar:
            embed.set_thumbnail(url=self.bot.user.avatar.url)
        try:
            await ch.send(embed=embed)
        except Exception:
            pass

# ─────────────────────────────────────────────────────────────
async def setup(bot: Any) -> None:
    await bot.add_cog(MencaoCog(bot))