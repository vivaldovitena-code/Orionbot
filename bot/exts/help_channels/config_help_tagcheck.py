from __future__ import annotations

import asyncio
import copy
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

import discord
from discord.ext import commands, tasks

# ---------------------------------------------------------------------------
# Logger dedicado
# ---------------------------------------------------------------------------

log = logging.getLogger("tagcheck")
if not log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter(
            "[TagCheck] %(asctime)s | %(levelname)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    log.addHandler(_handler)
    log.setLevel(logging.DEBUG)

# ---------------------------------------------------------------------------
# Cache manual de clan tags
# ---------------------------------------------------------------------------

_clan_cache: dict[tuple[int, int], dict] = {}


def _cache_clan_from_payload(guild_id: int, member_data: dict) -> None:
    user        = member_data.get("user") or {}
    user_id_raw = user.get("id") or member_data.get("user_id")
    if not user_id_raw:
        return
    try:
        user_id = int(user_id_raw)
    except (TypeError, ValueError):
        return

    if "clan" not in member_data:
        return

    clan_raw = member_data["clan"]

    if not clan_raw:
        _clan_cache[(guild_id, user_id)] = {}
        log.debug("[ClanCache] Clan removido/ausente | guild=%s | user=%s", guild_id, user_id)
        return

    identity_guild_id_raw = (
        clan_raw.get("identity_guild_id")
        or clan_raw.get("guild_id")
    )
    try:
        identity_guild_id = int(identity_guild_id_raw) if identity_guild_id_raw else None
    except (TypeError, ValueError):
        identity_guild_id = None

    entry = {
        "identity_guild_id": identity_guild_id,
        "tag":               clan_raw.get("tag", ""),
        "identity_enabled":  bool(clan_raw.get("identity_enabled", False)),
        "raw":               clan_raw,
    }
    _clan_cache[(guild_id, user_id)] = entry
    log.debug(
        "[ClanCache] Atualizado | guild=%s | user=%s | identity_guild_id=%s | tag=%s | enabled=%s",
        guild_id, user_id, identity_guild_id, entry["tag"], entry["identity_enabled"],
    )


# ---------------------------------------------------------------------------
# Helpers de leitura tolerante de primary_guild / clan
# ---------------------------------------------------------------------------

def _snowflake(value: Any) -> Optional[int]:
    try:
        if value is None:
            return None
        if isinstance(value, int):
            return value
        text = str(value).strip()
        return int(text) if text.isdigit() else None
    except Exception:
        return None


def _normalize_tag(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().casefold()


def _get_attr(obj: Any, *names: str, default: Any = None) -> Any:
    if obj is None:
        return default
    for name in names:
        if isinstance(obj, dict) and name in obj:
            value = obj.get(name)
            if value is not None:
                return value
        value = getattr(obj, name, None)
        if value is not None:
            return value
    return default


def _visible_text(member: discord.Member) -> str:
    return " ".join(
        part for part in [
            getattr(member, "display_name", "") or "",
            getattr(member, "global_name",   "") or "",
            getattr(member, "name",          "") or "",
        ]
        if part
    ).casefold()


def _extract_primary_guild(obj: Any) -> tuple[Optional[int], bool, str, str]:
    primary = getattr(obj, "primary_guild", None)

    if primary is None and isinstance(obj, dict):
        primary = (
            obj.get("primary_guild")
            or obj.get("primaryGuild")
            or obj.get("clan")
        )

    if primary is None:
        return None, False, "", ""

    identity_guild_id = _snowflake(
        _get_attr(primary, "identity_guild_id", "guild_id", "server_id", "id")
    )
    identity_enabled = bool(
        _get_attr(primary, "identity_enabled", "enabled", "active", default=False)
    )
    tag = str(
        _get_attr(primary, "tag", "text", "name", default="") or ""
    ).strip()
    badge = str(
        _get_attr(primary, "badge", "icon", "emoji", default="") or ""
    ).strip()

    return identity_guild_id, identity_enabled, tag, badge


async def _best_member_or_user(
    bot: Any,
    guild: discord.Guild,
    user_id: int,
) -> tuple[Optional[discord.Member], Optional[discord.User]]:
    member = guild.get_member(user_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            member = None

    user = None
    try:
        user = await bot.fetch_user(user_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException, AttributeError):
        user = None

    return member, user


# ---------------------------------------------------------------------------
# Resultado da validação
# ---------------------------------------------------------------------------

@dataclass
class _ValidationResult:
    approved:          bool
    gate:              str
    reason:            str
    clan_tag:          str  = field(default="")
    clan_identity_id:  Optional[int] = field(default=None)
    source:            str  = field(default="unknown")


# ---------------------------------------------------------------------------
# Motor de avaliação
# ---------------------------------------------------------------------------

async def _evaluate_member(
    bot: Any,
    guild: discord.Guild,
    member: discord.Member,
    cfg: dict[str, Any],
) -> _ValidationResult:
    target_srv_id     = _snowflake(cfg.get("target_server_id"))
    required_tag_text = _normalize_tag(cfg.get("required_tag_text", ""))
    debug_mode        = bool(cfg.get("debug_mode", True))

    if not target_srv_id:
        return _ValidationResult(
            approved=False,
            gate="config_invalida",
            reason="Sistema não configurado corretamente (target_server_id ausente).",
            source="config",
        )

    guild_id = guild.id
    user_id  = member.id

    cached = _clan_cache.get((guild_id, user_id))

    if cached is None:
        identity_guild_id, identity_enabled, tag_text, badge = _extract_primary_guild(member)

        if debug_mode:
            log.info(
                "[Evaluate] member=%s(%s) primary_guild=%s enabled=%s tag=%r badge=%r target=%s",
                getattr(member, "display_name", member.name), member.id,
                identity_guild_id, identity_enabled, tag_text, badge, target_srv_id,
            )

        if identity_guild_id is None and not tag_text:
            _, user = await _best_member_or_user(bot, guild, user_id)
            if user is not None:
                u_gid, u_enabled, u_tag, u_badge = _extract_primary_guild(user)
                if debug_mode:
                    log.info(
                        "[Evaluate] fallback user=%s(%s) primary_guild=%s enabled=%s tag=%r badge=%r",
                        getattr(user, "global_name", None) or getattr(user, "name", "unknown"),
                        user.id, u_gid, u_enabled, u_tag, u_badge,
                    )
                if u_gid is not None or u_tag or u_badge or u_enabled:
                    identity_guild_id = u_gid
                    identity_enabled  = u_enabled
                    tag_text          = u_tag
                    badge             = u_badge

        if identity_guild_id is not None or tag_text or badge:
            _clan_cache[(guild_id, user_id)] = {
                "identity_guild_id": identity_guild_id,
                "tag":               tag_text,
                "identity_enabled":  identity_enabled,
                "raw":               {},
            }
            cached = _clan_cache[(guild_id, user_id)]
    else:
        identity_guild_id = cached.get("identity_guild_id")
        identity_enabled  = cached.get("identity_enabled", False)
        tag_text          = cached.get("tag", "")
        badge             = ""

        if debug_mode:
            log.info(
                "[Evaluate] via cache | member=%s(%s) identity_guild_id=%s enabled=%s tag=%r target=%s",
                getattr(member, "display_name", member.name), member.id,
                identity_guild_id, identity_enabled, tag_text, target_srv_id,
            )

    if cached is not None and not cached:
        log.info(
            "[Validate] Porta 2 FECHADA (clan ausente confirmado) | guild=%s | user=%s",
            guild_id, user_id,
        )
        if required_tag_text and required_tag_text in _visible_text(member):
            return _ValidationResult(
                approved=True,
                gate="text_fallback",
                reason="Validação por texto configurado (fallback).",
                source="text_fallback",
                clan_tag=tag_text,
                clan_identity_id=identity_guild_id,
            )
        return _ValidationResult(
            approved=False,
            gate="clan_ausente",
            reason="Membro não possui clan tag ativa no perfil do Discord.",
            source="cache",
            clan_tag=tag_text,
            clan_identity_id=identity_guild_id,
        )

    if identity_guild_id is None and not tag_text:
        if required_tag_text and required_tag_text in _visible_text(member):
            return _ValidationResult(
                approved=True,
                gate="text_fallback",
                reason="Validação por texto configurado (fallback sem primary_guild).",
                source="text_fallback",
                clan_tag=tag_text,
                clan_identity_id=identity_guild_id,
            )
        log.warning(
            "[Validate] Porta 2 FECHADA (sem dados de clan) | guild=%s | user=%s"
            " | cache=MISS | member.clan=None"
            " | causa provável: membro não gerou GUILD_MEMBER_UPDATE desde o boot",
            guild_id, user_id,
        )
        return _ValidationResult(
            approved=False,
            gate="sem_dados_clan",
            reason=(
                "Não foi possível ler os dados de clan tag. "
                "O cache ainda não possui entrada para este membro."
            ),
            source="missing_primary_guild",
            clan_tag=tag_text,
            clan_identity_id=identity_guild_id,
        )

    if not identity_enabled:
        log.info(
            "[Validate] Porta 3 FECHADA (tag não visível) | guild=%s | user=%s | tag=%s",
            guild_id, user_id, tag_text,
        )
        return _ValidationResult(
            approved=False,
            gate="tag_oculta",
            reason=(
                f"A clan tag '{tag_text}' existe mas a visibilidade pública "
                "está desativada no perfil do usuário."
            ),
            source="primary_guild",
            clan_tag=tag_text,
            clan_identity_id=identity_guild_id,
        )

    if identity_guild_id == target_srv_id:
        log.info(
            "[Validate] APROVADO via primary_guild | guild=%s | user=%s | tag=%s | identity=%s",
            guild_id, user_id, tag_text, identity_guild_id,
        )
        return _ValidationResult(
            approved=True,
            gate="aprovado",
            reason=(
                f"Clan tag '{tag_text}' validada com sucesso. "
                f"identity_guild_id={identity_guild_id} == target={target_srv_id}."
            ),
            source="primary_guild",
            clan_tag=tag_text,
            clan_identity_id=identity_guild_id,
        )

    if required_tag_text and required_tag_text in _visible_text(member):
        log.info(
            "[Validate] APROVADO via text_fallback | guild=%s | user=%s | tag=%s",
            guild_id, user_id, tag_text,
        )
        return _ValidationResult(
            approved=True,
            gate="text_fallback",
            reason="Validacao por texto local (fallback) correspondente ao valor configurado.",
            source="text_fallback",
            clan_tag=tag_text,
            clan_identity_id=identity_guild_id,
        )

    log.info(
        "[Validate] Porta 4 FECHADA (clan incorreto) | guild=%s | user=%s"
        " | clan_identity_id=%s | target=%s | tag=%s",
        guild_id, user_id, identity_guild_id, target_srv_id, tag_text,
    )
    return _ValidationResult(
        approved=False,
        gate="clan_incorreto",
        reason=(
            f"Clan tag '{tag_text}' pertence ao servidor {identity_guild_id}, "
            f"mas o alvo configurado é {target_srv_id}."
        ),
        source="primary_guild",
        clan_tag=tag_text,
        clan_identity_id=identity_guild_id,
    )


# ---------------------------------------------------------------------------
# Mensagens de retorno ao usuário
# ---------------------------------------------------------------------------

def _user_message_approved_new(role: discord.Role | None, member: discord.Member) -> str:
    """Mensagem quando o cargo é atribuído com sucesso agora."""
    if role:
        return (
            f"{member.mention} você está usando a tag do servidor. "
            f"O cargo {role.mention} foi adicionado ao seu perfil."
        )
    return f"{member.mention} você está usando a tag do servidor. Verificação concluída."


def _user_message_already_has_role(role: discord.Role | None, member: discord.Member) -> str:
    """Mensagem quando o membro já tinha o cargo antes de clicar."""
    if role:
        return (
            f"{member.mention} você já tem o cargo {role.mention} adicionado ao seu perfil."
        )
    return f"{member.mention} você já passou pela verificação anteriormente."


def _user_message_denied(result: _ValidationResult, target_server_id: int) -> str:
    gate = result.gate

    if gate == "sistema_inativo":
        return (
            "O sistema de verificação está temporariamente desativado.\n\n"
            "Tente novamente mais tarde ou contacte a staff."
        )

    if gate in ("sem_dados_clan", "config_invalida"):
        return (
            "Não foi possível ler sua  tag neste Servidor.\n\n"
            "Para resolver: altere qualquer informação do seu perfil no Discord "
            "(por exemplo, mude seu status personalizado e volte ao normal) "
            "para forçar uma atualização dos dados e clique em Verificar Tag novamente.\n\n"
            "Se o problema persistir, confirme que sua clan tag está ativa em "
        )

    if gate == "clan_ausente":
        return (
            "Não foi encontrada nenhuma clan tag ativa no seu perfil.\n\n"
            "Para corrigir: acesse Perfil do Discord > Tag do servidor, "
            f"selecione o servidor correto (ID: {target_server_id}) "
            "e certifique-se de que a exibição da tag está ativada. "
            "Depois clique em Verificar Tag novamente."
        )

    if gate == "tag_oculta":
        return (
            f"A clan tag '{result.clan_tag}' foi encontrada, "
            "mas a visibilidade pública está desativada.\n\n"
            "Para corrigir: acesse Perfil do Discord > Tag do servidor "
            "e ative a opção de exibição pública da tag. "
            "Depois clique em Verificar Tag novamente."
        )

    if gate == "clan_incorreto":
        return (
            f"Você está representando a clan tag '{result.clan_tag}' "
            f"(servidor {result.clan_identity_id}), "
            f"mas este servidor exige a tag do servidor {target_server_id}.\n\n"
            "Para corrigir: acesse Perfil do Discord > Tag do servidor, "
            "selecione o servidor correto e clique em Verificar Tag novamente."
        )

    return (
        "Verificação não concluída. "
        "Confirme que sua clan tag está ativa e visível no perfil do Discord e tente novamente."
    )


# ---------------------------------------------------------------------------
# Helpers de log melhorados
# ---------------------------------------------------------------------------

def _build_log_embed_verificacao(
    member: discord.Member,
    result: _ValidationResult,
    target_server_id: int,
    role: discord.Role | None,
    ja_tinha_cargo: bool = False,
) -> discord.Embed:
    """Embed de log para verificação manual (clique no botão)."""
    if result.approved:
        if ja_tinha_cargo:
            color = 0x3498DB   # azul — já tinha, nenhuma ação necessária
            status_str = "Verificado"
            titulo = "Verificação — Cargo Já Existente"
        else:
            color = 0x2ECC71   # verde — aprovado e cargo adicionado
            status_str = "Aprovado"
            titulo = "Verificação — Cargo Adicionado"
    else:
        color = 0xE74C3C       # vermelho — recusado
        status_str = "Recusado"
        titulo = "Verificação — Acesso Negado"

    lines = [
        f" **Membro:** {member.mention} (`{member.id}`)",
        f" **Clan tag exibida:** `{result.clan_tag or 'nenhuma'}`",
        f" **Servidor representado:** `{result.clan_identity_id or 'nenhum'}`",
        f" **Servidor alvo:** `{target_server_id}`",
        f" **Resultado:** {status_str}",
        f" **Porta lógica:** `{result.gate}`",
        f" **Fonte dos dados:** `{result.source}`",
        f" **Detalhe:** {result.reason}",
    ]

    if result.approved and role:
        if ja_tinha_cargo:
            lines.append(f"🎖️ **Cargo:** {role.mention} *(já possuía)*")
        else:
            lines.append(f"🎖️ **Cargo atribuído:** {role.mention}")
    elif not result.approved and role:
        lines.append(f"🎖️ **Cargo:** {role.mention} *(não atribuído)*")

    embed = discord.Embed(
        title=titulo,
        description="\n".join(lines),
        color=color,
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(text="TagCheck • Verificação manual")
    return embed


def _build_log_embed_auto_remocao(
    member: discord.Member,
    result: _ValidationResult,
    role: discord.Role,
) -> discord.Embed:
    """Embed de log para remoção automática pelo reconcile."""
    lines = [
        f"👤 **Membro:** {member.mention} (`{member.id}`)",
        f"🏷️ **Clan tag:** `{result.clan_tag or 'nenhuma'}`",
        f"🏠 **Servidor representado:** `{result.clan_identity_id or 'nenhum'}`",
        f"🎖️ **Cargo removido:** {role.mention}",
        f"🔑 **Porta lógica:** `{result.gate}`",
        f"📡 **Fonte dos dados:** `{result.source}`",
        f"📝 **Motivo:** {result.reason}",
    ]

    embed = discord.Embed(
        title="Monitoramento — Cargo Removido Automaticamente",
        description="\n".join(lines),
        color=0xE67E22,   # laranja — remoção automática
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(text="TagCheck • Monitoramento automático (3 min)")
    return embed


def _build_log_embed_auto_mantido(
    member: discord.Member,
    result: _ValidationResult,
    role: discord.Role,
) -> discord.Embed:
    """Embed de log (opcional/debug) para quando o reconcile confirma que o cargo está correto."""
    lines = [
        f"👤 **Membro:** {member.mention} (`{member.id}`)",
        f"🏷️ **Clan tag:** `{result.clan_tag or 'nenhuma'}`",
        f"🏠 **Servidor representado:** `{result.clan_identity_id or 'nenhum'}`",
        f"🎖️ **Cargo mantido:** {role.mention}",
        f"🔑 **Porta lógica:** `{result.gate}`",
        f"📝 **Detalhe:** {result.reason}",
    ]

    embed = discord.Embed(
        title="Monitoramento — Cargo Confirmado",
        description="\n".join(lines),
        color=0x2ECC71,
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(text="TagCheck • Monitoramento automático (3 min)")
    return embed


async def _send_log_embed(
    guild: discord.Guild,
    log_channel_id: int | None,
    embed: discord.Embed,
) -> None:
    """Envia qualquer embed de log no canal configurado."""
    if not log_channel_id:
        return
    channel = guild.get_channel(log_channel_id)
    if not channel or not isinstance(channel, discord.TextChannel):
        log.warning("[Log] Canal de logs invalido | channel_id=%s", log_channel_id)
        return
    try:
        await channel.send(embed=embed)
    except discord.HTTPException as exc:
        log.error("[Log] Falha ao enviar embed | channel=%s | erro=%s", log_channel_id, exc)


# Mantido por retrocompatibilidade interna
async def _send_log(
    guild: discord.Guild,
    log_channel_id: int | None,
    member: discord.Member,
    result: _ValidationResult,
    target_server_id: int,
    role: discord.Role | None,
    ja_tinha_cargo: bool = False,
) -> None:
    embed = _build_log_embed_verificacao(member, result, target_server_id, role, ja_tinha_cargo)
    await _send_log_embed(guild, log_channel_id, embed)


# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Verificação de Tag",
    "description": "Atribui cargos automaticamente a utilizadores que usam a tag do servidor no status.",
}

SECTION     = "config_help_tagcheck"
TITLE       = "Verificação de Tag"
DESCRIPTION = "Atribui cargos automaticamente a utilizadores que usam a tag do servidor no status."

DEFAULTS: dict[str, Any] = {
    "enabled":              False,
    "role_id":              None,
    "log_channel_id":       None,
    "panel_channel_id":     None,
    "target_server_id":     None,
    "embed_title":          "",
    "embed_description":    "",
    "embed_image":          "",
    "embed_thumbnail":      "",
    "required_tag_text":    "",
    "scan_interval_minutes": 3,   # intervalo do reconcile (3 minutos)
    "debug_mode":           True,
}

# ---------------------------------------------------------------------------
# Sessões de fluxo via chat
# ---------------------------------------------------------------------------

class _FlowSession:
    __slots__ = (
        "guild_id", "user_id", "flow", "step",
        "origin_channel_id", "config_view", "prompt_msg_id",
    )

    def __init__(
        self,
        guild_id: int,
        user_id: int,
        flow: str,
        origin_channel_id: int,
        config_view: "ConfigView",
    ) -> None:
        self.guild_id          = guild_id
        self.user_id           = user_id
        self.flow              = flow
        self.step              = 0
        self.origin_channel_id = origin_channel_id
        self.config_view       = config_view
        self.prompt_msg_id: int | None = None


_flow_sessions: dict[tuple[int, int], _FlowSession] = {}


def _get_flow(guild_id: int, user_id: int) -> _FlowSession | None:
    return _flow_sessions.get((guild_id, user_id))


def _set_flow(session: _FlowSession) -> None:
    _flow_sessions[(session.guild_id, session.user_id)] = session


def _clear_flow(guild_id: int, user_id: int) -> None:
    _flow_sessions.pop((guild_id, user_id), None)


# ---------------------------------------------------------------------------
# Helpers de configuração e embed
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = copy.deepcopy(value) if isinstance(value, (dict, list)) else value
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


def _status_label(val: bool) -> str:
    return "<a:38899greenloading:1513667812088873073>" if val else "<a:31830redloading:1513667612230418494>"


def _build_info_embed(cfg: dict, guild: discord.Guild) -> discord.Embed:
    enabled   = cfg.get("enabled", False)
    color     = 0x2ECC71 if enabled else 0xE74C3C
    log_ch    = cfg.get("log_channel_id")
    panel_ch  = cfg.get("panel_channel_id")
    target_srv = cfg.get("target_server_id")
    role_id   = cfg.get("role_id")
    interval  = cfg.get("scan_interval_minutes", 3)

    embed = discord.Embed(title="Informações", color=color)
    embed.add_field(name="Status",               value=f" {_status_label(enabled)}",               inline=False)
    embed.add_field(name="Canal Logs",            value=f"<#{log_ch}>"   if log_ch    else "<a:81101loading:1513668187659567294>", inline=True)
    embed.add_field(name="Canal Painel",          value=f"<#{panel_ch}>" if panel_ch  else "<a:81101loading:1513668187659567294>", inline=True)
    embed.add_field(name="\u200b",                value="\u200b",                                     inline=True)
    embed.add_field(name="Servidor Alvo",         value=str(target_srv)  if target_srv else "<a:81101loading:1513668187659567294>", inline=True)
    embed.add_field(name="Cargo",                 value=f"<@&{role_id}>" if role_id   else "<a:81101loading:1513668187659567294>", inline=True)
    embed.add_field(name="Verificação Automática", value=f"A cada {interval} min",                   inline=True)
    embed.add_field(
        name="<:info:1513674628629794889> Observação",
        value=(
            "O Servidor Alvo é o ID do servidor onde a clan tag foi criada. "
            "Os membros precisam estar representando esse servidor como clan tag no perfil "
            "com a visibilidade pública ativada.\n\n"
            "O bot monitora automaticamente todos os membros com o cargo e remove "
            "quem não estiver mais com a tag ativa."
        ),
        inline=False,
    )
    return embed


def _build_preview_embed(cfg: dict) -> discord.Embed:
    title       = cfg.get("embed_title", "")       or "Verificação de Tag"
    description = cfg.get("embed_description", "") or "*Sem descrição definida*"
    image       = cfg.get("embed_image", "")
    thumbnail   = cfg.get("embed_thumbnail", "")

    embed = discord.Embed(title=title, description=description, color=0x2B2D31)
    if image:
        embed.set_image(url=image)
    if thumbnail:
        embed.set_thumbnail(url=thumbnail)
    embed.set_footer(text="Preview do painel público")
    return embed


async def _refresh_config_panel(guild: discord.Guild, bot: Any, v: "ConfigView") -> None:
    if not (v._channel_id and v._message_id):
        return
    try:
        ch = guild.get_channel(v._channel_id)
        if not ch:
            return
        msg        = await ch.fetch_message(v._message_id)
        cfg        = _cfg(bot, guild.id)
        info_embed = _build_info_embed(cfg, guild)
        new_view   = ConfigView(bot, v.owner_id, guild_id=guild.id)
        new_view._channel_id = v._channel_id
        new_view._message_id = v._message_id
        await msg.edit(embed=info_embed, view=new_view)
    except (discord.NotFound, discord.HTTPException):
        pass


# ---------------------------------------------------------------------------
# build_panel — entry point externo
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg   = _cfg(bot, guild.id)
    embed = _build_info_embed(cfg, guild)
    view  = ConfigView(bot, owner_id or 0, guild_id=guild.id)
    return embed, view


# ---------------------------------------------------------------------------
# ConfigView principal
# ---------------------------------------------------------------------------

class ConfigView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, *, guild_id: int | None = None) -> None:
        super().__init__(timeout=300)
        self.bot         = bot
        self.owner_id    = owner_id
        self.guild_id    = guild_id
        self._channel_id: int | None = None
        self._message_id: int | None = None

        cfg     = _cfg(bot, guild_id) if guild_id else copy.deepcopy(DEFAULTS)
        enabled = cfg.get("enabled", False)

        self.add_item(_BackButton())
        self.add_item(_ToggleButton(enabled))
        self.add_item(_DefinirCanaisButton())
        self.add_item(_DefinirCargosButton())
        self.add_item(_ServidorAlvoButton())

        self.add_item(_ConfigurarEmbedButton())
        self.add_item(_ResetarTudoButton())

    def _check(self, interaction: discord.Interaction) -> bool:
        return _perm_check(interaction, self.owner_id)

    def _store(self, interaction: discord.Interaction) -> None:
        if interaction.message:
            self._channel_id = interaction.message.channel.id
            self._message_id = interaction.message.id


# ---------------------------------------------------------------------------
# Botões Row 0
# ---------------------------------------------------------------------------

class _BackButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        if hasattr(v.bot, "open_main_menu"):
            await v.bot.open_main_menu(interaction)
        else:
            await interaction.response.send_message("Menu principal indisponivel.", ephemeral=True)


class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        cfg            = _cfg(v.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(v.bot)
        log.info("[Toggle] guild=%s | enabled=%s | por=%s", interaction.guild_id, cfg["enabled"], interaction.user)

        new_view             = ConfigView(v.bot, v.owner_id, guild_id=interaction.guild_id)
        new_view._channel_id = v._channel_id
        new_view._message_id = v._message_id
        await interaction.response.edit_message(embed=_build_info_embed(cfg, interaction.guild), view=new_view)


class _DefinirCanaisButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Definir Canais", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        session = _FlowSession(
            guild_id=interaction.guild_id,
            user_id=interaction.user.id,
            flow="canais",
            origin_channel_id=interaction.message.channel.id,
            config_view=v,
        )
        _set_flow(session)
        embed = discord.Embed(
            title="Definir Canais — Passo 1 de 2",
            description=(
                "Mencione (`#`) o **canal de logs** para registros de verificação.\n\n"
                "*Ex: `#logs-verificacao`*\n\n"
                "Digite `cancelar` para sair."
            ),
            color=0x5865F2,
        )
        prompt = await interaction.channel.send(embed=embed)
        session.prompt_msg_id = prompt.id
        await interaction.response.defer()


class _ServidorAlvoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Servidor Alvo", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        session = _FlowSession(
            guild_id=interaction.guild_id,
            user_id=interaction.user.id,
            flow="servidor",
            origin_channel_id=interaction.message.channel.id,
            config_view=v,
        )
        _set_flow(session)
        embed = discord.Embed(
            title="Servidor Alvo",
            description=(
                "Envie o **ID do servidor** onde a tag foi criada.\n\n"
                "Os membros precisam estar usando a tag deste servidor com visibilidade pública ativa.\n\n"
                "*Ex: `123456789012345678`*\n\n"
                "Digite `cancelar` para sair."
            ),
            color=0x5865F2,
        )
        prompt = await interaction.channel.send(embed=embed)
        session.prompt_msg_id = prompt.id
        await interaction.response.defer()


class _DefinirCargosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Definir Cargos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        session = _FlowSession(
            guild_id=interaction.guild_id,
            user_id=interaction.user.id,
            flow="cargos",
            origin_channel_id=interaction.message.channel.id,
            config_view=v,
        )
        _set_flow(session)
        embed = discord.Embed(
            title="Definir Cargos",
            description=(
                "Mencione o **cargo** que será entregue aos membros verificados.\n\n"
                "*Ex: `@Verificado` ou envie o ID do cargo*\n\n"
                "Digite `cancelar` para sair."
            ),
            color=0x5865F2,
        )
        prompt = await interaction.channel.send(embed=embed)
        session.prompt_msg_id = prompt.id
        await interaction.response.defer()


# ---------------------------------------------------------------------------
# Botões Row 1
# ---------------------------------------------------------------------------

class _ConfigurarEmbedButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Embed", style=discord.ButtonStyle.primary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        cfg        = _cfg(v.bot, interaction.guild_id)
        embed_view = EmbedConfigView(v.bot, v.owner_id, guild_id=interaction.guild_id)
        embed_view._channel_id = v._channel_id
        embed_view._message_id = v._message_id
        await interaction.response.edit_message(embed=_build_preview_embed(cfg), view=embed_view)


class _ResetarTudoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        cfg = _cfg(v.bot, interaction.guild_id)
        cfg.update({
            k: copy.deepcopy(val) if isinstance(val, (dict, list)) else val
            for k, val in DEFAULTS.items()
        })
        _save(v.bot)
        log.info("[Reset] guild=%s | config resetada por %s", interaction.guild_id, interaction.user)

        new_view             = ConfigView(v.bot, v.owner_id, guild_id=interaction.guild_id)
        new_view._channel_id = v._channel_id
        new_view._message_id = v._message_id
        await interaction.response.edit_message(embed=_build_info_embed(cfg, interaction.guild), view=new_view)


# ---------------------------------------------------------------------------
# EmbedConfigView — sub-menu
# ---------------------------------------------------------------------------

class EmbedConfigView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, *, guild_id: int | None = None) -> None:
        super().__init__(timeout=300)
        self.bot         = bot
        self.owner_id    = owner_id
        self.guild_id    = guild_id
        self._channel_id: int | None = None
        self._message_id: int | None = None

        self.add_item(_EmbedTituloButton())
        self.add_item(_EmbedDescricaoButton())
        self.add_item(_EmbedImagemButton())
        self.add_item(_EmbedThumbnailButton())
        self.add_item(_EmbedEnviarButton())
        self.add_item(_EmbedVoltarButton())

    def _check(self, interaction: discord.Interaction) -> bool:
        return _perm_check(interaction, self.owner_id)

    def _store(self, interaction: discord.Interaction) -> None:
        if interaction.message:
            self._channel_id = interaction.message.channel.id
            self._message_id = interaction.message.id

    async def _refresh_preview(self, interaction: discord.Interaction) -> None:
        cfg      = _cfg(self.bot, interaction.guild_id)
        new_view = EmbedConfigView(self.bot, self.owner_id, guild_id=self.guild_id)
        new_view._channel_id = self._channel_id
        new_view._message_id = self._message_id
        if not interaction.response.is_done():
            await interaction.response.defer()
        if self._channel_id and self._message_id:
            try:
                ch  = interaction.guild.get_channel(self._channel_id)
                msg = await ch.fetch_message(self._message_id)
                await msg.edit(embed=_build_preview_embed(cfg), view=new_view)
            except (discord.NotFound, discord.HTTPException):
                pass


class _EmbedTituloButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Definir Título", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: EmbedConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        await interaction.response.send_modal(_EmbedTituloModal(v))


class _EmbedDescricaoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Definir Descrição", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: EmbedConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        await interaction.response.send_modal(_EmbedDescricaoModal(v))


class _EmbedImagemButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Definir Imagem", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: EmbedConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        await interaction.response.send_modal(_EmbedImagemModal(v))


class _EmbedThumbnailButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Imagem de Canto", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: EmbedConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        await interaction.response.send_modal(_EmbedThumbnailModal(v))


class _EmbedEnviarButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Enviar", style=discord.ButtonStyle.success, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: EmbedConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        cfg      = _cfg(v.bot, interaction.guild_id)
        panel_ch = cfg.get("panel_channel_id")
        if not panel_ch:
            await interaction.response.send_message(
                "Defina o Canal do Painel primeiro (Definir Canais).", ephemeral=True
            )
            return
        ch = interaction.guild.get_channel(panel_ch)
        if not ch or not isinstance(ch, discord.TextChannel):
            await interaction.response.send_message(
                "Canal do painel inválido ou inacessível.", ephemeral=True
            )
            return

        await ch.send(embed=_build_preview_embed(cfg), view=VerifyTagPanelView(v.bot))

        config_view             = ConfigView(v.bot, v.owner_id, guild_id=interaction.guild_id)
        config_view._channel_id = v._channel_id
        config_view._message_id = v._message_id
        await interaction.response.edit_message(
            embed=_build_info_embed(cfg, interaction.guild), view=config_view
        )
        await interaction.followup.send(f"Painel publicado em {ch.mention}.", ephemeral=True)


class _EmbedVoltarButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: EmbedConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        cfg      = _cfg(v.bot, interaction.guild_id)
        new_view = ConfigView(v.bot, v.owner_id, guild_id=interaction.guild_id)
        new_view._channel_id = v._channel_id
        new_view._message_id = v._message_id
        await interaction.response.edit_message(embed=_build_info_embed(cfg, interaction.guild), view=new_view)


# ---------------------------------------------------------------------------
# Modais
# ---------------------------------------------------------------------------

class _EmbedTituloModal(discord.ui.Modal, title="Título do Embed"):
    titulo = discord.ui.TextInput(
        label="Título (deixe vazio para remover)",
        style=discord.TextStyle.short,
        placeholder="Ex: Verificação de Tag",
        required=False,
        max_length=256,
    )

    def __init__(self, view: EmbedConfigView) -> None:
        super().__init__()
        self._view = view
        current = _cfg(view.bot, view.guild_id).get("embed_title", "")
        if current:
            self.titulo.default = current

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self._view.bot, interaction.guild_id)
        cfg["embed_title"] = self.titulo.value.strip()
        _save(self._view.bot)
        await self._view._refresh_preview(interaction)


class _EmbedDescricaoModal(discord.ui.Modal, title="Descrição do Embed"):
    descricao = discord.ui.TextInput(
        label="Descrição",
        style=discord.TextStyle.paragraph,
        placeholder="Ex: Clique abaixo para verificar sua tag.",
        required=True,
        max_length=4000,
    )

    def __init__(self, view: EmbedConfigView) -> None:
        super().__init__()
        self._view = view
        current = _cfg(view.bot, view.guild_id).get("embed_description", "")
        if current:
            self.descricao.default = current

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self._view.bot, interaction.guild_id)
        cfg["embed_description"] = self.descricao.value.strip()
        _save(self._view.bot)
        await self._view._refresh_preview(interaction)


class _EmbedImagemModal(discord.ui.Modal, title="Imagem do Embed"):
    url = discord.ui.TextInput(
        label="URL da imagem (vazio para remover)",
        style=discord.TextStyle.short,
        placeholder="https://exemplo.com/imagem.png",
        required=False,
        max_length=500,
    )

    def __init__(self, view: EmbedConfigView) -> None:
        super().__init__()
        self._view = view
        current = _cfg(view.bot, view.guild_id).get("embed_image", "")
        if current:
            self.url.default = current

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self._view.bot, interaction.guild_id)
        cfg["embed_image"] = self.url.value.strip()
        _save(self._view.bot)
        await self._view._refresh_preview(interaction)


class _EmbedThumbnailModal(discord.ui.Modal, title="Imagem de Canto"):
    url = discord.ui.TextInput(
        label="URL da imagem de canto (vazio=remover)",
        style=discord.TextStyle.short,
        placeholder="https://exemplo.com/thumbnail.png",
        required=False,
        max_length=500,
    )

    def __init__(self, view: EmbedConfigView) -> None:
        super().__init__()
        self._view = view
        current = _cfg(view.bot, view.guild_id).get("embed_thumbnail", "")
        if current:
            self.url.default = current

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self._view.bot, interaction.guild_id)
        cfg["embed_thumbnail"] = self.url.value.strip()
        _save(self._view.bot)
        await self._view._refresh_preview(interaction)


# ---------------------------------------------------------------------------
# Painel público de verificação de tag
# ---------------------------------------------------------------------------

class VerifyTagPanelView(discord.ui.View):
    def __init__(self, bot: Any) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.add_item(_VerifyTagButton())


class _VerifyTagButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Verificar Tag",
            style=discord.ButtonStyle.primary,
            custom_id="tagcheck_verify_btn",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        bot = self.view.bot
        cfg = _cfg(bot, interaction.guild_id)

        if not cfg.get("enabled", False):
            await interaction.response.send_message(
                "O sistema de verificação está temporariamente desativado.\n"
                "Tente novamente mais tarde ou contacte a staff.",
                ephemeral=True,
            )
            log.info(
                "[Button] Bloqueado (sistema inativo) | guild=%s | user=%s",
                interaction.guild_id, interaction.user,
            )
            return

        target_srv_id = cfg.get("target_server_id")
        if not target_srv_id:
            await interaction.response.send_message(
                "O Servidor Alvo ainda não foi configurado. Contacte a staff.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        member = interaction.guild.get_member(interaction.user.id)
        if member is None:
            try:
                member = await interaction.guild.fetch_member(interaction.user.id)
            except discord.HTTPException:
                member = interaction.user  # type: ignore[assignment]

        role_id = cfg.get("role_id")
        role    = interaction.guild.get_role(role_id) if role_id else None

        # Verifica se o membro JÁ possui o cargo antes da avaliação
        ja_tinha_cargo = (
            role is not None
            and isinstance(member, discord.Member)
            and role in member.roles
        )

        # Avaliacao completa
        result = await _evaluate_member(bot, interaction.guild, member, cfg)

        # ------------------------------------------------------------------
        # Rota de Sucesso
        # ------------------------------------------------------------------
        if result.approved:
            color = 0x2ECC71

            if ja_tinha_cargo:
                # Membro já tem o cargo — apenas informa, não faz nada
                log.info(
                    "[Button] Ja verificado (cargo existente) | user=%s | role=%s",
                    member, role.name if role else "N/A",
                )
                await interaction.followup.send(
                    embed=discord.Embed(
                        title="Já Verificado",
                        description=_user_message_already_has_role(role, member),
                        color=0x3498DB,
                    ),
                    ephemeral=True,
                )
            else:
                # Membro aprovado, atribui o cargo agora
                if role:
                    try:
                        await member.add_roles(role, reason="TagCheck: clan tag validada.")
                        log.info(
                            "[Button] Cargo atribuido | user=%s | role=%s (%s)",
                            member, role.name, role.id,
                        )
                    except discord.HTTPException as exc:
                        log.error(
                            "[Button] Falha ao atribuir cargo | user=%s | role=%s | erro=%s",
                            member, role_id, exc,
                        )
                        role  = None
                        color = 0xF1C40F

                await interaction.followup.send(
                    embed=discord.Embed(
                        title="Verificação Concluída",
                        description=_user_message_approved_new(role, member),
                        color=color,
                    ),
                    ephemeral=True,
                )

        # ------------------------------------------------------------------
        # Rota de Recusa
        # ------------------------------------------------------------------
        else:
            if role and isinstance(member, discord.Member) and role in member.roles:
                try:
                    await member.remove_roles(role, reason=f"TagCheck: recusa na porta '{result.gate}'.")
                    log.info(
                        "[Button] Cargo removido (recusa) | user=%s | role=%s | porta=%s",
                        member, role.name, result.gate,
                    )
                except discord.HTTPException as exc:
                    log.error(
                        "[Button] Falha ao remover cargo | user=%s | role=%s | erro=%s",
                        member, role_id, exc,
                    )

            await interaction.followup.send(
                embed=discord.Embed(
                    title="Verificação Não Concluída",
                    description=_user_message_denied(result, target_srv_id),
                    color=0xE74C3C,
                ),
                ephemeral=True,
            )

        # Log da staff (todas as rotas)
        await _send_log(
            guild=interaction.guild,
            log_channel_id=cfg.get("log_channel_id"),
            member=member,
            result=result,
            target_server_id=target_srv_id,
            role=role,
            ja_tinha_cargo=ja_tinha_cargo,
        )


# ---------------------------------------------------------------------------
# Hook on_message — fluxos de configuração via chat
# ---------------------------------------------------------------------------

async def handle_flow_message(message: discord.Message, bot: Any) -> bool:
    if not message.guild or message.author.bot:
        return False

    session = _get_flow(message.guild.id, message.author.id)
    if not session:
        return False
    if message.channel.id != session.origin_channel_id:
        return False

    content = message.content.strip()

    if content.lower() == "cancelar":
        _clear_flow(message.guild.id, message.author.id)
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        if session.prompt_msg_id:
            try:
                await (await message.channel.fetch_message(session.prompt_msg_id)).delete()
            except discord.HTTPException:
                pass
        await message.channel.send(f"{message.author.mention} Operação cancelada.", delete_after=5)
        return True

    try:
        await message.delete()
    except discord.HTTPException:
        pass

    cfg   = _cfg(bot, message.guild.id)
    v     = session.config_view
    error = ""

    if session.flow == "canais":
        if session.step == 0:
            ch = message.channel_mentions[0] if message.channel_mentions else (
                message.guild.get_channel(int(content)) if content.isdigit() else None
            )
            if ch and isinstance(ch, discord.TextChannel):
                cfg["log_channel_id"] = ch.id
                _save(bot)
                log.info("[Flow:canais] guild=%s | log_channel=%s", message.guild.id, ch.id)
                session.step = 1
                if session.prompt_msg_id:
                    try:
                        old = await message.channel.fetch_message(session.prompt_msg_id)
                        await old.edit(embed=discord.Embed(
                            title="Definir Canais — Passo 2 de 2",
                            description=(
                                f"Canal de logs: {ch.mention} confirmado.\n\n"
                                "Agora mencione o **canal do painel** onde o embed será publicado.\n\n"
                                "*Ex: `#verificacao`*\n\n"
                                "Digite `cancelar` para sair."
                            ),
                            color=0x5865F2,
                        ))
                    except discord.HTTPException:
                        pass
            else:
                error = "Canal invalido. Mencione um canal de texto ou envie o ID."

        elif session.step == 1:
            ch = message.channel_mentions[0] if message.channel_mentions else (
                message.guild.get_channel(int(content)) if content.isdigit() else None
            )
            if ch and isinstance(ch, discord.TextChannel):
                cfg["panel_channel_id"] = ch.id
                _save(bot)
                log.info("[Flow:canais] guild=%s | panel_channel=%s", message.guild.id, ch.id)
                _clear_flow(message.guild.id, message.author.id)
                if session.prompt_msg_id:
                    try:
                        await (await message.channel.fetch_message(session.prompt_msg_id)).delete()
                    except discord.HTTPException:
                        pass
                await message.channel.send(f"{message.author.mention} Canais configurados.", delete_after=5)
                await _refresh_config_panel(message.guild, bot, v)
            else:
                error = "Canal invalido. Mencione um canal de texto ou envie o ID."

    elif session.flow == "servidor":
        if content.isdigit():
            cfg["target_server_id"] = int(content)
            _save(bot)
            log.info("[Flow:servidor] guild=%s | target=%s", message.guild.id, content)
            _clear_flow(message.guild.id, message.author.id)
            if session.prompt_msg_id:
                try:
                    await (await message.channel.fetch_message(session.prompt_msg_id)).delete()
                except discord.HTTPException:
                    pass
            await message.channel.send(
                f"{message.author.mention} Servidor Alvo definido: `{content}`", delete_after=5
            )
            await _refresh_config_panel(message.guild, bot, v)
        else:
            error = "ID inválido. Envie apenas números."

    elif session.flow == "cargos":
        role = message.role_mentions[0] if message.role_mentions else None
        if role is None:
            stripped = content.strip("<@&>")
            if stripped.isdigit():
                role = message.guild.get_role(int(stripped))

        if role:
            cfg["role_id"] = role.id
            _save(bot)
            log.info("[Flow:cargos] guild=%s | role=%s (%s)", message.guild.id, role.name, role.id)
            _clear_flow(message.guild.id, message.author.id)
            if session.prompt_msg_id:
                try:
                    await (await message.channel.fetch_message(session.prompt_msg_id)).delete()
                except discord.HTTPException:
                    pass
            await message.channel.send(
                f"{message.author.mention} Cargo {role.mention} configurado.", delete_after=5
            )
            await _refresh_config_panel(message.guild, bot, v)
        else:
            error = "Cargo inválido. Mencione o cargo ou envie o ID."

    if error:
        await message.channel.send(f"{message.author.mention} {error}", delete_after=5)

    return True


# ---------------------------------------------------------------------------
# Listener / Motor Cog
# ---------------------------------------------------------------------------

class VerificacaoDeTagListener(commands.Cog):
    """
    Motor principal do sistema.

    Responsabilidades:
      - Cache raw de clan tags via on_socket_raw_receive
      - Sincronização imediata em on_member_update / on_presence_update / on_user_update
      - Monitoramento periódico a cada 3 minutos de todos os membros com o cargo
      - Comando de debug para administradores
    """

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self._lock_map: Dict[int, asyncio.Lock] = {}
        self._reconcile_task.start()

    def cog_unload(self) -> None:
        self._reconcile_task.cancel()

    def _lock_for(self, user_id: int) -> asyncio.Lock:
        lock = self._lock_map.get(user_id)
        if lock is None:
            lock = asyncio.Lock()
            self._lock_map[user_id] = lock
        return lock

    async def _sync_member_roles(
        self,
        guild: discord.Guild,
        member: discord.Member,
        cfg: dict[str, Any],
        label: str = "sync",
        send_log_on_keep: bool = False,
    ) -> None:
        """
        Avalia o membro e ajusta o cargo conforme o resultado.

        - Se aprovado e sem cargo: adiciona e loga.
        - Se reprovado e com cargo: remove e loga com embed de auto-remoção.
        - Se aprovado e já tem cargo: nenhuma ação (log opcional via send_log_on_keep).
        - Protegido por lock individual para evitar corridas em atualizações rápidas.
        """
        async with self._lock_for(member.id):
            role_id = _snowflake(cfg.get("role_id"))
            if not role_id:
                return
            role = guild.get_role(role_id)
            if not role:
                return

            result = await _evaluate_member(self.bot, guild, member, cfg)

            log.debug(
                "[%s] user=%s | approved=%s | porta=%s | fonte=%s | motivo=%s",
                label, member, result.approved, result.gate, result.source, result.reason,
            )

            log_ch_id = _snowflake(cfg.get("log_channel_id"))

            try:
                if result.approved and role not in member.roles:
                    # Aprovado mas sem cargo — adiciona
                    await member.add_roles(role, reason=f"TagCheck ({label}): clan tag validada.")
                    log.info("[%s] Cargo adicionado | user=%s | role=%s", label, member, role.name)

                    embed = _build_log_embed_verificacao(
                        member, result,
                        target_server_id=_snowflake(cfg.get("target_server_id")) or 0,
                        role=role,
                        ja_tinha_cargo=False,
                    )
                    await _send_log_embed(guild, log_ch_id, embed)

                elif result.approved and role in member.roles:
                    # Aprovado e já tem cargo — nenhuma ação necessária
                    log.debug(
                        "[%s] Cargo já existe, nenhuma ação | user=%s | role=%s",
                        label, member, role.name,
                    )
                    if send_log_on_keep:
                        embed = _build_log_embed_auto_mantido(member, result, role)
                        await _send_log_embed(guild, log_ch_id, embed)

                elif not result.approved and role in member.roles:
                    # Reprovado mas tinha cargo — remove e loga
                    await member.remove_roles(role, reason=f"TagCheck ({label}): porta '{result.gate}'.")
                    log.info(
                        "[%s] Cargo removido | user=%s | role=%s | porta=%s",
                        label, member, role.name, result.gate,
                    )

                    embed = _build_log_embed_auto_remocao(member, result, role)
                    await _send_log_embed(guild, log_ch_id, embed)

            except discord.Forbidden:
                log.warning(
                    "[%s] Sem permissao para ajustar cargo | user=%s | guild=%s",
                    label, member.id, guild.id,
                )
            except discord.HTTPException:
                log.exception(
                    "[%s] Falha HTTP ao sincronizar | user=%s | guild=%s",
                    label, member.id, guild.id,
                )

    # ------------------------------------------------------------------
    # Reconcile loop — monitora todos os membros com o cargo a cada 3 min
    # ------------------------------------------------------------------

    @tasks.loop(minutes=3)
    async def _reconcile_task(self) -> None:
        """
        A cada 3 minutos, varre todos os membros que possuem o cargo configurado.
        - Se a tag estiver ativa e correta: mantém o cargo (sem log, para não poluir).
        - Se a tag estiver ausente ou incorreta: remove o cargo e envia log detalhado.
        """
        await self.bot.wait_until_ready()

        for guild in list(self.bot.guilds):
            cfg = _cfg(self.bot, guild.id)
            if not cfg.get("enabled", False):
                continue

            role_id = _snowflake(cfg.get("role_id"))
            if not role_id:
                continue

            role = guild.get_role(role_id)
            if not role:
                continue

            members = list(role.members)
            if not members:
                continue

            log.debug(
                "[Reconcile] guild=%s | membros_com_cargo=%s",
                guild.id, len(members),
            )
            for member in members:
                # send_log_on_keep=False para não encher o canal de logs com confirmações
                await self._sync_member_roles(
                    guild, member, cfg,
                    label="reconcile",
                    send_log_on_keep=False,
                )

    @_reconcile_task.before_loop
    async def _before_reconcile(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------
    # Eventos de membro
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if cfg.get("enabled", False):
            await self._sync_member_roles(member.guild, member, cfg, label="on_member_join")

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        cfg = _cfg(self.bot, after.guild.id)
        if cfg.get("enabled", False):
            await self._sync_member_roles(after.guild, after, cfg, label="on_member_update")

    @commands.Cog.listener()
    async def on_presence_update(self, before: discord.Member, after: discord.Member) -> None:
        cfg = _cfg(self.bot, after.guild.id)
        if cfg.get("enabled", False):
            await self._sync_member_roles(after.guild, after, cfg, label="on_presence_update")

    @commands.Cog.listener()
    async def on_user_update(self, before: discord.User, after: discord.User) -> None:
        """
        Detecta alterações de perfil global (nome, avatar, primary_guild).
        Propaga a sincronização para todos os servidores onde o usuário está.
        """
        for guild in self.bot.guilds:
            member = guild.get_member(after.id)
            if member is not None:
                cfg = _cfg(self.bot, guild.id)
                if cfg.get("enabled", False):
                    await self._sync_member_roles(guild, member, cfg, label="on_user_update")

    # ------------------------------------------------------------------
    # Cache raw de clan tags via gateway
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_socket_raw_receive(self, msg: str | bytes) -> None:
        """
        Intercepta eventos raw do gateway para popular o cache de clan tags.
        O discord.py < 2.4 ignora o campo 'clan' ao construir o objeto Member,
        entao lemos diretamente do payload bruto aqui.

        Eventos monitorados:
          GUILD_CREATE        — carga inicial dos membros ao bot conectar
          GUILD_MEMBER_UPDATE — alterações de perfil (clan tag incluída)
          GUILD_MEMBER_ADD    — novo membro entra no servidor
        """
        try:
            if isinstance(msg, bytes):
                return
            data = json.loads(msg)
        except (json.JSONDecodeError, TypeError):
            return

        event = data.get("t")
        if event not in ("GUILD_MEMBER_UPDATE", "GUILD_CREATE", "GUILD_MEMBER_ADD"):
            return

        payload = data.get("d", {})

        if event == "GUILD_CREATE":
            guild_id_raw = payload.get("id")
            if not guild_id_raw:
                return
            try:
                guild_id = int(guild_id_raw)
            except (TypeError, ValueError):
                return
            count = 0
            for member_data in payload.get("members", []):
                if "clan" in member_data:
                    _cache_clan_from_payload(guild_id, member_data)
                    count += 1
            if count:
                log.debug(
                    "[RawSocket] GUILD_CREATE | guild=%s | entradas_clan_cacheadas=%s",
                    guild_id, count,
                )
            return

        if "clan" not in payload:
            return

        guild_id_raw = payload.get("guild_id")
        if not guild_id_raw:
            return
        try:
            guild_id = int(guild_id_raw)
        except (TypeError, ValueError):
            return

        user    = payload.get("user") or {}
        user_id = user.get("id", "?")

        _cache_clan_from_payload(guild_id, payload)
        log.debug(
            "[RawSocket] %s | guild=%s | user=%s | clan=%s",
            event, guild_id, user_id, payload.get("clan"),
        )