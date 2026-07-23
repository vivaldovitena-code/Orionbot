"""
config_antban.py - Modulo de Anti-Banimento (OrionBot)

Protege membros com cargos AntBan de serem banidos.
Apenas membros com cargos Permitidos podem banir membros protegidos.
Usa audit log para detectar bans e desbanir automaticamente.
"""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timezone
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------
MENU_INFO = {
    "name": "Anti Banimento",
    "description": "Protege membros com cargos AntBan de serem banidos por nao autorizados.",
}

SECTION     = "config_antban"
TITLE       = "Anti Banimento"
DESCRIPTION = "Protege membros com cargos AntBan de serem banidos por nao autorizados."

DEFAULTS: dict[str, Any] = {
    "enabled":           False,
    "cargos_antban":     [],   # lista de role IDs protegidos
    "cargos_permitidos": [],   # lista de role IDs que podem banir protegidos
    "log_channel":       None,
}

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

def _footer_user(embed: discord.Embed, guild: discord.Guild, bot: Any, user: discord.Member | None = None) -> None:
    icon = guild.icon.url if guild.icon else None
    if user:
        embed.set_footer(
            text=f"Comando solicitado por: {user.display_name}",
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
    else:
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


def _role_list_val(guild: discord.Guild, ids: list[int]) -> str:
    if not ids:
        return "`Nao Definido`"
    mentions = []
    for rid in ids:
        r = guild.get_role(rid)
        if r:
            mentions.append(r.mention)
    return ", ".join(mentions) if mentions else "`Nao Definido`"


def _ch_val(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id:
        return "`Nao foi definido.`"
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else "`Nao foi definido.`"


# ---------------------------------------------------------------------------
# Embeds
# ---------------------------------------------------------------------------

def _build_main_embed(
    guild: discord.Guild,
    bot: Any,
    cfg: dict[str, Any],
    owner: discord.Member | None,
    requester: discord.Member | None = None,
) -> discord.Embed:
    enabled    = cfg.get("enabled", False)
    status_ico = "🔴" if not enabled else "🟢"
    status_txt = "(Desativado)" if not enabled else "(Ativado)"
    color      = 0x248046 if enabled else 0xED4245

    antban_ids     = cfg.get("cargos_antban", [])
    permitidos_ids = cfg.get("cargos_permitidos", [])

    antban_val     = _role_list_val(guild, antban_ids)
    permitidos_cnt = f"`{len(permitidos_ids)} cargo(s)`" if permitidos_ids else "`Nao Definido`"

    embed = discord.Embed(
        title=f"Sistema de Ant Banimento — {guild.name}",
        color=color,
    )

    # Administrador
    owner_val = f"{owner.mention} (`{owner.id}`)" if owner else "`Nao encontrado`"
    embed.add_field(
        name="🛡️ Administrador",
        value=owner_val,
        inline=False,
    )

    # Informacoes
    embed.add_field(
        name="ℹ️ Informacoes",
        value=(
            f"Status: {status_ico} `{status_txt}`\n"
            f"Canal de Logs: {_ch_val(guild, cfg.get('log_channel'))}"
        ),
        inline=False,
    )

    # Protecao
    embed.add_field(
        name="ℹ️ Protecao",
        value=(
            f"Cargos com AntBan: {antban_val}\n"
            f"Cargos Permitidos: {permitidos_cnt}"
        ),
        inline=False,
    )

    _footer_user(embed, guild, bot, requester)
    return embed


def _build_lista_embed(
    guild: discord.Guild,
    bot: Any,
    cfg: dict[str, Any],
    requester: discord.Member | None = None,
) -> discord.Embed:
    antban_ids     = cfg.get("cargos_antban", [])
    permitidos_ids = cfg.get("cargos_permitidos", [])

    def _fmt_list(ids: list[int]) -> str:
        if not ids:
            return "`Nenhum cargo configurado.`"
        lines = []
        for rid in ids:
            r = guild.get_role(rid)
            lines.append(f"• {r.mention} (`{rid}`)" if r else f"• `{rid}` (removido)")
        return "\n".join(lines)

    embed = discord.Embed(
        title="Configuracoes — Anti Banimento",
        color=0xFFFFFF,
    )
    embed.add_field(
        name="Cargos com AntBan (Protegidos)",
        value=_fmt_list(antban_ids),
        inline=False,
    )
    embed.add_field(
        name="Cargos Permitidos (Podem banir protegidos)",
        value=_fmt_list(permitidos_ids),
        inline=False,
    )
    embed.add_field(
        name="Canal de Logs",
        value=_ch_val(guild, cfg.get("log_channel")),
        inline=False,
    )
    _footer_user(embed, guild, bot, requester)
    return embed


# ---------------------------------------------------------------------------
# Builders (embed, view)
# ---------------------------------------------------------------------------

def _get_owner(guild: discord.Guild) -> discord.Member | None:
    return guild.owner


def _build_menu_principal(
    bot: Any, owner_id: int, guild: discord.Guild,
    requester: discord.Member | None = None,
):
    cfg   = _cfg(bot, guild.id)
    owner = _get_owner(guild)
    embed = _build_main_embed(guild, bot, cfg, owner, requester)
    view  = MenuPrincipalView(bot, owner_id, guild, requester)
    return embed, view


# ---------------------------------------------------------------------------
# Alias de compatibilidade com o OrionBot
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot: Any, config: Any, owner_id: int | None = None):
    cfg   = _cfg(bot, guild.id)
    owner = _get_owner(guild)
    # Tentar obter o membro requester pelo owner_id
    requester = guild.get_member(owner_id) if owner_id else None
    embed = _build_main_embed(guild, bot, cfg, owner, requester)
    view  = MenuPrincipalView(bot, owner_id or 0, guild, requester)
    return embed, view


class ConfigView:
    pass


# ---------------------------------------------------------------------------
# MENU PRINCIPAL
# Linha 0: Voltar | Ativar | Add Cargo AntBan | Add Cargo Permitido | Add Logs
# Linha 1: Listar Configuracoes | Resetar Configuracoes
# ---------------------------------------------------------------------------

class MenuPrincipalView(discord.ui.View):
    def __init__(
        self, bot: Any, owner_id: int, guild: discord.Guild,
        requester: discord.Member | None = None,
    ):
        super().__init__(timeout=300)
        self.bot       = bot
        self.owner_id  = owner_id
        self.guild     = guild
        self.requester = requester

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Linha 0 ───────────────────────────────────────────────────

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.primary, row=0)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        if hasattr(self.bot, "open_module_menu"):
            await self.bot.open_module_menu(i)
        else:
            await i.message.delete()
            self.stop()

    @discord.ui.button(label="Ativar", style=discord.ButtonStyle.success, row=0)
    async def btn_ativar(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(self.bot)
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild, self.requester)
        await _update(i, embed, view)

    @discord.ui.button(label="Adicionar Cargo (Ant Ban)", style=discord.ButtonStyle.secondary, row=0)
    async def btn_add_antban(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_add_cargo(self.bot, i, self.owner_id, lista="cargos_antban", self_ref=self)

    @discord.ui.button(label="Adicionar Cargo (Permitidos)", style=discord.ButtonStyle.secondary, row=0)
    async def btn_add_permitido(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_add_cargo(self.bot, i, self.owner_id, lista="cargos_permitidos", self_ref=self)

    @discord.ui.button(label="Adicionar Logs", style=discord.ButtonStyle.secondary, row=0)
    async def btn_logs(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_logs(self.bot, i, self.owner_id, self_ref=self)

    # ── Linha 1 ───────────────────────────────────────────────────

    @discord.ui.button(label="Listar Configuracoes", style=discord.ButtonStyle.secondary, row=1)
    async def btn_listar(self, i: discord.Interaction, b: discord.ui.Button):
        cfg   = _cfg(self.bot, i.guild.id)
        embed = _build_lista_embed(i.guild, self.bot, cfg, self.requester)
        view  = ListaView(self.bot, self.owner_id, i.guild, self.requester)
        await _update(i, embed, view)

    @discord.ui.button(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=1)
    async def btn_resetar(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_resetar(self.bot, i, self.owner_id, self_ref=self)


# ---------------------------------------------------------------------------
# LISTA VIEW (sub-painel de listagem com remocao)
# ---------------------------------------------------------------------------

class ListaView(discord.ui.View):
    def __init__(
        self, bot: Any, owner_id: int, guild: discord.Guild,
        requester: discord.Member | None = None,
    ):
        super().__init__(timeout=300)
        self.bot       = bot
        self.owner_id  = owner_id
        self.guild     = guild
        self.requester = requester

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    @discord.ui.button(label="Remover Cargo AntBan", style=discord.ButtonStyle.danger, row=0)
    async def btn_rem_antban(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_remover_cargo(self.bot, i, self.owner_id, lista="cargos_antban", self_ref=self)

    @discord.ui.button(label="Remover Cargo Permitido", style=discord.ButtonStyle.danger, row=0)
    async def btn_rem_permitido(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_remover_cargo(self.bot, i, self.owner_id, lista="cargos_permitidos", self_ref=self)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild, self.requester)
        await _update(i, embed, view)


# ---------------------------------------------------------------------------
# FLUXO: Adicionar cargo a uma lista (antban ou permitidos)
# ---------------------------------------------------------------------------

async def _fluxo_add_cargo(
    bot: Any,
    i: discord.Interaction,
    owner_id: int,
    lista: str,
    self_ref: MenuPrincipalView,
) -> None:
    panel_msg = i.message
    guild     = i.guild
    nome_lista = "AntBan (Protegidos)" if lista == "cargos_antban" else "Permitidos (podem banir protegidos)"

    await i.followup.send(
        f"Mencione ou envie o ID do cargo a adicionar na lista **{nome_lista}**.\n"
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

    texto = msg.content.strip().lstrip("<@&").rstrip(">")
    role: discord.Role | None = None
    try:
        role = guild.get_role(int(texto))
    except ValueError:
        role = discord.utils.get(guild.roles, name=msg.content.strip())

    if role is None:
        await i.followup.send(
            "Cargo nao encontrado. Mencione o cargo, envie o ID ou o nome exato.",
            ephemeral=True,
        )
        return

    cfg  = _cfg(bot, guild.id)
    ids: list = cfg.setdefault(lista, [])

    if role.id in ids:
        await i.followup.send(
            f"{role.mention} ja esta na lista **{nome_lista}**.",
            ephemeral=True,
        )
        return

    ids.append(role.id)
    _save(bot)

    embed, view = _build_menu_principal(bot, owner_id, guild, self_ref.requester)
    try:
        await panel_msg.edit(embed=embed, view=view)
    except Exception:
        pass
    await i.followup.send(
        f"{role.mention} adicionado a lista **{nome_lista}**.",
        ephemeral=True,
    )


# ---------------------------------------------------------------------------
# FLUXO: Remover cargo de uma lista
# ---------------------------------------------------------------------------

async def _fluxo_remover_cargo(
    bot: Any,
    i: discord.Interaction,
    owner_id: int,
    lista: str,
    self_ref: ListaView,
) -> None:
    panel_msg = i.message
    guild     = i.guild
    cfg       = _cfg(bot, guild.id)
    ids: list = cfg.get(lista, [])
    nome_lista = "AntBan (Protegidos)" if lista == "cargos_antban" else "Permitidos"

    if not ids:
        await i.followup.send(
            f"A lista **{nome_lista}** esta vazia.",
            ephemeral=True,
        )
        return

    # Montar lista legivel
    linhas = []
    for rid in ids:
        r = guild.get_role(rid)
        linhas.append(f"• {r.mention} (`{rid}`)" if r else f"• `{rid}` (removido)")
    lista_txt = "\n".join(linhas)

    await i.followup.send(
        f"**Cargos na lista {nome_lista}:**\n{lista_txt}\n\n"
        "Mencione ou envie o ID do cargo a **remover**.\n"
        "*(60 segundos para responder)*",
        ephemeral=True,
    )

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg: discord.Message | None = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=60)
    except asyncio.TimeoutError:
        await i.followup.send("Tempo esgotado. Operacao cancelada.", ephemeral=True)
        return
    finally:
        if msg:
            try:
                await msg.delete()
            except Exception:
                pass

    texto = msg.content.strip().lstrip("<@&").rstrip(">")
    role: discord.Role | None = None
    try:
        role = guild.get_role(int(texto))
    except ValueError:
        role = discord.utils.get(guild.roles, name=msg.content.strip())

    target_id = role.id if role else None
    if target_id is None:
        # Tentar por ID bruto
        try:
            target_id = int(texto)
        except ValueError:
            await i.followup.send("Cargo nao encontrado.", ephemeral=True)
            return

    if target_id not in ids:
        await i.followup.send(
            "Esse cargo nao esta na lista.",
            ephemeral=True,
        )
        return

    ids.remove(target_id)
    _save(bot)

    # Atualizar embed de lista
    cfg_novo  = _cfg(bot, guild.id)
    embed_new = _build_lista_embed(guild, bot, cfg_novo, self_ref.requester)
    view_new  = ListaView(bot, owner_id, guild, self_ref.requester)
    try:
        await panel_msg.edit(embed=embed_new, view=view_new)
    except Exception:
        pass

    nome_role = role.mention if role else f"`{target_id}`"
    await i.followup.send(
        f"{nome_role} removido da lista **{nome_lista}**.",
        ephemeral=True,
    )


# ---------------------------------------------------------------------------
# FLUXO: Definir canal de logs
# ---------------------------------------------------------------------------

async def _fluxo_definir_logs(
    bot: Any,
    i: discord.Interaction,
    owner_id: int,
    self_ref: MenuPrincipalView,
) -> None:
    panel_msg = i.message
    guild     = i.guild

    await i.followup.send(
        "Mencione ou envie o ID do canal de logs.\n"
        "Para remover o canal, envie: `remover`\n"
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
        cfg["log_channel"] = None
        _save(bot)
        embed, view = _build_menu_principal(bot, owner_id, guild, self_ref.requester)
        try:
            await panel_msg.edit(embed=embed, view=view)
        except Exception:
            pass
        await i.followup.send("Canal de logs removido.", ephemeral=True)
        return

    raw = texto.lstrip("<#").rstrip(">")
    ch: discord.TextChannel | None = None
    try:
        ch = guild.get_channel(int(raw))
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

    embed, view = _build_menu_principal(bot, owner_id, guild, self_ref.requester)
    try:
        await panel_msg.edit(embed=embed, view=view)
    except Exception:
        pass
    await i.followup.send(
        f"Canal de logs definido para {ch.mention}.",
        ephemeral=True,
    )


# ---------------------------------------------------------------------------
# FLUXO: Resetar Configuracoes
# ---------------------------------------------------------------------------

async def _fluxo_resetar(
    bot: Any,
    i: discord.Interaction,
    owner_id: int,
    self_ref: MenuPrincipalView,
) -> None:
    panel_msg = i.message
    guild     = i.guild

    await i.followup.send(
        "Tem certeza que deseja resetar todas as configuracoes do Anti Banimento?\n"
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

    cfg = _cfg(bot, guild.id)
    for key, value in DEFAULTS.items():
        cfg[key] = copy.deepcopy(value)
    _save(bot)

    embed, view = _build_menu_principal(bot, owner_id, guild, self_ref.requester)
    try:
        await panel_msg.edit(embed=embed, view=view)
    except Exception:
        pass
    await i.followup.send(
        "Todas as configuracoes do Anti Banimento foram resetadas.",
        ephemeral=True,
    )


# ---------------------------------------------------------------------------
# Logica de protecao: audit log watcher
# ---------------------------------------------------------------------------

async def _enviar_log_antban(
    guild: discord.Guild,
    bot: Any,
    cfg: dict[str, Any],
    banido: discord.User,
    executor: discord.Member | discord.User | None,
    motivo_acao: str,
) -> None:
    log_id = cfg.get("log_channel")
    if not log_id:
        return
    ch = guild.get_channel(log_id)
    if not isinstance(ch, discord.TextChannel):
        return

    embed = discord.Embed(
        title="Anti Banimento — Intervencao",
        description=motivo_acao,
        color=0xED4245,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(
        name="Membro Protegido",
        value=f"{banido.mention} (`{banido}`)",
        inline=True,
    )
    if executor:
        embed.add_field(
            name="Banido por",
            value=f"{executor.mention} (`{executor}`)",
            inline=True,
        )
    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    if banido.avatar:
        embed.set_thumbnail(url=banido.avatar.url)

    try:
        await ch.send(embed=embed)
    except Exception:
        pass


async def _notificar_executor(
    executor: discord.Member | discord.User,
    guild: discord.Guild,
    banido: discord.User,
) -> None:
    embed = discord.Embed(
        title="Anti Banimento",
        description=(
            f"O seu ban em **{banido}** foi revertido.\n"
            f"Esse membro possui protecao AntBan no servidor **{guild.name}**.\n"
            "Apenas membros com cargos autorizados podem bani-lo."
        ),
        color=0xED4245,
        timestamp=datetime.now(timezone.utc),
    )
    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    try:
        await executor.send(embed=embed)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------

class AntiBanListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    # ── Evento de ban ─────────────────────────────────────────────
    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User) -> None:
        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return

        antban_ids     = cfg.get("cargos_antban", [])
        permitidos_ids = cfg.get("cargos_permitidos", [])

        if not antban_ids:
            return

        # Verificar se o membro banido tinha algum cargo protegido
        # Como ja foi banido, precisamos verificar via audit log
        # Aguarda um momento para o audit log ser atualizado
        await asyncio.sleep(1)

        executor: discord.Member | discord.User | None = None
        try:
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.ban):
                if entry.target and entry.target.id == user.id:
                    executor = entry.user
                    break
        except (discord.Forbidden, discord.HTTPException):
            pass

        # Verificar se o executor tem cargo permitido
        if executor and isinstance(executor, discord.Member):
            exec_role_ids = {r.id for r in executor.roles}
            if any(rid in exec_role_ids for rid in permitidos_ids):
                # Executor e autorizado — nao intervir
                return

        # Verificar se o usuario banido tinha cargo antban
        # Como ja foi banido, consultamos o cache de membros (pode ter saido)
        # Usamos o audit log de adicao de cargo para verificar os cargos que tinha
        # Alternativa: verificar via audit log do proprio ban se havia cargo
        # O metodo mais confiavel e guardar os membros com antban em cache no on_member_update
        # Mas como solucao robusta: verificar se o user.id esta em _membros_protegidos
        if guild.id not in _membros_protegidos:
            return

        if user.id not in _membros_protegidos.get(guild.id, set()):
            return

        # Membro era protegido e executor nao e autorizado: desbanir
        try:
            await guild.unban(user, reason="Anti Banimento: membro protegido por AntBan.")
        except discord.Forbidden:
            await _enviar_log_antban(
                guild, self.bot, cfg, user, executor,
                "Tentativa de ban bloqueada, mas sem permissao para desbanir. Verifique as permissoes do bot.",
            )
            return
        except discord.HTTPException:
            return

        motivo = (
            f"Ban revertido automaticamente. "
            f"{user} e protegido pelo AntBan e o executor nao possui cargo autorizado."
        )
        await _enviar_log_antban(guild, self.bot, cfg, user, executor, motivo)

        if executor:
            await _notificar_executor(executor, guild, user)

    # ── Manter cache de membros protegidos ────────────────────────

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        """Popula o cache de membros protegidos ao iniciar."""
        for guild in self.bot.guilds:
            await _atualizar_cache_guild(self.bot, guild)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        """Atualiza o cache quando os cargos de um membro mudam."""
        if before.roles == after.roles:
            return
        cfg        = _cfg(self.bot, after.guild.id)
        antban_ids = set(cfg.get("cargos_antban", []))
        if not antban_ids:
            return
        guild_id   = after.guild.id
        _membros_protegidos.setdefault(guild_id, set())
        tem_antban = bool({r.id for r in after.roles} & antban_ids)
        if tem_antban:
            _membros_protegidos[guild_id].add(after.id)
        else:
            _membros_protegidos[guild_id].discard(after.id)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        cfg        = _cfg(self.bot, member.guild.id)
        antban_ids = set(cfg.get("cargos_antban", []))
        if not antban_ids:
            return
        tem_antban = bool({r.id for r in member.roles} & antban_ids)
        if tem_antban:
            _membros_protegidos.setdefault(member.guild.id, set()).add(member.id)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        _membros_protegidos.get(member.guild.id, set()).discard(member.id)

    # ── Helper: verificar se executor e autorizado ────────────────
    def _executor_autorizado(self, executor: discord.Member, cfg: dict[str, Any]) -> bool:
        """
        Retorna True se o executor pode banir membros protegidos.
        Admins e o dono do servidor passam sempre.
        Caso contrario, verifica se tem algum cargo da lista Permitidos.
        """
        if executor.guild_permissions.administrator:
            return True
        if executor.id == executor.guild.owner_id:
            return True
        permitidos_ids = set(cfg.get("cargos_permitidos", []))
        exec_role_ids  = {r.id for r in executor.roles}
        return bool(exec_role_ids & permitidos_ids)

    # ── /ban ──────────────────────────────────────────────────────
    @discord.app_commands.command(
        name="ban",
        description="Bane um membro do servidor. Requer cargo autorizado para banes em membros protegidos.",
    )
    @discord.app_commands.describe(
        membro="Membro a ser banido",
        motivo="Motivo do banimento",
        deletar_mensagens="Dias de mensagens a deletar (0-7)",
    )
    async def cmd_ban(
        self,
        interaction: discord.Interaction,
        membro: discord.Member,
        motivo: str = "Sem motivo.",
        deletar_mensagens: discord.app_commands.Range[int, 0, 7] = 0,
    ) -> None:
        guild = interaction.guild
        cfg   = _cfg(self.bot, guild.id)

        # Verificar permissao base (ban members)
        if not interaction.user.guild_permissions.ban_members:
            await interaction.response.send_message(
                "Voce nao tem permissao para banir membros.",
                ephemeral=True,
            )
            return

        if membro.bot:
            await interaction.response.send_message(
                "Nao e possivel banir bots com este comando.",
                ephemeral=True,
            )
            return

        if membro.id == interaction.user.id:
            await interaction.response.send_message(
                "Voce nao pode banir a si mesmo.",
                ephemeral=True,
            )
            return

        if membro.top_role >= interaction.user.top_role and interaction.user.id != guild.owner_id:
            await interaction.response.send_message(
                "Voce nao pode banir um membro com cargo igual ou superior ao seu.",
                ephemeral=True,
            )
            return

        # Verificar se o sistema esta ativo e o membro e protegido
        sistema_ativo  = cfg.get("enabled", False)
        antban_ids     = set(cfg.get("cargos_antban", []))
        membro_role_ids = {r.id for r in membro.roles}
        e_protegido    = bool(membro_role_ids & antban_ids) if antban_ids else False

        if sistema_ativo and e_protegido:
            # Verificar se executor tem cargo Permitido
            if not self._executor_autorizado(interaction.user, cfg):
                embed = discord.Embed(
                    title="Anti Banimento — Acao Bloqueada",
                    description=(
                        f"{membro.mention} possui protecao AntBan.\n"
                        "Voce nao possui um cargo autorizado para banir membros protegidos."
                    ),
                    color=0xED4245,
                    timestamp=datetime.now(timezone.utc),
                )
                if guild.icon:
                    embed.set_footer(text=guild.name, icon_url=guild.icon.url)
                await interaction.response.send_message(embed=embed, ephemeral=True)
                return

        # Executar ban
        await interaction.response.defer(ephemeral=True)

        try:
            await membro.ban(reason=f"{motivo} (por {interaction.user})", delete_message_days=deletar_mensagens)
        except discord.Forbidden:
            await interaction.followup.send(
                "Sem permissao para banir esse membro. Verifique a hierarquia de cargos do bot.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as exc:
            await interaction.followup.send(
                f"Erro ao banir: `{exc.text}`",
                ephemeral=True,
            )
            return

        # Log
        log_id = cfg.get("log_channel")
        if log_id:
            ch_log = guild.get_channel(log_id)
            if isinstance(ch_log, discord.TextChannel):
                embed_log = discord.Embed(
                    title="Membro Banido",
                    color=0xED4245,
                    timestamp=datetime.now(timezone.utc),
                )
                embed_log.add_field(name="Membro",     value=f"{membro.mention} (`{membro}`)",       inline=True)
                embed_log.add_field(name="Moderador",  value=f"{interaction.user.mention}",           inline=True)
                embed_log.add_field(name="Motivo",     value=motivo,                                  inline=False)
                if e_protegido:
                    embed_log.add_field(
                        name="Observacao",
                        value="Membro possuia cargo AntBan. Ban autorizado pelo cargo Permitido do moderador.",
                        inline=False,
                    )
                if guild.icon:
                    embed_log.set_footer(text=guild.name, icon_url=guild.icon.url)
                if membro.avatar:
                    embed_log.set_thumbnail(url=membro.avatar.url)
                try:
                    await ch_log.send(embed=embed_log)
                except Exception:
                    pass

        embed_resp = discord.Embed(
            title="Membro Banido",
            description=f"{membro.mention} (`{membro}`) foi banido com sucesso.",
            color=0x248046,
            timestamp=datetime.now(timezone.utc),
        )
        embed_resp.add_field(name="Motivo", value=motivo, inline=False)
        if guild.icon:
            embed_resp.set_footer(text=guild.name, icon_url=guild.icon.url)
        if membro.avatar:
            embed_resp.set_thumbnail(url=membro.avatar.url)

        await interaction.followup.send(embed=embed_resp, ephemeral=True)

    # ── /unban ────────────────────────────────────────────────────
    @discord.app_commands.command(
        name="unban",
        description="Desbane um utilizador do servidor.",
    )
    @discord.app_commands.describe(
        user_id="ID do utilizador a desbanir",
        motivo="Motivo do desbanimento",
    )
    async def cmd_unban(
        self,
        interaction: discord.Interaction,
        user_id: str,
        motivo: str = "Sem motivo.",
    ) -> None:
        guild = interaction.guild
        cfg   = _cfg(self.bot, guild.id)

        if not interaction.user.guild_permissions.ban_members:
            await interaction.response.send_message(
                "Voce nao tem permissao para desbanir membros.",
                ephemeral=True,
            )
            return

        # Verificar se o sistema esta ativo; se sim, so Permitidos podem desbanir
        sistema_ativo = cfg.get("enabled", False)
        if sistema_ativo and not self._executor_autorizado(interaction.user, cfg):
            await interaction.response.send_message(
                "O sistema Anti Banimento esta ativo. Apenas membros com cargos autorizados podem desbanir.",
                ephemeral=True,
            )
            return

        try:
            uid = int(user_id.strip())
        except ValueError:
            await interaction.response.send_message(
                "ID invalido. Envie apenas o numero do ID do utilizador.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        # Procurar na lista de bans
        alvo: discord.BanEntry | None = None
        try:
            alvo = await guild.fetch_ban(discord.Object(id=uid))
        except discord.NotFound:
            await interaction.followup.send(
                "Esse utilizador nao esta banido neste servidor.",
                ephemeral=True,
            )
            return
        except discord.Forbidden:
            await interaction.followup.send(
                "Sem permissao para ver a lista de bans.",
                ephemeral=True,
            )
            return

        try:
            await guild.unban(alvo.user, reason=f"{motivo} (por {interaction.user})")
        except discord.Forbidden:
            await interaction.followup.send(
                "Sem permissao para desbanir esse utilizador.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as exc:
            await interaction.followup.send(
                f"Erro ao desbanir: `{exc.text}`",
                ephemeral=True,
            )
            return

        # Log
        log_id = cfg.get("log_channel")
        if log_id:
            ch_log = guild.get_channel(log_id)
            if isinstance(ch_log, discord.TextChannel):
                embed_log = discord.Embed(
                    title="Membro Desbanido",
                    color=0x248046,
                    timestamp=datetime.now(timezone.utc),
                )
                embed_log.add_field(name="Utilizador", value=f"`{alvo.user}` (`{uid}`)", inline=True)
                embed_log.add_field(name="Moderador",  value=f"{interaction.user.mention}",   inline=True)
                embed_log.add_field(name="Motivo",     value=motivo,                          inline=False)
                if guild.icon:
                    embed_log.set_footer(text=guild.name, icon_url=guild.icon.url)
                if alvo.user.avatar:
                    embed_log.set_thumbnail(url=alvo.user.avatar.url)
                try:
                    await ch_log.send(embed=embed_log)
                except Exception:
                    pass

        embed_resp = discord.Embed(
            title="Membro Desbanido",
            description=f"`{alvo.user}` foi desbanido com sucesso.",
            color=0x248046,
            timestamp=datetime.now(timezone.utc),
        )
        embed_resp.add_field(name="Motivo", value=motivo, inline=False)
        if guild.icon:
            embed_resp.set_footer(text=guild.name, icon_url=guild.icon.url)

        await interaction.followup.send(embed=embed_resp, ephemeral=True)

    # ── Comando de painel ─────────────────────────────────────────
    @commands.hybrid_command(
        name="antban",
        description="Abre o painel de configuracao do Anti Banimento.",
    )
    async def cmd_antban(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Sem permissao para usar este comando.", ephemeral=True)
            return
        embed, view = _build_menu_principal(self.bot, ctx.author.id, ctx.guild, ctx.author)
        await ctx.send(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# Cache global: { guild_id: set(member_ids com cargo antban) }
# Necessario porque on_member_ban recebe discord.User (sem cargos)
# ---------------------------------------------------------------------------
_membros_protegidos: dict[int, set[int]] = {}


async def _atualizar_cache_guild(bot: Any, guild: discord.Guild) -> None:
    """Popula o cache de membros protegidos para um guild."""
    cfg        = _cfg(bot, guild.id)
    antban_ids = set(cfg.get("cargos_antban", []))
    protegidos: set[int] = set()
    if antban_ids:
        for member in guild.members:
            if {r.id for r in member.roles} & antban_ids:
                protegidos.add(member.id)
    _membros_protegidos[guild.id] = protegidos


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
async def setup(bot: Any) -> None:
    await bot.add_cog(AntiBanListener(bot))