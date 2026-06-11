from __future__ import annotations

import asyncio
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import aiosqlite
import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Contrato do submodulo
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Call Temporária",
    "description": "Cria canais de voz temporários com duração, limite de pessoas e painel de controlo.",
}

SECTION     = "config_help_tempcall"
TITLE       = "Call Temporária"
DESCRIPTION = "Cria canais de voz temporários com duração, limite de pessoas e painel de controlo."

DEFAULTS: dict[str, Any] = {
    "enabled":        False,
    "max_duration":   15,
    "log_channel_id": None,
    "category_id":    None,
}

# ---------------------------------------------------------------------------
# Base de dados — schema
# ---------------------------------------------------------------------------

_DB_PATH = "temp_calls.db"

_MIGRATIONS = [
    "ALTER TABLE tc_calls ADD COLUMN is_private INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE tc_calls ADD COLUMN extensions INTEGER NOT NULL DEFAULT 0",
]

_CREATE_TABLES = """
CREATE TABLE IF NOT EXISTS tc_allowed_roles (
    guild_id    INTEGER NOT NULL,
    role_id     INTEGER NOT NULL,
    added_at    TEXT    NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (guild_id, role_id)
);
CREATE TABLE IF NOT EXISTS tc_calls (
    call_id    TEXT    NOT NULL,
    guild_id   INTEGER NOT NULL,
    owner_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    call_name  TEXT    NOT NULL,
    user_limit INTEGER NOT NULL DEFAULT 0,
    is_private INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT    NOT NULL,
    extensions INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (call_id)
);
CREATE TABLE IF NOT EXISTS tc_allowed_members (
    call_id   TEXT    NOT NULL,
    member_id INTEGER NOT NULL,
    added_at  TEXT    NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (call_id, member_id)
);
CREATE TABLE IF NOT EXISTS tc_banned_members (
    call_id   TEXT    NOT NULL,
    member_id INTEGER NOT NULL,
    added_at  TEXT    NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (call_id, member_id)
);
CREATE TABLE IF NOT EXISTS tc_logs (
    log_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    action     TEXT    NOT NULL,
    target_id  TEXT,
    detail     TEXT,
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_tc_calls_guild   ON tc_calls (guild_id);
CREATE INDEX IF NOT EXISTS idx_tc_calls_channel ON tc_calls (channel_id);
CREATE INDEX IF NOT EXISTS idx_tc_roles_guild   ON tc_allowed_roles (guild_id);
"""

# ---------------------------------------------------------------------------
# Helpers internos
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


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id

# ---------------------------------------------------------------------------
# Base de dados — operacoes
# ---------------------------------------------------------------------------

async def _init_db() -> None:
    async with aiosqlite.connect(_DB_PATH) as db:
        await db.executescript(_CREATE_TABLES)
        await db.commit()
        async with db.execute("PRAGMA table_info(tc_calls)") as cur:
            existing_cols = {row[1] for row in await cur.fetchall()}
        if "is_private" not in existing_cols:
            await db.execute("ALTER TABLE tc_calls ADD COLUMN is_private INTEGER NOT NULL DEFAULT 0")
            await db.commit()
        if "extensions" not in existing_cols:
            await db.execute("ALTER TABLE tc_calls ADD COLUMN extensions INTEGER NOT NULL DEFAULT 0")
            await db.commit()


async def _get_allowed_roles(guild_id: int) -> list[int]:
    async with aiosqlite.connect(_DB_PATH) as db:
        async with db.execute(
            "SELECT role_id FROM tc_allowed_roles WHERE guild_id = ?", (guild_id,)
        ) as cur:
            return [r[0] for r in await cur.fetchall()]


async def _add_allowed_role(guild_id: int, role_id: int) -> bool:
    try:
        async with aiosqlite.connect(_DB_PATH) as db:
            await db.execute(
                "INSERT INTO tc_allowed_roles (guild_id, role_id) VALUES (?, ?)",
                (guild_id, role_id),
            )
            await db.commit()
        return True
    except sqlite3.IntegrityError:
        return False


async def _remove_allowed_roles(guild_id: int, role_ids: list[int]) -> int:
    placeholders = ",".join("?" * len(role_ids))
    async with aiosqlite.connect(_DB_PATH) as db:
        cur = await db.execute(
            f"DELETE FROM tc_allowed_roles WHERE guild_id = ? AND role_id IN ({placeholders})",
            [guild_id, *role_ids],
        )
        await db.commit()
        return cur.rowcount


async def _create_call(
    call_id: str,
    guild_id: int,
    owner_id: int,
    channel_id: int,
    call_name: str,
    user_limit: int,
    duration_minutes: int,
) -> dict[str, Any]:
    now     = datetime.now(tz=timezone.utc)
    expires = now + timedelta(minutes=duration_minutes)
    record  = {
        "call_id":    call_id,
        "guild_id":   guild_id,
        "owner_id":   owner_id,
        "channel_id": channel_id,
        "call_name":  call_name,
        "user_limit": user_limit,
        "is_private": 0,
        "created_at": now.isoformat(),
        "expires_at": expires.isoformat(),
        "extensions": 0,
    }
    async with aiosqlite.connect(_DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO tc_calls
                (call_id, guild_id, owner_id, channel_id, call_name, user_limit, is_private, created_at, expires_at, extensions)
            VALUES
                (:call_id,:guild_id,:owner_id,:channel_id,:call_name,:user_limit,:is_private,:created_at,:expires_at,:extensions)
            """,
            record,
        )
        await db.commit()
    return record


async def _get_call(call_id: str) -> dict[str, Any] | None:
    async with aiosqlite.connect(_DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM tc_calls WHERE call_id = ?", (call_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def _get_call_by_channel(channel_id: int) -> dict[str, Any] | None:
    async with aiosqlite.connect(_DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM tc_calls WHERE channel_id = ?", (channel_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def _extend_call(call_id: str, extra: int) -> dict[str, Any] | None:
    record = await _get_call(call_id)
    if record is None:
        return None
    new_expires = datetime.fromisoformat(record["expires_at"]) + timedelta(minutes=extra)
    async with aiosqlite.connect(_DB_PATH) as db:
        await db.execute(
            "UPDATE tc_calls SET expires_at = ?, extensions = extensions + 1 WHERE call_id = ?",
            (new_expires.isoformat(), call_id),
        )
        await db.commit()
    record["expires_at"] = new_expires.isoformat()
    record["extensions"] += 1
    return record


async def _set_call_privacy(call_id: str, is_private: bool) -> None:
    async with aiosqlite.connect(_DB_PATH) as db:
        await db.execute(
            "UPDATE tc_calls SET is_private = ? WHERE call_id = ?",
            (1 if is_private else 0, call_id),
        )
        await db.commit()


async def _set_call_limit(call_id: str, user_limit: int) -> None:
    async with aiosqlite.connect(_DB_PATH) as db:
        await db.execute(
            "UPDATE tc_calls SET user_limit = ? WHERE call_id = ?",
            (user_limit, call_id),
        )
        await db.commit()


async def _set_call_name(call_id: str, name: str) -> None:
    async with aiosqlite.connect(_DB_PATH) as db:
        await db.execute(
            "UPDATE tc_calls SET call_name = ? WHERE call_id = ?",
            (name, call_id),
        )
        await db.commit()


async def _add_allowed_member(call_id: str, member_id: int) -> bool:
    try:
        async with aiosqlite.connect(_DB_PATH) as db:
            await db.execute(
                "INSERT INTO tc_allowed_members (call_id, member_id) VALUES (?, ?)",
                (call_id, member_id),
            )
            await db.commit()
        return True
    except sqlite3.IntegrityError:
        return False


async def _remove_allowed_member(call_id: str, member_id: int) -> bool:
    async with aiosqlite.connect(_DB_PATH) as db:
        cur = await db.execute(
            "DELETE FROM tc_allowed_members WHERE call_id = ? AND member_id = ?",
            (call_id, member_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def _get_allowed_members(call_id: str) -> list[int]:
    async with aiosqlite.connect(_DB_PATH) as db:
        async with db.execute(
            "SELECT member_id FROM tc_allowed_members WHERE call_id = ?", (call_id,)
        ) as cur:
            return [r[0] for r in await cur.fetchall()]


async def _add_banned_member(call_id: str, member_id: int) -> bool:
    try:
        async with aiosqlite.connect(_DB_PATH) as db:
            await db.execute(
                "INSERT INTO tc_banned_members (call_id, member_id) VALUES (?, ?)",
                (call_id, member_id),
            )
            await db.commit()
        return True
    except sqlite3.IntegrityError:
        return False


async def _remove_banned_member(call_id: str, member_id: int) -> bool:
    async with aiosqlite.connect(_DB_PATH) as db:
        cur = await db.execute(
            "DELETE FROM tc_banned_members WHERE call_id = ? AND member_id = ?",
            (call_id, member_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def _get_banned_members(call_id: str) -> list[int]:
    async with aiosqlite.connect(_DB_PATH) as db:
        async with db.execute(
            "SELECT member_id FROM tc_banned_members WHERE call_id = ?", (call_id,)
        ) as cur:
            return [r[0] for r in await cur.fetchall()]


async def _delete_call(call_id: str) -> bool:
    async with aiosqlite.connect(_DB_PATH) as db:
        cur = await db.execute("DELETE FROM tc_calls WHERE call_id = ?", (call_id,))
        await db.execute("DELETE FROM tc_allowed_members WHERE call_id = ?", (call_id,))
        await db.execute("DELETE FROM tc_banned_members WHERE call_id = ?", (call_id,))
        await db.commit()
        return cur.rowcount > 0


async def _add_log(
    guild_id: int,
    user_id: int,
    action: str,
    target_id: str | None = None,
    detail: str | None = None,
) -> None:
    async with aiosqlite.connect(_DB_PATH) as db:
        await db.execute(
            "INSERT INTO tc_logs (guild_id, user_id, action, target_id, detail, created_at) VALUES (?,?,?,?,?,?)",
            (guild_id, user_id, action, target_id, detail, datetime.now(tz=timezone.utc).isoformat()),
        )
        await db.commit()

# ---------------------------------------------------------------------------
# Validadores e utilitarios
# ---------------------------------------------------------------------------

_INVALID_CHARS = re.compile(r"[^\w\s\-]", re.UNICODE)


def _sanitize_name(raw: str) -> str:
    return _INVALID_CHARS.sub("", raw).strip()[:32]


def _validate_name(name: str) -> str | None:
    if len(name) < 3:
        return "O nome deve ter pelo menos **3 caracteres**."
    if len(name) > 32:
        return "O nome não pode ultrapassar **32 caracteres**."
    return None


def _validate_limit(raw: str) -> tuple[int | None, str | None]:
    try:
        v = int(raw)
    except ValueError:
        return None, "O limite deve ser um **número inteiro**."
    if v < 2:
        return None, "O limite mínimo é **2 pessoas**."
    if v > 99:
        return None, "O limite máximo é **99 pessoas**."
    return v, None


def _validate_duration(raw: str, max_min: int) -> tuple[int | None, str | None]:
    try:
        v = int(raw)
    except ValueError:
        return None, "A duração deve ser um **número inteiro** de minutos."
    if v < 1:
        return None, "A duração mínima é **1 minuto**."
    if v > max_min:
        return None, f"A duração máxima permitida é **{max_min} minutos**."
    return v, None


def _resolve_role(guild: discord.Guild, raw: str) -> discord.Role | None:
    raw = raw.strip().lstrip("<@&").rstrip(">")
    if raw.isdigit():
        return guild.get_role(int(raw))
    for role in guild.roles:
        if role.name.lower() == raw.lower():
            return role
    return None


def _generate_id() -> str:
    return uuid.uuid4().hex[:12].upper()


async def _member_can_create(bot: Any, member: discord.Member) -> bool:
    if member.guild_permissions.administrator or member.guild_permissions.manage_roles:
        return True
    allowed = await _get_allowed_roles(member.guild.id)
    return bool({r.id for r in member.roles}.intersection(allowed))


async def _create_voice_channel_in_cfg(
    guild: discord.Guild,
    bot: Any,
    name: str,
    user_limit: int,
    owner: discord.Member,
    reason: str,
) -> discord.VoiceChannel:
    cfg         = _cfg(bot, guild.id)
    category_id = cfg.get("category_id")
    category    = None
    if category_id:
        category = guild.get_channel(category_id)
        if not isinstance(category, discord.CategoryChannel):
            category = None

    overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(
            view_channel=True,
            connect=True,
        ),
        owner: discord.PermissionOverwrite(
            view_channel=True,
            connect=True,
            send_messages=True,
        ),
    }

    bot_member = guild.me
    if bot_member:
        overwrites[bot_member] = discord.PermissionOverwrite(
            view_channel=True,
            connect=True,
            send_messages=True,
            manage_channels=True,
            move_members=True,
        )

    vc = await guild.create_voice_channel(
        name=name,
        user_limit=user_limit,
        category=category,
        overwrites=overwrites,
        reason=reason,
    )

    return vc


async def _apply_channel_privacy(
    channel: discord.VoiceChannel,
    is_private: bool,
    owner: discord.Member,
    allowed_member_ids: list[int],
    guild: discord.Guild,
) -> None:
    if is_private:
        await channel.set_permissions(
            guild.default_role,
            connect=False,
            view_channel=True,
            reason="Call definida como privada",
        )
        await channel.set_permissions(
            owner,
            connect=True,
            view_channel=True,
            reason="Dono da call",
        )
        for mid in allowed_member_ids:
            m = guild.get_member(mid)
            if m:
                await channel.set_permissions(
                    m,
                    connect=True,
                    view_channel=True,
                    reason="Membro permitido na call privada",
                )
    else:
        await channel.set_permissions(
            guild.default_role,
            connect=True,
            view_channel=True,
            reason="Call definida como pública",
        )

# ---------------------------------------------------------------------------
# Paleta de cores
# ---------------------------------------------------------------------------

_COLOR_ENABLED  = 0x57F287
_COLOR_DISABLED = 0xED4245
_COLOR_INFO     = 0x5865F2
_COLOR_WARNING  = 0xFEE75C
_COLOR_LOG      = 0x2B2D31
_COLOR_CALL     = 0x57F287
_COLOR_EXPIRED  = 0xED4245
_COLOR_PANEL    = 0x2B2D31

# ---------------------------------------------------------------------------
# Construtores de embed
# ---------------------------------------------------------------------------

def _build_main_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    enabled     = bool(cfg.get("enabled", False))
    status_text = "Ativado" if enabled else "Desativado"
    max_dur     = cfg.get("max_duration", 15)

    embed = discord.Embed(
        title="Call Temporária - Configurações",
        color=_COLOR_ENABLED if enabled else _COLOR_DISABLED,
    )
    embed.description = (
        
    )
    embed.add_field(name="Estado do Sistema", value=f"{status_text}", inline=True)
    embed.add_field(name="Duração Máxima",    value=f"{max_dur} minutos", inline=True)

    log_ch_id = cfg.get("log_channel_id")
    if log_ch_id:
        ch      = guild.get_channel(log_ch_id)
        log_val = ch.mention if ch else f"`ID: {log_ch_id}`"
    else:
        log_val = "Não configurado"
    embed.add_field(name="Canal de Logs", value=log_val, inline=True)

    cat_id = cfg.get("category_id")
    if cat_id:
        cat     = guild.get_channel(cat_id)
        cat_val = f"`{cat.name}`" if cat else f"`ID: {cat_id}`"
    else:
        cat_val = "`Sem categoria (fundo do servidor)`"
    embed.add_field(name="Categoria das Calls", value=cat_val, inline=False)

    embed.add_field(
        name="Observações",
        value=(
            "Membros autorizados podem criar canais de voz com duração e "
            "limite de pessoas definidos. O canal é removido automaticamente ao expirar."
        ),
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text=f"{guild.name}  |  ID: {guild.id}",
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


async def _build_roles_embed(guild: discord.Guild, bot: Any) -> discord.Embed:
    role_ids = await _get_allowed_roles(guild.id)
    embed    = discord.Embed(title="Cargos com Acesso - Call Temporária", color=_COLOR_INFO)

    if role_ids:
        lines = []
        for rid in role_ids:
            role = guild.get_role(rid)
            lines.append(f"{role.mention}  `{role.id}`" if role else f"`ID removido: {rid}`")
        embed.description = "\n".join(lines)
        embed.set_footer(
            text=f"{len(role_ids)} cargo(s) autorizado(s)",
            icon_url=guild.icon.url if guild.icon else None,
        )
    else:
        embed.description = (
            "Nenhum cargo configurado.\n\n"
            "Qualquer membro com a permissão **Gerenciar Cargos** pode criar calls temporárias."
        )
        embed.set_footer(
            text="Adicione cargos para restringir o acesso",
            icon_url=guild.icon.url if guild.icon else None,
        )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    return embed


def _build_call_embed(
    call: dict[str, Any],
    guild: discord.Guild,
    creator: discord.Member | None,
    connected: int = 0,
) -> discord.Embed:
    exp_ts    = int(datetime.fromisoformat(call["expires_at"]).replace(tzinfo=timezone.utc).timestamp())
    cre_ts    = int(datetime.fromisoformat(call["created_at"]).replace(tzinfo=timezone.utc).timestamp())
    limit_str = str(call["user_limit"]) if call["user_limit"] else "Sem limite"
    ext_count = call.get("extensions", 0)
    privacy   = "Privada" if call.get("is_private") else "Pública"

    vc         = guild.get_channel(call["channel_id"])
    voice_link = f"[**{call['call_name']}**](https://discord.com/channels/{guild.id}/{call['channel_id']})" if vc else f"`{call['call_name']}`"

    embed = discord.Embed(
        title=call["call_name"],
        description=f"Clique para entrar: {voice_link}",
        color=_COLOR_CALL,
    )

    if creator and creator.display_avatar:
        embed.set_thumbnail(url=creator.display_avatar.url)

    if creator:
        embed.set_author(
            name=f"{creator.display_name} ({creator.name})",
            icon_url=creator.display_avatar.url if creator.display_avatar else None,
        )
    else:
        embed.set_author(name=f"ID: {call['owner_id']}")

    embed.add_field(name="Canal",      value=voice_link,        inline=True)
    embed.add_field(name="Limite",     value=f"`{limit_str}`",  inline=True)
    embed.add_field(name="Expira",     value=f"<t:{exp_ts}:R>", inline=True)
    embed.add_field(name="Conectados", value=f"`{connected}`",  inline=True)
    embed.add_field(name="Extensoes",  value=f"`{ext_count}`",  inline=True)
    embed.add_field(name="Privacidade",value=f"`{privacy}`",    inline=True)
    embed.add_field(name="Criada em",  value=f"<t:{cre_ts}:F>", inline=True)

    embed.set_footer(
        text=f"{guild.name}  |  ID da Call: {call['call_id']}  |  <t:{cre_ts}:d>",
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


def _build_call_expired_embed(
    call: dict[str, Any],
    guild: discord.Guild,
    creator: discord.Member | None = None,
) -> discord.Embed:
    embed = discord.Embed(
        title=f"Call Encerrada - {call['call_name']}",
        description="Este canal de voz foi removido.",
        color=_COLOR_EXPIRED,
    )
    if creator:
        embed.set_author(
            name=f"{creator.display_name} ({creator.name})",
            icon_url=creator.display_avatar.url if creator.display_avatar else None,
        )
    embed.add_field(name="ID da Call", value=f"`{call['call_id']}`", inline=True)
    embed.set_footer(
        text=f"{guild.name}  |  Call Temporária",
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


def _build_log_embed(
    action: str,
    user: discord.Member,
    call: dict | None = None,
    detail: str | None = None,
) -> discord.Embed:
    labels = {
        "call_created":     "Call Criada",
        "call_deleted":     "Call Encerrada Manualmente",
        "call_expired":     "Call Expirada",
        "call_extended":    "Tempo Estendido",
        "call_private":     "Call Definida como Privada",
        "call_public":      "Call Definida como Pública",
        "call_limit_set":   "Limite da Call Alterado",
        "call_name_set":    "Nome da Call Alterado",
        "member_allowed":   "Membro Permitido na Call",
        "member_removed":   "Acesso de Membro Removido",
        "member_kicked":    "Membro Desconectado da Call",
        "member_banned":    "Membro Banido da Call",
        "member_unbanned":  "Membro Desbanido da Call",
        "system_enabled":   "Sistema Ativado",
        "system_disabled":  "Sistema Desativado",
        "role_added":       "Cargo Autorizado Adicionado",
        "role_removed":     "Cargo Autorizado Removido",
        "config_reset":     "Configuração Reiniciada",
        "log_configured":   "Canal de Logs Configurado",
        "duration_set":     "Duração Máxima Atualizada",
        "category_set":     "Categoria das Calls Atualizada",
        "category_cleared": "Categoria das Calls Removida",
        "call_owner_left":  "Call Encerrada (Dono Saiu)",
    }
    color_map = {
        "call_created":     _COLOR_ENABLED,
        "call_deleted":     _COLOR_DISABLED,
        "call_expired":     _COLOR_WARNING,
        "call_extended":    _COLOR_INFO,
        "call_private":     _COLOR_WARNING,
        "call_public":      _COLOR_ENABLED,
        "call_limit_set":   _COLOR_INFO,
        "call_name_set":    _COLOR_INFO,
        "member_allowed":   _COLOR_ENABLED,
        "member_removed":   _COLOR_WARNING,
        "member_kicked":    _COLOR_WARNING,
        "member_banned":    _COLOR_DISABLED,
        "member_unbanned":  _COLOR_ENABLED,
        "system_enabled":   _COLOR_ENABLED,
        "system_disabled":  _COLOR_DISABLED,
        "role_added":       _COLOR_INFO,
        "role_removed":     _COLOR_WARNING,
        "config_reset":     _COLOR_DISABLED,
        "log_configured":   _COLOR_INFO,
        "duration_set":     _COLOR_INFO,
        "category_set":     _COLOR_INFO,
        "category_cleared": _COLOR_WARNING,
        "call_owner_left":  _COLOR_DISABLED,
    }
    embed = discord.Embed(
        title=labels.get(action, action),
        color=color_map.get(action, _COLOR_LOG),
        timestamp=datetime.now(tz=timezone.utc),
    )

    embed.set_author(
        name=f"{user.display_name} ({user.name})",
        icon_url=user.display_avatar.url if user.display_avatar else None,
    )

    if user.display_avatar:
        embed.set_thumbnail(url=user.display_avatar.url)

    embed.add_field(name="Executado por", value=user.mention, inline=True)

    if call:
        guild = user.guild
        vc    = guild.get_channel(call["channel_id"]) if "channel_id" in call else None
        if vc:
            call_val = f"[{call.get('call_name', '-')}](https://discord.com/channels/{guild.id}/{vc.id})"
        else:
            call_val = f"`{call.get('call_name', '-')}`"
        embed.add_field(name="Call",       value=call_val,                          inline=True)
        embed.add_field(name="ID da Call", value=f"`{call.get('call_id', '-')}`",   inline=True)

    if detail:
        embed.add_field(name="Detalhe", value=detail, inline=False)

    embed.set_footer(
        text=f"{user.guild.name}  |  ID: {user.id}",
        icon_url=user.guild.icon.url if user.guild.icon else None,
    )
    return embed


async def _send_log(guild: discord.Guild, bot: Any, embed: discord.Embed) -> None:
    cfg       = _cfg(bot, guild.id)
    log_ch_id = cfg.get("log_channel_id")
    if not log_ch_id:
        return
    ch = guild.get_channel(log_ch_id)
    if ch and isinstance(ch, discord.TextChannel):
        try:
            await ch.send(embed=embed)
        except discord.HTTPException:
            pass

# ---------------------------------------------------------------------------
# Painel da call no canal de voz — embed + dropdown
# ---------------------------------------------------------------------------

def _build_channel_panel_embed(
    call: dict[str, Any],
    guild: discord.Guild,
    owner: discord.Member | None,
) -> discord.Embed:
    privacy_line = "Privada" if call.get("is_private") else "Pública"
    limit_val    = str(call["user_limit"]) if call["user_limit"] else "Sem limite"

    if owner:
        owner_mention = owner.mention
    else:
        owner_mention = f"<@{call['owner_id']}>"

    description_lines = [
        f"**Painel de Canais Privados** | {owner_mention}",
        "",
        "Selecione abaixo para gerenciar sua call.",
        "",
        "**Edição**",
        "Deixar privada.",
        "Deixar pública.",
        "Alterar limite.",
        "Alterar nome.",
        "",
        "**Gerenciamento**",
        "Permitir alguém.",
        "Remover acesso.",
        "Desconectar alguém.",
        "Banir alguém.",
        "Desbanir alguém.",
        "",
        f"Privacidade atual: `{privacy_line}` | Limite atual: `{limit_val}`",
    ]

    embed = discord.Embed(
        description="\n".join(description_lines),
        color=_COLOR_PANEL,
    )

    if owner and owner.display_avatar:
        embed.set_thumbnail(url=owner.display_avatar.url)

    embed.set_footer(
        text=f"ID da Call: {call['call_id']}  |  Apenas o dono pode usar este painel",
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


# ---------------------------------------------------------------------------
# Modais usados pelo painel da call
# ---------------------------------------------------------------------------

class _ChangeNameModal(discord.ui.Modal, title="Alterar Nome do Canal"):
    name_input: discord.ui.TextInput = discord.ui.TextInput(
        label="Novo nome do canal",
        placeholder="Entre 3 e 32 caracteres",
        min_length=3,
        max_length=32,
        style=discord.TextStyle.short,
    )

    def __init__(self, call_id: str, bot: Any, panel_view: "_CallPanelView") -> None:
        super().__init__()
        self.call_id    = call_id
        self.bot        = bot
        self.panel_view = panel_view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        name = _sanitize_name(self.name_input.value)
        if err := _validate_name(name):
            await interaction.response.send_message(err, ephemeral=True)
            return

        call = await _get_call(self.call_id)
        if call is None:
            await interaction.response.send_message("Esta call já não existe.", ephemeral=True)
            return

        await _set_call_name(self.call_id, name)
        ch = interaction.guild.get_channel(call["channel_id"])
        if ch:
            try:
                await ch.edit(name=name, reason="Nome alterado pelo dono da call")
            except discord.HTTPException:
                pass

        await _add_log(interaction.guild.id, interaction.user.id, "call_name_set", self.call_id, name)
        await _send_log(interaction.guild, self.bot, _build_log_embed("call_name_set", interaction.user, call, name))

        call["call_name"] = name
        owner = interaction.guild.get_member(call["owner_id"])
        new_embed = _build_channel_panel_embed(call, interaction.guild, owner)

        # Atualiza o painel via referencia direta da view
        await self.panel_view._safe_edit_panel(embed=new_embed)
        await interaction.response.send_message(f"Nome alterado para **{name}** com sucesso.", ephemeral=True)


class _ChangeLimitModal(discord.ui.Modal, title="Alterar Limite de Pessoas"):
    limit_input: discord.ui.TextInput = discord.ui.TextInput(
        label="Novo limite de pessoas",
        placeholder="Minimo 2, maximo 99  (ex: 10)",
        min_length=1,
        max_length=3,
        style=discord.TextStyle.short,
    )

    def __init__(self, call_id: str, bot: Any, panel_view: "_CallPanelView") -> None:
        super().__init__()
        self.call_id    = call_id
        self.bot        = bot
        self.panel_view = panel_view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        user_limit, err = _validate_limit(self.limit_input.value)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return

        call = await _get_call(self.call_id)
        if call is None:
            await interaction.response.send_message("Esta call já não existe.", ephemeral=True)
            return

        await _set_call_limit(self.call_id, user_limit)
        ch = interaction.guild.get_channel(call["channel_id"])
        if ch:
            try:
                await ch.edit(user_limit=user_limit, reason="Limite alterado pelo dono da call")
            except discord.HTTPException:
                pass

        await _add_log(interaction.guild.id, interaction.user.id, "call_limit_set", self.call_id, str(user_limit))
        await _send_log(interaction.guild, self.bot, _build_log_embed("call_limit_set", interaction.user, call, f"Novo limite: {user_limit}"))

        call["user_limit"] = user_limit
        owner = interaction.guild.get_member(call["owner_id"])
        new_embed = _build_channel_panel_embed(call, interaction.guild, owner)

        # Atualiza o painel via referencia direta da view
        await self.panel_view._safe_edit_panel(embed=new_embed)
        await interaction.response.send_message(f"Limite alterado para **{user_limit} pessoas** com sucesso.", ephemeral=True)


# ---------------------------------------------------------------------------
# Select de membros para acoes do painel  ← CORRIGIDO
# ---------------------------------------------------------------------------

class _MemberSelectForAction(discord.ui.UserSelect):
    """
    Select genérico de membro reutilizável.

    CORREÇÃO: removido o self.view.stop() após cada ação para evitar
    que a view pai (_CallPanelView) perca o dropdown. A edição do painel
    é feita via referência direta (panel_view) garantindo persistência.
    """

    def __init__(
        self,
        call_id: str,
        bot: Any,
        panel_view: "_CallPanelView",
        action: str,
        placeholder: str,
    ) -> None:
        super().__init__(placeholder=placeholder, min_values=1, max_values=1)
        self.call_id    = call_id
        self.bot        = bot
        self.panel_view = panel_view
        self.action     = action

    async def callback(self, interaction: discord.Interaction) -> None:
        target: discord.Member = self.values[0]
        call = await _get_call(self.call_id)
        if call is None:
            await interaction.response.send_message("Esta call já não existe.", ephemeral=True)
            # Para esta view temporária mas NÃO para a panel_view principal
            if self.view:
                self.view.stop()
            return

        guild = interaction.guild
        ch    = guild.get_channel(call["channel_id"])

        # --- Permitir alguem ---
        if self.action == "allow":
            if target.id == call["owner_id"]:
                await interaction.response.send_message("O dono da call já tem acesso.", ephemeral=True)
                if self.view:
                    self.view.stop()
                return
            await _add_allowed_member(self.call_id, target.id)
            if ch and call.get("is_private"):
                try:
                    await ch.set_permissions(target, connect=True, view_channel=True, reason="Membro permitido pelo dono da call")
                except discord.HTTPException:
                    pass
            await _add_log(guild.id, interaction.user.id, "member_allowed", self.call_id, str(target.id))
            await _send_log(guild, self.bot, _build_log_embed("member_allowed", interaction.user, call, target.mention))
            await interaction.response.send_message(f"{target.mention} agora pode entrar na call.", ephemeral=True)

        # --- Remover acesso ---
        elif self.action == "remove_access":
            removed = await _remove_allowed_member(self.call_id, target.id)
            if ch and call.get("is_private"):
                try:
                    await ch.set_permissions(target, overwrite=None, reason="Acesso removido pelo dono da call")
                except discord.HTTPException:
                    pass
                if ch and target in ch.members:
                    try:
                        await target.move_to(None, reason="Acesso removido - desconectado")
                    except discord.HTTPException:
                        pass
            if removed:
                await _add_log(guild.id, interaction.user.id, "member_removed", self.call_id, str(target.id))
                await _send_log(guild, self.bot, _build_log_embed("member_removed", interaction.user, call, target.mention))
                await interaction.response.send_message(f"Acesso de {target.mention} removido.", ephemeral=True)
            else:
                await interaction.response.send_message(f"{target.mention} não estava na lista de permitidos.", ephemeral=True)

        # --- Desconectar alguem ---
        elif self.action == "kick":
            if ch is None or target not in ch.members:
                await interaction.response.send_message(f"{target.mention} não está no canal de voz.", ephemeral=True)
                if self.view:
                    self.view.stop()
                return
            if target.id == call["owner_id"]:
                await interaction.response.send_message("Você não pode desconectar o dono da call.", ephemeral=True)
                if self.view:
                    self.view.stop()
                return
            try:
                await target.move_to(None, reason="Desconectado pelo dono da call")
                await _add_log(guild.id, interaction.user.id, "member_kicked", self.call_id, str(target.id))
                await _send_log(guild, self.bot, _build_log_embed("member_kicked", interaction.user, call, target.mention))
                await interaction.response.send_message(f"{target.mention} foi desconectado da call.", ephemeral=True)
            except discord.Forbidden:
                await interaction.response.send_message("Sem permissão para desconectar este membro.", ephemeral=True)

        # --- Banir da call ---
        elif self.action == "ban":
            if target.id == call["owner_id"]:
                await interaction.response.send_message("Você não pode banir o dono da call.", ephemeral=True)
                if self.view:
                    self.view.stop()
                return
            await _add_banned_member(self.call_id, target.id)
            await _remove_allowed_member(self.call_id, target.id)
            if ch:
                try:
                    await ch.set_permissions(target, connect=False, view_channel=False, reason="Banido pelo dono da call")
                except discord.HTTPException:
                    pass
                if target in ch.members:
                    try:
                        await target.move_to(None, reason="Banido da call")
                    except discord.HTTPException:
                        pass
            await _add_log(guild.id, interaction.user.id, "member_banned", self.call_id, str(target.id))
            await _send_log(guild, self.bot, _build_log_embed("member_banned", interaction.user, call, target.mention))
            await interaction.response.send_message(f"{target.mention} foi banido desta call.", ephemeral=True)

        # --- Desbanir da call ---
        elif self.action == "unban":
            banned = await _get_banned_members(self.call_id)
            if target.id not in banned:
                await interaction.response.send_message(f"{target.mention} não está banido desta call.", ephemeral=True)
                if self.view:
                    self.view.stop()
                return
            await _remove_banned_member(self.call_id, target.id)
            if ch:
                try:
                    await ch.set_permissions(target, overwrite=None, reason="Desbanido pelo dono da call")
                except discord.HTTPException:
                    pass
            await _add_log(guild.id, interaction.user.id, "member_unbanned", self.call_id, str(target.id))
            await _send_log(guild, self.bot, _build_log_embed("member_unbanned", interaction.user, call, target.mention))
            await interaction.response.send_message(f"{target.mention} foi desbanido desta call.", ephemeral=True)

        # Para apenas a view temporária do select, nunca a panel_view principal
        if self.view:
            self.view.stop()

        # Reagenda o reset do dropdown no painel principal para que ele
        # fique disponivel novamente apos a acao
        await self.panel_view._reset_and_refresh_panel()


class _MemberSelectView(discord.ui.View):
    """
    View temporária que contém apenas o UserSelect de membro.
    Não interfere no ciclo de vida da _CallPanelView principal.
    """

    def __init__(
        self,
        call_id: str,
        bot: Any,
        panel_view: "_CallPanelView",
        action: str,
        placeholder: str,
    ) -> None:
        super().__init__(timeout=60)
        self.add_item(_MemberSelectForAction(call_id, bot, panel_view, action, placeholder))


# ---------------------------------------------------------------------------
# Dropdown do painel da call  ← CORRIGIDO
# ---------------------------------------------------------------------------

_PANEL_OPTIONS = [
    discord.SelectOption(label="Deixar privada",     value="private",       description="Bloqueia a entrada de novos membros."),
    discord.SelectOption(label="Deixar pública",     value="public",        description="Permite que qualquer membro entre."),
    discord.SelectOption(label="Alterar limite",     value="limit",         description="Define o número máximo de pessoas."),
    discord.SelectOption(label="Alterar nome",       value="name",          description="Muda o nome do canal de voz."),
    discord.SelectOption(label="Permitir alguém",    value="allow",         description="Autoriza um membro a entrar (call privada)."),
    discord.SelectOption(label="Remover acesso",     value="remove_access", description="Remove a permissão de um membro."),
    discord.SelectOption(label="Desconectar alguém", value="kick",          description="Remove alguém do canal de voz."),
    discord.SelectOption(label="Banir alguém",       value="ban",           description="Impede um membro de entrar na call."),
    discord.SelectOption(label="Desbanir alguém",    value="unban",         description="Remove o banimento de um membro."),
]


class _CallPanelDropdown(discord.ui.Select):
    def __init__(self, call_id: str, bot: Any) -> None:
        super().__init__(
            placeholder="Selecione uma opção",
            min_values=1,
            max_values=1,
            options=_PANEL_OPTIONS,
            row=0,
        )
        self.call_id = call_id
        self.bot     = bot

    async def callback(self, interaction: discord.Interaction) -> None:
        # self.view e sempre a _CallPanelView (view principal)
        panel_view: _CallPanelView = self.view  # type: ignore[assignment]

        call = await _get_call(self.call_id)
        if call is None:
            await interaction.response.send_message("Esta call já não existe.", ephemeral=True)
            return

        is_owner = (
            interaction.user.id == call["owner_id"]
            or interaction.user.guild_permissions.administrator
        )
        if not is_owner:
            await interaction.response.send_message(
                "Apenas o dono da call pode usar este painel.", ephemeral=True
            )
            # Reseta o select sem remover o dropdown da view
            await panel_view._reset_and_refresh_panel()
            return

        action = self.values[0]
        guild  = interaction.guild
        ch     = guild.get_channel(call["channel_id"])
        owner  = guild.get_member(call["owner_id"])

        # --- Deixar privada ---
        if action == "private":
            if call.get("is_private"):
                await interaction.response.send_message("A call já está privada.", ephemeral=True)
                await panel_view._reset_and_refresh_panel()
            else:
                allowed_ids = await _get_allowed_members(self.call_id)
                await _set_call_privacy(self.call_id, True)
                if ch and owner:
                    await _apply_channel_privacy(ch, True, owner, allowed_ids, guild)
                await _add_log(guild.id, interaction.user.id, "call_private", self.call_id)
                await _send_log(guild, self.bot, _build_log_embed("call_private", interaction.user, call))
                call["is_private"] = 1
                new_embed = _build_channel_panel_embed(call, guild, owner)
                panel_view._rebuild_dropdown()
                await interaction.response.edit_message(embed=new_embed, view=panel_view)
                await interaction.followup.send("Call definida como **privada**.", ephemeral=True)

        # --- Deixar pública ---
        elif action == "public":
            if not call.get("is_private"):
                await interaction.response.send_message("A call já está pública.", ephemeral=True)
                await panel_view._reset_and_refresh_panel()
            else:
                await _set_call_privacy(self.call_id, False)
                if ch and owner:
                    await _apply_channel_privacy(ch, False, owner, [], guild)
                await _add_log(guild.id, interaction.user.id, "call_public", self.call_id)
                await _send_log(guild, self.bot, _build_log_embed("call_public", interaction.user, call))
                call["is_private"] = 0
                new_embed = _build_channel_panel_embed(call, guild, owner)
                panel_view._rebuild_dropdown()
                await interaction.response.edit_message(embed=new_embed, view=panel_view)
                await interaction.followup.send("Call definida como **pública**.", ephemeral=True)

        # --- Alterar limite ---
        elif action == "limit":
            await interaction.response.send_modal(
                _ChangeLimitModal(self.call_id, self.bot, panel_view)
            )

        # --- Alterar nome ---
        elif action == "name":
            await interaction.response.send_modal(
                _ChangeNameModal(self.call_id, self.bot, panel_view)
            )

        # --- Ações de membro: envia select temporário e reseta dropdown ---
        elif action in ("allow", "remove_access", "kick", "ban", "unban"):
            placeholders = {
                "allow":         "Selecione um membro para permitir...",
                "remove_access": "Selecione um membro para remover acesso...",
                "kick":          "Selecione um membro para desconectar...",
                "ban":           "Selecione um membro para banir...",
                "unban":         "Selecione um membro para desbanir...",
            }
            messages = {
                "allow":         "Selecione o membro que deseja permitir na call:",
                "remove_access": "Selecione o membro cujo acesso deseja remover:",
                "kick":          "Selecione o membro que deseja desconectar:",
                "ban":           "Selecione o membro que deseja banir da call:",
                "unban":         "Selecione o membro que deseja desbanir:",
            }
            await interaction.response.send_message(
                messages[action],
                view=_MemberSelectView(
                    self.call_id,
                    self.bot,
                    panel_view,
                    action,
                    placeholders[action],
                ),
                ephemeral=True,
            )
            # Reseta o dropdown imediatamente para que fique disponivel
            # enquanto o usuario interage com o select efemero
            await panel_view._reset_and_refresh_panel()


class _CallPanelView(discord.ui.View):
    """
    View permanente enviada no chat do canal de voz.

    CORRECAO PRINCIPAL:
    - timeout=None garante que a view não expire nunca.
    - panel_message e armazenado na propria view para edicoes diretas.
    - _rebuild_dropdown recria apenas o Select sem parar a view.
    - _reset_and_refresh_panel faz rebuild + edit atomico.
    - _safe_edit_panel para edicoes de embed sem recriar o dropdown.
    """

    def __init__(self, call_id: str, bot: Any) -> None:
        super().__init__(timeout=None)
        self.call_id       = call_id
        self.bot           = bot
        self.panel_message: discord.Message | None = None
        self._dropdown     = _CallPanelDropdown(call_id, bot)
        self.add_item(self._dropdown)

    def set_panel_message(self, message: discord.Message) -> None:
        """Chamado logo apos o painel ser enviado para guardar a referencia."""
        self.panel_message = message

    def _rebuild_dropdown(self) -> None:
        """Recria o dropdown preservando o estado da view. Não para a view."""
        self.remove_item(self._dropdown)
        self._dropdown = _CallPanelDropdown(self.call_id, self.bot)
        self.add_item(self._dropdown)

    async def _reset_and_refresh_panel(self) -> None:
        """
        Reconstroi o dropdown e edita a mensagem do painel.
        Usado apos acoes de membro (kick, ban, allow, etc.) para
        garantir que o select fique disponivel para o proximo uso.
        """
        self._rebuild_dropdown()
        if self.panel_message is not None:
            try:
                await self.panel_message.edit(view=self)
            except discord.HTTPException as e:
                print(f"[CallPanel] Falha ao reeditar painel: {e}")

    async def _safe_edit_panel(
        self,
        embed: discord.Embed | None = None,
    ) -> None:
        """
        Edita apenas o embed do painel sem recriar o dropdown.
        Usado pelos modais de nome e limite.
        """
        if self.panel_message is not None:
            try:
                await self.panel_message.edit(
                    embed=embed if embed is not None else discord.utils.MISSING,
                    view=self,
                )
            except discord.HTTPException as e:
                print(f"[CallPanel] Falha ao editar embed do painel: {e}")


# ---------------------------------------------------------------------------
# Painel de controlo da call (botoes)
# ---------------------------------------------------------------------------

class _CallControlView(discord.ui.View):
    def __init__(self, call_id: str, bot: Any) -> None:
        super().__init__(timeout=None)
        self.call_id = call_id
        self.bot     = bot

    def _is_owner(self, interaction: discord.Interaction, call: dict) -> bool:
        return (
            interaction.user.id == call["owner_id"]
            or interaction.user.guild_permissions.administrator
        )

    @discord.ui.button(
        label="Entrar na Call",
        style=discord.ButtonStyle.primary,
        custom_id="tc:join",
        row=0,
    )
    async def btn_join(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        call = await _get_call(self.call_id)
        if call is None:
            await interaction.response.send_message("Esta call já não existe.", ephemeral=True)
            return
        vc = interaction.guild.get_channel(call["channel_id"])
        if vc is None:
            await interaction.response.send_message("O canal de voz não foi encontrado.", ephemeral=True)
            return
        link = f"https://discord.com/channels/{interaction.guild.id}/{vc.id}"
        await interaction.response.send_message(
            f"Clique para entrar: [**{call['call_name']}**]({link})",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Estender +5 min",
        style=discord.ButtonStyle.success,
        custom_id="tc:extend",
        row=0,
    )
    async def btn_extend(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        call = await _get_call(self.call_id)
        if call is None:
            await interaction.response.send_message("Esta call já não existe.", ephemeral=True)
            return
        if not self._is_owner(interaction, call):
            await interaction.response.send_message(
                "Apenas o criador da call ou um administrador pode estender o tempo.", ephemeral=True
            )
            return
        cfg       = _cfg(self.bot, interaction.guild.id)
        max_dur   = cfg.get("max_duration", 15)
        expires   = datetime.fromisoformat(call["expires_at"]).replace(tzinfo=timezone.utc)
        now       = datetime.now(tz=timezone.utc)
        remaining = (expires - now).total_seconds() / 60
        if remaining + 5 > max_dur:
            await interaction.response.send_message(
                f"Não é possível estender. O limite máximo é **{max_dur} minutos** "
                f"e a call já tem **{remaining:.0f} minuto(s)** restantes.",
                ephemeral=True,
            )
            return
        updated = await _extend_call(self.call_id, 5)
        if updated is None:
            await interaction.response.send_message("Erro ao estender a call.", ephemeral=True)
            return
        await _add_log(interaction.guild.id, interaction.user.id, "call_extended", self.call_id, "+5 minutos")
        await _send_log(interaction.guild, self.bot, _build_log_embed("call_extended", interaction.user, updated, "+5 minutos"))
        ch        = interaction.guild.get_channel(call["channel_id"])
        connected = len(ch.members) if ch else 0
        creator   = interaction.guild.get_member(call["owner_id"])
        await interaction.response.edit_message(
            embed=_build_call_embed(updated, interaction.guild, creator, connected),
            view=self,
        )

    @discord.ui.button(
        label="Ver Detalhes",
        style=discord.ButtonStyle.secondary,
        custom_id="tc:details",
        row=0,
    )
    async def btn_details(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        call = await _get_call(self.call_id)
        if call is None:
            await interaction.response.send_message("Esta call já não existe.", ephemeral=True)
            return
        ch        = interaction.guild.get_channel(call["channel_id"])
        connected = len(ch.members) if ch else 0
        creator   = interaction.guild.get_member(call["owner_id"])
        await interaction.response.send_message(
            embed=_build_call_embed(call, interaction.guild, creator, connected),
            ephemeral=True,
        )

    @discord.ui.button(
        label="Encerrar Call",
        style=discord.ButtonStyle.danger,
        custom_id="tc:delete",
        row=1,
    )
    async def btn_delete(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        call = await _get_call(self.call_id)
        if call is None:
            await interaction.response.send_message("Esta call já não existe.", ephemeral=True)
            return
        if not self._is_owner(interaction, call):
            await interaction.response.send_message(
                "Apenas o criador da call ou um administrador pode encerra-la.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        creator = interaction.guild.get_member(call["owner_id"])
        await _close_call(call, interaction.user, interaction.guild, self.bot, reason="encerrada manualmente")
        await interaction.message.edit(
            embed=_build_call_expired_embed(call, interaction.guild, creator),
            view=None,
        )
        await interaction.followup.send("Call encerrada com sucesso.", ephemeral=True)
        self.stop()

# ---------------------------------------------------------------------------
# ConfigView — painel principal
# ---------------------------------------------------------------------------

class ConfigView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, *, guild_id: int | None = None) -> None:
        super().__init__(timeout=180)
        self.bot         = bot
        self.owner_id    = owner_id
        self.module_slug = module_slug
        self.guild_id    = guild_id

        cfg = _cfg(bot, guild_id) if guild_id else dict(DEFAULTS)
        # Row 0: Controle principal
        self.add_item(_ToggleButton(cfg["enabled"]))
        self.add_item(_HomeButton())
        self.add_item(_BackButton())

        # Row 1: Gerenciamento de cargos
        self.add_item(_AddRoleButton())
        self.add_item(_RemoveRoleButton())
        self.add_item(_ShowRolesButton())

        # Row 2: Configurações
        self.add_item(_SetLogsButton())
        self.add_item(_SetDurationButton())
        self.add_item(_SetCategoryButton())

        # Row 3: Ação perigosa (isolado)
        self.add_item(_ResetButton())


class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar Sistema" if active else "Ativar Sistema",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg            = _cfg(v.bot, interaction.guild_id)
        cfg["enabled"] = not cfg["enabled"]
        _save(v.bot)
        action = "system_enabled" if cfg["enabled"] else "system_disabled"
        await _add_log(interaction.guild.id, interaction.user.id, action)
        await _send_log(interaction.guild, v.bot, _build_log_embed(action, interaction.user))
        embed = _build_main_embed(interaction.guild, v.bot, cfg)
        view  = ConfigView(v.bot, v.owner_id, v.module_slug, guild_id=interaction.guild_id)
        await interaction.message.edit(embed=embed, view=view)


class _HomeButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Início", style=discord.ButtonStyle.success, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        cfg = _cfg(v.bot, interaction.guild_id)
        embed = _build_main_embed(interaction.guild, v.bot, cfg)
        view  = ConfigView(v.bot, v.owner_id, v.module_slug, guild_id=interaction.guild_id)
        await interaction.response.edit_message(embed=embed, view=view)


class _BackButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        # Voltar converte para o painel principal (sem histórico complexo)
        cfg = _cfg(v.bot, interaction.guild_id)
        embed = _build_main_embed(interaction.guild, v.bot, cfg)
        view  = ConfigView(v.bot, v.owner_id, v.module_slug, guild_id=interaction.guild_id)
        await interaction.response.edit_message(embed=embed, view=view)


class _AddRoleButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Adicionar Cargo", style=discord.ButtonStyle.primary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.send_message("Aguardando mencao no chat...", ephemeral=True)
        asyncio.create_task(_chat_add_role_flow(interaction, v.bot, interaction.message, v.owner_id))


class _RemoveRoleButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Remover Cargo", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        role_ids = await _get_allowed_roles(interaction.guild.id)
        if not role_ids:
            await interaction.response.send_message("Nenhum cargo autorizado cadastrado para remover.", ephemeral=True)
            return
        roles = [interaction.guild.get_role(rid) for rid in role_ids if interaction.guild.get_role(rid)]
        if not roles:
            await interaction.response.send_message(
                "Os cargos registados não foram encontrados neste servidor.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            "Selecione os cargos que deseja remover:",
            view=_RemoveRoleView(roles, interaction.message, v.bot, v.owner_id),
            ephemeral=True,
        )


class _ShowRolesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ver Cargos", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        embed = await _build_roles_embed(interaction.guild, v.bot)
        await interaction.response.send_message(embed=embed, ephemeral=True)


class _SetLogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.primary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Selecione o canal de texto onde os logs serao enviados:",
            view=_LogChannelView(interaction.message, v.bot, v.owner_id),
            ephemeral=True,
        )


class _SetDurationButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Duração Máxima", style=discord.ButtonStyle.primary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.send_modal(_SetDurationModal(interaction.message, v.bot, v.owner_id))


class _SetCategoryButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Categoria das Calls", style=discord.ButtonStyle.primary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        cfg     = _cfg(v.bot, interaction.guild.id)
        cat_id  = cfg.get("category_id")
        cat_set = cat_id is not None
        view_cat = _CategoryOptionsView(interaction.message, v.bot, v.owner_id, cat_set)
        await interaction.response.send_message(
            "Selecione uma categoria para os canais de voz ou remova a atual:",
            view=view_cat,
            ephemeral=True,
        )


class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configuração", style=discord.ButtonStyle.danger, row=3)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.send_message(
            "**Atenção:** Esta ação irá reiniciar todas as configurações do módulo para "
            "os valores padrão. Os canais de voz ativos **não** serão afetados, apenas "
            "as configurações salvas. Deseja continuar?",
            view=_ConfirmResetView(interaction.message, v.bot, v.owner_id),
            ephemeral=True,
        )

# ---------------------------------------------------------------------------
# Fluxo de adicionar cargo via chat
# ---------------------------------------------------------------------------

async def _chat_add_role_flow(
    interaction: discord.Interaction,
    bot: Any,
    panel_message: discord.Message,
    owner_id: int,
) -> None:
    guild  = interaction.guild
    author = interaction.user

    prompt = await interaction.channel.send(
        f"{author.mention} Mencione o cargo que deseja autorizar a usar `/pedir_call`.\n"
        f"-# Você tem **60 segundos**. Digite `cancelar` para desistir."
    )

    def check(m: discord.Message) -> bool:
        return m.author.id == author.id and m.channel.id == interaction.channel.id

    try:
        msg = await bot.wait_for("message", check=check, timeout=60.0)
    except asyncio.TimeoutError:
        await prompt.edit(content=f"{author.mention} Tempo esgotado. Nenhum cargo foi adicionado.")
        return

    try:
        await prompt.delete()
    except discord.HTTPException:
        pass

    if msg.content.strip().lower() == "cancelar":
        cancel_msg = await interaction.channel.send(f"{author.mention} Ação cancelada.")
        await asyncio.sleep(5)
        try:
            await cancel_msg.delete()
            await msg.delete()
        except discord.HTTPException:
            pass
        return

    role: discord.Role | None = msg.role_mentions[0] if msg.role_mentions else _resolve_role(guild, msg.content)

    try:
        await msg.delete()
    except discord.HTTPException:
        pass

    if role is None:
        err = await interaction.channel.send(
            f"{author.mention} Cargo não encontrado. Use `@cargo` ou o ID/nome exato."
        )
        await asyncio.sleep(6)
        try: await err.delete()
        except discord.HTTPException: pass
        return

    inserted = await _add_allowed_role(guild.id, role.id)
    if not inserted:
        err = await interaction.channel.send(
            f"{author.mention} O cargo {role.mention} já está na lista de autorizados."
        )
        await asyncio.sleep(6)
        try: await err.delete()
        except discord.HTTPException: pass
        return

    await _add_log(guild.id, author.id, "role_added", str(role.id), role.name)
    await _send_log(guild, bot, _build_log_embed("role_added", author, detail=f"{role.name} ({role.id})"))

    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    view  = ConfigView(bot, owner_id, "help_channels", guild_id=guild.id)
    await panel_message.edit(embed=embed, view=view)

    ok = await interaction.channel.send(f"{author.mention} Cargo {role.mention} adicionado com sucesso.")
    await asyncio.sleep(6)
    try: await ok.delete()
    except discord.HTTPException: pass

# ---------------------------------------------------------------------------
# Modal — Definir Duração Máxima
# ---------------------------------------------------------------------------

class _SetDurationModal(discord.ui.Modal, title="Definir Duração Máxima"):
    duration_input: discord.ui.TextInput = discord.ui.TextInput(
        label="Duração máxima em minutos",
        placeholder="Entre 1 e 1440  (ex: 60 para 1 hora)",
        min_length=1,
        max_length=4,
        style=discord.TextStyle.short,
    )

    def __init__(self, panel_message: discord.Message, bot: Any, owner_id: int) -> None:
        super().__init__()
        self.panel_message = panel_message
        self.bot           = bot
        self.owner_id      = owner_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            value = int(self.duration_input.value.strip())
            if not 1 <= value <= 1440:
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Valor inválido. Insira um número inteiro entre **1** e **1440**.", ephemeral=True
            )
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["max_duration"] = value
        _save(self.bot)
        await _add_log(interaction.guild.id, interaction.user.id, "duration_set", detail=f"{value} minutos")
        await _send_log(interaction.guild, self.bot, _build_log_embed("duration_set", interaction.user, detail=f"{value} minutos"))
        embed = _build_main_embed(interaction.guild, self.bot, cfg)
        view  = ConfigView(self.bot, self.owner_id, "help_channels", guild_id=interaction.guild.id)
        await self.panel_message.edit(embed=embed, view=view)
        await interaction.response.send_message(f"Duração máxima definida para **{value} minuto(s)**.", ephemeral=True)

# ---------------------------------------------------------------------------
# Modal — Criar Call (slash)
# ---------------------------------------------------------------------------

class _CreateCallModal(discord.ui.Modal, title="Criar Canal de Voz Temporário"):
    name_input: discord.ui.TextInput = discord.ui.TextInput(
        label="Nome do Canal",
        placeholder="Ex: Reunião Staff  (3 a 32 caracteres)",
        min_length=3,
        max_length=32,
        style=discord.TextStyle.short,
    )
    limit_input: discord.ui.TextInput = discord.ui.TextInput(
        label="Limite de Pessoas",
        placeholder="Mínimo 2, máximo 99  (ex: 5)",
        min_length=1,
        max_length=3,
        style=discord.TextStyle.short,
    )
    duration_input: discord.ui.TextInput = discord.ui.TextInput(
        label="Duração em Minutos",
        placeholder="Será preenchido automaticamente",
        min_length=1,
        max_length=4,
        style=discord.TextStyle.short,
    )

    def __init__(self, bot: Any, max_duration: int) -> None:
        super().__init__()
        self.bot          = bot
        self.max_duration = max_duration
        self.duration_input.placeholder = f"Entre 1 e {max_duration} minutos  (ex: {max_duration})"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)

        name = _sanitize_name(self.name_input.value)
        if err := _validate_name(name):
            await interaction.followup.send(err, ephemeral=True)
            return

        user_limit, err = _validate_limit(self.limit_input.value)
        if err:
            await interaction.followup.send(err, ephemeral=True)
            return

        duration, err = _validate_duration(self.duration_input.value, self.max_duration)
        if err:
            await interaction.followup.send(err, ephemeral=True)
            return

        guild  = interaction.guild
        owner  = guild.get_member(interaction.user.id) or interaction.user

        try:
            channel = await _create_voice_channel_in_cfg(
                guild, self.bot, name, user_limit, owner,
                reason=f"Call temporária criada por {interaction.user}",
            )
        except discord.Forbidden:
            await interaction.followup.send("Sem permissão para criar canais de voz neste servidor.", ephemeral=True)
            return
        except discord.HTTPException as exc:
            await interaction.followup.send(f"Falha ao criar o canal: {exc}", ephemeral=True)
            return

        call_id = _generate_id()
        call    = await _create_call(call_id, guild.id, interaction.user.id, channel.id, name, user_limit, duration)
        await _add_log(guild.id, interaction.user.id, "call_created", call_id, f"Canal: {channel.id} | {duration}min")

        creator = guild.get_member(interaction.user.id)

        embed_confirm = _build_call_embed(call, guild, creator, len(channel.members))
        view_confirm  = _CallControlView(call_id, self.bot)
        await interaction.followup.send(embed=embed_confirm, view=view_confirm)

        await _send_channel_panel(channel, call, guild, creator, self.bot, fallback_channel=interaction.channel)

        await _send_log(guild, self.bot, _build_log_embed("call_created", interaction.user, call))
        asyncio.create_task(_schedule_expiry(call_id, duration * 60, guild, self.bot))

# ---------------------------------------------------------------------------
# Envio do painel no canal de voz
# ---------------------------------------------------------------------------

async def _send_channel_panel(
    voice_channel: discord.VoiceChannel,
    call: dict[str, Any],
    guild: discord.Guild,
    owner: discord.Member | None,
    bot: Any,
    fallback_channel: discord.TextChannel | None = None,
) -> None:
    embed = _build_channel_panel_embed(call, guild, owner)
    view  = _CallPanelView(call["call_id"], bot)

    await asyncio.sleep(1.5)

    try:
        sent = await voice_channel.send(embed=embed, view=view)
        view.set_panel_message(sent)
        return
    except discord.Forbidden as e:
        print(f"[CallPanel] Forbidden ao enviar no canal de voz {voice_channel.id}: {e}")
    except discord.HTTPException as e:
        print(f"[CallPanel] HTTPException ao enviar no canal de voz {voice_channel.id}: status={e.status} code={e.code} text={e.text}")
    except Exception as e:
        print(f"[CallPanel] Erro inesperado: {type(e).__name__}: {e}")

    if fallback_channel:
        try:
            sent = await fallback_channel.send(embed=embed, view=view)
            view.set_panel_message(sent)
            print(f"[CallPanel] Painel enviado via fallback no canal de texto {fallback_channel.id}")
        except discord.HTTPException as e:
            print(f"[CallPanel] Fallback tambem falhou: {e}")

# ---------------------------------------------------------------------------
# Select — Remover Cargo
# ---------------------------------------------------------------------------

class _RemoveRoleSelect(discord.ui.Select):
    def __init__(self, roles: list[discord.Role], panel_message: discord.Message, bot: Any, owner_id: int) -> None:
        self.panel_message = panel_message
        self.bot           = bot
        self.owner_id      = owner_id
        options = [
            discord.SelectOption(label=r.name, value=str(r.id), description=f"ID: {r.id}")
            for r in roles[:25]
        ]
        super().__init__(
            placeholder="Selecione um ou mais cargos para remover...",
            min_values=1,
            max_values=len(options),
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        ids     = [int(v) for v in self.values]
        removed = await _remove_allowed_roles(interaction.guild.id, ids)
        await _add_log(interaction.guild.id, interaction.user.id, "role_removed", detail=f"{removed} removido(s)")
        await _send_log(interaction.guild, self.bot, _build_log_embed("role_removed", interaction.user, detail=f"{removed} cargo(s) removido(s)"))
        cfg   = _cfg(self.bot, interaction.guild.id)
        embed = _build_main_embed(interaction.guild, self.bot, cfg)
        view  = ConfigView(self.bot, self.owner_id, "help_channels", guild_id=interaction.guild.id)
        await self.panel_message.edit(embed=embed, view=view)
        await interaction.response.send_message(f"{removed} cargo(s) removido(s) com sucesso.", ephemeral=True)
        self.view.stop()


class _RemoveRoleView(discord.ui.View):
    def __init__(self, roles: list[discord.Role], panel_message: discord.Message, bot: Any, owner_id: int) -> None:
        super().__init__(timeout=60)
        self.add_item(_RemoveRoleSelect(roles, panel_message, bot, owner_id))

# ---------------------------------------------------------------------------
# Select — Canal de Logs
# ---------------------------------------------------------------------------

class _LogChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, panel_message: discord.Message, bot: Any, owner_id: int) -> None:
        self.panel_message = panel_message
        self.bot           = bot
        self.owner_id      = owner_id
        super().__init__(placeholder="Selecione o canal de texto para logs...", channel_types=[discord.ChannelType.text])

    async def callback(self, interaction: discord.Interaction) -> None:
        ch  = self.values[0]
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["log_channel_id"] = ch.id
        _save(self.bot)
        await _add_log(interaction.guild.id, interaction.user.id, "log_configured", str(ch.id))
        await _send_log(interaction.guild, self.bot, _build_log_embed("log_configured", interaction.user, detail=ch.mention))
        embed = _build_main_embed(interaction.guild, self.bot, cfg)
        view  = ConfigView(self.bot, self.owner_id, "help_channels", guild_id=interaction.guild.id)
        await self.panel_message.edit(embed=embed, view=view)
        await interaction.response.send_message(f"Canal de logs definido para {ch.mention}.", ephemeral=True)
        self.view.stop()


class _LogChannelView(discord.ui.View):
    def __init__(self, panel_message: discord.Message, bot: Any, owner_id: int) -> None:
        super().__init__(timeout=60)
        self.add_item(_LogChannelSelect(panel_message, bot, owner_id))

# ---------------------------------------------------------------------------
# Select — Categoria das Calls
# ---------------------------------------------------------------------------

class _CategorySelect(discord.ui.ChannelSelect):
    def __init__(self, panel_message: discord.Message, bot: Any, owner_id: int) -> None:
        self.panel_message = panel_message
        self.bot           = bot
        self.owner_id      = owner_id
        super().__init__(
            placeholder="Selecione a categoria para os canais de voz...",
            channel_types=[discord.ChannelType.category],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        cat = self.values[0]
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["category_id"] = cat.id
        _save(self.bot)
        await _add_log(interaction.guild.id, interaction.user.id, "category_set", str(cat.id), cat.name)
        await _send_log(
            interaction.guild, self.bot,
            _build_log_embed("category_set", interaction.user, detail=f"`{cat.name}` (ID: {cat.id})"),
        )
        embed = _build_main_embed(interaction.guild, self.bot, cfg)
        view  = ConfigView(self.bot, self.owner_id, "help_channels", guild_id=interaction.guild.id)
        await self.panel_message.edit(embed=embed, view=view)
        await interaction.response.send_message(
            f"Categoria definida para **{cat.name}**. As calls serao criadas dentro desta categoria.", ephemeral=True
        )
        self.view.stop()


class _CategoryView(discord.ui.View):
    def __init__(self, panel_message: discord.Message, bot: Any, owner_id: int) -> None:
        super().__init__(timeout=60)
        self.add_item(_CategorySelect(panel_message, bot, owner_id))


class _CategoryOptionsView(discord.ui.View):
    def __init__(self, panel_message: discord.Message, bot: Any, owner_id: int, has_category: bool) -> None:
        super().__init__(timeout=60)
        self.panel_message = panel_message
        self.bot           = bot
        self.owner_id      = owner_id
        self.add_item(_CategorySelect(panel_message, bot, owner_id))
        if has_category:
            self.add_item(_ClearCategoryButton(panel_message, bot, owner_id))


class _ClearCategoryButton(discord.ui.Button):
    def __init__(self, panel_message: discord.Message, bot: Any, owner_id: int) -> None:
        super().__init__(label="Remover Categoria", style=discord.ButtonStyle.danger, row=1)
        self.panel_message = panel_message
        self.bot           = bot
        self.owner_id      = owner_id

    async def callback(self, interaction: discord.Interaction) -> None:
        cfg                = _cfg(self.bot, interaction.guild.id)
        cfg["category_id"] = None
        _save(self.bot)
        await _add_log(interaction.guild.id, interaction.user.id, "category_cleared")
        await _send_log(
            interaction.guild, self.bot,
            _build_log_embed("category_cleared", interaction.user, detail="Calls serao criadas sem categoria"),
        )
        embed = _build_main_embed(interaction.guild, self.bot, cfg)
        view  = ConfigView(self.bot, self.owner_id, "help_channels", guild_id=interaction.guild.id)
        await self.panel_message.edit(embed=embed, view=view)
        await interaction.response.send_message(
            "Categoria removida. As calls serao criadas sem categoria (fundo do servidor).", ephemeral=True
        )
        self.view.stop()

# ---------------------------------------------------------------------------
# Confirmacao de reset
# ---------------------------------------------------------------------------

class _ConfirmResetView(discord.ui.View):
    def __init__(self, panel_message: discord.Message, bot: Any, owner_id: int) -> None:
        super().__init__(timeout=30)
        self.panel_message = panel_message
        self.bot           = bot
        self.owner_id      = owner_id

    @discord.ui.button(label="Confirmar Reset", style=discord.ButtonStyle.danger, row=0)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg.update(DEFAULTS)
        _save(self.bot)
        await _add_log(interaction.guild.id, interaction.user.id, "config_reset")
        await _send_log(interaction.guild, self.bot, _build_log_embed("config_reset", interaction.user))
        embed = _build_main_embed(interaction.guild, self.bot, cfg)
        view  = ConfigView(self.bot, self.owner_id, "help_channels", guild_id=interaction.guild.id)
        await self.panel_message.edit(embed=embed, view=view)
        await interaction.response.send_message("Configuração reiniciada para os valores padrão.", ephemeral=True)
        self.stop()

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary, row=0)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message("Ação cancelada.", ephemeral=True)
        self.stop()

# ---------------------------------------------------------------------------
# build_panel — contrato
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, ConfigView]:
    await _init_db()
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    view  = ConfigView(bot, owner_id or 0, "help_channels", guild_id=guild.id)
    return embed, view

# ---------------------------------------------------------------------------
# Helpers de ciclo de vida das calls
# ---------------------------------------------------------------------------

async def _close_call(
    call: dict,
    user: discord.Member,
    guild: discord.Guild,
    bot: Any,
    reason: str = "encerrada",
) -> None:
    await _delete_call(call["call_id"])
    action = "call_deleted" if "manual" in reason else "call_expired"
    await _add_log(guild.id, user.id, action, call["call_id"], reason)
    ch = guild.get_channel(call["channel_id"])
    if ch:
        try:
            await ch.delete(reason=f"Call temporária {reason}")
        except discord.HTTPException:
            pass
    await _send_log(guild, bot, _build_log_embed(action, user, call, reason))


async def _schedule_expiry(
    call_id: str,
    delay_seconds: int,
    guild: discord.Guild,
    bot: Any,
) -> None:
    await asyncio.sleep(delay_seconds)
    call = await _get_call(call_id)
    if call is None:
        return
    expires = datetime.fromisoformat(call["expires_at"]).replace(tzinfo=timezone.utc)
    now     = datetime.now(tz=timezone.utc)
    if now < expires:
        await asyncio.sleep((expires - now).total_seconds())
        call = await _get_call(call_id)
        if call is None:
            return
    await _close_call(call, guild.me, guild, bot, reason="expirada automaticamente")

# ---------------------------------------------------------------------------
# Fluxo prefixo — etapas com embed editavel
# ---------------------------------------------------------------------------

def _check_author(ctx: commands.Context):
    def inner(m: discord.Message) -> bool:
        return m.author == ctx.author and m.channel == ctx.channel
    return inner


def _build_step_embed(step: int, total: int, title: str, description: str, color: int = _COLOR_INFO) -> discord.Embed:
    embed = discord.Embed(title=title, description=description, color=color)
    embed.set_footer(text=f"Etapa {step} de {total}  |  Você tem 45 segundos para responder")
    return embed


async def _prefix_call_flow(ctx: commands.Context, bot: Any, max_dur: int) -> None:
    channel         = ctx.channel
    author          = ctx.author
    check           = _check_author(ctx)
    timeout         = 45.0
    msgs_to_delete: list[discord.Message] = []

    try:
        await ctx.message.delete()
    except discord.HTTPException:
        pass

    async def ask(embed: discord.Embed, progress_msg: discord.Message | None) -> tuple[discord.Message | None, discord.Message]:
        if progress_msg:
            await progress_msg.edit(embed=embed)
            pm = progress_msg
        else:
            pm = await channel.send(embed=embed)
        try:
            reply = await bot.wait_for("message", check=check, timeout=timeout)
            msgs_to_delete.append(reply)
            return reply, pm
        except asyncio.TimeoutError:
            timeout_embed = discord.Embed(
                title="Tempo Esgotado",
                description=f"{author.mention} Você demorou mais de **{int(timeout)} segundos**.\nUse o comando novamente quando estiver pronto.",
                color=_COLOR_DISABLED,
            )
            await pm.edit(embed=timeout_embed, delete_after=8)
            return None, pm

    msg, progress = await ask(_build_step_embed(
        1, 3, "Criar Canal de Voz Temporário",
        f"{author.mention} Qual será o **nome do canal**?\n\n-# Entre 3 e 32 caracteres.",
    ), None)
    if msg is None:
        return
    name = _sanitize_name(msg.content)
    if err := _validate_name(name):
        await progress.edit(embed=discord.Embed(title="Nome Inválido", description=f"{author.mention} {err}\nUse o comando novamente.", color=_COLOR_DISABLED), delete_after=8)
        for m in msgs_to_delete:
            try: await m.delete()
            except discord.HTTPException: pass
        return

    msg, progress = await ask(_build_step_embed(
        2, 3, "Criar Canal de Voz Temporário",
        f"{author.mention} Qual o **limite de pessoas**?\n\nCanal: **{name}**\n-# Mínimo 2, máximo 99.",
    ), progress)
    if msg is None:
        return
    user_limit, err = _validate_limit(msg.content)
    if err:
        await progress.edit(embed=discord.Embed(title="Limite Inválido", description=f"{author.mention} {err}\nUse o comando novamente.", color=_COLOR_DISABLED), delete_after=8)
        for m in msgs_to_delete:
            try: await m.delete()
            except discord.HTTPException: pass
        return

    msg, progress = await ask(_build_step_embed(
        3, 3, "Criar Canal de Voz Temporário",
        f"{author.mention} Qual a **duração** em minutos?\n\nCanal: **{name}** — Limite: **{user_limit} pessoas**\n-# Entre 1 e {max_dur} minutos.",
    ), progress)
    if msg is None:
        return
    duration, err = _validate_duration(msg.content, max_dur)
    if err:
        await progress.edit(embed=discord.Embed(title="Duração Inválida", description=f"{author.mention} {err}\nUse o comando novamente.", color=_COLOR_DISABLED), delete_after=8)
        for m in msgs_to_delete:
            try: await m.delete()
            except discord.HTTPException: pass
        return

    await progress.edit(embed=discord.Embed(title="Criando canal...", description="Aguarde um momento.", color=_COLOR_WARNING))

    guild  = ctx.guild
    owner  = guild.get_member(author.id) or author

        try:
            vc = await _create_voice_channel_in_cfg(
                guild, bot, name, user_limit, owner, reason=f"Call temporária criada por {author}"
            )
    except discord.Forbidden:
        await progress.edit(embed=discord.Embed(title="Sem Permissão", description="O bot não tem permissão para criar canais de voz.", color=_COLOR_DISABLED), delete_after=8)
        for m in msgs_to_delete:
            try: await m.delete()
            except discord.HTTPException: pass
        return
    except discord.HTTPException as exc:
        await progress.edit(embed=discord.Embed(title="Erro ao Criar Canal", description=f"Falha: `{exc}`", color=_COLOR_DISABLED), delete_after=8)
        for m in msgs_to_delete:
            try: await m.delete()
            except discord.HTTPException: pass
        return

    call_id = _generate_id()
    call    = await _create_call(call_id, guild.id, author.id, vc.id, name, user_limit, duration)
    await _add_log(guild.id, author.id, "call_created", call_id, f"Canal: {vc.id} | {duration}min")     

    try:
        await progress.delete()
    except discord.HTTPException:
        pass
    for m in msgs_to_delete:
        try: await m.delete()
        except discord.HTTPException: pass

    creator = guild.get_member(author.id)

    embed_confirm = _build_call_embed(call, guild, creator, len(vc.members))
    view_confirm  = _CallControlView(call_id, bot)
    await channel.send(embed=embed_confirm, view=view_confirm)

    await _send_channel_panel(vc, call, guild, creator, bot, fallback_channel=channel)

    await _send_log(guild, bot, _build_log_embed("call_created", author, call))
    asyncio.create_task(_schedule_expiry(call_id, duration * 60, guild, bot))


# ---------------------------------------------------------------------------
# Cog — pedir_call
# ---------------------------------------------------------------------------

class CallTemporariaListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if before.channel is None:
            return
        if before.channel == after.channel:
            return
        call = await _get_call_by_channel(before.channel.id)
        if call is None:
            return
        if member.id != call["owner_id"]:
            return

        guild = member.guild
        await _close_call(
            call,
            member,
            guild,
            self.bot,
            reason="encerrada automaticamente (dono saiu)",
        )
        await _add_log(
            guild.id,
            member.id,
            "call_owner_left",
            call["call_id"],
            "Dono saiu do canal de voz",
        )
        await _send_log(
            guild,
            self.bot,
            _build_log_embed("call_owner_left", member, call, "O dono saiu do canal de voz"),
        )

    @commands.hybrid_command(
        name="pedir_call",
        description="Cria um canal de voz temporário com duração e limite de pessoas.",
    )
    @commands.guild_only()
    async def pedir_call(self, ctx: commands.Context) -> None:
        cfg = _cfg(self.bot, ctx.guild.id)

        if not cfg.get("enabled", False):
            embed = discord.Embed(
                title="Sistema Desativado",
                description="O sistema de calls temporárias está desativado neste servidor.\nContacte um administrador.",
                color=_COLOR_DISABLED,
            )
            if ctx.interaction:
                await ctx.interaction.response.send_message(embed=embed, ephemeral=True)
            else:
                msg = await ctx.send(embed=embed)
                await asyncio.sleep(8)
                try:
                    await msg.delete()
                    await ctx.message.delete()
                except discord.HTTPException:
                    pass
            return

        if not await _member_can_create(self.bot, ctx.author):
            embed = discord.Embed(
                title="Sem Permissão",
                description=(
                    "Você não tem permissão para criar calls temporárias.\n"
                    "Solicite a um administrador que adicione seu cargo."
                ),
                color=_COLOR_DISABLED,
            )
            if ctx.interaction:
                await ctx.interaction.response.send_message(embed=embed, ephemeral=True)
            else:
                msg = await ctx.send(embed=embed)
                await asyncio.sleep(8)
                try:
                    await msg.delete()
                    await ctx.message.delete()
                except discord.HTTPException:
                    pass
            return

        max_dur = cfg.get("max_duration", 15)

        if ctx.interaction:
            await ctx.interaction.response.send_modal(_CreateCallModal(self.bot, max_dur))
        else:
            await _prefix_call_flow(ctx, self.bot, max_dur)


# ---------------------------------------------------------------------------
# setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await _init_db()
    cog = CallTemporariaListener(bot)
    await bot.add_cog(cog)
    if not bot.tree.get_command("pedir_call"):
        bot.tree.add_command(cog.pedir_call)