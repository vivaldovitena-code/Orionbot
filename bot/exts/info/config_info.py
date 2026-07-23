"""
Módulo de Verificação — Orion Bot
===================================================================
Sistema completo de verificação de membros com dois fluxos:

  • Verificação Normal  -> usuário clica em "Verificar", a ficha é
    enviada diretamente ao canal de fichas (sem perguntas/formulário)
    e um cargo responsável Aceita/Recusa.
  • Verificação por Código -> (se habilitada na config) o painel
    principal passa a oferecer também a opção "Usar Código". O
    usuário informa um código gerado por alguém autorizado e, se
    válido, recebe o cargo automaticamente — sem precisar passar
    pela ficha.

Funcionalidades:
  - Configuração por servidor (persistente em JSON local)
  - Painel de configuração com 8 botões (Ativar/Modo Código/
    Configurar Canais/Definir Cargo Aprovado/Adicionar Cargo/
    Remover Cargo/Configurar Embed/Resetar Configurações). O botão
    "Voltar" para o menu principal é controlado externamente
    (bot/exts/backend/menu.py) para evitar duplicidade.
  - Painel `!codigo` para usuários autorizados (Criar Aleatório,
    Criar Personalizado, Remover Código) — limite de 3 códigos
    ativos por autor
  - Validação e consumo de código com aplicação automática de cargo
  - Builder de embed V2 (Texto/Seção, Galeria, Separador, Cor) com
    botões predefinidos de "Iniciar Verificação" e "Usar Código"
    (Usar Código só aparece se modo código estiver ativo no momento
    do envio)
  - Sistema de fichas (envio direto, sem formulário, e Aceitar/
    Recusar com modal de motivo) para o fluxo normal
  - Cooldown de 24h por membro na verificação normal: após enviar
    uma ficha, o membro precisa aguardar 24h para enviar outra
  - Logs completos e diferenciados por tipo de verificação
  - Tratamento robusto de erros em todas as operações sensíveis
  - Todas as mensagens ephemeral/followup em embed branco (0xFFFFFF)
  - Sem emojis em nenhuma parte do código

Este módulo é autocontido: usa armazenamento próprio em JSON
(`data/verificacao/{guild_id}.json`) e não depende de
`bot.get_guild_config` para os dados específicos do módulo — apenas
`build_panel`/`ConfigView` (ponto de entrada do menu principal)
permanecem compatíveis com `bot/utils/panels.py`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import string
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Optional

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView, build_section_panel

log = logging.getLogger("verificacao")

# ===========================================================================
# Metadados do módulo (mantidos para o menu principal do bot)
# ===========================================================================

MENU_INFO = {
    "name": "Verificação",
    "emoji": None,
    "description": "Sistema de verificação dinâmico para o servidor",
}
SECTION = "Verificação"
TITLE = "Verificação"
DESCRIPTION = "Configure verificação normal e por código, canais, cargos e o embed de entrada."

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "code_mode_enabled": False,
    "whitelist_channel_id": None,
    "ficha_channel_id": None,
    "logs_channel_id": None,
    "approved_role_ids": [],
    "verified_role_id": None,
    "add_role_ids": [],
    "remove_role_ids": [],
    "entry_embed_color": 0xFFFFFF,
    "dm_embed": {"blocks": [], "color": 0xFFFFFF},
}

WHITE = 0xFFFFFF

# Cooldown de verificação normal: 24 horas
VERIFICATION_COOLDOWN_HOURS = 24

# ===========================================================================
# Armazenamento persistente (JSON por servidor)
# ===========================================================================

DATA_DIR = Path("data") / "verificacao"
DATA_DIR.mkdir(parents=True, exist_ok=True)

_CACHE: dict[int, dict[str, Any]] = {}
_LOCKS: dict[int, asyncio.Lock] = {}


def _path(guild_id: int) -> Path:
    return DATA_DIR / f"{guild_id}.json"


def _lock(guild_id: int) -> asyncio.Lock:
    lk = _LOCKS.get(guild_id)
    if lk is None:
        lk = asyncio.Lock()
        _LOCKS[guild_id] = lk
    return lk


def _default_state() -> dict[str, Any]:
    return {
        "config": json.loads(json.dumps(DEFAULTS)),  # deep copy
        "codes": {},     # code_str -> CodeRecord(dict)
        "pending": {},   # ficha_message_id(str) -> PendingVerification(dict)
        "cooldowns": {}, # member_id(str) -> last_ficha_sent_at(iso str)
    }


def _load_guild(guild_id: int) -> dict[str, Any]:
    """Carrega (e cacheia) o estado de um servidor a partir do disco."""
    if guild_id in _CACHE:
        return _CACHE[guild_id]

    path = _path(guild_id)
    if path.exists():
        try:
            with path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("Falha ao ler config de verificacao do guild %s: %s", guild_id, exc)
            data = _default_state()
    else:
        data = _default_state()

    # Garante que todas as chaves de DEFAULTS existam (migracao suave)
    cfg = data.setdefault("config", {})
    for key, value in DEFAULTS.items():
        if key not in cfg:
            cfg[key] = json.loads(json.dumps(value))
    data.setdefault("codes", {})
    data.setdefault("pending", {})
    data.setdefault("cooldowns", {})

    _CACHE[guild_id] = data
    return data


def _save_guild(guild_id: int) -> None:
    """Salva o estado atual do servidor em disco de forma resiliente."""
    data = _CACHE.get(guild_id)
    if data is None:
        return
    path = _path(guild_id)
    tmp_path = path.with_suffix(".tmp")
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp_path, path)
        log.debug("Config de verificacao do guild %s salva com sucesso.", guild_id)
    except OSError as exc:
        log.error("Falha ao salvar config de verificacao do guild %s: %s", guild_id, exc)


def get_config(guild_id: int) -> dict[str, Any]:
    """Retorna o dict de configuração (mutável) do módulo para o servidor."""
    return _load_guild(guild_id)["config"]


def get_codes(guild_id: int) -> dict[str, Any]:
    """Retorna o dict de códigos (mutável) do servidor.

    IMPORTANTE: este dict é uma referência direta ao cache em memória.
    Qualquer modificação deve ser seguida por save(guild_id) para persistir.
    """
    return _load_guild(guild_id)["codes"]


def get_pending(guild_id: int) -> dict[str, Any]:
    return _load_guild(guild_id)["pending"]


def get_cooldowns(guild_id: int) -> dict[str, Any]:
    """Retorna o dict de cooldowns (mutável) do servidor.

    Chave: str(member_id) -> ISO timestamp do último envio de ficha.
    """
    return _load_guild(guild_id)["cooldowns"]


def save(guild_id: int) -> None:
    _save_guild(guild_id)


def reset_config(guild_id: int) -> None:
    state = _load_guild(guild_id)
    state["config"] = json.loads(json.dumps(DEFAULTS))
    _save_guild(guild_id)


# ===========================================================================
# Cooldown — verificação normal (24h por membro)
# ===========================================================================

def get_member_cooldown_remaining(guild_id: int, member_id: int) -> Optional[timedelta]:
    """Retorna o tempo restante de cooldown do membro, ou None se livre.

    Retorna timedelta > 0 se o membro ainda está em cooldown,
    None se pode enviar uma nova ficha.
    """
    cooldowns = get_cooldowns(guild_id)
    last_str = cooldowns.get(str(member_id))
    if not last_str:
        return None
    try:
        last_sent = datetime.fromisoformat(last_str)
    except ValueError:
        return None
    elapsed = datetime.now(timezone.utc) - last_sent
    limit = timedelta(hours=VERIFICATION_COOLDOWN_HOURS)
    if elapsed >= limit:
        return None
    return limit - elapsed


def set_member_cooldown(guild_id: int, member_id: int) -> None:
    """Registra o timestamp atual como o momento do último envio de ficha do membro."""
    cooldowns = get_cooldowns(guild_id)
    cooldowns[str(member_id)] = datetime.now(timezone.utc).isoformat()
    save(guild_id)


def _format_timedelta(td: timedelta) -> str:
    """Formata um timedelta em texto legível (ex: '23h 45min')."""
    total_seconds = int(td.total_seconds())
    hours, remainder = divmod(total_seconds, 3600)
    minutes = remainder // 60
    if hours > 0 and minutes > 0:
        return f"{hours}h {minutes}min"
    if hours > 0:
        return f"{hours}h"
    return f"{minutes}min"


# ===========================================================================
# Modelos de dados
# ===========================================================================

CODE_ALPHABET = string.ascii_uppercase + string.digits
# Remove caracteres ambíguos para reduzir erro humano em códigos manuais/lidos
CODE_ALPHABET_SAFE = "".join(c for c in CODE_ALPHABET if c not in "0O1I")

MAX_CODES_PER_AUTHOR = 3
MIN_CUSTOM_CODE_LEN = 4
MAX_CUSTOM_CODE_LEN = 24


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_human() -> str:
    return datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M UTC")


@dataclass
class CodeRecord:
    code: str
    guild_id: int
    author_id: int
    kind: str  # "random" | "custom"
    created_at: str = field(default_factory=_now_iso)
    state: str = "active"  # "active" | "used" | "removed"
    used_by: Optional[int] = None
    used_at: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "CodeRecord":
        return CodeRecord(**d)


# ===========================================================================
# Exceções de domínio
# ===========================================================================

class VerificationError(Exception):
    """Erro base de domínio do módulo de verificação."""


class NotAuthorizedError(VerificationError):
    """Usuário não possui cargo aprovado nem é o dono do servidor."""


class CodeLimitReachedError(VerificationError):
    """Autor já possui o máximo de códigos ativos permitido."""


class CodeAlreadyExistsError(VerificationError):
    """Código personalizado já existe (ativo) no servidor."""


class InvalidCodeFormatError(VerificationError):
    """Código personalizado não respeita tamanho/caracteres permitidos."""


class CodeNotFoundError(VerificationError):
    """Código informado não existe para este servidor."""


class CodeNotActiveError(VerificationError):
    """Código existe mas está usado/removido/expirado."""


class RoleNotFoundError(VerificationError):
    """Cargo configurado não existe mais no servidor."""


class ChannelNotConfiguredError(VerificationError):
    """Canal necessário (logs, fichas, whitelist) não foi configurado."""


class ChannelMissingPermissionError(VerificationError):
    """Bot não tem permissão para enviar mensagem no canal alvo."""


# ===========================================================================
# Helpers de embed branco (todas as msgs do bot usam cor 0xFFFFFF)
# ===========================================================================

def _white_embed(description: str, *, title: str = "") -> discord.Embed:
    """Cria um embed branco padronizado para respostas do bot."""
    embed = discord.Embed(color=WHITE, description=description)
    if title:
        embed.title = title
    return embed


def _white_error(description: str) -> discord.Embed:
    """Embed branco para mensagens de erro (sem cor vermelha)."""
    return discord.Embed(color=WHITE, description=description)


async def _reply_white(interaction: discord.Interaction, description: str, *, title: str = "", ephemeral: bool = True) -> None:
    """Envia uma resposta em embed branco via followup."""
    embed = _white_embed(description, title=title)
    try:
        await interaction.followup.send(embed=embed, ephemeral=ephemeral)
    except discord.HTTPException:
        pass


# ===========================================================================
# Camada de lógica — gerenciamento de códigos
# ===========================================================================

def _validate_custom_code_format(raw: str) -> str:
    """Normaliza e valida um código personalizado. Levanta InvalidCodeFormatError."""
    code = raw.strip().upper()
    if len(code) < MIN_CUSTOM_CODE_LEN or len(code) > MAX_CUSTOM_CODE_LEN:
        raise InvalidCodeFormatError(
            f"O código precisa ter entre {MIN_CUSTOM_CODE_LEN} e {MAX_CUSTOM_CODE_LEN} caracteres."
        )
    allowed = set(string.ascii_uppercase + string.digits + "-_")
    if not set(code).issubset(allowed):
        raise InvalidCodeFormatError(
            "O código só pode conter letras, números, hífen (-) e underline (_)."
        )
    return code


def count_active_codes_by_author(guild_id: int, author_id: int) -> int:
    codes = get_codes(guild_id)
    return sum(
        1 for c in codes.values()
        if c.get("author_id") == author_id and c.get("state") == "active"
    )


def list_active_codes_by_author(guild_id: int, author_id: int) -> list[CodeRecord]:
    codes = get_codes(guild_id)
    result = [
        CodeRecord.from_dict(c) for c in codes.values()
        if c.get("author_id") == author_id and c.get("state") == "active"
    ]
    result.sort(key=lambda c: c.created_at)
    return result


def generate_random_code(guild_id: int, author_id: int, *, length: int = 8) -> CodeRecord:
    """Cria um código aleatório, único, seguro e imprevisível.

    Levanta CodeLimitReachedError se o autor já atingiu o limite.
    """
    if count_active_codes_by_author(guild_id, author_id) >= MAX_CODES_PER_AUTHOR:
        raise CodeLimitReachedError(
            f"Você já possui {MAX_CODES_PER_AUTHOR} códigos ativos. Remova um antes de criar outro."
        )

    # Garante que o cache está carregado antes de modificar
    _load_guild(guild_id)
    codes = get_codes(guild_id)

    for _ in range(50):
        candidate = "".join(secrets.choice(CODE_ALPHABET_SAFE) for _ in range(length))
        existing = codes.get(candidate)
        if existing is None or existing.get("state") != "active":
            break
    else:
        raise VerificationError("Não foi possível gerar um código único. Tente novamente.")

    record = CodeRecord(code=candidate, guild_id=guild_id, author_id=author_id, kind="random")
    codes[candidate] = record.to_dict()
    save(guild_id)
    log.debug("Código aleatório '%s' criado para author_id=%s em guild_id=%s", candidate, author_id, guild_id)
    return record


def create_custom_code(guild_id: int, author_id: int, raw_code: str) -> CodeRecord:
    """Cria um código personalizado respeitando as regras do sistema."""
    if count_active_codes_by_author(guild_id, author_id) >= MAX_CODES_PER_AUTHOR:
        raise CodeLimitReachedError(
            f"Você já possui {MAX_CODES_PER_AUTHOR} códigos ativos. Remova um antes de criar outro."
        )

    code = _validate_custom_code_format(raw_code)

    # Garante que o cache está carregado antes de modificar
    _load_guild(guild_id)
    codes = get_codes(guild_id)

    existing = codes.get(code)
    if existing is not None and existing.get("state") == "active":
        raise CodeAlreadyExistsError(f"O código `{code}` já está em uso por outra pessoa.")

    record = CodeRecord(code=code, guild_id=guild_id, author_id=author_id, kind="custom")
    codes[code] = record.to_dict()
    save(guild_id)
    log.debug("Código personalizado '%s' criado para author_id=%s em guild_id=%s", code, author_id, guild_id)
    return record


def remove_code(guild_id: int, author_id: int, code: str, *, is_admin: bool = False) -> CodeRecord:
    """Remove (invalida) um código. Apenas o autor (ou admin) pode remover."""
    _load_guild(guild_id)
    codes = get_codes(guild_id)
    normalized = code.strip().upper()
    existing = codes.get(normalized)
    if existing is None or existing.get("state") != "active":
        raise CodeNotFoundError(f"O código `{normalized}` não existe ou já foi removido.")

    if not is_admin and existing.get("author_id") != author_id:
        raise NotAuthorizedError("Você só pode remover códigos criados por você.")

    existing["state"] = "removed"
    save(guild_id)
    log.debug("Código '%s' removido por author_id=%s em guild_id=%s", normalized, author_id, guild_id)
    return CodeRecord.from_dict(existing)


def validate_code(guild_id: int, code: str) -> CodeRecord:
    """Valida (sem consumir) se um código é utilizável."""
    _load_guild(guild_id)
    codes = get_codes(guild_id)
    normalized = code.strip().upper()
    log.debug("Validando código '%s' em guild_id=%s. Códigos ativos: %s",
              normalized, guild_id,
              [k for k, v in codes.items() if v.get("state") == "active"])
    existing = codes.get(normalized)
    if existing is None:
        raise CodeNotFoundError("Código inválido. Verifique e tente novamente.")
    if existing.get("state") == "removed":
        raise CodeNotActiveError("Este código foi removido e não é mais válido.")
    if existing.get("state") == "used":
        raise CodeNotActiveError("Este código já foi utilizado.")
    if existing.get("state") != "active":
        raise CodeNotActiveError("Este código não está mais ativo.")
    return CodeRecord.from_dict(existing)


def consume_code(guild_id: int, code: str, used_by: int) -> CodeRecord:
    """Marca um código como usado de forma atômica (evita corrida/duplo uso)."""
    _load_guild(guild_id)
    codes = get_codes(guild_id)
    normalized = code.strip().upper()
    existing = codes.get(normalized)
    if existing is None:
        raise CodeNotFoundError("Código inválido. Verifique e tente novamente.")
    if existing.get("state") != "active":
        raise CodeNotActiveError("Este código já não está mais disponível.")

    existing["state"] = "used"
    existing["used_by"] = used_by
    existing["used_at"] = _now_iso()
    save(guild_id)
    log.debug("Código '%s' consumido por used_by=%s em guild_id=%s", normalized, used_by, guild_id)
    return CodeRecord.from_dict(existing)


# ===========================================================================
# Camada de permissões
# ===========================================================================

def is_guild_owner(guild: discord.Guild, member: discord.abc.User) -> bool:
    return guild.owner_id == member.id


def has_approved_role(guild: discord.Guild, member: discord.Member, cfg: dict[str, Any]) -> bool:
    approved_ids = set(cfg.get("approved_role_ids", []))
    if not approved_ids:
        return False
    member_role_ids = {r.id for r in member.roles}
    return bool(approved_ids & member_role_ids)


def can_manage_codes(guild: discord.Guild, member: discord.Member, cfg: dict[str, Any]) -> bool:
    """Apenas cargos aprovados (responsáveis por fichas) e o dono do servidor."""
    if is_guild_owner(guild, member):
        return True
    if member.guild_permissions.administrator:
        return True
    return has_approved_role(guild, member, cfg)


# ===========================================================================
# Camada de logs — registro completo para auditoria (embeds coloridos)
# ===========================================================================

async def _send_log(guild: discord.Guild, cfg: dict[str, Any], embed: discord.Embed) -> None:
    """Envia um embed de log ao canal configurado."""
    channel_id = cfg.get("logs_channel_id")
    if not channel_id:
        log.warning("Log de verificacao ignorado: canal de logs nao configurado (guild %s).", guild.id)
        return

    channel = guild.get_channel(channel_id)
    if channel is None:
        log.warning("Log de verificacao ignorado: canal %s nao encontrado (guild %s).", channel_id, guild.id)
        return

    try:
        await channel.send(embed=embed)
    except discord.Forbidden:
        log.warning("Sem permissao para enviar log no canal %s (guild %s).", channel_id, guild.id)
    except discord.HTTPException as exc:
        log.warning("Falha HTTP ao enviar log no canal %s (guild %s): %s", channel_id, guild.id, exc)


async def log_code_created(guild: discord.Guild, cfg: dict[str, Any], author: discord.Member, record: CodeRecord) -> None:
    embed = discord.Embed(
        title="Código Criado",
        color=discord.Color.blurple(),
        description=(
            f"**Autor:** {author.mention} (`{author.id}`)\n"
            f"**Código:** `{record.code}`\n"
            f"**Tipo:** {'Aleatório' if record.kind == 'random' else 'Personalizado'}\n"
            f"**Data:** {_now_human()}"
        ),
    )
    await _send_log(guild, cfg, embed)


async def log_code_removed(guild: discord.Guild, cfg: dict[str, Any], author: discord.Member, record: CodeRecord) -> None:
    embed = discord.Embed(
        title="Código Removido",
        color=discord.Color.orange(),
        description=(
            f"**Removido por:** {author.mention} (`{author.id}`)\n"
            f"**Código:** `{record.code}`\n"
            f"**Criado originalmente por:** <@{record.author_id}> (`{record.author_id}`)\n"
            f"**Data:** {_now_human()}"
        ),
    )
    await _send_log(guild, cfg, embed)


async def log_code_verification(
    guild: discord.Guild,
    cfg: dict[str, Any],
    *,
    used_by: discord.Member,
    record: CodeRecord,
    granted_role: Optional[discord.Role],
) -> None:
    """Log de verificação concluída via CÓDIGO."""
    role_text = granted_role.mention if granted_role else "Nenhum (cargo não encontrado)"
    embed = discord.Embed(
        title="Membro Verificado — Código",
        color=discord.Color.green(),
        description=(
            f"**Membro:** {used_by.mention} (`{used_by.id}`)\n"
            f"**Método:** Verificação por Código\n"
            f"**Código usado:** `{record.code}`\n"
            f"**Criado por:** <@{record.author_id}> (`{record.author_id}`)\n"
            f"**Cargo concedido:** {role_text}\n"
            f"**Data:** {_now_human()}"
        ),
    )
    embed.set_thumbnail(url=used_by.display_avatar.url)
    await _send_log(guild, cfg, embed)


async def log_code_verification_failed(
    guild: discord.Guild,
    cfg: dict[str, Any],
    *,
    attempted_by: discord.Member,
    code_attempt: str,
    reason: str,
) -> None:
    embed = discord.Embed(
        title="Tentativa de Verificação por Código Falhou",
        color=discord.Color.red(),
        description=(
            f"**Membro:** {attempted_by.mention} (`{attempted_by.id}`)\n"
            f"**Código tentado:** `{code_attempt}`\n"
            f"**Motivo:** {reason}\n"
            f"**Data:** {_now_human()}"
        ),
    )
    await _send_log(guild, cfg, embed)


async def log_normal_verification(
    guild: discord.Guild,
    cfg: dict[str, Any],
    *,
    member: discord.Member,
    approved_by: discord.Member,
    granted_roles: list[discord.Role],
    removed_roles: list[discord.Role],
) -> None:
    """Log de verificação concluída via FICHA (fluxo normal), após Aceitar."""

    granted_text = (
        ", ".join(role.mention for role in granted_roles)
        if granted_roles
        else "Nenhum"
    )

    removed_text = (
        ", ".join(role.mention for role in removed_roles)
        if removed_roles
        else "Nenhum"
    )

    embed = discord.Embed(
        color=discord.Color.from_rgb(255, 255, 255)
    )

    embed.set_author(
        name="Membro Aprovado(a)",
        icon_url=member.display_avatar.url
    )

    embed.set_thumbnail(
        url=member.display_avatar.url
    )

    embed.description = (
        f"**Membro:**\n"
        f"{member.mention} (`{member.id}`)\n\n"

        f"**Aprovado por:**\n"
        f"{approved_by.mention} (`{approved_by.id}`)\n\n"

        f"**Cargos Recebidos:**\n"
        f"{granted_text}\n\n"

        f"**Cargos Removidos:**\n"
        f"{removed_text}"
    )

    if guild.icon:
        embed.set_footer(
            text=f"{guild.name} • {_now_human()}",
            icon_url=guild.icon.url
        )
    else:
        embed.set_footer(
            text=f"{guild.name} • {_now_human()}"
        )

    await _send_log(guild, cfg, embed)


async def log_normal_verification_denied(
    guild: discord.Guild,
    cfg: dict[str, Any],
    *,
    member: discord.Member,
    denied_by: discord.Member,
    reason: Optional[str] = None,
) -> None:
    """Log de verificação normal recusada."""

    embed = discord.Embed(
        color=discord.Color.from_rgb(255, 255, 255)
    )

    embed.set_author(
        name="Ficha Recusada — Verificação Normal",
        icon_url=member.display_avatar.url
    )

    embed.set_thumbnail(
        url=member.display_avatar.url
    )

    embed.description = (
        f"**Membro:**\n"
        f"{member.mention} (`{member.id}`)\n\n"

        f"**Recusado por:**\n"
        f"{denied_by.mention} (`{denied_by.id}`)\n\n"

        f"**Motivo:**\n"
        f"{reason or 'Não informado'}"
    )

    if guild.icon:
        embed.set_footer(
            text=f"{guild.name} • {_now_human()}",
            icon_url=guild.icon.url
        )
    else:
        embed.set_footer(
            text=f"{guild.name} • {_now_human()}"
        )

    await _send_log(guild, cfg, embed)


# ===========================================================================
# Camada de aplicação de cargos
# ===========================================================================

def _resolve_role(guild: discord.Guild, role_id: Optional[int]) -> Optional[discord.Role]:
    if not role_id:
        return None
    return guild.get_role(role_id)


async def apply_code_verification_role(
    guild: discord.Guild, member: discord.Member, cfg: dict[str, Any]
) -> Optional[discord.Role]:
    """Aplica o cargo de verificado ao membro após validação de código."""
    role = _resolve_role(guild, cfg.get("verified_role_id"))
    if role is None:
        raise RoleNotFoundError("O cargo de verificado configurado não existe mais neste servidor.")
    try:
        await member.add_roles(role, reason="Verificação por código aprovada")
    except discord.Forbidden as exc:
        raise VerificationError("O bot não tem permissão para aplicar o cargo configurado.") from exc
    except discord.HTTPException as exc:
        raise VerificationError(f"Falha ao aplicar o cargo: {exc}") from exc
    return role


async def apply_approval_roles(
    guild: discord.Guild, member: discord.Member, cfg: dict[str, Any]
) -> tuple[list[discord.Role], list[discord.Role]]:
    """Aplica/remove os cargos configurados após aprovação de ficha."""
    add_roles = [r for rid in cfg.get("add_role_ids", []) if (r := _resolve_role(guild, rid)) is not None]
    remove_roles = [r for rid in cfg.get("remove_role_ids", []) if (r := _resolve_role(guild, rid)) is not None]

    if add_roles:
        try:
            await member.add_roles(*add_roles, reason="Ficha de verificação aprovada")
        except discord.Forbidden as exc:
            raise VerificationError("O bot não tem permissão para aplicar os cargos configurados.") from exc
        except discord.HTTPException as exc:
            raise VerificationError(f"Falha ao aplicar cargos: {exc}") from exc

    if remove_roles:
        try:
            await member.remove_roles(*remove_roles, reason="Ficha de verificação aprovada")
        except discord.Forbidden:
            log.warning("Sem permissao para remover cargos de %s no guild %s.", member.id, guild.id)
        except discord.HTTPException as exc:
            log.warning("Falha ao remover cargos de %s: %s", member.id, exc)

    return add_roles, remove_roles


# ===========================================================================
# Builder de Embed V2 (painel "Configurar Embed")
# ===========================================================================
# Components V2 raw types usados pela API do Discord:
#   1  = Action Row
#   2  = Button
#   10 = Text Display
#   12 = Media Gallery
#   14 = Separator
#   17 = Container
# ===========================================================================

_BLOCK_TYPE_LABELS = {
    "section": "Texto / Seção",
    "gallery": "Galeria",
    "separator": "Separador",
}

_EMPTY_PREVIEW_DESC = (
    "Nenhum bloco adicionado ainda.\n"
    "Use **Adicionar Item** para montar o embed de verificação."
)

START_VERIFICATION_BUTTON_ID = "verificacao:start_verification"
USE_CODE_BUTTON_ID = "verificacao:use_code"


def _build_v2_components(embed_cfg: dict, *, code_mode_enabled: bool = False) -> list[dict]:
    """Converte os blocos guardados no payload Components V2.

    O parâmetro `code_mode_enabled` controla se o botão "Usar Código"
    é incluído na barra de botões fixos ao final do embed.
    """
    blocks = embed_cfg.get("blocks", [])
    components: list[dict] = []

    header_galleries = [b for b in blocks if b.get("type") == "gallery" and b.get("position") == "header"]
    for gallery in header_galleries:
        items = [{"media": {"url": url}} for url in gallery.get("images", [])[:10]]
        if items:
            components.append({"type": 12, "items": items})

    for block in blocks:
        btype = block.get("type")

        if btype == "section":
            text = block.get("text", "").strip()
            if text:
                components.append({"type": 10, "content": text})
            label = block.get("button_label", "").strip()
            url = block.get("button_url", "").strip()
            if label and url:
                components.append({
                    "type": 1,
                    "components": [
                        {"type": 2, "style": 5, "label": label[:80], "url": url}
                    ],
                })

        elif btype == "separator":
            components.append({
                "type": 14,
                "divider": bool(block.get("has_line", False)),
                "spacing": block.get("spacing", 1),
            })

        elif btype == "gallery" and block.get("position") != "header":
            items = [{"media": {"url": url}} for url in block.get("images", [])[:10]]
            if items:
                components.append({"type": 12, "items": items})

    # Botoes de verificacao — sempre ao final do embed enviado ao canal.
    # "Usar Codigo" so aparece se code_mode_enabled=True no momento do envio.
    action_buttons = [
        {
            "type": 2,
            "style": 3,  # success (verde)
            "label": "Iniciar Verificação",
            "custom_id": START_VERIFICATION_BUTTON_ID,
        }
    ]
    if code_mode_enabled:
        action_buttons.append({
            "type": 2,
            "style": 1,  # primary (azul)
            "label": "Usar Código",
            "custom_id": USE_CODE_BUTTON_ID,
        })

    components.append({
        "type": 1,
        "components": action_buttons,
    })

    return components


def _builder_payload(embed_cfg: dict, builder_view: "EmbedBuilderView") -> dict:
    """Monta o payload Components V2 para o preview interno do builder.
    O preview usa code_mode_enabled=True para mostrar sempre os dois botões."""
    preview_inner = _build_v2_components(embed_cfg, code_mode_enabled=True)
    color = embed_cfg.get("color")

    if not embed_cfg.get("blocks"):
        container: dict = {
            "type": 17,
            "components": [
                {"type": 10, "content": "## Preview do Embed de Verificação (V2)"},
                {"type": 14, "divider": False, "spacing": 1},
                {"type": 10, "content": _EMPTY_PREVIEW_DESC},
            ],
        }
    else:
        container = {"type": 17, "components": preview_inner}

    if color is not None:
        container["accent_color"] = color

    outer: list = [container, {"type": 14, "divider": True, "spacing": 1}]
    outer.extend(builder_view.to_components())

    return {
        "components": outer,
        "flags": 1 << 15,  # IS_COMPONENTS_V2
        "embeds": [],
        "attachments": [],
        "content": "",
    }


async def _http_post_followup(interaction: discord.Interaction, payload: dict) -> Optional[dict]:
    try:
        return await interaction.client.http.request(
            discord.http.Route(
                "POST",
                "/webhooks/{application_id}/{interaction_token}",
                application_id=interaction.client.application_id,
                interaction_token=interaction.token,
            ),
            json=payload,
            params={"wait": "true"},
        )
    except discord.HTTPException as exc:
        log.warning("Falha ao enviar builder (POST followup): %s", exc)
        return None


async def _http_patch_followup(interaction: discord.Interaction, message_id: int, payload: dict) -> Optional[dict]:
    try:
        return await interaction.client.http.request(
            discord.http.Route(
                "PATCH",
                "/webhooks/{application_id}/{interaction_token}/messages/{message_id}",
                application_id=interaction.client.application_id,
                interaction_token=interaction.token,
                message_id=message_id,
            ),
            json=payload,
        )
    except discord.HTTPException as exc:
        log.warning("Falha ao atualizar builder (PATCH followup): %s", exc)
        return None


async def _open_embed_builder(interaction: discord.Interaction, builder: "EmbedBuilderView") -> None:
    payload = _builder_payload(builder.embed_cfg, builder)
    data = await _http_post_followup(interaction, payload)
    if data and data.get("id"):
        try:
            msg_id = int(data["id"])
            builder.message_id = msg_id
            interaction.client._connection.store_view(builder, msg_id)
        except (KeyError, ValueError):
            pass
    else:
        try:
            await interaction.followup.send(
                embed=_white_error("Não foi possível abrir o builder. Verifique a conexão e tente novamente."),
                ephemeral=True,
            )
        except discord.HTTPException:
            pass


async def _patch_embed_builder(interaction: discord.Interaction, builder: "EmbedBuilderView") -> None:
    builder.rebuild()
    payload = _builder_payload(builder.embed_cfg, builder)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    if builder.message_id:
        await _http_patch_followup(interaction, builder.message_id, payload)
        try:
            interaction.client._connection.store_view(builder, builder.message_id)
        except Exception:
            pass


# ===========================================================================
# SeparatorView — configuração efêmera do bloco "Separador"
# ===========================================================================

class SepTipoSelect(discord.ui.Select):
    def __init__(self, sep_view: "SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(
                label="Com linha",
                value="com_linha",
                description="Adiciona uma linha divisória visível",
                default=sep_view._has_line is True,
            ),
            discord.SelectOption(
                label="Sem linha",
                value="sem_linha",
                description="Apenas espaçamento, sem linha visível",
                default=sep_view._has_line is False,
            ),
        ]
        super().__init__(placeholder="Escolha o tipo do separador", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._has_line = (self.values[0] == "com_linha")
        await self._sv._refresh(interaction)


class SepEspacoSelect(discord.ui.Select):
    def __init__(self, sep_view: "SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(
                label="Pequeno", value="1",
                description="Espaçamento reduzido entre blocos",
                default=sep_view._spacing == 1,
            ),
            discord.SelectOption(
                label="Grande", value="2",
                description="Espaçamento amplo entre blocos",
                default=sep_view._spacing == 2,
            ),
        ]
        super().__init__(placeholder="Escolha o tamanho do espaçamento", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._spacing = int(self.values[0])
        await self._sv._refresh(interaction)


class SepConfirmButton(discord.ui.Button):
    def __init__(self, sep_view: "SeparatorView"):
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if self._sv._has_line is None:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    embed=_white_error("Escolha o **Tipo** antes de confirmar."), ephemeral=True
                )
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        block = {"type": "separator", "has_line": self._sv._has_line, "spacing": self._sv._spacing}
        blocks = self._sv.builder.embed_cfg.setdefault("blocks", [])
        idx = self._sv.edit_index
        if idx is not None and 0 <= idx < len(blocks):
            blocks[idx] = block
        else:
            blocks.append(block)

        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

        await _patch_embed_builder(interaction, self._sv.builder)


class SepCancelButton(discord.ui.Button):
    def __init__(self, sep_view: "SeparatorView"):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


class SeparatorView(discord.ui.View):
    def __init__(self, builder: "EmbedBuilderView", *, edit_index: int | None = None):
        super().__init__(timeout=120)
        self.builder = builder
        self.edit_index = edit_index
        self._sep_msg_id: int | None = None

        if edit_index is not None:
            block = builder.embed_cfg["blocks"][edit_index]
            self._has_line = block.get("has_line", False)
            self._spacing = block.get("spacing", 1)
        else:
            self._has_line = None
            self._spacing = 1

        self._build_items()

    def _build_items(self) -> None:
        self.clear_items()
        self.add_item(SepTipoSelect(self))
        self.add_item(SepEspacoSelect(self))
        self.add_item(SepConfirmButton(self))
        self.add_item(SepCancelButton(self))

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._build_items()
        try:
            await asyncio.wait_for(
                interaction.edit_original_response(
                    content="### Configurar Separador\nEscolha o tipo e o espaçamento do separador.",
                    view=self,
                ),
                timeout=5.0,
            )
            if self._sep_msg_id:
                interaction.client._connection.store_view(self, self._sep_msg_id)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


async def _open_separator_view(
    interaction: discord.Interaction, builder: "EmbedBuilderView", edit_index: int | None = None
) -> None:
    sep_view = SeparatorView(builder, edit_index=edit_index)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    try:
        msg = await asyncio.wait_for(
            interaction.followup.send(
                content="### Configurar Separador\nEscolha o tipo e o espaçamento do separador.",
                view=sep_view,
                ephemeral=True,
                wait=True,
            ),
            timeout=6.0,
        )
        sep_view._sep_msg_id = msg.id
        interaction.client._connection.store_view(sep_view, msg.id)
    except (asyncio.TimeoutError, discord.HTTPException) as exc:
        try:
            await interaction.followup.send(
                embed=_white_error(f"Não foi possível abrir o configurador do separador. ({exc})"),
                ephemeral=True,
            )
        except discord.HTTPException:
            pass


# ===========================================================================
# Modais do builder de Embed (Seção, Galeria, Cor)
# ===========================================================================

class SectionModal(discord.ui.Modal, title="Adicionar Texto / Seção"):
    image_url = discord.ui.TextInput(
        label="URL da imagem (opcional)",
        style=discord.TextStyle.short,
        required=False,
        max_length=512,
        placeholder="https://exemplo.com/banner.png",
    )
    text = discord.ui.TextInput(
        label="Texto (suporta markdown do Discord)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
        placeholder="Use {member}, {username}, {servername}",
    )
    button_label = discord.ui.TextInput(
        label="Texto do botão de link (opcional)",
        style=discord.TextStyle.short,
        required=False,
        max_length=80,
        placeholder="Ex: Ver Regras",
    )
    button_url = discord.ui.TextInput(
        label="URL do botão de link (opcional)",
        style=discord.TextStyle.short,
        required=False,
        max_length=512,
        placeholder="https://exemplo.com",
    )

    def __init__(self, builder: "EmbedBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.embed_cfg["blocks"][edit_index]
            self.image_url.default = b.get("image_url", "")
            self.text.default = b.get("text", "")
            self.button_label.default = b.get("button_label", "")
            self.button_url.default = b.get("button_url", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        block = {
            "type": "section",
            "image_url": self.image_url.value.strip(),
            "text": self.text.value,
            "button_label": self.button_label.value.strip(),
            "button_url": self.button_url.value.strip(),
        }
        blocks = self.builder.embed_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_embed_builder(interaction, self.builder)


class GalleryModal(discord.ui.Modal, title="Galeria de Imagens"):
    links = discord.ui.TextInput(
        label="Links de imagens (um por linha)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=4000,
        placeholder="https://exemplo.com/imagem1.png\nhttps://exemplo.com/imagem2.png",
    )
    posicao = discord.ui.TextInput(
        label="Posição da galeria  [topo / rodape]",
        style=discord.TextStyle.short,
        required=True,
        max_length=10,
        placeholder="topo  ou  rodape",
        default="topo",
    )

    def __init__(self, builder: "EmbedBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.embed_cfg["blocks"][edit_index]
            imgs = block.get("images", [])
            if imgs:
                self.links.default = "\n".join(imgs[:10])
            current_pos = block.get("position", "header")
            self.posicao.default = "topo" if current_pos == "header" else "rodape"

    @staticmethod
    def _parse_position(raw: str) -> str:
        val = raw.strip().lower()
        if val in ("topo", "header", "t", "h", "1", "top", "acima"):
            return "header"
        if val in ("rodape", "footer", "r", "f", "2", "baixo", "abaixo"):
            return "footer"
        return "header"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        raw_links = self.links.value or ""
        urls = [u.strip() for u in raw_links.strip().splitlines() if u.strip()][:10]
        if not urls:
            try:
                await interaction.followup.send(
                    embed=_white_error("Nenhum link válido fornecido. Adicione pelo menos um URL de imagem."),
                    ephemeral=True,
                )
            except discord.HTTPException:
                pass
            return
        position = self._parse_position(self.posicao.value)
        block = {"type": "gallery", "images": urls, "position": position}
        blocks = self.builder.embed_cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_embed_builder(interaction, self.builder)


class ColorModal(discord.ui.Modal, title="Definir Cor da Borda"):
    hex_color = discord.ui.TextInput(
        label="Cor em hexadecimal (sem #)",
        placeholder="Ex: 2ECC71",
        max_length=7,
        required=True,
    )

    def __init__(self, builder: "EmbedBuilderView"):
        super().__init__()
        self.builder = builder
        self.hex_color.default = hex(builder.embed_cfg.get("color", 0xFFFFFF))[2:].upper()

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            try:
                await interaction.followup.send(
                    embed=_white_error("Cor inválida. Use formato hexadecimal sem #, ex: `2ECC71`."),
                    ephemeral=True,
                )
            except discord.HTTPException:
                pass
            return
        self.builder.embed_cfg["color"] = color
        await _patch_embed_builder(interaction, self.builder)


# ===========================================================================
# EmbedBuilderView — painel "Configurar Embed"
#   Row 0: Select "Adicionar item"
#   Row 1: Select "Editar item"
#   Row 2: Botão Cor | Botão Enviar | Botão Salvar
# ===========================================================================

class EmbedBuilderView(discord.ui.View):
    def __init__(self, config_view: "VerificationConfigView", embed_cfg: dict):
        super().__init__(timeout=600)
        self.config_view = config_view
        self.embed_cfg: dict = embed_cfg
        self.message_id: int | None = None
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(AddItemSelect(self))
        self.add_item(EditItemSelect(self))
        self.add_item(ColorButton(self))
        self.add_item(SendEmbedButton(self))
        self.add_item(SaveEmbedButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()

    def _check(self, interaction: discord.Interaction) -> bool:
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            return False
        cfg = get_config(guild.id)
        return can_manage_codes(guild, member, cfg)


class AddItemSelect(discord.ui.Select):
    def __init__(self, builder: EmbedBuilderView):
        options = [
            discord.SelectOption(
                label="Texto / Seção", value="section",
                description="Texto com botão de link opcional",
            ),
            discord.SelectOption(
                label="Galeria", value="gallery",
                description="Imagem(ns) acima ou abaixo do texto",
            ),
            discord.SelectOption(
                label="Separador", value="separator",
                description="Linha ou espaço entre blocos",
            ),
            discord.SelectOption(
                label="Resetar Tudo", value="reset",
                description="Remove todos os blocos configurados",
            ),
        ]
        super().__init__(placeholder="Adicionar item", options=options, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message(
                embed=_white_error("Sem permissão."), ephemeral=True
            )
            return

        btype = self.values[0]

        if btype == "reset":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            self.builder.embed_cfg["blocks"] = []
            await _patch_embed_builder(interaction, self.builder)

        elif btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(SectionModal(self.builder)), timeout=2.5
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass

        elif btype == "separator":
            await _open_separator_view(interaction, self.builder)

        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(GalleryModal(self.builder)), timeout=2.5
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class EditItemSelect(discord.ui.Select):
    def __init__(self, builder: EmbedBuilderView):
        blocks = builder.embed_cfg.get("blocks", [])
        options = []

        for i, block in enumerate(blocks):
            btype = block.get("type", "")
            label = _BLOCK_TYPE_LABELS.get(btype, btype)

            if btype == "section":
                has_img = "img " if block.get("image_url", "").strip() else ""
                txt = (block.get("text", "") or "-")[:35]
                preview = f"{has_img}{txt}".strip()
            elif btype == "gallery":
                n = len(block.get("images", []))
                pos = "topo" if block.get("position", "header") == "header" else "rodape"
                preview = f"{n} imagem(ns) - {pos}"
            elif btype == "separator":
                preview = "com linha" if block.get("has_line") else "sem linha"
            else:
                preview = ""

            options.append(discord.SelectOption(
                label=f"[{i + 1}] {label}",
                value=str(i),
                description=(preview[:50] if preview else "Clique para editar"),
            ))

        disabled = not options
        if disabled:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]

        super().__init__(placeholder="Editar item", options=options, disabled=disabled, row=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message(
                embed=_white_error("Sem permissão."), ephemeral=True
            )
            return

        if self.values[0] == "_none":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            return

        idx = int(self.values[0])
        block = self.builder.embed_cfg["blocks"][idx]
        btype = block.get("type")

        if btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(SectionModal(self.builder, edit_index=idx)), timeout=2.5
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        elif btype == "separator":
            await _open_separator_view(interaction, self.builder, edit_index=idx)
        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(GalleryModal(self.builder, edit_index=idx)), timeout=2.5
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        else:
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class ColorButton(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView):
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message(
                embed=_white_error("Sem permissão."), ephemeral=True
            )
            return
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.send_modal(ColorModal(self.builder)), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass


class SendEmbedButton(discord.ui.Button):
    """Envia o embed atual (V2) ao canal de Whitelist configurado.

    O payload enviado ao canal inclui apenas os blocos do embed +
    os botoes de verificacao. O botao "Usar Codigo" so e incluido
    se code_mode_enabled estiver ativo no momento do envio.
    """

    def __init__(self, builder: EmbedBuilderView):
        super().__init__(label="Enviar", style=discord.ButtonStyle.primary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message(
                embed=_white_error("Sem permissão."), ephemeral=True
            )
            return

        guild = interaction.guild
        cfg = get_config(guild.id)
        channel_id = cfg.get("whitelist_channel_id")

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        if not channel_id:
            await interaction.followup.send(
                embed=_white_error("Canal de Whitelist não configurado. Use **Configurar Canais** antes de enviar."),
                ephemeral=True,
            )
            return

        channel = guild.get_channel(channel_id)
        if channel is None:
            await interaction.followup.send(
                embed=_white_error("O canal de Whitelist configurado não foi encontrado. Verifique se ele ainda existe."),
                ephemeral=True,
            )
            return

        if not self.builder.embed_cfg.get("blocks"):
            await interaction.followup.send(
                embed=_white_error("Adicione pelo menos um item antes de enviar o embed."),
                ephemeral=True,
            )
            return

        # Monta o payload REAL para o canal, respeitando code_mode_enabled
        code_mode = bool(cfg.get("code_mode_enabled", False))
        final_components = _build_v2_components(self.builder.embed_cfg, code_mode_enabled=code_mode)
        color = self.builder.embed_cfg.get("color")
        container: dict = {"type": 17, "components": final_components}
        if color is not None:
            container["accent_color"] = color

        send_payload = {
            "components": [container],
            "flags": 1 << 15,
            "embeds": [],
            "attachments": [],
            "content": "",
        }

        try:
            await interaction.client.http.request(
                discord.http.Route(
                    "POST", "/channels/{channel_id}/messages", channel_id=channel.id
                ),
                json=send_payload,
            )
        except discord.Forbidden:
            await interaction.followup.send(
                embed=_white_error("O bot não tem permissão para enviar mensagens no canal de Whitelist."),
                ephemeral=True,
            )
            return
        except discord.HTTPException as exc:
            await interaction.followup.send(
                embed=_white_error(f"Falha ao enviar o embed: {exc}"),
                ephemeral=True,
            )
            return

        mode_info = "com botão **Usar Código**" if code_mode else "sem botão de código (modo código desativado)"
        await interaction.followup.send(
            embed=_white_embed(f"Embed enviado em {channel.mention} com sucesso ({mode_info})."),
            ephemeral=True,
        )


class SaveEmbedButton(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView):
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message(
                embed=_white_error("Sem permissão."), ephemeral=True
            )
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        blocks = self.builder.embed_cfg.get("blocks", [])
        if not blocks:
            msg_payload = {
                "components": [{"type": 10, "content": "Adicione pelo menos um bloco antes de salvar."}],
                "flags": 1 << 15,
                "embeds": [],
                "attachments": [],
                "content": "",
            }
            if self.builder.message_id:
                await _http_patch_followup(interaction, self.builder.message_id, msg_payload)
            else:
                try:
                    await interaction.followup.send(
                        embed=_white_error("Adicione pelo menos um bloco antes de salvar."),
                        ephemeral=True,
                    )
                except discord.HTTPException:
                    pass
            return

        guild_id = interaction.guild_id
        cfg = get_config(guild_id)
        cfg["dm_embed"] = json.loads(json.dumps(self.builder.embed_cfg))
        save(guild_id)

        confirm_payload = {
            "components": [{"type": 10, "content": "**Embed de verificação salvo com sucesso!**\nPodes fechar esta janela."}],
            "flags": 1 << 15,
            "embeds": [],
            "attachments": [],
            "content": "",
        }
        if self.builder.message_id:
            await _http_patch_followup(interaction, self.builder.message_id, confirm_payload)
        else:
            try:
                await interaction.followup.send(
                    embed=_white_embed("Guardado com sucesso!"),
                    ephemeral=True,
                )
            except discord.HTTPException:
                pass


# ===========================================================================
# Modal: Configurar Canais
# ===========================================================================

def _extract_channel_id(raw: str) -> Optional[int]:
    """Aceita ID puro ou menção <#id>."""
    raw = raw.strip()
    if not raw:
        return None
    raw = raw.removeprefix("<#").removesuffix(">")
    return int(raw) if raw.isdigit() else None


class ChannelsModal(discord.ui.Modal, title="Configurar Canais"):
    whitelist_channel = discord.ui.TextInput(
        label="Canal Whitelist (ID ou #canal)",
        style=discord.TextStyle.short,
        required=False,
        max_length=32,
    )
    ficha_channel = discord.ui.TextInput(
        label="Canal Ficha (ID ou #canal)",
        style=discord.TextStyle.short,
        required=False,
        max_length=32,
    )
    logs_channel = discord.ui.TextInput(
        label="Canal de Logs (ID ou #canal)",
        style=discord.TextStyle.short,
        required=False,
        max_length=32,
    )

    def __init__(self, config_view: "VerificationConfigView"):
        super().__init__()
        self.config_view = config_view
        cfg = get_config(config_view.guild_id)
        if cfg.get("whitelist_channel_id"):
            self.whitelist_channel.default = str(cfg["whitelist_channel_id"])
        if cfg.get("ficha_channel_id"):
            self.ficha_channel.default = str(cfg["ficha_channel_id"])
        if cfg.get("logs_channel_id"):
            self.logs_channel.default = str(cfg["logs_channel_id"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg = get_config(guild.id)

        errors = []
        for field_input, key, label in (
            (self.whitelist_channel, "whitelist_channel_id", "Whitelist"),
            (self.ficha_channel, "ficha_channel_id", "Ficha"),
            (self.logs_channel, "logs_channel_id", "Logs"),
        ):
            raw = field_input.value
            if not raw.strip():
                continue
            cid = _extract_channel_id(raw)
            if cid is None:
                errors.append(f"Valor inválido para canal de {label}: `{raw}`.")
                continue
            channel = guild.get_channel(cid)
            if channel is None:
                errors.append(f"Canal de {label} não encontrado neste servidor (`{cid}`).")
                continue
            cfg[key] = cid

        save(guild.id)

        if errors:
            await interaction.response.send_message(
                embed=_white_error("Alguns canais não foram salvos:\n- " + "\n- ".join(errors)),
                ephemeral=True,
            )
        else:
            await interaction.response.defer()

        await self.config_view.refresh(interaction)


# ===========================================================================
# Dropdowns: Definir Cargo Aprovado / Adicionar Cargo / Remover Cargo
# ===========================================================================

class _RoleMultiSelect(discord.ui.RoleSelect):
    """Select genérico de múltiplos cargos usado pelos 3 painéis de cargo."""

    def __init__(self, config_view: "VerificationConfigView", *, config_key: str, placeholder: str):
        super().__init__(
            placeholder=placeholder,
            min_values=0,
            max_values=10,
            row=0,
        )
        self.config_view = config_view
        self.config_key = config_key

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg = get_config(guild.id)
        cfg[self.config_key] = [role.id for role in self.values]
        save(guild.id)
        roles_text = ', '.join(r.mention for r in self.values) if self.values else 'nenhum cargo selecionado'
        await interaction.response.send_message(
            embed=_white_embed(f"Atualizado: {roles_text}."),
            ephemeral=True,
        )
        await self.config_view.refresh(interaction)


class RoleSelectView(discord.ui.View):
    """View efêmera reutilizável para os 3 painéis de seleção de cargos."""

    def __init__(self, config_view: "VerificationConfigView", *, config_key: str, placeholder: str):
        super().__init__(timeout=180)
        self.add_item(_RoleMultiSelect(config_view, config_key=config_key, placeholder=placeholder))


# ===========================================================================
# Embed "Central de Configurações"
# ===========================================================================

def build_config_embed(guild: discord.Guild, cfg: dict[str, Any], bot: Optional[commands.Bot] = None) -> discord.Embed:
    status = "Ativado" if cfg.get("enabled") else "Desativado"
    code_mode = "Habilitado" if cfg.get("code_mode_enabled") else "Desabilitado"

    def _chan(cid: Optional[int]) -> str:
        if not cid:
            return "*Não configurado*"
        return f"<#{cid}>"

    def _role(rid: Optional[int]) -> str:
        if not rid:
            return "*Não configurado*"
        return f"<@&{rid}>"

    def _role_list(ids: list[int]) -> str:
        if not ids:
            return "*Nenhum*"
        return ", ".join(f"<@&{rid}>" for rid in ids)

    embed = discord.Embed(
        title="Central de Configurações - Verificação",
        color=WHITE,
        description=(
            "**Informações**\n"
            f"Status: {status}\n"
            f"Opção com Código: {code_mode}\n"
            f"Canal da Whitelist: {_chan(cfg.get('whitelist_channel_id'))}\n"
            f"Canal de Fichas: {_chan(cfg.get('ficha_channel_id'))}\n"
            f"Canal dos Logs: {_chan(cfg.get('logs_channel_id'))}\n"
            f"Cargos Aprovados (aprovam fichas / usam !codigo): {_role_list(cfg.get('approved_role_ids', []))}\n"
            f"Cargos Adicionados pós-ficha: {_role_list(cfg.get('add_role_ids', []))}\n"
            f"Cargos Removidos pós-ficha: {_role_list(cfg.get('remove_role_ids', []))}"
        ),
    )
    embed.set_footer(text=f"{guild.name} • Hoje às {datetime.now().strftime('%H:%M')}")
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    if bot is not None and bot.user is not None:
        embed.set_author(name=bot.user.name, icon_url=bot.user.display_avatar.url)
    return embed


# ===========================================================================
# VerificationConfigView — painel principal (8 botões)
#   ROW 0: Ativar/Desativar | Modo Código | Configurar Canais | Definir Cargo Aprovado
#   ROW 1: Adicionar Cargo | Remover Cargo | Configurar Embed | Resetar Configurações
# ===========================================================================

class VerificationConfigView(discord.ui.View):
    def __init__(self, bot: commands.Bot, owner_id: int, guild_id: int, module_slug: str = "verificacao"):
        super().__init__(timeout=600)
        self.bot = bot
        self.owner_id = owner_id
        self.guild_id = guild_id
        self.module_slug = module_slug
        self._add_items()

    def _add_items(self) -> None:
        cfg = get_config(self.guild_id) if self.guild_id else {}
        self.add_item(ToggleEnableButton(self, enabled=bool(cfg.get("enabled"))))
        self.add_item(ToggleCodeModeButton(self))
        self.add_item(ConfigureChannelsButton(self))
        self.add_item(SetApprovedRoleButton(self))

        self.add_item(AddRoleButton(self))
        self.add_item(RemoveRoleButton(self))
        self.add_item(ConfigureEmbedButton(self))
        self.add_item(ResetConfigButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()

    def _is_admin_or_owner(self, interaction: discord.Interaction) -> bool:
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            return False
        if is_guild_owner(guild, member):
            return True
        return member.guild_permissions.administrator

    def resolve_guild_id(self, interaction: discord.Interaction) -> int:
        gid = interaction.guild_id or self.guild_id
        self.guild_id = gid
        return gid

    async def refresh(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg = get_config(self.resolve_guild_id(interaction))
        self.rebuild()
        embed = build_config_embed(guild, cfg, self.bot)
        try:
            if interaction.response.is_done():
                await interaction.edit_original_response(embed=embed, view=self)
            else:
                await interaction.response.edit_message(embed=embed, view=self)
        except discord.HTTPException as exc:
            log.warning("Falha ao atualizar painel de verificacao: %s", exc)


class ToggleEnableButton(discord.ui.Button):
    def __init__(self, config_view: VerificationConfigView, *, enabled: bool = False):
        label = "Desativar" if enabled else "Ativar"
        style = discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success
        super().__init__(label=label, style=style, row=0)
        self.config_view = config_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.config_view._is_admin_or_owner(interaction):
            await interaction.response.send_message(
                embed=_white_error("Apenas administradores podem alterar isso."), ephemeral=True
            )
            return
        gid = self.config_view.resolve_guild_id(interaction)
        cfg = get_config(gid)
        cfg["enabled"] = not bool(cfg.get("enabled"))
        save(gid)
        await self.config_view.refresh(interaction)


class ToggleCodeModeButton(discord.ui.Button):
    def __init__(self, config_view: VerificationConfigView):
        super().__init__(label="Modo Código", style=discord.ButtonStyle.secondary, row=0)
        self.config_view = config_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.config_view._is_admin_or_owner(interaction):
            await interaction.response.send_message(
                embed=_white_error("Apenas administradores podem alterar isso."), ephemeral=True
            )
            return
        gid = self.config_view.resolve_guild_id(interaction)
        cfg = get_config(gid)
        cfg["code_mode_enabled"] = not bool(cfg.get("code_mode_enabled"))
        save(gid)
        await self.config_view.refresh(interaction)


class ConfigureChannelsButton(discord.ui.Button):
    def __init__(self, config_view: VerificationConfigView):
        super().__init__(label="Configurar Canais", style=discord.ButtonStyle.secondary, row=0)
        self.config_view = config_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.config_view._is_admin_or_owner(interaction):
            await interaction.response.send_message(
                embed=_white_error("Apenas administradores podem alterar isso."), ephemeral=True
            )
            return
        self.config_view.resolve_guild_id(interaction)
        await interaction.response.send_modal(ChannelsModal(self.config_view))


class SetApprovedRoleButton(discord.ui.Button):
    def __init__(self, config_view: VerificationConfigView):
        super().__init__(label="Definir Cargo Aprovado", style=discord.ButtonStyle.secondary, row=0)
        self.config_view = config_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.config_view._is_admin_or_owner(interaction):
            await interaction.response.send_message(
                embed=_white_error("Apenas administradores podem alterar isso."), ephemeral=True
            )
            return
        self.config_view.resolve_guild_id(interaction)
        view = RoleSelectView(
            self.config_view,
            config_key="approved_role_ids",
            placeholder="Selecione os cargos responsáveis (aprovam fichas / usam !codigo)",
        )
        await interaction.response.send_message(
            embed=_white_embed(
                "Selecione os cargos que podem **aprovar fichas** e **usar `!codigo`** "
                "(junto com o dono do servidor):"
            ),
            view=view,
            ephemeral=True,
        )


class AddRoleButton(discord.ui.Button):
    def __init__(self, config_view: VerificationConfigView):
        super().__init__(label="Adicionar Cargo", style=discord.ButtonStyle.secondary, row=1)
        self.config_view = config_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.config_view._is_admin_or_owner(interaction):
            await interaction.response.send_message(
                embed=_white_error("Apenas administradores podem alterar isso."), ephemeral=True
            )
            return
        self.config_view.resolve_guild_id(interaction)
        view = RoleSelectView(
            self.config_view,
            config_key="add_role_ids",
            placeholder="Cargos a ADICIONAR após aprovação da ficha",
        )
        await interaction.response.send_message(
            embed=_white_embed(
                "Selecione os cargos que serão **adicionados** ao membro quando a ficha for aprovada:"
            ),
            view=view,
            ephemeral=True,
        )


class RemoveRoleButton(discord.ui.Button):
    def __init__(self, config_view: VerificationConfigView):
        super().__init__(label="Remover Cargo", style=discord.ButtonStyle.secondary, row=1)
        self.config_view = config_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.config_view._is_admin_or_owner(interaction):
            await interaction.response.send_message(
                embed=_white_error("Apenas administradores podem alterar isso."), ephemeral=True
            )
            return
        self.config_view.resolve_guild_id(interaction)
        view = RoleSelectView(
            self.config_view,
            config_key="remove_role_ids",
            placeholder="Cargos a REMOVER após aprovação da ficha",
        )
        await interaction.response.send_message(
            embed=_white_embed(
                "Selecione os cargos que serão **removidos** do membro quando a ficha for aprovada:"
            ),
            view=view,
            ephemeral=True,
        )


class ConfigureEmbedButton(discord.ui.Button):
    def __init__(self, config_view: VerificationConfigView):
        super().__init__(label="Configurar Embed", style=discord.ButtonStyle.primary, row=1)
        self.config_view = config_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.config_view._is_admin_or_owner(interaction):
            await interaction.response.send_message(
                embed=_white_error("Apenas administradores podem alterar isso."), ephemeral=True
            )
            return
        gid = self.config_view.resolve_guild_id(interaction)
        cfg = get_config(gid)
        embed_cfg = cfg.setdefault("dm_embed", {"blocks": [], "color": 0xFFFFFF})
        builder = EmbedBuilderView(self.config_view, json.loads(json.dumps(embed_cfg)))

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        await _open_embed_builder(interaction, builder)


class ResetConfigButton(discord.ui.Button):
    def __init__(self, config_view: VerificationConfigView):
        super().__init__(label="Resetar Configurações", style=discord.ButtonStyle.danger, row=1)
        self.config_view = config_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.config_view._is_admin_or_owner(interaction):
            await interaction.response.send_message(
                embed=_white_error("Apenas administradores podem alterar isso."), ephemeral=True
            )
            return
        reset_config(self.config_view.resolve_guild_id(interaction))
        await self.config_view.refresh(interaction)


# ===========================================================================
# Sistema de Fichas (fluxo Verificação Normal)
# ===========================================================================

async def _send_ficha(interaction: discord.Interaction, guild_id: int) -> None:
    """Envia a ficha de verificação do membro ao canal de fichas configurado.

    Antes de enviar, verifica o cooldown de 24h do membro. Se ainda estiver
    em cooldown, informa o tempo restante e não envia a ficha.

    A ficha é enviada diretamente com os dados do membro, sem abrir formulário.
    """
    guild = interaction.guild
    cfg = get_config(guild_id)
    member_id = interaction.user.id

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    # Verificar cooldown de 24h
    remaining = get_member_cooldown_remaining(guild_id, member_id)
    if remaining is not None:
        tempo_restante = _format_timedelta(remaining)
        await interaction.followup.send(
            embed=_white_error(
                f"Você já enviou uma ficha recentemente.\n"
                f"Aguarde **{tempo_restante}** antes de enviar outra."
            ),
            ephemeral=True,
        )
        return

    channel_id = cfg.get("ficha_channel_id")
    if not channel_id:
        await interaction.followup.send(
            embed=_white_error("O canal de fichas não está configurado neste servidor. Avise um administrador."),
            ephemeral=True,
        )
        return

    channel = guild.get_channel(channel_id)
    if channel is None:
        await interaction.followup.send(
            embed=_white_error("O canal de fichas configurado não foi encontrado. Avise um administrador."),
            ephemeral=True,
        )
        return

    embed = discord.Embed(
        title="Nova Ficha de Verificação",
        color=WHITE,
        description=f"**Membro:** {interaction.user.mention} (`{interaction.user.id}`)",
    )
    embed.set_thumbnail(url=interaction.user.display_avatar.url)
    embed.set_footer(text=f"Ficha enviada • {_now_human()}")

    view = FichaReviewView(guild_id, interaction.user.id)

    try:
        ficha_message = await channel.send(embed=embed, view=view)
    except discord.Forbidden:
        await interaction.followup.send(
            embed=_white_error("O bot não tem permissão para enviar mensagens no canal de fichas."),
            ephemeral=True,
        )
        return
    except discord.HTTPException as exc:
        await interaction.followup.send(
            embed=_white_error(f"Falha ao enviar a ficha: {exc}"),
            ephemeral=True,
        )
        return

    # Registrar cooldown e pending após envio bem-sucedido
    set_member_cooldown(guild_id, member_id)

    pending = get_pending(guild_id)
    pending[str(ficha_message.id)] = {
        "member_id": member_id,
        "created_at": _now_iso(),
    }
    save(guild_id)

    await interaction.followup.send(
        embed=_white_embed("Sua ficha foi enviada com sucesso! Aguarde a análise de um responsável."),
        ephemeral=True,
    )


class FichaReviewView(discord.ui.View):
    """View persistente anexada à mensagem da ficha, com Aceitar/Recusar."""

    def __init__(self, guild_id: int, member_id: int):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        self.member_id = member_id
        self.add_item(AcceptFichaButton(self))
        self.add_item(DenyFichaButton(self))


class AcceptFichaButton(discord.ui.Button):
    def __init__(self, review_view: FichaReviewView):
        super().__init__(
            label="Aceitar", style=discord.ButtonStyle.success,
            custom_id=f"verificacao:ficha_accept:{review_view.member_id}",
        )
        self.review_view = review_view

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg = get_config(self.review_view.guild_id)
        reviewer = interaction.user

        if not isinstance(reviewer, discord.Member) or not can_manage_codes(guild, reviewer, cfg):
            await interaction.response.send_message(
                embed=_white_error("Você não tem permissão para aprovar fichas."), ephemeral=True
            )
            return

        member = guild.get_member(self.review_view.member_id)
        if member is None:
            await interaction.response.send_message(
                embed=_white_error("Este membro não está mais no servidor."), ephemeral=True
            )
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        try:
            added, removed = await apply_approval_roles(guild, member, cfg)
        except VerificationError as exc:
            await interaction.followup.send(
                embed=_white_error(f"Erro ao aplicar cargos: {exc}"), ephemeral=True
            )
            return

        await log_normal_verification(
            guild, cfg, member=member, approved_by=reviewer, granted_roles=added, removed_roles=removed
        )

        for child in self.review_view.children:
            child.disabled = True
        try:
            await interaction.message.edit(view=self.review_view)
        except discord.HTTPException:
            pass

        await interaction.followup.send(
            embed=_white_embed(f"Ficha de {member.mention} aprovada com sucesso."),
            ephemeral=True,
        )


# ===========================================================================
# Modal de motivo — aberto pelo DenyFichaButton antes de recusar
# ===========================================================================

class DenyReasonModal(discord.ui.Modal, title="Recusar Ficha"):
    reason = discord.ui.TextInput(
        label="Motivo da recusa",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=500,
        placeholder="Informe o motivo pelo qual esta ficha está sendo recusada.",
    )

    def __init__(self, review_view: "FichaReviewView", original_interaction: discord.Interaction):
        super().__init__()
        self.review_view = review_view
        self.original_interaction = original_interaction

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg = get_config(self.review_view.guild_id)
        reviewer = interaction.user
        motivo = self.reason.value.strip() or "Não informado"

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        member = guild.get_member(self.review_view.member_id)

        if member is not None:
            await log_normal_verification_denied(
                guild, cfg, member=member, denied_by=reviewer, reason=motivo
            )

        for child in self.review_view.children:
            child.disabled = True
        try:
            await self.original_interaction.message.edit(view=self.review_view)
        except discord.HTTPException:
            pass

        await interaction.followup.send(
            embed=_white_embed(f"Ficha recusada.\n**Motivo:** {motivo}"),
            ephemeral=True,
        )


class DenyFichaButton(discord.ui.Button):
    def __init__(self, review_view: FichaReviewView):
        super().__init__(
            label="Recusar", style=discord.ButtonStyle.danger,
            custom_id=f"verificacao:ficha_deny:{review_view.member_id}",
        )
        self.review_view = review_view

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg = get_config(self.review_view.guild_id)
        reviewer = interaction.user

        if not isinstance(reviewer, discord.Member) or not can_manage_codes(guild, reviewer, cfg):
            await interaction.response.send_message(
                embed=_white_error("Você não tem permissão para recusar fichas."), ephemeral=True
            )
            return

        # Abre o modal pedindo o motivo; o modal executa toda a lógica de recusa
        await interaction.response.send_modal(DenyReasonModal(self.review_view, interaction))


# ===========================================================================
# Fluxo público — clique em "Iniciar Verificação" ou "Usar Código"
# ===========================================================================

class CodeInputModal(discord.ui.Modal, title="Verificação por Código"):
    code = discord.ui.TextInput(
        label="Insira seu código de verificação",
        style=discord.TextStyle.short,
        max_length=24,
        placeholder="Ex: XK7QBZ",
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        member = interaction.user
        cfg = get_config(self.guild_id)
        raw_code = self.code.value

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        if not cfg.get("code_mode_enabled"):
            await interaction.followup.send(
                embed=_white_error("A verificação por código não está ativa neste servidor."),
                ephemeral=True,
            )
            return

        # 1) Validar e consumir o código de forma atomica
        try:
            validate_code(self.guild_id, raw_code)
            record = consume_code(self.guild_id, raw_code, used_by=member.id)
        except (CodeNotFoundError, CodeNotActiveError) as exc:
            await log_code_verification_failed(
                guild, cfg, attempted_by=member, code_attempt=raw_code.strip().upper(), reason=str(exc)
            )
            await interaction.followup.send(
                embed=_white_error(str(exc)), ephemeral=True
            )
            return
        except VerificationError as exc:
            await interaction.followup.send(
                embed=_white_error(str(exc)), ephemeral=True
            )
            return

        # 2) Aplicar cargo de verificado
        try:
            role = await apply_code_verification_role(guild, member, cfg)
        except RoleNotFoundError as exc:
            # Reverte o consumo do código
            codes = get_codes(self.guild_id)
            stored = codes.get(record.code)
            if stored is not None:
                stored["state"] = "active"
                stored["used_by"] = None
                stored["used_at"] = None
                save(self.guild_id)
            await log_code_verification_failed(
                guild, cfg, attempted_by=member, code_attempt=record.code, reason=str(exc)
            )
            await interaction.followup.send(
                embed=_white_error(
                    f"{exc} Seu código continua válido — tente novamente em instantes ou avise um responsável."
                ),
                ephemeral=True,
            )
            return
        except VerificationError as exc:
            await log_code_verification_failed(
                guild, cfg, attempted_by=member, code_attempt=record.code, reason=str(exc)
            )
            await interaction.followup.send(
                embed=_white_error(str(exc)), ephemeral=True
            )
            return

        # 3) Log de sucesso
        await log_code_verification(guild, cfg, used_by=member, record=record, granted_role=role)

        role_text = role.mention if role else ""
        await interaction.followup.send(
            embed=_white_embed(f"Código válido! Você recebeu o cargo {role_text}."),
            ephemeral=True,
        )


class StartVerificationButton(discord.ui.Button):
    """Botão persistente (custom_id fixo) — inicia o fluxo de verificacao normal."""

    def __init__(self):
        super().__init__(
            label="Iniciar Verificação",
            style=discord.ButtonStyle.success,
            custom_id=START_VERIFICATION_BUTTON_ID,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                embed=_white_error("Disponível apenas em servidores."), ephemeral=True
            )
            return

        cfg = get_config(guild.id)
        if not cfg.get("enabled"):
            await interaction.response.send_message(
                embed=_white_error("A verificação não está ativada neste servidor no momento."),
                ephemeral=True,
            )
            return

        await _send_ficha(interaction, guild.id)


class UseCodeButton(discord.ui.Button):
    """Botão persistente (custom_id fixo) — abre o modal de codigo."""

    def __init__(self):
        super().__init__(
            label="Usar Código",
            style=discord.ButtonStyle.primary,
            custom_id=USE_CODE_BUTTON_ID,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                embed=_white_error("Disponível apenas em servidores."), ephemeral=True
            )
            return

        cfg = get_config(guild.id)
        if not cfg.get("enabled"):
            await interaction.response.send_message(
                embed=_white_error("A verificação não está ativada neste servidor no momento."),
                ephemeral=True,
            )
            return

        if not cfg.get("code_mode_enabled"):
            await interaction.response.send_message(
                embed=_white_error("A verificação por código não está ativa neste servidor."),
                ephemeral=True,
            )
            return

        await interaction.response.send_modal(CodeInputModal(guild.id))


class StartVerificationPersistentView(discord.ui.View):
    """View persistente registrada no bot (timeout=None).

    Registra os dois botoes de custom_id fixo para que continuem
    funcionando apos reinicializacoes do bot. O botao "Usar Codigo"
    verifica internamente se o modo esta ativo antes de agir.
    """

    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(StartVerificationButton())
        self.add_item(UseCodeButton())


# ===========================================================================
# Painel `!codigo` — gerenciamento de códigos
# ===========================================================================

def build_codes_panel_embed(guild: discord.Guild, author: discord.Member) -> discord.Embed:
    records = list_active_codes_by_author(guild.id, author.id)

    if records:
        lines = []
        for rec in records:
            created = datetime.fromisoformat(rec.created_at)
            delta = datetime.now(timezone.utc) - created
            minutes = max(int(delta.total_seconds() // 60), 0)
            tempo = f"há {minutes} minuto(s)" if minutes < 60 else f"há {minutes // 60}h"
            tipo = "Aleatório" if rec.kind == "random" else "Personalizado"
            lines.append(f"• `{rec.code}` ({tipo}) — criado {tempo}")
        codes_text = "\n".join(lines)
    else:
        codes_text = "*Nenhum código ativo no momento.*"

    embed = discord.Embed(
        title=f"Códigos de: {author.display_name}",
        color=0x2B2D31,
        description=(
            f"Códigos existentes:\n{codes_text}\n\n"
            f"({len(records)}/{MAX_CODES_PER_AUTHOR} códigos ativos)"
        ),
    )
    embed.set_thumbnail(url=author.display_avatar.url)
    embed.set_footer(text=f"Comando solicitado por {author.display_name} • Hoje às {datetime.now().strftime('%H:%M')}")
    return embed


class CodesPanelView(discord.ui.View):
    def __init__(self, guild_id: int, author_id: int):
        super().__init__(timeout=180)
        self.guild_id = guild_id
        self.author_id = author_id
        self.add_item(CreateRandomCodeButton(self))
        self.add_item(CreateCustomCodeButton(self))
        self.add_item(RemoveCodeButton(self))

    def _is_owner(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.author_id

    async def _refresh(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        author = guild.get_member(self.author_id) or interaction.user
        embed = build_codes_panel_embed(guild, author)
        try:
            await interaction.edit_original_response(embed=embed, view=self)
        except discord.HTTPException:
            pass


class CreateRandomCodeButton(discord.ui.Button):
    def __init__(self, panel: CodesPanelView):
        super().__init__(label="Criar Aleatório", style=discord.ButtonStyle.secondary, row=0)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel._is_owner(interaction):
            await interaction.response.send_message(
                embed=_white_error("Este painel não é seu."), ephemeral=True
            )
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        guild = interaction.guild
        cfg = get_config(self.panel.guild_id)

        try:
            record = generate_random_code(self.panel.guild_id, self.panel.author_id)
        except CodeLimitReachedError as exc:
            await interaction.followup.send(
                embed=_white_error(str(exc)), ephemeral=True
            )
            return
        except VerificationError as exc:
            await interaction.followup.send(
                embed=_white_error(str(exc)), ephemeral=True
            )
            return

        await log_code_created(guild, cfg, interaction.user, record)
        await interaction.followup.send(
            embed=_white_embed(f"Código criado: `{record.code}`"),
            ephemeral=True,
        )
        await self.panel._refresh(interaction)


class CreateCustomCodeButton(discord.ui.Button):
    def __init__(self, panel: CodesPanelView):
        super().__init__(label="Criar Personalizado", style=discord.ButtonStyle.secondary, row=0)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel._is_owner(interaction):
            await interaction.response.send_message(
                embed=_white_error("Este painel não é seu."), ephemeral=True
            )
            return
        await interaction.response.send_modal(CustomCodeModal(self.panel))


class CustomCodeModal(discord.ui.Modal, title="Criar Código Personalizado"):
    code_value = discord.ui.TextInput(
        label=f"Código ({MIN_CUSTOM_CODE_LEN}-{MAX_CUSTOM_CODE_LEN} caracteres)",
        style=discord.TextStyle.short,
        max_length=MAX_CUSTOM_CODE_LEN,
        placeholder="Ex: BEMVINDO2026",
    )

    def __init__(self, panel: CodesPanelView):
        super().__init__()
        self.panel = panel

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg = get_config(self.panel.guild_id)

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        try:
            record = create_custom_code(self.panel.guild_id, self.panel.author_id, self.code_value.value)
        except (InvalidCodeFormatError, CodeLimitReachedError, CodeAlreadyExistsError) as exc:
            await interaction.followup.send(
                embed=_white_error(str(exc)), ephemeral=True
            )
            return
        except VerificationError as exc:
            await interaction.followup.send(
                embed=_white_error(str(exc)), ephemeral=True
            )
            return

        await log_code_created(guild, cfg, interaction.user, record)
        await interaction.followup.send(
            embed=_white_embed(f"Código criado: `{record.code}`"),
            ephemeral=True,
        )
        await self.panel._refresh(interaction)


class RemoveCodeButton(discord.ui.Button):
    def __init__(self, panel: CodesPanelView):
        super().__init__(label="Remover Código", style=discord.ButtonStyle.danger, row=0)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel._is_owner(interaction):
            await interaction.response.send_message(
                embed=_white_error("Este painel não é seu."), ephemeral=True
            )
            return

        records = list_active_codes_by_author(self.panel.guild_id, self.panel.author_id)
        if not records:
            await interaction.response.send_message(
                embed=_white_error("Você não possui códigos ativos para remover."),
                ephemeral=True,
            )
            return

        view = RemoveCodeSelectView(self.panel, records)
        await interaction.response.send_message(
            embed=_white_embed("Selecione o código que deseja remover:"),
            view=view,
            ephemeral=True,
        )


class RemoveCodeSelect(discord.ui.Select):
    def __init__(self, panel: CodesPanelView, records: list[CodeRecord]):
        options = [
            discord.SelectOption(
                label=rec.code,
                description=f"{'Aleatório' if rec.kind == 'random' else 'Personalizado'} — criado em {rec.created_at[:10]}",
            )
            for rec in records
        ]
        super().__init__(placeholder="Escolha um código para remover", options=options)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg = get_config(self.panel.guild_id)
        code = self.values[0]

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        try:
            record = remove_code(self.panel.guild_id, self.panel.author_id, code)
        except (CodeNotFoundError, NotAuthorizedError) as exc:
            await interaction.followup.send(
                embed=_white_error(str(exc)), ephemeral=True
            )
            return
        except VerificationError as exc:
            await interaction.followup.send(
                embed=_white_error(str(exc)), ephemeral=True
            )
            return

        await log_code_removed(guild, cfg, interaction.user, record)
        await interaction.followup.send(
            embed=_white_embed(f"Código `{code}` removido com sucesso."),
            ephemeral=True,
        )


class RemoveCodeSelectView(discord.ui.View):
    def __init__(self, panel: CodesPanelView, records: list[CodeRecord]):
        super().__init__(timeout=60)
        self.add_item(RemoveCodeSelect(panel, records))


# ===========================================================================
# Ponto de entrada do menu principal (compatibilidade com bot/utils/panels.py)
# ===========================================================================

async def build_panel(guild: discord.Guild, bot: commands.Bot, config: dict[str, Any]) -> discord.Embed:
    """Embed inicial mostrado pelo menu de módulos do bot."""
    cfg = get_config(guild.id)
    return build_config_embed(guild, cfg, bot)


class ConfigView(VerificationConfigView):
    """Ponto de entrada usado pelo menu genérico de módulos."""

    def __init__(self, bot: commands.Bot, owner_id: int, module_slug: str) -> None:
        super().__init__(bot, owner_id, guild_id=0, module_slug=module_slug)


# ===========================================================================
# Cog — comando `!codigo` e registro de views persistentes
# ===========================================================================

class VerificacaoCog(commands.Cog, name="Verificação"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        # Registra a view persistente com os dois botoes de custom_id fixo.
        # Isso garante que "Iniciar Verificacao" e "Usar Codigo" continuem
        # funcionando apos reinicializacoes do bot.
        self.bot.add_view(StartVerificationPersistentView())
        log.info("VerificacaoCog carregado. Views persistentes registradas.")

    @commands.command(name="verificacao", aliases=["configverificacao"])
    @commands.has_permissions(administrator=True)
    async def verificacao_command(self, ctx: commands.Context) -> None:
        """Abre o painel completo de configuração da verificação (8 botões)."""
        if ctx.guild is None:
            await ctx.reply("Este comando só pode ser usado em servidores.")
            return

        cfg = get_config(ctx.guild.id)
        embed = build_config_embed(ctx.guild, cfg, self.bot)
        view = VerificationConfigView(self.bot, ctx.author.id, guild_id=ctx.guild.id, module_slug="verificacao")
        await ctx.reply(embed=embed, view=view)

    @verificacao_command.error
    async def verificacao_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, commands.MissingPermissions):
            await ctx.reply(
                embed=_white_error("Apenas administradores podem abrir o painel de configuração da verificação.")
            )
            return
        log.warning("Erro no comando !verificacao (guild=%s): %s", getattr(ctx.guild, "id", None), error)
        try:
            await ctx.reply(
                embed=_white_error("Ocorreu um erro ao processar o comando. Tente novamente.")
            )
        except discord.HTTPException:
            pass

    @commands.command(name="codigo")
    async def codigo_command(self, ctx: commands.Context) -> None:
        """Abre o painel de gerenciamento de códigos.
        Restrito a cargos aprovados, administradores e o dono do servidor."""
        if ctx.guild is None:
            await ctx.reply("Este comando só pode ser usado em servidores.")
            return

        member = ctx.author
        cfg = get_config(ctx.guild.id)

        if not isinstance(member, discord.Member) or not can_manage_codes(ctx.guild, member, cfg):
            await ctx.reply(
                embed=_white_error("Você não tem permissão para gerenciar códigos de verificação.")
            )
            return

        if not cfg.get("code_mode_enabled"):
            await ctx.reply(
                embed=_white_error(
                    "O modo de verificação por código está desativado neste servidor. "
                    "Ative-o em **Configurar Verificação → Modo Código** antes de criar códigos."
                )
            )
            return

        embed = build_codes_panel_embed(ctx.guild, member)
        view = CodesPanelView(ctx.guild.id, member.id)
        await ctx.reply(embed=embed, view=view)

    @codigo_command.error
    async def codigo_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        log.warning("Erro no comando !codigo (guild=%s): %s", getattr(ctx.guild, "id", None), error)
        try:
            await ctx.reply(
                embed=_white_error("Ocorreu um erro ao processar o comando. Tente novamente.")
            )
        except discord.HTTPException:
            pass


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(VerificacaoCog(bot))