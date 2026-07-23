from __future__ import annotations

import discord.ext.tasks
import asyncio
import copy
import datetime
import json
import logging
import os
import re
from collections.abc import Mapping
from typing import Any

import discord
from discord.ext import commands

from bot.bot import OrionBot
from bot.embed import make_embed
from bot.exts.backend.menu import BackToModuleButton, ConfigPanelView, HomeButton

log = logging.getLogger(__name__)

MENU_INFO = {"name": "Pontuacao staff", "description": "De pontos a sua staff por area "}
SECTION = "Pontuacao staff"
TITLE = "Pontuacao"
DESCRIPTION = "Configure o sistema de pontuacao dando pontos nos staff"

MAX_CUSTOM_AREAS = 10

RANK_EMOJI_1: str = "🥇"
RANK_EMOJI_2: str = "🥈"
RANK_EMOJI_3: str = "🥉"


# ===========================================================================
# Helpers HTTP para Components V2
# ===========================================================================

async def _http_post_followup(interaction: discord.Interaction, payload: dict) -> dict | None:
    try:
        route = discord.http.Route(
            "POST",
            "/webhooks/{application_id}/{interaction_token}",
            application_id=interaction.application_id,
            interaction_token=interaction.token,
        )
        return await interaction.client.http.request(route, json=payload)
    except Exception as exc:
        log.warning("[RankBuilder] post followup falhou: %s", exc)
        return None


async def _http_patch_followup(
    interaction: discord.Interaction, message_id: int, payload: dict
) -> None:
    try:
        route = discord.http.Route(
            "PATCH",
            "/webhooks/{application_id}/{interaction_token}/messages/{message_id}",
            application_id=interaction.application_id,
            interaction_token=interaction.token,
            message_id=message_id,
        )
        await interaction.client.http.request(route, json=payload)
    except Exception as exc:
        log.warning("[RankBuilder] patch followup falhou: %s", exc)


# ===========================================================================
# Defaults e persistencia
# ===========================================================================

def _default_standard_area() -> dict[str, Any]:
    return {
        "enabled": False,
        "cycle_size": 3,
        "points_per_cycle": 5,
        "monitored_role_ids": [],
        "embed_interno": {},
    }


def _default_movcall_area() -> dict[str, Any]:
    return {
        "enabled": False,
        "minutes_per_cycle": 5,
        "points_per_cycle": 30,
        "monitored_role_ids": [],
        "embed_interno": {},
    }


def _default_movchat_area() -> dict[str, Any]:
    return {
        "enabled": False,
        "messages_per_cycle": 10,
        "points_per_cycle": 5,
        "monitored_role_ids": [],
        "monitored_channel_ids": [],
        "embed_interno": {},
    }


def _default_custom_area(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "enabled": False,
        "role_ids": [],
        "points": {},
        "embed_interno": {},
    }


DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "allowed_role_ids": [],
    "log_channel_id": None,
    "migration_enabled": False,
    "recruitment_enabled": False,
    "registration_enabled": False,
    "movcall_enabled": False,
    "movchat_enabled": False,
    "standard_areas": {
        "migration": _default_standard_area(),
        "recruitment": _default_standard_area(),
        "registration": _default_standard_area(),
        "movcall": _default_movcall_area(),
        "movchat": _default_movchat_area(),
    },
    "areas": {},
    "next_area_id": 1,
    "rank_embed_cfg": {},
}

DATA_DIR = "data"
PROGRESS_FILE_TEMPLATE = os.path.join(DATA_DIR, "pontuacao_progresso_{guild_id}.json")
RANK_MESSAGES_FILE = os.path.join(DATA_DIR, "rank_messages.json")

_VOICE_SESSIONS: dict[int, dict[int, datetime.datetime]] = {}

STANDARD_AREAS: dict[str, dict[str, str]] = {
    "migration": {"label": "Migracao", "description": "Sistema de pontuacao para migracoes"},
    "recruitment": {"label": "Recrutamento", "description": "Sistema de pontuacao para recrutamentos"},
    "registration": {"label": "Registro", "description": "Sistema de pontuacao para registros"},
    "movcall": {"label": "Mov.Call", "description": "Sistema de pontuacao por tempo em call"},
    "movchat": {"label": "Mov.Chat", "description": "Sistema de pontuacao por mensagens enviadas"},
}

STANDARD_AREA_EVENTS: dict[str, str] = {
    "migration": "staff_migracao_concluido",
    "registration": "staff_registro_concluido",
    "recruitment": "staff_recrutamento_concluido",
}

_BLOCK_TYPE_LABELS: dict[str, str] = {
    "section": "Texto / Secao",
    "gallery": "Galeria",
    "separator": "Separador",
}

_EMPTY_PREVIEW_DESC = (
    "*Nenhum bloco adicionado ainda.*\n"
    "Use o menu **Adicionar item** para comecar."
)

# Variaveis disponiveis por tipo de area
_AREA_VARS: dict[str, list[tuple[str, str]]] = {
    "migration": [
        ("{top1}", "Mencao do usuario em 1o lugar"),
        ("{top2}", "Mencao do usuario em 2o lugar"),
        ("{top3}", "Mencao do usuario em 3o lugar"),
        ("{top4}", "Mencao do 4o lugar"), ("{top5}", "Mencao do 5o lugar"),
        ("{top6}", "Mencao do 6o lugar"), ("{top7}", "Mencao do 7o lugar"),
        ("{top8}", "Mencao do 8o lugar"), ("{top9}", "Mencao do 9o lugar"),
        ("{top10}", "Mencao do 10o lugar"),
        ("{pontos}", "Seus pontos nesta area"),
    ],
    "recruitment": [
        ("{top1}", "Mencao do usuario em 1o lugar"),
        ("{top2}", "Mencao do 2o lugar"), ("{top3}", "Mencao do 3o lugar"),
        ("{top4}", "Mencao do 4o lugar"), ("{top5}", "Mencao do 5o lugar"),
        ("{top6}", "Mencao do 6o lugar"), ("{top7}", "Mencao do 7o lugar"),
        ("{top8}", "Mencao do 8o lugar"), ("{top9}", "Mencao do 9o lugar"),
        ("{top10}", "Mencao do 10o lugar"),
        ("{pontos}", "Seus pontos nesta area"),
    ],
    "registration": [
        ("{top1}", "Mencao do usuario em 1o lugar"),
        ("{top2}", "Mencao do 2o lugar"), ("{top3}", "Mencao do 3o lugar"),
        ("{top4}", "Mencao do 4o lugar"), ("{top5}", "Mencao do 5o lugar"),
        ("{top6}", "Mencao do 6o lugar"), ("{top7}", "Mencao do 7o lugar"),
        ("{top8}", "Mencao do 8o lugar"), ("{top9}", "Mencao do 9o lugar"),
        ("{top10}", "Mencao do 10o lugar"),
        ("{pontos}", "Seus pontos nesta area"),
    ],
    "movcall": [
        ("{top1}", "Mencao do usuario em 1o lugar em tempo de call"),
        ("{top2}", "Mencao do 2o lugar"), ("{top3}", "Mencao do 3o lugar"),
        ("{top4}", "Mencao do 4o lugar"), ("{top5}", "Mencao do 5o lugar"),
        ("{top6}", "Mencao do 6o lugar"), ("{top7}", "Mencao do 7o lugar"),
        ("{top8}", "Mencao do 8o lugar"), ("{top9}", "Mencao do 9o lugar"),
        ("{top10}", "Mencao do 10o lugar"),
        ("{tempo}", "Seu tempo total em call"),
        ("{pontos}", "Seus pontos nesta area"),
    ],
    "movchat": [
        ("{top1}", "Mencao do usuario em 1o lugar em mensagens"),
        ("{top2}", "Mencao do 2o lugar"), ("{top3}", "Mencao do 3o lugar"),
        ("{top4}", "Mencao do 4o lugar"), ("{top5}", "Mencao do 5o lugar"),
        ("{top6}", "Mencao do 6o lugar"), ("{top7}", "Mencao do 7o lugar"),
        ("{top8}", "Mencao do 8o lugar"), ("{top9}", "Mencao do 9o lugar"),
        ("{top10}", "Mencao do 10o lugar"),
        ("{mensagens}", "Suas mensagens enviadas"),
        ("{pontos}", "Seus pontos nesta area"),
    ],
    "custom": [
        ("{top1}", "Mencao do usuario em 1o lugar"),
        ("{top2}", "Mencao do 2o lugar"), ("{top3}", "Mencao do 3o lugar"),
        ("{top4}", "Mencao do 4o lugar"), ("{top5}", "Mencao do 5o lugar"),
        ("{top6}", "Mencao do 6o lugar"), ("{top7}", "Mencao do 7o lugar"),
        ("{top8}", "Mencao do 8o lugar"), ("{top9}", "Mencao do 9o lugar"),
        ("{top10}", "Mencao do 10o lugar"),
        ("{pontos}", "Seus pontos nesta area"),
    ],
}


# ===========================================================================
# Persistencia de mensagens de rank
# ===========================================================================

def _load_rank_messages() -> list[dict]:
    if not os.path.exists(RANK_MESSAGES_FILE):
        return []
    with open(RANK_MESSAGES_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_rank_message(guild_id: int, channel_id: int, message_id: int) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    messages = _load_rank_messages()
    messages = [m for m in messages if not (
        m.get("guild_id") == guild_id and m.get("channel_id") == channel_id
    )]
    messages.append({
        "guild_id": guild_id,
        "channel_id": channel_id,
        "message_id": message_id,
    })
    with open(RANK_MESSAGES_FILE, "w", encoding="utf-8") as f:
        json.dump(messages, f, ensure_ascii=False, indent=2)


# ===========================================================================
# Persistencia de progresso
# ===========================================================================

def _get_progress_path(guild_id: int) -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    return PROGRESS_FILE_TEMPLATE.format(guild_id=guild_id)


def _load_progress(guild_id: int) -> dict[str, Any]:
    path = _get_progress_path(guild_id)
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_progress(guild_id: int, data: dict[str, Any]) -> None:
    path = _get_progress_path(guild_id)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _bump_progress(
    guild_id: int,
    area_key: str,
    user_id: int,
    *,
    cycle_size: int,
    points_per_cycle: int,
) -> dict[str, Any]:
    data = _load_progress(guild_id)
    area_data = data.setdefault(area_key, {})
    user_key = str(user_id)
    user_data = area_data.setdefault(user_key, {"progress": 0, "total_points": 0})

    progress_before = user_data.get("progress", 0)
    total_points_before = user_data.get("total_points", 0)
    progress_after = progress_before + 1
    completed_cycle = progress_after >= cycle_size and cycle_size > 0

    points_awarded = 0
    if completed_cycle:
        points_awarded = points_per_cycle
        progress_after = 0
        user_data["total_points"] = total_points_before + points_awarded

    user_data["progress"] = progress_after
    _save_progress(guild_id, data)

    return {
        "progress_before": progress_before,
        "progress_after": progress_after,
        "cycle_size": cycle_size,
        "completed_cycle": completed_cycle,
        "points_awarded": points_awarded,
        "total_points": user_data["total_points"],
    }


def _bump_movchat(
    guild_id: int,
    user_id: int,
    *,
    messages_per_cycle: int,
    points_per_cycle: int,
) -> dict[str, Any]:
    data = _load_progress(guild_id)
    area_data = data.setdefault("movchat", {})
    user_key = str(user_id)
    user_data = area_data.setdefault(user_key, {"progress": 0, "total_points": 0, "total_messages": 0})

    user_data["total_messages"] = user_data.get("total_messages", 0) + 1
    progress_after = user_data.get("progress", 0) + 1
    completed_cycle = progress_after >= messages_per_cycle and messages_per_cycle > 0

    points_awarded = 0
    if completed_cycle:
        points_awarded = points_per_cycle
        progress_after = 0
        user_data["total_points"] = user_data.get("total_points", 0) + points_awarded

    user_data["progress"] = progress_after
    _save_progress(guild_id, data)

    return {
        "progress_after": progress_after,
        "messages_per_cycle": messages_per_cycle,
        "completed_cycle": completed_cycle,
        "points_awarded": points_awarded,
        "total_points": user_data["total_points"],
        "total_messages": user_data["total_messages"],
    }


def _award_movcall_points(
    guild_id: int,
    user_id: int,
    *,
    minutes_spent: int,
    minutes_per_cycle: int,
    points_per_cycle: int,
) -> dict[str, Any]:
    if minutes_per_cycle <= 0:
        minutes_per_cycle = 1
    cycles_completed = minutes_spent // minutes_per_cycle
    points_awarded = cycles_completed * points_per_cycle

    data = _load_progress(guild_id)
    area_data = data.setdefault("movcall", {})
    user_key = str(user_id)
    user_data = area_data.setdefault(user_key, {"total_points": 0, "total_seconds": 0})
    user_data["total_points"] = user_data.get("total_points", 0) + points_awarded
    _save_progress(guild_id, data)

    return {
        "minutes_spent": minutes_spent,
        "minutes_per_cycle": minutes_per_cycle,
        "cycles_completed": cycles_completed,
        "points_awarded": points_awarded,
        "total_points": user_data["total_points"],
    }


# ===========================================================================
# Helpers areas customizadas
# ===========================================================================

def _custom_area_add_points(
    section: dict[str, Any], area_id: str, user_id: int, points: int
) -> int:
    area = section["areas"].get(area_id)
    if area is None:
        raise KeyError(f"Area customizada '{area_id}' nao encontrada.")
    user_key = str(user_id)
    pontos_atuais = area.setdefault("points", {})
    novo_total = pontos_atuais.get(user_key, 0) + points
    pontos_atuais[user_key] = novo_total
    return novo_total


def _custom_area_remove_points(
    section: dict[str, Any], area_id: str, user_id: int, points: int
) -> int:
    area = section["areas"].get(area_id)
    if area is None:
        raise KeyError(f"Area customizada '{area_id}' nao encontrada.")
    user_key = str(user_id)
    pontos_atuais = area.setdefault("points", {})
    novo_total = max(0, pontos_atuais.get(user_key, 0) - points)
    pontos_atuais[user_key] = novo_total
    return novo_total


def _custom_area_reset_points(
    section: dict[str, Any], area_id: str, user_id: int
) -> None:
    area = section["areas"].get(area_id)
    if area is None:
        raise KeyError(f"Area customizada '{area_id}' nao encontrada.")
    user_key = str(user_id)
    area.setdefault("points", {})[user_key] = 0


def _get_user_standard_points(guild_id: int, user_id: int) -> dict[str, int]:
    data = _load_progress(guild_id)
    user_key = str(user_id)
    result: dict[str, int] = {}
    for area_key in ("migration", "recruitment", "registration", "movcall", "movchat"):
        area_data = data.get(area_key, {})
        user_data = area_data.get(user_key, {})
        result[area_key] = user_data.get("total_points", 0)
    return result


def _modify_standard_points(
    guild_id: int,
    area_key: str,
    user_id: int,
    delta: int,
    *,
    reset: bool = False,
) -> int:
    data = _load_progress(guild_id)
    area_data = data.setdefault(area_key, {})
    user_key = str(user_id)
    user_data = area_data.setdefault(user_key, {"progress": 0, "total_points": 0})

    if reset:
        user_data["total_points"] = 0
        user_data["progress"] = 0
    else:
        novo = user_data.get("total_points", 0) + delta
        user_data["total_points"] = max(0, novo)

    _save_progress(guild_id, data)
    return user_data["total_points"]


# ===========================================================================
# Helpers internos
# ===========================================================================

def _get_section(bot: OrionBot, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    if not section:
        section.update(json.loads(json.dumps(DEFAULTS)))
    else:
        for key, value in DEFAULTS.items():
            if key == "standard_areas":
                continue
            section.setdefault(key, value)
        standard_areas = section.setdefault("standard_areas", {})
        for area_key in DEFAULTS["standard_areas"]:
            area = standard_areas.setdefault(area_key, {})
            if area_key == "movcall":
                default_src = _default_movcall_area()
            elif area_key == "movchat":
                default_src = _default_movchat_area()
            else:
                default_src = _default_standard_area()
            for field_key, field_default in default_src.items():
                area.setdefault(field_key, field_default)
    return section


def _check_allowed_roles(section: dict[str, Any], member: discord.Member) -> bool:
    allowed_role_ids = set(section.get("allowed_role_ids") or [])
    if not allowed_role_ids:
        return member.guild_permissions.manage_guild
    member_role_ids = {r.id for r in member.roles}
    return bool(allowed_role_ids & member_role_ids)


async def _refresh(interaction: discord.Interaction, view: "ConfigView") -> None:
    assert interaction.guild is not None
    embed = build_score_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
    await interaction.response.edit_message(embed=embed, view=view)


# ===========================================================================
# Substituicao de variaveis no embed interno
# ===========================================================================

def _format_seconds(total_seconds: int) -> str:
    h = total_seconds // 3600
    m = (total_seconds % 3600) // 60
    s = total_seconds % 60
    parts: list[str] = []
    if h:
        parts.append(f"{h}h")
    if m:
        parts.append(f"{m}m")
    if s or not parts:
        parts.append(f"{s}s")
    return " ".join(parts)


def _pos_emoji(pos: int) -> str:
    """Retorna emoji/simbolo de posicao para uso no ranking publico (fallback)."""
    if pos == 1:
        return RANK_EMOJI_1
    if pos == 2:
        return RANK_EMOJI_2
    if pos == 3:
        return RANK_EMOJI_3
    return f"#{pos}"


def _get_standard_ranking(guild_id: int, area_key: str) -> list[tuple[int, int]]:
    data = _load_progress(guild_id)
    area_data = data.get(area_key, {})
    ranking: list[tuple[int, int]] = []
    for uid_str, udata in area_data.items():
        if not isinstance(udata, dict):
            continue
        try:
            uid = int(uid_str)
        except ValueError:
            continue
        pts = udata.get("total_points", 0)
        if pts > 0:
            ranking.append((uid, pts))
    ranking.sort(key=lambda x: x[1], reverse=True)
    return ranking


def _get_movcall_ranking(guild_id: int) -> list[tuple[int, int]]:
    """Retorna ranking de movcall por total_seconds."""
    data = _load_progress(guild_id)
    area_data = data.get("movcall", {})
    ranking: list[tuple[int, int]] = []
    for uid_str, udata in area_data.items():
        if not isinstance(udata, dict):
            continue
        try:
            uid = int(uid_str)
        except ValueError:
            continue
        secs = udata.get("total_seconds", 0) or (udata.get("total_points", 0) * 60)
        if secs > 0:
            ranking.append((uid, secs))
    ranking.sort(key=lambda x: x[1], reverse=True)
    return ranking


def _get_movchat_ranking(guild_id: int) -> list[tuple[int, int]]:
    """Retorna ranking de movchat por total_messages."""
    data = _load_progress(guild_id)
    area_data = data.get("movchat", {})
    ranking: list[tuple[int, int]] = []
    for uid_str, udata in area_data.items():
        if not isinstance(udata, dict):
            continue
        try:
            uid = int(uid_str)
        except ValueError:
            continue
        msgs = udata.get("total_messages", 0)
        if msgs > 0:
            ranking.append((uid, msgs))
    ranking.sort(key=lambda x: x[1], reverse=True)
    return ranking


def _get_custom_ranking(area_data: dict[str, Any]) -> list[tuple[int, int]]:
    points: dict[str, int] = area_data.get("points", {})
    ranking: list[tuple[int, int]] = []
    for uid_str, pts in points.items():
        try:
            uid = int(uid_str)
        except ValueError:
            continue
        if pts > 0:
            ranking.append((uid, pts))
    ranking.sort(key=lambda x: x[1], reverse=True)
    return ranking


def _substitute_vars(
    text: str,
    *,
    area_key: str,
    guild_id: int,
    viewer_id: int | None,
    area_data: dict[str, Any] | None = None,
) -> str:
    """
    Substitui as variaveis {top1}..{top10}, {pontos}, {tempo}, {mensagens}
    no texto de um bloco do embed interno.

    As variaveis {top1}..{top10} retornam APENAS a mencao do usuario (<@uid>),
    sem valor de pontos, mensagens ou tempo — isso fica a cargo do layout do embed.
    """
    # --- determinar ranking de acordo com o tipo de area ---
    if area_key == "movcall":
        ranking = _get_movcall_ranking(guild_id)
    elif area_key == "movchat":
        ranking = _get_movchat_ranking(guild_id)
    elif area_data is not None:
        ranking = _get_custom_ranking(area_data)
    else:
        ranking = _get_standard_ranking(guild_id, area_key)

    # --- substituir {top1} .. {top10} — apenas mencao, sem valor ---
    for i in range(1, 11):
        var = f"{{top{i}}}"
        if var in text:
            if i <= len(ranking):
                uid, _ = ranking[i - 1]
                replacement = f"<@{uid}>"
            else:
                replacement = "*vazio*"
            text = text.replace(var, replacement)

    # --- variaveis do viewer ---
    if viewer_id is not None:
        user_key = str(viewer_id)

        # {pontos}
        if "{pontos}" in text:
            if area_data is not None:
                pts = area_data.get("points", {}).get(user_key, 0)
            else:
                progress_data = _load_progress(guild_id)
                pts = progress_data.get(area_key, {}).get(user_key, {}).get("total_points", 0)
            text = text.replace("{pontos}", str(pts))

        # {tempo} — movcall
        if "{tempo}" in text:
            progress_data = _load_progress(guild_id)
            secs = progress_data.get("movcall", {}).get(user_key, {}).get("total_seconds", 0)
            text = text.replace("{tempo}", _format_seconds(secs))

        # {mensagens} — movchat
        if "{mensagens}" in text:
            progress_data = _load_progress(guild_id)
            msgs = progress_data.get("movchat", {}).get(user_key, {}).get("total_messages", 0)
            text = text.replace("{mensagens}", str(msgs))

    return text


def _build_v2_components_with_vars(
    embed_cfg: dict,
    *,
    area_key: str,
    guild_id: int,
    viewer_id: int | None,
    area_data: dict[str, Any] | None = None,
) -> list[dict]:
    """
    Constroi componentes V2 a partir de embed_cfg,
    substituindo as variaveis em todos os campos de texto.
    """
    blocks: list[dict] = embed_cfg.get("blocks", [])
    components: list[dict] = []

    for block in blocks:
        btype = block.get("type", "")

        if btype == "section":
            raw_text = block.get("text", "")
            text = _substitute_vars(
                raw_text, area_key=area_key, guild_id=guild_id,
                viewer_id=viewer_id, area_data=area_data,
            )
            image_url = block.get("image_url", "").strip()
            button_label = block.get("button_label", "").strip()
            button_url = block.get("button_url", "").strip()

            if image_url:
                section_comp: dict = {
                    "type": 9,
                    "components": [{"type": 10, "content": text}],
                    "accessory": {
                        "type": 11,
                        "media": {"url": image_url},
                    },
                }
                if button_label and button_url:
                    section_comp["components"].append({
                        "type": 2,
                        "style": 5,
                        "label": button_label,
                        "url": button_url,
                    })
                components.append(section_comp)
            else:
                components.append({"type": 10, "content": text})
                if button_label and button_url:
                    components.append({
                        "type": 1,
                        "components": [{
                            "type": 2,
                            "style": 5,
                            "label": button_label,
                            "url": button_url,
                        }],
                    })

        elif btype == "gallery":
            images: list[str] = block.get("images", [])
            position = block.get("position", "header")
            if images:
                media_gallery = {
                    "type": 12,
                    "items": [{"media": {"url": url}} for url in images[:10]],
                }
                if position == "footer":
                    components.append(media_gallery)
                else:
                    components.insert(0, media_gallery)

        elif btype == "separator":
            components.append({
                "type": 14,
                "divider": block.get("has_line", False),
                "spacing": block.get("spacing", 1),
            })

    return components


# ===========================================================================
# Builders de Components V2 (para o rank publico — sem variaveis)
# ===========================================================================

def _build_v2_components(rank_cfg: dict) -> list[dict]:
    blocks: list[dict] = rank_cfg.get("blocks", [])
    components: list[dict] = []

    for block in blocks:
        btype = block.get("type", "")

        if btype == "section":
            text = block.get("text", "")
            image_url = block.get("image_url", "").strip()
            button_label = block.get("button_label", "").strip()
            button_url = block.get("button_url", "").strip()

            if image_url:
                section_comp: dict = {
                    "type": 9,
                    "components": [{"type": 10, "content": text}],
                    "accessory": {
                        "type": 11,
                        "media": {"url": image_url},
                    },
                }
                if button_label and button_url:
                    section_comp["components"].append({
                        "type": 2,
                        "style": 5,
                        "label": button_label,
                        "url": button_url,
                    })
                components.append(section_comp)
            else:
                components.append({"type": 10, "content": text})
                if button_label and button_url:
                    components.append({
                        "type": 1,
                        "components": [{
                            "type": 2,
                            "style": 5,
                            "label": button_label,
                            "url": button_url,
                        }],
                    })

        elif btype == "gallery":
            images: list[str] = block.get("images", [])
            position = block.get("position", "header")
            if images:
                media_gallery = {
                    "type": 12,
                    "items": [{"media": {"url": url}} for url in images[:10]],
                }
                if position == "footer":
                    components.append(media_gallery)
                else:
                    components.insert(0, media_gallery)

        elif btype == "separator":
            components.append({
                "type": 14,
                "divider": block.get("has_line", False),
                "spacing": block.get("spacing", 1),
            })

    return components


def _rank_builder_payload(rank_cfg: dict, builder_view: discord.ui.View) -> dict:
    preview_inner = _build_v2_components(rank_cfg)
    color = rank_cfg.get("color")

    if preview_inner:
        container: dict = {"type": 17, "components": preview_inner}
    else:
        container = {
            "type": 17,
            "components": [
                {"type": 10, "content": "## Preview do Rank (V2)"},
                {"type": 14, "divider": False, "spacing": 1},
                {"type": 10, "content": _EMPTY_PREVIEW_DESC},
            ],
        }

    if color is not None:
        container["accent_color"] = color

    outer: list = [container, {"type": 14, "divider": True, "spacing": 1}]
    outer.extend(builder_view.to_components())

    return {
        "components": outer,
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


def _rank_message_payload(rank_cfg: dict, rank_dropdown_view: discord.ui.View) -> dict:
    inner = _build_v2_components(rank_cfg)
    color = rank_cfg.get("color")

    if inner:
        container: dict = {"type": 17, "components": inner}
    else:
        container = {
            "type": 17,
            "components": [{"type": 10, "content": "**Rank de Pontuacao**"}],
        }

    if color is not None:
        container["accent_color"] = color

    outer: list = [container, {"type": 14, "divider": True, "spacing": 1}]
    outer.extend(rank_dropdown_view.to_components())

    return {
        "components": outer,
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


# ===========================================================================
# Builder de embed interno por area
# ===========================================================================

def _embed_interno_builder_payload(embed_cfg: dict, builder_view: discord.ui.View) -> dict:
    """Payload V2 para o builder do embed interno (sem dropdown)."""
    preview_inner = _build_v2_components(embed_cfg)
    color = embed_cfg.get("color")

    if preview_inner:
        container: dict = {"type": 17, "components": preview_inner}
    else:
        container = {
            "type": 17,
            "components": [
                {"type": 10, "content": "## Preview do Embed Interno"},
                {"type": 14, "divider": False, "spacing": 1},
                {"type": 10, "content": _EMPTY_PREVIEW_DESC},
            ],
        }

    if color is not None:
        container["accent_color"] = color

    outer: list = [container, {"type": 14, "divider": True, "spacing": 1}]
    outer.extend(builder_view.to_components())

    return {
        "components": outer,
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


# ===========================================================================
# Abertura e atualizacao do builder
# ===========================================================================

async def _open_rank_builder(
    interaction: discord.Interaction,
    builder: "RankBuilderView",
) -> None:
    payload = _rank_builder_payload(builder.rank_cfg, builder)
    data = await _http_post_followup(interaction, payload)
    if data and data.get("id"):
        try:
            msg_id = int(data["id"])
            builder.message_id = msg_id
            interaction.client._connection.store_view(builder, msg_id)
        except (KeyError, ValueError):
            pass
    else:
        await interaction.followup.send(
            "Nao foi possivel abrir o builder. Verifique a ligacao e tente novamente.",
            ephemeral=True,
        )


async def _patch_rank_builder(
    interaction: discord.Interaction,
    builder: "RankBuilderView",
) -> None:
    builder.rebuild()
    payload = _rank_builder_payload(builder.rank_cfg, builder)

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


async def _open_embed_interno_builder(
    interaction: discord.Interaction,
    builder: "EmbedInternoBuilderView",
) -> None:
    payload = _embed_interno_builder_payload(builder.embed_cfg, builder)
    data = await _http_post_followup(interaction, payload)
    if data and data.get("id"):
        try:
            msg_id = int(data["id"])
            builder.message_id = msg_id
            interaction.client._connection.store_view(builder, msg_id)
        except (KeyError, ValueError):
            pass
    else:
        await interaction.followup.send(
            "Nao foi possivel abrir o builder do embed interno.",
            ephemeral=True,
        )


async def _patch_embed_interno_builder(
    interaction: discord.Interaction,
    builder: "EmbedInternoBuilderView",
) -> None:
    builder.rebuild()
    payload = _embed_interno_builder_payload(builder.embed_cfg, builder)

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
# SeparatorView (reutilizado pelo builder do rank e pelo embed interno)
# ===========================================================================

class RankSepTipoSelect(discord.ui.Select):
    def __init__(self, sep_view: "RankSeparatorView") -> None:
        self._sv = sep_view
        options = [
            discord.SelectOption(
                label="Com linha", value="com_linha",
                description="Adiciona uma linha divisoria visivel",
                default=sep_view._has_line is True,
            ),
            discord.SelectOption(
                label="Sem linha", value="sem_linha",
                description="Apenas espacamento, sem linha visivel",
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


class RankSepEspacoSelect(discord.ui.Select):
    def __init__(self, sep_view: "RankSeparatorView") -> None:
        self._sv = sep_view
        options = [
            discord.SelectOption(
                label="Pequeno", value="1",
                description="Espacamento reduzido entre blocos",
                default=sep_view._spacing == 1,
            ),
            discord.SelectOption(
                label="Grande", value="2",
                description="Espacamento amplo entre blocos",
                default=sep_view._spacing == 2,
            ),
        ]
        super().__init__(placeholder="Escolha o tamanho do espacamento", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._spacing = int(self.values[0])
        await self._sv._refresh(interaction)


class RankSepConfirmButton(discord.ui.Button):
    def __init__(self, sep_view: "RankSeparatorView") -> None:
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if self._sv._has_line is None:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Escolhe o Tipo antes de confirmar.", ephemeral=True
                )
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        block = {
            "type": "separator",
            "has_line": self._sv._has_line,
            "spacing": self._sv._spacing,
        }
        cfg = self._sv.target_cfg
        blocks = cfg.setdefault("blocks", [])
        idx = self._sv.edit_index
        if idx is not None and 0 <= idx < len(blocks):
            blocks[idx] = block
        else:
            blocks.append(block)

        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

        await self._sv.patch_fn(interaction, self._sv.builder)


class RankSepCancelButton(discord.ui.Button):
    def __init__(self, sep_view: "RankSeparatorView") -> None:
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


class RankSeparatorView(discord.ui.View):
    def __init__(
        self,
        builder: "RankBuilderView | EmbedInternoBuilderView",
        target_cfg: dict,
        patch_fn: Any,
        *,
        edit_index: int | None = None,
    ) -> None:
        super().__init__(timeout=120)
        self.builder = builder
        self.target_cfg = target_cfg
        self.patch_fn = patch_fn
        self.edit_index = edit_index
        self._sep_msg_id: int | None = None

        if edit_index is not None:
            block = target_cfg["blocks"][edit_index]
            self._has_line = block.get("has_line", False)
            self._spacing = block.get("spacing", 1)
        else:
            self._has_line = None
            self._spacing = 1

        self._build_items()

    def _build_items(self) -> None:
        self.clear_items()
        self.add_item(RankSepTipoSelect(self))
        self.add_item(RankSepEspacoSelect(self))
        self.add_item(RankSepConfirmButton(self))
        self.add_item(RankSepCancelButton(self))

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._build_items()
        try:
            await asyncio.wait_for(
                interaction.edit_original_response(
                    content=(
                        "### Configurar Separador\n"
                        "Escolha o tipo e o espacamento do separador."
                    ),
                    view=self,
                ),
                timeout=5.0,
            )
            if self._sep_msg_id:
                interaction.client._connection.store_view(self, self._sep_msg_id)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


async def _open_separator_view(
    interaction: discord.Interaction,
    builder: "RankBuilderView | EmbedInternoBuilderView",
    target_cfg: dict,
    patch_fn: Any,
    edit_index: int | None = None,
) -> None:
    sep_view = RankSeparatorView(builder, target_cfg, patch_fn, edit_index=edit_index)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(
                interaction.response.defer(ephemeral=True), timeout=2.5
            )
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    try:
        msg = await asyncio.wait_for(
            interaction.followup.send(
                content=(
                    "### Configurar Separador\n"
                    "Escolha o tipo e o espacamento do separador."
                ),
                view=sep_view,
                ephemeral=True,
                wait=True,
            ),
            timeout=6.0,
        )
        sep_view._sep_msg_id = msg.id
        interaction.client._connection.store_view(sep_view, msg.id)
    except (asyncio.TimeoutError, discord.HTTPException) as e:
        try:
            await interaction.followup.send(
                f"Nao foi possivel abrir o configurador do separador. ({e})",
                ephemeral=True,
            )
        except Exception:
            pass


# ===========================================================================
# Modais compartilhados (section, gallery, color) para ambos os builders
# ===========================================================================

class _SectionModal(discord.ui.Modal, title="Adicionar Texto / Secao"):
    image_url = discord.ui.TextInput(
        label="URL da imagem (opcional)", style=discord.TextStyle.short,
        required=False, max_length=512, placeholder="https://exemplo.com/banner.png",
    )
    text = discord.ui.TextInput(
        label="Texto (suporta markdown do Discord)", style=discord.TextStyle.paragraph,
        required=True, max_length=2000, placeholder="Descricao, instrucoes, variaveis...",
    )
    button_label = discord.ui.TextInput(
        label="Texto do botao (opcional)", style=discord.TextStyle.short,
        required=False, max_length=80, placeholder="Ex: Ver Regras",
    )
    button_url = discord.ui.TextInput(
        label="URL do botao (opcional)", style=discord.TextStyle.short,
        required=False, max_length=512, placeholder="https://exemplo.com",
    )

    def __init__(
        self,
        target_cfg: dict,
        patch_fn: Any,
        builder: Any,
        *,
        edit_index: int | None = None,
        modal_title: str = "Adicionar Texto / Secao",
    ) -> None:
        super().__init__(title=modal_title)
        self.target_cfg = target_cfg
        self.patch_fn = patch_fn
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = target_cfg["blocks"][edit_index]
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
        blocks = self.target_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await self.patch_fn(interaction, self.builder)


class _GalleryModal(discord.ui.Modal, title="Galeria de Imagens"):
    links = discord.ui.TextInput(
        label="Links de imagens (um por linha)", style=discord.TextStyle.paragraph,
        required=True, max_length=4000,
        placeholder="https://exemplo.com/imagem1.png\nhttps://exemplo.com/imagem2.png",
    )
    posicao = discord.ui.TextInput(
        label="Posicao da galeria  [topo / rodape]", style=discord.TextStyle.short,
        required=True, max_length=10, placeholder="topo  ou  rodape", default="topo",
    )

    def __init__(
        self,
        target_cfg: dict,
        patch_fn: Any,
        builder: Any,
        *,
        edit_index: int | None = None,
    ) -> None:
        super().__init__()
        self.target_cfg = target_cfg
        self.patch_fn = patch_fn
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = target_cfg["blocks"][edit_index]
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
        return "footer"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        urls = [u.strip() for u in (self.links.value or "").strip().splitlines() if u.strip()][:10]
        if not urls:
            try:
                await interaction.followup.send(
                    "Nenhum link valido fornecido.", ephemeral=True
                )
            except Exception:
                pass
            return
        position = self._parse_position(self.posicao.value)
        block = {"type": "gallery", "images": urls, "position": position}
        blocks = self.target_cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await self.patch_fn(interaction, self.builder)


class _ColorModal(discord.ui.Modal, title="Definir Cor da Borda"):
    hex_color = discord.ui.TextInput(
        label="Cor em hexadecimal (sem #)", placeholder="Ex: 2ECC71",
        max_length=7, required=True,
    )

    def __init__(self, target_cfg: dict, patch_fn: Any, builder: Any) -> None:
        super().__init__()
        self.target_cfg = target_cfg
        self.patch_fn = patch_fn
        self.builder = builder
        self.hex_color.default = hex(target_cfg.get("color", 0x2ECC71))[2:].upper()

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
                    "Cor invalida. Use formato hexadecimal sem #, ex: `2ECC71`.",
                    ephemeral=True,
                )
            except Exception:
                pass
            return
        self.target_cfg["color"] = color
        await self.patch_fn(interaction, self.builder)


# ===========================================================================
# Selects genericos de controlo (Add / Edit) reutilizados em ambos os builders
# ===========================================================================

class _AddItemSelect(discord.ui.Select):
    def __init__(
        self,
        target_cfg: dict,
        patch_fn: Any,
        builder: Any,
        *,
        row: int = 0,
        section_title: str = "Adicionar Texto / Secao",
    ) -> None:
        self.target_cfg = target_cfg
        self.patch_fn = patch_fn
        self.builder = builder
        self._section_title = section_title
        options = [
            discord.SelectOption(label="Texto / Secao", value="section", description="Texto com botao de link opcional"),
            discord.SelectOption(label="Galeria", value="gallery", description="Imagem grande acima ou abaixo do texto"),
            discord.SelectOption(label="Separador", value="separator", description="Linha ou espaco entre blocos"),
            discord.SelectOption(label="Resetar Tudo", value="reset", description="Remove todos os blocos configurados"),
        ]
        super().__init__(placeholder="Adicionar item", options=options, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        btype = self.values[0]

        if btype == "reset":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            self.target_cfg["blocks"] = []
            await self.patch_fn(interaction, self.builder)

        elif btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(
                            _SectionModal(self.target_cfg, self.patch_fn, self.builder, modal_title=self._section_title)
                        ),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass

        elif btype == "separator":
            await _open_separator_view(interaction, self.builder, self.target_cfg, self.patch_fn)

        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(
                            _GalleryModal(self.target_cfg, self.patch_fn, self.builder)
                        ),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class _EditItemSelect(discord.ui.Select):
    def __init__(
        self,
        target_cfg: dict,
        patch_fn: Any,
        builder: Any,
        *,
        row: int = 1,
        section_title: str = "Editar Texto / Secao",
    ) -> None:
        self.target_cfg = target_cfg
        self.patch_fn = patch_fn
        self.builder = builder
        self._section_title = section_title

        blocks = target_cfg.get("blocks", [])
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
                label=f"[{i + 1}] {label}", value=str(i),
                description=(preview[:50] if preview else "Clica para editar"),
            ))

        disabled = not options
        if disabled:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]

        super().__init__(placeholder="Editar item", options=options, disabled=disabled, row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.values[0] == "_none":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            return

        idx = int(self.values[0])
        block = self.target_cfg["blocks"][idx]
        btype = block.get("type")

        if btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(
                            _SectionModal(self.target_cfg, self.patch_fn, self.builder, edit_index=idx, modal_title=self._section_title)
                        ),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        elif btype == "separator":
            await _open_separator_view(interaction, self.builder, self.target_cfg, self.patch_fn, edit_index=idx)
        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(
                            _GalleryModal(self.target_cfg, self.patch_fn, self.builder, edit_index=idx)
                        ),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        else:
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


# ===========================================================================
# RankBuilderView — builder do rank publico (igual ao anterior, refatorado)
# ===========================================================================

class RankColorButton(discord.ui.Button):
    def __init__(self, builder: "RankBuilderView") -> None:
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(
                    interaction.response.send_modal(
                        _ColorModal(self.builder.rank_cfg, _patch_rank_builder, self.builder)
                    ),
                    timeout=2.5,
                )
            except (asyncio.TimeoutError, discord.HTTPException):
                pass


class RankSaveButton(discord.ui.Button):
    def __init__(self, builder: "RankBuilderView") -> None:
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        blocks = self.builder.rank_cfg.get("blocks", [])
        if not blocks:
            msg_payload = {
                "components": [{"type": 10, "content": "Adiciona pelo menos um bloco antes de salvar."}],
                "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
            }
            if self.builder.message_id:
                await _http_patch_followup(interaction, self.builder.message_id, msg_payload)
            else:
                try:
                    await interaction.followup.send("Adiciona pelo menos um bloco antes de salvar.", ephemeral=True)
                except Exception:
                    pass
            return

        bot = self.builder.config_view.bot
        cfg = _get_section(bot, interaction.guild_id)
        cfg["rank_embed_cfg"] = copy.deepcopy(self.builder.rank_cfg)
        bot.save_guild_config()

        confirm_payload = {
            "components": [{"type": 10, "content": "**Configuracao do rank guardada com sucesso!**\nPodes fechar esta janela."}],
            "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
        }
        if self.builder.message_id:
            await _http_patch_followup(interaction, self.builder.message_id, confirm_payload)
        else:
            try:
                await interaction.followup.send("Guardado com sucesso!", ephemeral=True)
            except Exception:
                pass


class RankSendButton(discord.ui.Button):
    def __init__(self, builder: "RankBuilderView") -> None:
        super().__init__(label="Enviar", style=discord.ButtonStyle.primary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        blocks = self.builder.rank_cfg.get("blocks", [])
        if not blocks:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Adiciona pelo menos um bloco antes de enviar.", ephemeral=True
                )
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        guild = interaction.guild
        if guild is None:
            return

        text_channels = [
            ch for ch in guild.text_channels
            if ch.permissions_for(guild.me).send_messages
        ][:25]

        if not text_channels:
            await interaction.followup.send("Nenhum canal de texto disponivel para envio.", ephemeral=True)
            return

        view = RankChannelSelectView(self.builder, text_channels)
        await interaction.followup.send("Escolha o canal onde o rank sera enviado:", view=view, ephemeral=True)


class RankBuilderView(discord.ui.View):
    def __init__(self, config_view: "ConfigView", rank_cfg: dict) -> None:
        super().__init__(timeout=600)
        self.config_view = config_view
        self.rank_cfg: dict = rank_cfg
        self.message_id: int | None = None
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(_AddItemSelect(self.rank_cfg, _patch_rank_builder, self, row=0))
        self.add_item(_EditItemSelect(self.rank_cfg, _patch_rank_builder, self, row=1))
        self.add_item(RankColorButton(self))
        self.add_item(RankSaveButton(self))
        self.add_item(RankSendButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()


# ===========================================================================
# EmbedInternoBuilderView — builder do embed interno de cada area
# ===========================================================================

class EmbedInternoSaveButton(discord.ui.Button):
    def __init__(self, builder: "EmbedInternoBuilderView") -> None:
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        blocks = self.builder.embed_cfg.get("blocks", [])
        if not blocks:
            msg_payload = {
                "components": [{"type": 10, "content": "Adiciona pelo menos um bloco antes de salvar."}],
                "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
            }
            if self.builder.message_id:
                await _http_patch_followup(interaction, self.builder.message_id, msg_payload)
            return

        bot = self.builder.bot
        section = _get_section(bot, interaction.guild_id)

        if self.builder.is_custom:
            area = section["areas"].get(self.builder.area_id)
            if area is not None:
                area["embed_interno"] = copy.deepcopy(self.builder.embed_cfg)
        else:
            area = section["standard_areas"].get(self.builder.area_key)
            if area is not None:
                area["embed_interno"] = copy.deepcopy(self.builder.embed_cfg)

        bot.save_guild_config()

        confirm_payload = {
            "components": [{"type": 10, "content": "**Embed interno salvo com sucesso!**\nPodes fechar esta janela."}],
            "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
        }
        if self.builder.message_id:
            await _http_patch_followup(interaction, self.builder.message_id, confirm_payload)
        else:
            try:
                await interaction.followup.send("Embed interno salvo!", ephemeral=True)
            except Exception:
                pass


class EmbedInternoVarsButton(discord.ui.Button):
    def __init__(self, builder: "EmbedInternoBuilderView") -> None:
        super().__init__(label="Ver Variaveis", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        var_key = "custom" if self.builder.is_custom else self.builder.area_key
        vars_list = _AREA_VARS.get(var_key, _AREA_VARS["custom"])
        lines = [f"`{var}` — {desc}" for var, desc in vars_list]
        content = "### Variaveis disponiveis\n\n" + "\n".join(lines)

        try:
            await interaction.followup.send(content, ephemeral=True)
        except Exception:
            pass


class EmbedInternoColorButton(discord.ui.Button):
    def __init__(self, builder: "EmbedInternoBuilderView") -> None:
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(
                    interaction.response.send_modal(
                        _ColorModal(self.builder.embed_cfg, _patch_embed_interno_builder, self.builder)
                    ),
                    timeout=2.5,
                )
            except (asyncio.TimeoutError, discord.HTTPException):
                pass


class EmbedInternoBuilderView(discord.ui.View):
    """Builder de embed interno de uma area especifica. Sem dropdown de area."""

    def __init__(
        self,
        bot: OrionBot,
        embed_cfg: dict,
        *,
        area_key: str = "",
        area_id: str = "",
        is_custom: bool = False,
    ) -> None:
        super().__init__(timeout=600)
        self.bot = bot
        self.embed_cfg: dict = embed_cfg
        self.area_key = area_key
        self.area_id = area_id
        self.is_custom = is_custom
        self.message_id: int | None = None
        self._add_items()

    def _add_items(self) -> None:
        section_title = "Adicionar Texto / Secao"
        self.add_item(_AddItemSelect(self.embed_cfg, _patch_embed_interno_builder, self, row=0, section_title=section_title))
        self.add_item(_EditItemSelect(self.embed_cfg, _patch_embed_interno_builder, self, row=1, section_title="Editar Texto / Secao"))
        self.add_item(EmbedInternoColorButton(self))
        self.add_item(EmbedInternoSaveButton(self))
        self.add_item(EmbedInternoVarsButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()


# ===========================================================================
# RankAreaSelect — dropdown publico com areas (usa embed interno se disponivel)
# ===========================================================================

class RankAreaSelect(discord.ui.Select):
    def __init__(self, bot: OrionBot, guild: discord.Guild, section: dict[str, Any]) -> None:
        self._bot = bot
        self._guild = guild
        self._section = section

        options: list[discord.SelectOption] = []

        standard_areas_cfg = section.get("standard_areas", {})
        for area_key, info in STANDARD_AREAS.items():
            area_cfg = standard_areas_cfg.get(area_key, {})
            if area_cfg.get("enabled", False):
                options.append(
                    discord.SelectOption(
                        label=info["label"],
                        value=f"std:{area_key}",
                        description="Area padrao do sistema",
                    )
                )

        areas: dict[str, Any] = section.get("areas") or {}
        for area_id, area_data in areas.items():
            if area_data.get("enabled", False):
                options.append(
                    discord.SelectOption(
                        label=area_data.get("name", f"Area {area_id}"),
                        value=f"custom:{area_id}",
                        description="Area customizada",
                    )
                )

        if not options:
            options = [
                discord.SelectOption(
                    label="Nenhuma area configurada",
                    value="__none__",
                    description="Configure areas no painel de pontuacao",
                )
            ]

        super().__init__(
            placeholder="Selecione uma area para ver o ranking",
            options=options[:25],
            row=0,
        )

    # ------------------------------------------------------------------
    # Fallback: texto hardcoded quando nao ha embed interno
    # ------------------------------------------------------------------

    def _build_fallback_text(
        self,
        area_key: str,
        area_label: str,
        guild_id: int,
        area_data: dict[str, Any] | None = None,
    ) -> str:
        if area_key == "movcall":
            ranking = _get_movcall_ranking(guild_id)
            header = f"### Ranking Top 10 — {area_label}"
            if not ranking:
                body = "*Sem registos de tempo em call ainda.*"
            else:
                lines = [f"{_pos_emoji(i+1)} <@{uid}> — {_format_seconds(secs)}" for i, (uid, secs) in enumerate(ranking[:10])]
                body = "\n".join(lines)
        elif area_key == "movchat":
            ranking = _get_movchat_ranking(guild_id)
            header = f"### Ranking Top 10 — {area_label}"
            if not ranking:
                body = "*Sem registos de mensagens ainda.*"
            else:
                lines = [f"{_pos_emoji(i+1)} <@{uid}> — {val} msgs" for i, (uid, val) in enumerate(ranking[:10])]
                body = "\n".join(lines)
        elif area_data is not None:
            ranking = _get_custom_ranking(area_data)
            header = f"### Ranking Top 10 — {area_label}"
            if not ranking:
                body = "*Sem pontuacoes registadas nesta area.*"
            else:
                lines = [f"{_pos_emoji(i+1)} <@{uid}> — {pts} pts" for i, (uid, pts) in enumerate(ranking[:10])]
                body = "\n".join(lines)
        else:
            ranking = _get_standard_ranking(guild_id, area_key)
            header = f"### Ranking Top 10 — {area_label}"
            if not ranking:
                body = "*Sem pontuacoes registadas nesta area.*"
            else:
                lines = [f"{_pos_emoji(i+1)} <@{uid}> — {pts} pts" for i, (uid, pts) in enumerate(ranking[:10])]
                body = "\n".join(lines)
        return f"{header}\n\n{body}"

    # ------------------------------------------------------------------
    # Callback principal
    # ------------------------------------------------------------------

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(
                    interaction.response.defer(ephemeral=True), timeout=2.5
                )
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        value = self.values[0]
        if value == "__none__":
            try:
                await interaction.followup.send(
                    "Nenhuma area habilitada. Configure no painel de pontuacao.",
                    ephemeral=True,
                )
            except Exception:
                pass
            return

        guild = interaction.guild
        if guild is None:
            return

        section = _get_section(self._bot, guild.id)
        viewer_id = interaction.user.id

        if value.startswith("std:"):
            area_key = value[4:]
            info = STANDARD_AREAS.get(area_key, {})
            area_label = info.get("label", area_key)
            area_cfg = section.get("standard_areas", {}).get(area_key, {})
            embed_interno = area_cfg.get("embed_interno") or {}

            if embed_interno.get("blocks"):
                final_inner = _build_v2_components_with_vars(
                    embed_interno,
                    area_key=area_key,
                    guild_id=guild.id,
                    viewer_id=viewer_id,
                )
            else:
                fallback = self._build_fallback_text(area_key, area_label, guild.id)
                final_inner = [{"type": 10, "content": fallback}]

            color = embed_interno.get("color")

        elif value.startswith("custom:"):
            area_id = value[7:]
            areas = section.get("areas") or {}
            area_data = areas.get(area_id, {})
            area_label = area_data.get("name", f"Area {area_id}")
            embed_interno = area_data.get("embed_interno") or {}

            if embed_interno.get("blocks"):
                final_inner = _build_v2_components_with_vars(
                    embed_interno,
                    area_key="custom",
                    guild_id=guild.id,
                    viewer_id=viewer_id,
                    area_data=area_data,
                )
            else:
                fallback = self._build_fallback_text("custom", area_label, guild.id, area_data=area_data)
                final_inner = [{"type": 10, "content": fallback}]

            color = embed_interno.get("color")
        else:
            return

        if not final_inner:
            final_inner = [{"type": 10, "content": "*Nenhum conteudo configurado.*"}]

        container: dict = {"type": 17, "components": final_inner}
        if color is not None:
            container["accent_color"] = color

        ephemeral_payload = {
            "components": [container],
            "flags": (1 << 6) | (1 << 15),
            "embeds": [],
            "attachments": [],
            "content": "",
        }

        try:
            route = discord.http.Route(
                "POST",
                "/webhooks/{application_id}/{interaction_token}",
                application_id=interaction.application_id,
                interaction_token=interaction.token,
            )
            await interaction.client.http.request(route, json=ephemeral_payload)
        except discord.HTTPException as exc:
            log.warning("[RankAreaSelect] falha ao enviar followup efemero: %s", exc)
            try:
                await interaction.followup.send("Erro ao carregar o ranking.", ephemeral=True)
            except Exception:
                pass


class RankAreaDropdownView(discord.ui.View):
    def __init__(self, bot: OrionBot, guild: discord.Guild, section: dict[str, Any]) -> None:
        super().__init__(timeout=None)
        self.add_item(RankAreaSelect(bot, guild, section))


# ===========================================================================
# RankChannelSelect — envia a mensagem pelo proprio bot
# ===========================================================================

class RankChannelSelect(discord.ui.Select):
    def __init__(self, builder: "RankBuilderView", channels: list[discord.TextChannel]) -> None:
        options = [
            discord.SelectOption(
                label=f"#{ch.name}", value=str(ch.id),
                description=ch.category.name if ch.category else None,
            )
            for ch in channels
        ]
        super().__init__(placeholder="Selecione o canal de destino...", options=options, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        guild = interaction.guild
        if guild is None:
            return

        channel_id = int(self.values[0])
        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            await interaction.followup.send("Canal invalido.", ephemeral=True)
            return

        bot = self.builder.config_view.bot
        section = _get_section(bot, guild.id)

        rank_dropdown_view = RankAreaDropdownView(bot, guild, section)
        payload = _rank_message_payload(self.builder.rank_cfg, rank_dropdown_view)

        try:
            route = discord.http.Route(
                "POST",
                "/channels/{channel_id}/messages",
                channel_id=channel.id,
            )
            data = await bot.http.request(route, json=payload)

            if data and data.get("id"):
                msg_id = int(data["id"])
                bot._connection.store_view(rank_dropdown_view, msg_id)
                _save_rank_message(guild.id, channel.id, msg_id)

            await interaction.followup.send(
                f"Rank enviado em {channel.mention} com sucesso!", ephemeral=True
            )

        except discord.Forbidden:
            await interaction.followup.send(
                "Sem permissao para enviar mensagens nesse canal.", ephemeral=True,
            )
        except discord.HTTPException as exc:
            log.warning("[EnviarRank] falha ao enviar mensagem: %s", exc)
            await interaction.followup.send(f"Falha ao enviar o rank: {exc}", ephemeral=True)


class RankChannelSelectView(discord.ui.View):
    def __init__(self, builder: "RankBuilderView", channels: list[discord.TextChannel]) -> None:
        super().__init__(timeout=60)
        self.add_item(RankChannelSelect(builder, channels))


# ===========================================================================
# Embeds do painel de configuracao
# ===========================================================================

def build_score_embed(bot: OrionBot, guild: discord.Guild, config: Mapping[str, Any]) -> discord.Embed:
    section_config: dict[str, Any] = dict(DEFAULTS)
    section_config.update(config.get(SECTION, {}) or {})

    enabled = bool(section_config.get("enabled", False))
    status = "(Ativado)" if enabled else "(Desativado)"

    role_ids = section_config.get("allowed_role_ids") or []
    roles_text = ", ".join(f"<@&{rid}>" for rid in role_ids) if role_ids else "Nao Definido"

    log_channel_id = section_config.get("log_channel_id")
    log_text = f"<#{log_channel_id}>" if log_channel_id else "Nao foi definido."

    def toggle_text(area_key: str) -> str:
        area = (section_config.get("standard_areas") or {}).get(area_key, {})
        return "Ativado" if area.get("enabled") else "Desativado"

    areas = section_config.get("areas") or {}

    embed = make_embed(bot, guild, title=f"Configuracoes - Sistema de Pontuacao - {guild.name}", description="")
    embed.add_field(
        name="Informacoes",
        value=f"Status: {status}\nCargos Permitidos: {roles_text}\nCanal de Logs: {log_text}",
        inline=False,
    )
    embed.add_field(
        name="Opcoes",
        value=(
            f"Migracao: {toggle_text('migration')}\n"
            f"Recrutamento: {toggle_text('recruitment')}\n"
            f"Registro: {toggle_text('registration')}\n"
            f"Mov.Call: {toggle_text('movcall')}\n"
            f"Mov.Chat: {toggle_text('movchat')}\n"
            f"Areas Customizadas: {len(areas)}"
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name}", icon_url=guild.icon.url if guild.icon else None)
    return embed


def build_configure_area_embed(bot: OrionBot, guild: discord.Guild, config: Mapping[str, Any]) -> discord.Embed:
    section_config: dict[str, Any] = dict(DEFAULTS)
    section_config.update(config.get(SECTION, {}) or {})
    areas = section_config.get("areas") or {}
    embed = make_embed(
        bot, guild,
        title=f"Configurar Area - Sistema de Pontuacao - {guild.name}",
        description="Escolha o tipo de area que deseja configurar:\n\nSelecione entre areas padrao do sistema ou areas customizadas criadas por voce.",
    )
    embed.add_field(name="Areas Padrao", value="Migracao, Recrutamento, Registro, Mov.Call e Mov.Chat\nAreas fixas do sistema", inline=True)
    embed.add_field(name="Areas Customizadas", value=f"{len(areas)} areas criadas\nAreas personalizadas", inline=True)
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name}", icon_url=guild.icon.url if guild.icon else None)
    return embed


def build_standard_areas_embed(bot: OrionBot, guild: discord.Guild, config: Mapping[str, Any]) -> discord.Embed:
    lines = [f"{info['label']} - {info['description']}" for info in STANDARD_AREAS.values()]
    embed = make_embed(
        bot, guild,
        title=f"Configurar Areas Padrao - Sistema de Pontuacao - {guild.name}",
        description="Selecione qual area padrao voce deseja configurar:\n\nEscolha uma das areas fixas do sistema para configurar pontos, cargos e outras opcoes.",
    )
    embed.add_field(name="Areas Disponiveis", value="\n".join(lines), inline=False)
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name}", icon_url=guild.icon.url if guild.icon else None)
    return embed


def build_standard_area_config_embed(
    bot: OrionBot, guild: discord.Guild, config: Mapping[str, Any], area_key: str
) -> discord.Embed:
    section_config: dict[str, Any] = config.get(SECTION, {}) or {}
    info = STANDARD_AREAS[area_key]

    if area_key == "movcall":
        area = (section_config.get("standard_areas") or {}).get(area_key, {}) or _default_movcall_area()
        enabled = bool(area.get("enabled"))
        minutes = int(area.get("minutes_per_cycle", 5))
        points = int(area.get("points_per_cycle", 30))
        role_ids = area.get("monitored_role_ids") or []
        has_embed = bool((area.get("embed_interno") or {}).get("blocks"))
        embed = make_embed(bot, guild, title=f"Configurar {info['label']} - Sistema de Pontuacao", description="")
        embed.add_field(name="Configurando:", value=f"{info['label'].upper()}", inline=False)
        embed.add_field(name="Status Atual", value=f"{'Ativado' if enabled else 'Desativado'}", inline=False)
        embed.add_field(name="Cargos", value=f"{len(role_ids)} configurados", inline=False)
        embed.add_field(name="Pontos", value=f"{points} pontos", inline=False)
        embed.add_field(name="Tempo", value=f"{minutes} minutos", inline=False)
        embed.add_field(name="Configuracao", value=f"{minutes} minutos em call = {points} pontos", inline=False)
        embed.add_field(name="Embed Interno", value="Configurado" if has_embed else "Nao configurado", inline=False)

    elif area_key == "movchat":
        area = (section_config.get("standard_areas") or {}).get(area_key, {}) or _default_movchat_area()
        enabled = bool(area.get("enabled"))
        msgs_cycle = int(area.get("messages_per_cycle", 10))
        points = int(area.get("points_per_cycle", 5))
        role_ids = area.get("monitored_role_ids") or []
        channel_ids = area.get("monitored_channel_ids") or []
        has_embed = bool((area.get("embed_interno") or {}).get("blocks"))
        embed = make_embed(bot, guild, title=f"Configurar {info['label']} - Sistema de Pontuacao", description="")
        embed.add_field(name="Configurando:", value=f"{info['label'].upper()}", inline=False)
        embed.add_field(name="Status Atual", value=f"{'Ativado' if enabled else 'Desativado'}", inline=False)
        embed.add_field(name="Cargos", value=f"{len(role_ids)} configurados", inline=False)
        embed.add_field(name="Canais Monitorados", value=f"{len(channel_ids)} configurados", inline=False)
        embed.add_field(name="Pontos", value=f"{points} pontos", inline=False)
        embed.add_field(name="Mensagens por Ciclo", value=f"{msgs_cycle} mensagens", inline=False)
        embed.add_field(name="Configuracao", value=f"A cada {msgs_cycle} mensagens = {points} pontos", inline=False)
        embed.add_field(name="Embed Interno", value="Configurado" if has_embed else "Nao configurado", inline=False)

    else:
        area = (section_config.get("standard_areas") or {}).get(area_key, {}) or _default_standard_area()
        enabled = bool(area.get("enabled"))
        cycle_size = int(area.get("cycle_size", 0))
        points = int(area.get("points_per_cycle", 0))
        role_ids = area.get("monitored_role_ids") or []
        has_embed = bool((area.get("embed_interno") or {}).get("blocks"))
        embed = make_embed(bot, guild, title=f"Configurar {info['label']} - Sistema de Pontuacao", description="")
        embed.add_field(name="Configurando:", value=f"{info['label'].upper()}", inline=False)
        embed.add_field(name="Status Atual", value=f"{'Ativado' if enabled else 'Desativado'}", inline=False)
        embed.add_field(name="Cargos", value=f"{len(role_ids)} configurados", inline=False)
        embed.add_field(name="Pontos", value=f"{points} pontos", inline=False)
        embed.add_field(name="Quantidade", value=f"{cycle_size} acoes", inline=False)
        embed.add_field(name="Configuracao", value=f"A cada {cycle_size} acoes = {points} pontos", inline=False)
        embed.add_field(name="Embed Interno", value="Configurado" if has_embed else "Nao configurado", inline=False)

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name}", icon_url=guild.icon.url if guild.icon else None)
    return embed


def build_custom_areas_embed(bot: OrionBot, guild: discord.Guild, config: Mapping[str, Any]) -> discord.Embed:
    section_config: dict[str, Any] = dict(DEFAULTS)
    section_config.update(config.get(SECTION, {}) or {})
    areas: dict[str, Any] = section_config.get("areas") or {}

    embed = make_embed(
        bot, guild,
        title=f"Configurar Areas Customizadas - Sistema de Pontuacao - {guild.name}",
        description="Escolha uma das suas areas personalizadas para configurar cargos e outras opcoes.",
    )

    if areas:
        linhas = [
            f"- {data.get('name', aid)} - {'Ativado' if data.get('enabled') else 'Desativado'}"
            for aid, data in areas.items()
        ]
        embed.add_field(name=f"Suas Areas ({len(areas)}/{MAX_CUSTOM_AREAS})", value="\n".join(linhas), inline=False)
    else:
        embed.add_field(name=f"Suas Areas (0/{MAX_CUSTOM_AREAS})", value="Nenhuma area customizada criada ainda.", inline=False)

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name}", icon_url=guild.icon.url if guild.icon else None)
    return embed


def build_custom_area_config_embed(
    bot: OrionBot, guild: discord.Guild, area_id: str, area_data: dict[str, Any]
) -> discord.Embed:
    nome = area_data.get("name", area_id)
    enabled = bool(area_data.get("enabled"))
    role_ids: list[int] = area_data.get("role_ids") or []
    has_embed = bool((area_data.get("embed_interno") or {}).get("blocks"))

    embed = make_embed(bot, guild, title=f"Configurar {nome} - Sistema de Pontuacao", description="")
    embed.add_field(name="Configurando:", value=f"{nome.upper()}", inline=False)
    embed.add_field(name="Status Atual", value=f"{'Ativado' if enabled else 'Desativado'}", inline=False)
    embed.add_field(name="Cargos", value=f"{len(role_ids)} configurados", inline=False)
    embed.add_field(name="Embed Interno", value="Configurado" if has_embed else "Nao configurado", inline=False)
    embed.add_field(
        name="Informacao",
        value="Esta e uma area personalizada. Os pontos serao atribuidos por comando.\nExemplo: !addpontos @usuario 10",
        inline=False,
    )

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name}", icon_url=guild.icon.url if guild.icon else None)
    return embed


async def build_panel(guild: discord.Guild, bot: OrionBot, config: Mapping[str, Any]) -> discord.Embed:
    current = bot.get_config_section(guild.id, SECTION)
    if not current:
        current.update(DEFAULTS)
        bot.save_guild_config()
    return build_score_embed(bot, guild, config)


# ===========================================================================
# Embeds do painel !pontosstaff
# ===========================================================================

def _build_pontosstaff_main_embed_and_view(
    bot: OrionBot,
    guild: discord.Guild,
    target: discord.Member,
    section: dict[str, Any],
    owner_id: int,
) -> tuple[discord.Embed, "PontosStaffMainView"]:
    standard_points = _get_user_standard_points(guild.id, target.id)
    areas: dict[str, Any] = section.get("areas") or {}

    embed = discord.Embed(
        title=f"Gerenciar Pontos - {target.display_name}",
        description="Sistema de pontuacao de staff ativo. Visualize e gerencie os pontos do usuario nas diferentes areas disponiveis.",
        color=discord.Color.from_str("#E91E8C"),
    )

    standard_lines = (
        f"Migracao: {standard_points.get('migration', 0)} pontos\n"
        f"Recrutamento: {standard_points.get('recruitment', 0)} pontos\n"
        f"Registro: {standard_points.get('registration', 0)} pontos\n"
        f"Mov.Call: {standard_points.get('movcall', 0)} pontos\n"
        f"Mov.Chat: {standard_points.get('movchat', 0)} pontos"
    )
    embed.add_field(name="Areas Padrao\nPontuacao nas areas principais do sistema:", value=standard_lines, inline=False)

    if areas:
        custom_lines = ""
        for idx, (area_id, area_data) in enumerate(areas.items(), start=1):
            nome = area_data.get("name", f"Area {area_id}")
            pts = area_data.get("points", {}).get(str(target.id), 0)
            custom_lines += f"{idx}. {nome}:\n{pts} pontos\n"
        embed.add_field(name="Areas Customizadas\nPontuacao nas areas personalizadas:", value=custom_lines.strip(), inline=False)
    else:
        embed.add_field(name="Areas Customizadas\nPontuacao nas areas personalizadas:", value="Nenhuma area customizada criada ainda.", inline=False)

    if target.display_avatar:
        embed.set_thumbnail(url=target.display_avatar.url)
    embed.set_footer(text=f"{guild.name}", icon_url=guild.icon.url if guild.icon else None)

    view = PontosStaffMainView(bot, target, section, owner_id)
    return embed, view


# ===========================================================================
# Views para o painel !pontosstaff
# ===========================================================================

class PontosStaffStandardAreaSelect(discord.ui.Select):
    def __init__(self, target: discord.Member) -> None:
        options = [
            discord.SelectOption(label="Migracao", value="migration"),
            discord.SelectOption(label="Recrutamento", value="recruitment"),
            discord.SelectOption(label="Registro", value="registration"),
            discord.SelectOption(label="Mov.Call", value="movcall"),
            discord.SelectOption(label="Mov.Chat", value="movchat"),
        ]
        super().__init__(placeholder="Selecione uma area para gerenciar", options=options, row=0)
        self.target = target

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PontosStaffStandardView = self.view  # type: ignore[assignment]
        area_key = self.values[0]
        new_view = PontosStaffAreaActionView(
            bot=view.bot, target=self.target, area_key=area_key,
            area_nome=STANDARD_AREAS[area_key]["label"], is_custom=False,
            area_id=None, owner_id=view.owner_id,
        )
        guild = interaction.guild
        assert guild is not None
        standard_points = _get_user_standard_points(guild.id, self.target.id)
        pts = standard_points.get(area_key, 0)

        embed = discord.Embed(
            title=f"{STANDARD_AREAS[area_key]['label']} - {self.target.display_name}",
            description=f"Escolha a acao que deseja realizar:\n\nArea selecionada: {STANDARD_AREAS[area_key]['label']}\nPontos atuais: {pts}",
            color=discord.Color.from_str("#E91E8C"),
        )
        if self.target.display_avatar:
            embed.set_thumbnail(url=self.target.display_avatar.url)
        embed.set_footer(text=f"{guild.name}", icon_url=guild.icon.url if guild.icon else None)
        await interaction.response.edit_message(embed=embed, view=new_view)


class PontosStaffStandardView(discord.ui.View):
    def __init__(self, bot: OrionBot, target: discord.Member, owner_id: int) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.target = target
        self.owner_id = owner_id
        self.add_item(PontosStaffStandardAreaSelect(target))

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Apenas quem executou o comando pode usar estes botoes.", ephemeral=True)
            return
        assert interaction.guild is not None
        section = _get_section(self.bot, interaction.guild.id)
        embed, view = _build_pontosstaff_main_embed_and_view(self.bot, interaction.guild, self.target, section, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Apenas quem executou o comando pode usar estes botoes.", ephemeral=True)
            return False
        return True


class PontosStaffCustomAreaSelect(discord.ui.Select):
    def __init__(self, bot: OrionBot, target: discord.Member, section: dict[str, Any]) -> None:
        areas: dict[str, Any] = section.get("areas") or {}
        options = [
            discord.SelectOption(
                label=data.get("name", f"Area {aid}"), value=aid,
                description=f"{'Ativada' if data.get('enabled') else 'Desativada'}",
            )
            for aid, data in list(areas.items())[:25]
        ]
        if not options:
            options = [discord.SelectOption(label="Nenhuma area", value="__none__")]
        super().__init__(placeholder="Selecione uma area customizada para gerenciar", options=options, row=0)
        self._bot = bot
        self.target = target

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PontosStaffCustomView = self.view  # type: ignore[assignment]
        area_id = self.values[0]
        if area_id == "__none__":
            await interaction.response.send_message("Nenhuma area disponivel.", ephemeral=True)
            return
        assert interaction.guild is not None
        section = _get_section(self._bot, interaction.guild.id)
        area_data = section["areas"].get(area_id)
        if area_data is None:
            await interaction.response.send_message("Area nao encontrada.", ephemeral=True)
            return
        nome = area_data.get("name", area_id)
        pts = area_data.get("points", {}).get(str(self.target.id), 0)
        new_view = PontosStaffAreaActionView(
            bot=self._bot, target=self.target, area_key=area_id, area_nome=nome,
            is_custom=True, area_id=area_id, owner_id=view.owner_id,
        )
        embed = discord.Embed(
            title=f"{nome} - {self.target.display_name}",
            description=f"Escolha a acao que deseja realizar:\n\nArea selecionada: {nome}\nPontos atuais: {pts}",
            color=discord.Color.from_str("#E91E8C"),
        )
        if self.target.display_avatar:
            embed.set_thumbnail(url=self.target.display_avatar.url)
        embed.set_footer(text=f"{interaction.guild.name}", icon_url=interaction.guild.icon.url if interaction.guild.icon else None)
        await interaction.response.edit_message(embed=embed, view=new_view)


class PontosStaffCustomView(discord.ui.View):
    def __init__(self, bot: OrionBot, target: discord.Member, section: dict[str, Any], owner_id: int) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.target = target
        self.owner_id = owner_id
        self.add_item(PontosStaffCustomAreaSelect(bot, target, section))

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        section = _get_section(self.bot, interaction.guild.id)
        embed, view = _build_pontosstaff_main_embed_and_view(self.bot, interaction.guild, self.target, section, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Apenas quem executou o comando pode usar estes botoes.", ephemeral=True)
            return False
        return True


class PontosStaffAreaActionView(discord.ui.View):
    def __init__(
        self, bot: OrionBot, target: discord.Member, area_key: str, area_nome: str,
        is_custom: bool, area_id: str | None, owner_id: int,
    ) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.target = target
        self.area_key = area_key
        self.area_nome = area_nome
        self.is_custom = is_custom
        self.area_id = area_id
        self.owner_id = owner_id

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=0)
    async def voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        section = _get_section(self.bot, interaction.guild.id)
        if self.is_custom:
            embed = discord.Embed(
                title=f"Gerenciar Areas Customizadas - {self.target.display_name}",
                description="Selecione qual area customizada voce deseja gerenciar para este membro.",
                color=discord.Color.from_str("#E91E8C"),
            )
            if self.target.display_avatar:
                embed.set_thumbnail(url=self.target.display_avatar.url)
            embed.set_footer(text=f"{interaction.guild.name}", icon_url=interaction.guild.icon.url if interaction.guild.icon else None)
            view = PontosStaffCustomView(self.bot, self.target, section, self.owner_id)
        else:
            embed = discord.Embed(
                title=f"Gerenciar Areas Padrao - {self.target.display_name}",
                description="Selecione qual area padrao voce deseja gerenciar para este membro.",
                color=discord.Color.from_str("#E91E8C"),
            )
            if self.target.display_avatar:
                embed.set_thumbnail(url=self.target.display_avatar.url)
            embed.set_footer(text=f"{interaction.guild.name}", icon_url=interaction.guild.icon.url if interaction.guild.icon else None)
            view = PontosStaffStandardView(self.bot, self.target, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Adicionar Pontos", style=discord.ButtonStyle.success, row=0)
    async def adicionar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            PontosStaffModifyModal(view=self, action="add", title=f"Adicionar Pontos - {self.area_nome}")
        )

    @discord.ui.button(label="Remover Pontos", style=discord.ButtonStyle.primary, row=0)
    async def remover(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            PontosStaffModifyModal(view=self, action="remove", title=f"Remover Pontos - {self.area_nome}")
        )

    @discord.ui.button(label="Resetar Pontos", style=discord.ButtonStyle.danger, row=0)
    async def resetar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        section = _get_section(self.bot, interaction.guild.id)

        if self.is_custom and self.area_id:
            try:
                _custom_area_reset_points(section, self.area_id, self.target.id)
                self.bot.save_guild_config()
                novo_total = 0
            except KeyError:
                await interaction.response.send_message("Area nao encontrada.", ephemeral=True)
                return
        else:
            novo_total = _modify_standard_points(interaction.guild.id, self.area_key, self.target.id, 0, reset=True)

        embed = discord.Embed(
            title=f"Pontos Resetados - {self.area_nome}",
            description=f"Os pontos de {self.target.mention} na area {self.area_nome} foram resetados.",
            color=discord.Color.from_str("#E91E8C"),
        )
        embed.add_field(name="Total atual", value=f"{novo_total} pontos", inline=True)
        if self.target.display_avatar:
            embed.set_thumbnail(url=self.target.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        embed.set_footer(text=f"{interaction.guild.name}", icon_url=interaction.guild.icon.url if interaction.guild.icon else None)

        log_embed = _build_manage_points_log_embed(
            self.bot, interaction.guild, self.area_nome, interaction.user, self.target,
            action="reset", delta=0, novo_total=novo_total,
        )
        await _send_log_static(self.bot, interaction.guild, section, log_embed)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Apenas quem executou o comando pode usar estes botoes.", ephemeral=True)
            return False
        return True


class PontosStaffModifyModal(discord.ui.Modal):
    quantidade = discord.ui.TextInput(
        label="Quantidade de pontos", placeholder="Ex: 10", max_length=6, min_length=1,
    )

    def __init__(self, view: PontosStaffAreaActionView, action: str, title: str) -> None:
        super().__init__(title=title)
        self.panel_view = view
        self.action = action

    async def on_submit(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        raw = str(self.quantidade.value).strip()
        if not raw.isdigit() or int(raw) <= 0:
            await interaction.response.send_message("Valor invalido. Use um numero inteiro maior que 0.", ephemeral=True)
            return

        pontos = int(raw)
        section = _get_section(self.panel_view.bot, interaction.guild.id)

        if self.panel_view.is_custom and self.panel_view.area_id:
            try:
                if self.action == "add":
                    novo_total = _custom_area_add_points(section, self.panel_view.area_id, self.panel_view.target.id, pontos)
                else:
                    novo_total = _custom_area_remove_points(section, self.panel_view.area_id, self.panel_view.target.id, pontos)
                self.panel_view.bot.save_guild_config()
            except KeyError:
                await interaction.response.send_message("Area nao encontrada.", ephemeral=True)
                return
        else:
            delta = pontos if self.action == "add" else -pontos
            novo_total = _modify_standard_points(interaction.guild.id, self.panel_view.area_key, self.panel_view.target.id, delta)

        action_label = "Adicionados" if self.action == "add" else "Removidos"
        action_prefix = "+" if self.action == "add" else "-"
        color = discord.Color.green() if self.action == "add" else discord.Color.orange()

        embed = discord.Embed(
            title=f"Pontos {action_label} - {self.panel_view.area_nome}",
            description=f"{action_prefix}{pontos} pontos {action_label.lower()} para {self.panel_view.target.mention} na area {self.panel_view.area_nome}.",
            color=color,
        )
        embed.add_field(name="Total acumulado", value=f"{novo_total} pontos", inline=True)
        if self.panel_view.target.display_avatar:
            embed.set_thumbnail(url=self.panel_view.target.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        embed.set_footer(text=f"{interaction.guild.name}", icon_url=interaction.guild.icon.url if interaction.guild.icon else None)

        log_embed = _build_manage_points_log_embed(
            self.panel_view.bot, interaction.guild, self.panel_view.area_nome,
            interaction.user, self.panel_view.target, action=self.action, delta=pontos, novo_total=novo_total,
        )
        await _send_log_static(self.panel_view.bot, interaction.guild, section, log_embed)
        await interaction.response.send_message(embed=embed, ephemeral=True)


class PontosStaffMainView(discord.ui.View):
    def __init__(self, bot: OrionBot, target: discord.Member, section: dict[str, Any], owner_id: int) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.target = target
        self.owner_id = owner_id
        areas: dict[str, Any] = section.get("areas") or {}
        if not areas:
            self.gerenciar_custom.disabled = True

    @discord.ui.button(label="Gerenciar Areas Padrao", style=discord.ButtonStyle.primary, row=0)
    async def gerenciar_padrao(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        embed = discord.Embed(
            title=f"Gerenciar Areas Padrao - {self.target.display_name}",
            description="Selecione qual area padrao voce deseja gerenciar para este membro.",
            color=discord.Color.from_str("#E91E8C"),
        )
        if self.target.display_avatar:
            embed.set_thumbnail(url=self.target.display_avatar.url)
        embed.set_footer(text=f"{interaction.guild.name}", icon_url=interaction.guild.icon.url if interaction.guild.icon else None)
        view = PontosStaffStandardView(self.bot, self.target, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Gerenciar Areas Customizadas", style=discord.ButtonStyle.secondary, row=0)
    async def gerenciar_custom(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        section = _get_section(self.bot, interaction.guild.id)
        areas: dict[str, Any] = section.get("areas") or {}
        if not areas:
            await interaction.response.send_message("Nenhuma area customizada foi criada ainda.", ephemeral=True)
            return
        embed = discord.Embed(
            title=f"Gerenciar Areas Customizadas - {self.target.display_name}",
            description="Selecione qual area customizada voce deseja gerenciar para este membro.",
            color=discord.Color.from_str("#E91E8C"),
        )
        if self.target.display_avatar:
            embed.set_thumbnail(url=self.target.display_avatar.url)
        embed.set_footer(text=f"{interaction.guild.name}", icon_url=interaction.guild.icon.url if interaction.guild.icon else None)
        view = PontosStaffCustomView(self.bot, self.target, section, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Apenas quem executou o comando pode usar estes botoes.", ephemeral=True)
            return False
        return True


# ===========================================================================
# Log embeds
# ===========================================================================

def _build_manage_points_log_embed(
    bot: OrionBot, guild: discord.Guild, area_nome: str,
    operador: discord.abc.User, alvo: discord.abc.User,
    *, action: str, delta: int, novo_total: int,
) -> discord.Embed:
    bot_avatar_url = bot.user.display_avatar.url if bot.user else None
    action_labels = {"add": "Adicionou Pontos", "remove": "Removeu Pontos", "reset": "Resetou Pontos"}
    action_label = action_labels.get(action, "Modificou Pontos")
    prefix = "+" if action == "add" else ("-" if action == "remove" else "R")
    delta_str = f"{prefix}{delta}" if action != "reset" else "Reset"

    embed = discord.Embed(
        title=action_label,
        description=f"{operador.mention} {action_label.lower()} de {alvo.mention} na area {area_nome}.",
        color=discord.Color.from_str("#E91E8C"),
    )
    embed.set_author(name=f"Sistema de Pontuacao - {area_nome}", icon_url=bot_avatar_url)
    embed.set_thumbnail(url=alvo.display_avatar.url)
    embed.add_field(name="Alteracao", value=f"{delta_str} pontos", inline=True)
    embed.add_field(name="Total de Pontos", value=f"{novo_total} pontos", inline=True)
    embed.set_footer(text=f"Area: {area_nome} - {guild.name}", icon_url=bot_avatar_url)
    embed.timestamp = discord.utils.utcnow()
    return embed


async def _send_log_static(
    bot: OrionBot, guild: discord.Guild, section: dict[str, Any], embed: discord.Embed,
) -> None:
    log_channel_id = section.get("log_channel_id")
    if not log_channel_id:
        return
    log_channel = guild.get_channel(log_channel_id)
    if log_channel is None:
        try:
            log_channel = await guild.fetch_channel(log_channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            log.warning("[Pontuacao] falha ao buscar canal de log id=%s: %s", log_channel_id, exc)
            return
    if not isinstance(log_channel, (discord.TextChannel, discord.Thread)):
        return
    try:
        await log_channel.send(embed=embed)
    except discord.HTTPException as exc:
        log.warning("[Pontuacao] falha ao enviar log: %s", exc)


def _build_progress_log_embed(
    bot: OrionBot, guild: discord.Guild, area_label: str, user: discord.abc.User,
    *, progress_after: int, cycle_size: int, completed_cycle: bool,
    points_awarded: int, total_points: int, points_per_cycle: int,
) -> discord.Embed:
    bot_avatar_url = bot.user.display_avatar.url if bot.user else None
    label_map = {"Migracao": "migracoes", "Recrutamento": "recrutamentos", "Registro": "registros", "Mov.Chat": "mensagens"}
    acao_plural = label_map.get(area_label, "acoes")

    embed = discord.Embed(color=discord.Color.from_str("#E91E8C"))
    embed.set_author(name=f"Sistema de Pontuacao - {area_label}", icon_url=bot_avatar_url)
    embed.set_thumbnail(url=user.display_avatar.url)

    if completed_cycle:
        embed.title = "Bateu a Meta!"
        embed.description = f"{user.mention} completou {cycle_size} {acao_plural} e ganhou pontos!"
        embed.add_field(name="Pontos Ganhos", value=f"+{points_awarded} pontos", inline=True)
        embed.add_field(name="Total de Pontos", value=f"{total_points} pontos", inline=True)
        embed.add_field(name="Proximo Ciclo", value=f"{progress_after}/{cycle_size} {acao_plural}", inline=False)
        embed.add_field(name="\u200b", value=f"Faltam {cycle_size} para +{points_per_cycle} pontos", inline=False)
    else:
        embed.title = f"Progresso de {area_label}"
        embed.description = f"{user.mention} esta progredindo em {area_label}!"
        faltam = cycle_size - progress_after
        embed.add_field(name="Progresso Atual", value=f"{progress_after}/{cycle_size} {acao_plural}", inline=False)
        embed.add_field(name="Restam", value=f"{faltam} " + ("acao" if faltam == 1 else "acoes"), inline=False)
        embed.add_field(name="Proxima Recompensa", value=f"+{points_per_cycle} pontos", inline=False)

    embed.set_footer(text=f"Area: {area_label} - {guild.name}", icon_url=bot_avatar_url)
    embed.timestamp = discord.utils.utcnow()
    return embed


def _build_movcall_log_embed(
    bot: OrionBot, guild: discord.Guild, user: discord.abc.User,
    *, minutes_spent: int, seconds_spent: int, minutes_per_cycle: int,
    points_awarded: int, total_points: int,
) -> discord.Embed:
    bot_avatar_url = bot.user.display_avatar.url if bot.user else None
    embed = discord.Embed(color=discord.Color.from_str("#E91E8C"))
    embed.set_author(name="Sistema de Pontuacao - Tempo em Call", icon_url=bot_avatar_url)
    embed.set_thumbnail(url=user.display_avatar.url)

    if points_awarded > 0:
        embed.title = "Pontos Ganhos!"
        embed.description = (
            f"{user.mention} completou {minutes_spent} minutos e "
            f"{seconds_spent % 60} segundos em call e ganhou pontos!"
        )
    else:
        embed.title = "Sessao em Call"
        embed.description = (
            f"{user.mention} ficou {minutes_spent} minutos e "
            f"{seconds_spent % 60} segundos em call, mas nao completou o ciclo minimo de "
            f"{minutes_per_cycle} minutos."
        )

    embed.add_field(name="Pontos Ganhos", value=f"+{points_awarded} pontos", inline=True)
    embed.add_field(name="Total de Pontos", value=f"{total_points} pontos", inline=True)
    embed.add_field(name="Tempo de Sessao", value=f"{seconds_spent // 60} minutos e {seconds_spent % 60} segundos", inline=False)
    embed.set_footer(text=f"Area Tempo em Call - {guild.name}", icon_url=bot_avatar_url)
    embed.timestamp = discord.utils.utcnow()
    return embed


def _build_addpontos_log_embed(
    bot: OrionBot, guild: discord.Guild, area_nome: str,
    operador: discord.abc.User, alvo: discord.abc.User,
    *, pontos_adicionados: int, total_pontos: int,
) -> discord.Embed:
    bot_avatar_url = bot.user.display_avatar.url if bot.user else None
    embed = discord.Embed(
        title="Pontos Adicionados",
        description=f"{operador.mention} adicionou pontos a {alvo.mention} na area {area_nome}.",
        color=discord.Color.from_str("#E91E8C"),
    )
    embed.set_author(name=f"Sistema de Pontuacao - {area_nome}", icon_url=bot_avatar_url)
    embed.set_thumbnail(url=alvo.display_avatar.url)
    embed.add_field(name="Pontos Adicionados", value=f"+{pontos_adicionados} pontos", inline=True)
    embed.add_field(name="Total de Pontos", value=f"{total_pontos} pontos", inline=True)
    embed.set_footer(text=f"Area: {area_nome} - {guild.name}", icon_url=bot_avatar_url)
    embed.timestamp = discord.utils.utcnow()
    return embed


def _build_ephemeral_points_added_embed(
    guild: discord.Guild, area_label: str, *, points_per_cycle: int, cycle_size: int,
) -> discord.Embed:
    embed = discord.Embed(
        title=f"Configurar Pontos - {area_label}",
        description=f"Acao de {area_label} registrada com sucesso.\n\nValor atual: {points_per_cycle} pontos a cada {cycle_size} acoes de {area_label}.",
        color=discord.Color.from_str("#E91E8C"),
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.timestamp = discord.utils.utcnow()
    return embed


# ===========================================================================
# Modais auxiliares de configuracao
# ===========================================================================

class CreateAreaModal(discord.ui.Modal, title="Criar Nova Area"):
    nome = discord.ui.TextInput(
        label="Nome da area", placeholder="Exemplo: Suporte, Vendas, Moderacao",
        max_length=60, min_length=1,
    )

    def __init__(self, view: "ConfigView") -> None:
        super().__init__()
        self.panel_view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return

        section = _get_section(self.panel_view.bot, interaction.guild.id)
        areas: dict[str, Any] = section.setdefault("areas", {})

        if len(areas) >= MAX_CUSTOM_AREAS:
            await interaction.response.send_message(
                f"Limite de {MAX_CUSTOM_AREAS} areas customizadas atingido. Exclua uma area existente antes de criar uma nova.",
                ephemeral=True,
            )
            return

        nome = str(self.nome.value).strip()
        area_id = str(section.get("next_area_id", 1))
        areas[area_id] = _default_custom_area(nome)
        section["next_area_id"] = int(area_id) + 1
        self.panel_view.bot.save_guild_config()

        embed = discord.Embed(
            title="Area criada com sucesso!",
            description=f"A area {nome} foi criada e ja aparece nas areas customizadas.",
            color=discord.Color.from_str("#E91E8C"),
        )
        embed.add_field(name="ID da area", value=f"{area_id}", inline=True)
        embed.add_field(name="Status", value="Desativado", inline=True)
        embed.add_field(
            name="Proximos passos",
            value="Acesse Configurar Area > Areas Customizadas para ativar e definir os cargos responsaveis.\nUse !addpontos @usuario [pontos] para atribuir pontos manualmente.",
            inline=False,
        )
        if interaction.guild.icon:
            embed.set_thumbnail(url=interaction.guild.icon.url)
        embed.set_footer(text=f"{interaction.guild.name}", icon_url=interaction.guild.icon.url if interaction.guild.icon else None)

        embed_principal = build_score_embed(
            self.panel_view.bot, interaction.guild,
            self.panel_view.bot.get_guild_config(interaction.guild.id),
        )
        await interaction.response.edit_message(embed=embed_principal, view=self.panel_view)
        await interaction.followup.send(embed=embed, ephemeral=True)


class AllowedRolesModal(discord.ui.Modal, title="Cargos Permitidos"):
    cargos = discord.ui.TextInput(
        label="IDs ou mencoes dos cargos", style=discord.TextStyle.paragraph,
        placeholder="@Staff, @Moderador  ou  123456789012345678, 987654321098765432", required=False,
    )

    def __init__(self, view: "ConfigView", current_ids: list[int]) -> None:
        super().__init__()
        self.panel_view = view
        self.cargos.default = ", ".join(f"<@&{rid}>" for rid in current_ids) if current_ids else ""

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        raw = str(self.cargos.value)
        role_ids: list[int] = []
        for token in raw.replace("<@&", "").replace(">", "").split(","):
            token = token.strip()
            if token.isdigit():
                role_ids.append(int(token))
        section = _get_section(self.panel_view.bot, interaction.guild.id)
        section["allowed_role_ids"] = role_ids
        self.panel_view.bot.save_guild_config()
        await _refresh(interaction, self.panel_view)


class LogChannelModal(discord.ui.Modal, title="Canal de Logs"):
    canal = discord.ui.TextInput(
        label="ID ou mencao do canal",
        placeholder="#logs-pontuacao  ou  123456789012345678", required=False,
    )

    def __init__(self, view: "ConfigView", current_id: int | None) -> None:
        super().__init__()
        self.panel_view = view
        self.canal.default = f"<#{current_id}>" if current_id else ""

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        raw = str(self.canal.value).strip().replace("<#", "").replace(">", "")
        section = _get_section(self.panel_view.bot, interaction.guild.id)
        if not raw:
            section["log_channel_id"] = None
        elif raw.isdigit():
            section["log_channel_id"] = int(raw)
        else:
            await interaction.response.send_message("Canal invalido.", ephemeral=True)
            return
        self.panel_view.bot.save_guild_config()
        await _refresh(interaction, self.panel_view)


class MovCallConfigModal(discord.ui.Modal, title="Configurar Mov.Call"):
    minutos = discord.ui.TextInput(label="Minutos necessarios por ciclo", placeholder="Ex: 5", max_length=4)
    pontos = discord.ui.TextInput(label="Pontos concedidos por ciclo", placeholder="Ex: 30", max_length=6)

    def __init__(self, view: "StandardAreaConfigView") -> None:
        super().__init__()
        self.panel_view = view
        section = _get_section(view.bot, view._guild_id)
        area = section["standard_areas"].get("movcall", {})
        self.minutos.default = str(area.get("minutes_per_cycle", 5))
        self.pontos.default = str(area.get("points_per_cycle", 30))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        min_raw = self.minutos.value.strip()
        pts_raw = self.pontos.value.strip()
        if not min_raw.isdigit() or int(min_raw) <= 0:
            await interaction.response.send_message("Minutos invalidos. Use um numero inteiro maior que 0.", ephemeral=True)
            return
        if not pts_raw.isdigit() or int(pts_raw) < 0:
            await interaction.response.send_message("Pontos invalidos. Use um numero inteiro maior ou igual a 0.", ephemeral=True)
            return
        section = _get_section(self.panel_view.bot, interaction.guild.id)
        section["standard_areas"]["movcall"]["minutes_per_cycle"] = int(min_raw)
        section["standard_areas"]["movcall"]["points_per_cycle"] = int(pts_raw)
        self.panel_view.bot.save_guild_config()
        await self.panel_view.refresh(interaction)


class MovChatConfigModal(discord.ui.Modal, title="Configurar Mov.Chat"):
    mensagens = discord.ui.TextInput(label="Mensagens necessarias por ciclo", placeholder="Ex: 10", max_length=5)
    pontos = discord.ui.TextInput(label="Pontos concedidos por ciclo", placeholder="Ex: 5", max_length=6)

    def __init__(self, view: "StandardAreaConfigView") -> None:
        super().__init__()
        self.panel_view = view
        section = _get_section(view.bot, view._guild_id)
        area = section["standard_areas"].get("movchat", {})
        self.mensagens.default = str(area.get("messages_per_cycle", 10))
        self.pontos.default = str(area.get("points_per_cycle", 5))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        msgs_raw = self.mensagens.value.strip()
        pts_raw = self.pontos.value.strip()
        if not msgs_raw.isdigit() or int(msgs_raw) <= 0:
            await interaction.response.send_message("Quantidade de mensagens invalida.", ephemeral=True)
            return
        if not pts_raw.isdigit() or int(pts_raw) < 0:
            await interaction.response.send_message("Pontos invalidos.", ephemeral=True)
            return
        section = _get_section(self.panel_view.bot, interaction.guild.id)
        section["standard_areas"]["movchat"]["messages_per_cycle"] = int(msgs_raw)
        section["standard_areas"]["movchat"]["points_per_cycle"] = int(pts_raw)
        self.panel_view.bot.save_guild_config()
        await self.panel_view.refresh(interaction)


# ===========================================================================
# Botoes do painel principal de configuracao
# ===========================================================================

class VoltarButton(BackToModuleButton):
    pass


class AtivarButton(discord.ui.Button):
    def __init__(self, enabled: bool) -> None:
        super().__init__(
            label="Desativar" if enabled else "Ativar",
            style=discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        section["enabled"] = not bool(section.get("enabled", False))
        view.bot.save_guild_config()
        new_view = ConfigView(view.bot, view.owner_id, view.module_slug, enabled=section["enabled"])
        embed = build_score_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
        await interaction.response.edit_message(embed=embed, view=new_view)


class CriarNovaAreaButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Criar Nova Area", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        view: ConfigView = self.view  # type: ignore[assignment]
        await interaction.response.send_modal(CreateAreaModal(view))


class ConfigurarAreaButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Area", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        new_view = ConfigureAreaView(view.bot, view.owner_id, view.module_slug)
        embed = build_configure_area_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
        await interaction.response.edit_message(embed=embed, view=new_view)


class CargosPermitidosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Cargos Permitidos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        await interaction.response.send_modal(AllowedRolesModal(view, section.get("allowed_role_ids", [])))


class CanalDeLogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        await interaction.response.send_modal(LogChannelModal(view, section.get("log_channel_id")))


class ListarAreasButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Areas", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        areas: dict[str, Any] = section.get("areas", {})
        if not areas:
            await interaction.response.send_message("Ainda nao ha areas customizadas criadas.", ephemeral=True)
            return
        linhas = [
            f"{aid} - {data.get('name', 'Sem nome')} ({'Ativo' if data.get('enabled') else 'Inativo'})"
            for aid, data in areas.items()
        ]
        await interaction.response.send_message("Areas customizadas:\n" + "\n".join(linhas), ephemeral=True)


class EnviarRankButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Enviar Rank", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        section = _get_section(view.bot, interaction.guild.id)
        rank_cfg = copy.deepcopy(section.get("rank_embed_cfg") or {})

        builder = RankBuilderView(config_view=view, rank_cfg=rank_cfg)
        await _open_rank_builder(interaction, builder)


class ResetarConfiguracoesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        view.bot.update_guild_config(interaction.guild.id, SECTION, dict(DEFAULTS))
        new_view = ConfigView(view.bot, view.owner_id, view.module_slug, enabled=bool(DEFAULTS["enabled"]))
        embed = build_score_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
        await interaction.response.edit_message(embed=embed, view=new_view)


# ===========================================================================
# Areas Padrao — select + view
# ===========================================================================

class StandardAreaSelect(discord.ui.Select):
    def __init__(self, bot: OrionBot, guild: discord.Guild) -> None:
        section = _get_section(bot, guild.id)
        standard_areas = section.get("standard_areas", {})
        options = [
            discord.SelectOption(
                label=info["label"], value=key, description=info["description"],
                emoji="<a:38899greenloading:1513667812088873073>" if bool(standard_areas.get(key, {}).get("enabled")) else "<a:31830redloading:1513667612230418494>",
            )
            for key, info in STANDARD_AREAS.items()
        ]
        super().__init__(placeholder="Selecione uma area padrao para configurar", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreasView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        area_key = self.values[0]
        section = _get_section(view.bot, interaction.guild.id)
        area_cfg = section["standard_areas"].get(area_key, {})
        enabled = bool(area_cfg.get("enabled"))
        new_view = StandardAreaConfigView(view.bot, view.owner_id, view.module_slug, area_key, enabled=enabled, guild_id=interaction.guild.id)
        embed = build_standard_area_config_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id), area_key)
        await interaction.response.edit_message(embed=embed, view=new_view)


class BackToConfigureAreaButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreasView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        new_view = ConfigureAreaView(view.bot, view.owner_id, view.module_slug)
        embed = build_configure_area_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
        await interaction.response.edit_message(embed=embed, view=new_view)


class StandardAreasView(ConfigPanelView):
    def __init__(self, bot: OrionBot, owner_id: int, module_slug: str, guild: discord.Guild) -> None:
        super().__init__(bot, owner_id, module_slug)
        self.add_item(StandardAreaSelect(bot, guild))
        self.add_item(BackToConfigureAreaButton())


# ===========================================================================
# Areas Customizadas — select + view de listagem
# ===========================================================================

class CustomAreaSelect(discord.ui.Select):
    def __init__(self, bot: OrionBot, guild: discord.Guild) -> None:
        section = _get_section(bot, guild.id)
        areas: dict[str, Any] = section.get("areas") or {}
        options = [
            discord.SelectOption(
                label=data.get("name", f"Area {aid}"), value=aid,
                description=f"{'Ativada' if data.get('enabled') else 'Desativada'}",
            )
            for aid, data in list(areas.items())[:25]
        ]
        if not options:
            options = [discord.SelectOption(label="Nenhuma area criada", value="__none__")]
        super().__init__(placeholder="Selecione uma area customizada para configurar", options=options, row=0)
        self._bot = bot

    async def callback(self, interaction: discord.Interaction) -> None:
        view: CustomAreasView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        area_id = self.values[0]
        if area_id == "__none__":
            await interaction.response.send_message("Crie uma area primeiro usando o botao Criar Nova Area.", ephemeral=True)
            return
        section = _get_section(self._bot, interaction.guild.id)
        area_data = section["areas"].get(area_id)
        if area_data is None:
            await interaction.response.send_message("Area nao encontrada.", ephemeral=True)
            return
        new_view = CustomAreaConfigView(self._bot, view.owner_id, view.module_slug, area_id, interaction.guild.id)
        embed = build_custom_area_config_embed(self._bot, interaction.guild, area_id, area_data)
        await interaction.response.edit_message(embed=embed, view=new_view)


class BackToConfigureAreaFromCustomButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: CustomAreasView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        new_view = ConfigureAreaView(view.bot, view.owner_id, view.module_slug)
        embed = build_configure_area_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
        await interaction.response.edit_message(embed=embed, view=new_view)


class CustomAreasView(ConfigPanelView):
    def __init__(self, bot: OrionBot, owner_id: int, module_slug: str, guild: discord.Guild) -> None:
        super().__init__(bot, owner_id, module_slug)
        self.add_item(CustomAreaSelect(bot, guild))
        self.add_item(BackToConfigureAreaFromCustomButton())


# ===========================================================================
# Configuracao de area customizada especifica
# ===========================================================================

class ToggleCustomAreaButton(discord.ui.Button):
    def __init__(self, enabled: bool) -> None:
        super().__init__(
            label="Desativar" if enabled else "Ativar",
            style=discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: CustomAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        area = section["areas"].get(view.area_id)
        if area is None:
            await interaction.response.send_message("Area nao encontrada.", ephemeral=True)
            return
        area["enabled"] = not bool(area.get("enabled"))
        view.bot.save_guild_config()
        await view.refresh(interaction)


class CustomAreaRolesSelect(discord.ui.RoleSelect):
    def __init__(self, panel_view: "CustomAreaConfigView") -> None:
        super().__init__(placeholder="Selecione os cargos responsaveis...", min_values=0, max_values=25, row=0)
        self.panel_view = panel_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        role_ids = [role.id for role in self.values]
        section = _get_section(self.panel_view.bot, interaction.guild.id)
        area = section["areas"].get(self.panel_view.area_id)
        if area is None:
            await interaction.response.send_message("Area nao encontrada.", ephemeral=True)
            return
        area["role_ids"] = role_ids
        self.panel_view.bot.save_guild_config()
        texto = ", ".join(f"<@&{rid}>" for rid in role_ids) if role_ids else "Nenhum cargo selecionado."
        confirm = discord.Embed(title="Cargos Responsaveis Atualizados", description=texto, color=discord.Color.from_str("#E91E8C"))
        if interaction.guild.icon:
            confirm.set_thumbnail(url=interaction.guild.icon.url)
        await interaction.response.edit_message(embed=confirm, view=None)


class CustomAreaRolesSelectView(discord.ui.View):
    def __init__(self, panel_view: "CustomAreaConfigView") -> None:
        super().__init__(timeout=180)
        self.add_item(CustomAreaRolesSelect(panel_view))


class ConfigCargosCustomButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Config. Cargos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: CustomAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Selecione os cargos responsaveis por esta area:",
            view=CustomAreaRolesSelectView(view),
            ephemeral=True,
        )


class VerCargosCustomButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ver Cargos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: CustomAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        area = section["areas"].get(view.area_id)
        if area is None:
            await interaction.response.send_message("Area nao encontrada.", ephemeral=True)
            return
        role_ids = area.get("role_ids") or []
        if not role_ids:
            await interaction.response.send_message("Nenhum cargo responsavel configurado para esta area.", ephemeral=True)
            return
        texto = "\n".join(f"<@&{rid}>" for rid in role_ids)
        await interaction.response.send_message(f"Cargos responsaveis em {area.get('name', view.area_id)}:\n{texto}", ephemeral=True)


class EmbedInternoCustomButton(discord.ui.Button):
    """Abre o builder do embed interno para uma area customizada."""

    def __init__(self) -> None:
        super().__init__(label="Embed Interna", style=discord.ButtonStyle.primary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: CustomAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        section = _get_section(view.bot, interaction.guild.id)
        area = section["areas"].get(view.area_id, {})
        embed_cfg = copy.deepcopy(area.get("embed_interno") or {})

        builder = EmbedInternoBuilderView(
            view.bot, embed_cfg,
            area_key="custom", area_id=view.area_id, is_custom=True,
        )
        await _open_embed_interno_builder(interaction, builder)


class ExcluirAreaCustomButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Excluir Area", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: CustomAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        area = section["areas"].pop(view.area_id, None)
        if area is None:
            await interaction.response.send_message("Area nao encontrada.", ephemeral=True)
            return
        view.bot.save_guild_config()
        new_view = CustomAreasView(view.bot, view.owner_id, view.module_slug, interaction.guild)
        embed = build_custom_areas_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
        await interaction.response.edit_message(embed=embed, view=new_view)
        await interaction.followup.send(
            embed=discord.Embed(
                description=f"Area {area.get('name', view.area_id)} excluida com sucesso.",
                color=discord.Color.from_str("#E91E8C"),
            ),
            ephemeral=True,
        )


class VoltarCustomAreaButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: CustomAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        new_view = CustomAreasView(view.bot, view.owner_id, view.module_slug, interaction.guild)
        embed = build_custom_areas_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
        await interaction.response.edit_message(embed=embed, view=new_view)


class CustomAreaConfigView(ConfigPanelView):
    def __init__(self, bot: OrionBot, owner_id: int, module_slug: str, area_id: str, guild_id: int) -> None:
        super().__init__(bot, owner_id, module_slug)
        self.area_id = area_id
        self._guild_id = guild_id

        section = _get_section(bot, guild_id)
        area = section["areas"].get(area_id, {})
        enabled = bool(area.get("enabled"))

        self.add_item(VoltarCustomAreaButton())
        self.add_item(ToggleCustomAreaButton(enabled))
        self.add_item(ConfigCargosCustomButton())
        self.add_item(VerCargosCustomButton())
        self.add_item(EmbedInternoCustomButton())
        self.add_item(ExcluirAreaCustomButton())

    async def refresh(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        section = _get_section(self.bot, interaction.guild.id)
        area_data = section["areas"].get(self.area_id)
        if area_data is None:
            await interaction.response.send_message("Area nao encontrada.", ephemeral=True)
            return
        new_view = CustomAreaConfigView(self.bot, self.owner_id, self.module_slug, self.area_id, interaction.guild.id)
        embed = build_custom_area_config_embed(self.bot, interaction.guild, self.area_id, area_data)
        await interaction.response.edit_message(embed=embed, view=new_view)


# ===========================================================================
# Configuracao de area padrao
# ===========================================================================

class CycleSizeModal(discord.ui.Modal, title="Configurar Quantidade"):
    quantidade = discord.ui.TextInput(label="Quantidade de acoes por ciclo", placeholder="Ex: 3", max_length=5)

    def __init__(self, view: "StandardAreaConfigView", current_value: int) -> None:
        super().__init__()
        self.panel_view = view
        self.quantidade.default = str(current_value)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        raw = str(self.quantidade.value).strip()
        if not raw.isdigit() or int(raw) <= 0:
            await interaction.response.send_message("Quantidade invalida.", ephemeral=True)
            return
        section = _get_section(self.panel_view.bot, interaction.guild.id)
        section["standard_areas"][self.panel_view.area_key]["cycle_size"] = int(raw)
        self.panel_view.bot.save_guild_config()
        await self.panel_view.refresh(interaction)


class PointsModal(discord.ui.Modal, title="Configurar Pontos"):
    pontos = discord.ui.TextInput(label="Pontos concedidos por ciclo concluido", placeholder="Ex: 5", max_length=6)

    def __init__(self, view: "StandardAreaConfigView", current_value: int) -> None:
        super().__init__()
        self.panel_view = view
        self.pontos.default = str(current_value)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        raw = str(self.pontos.value).strip()
        if not raw.lstrip("-").isdigit() or int(raw) < 0:
            await interaction.response.send_message("Valor invalido.", ephemeral=True)
            return
        section = _get_section(self.panel_view.bot, interaction.guild.id)
        section["standard_areas"][self.panel_view.area_key]["points_per_cycle"] = int(raw)
        self.panel_view.bot.save_guild_config()
        await self.panel_view.refresh(interaction)


class MonitoredRolesSelect(discord.ui.RoleSelect):
    def __init__(self, panel_view: "StandardAreaConfigView", current_ids: list[int]) -> None:
        super().__init__(placeholder="Selecione os cargos monitorados...", min_values=0, max_values=25, row=0)
        self.panel_view = panel_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        role_ids = [role.id for role in self.values]
        section = _get_section(self.panel_view.bot, interaction.guild.id)
        section["standard_areas"][self.panel_view.area_key]["monitored_role_ids"] = role_ids
        self.panel_view.bot.save_guild_config()
        texto = ", ".join(f"<@&{rid}>" for rid in role_ids) if role_ids else "Nenhum cargo selecionado."
        confirm = discord.Embed(title="Cargos Monitorados Atualizados", description=texto, color=discord.Color.from_str("#E91E8C"))
        if interaction.guild.icon:
            confirm.set_thumbnail(url=interaction.guild.icon.url)
        await interaction.response.edit_message(embed=confirm, view=None)


class MonitoredRolesSelectView(discord.ui.View):
    def __init__(self, panel_view: "StandardAreaConfigView", current_ids: list[int]) -> None:
        super().__init__(timeout=180)
        self.add_item(MonitoredRolesSelect(panel_view, current_ids))


class MovChatChannelsSelect(discord.ui.ChannelSelect):
    """Select de canais monitorados para o Mov.Chat."""

    def __init__(self, panel_view: "StandardAreaConfigView") -> None:
        super().__init__(
            placeholder="Selecione os canais monitorados...",
            min_values=0, max_values=25, row=0,
            channel_types=[discord.ChannelType.text],
        )
        self.panel_view = panel_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        channel_ids = [ch.id for ch in self.values]
        section = _get_section(self.panel_view.bot, interaction.guild.id)
        section["standard_areas"]["movchat"]["monitored_channel_ids"] = channel_ids
        self.panel_view.bot.save_guild_config()
        texto = ", ".join(f"<#{cid}>" for cid in channel_ids) if channel_ids else "Nenhum canal selecionado (todos os canais)."
        confirm = discord.Embed(title="Canais Monitorados Atualizados", description=texto, color=discord.Color.from_str("#E91E8C"))
        if interaction.guild.icon:
            confirm.set_thumbnail(url=interaction.guild.icon.url)
        await interaction.response.edit_message(embed=confirm, view=None)


class MovChatChannelsSelectView(discord.ui.View):
    def __init__(self, panel_view: "StandardAreaConfigView") -> None:
        super().__init__(timeout=180)
        self.add_item(MovChatChannelsSelect(panel_view))


class ConfigCargosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Config. Cargos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        current_ids = section["standard_areas"][view.area_key].get("monitored_role_ids") or []
        await interaction.response.send_message(
            "Selecione os cargos monitorados para esta area:",
            view=MonitoredRolesSelectView(view, current_ids),
            ephemeral=True,
        )


class ToggleStandardAreaButton(discord.ui.Button):
    def __init__(self, enabled: bool) -> None:
        super().__init__(
            label="Desativar" if enabled else "Ativar",
            style=discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        area = section["standard_areas"][view.area_key]
        area["enabled"] = not bool(area.get("enabled"))
        view.bot.save_guild_config()
        await view.refresh(interaction)


class ConfigQuantidadeButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Config. Quantidade", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        current = int(section["standard_areas"][view.area_key].get("cycle_size", 3))
        await interaction.response.send_modal(CycleSizeModal(view, current))


class ConfigPontosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Config. Pontos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        current = int(section["standard_areas"][view.area_key].get("points_per_cycle", 5))
        await interaction.response.send_modal(PointsModal(view, current))


class ConfigTempoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Tempo", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreaConfigView = self.view  # type: ignore[assignment]
        await interaction.response.send_modal(MovCallConfigModal(view))


class ConfigMensagensButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Config. Mensagens", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreaConfigView = self.view  # type: ignore[assignment]
        await interaction.response.send_modal(MovChatConfigModal(view))


class ConfigCanaisMovChatButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Config. Canais", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Selecione os canais a monitorar (deixe vazio para monitorar todos):",
            view=MovChatChannelsSelectView(view),
            ephemeral=True,
        )


class VerCargosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ver Cargos", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        area = section["standard_areas"][view.area_key]
        role_ids = area.get("monitored_role_ids") or []
        if not role_ids:
            await interaction.response.send_message("Nenhum cargo monitorado configurado.", ephemeral=True)
            return
        texto = "\n".join(f"<@&{rid}>" for rid in role_ids)
        await interaction.response.send_message(f"Cargos monitorados em {STANDARD_AREAS[view.area_key]['label']}:\n{texto}", ephemeral=True)


class EmbedInternoStandardButton(discord.ui.Button):
    """Abre o builder do embed interno para uma area padrao."""

    def __init__(self) -> None:
        super().__init__(label="Embed Interna", style=discord.ButtonStyle.primary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        section = _get_section(view.bot, interaction.guild.id)
        area_cfg = section["standard_areas"].get(view.area_key, {})
        embed_cfg = copy.deepcopy(area_cfg.get("embed_interno") or {})

        builder = EmbedInternoBuilderView(
            view.bot, embed_cfg,
            area_key=view.area_key, area_id="", is_custom=False,
        )
        await _open_embed_interno_builder(interaction, builder)


class BackToStandardAreasButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: StandardAreaConfigView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        new_view = StandardAreasView(view.bot, view.owner_id, view.module_slug, interaction.guild)
        embed = build_standard_areas_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
        await interaction.response.edit_message(embed=embed, view=new_view)


class StandardAreaConfigView(ConfigPanelView):
    def __init__(
        self, bot: OrionBot, owner_id: int, module_slug: str, area_key: str,
        *, enabled: bool = False, guild_id: int = 0,
    ) -> None:
        super().__init__(bot, owner_id, module_slug)
        self.area_key = area_key
        self._guild_id = guild_id

        # Row 0: toggle + cargos
        self.add_item(ToggleStandardAreaButton(enabled))
        self.add_item(ConfigCargosButton())

        # Row 1: configuracoes especificas por tipo
        if area_key == "movcall":
            self.add_item(ConfigTempoButton())
            self.add_item(VerCargosButton())
        elif area_key == "movchat":
            self.add_item(ConfigMensagensButton())
            self.add_item(ConfigCanaisMovChatButton())
            self.add_item(VerCargosButton())
        else:
            self.add_item(ConfigQuantidadeButton())
            self.add_item(ConfigPontosButton())
            self.add_item(VerCargosButton())

        # Row 2: embed interna + voltar
        self.add_item(EmbedInternoStandardButton())
        self.add_item(BackToStandardAreasButton())

    async def refresh(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        section = _get_section(self.bot, interaction.guild.id)
        enabled = bool(section["standard_areas"][self.area_key].get("enabled"))
        new_view = StandardAreaConfigView(
            self.bot, self.owner_id, self.module_slug, self.area_key,
            enabled=enabled, guild_id=interaction.guild.id,
        )
        embed = build_standard_area_config_embed(
            self.bot, interaction.guild, self.bot.get_guild_config(interaction.guild.id), self.area_key,
        )
        await interaction.response.edit_message(embed=embed, view=new_view)


# ===========================================================================
# Ecra "Configurar Area"
# ===========================================================================

class AreasPadraoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Areas Padrao", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigureAreaView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        new_view = StandardAreasView(view.bot, view.owner_id, view.module_slug, interaction.guild)
        embed = build_standard_areas_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
        await interaction.response.edit_message(embed=embed, view=new_view)


class AreasCustomizadasButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Areas Customizadas", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigureAreaView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        new_view = CustomAreasView(view.bot, view.owner_id, view.module_slug, interaction.guild)
        embed = build_custom_areas_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
        await interaction.response.edit_message(embed=embed, view=new_view)


class BackToMainPanelButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigureAreaView = self.view  # type: ignore[assignment]
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        section = _get_section(view.bot, interaction.guild.id)
        new_view = ConfigView(view.bot, view.owner_id, view.module_slug, enabled=bool(section.get("enabled", False)))
        embed = build_score_embed(view.bot, interaction.guild, view.bot.get_guild_config(interaction.guild.id))
        await interaction.response.edit_message(embed=embed, view=new_view)


class ConfigureAreaView(ConfigPanelView):
    def __init__(self, bot: OrionBot, owner_id: int, module_slug: str) -> None:
        super().__init__(bot, owner_id, module_slug)
        self.add_item(AreasPadraoButton())
        self.add_item(AreasCustomizadasButton())
        self.add_item(BackToMainPanelButton())


# ===========================================================================
# View principal de configuracao
# ===========================================================================

class ConfigView(ConfigPanelView):
    def __init__(self, bot: OrionBot, owner_id: int, module_slug: str, *, enabled: bool = False) -> None:
        super().__init__(bot, owner_id, module_slug)
        self.add_item(VoltarButton(module_slug))
        self.add_item(AtivarButton(enabled))
        self.add_item(CriarNovaAreaButton())
        self.add_item(ConfigurarAreaButton())
        self.add_item(CargosPermitidosButton())
        self.add_item(CanalDeLogsButton())
        self.add_item(ListarAreasButton())
        self.add_item(EnviarRankButton())
        self.add_item(ResetarConfiguracoesButton())


# ===========================================================================
# Cog principal
# ===========================================================================

class PontuacaoCog(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot
        self._rank_auto_update.start()

    def cog_unload(self) -> None:
        self._rank_auto_update.cancel()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if not self._rank_auto_update.is_running():
            self._rank_auto_update.start()
        await self._restore_rank_views()

    async def _restore_rank_views(self) -> None:
        messages = _load_rank_messages()
        for entry in messages:
            guild_id = entry.get("guild_id")
            channel_id = entry.get("channel_id")
            message_id = entry.get("message_id")

            if not all([guild_id, channel_id, message_id]):
                continue

            guild = self.bot.get_guild(guild_id)
            if guild is None:
                continue

            section = _get_section(self.bot, guild_id)
            view = RankAreaDropdownView(self.bot, guild, section)

            try:
                self.bot._connection.store_view(view, message_id)
            except Exception as exc:
                log.warning("[Pontuacao] Falha ao re-registar view: guild=%s message=%s erro=%s", guild_id, message_id, exc)

    @discord.ext.tasks.loop(minutes=3)
    async def _rank_auto_update(self) -> None:
        agora = datetime.datetime.now(tz=datetime.timezone.utc)
        for guild_id, sessions in list(_VOICE_SESSIONS.items()):
            if not sessions:
                continue
            for member_id, entrada in list(sessions.items()):
                segundos_extra = int((agora - entrada).total_seconds())
                if segundos_extra <= 0:
                    continue
                data = _load_progress(guild_id)
                movcall_data = data.setdefault("movcall", {})
                user_key = str(member_id)
                user_data = movcall_data.setdefault(user_key, {"total_points": 0, "total_seconds": 0})
                sessions[member_id] = agora
                user_data["total_seconds"] = user_data.get("total_seconds", 0) + segundos_extra
                _save_progress(guild_id, data)

    @commands.command(name="pontosstaff", aliases=["staffpontos", "verpontos"])
    @commands.guild_only()
    async def pontosstaff(self, ctx: commands.Context, target: discord.Member) -> None:
        if ctx.guild is None:
            return
        section = _get_section(self.bot, ctx.guild.id)
        if not section.get("enabled"):
            await ctx.reply("O sistema de pontuacao esta desativado.", mention_author=False)
            return
        assert isinstance(ctx.author, discord.Member)
        if not _check_allowed_roles(section, ctx.author):
            await ctx.reply("Voce nao tem permissao para usar este comando.", mention_author=False)
            return
        embed, view = _build_pontosstaff_main_embed_and_view(self.bot, ctx.guild, target, section, owner_id=ctx.author.id)
        await ctx.reply(embed=embed, view=view, mention_author=False)

    async def _handle_standard_area_action(
        self, area_key: str, guild: discord.Guild, ator: discord.abc.User,
        *_extra: Any, interaction: discord.Interaction | None = None,
    ) -> None:
        section = _get_section(self.bot, guild.id)
        if not section.get("enabled"):
            return
        area = section["standard_areas"].get(area_key)
        if not area or not area.get("enabled"):
            return

        monitored_role_ids = set(area.get("monitored_role_ids") or [])
        if monitored_role_ids:
            membro = guild.get_member(ator.id)
            membro_role_ids = {r.id for r in membro.roles} if membro else set()
            if not (monitored_role_ids & membro_role_ids):
                return

        cycle_size = int(area.get("cycle_size", 0)) or 1
        points_per_cycle = int(area.get("points_per_cycle", 0))
        result = _bump_progress(guild.id, area_key, ator.id, cycle_size=cycle_size, points_per_cycle=points_per_cycle)

        if interaction is not None:
            try:
                ephemeral_embed = _build_ephemeral_points_added_embed(
                    guild, STANDARD_AREAS[area_key]["label"],
                    points_per_cycle=points_per_cycle, cycle_size=cycle_size,
                )
                if interaction.response.is_done():
                    await interaction.followup.send(embed=ephemeral_embed, ephemeral=True)
                else:
                    await interaction.response.send_message(embed=ephemeral_embed, ephemeral=True)
            except discord.HTTPException:
                pass

        await self._send_log(guild, section, _build_progress_log_embed(
            self.bot, guild, STANDARD_AREAS[area_key]["label"], ator,
            progress_after=result["progress_after"], cycle_size=result["cycle_size"],
            completed_cycle=result["completed_cycle"], points_awarded=result["points_awarded"],
            total_points=result["total_points"], points_per_cycle=points_per_cycle,
        ), area_key=area_key)

    async def _send_log(
        self, guild: discord.Guild, section: dict[str, Any], embed: discord.Embed, *, area_key: str = "",
    ) -> None:
        log_channel_id = section.get("log_channel_id")
        if not log_channel_id:
            return
        log_channel = guild.get_channel(log_channel_id)
        if log_channel is None:
            try:
                log_channel = await guild.fetch_channel(log_channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
                log.warning("[Pontuacao] falha ao buscar canal de log id=%s: %s", log_channel_id, exc)
                return
        if not isinstance(log_channel, (discord.TextChannel, discord.Thread)):
            return
        try:
            await log_channel.send(embed=embed)
        except discord.HTTPException as exc:
            log.warning("[Pontuacao] falha ao enviar log: %s", exc)

    @commands.command(name="addpontos", aliases=["addpoints"])
    @commands.guild_only()
    async def addpontos(self, ctx: commands.Context, alvo: discord.Member, pontos: int) -> None:
        if ctx.guild is None:
            return
        if pontos <= 0:
            await ctx.reply("A quantidade de pontos deve ser maior que 0.", mention_author=False)
            return

        section = _get_section(self.bot, ctx.guild.id)
        if not section.get("enabled"):
            await ctx.reply("O sistema de pontuacao esta desativado.", mention_author=False)
            return

        areas: dict[str, Any] = section.get("areas") or {}
        if not areas:
            await ctx.reply("Nenhuma area customizada configurada.", mention_author=False)
            return

        operator_role_ids = {r.id for r in ctx.author.roles}  # type: ignore[union-attr]
        allowed_role_ids = set(section.get("allowed_role_ids") or [])

        areas_permitidas: list[tuple[str, dict[str, Any]]] = []
        for area_id, area_data in areas.items():
            if not area_data.get("enabled"):
                continue
            area_roles = set(area_data.get("role_ids") or [])
            if area_roles:
                if operator_role_ids & area_roles:
                    areas_permitidas.append((area_id, area_data))
            else:
                if allowed_role_ids and (operator_role_ids & allowed_role_ids):
                    areas_permitidas.append((area_id, area_data))
                elif not allowed_role_ids and ctx.author.guild_permissions.manage_guild:  # type: ignore[union-attr]
                    areas_permitidas.append((area_id, area_data))

        if not areas_permitidas:
            await ctx.reply("Voce nao tem permissao para adicionar pontos em nenhuma area.", mention_author=False)
            return

        if len(areas_permitidas) == 1:
            area_id, area_data = areas_permitidas[0]
            await self._executar_addpontos(ctx, section, area_id, area_data, alvo, pontos)
        else:
            view = SelecionarAreaAddPontosView(
                bot=self.bot, cog=self, section=section,
                areas_permitidas=areas_permitidas, alvo=alvo, pontos=pontos, ctx=ctx,
            )
            await ctx.reply(
                embed=discord.Embed(
                    description="Voce tem acesso a mais de uma area. Selecione em qual deseja adicionar pontos:",
                    color=discord.Color.from_str("#E91E8C"),
                ),
                view=view,
                mention_author=False,
            )

    async def _executar_addpontos(
        self,
        ctx_or_interaction: commands.Context | discord.Interaction,
        section: dict[str, Any],
        area_id: str,
        area_data: dict[str, Any],
        alvo: discord.Member,
        pontos: int,
    ) -> None:
        guild = ctx_or_interaction.guild
        operador = (
            ctx_or_interaction.author
            if isinstance(ctx_or_interaction, commands.Context)
            else ctx_or_interaction.user
        )

        try:
            novo_total = _custom_area_add_points(section, area_id, alvo.id, pontos)
        except KeyError:
            msg = "Area nao encontrada."
            if isinstance(ctx_or_interaction, commands.Context):
                await ctx_or_interaction.reply(msg, mention_author=False)
            else:
                await ctx_or_interaction.response.send_message(msg, ephemeral=True)
            return

        self.bot.save_guild_config()

        area_nome = area_data.get("name", area_id)
        confirmacao = discord.Embed(
            title="Pontos adicionados!",
            description=f"+{pontos} pontos adicionados a {alvo.mention} na area {area_nome}.",
            color=discord.Color.from_str("#E91E8C"),
        )
        confirmacao.add_field(name="Total acumulado", value=f"{novo_total} pontos", inline=True)
        if guild and guild.icon:
            confirmacao.set_thumbnail(url=guild.icon.url)
        confirmacao.timestamp = discord.utils.utcnow()

        if isinstance(ctx_or_interaction, commands.Context):
            await ctx_or_interaction.reply(embed=confirmacao, mention_author=False)
        else:
            await ctx_or_interaction.response.send_message(embed=confirmacao, ephemeral=True)

        if guild:
            log_embed = _build_addpontos_log_embed(
                self.bot, guild, area_nome, operador, alvo,
                pontos_adicionados=pontos, total_pontos=novo_total,
            )
            await self._send_log(guild, section, log_embed, area_key=f"custom_{area_id}")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        guild = message.guild
        section = _get_section(self.bot, guild.id)
        if not section.get("enabled"):
            return

        movchat = section["standard_areas"].get("movchat", {})
        if not movchat.get("enabled"):
            return

        # Verificar cargo monitorado
        monitored_role_ids = set(movchat.get("monitored_role_ids") or [])
        if monitored_role_ids:
            member = guild.get_member(message.author.id)
            if member is None:
                return
            member_role_ids = {r.id for r in member.roles}
            if not (monitored_role_ids & member_role_ids):
                return

        # Verificar canal monitorado (vazio = todos)
        monitored_channel_ids = set(movchat.get("monitored_channel_ids") or [])
        if monitored_channel_ids and message.channel.id not in monitored_channel_ids:
            return

        messages_per_cycle = int(movchat.get("messages_per_cycle", 10)) or 1
        points_per_cycle = int(movchat.get("points_per_cycle", 5))

        result = _bump_movchat(
            guild.id, message.author.id,
            messages_per_cycle=messages_per_cycle,
            points_per_cycle=points_per_cycle,
        )

        if result["completed_cycle"]:
            await self._send_log(guild, section, _build_progress_log_embed(
                self.bot, guild, "Mov.Chat", message.author,
                progress_after=result["progress_after"],
                cycle_size=messages_per_cycle,
                completed_cycle=True,
                points_awarded=result["points_awarded"],
                total_points=result["total_points"],
                points_per_cycle=points_per_cycle,
            ), area_key="movchat")

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState,
    ) -> None:
        guild = member.guild
        section = _get_section(self.bot, guild.id)
        if not section.get("enabled"):
            return
        movcall = section["standard_areas"].get("movcall", {})
        if not movcall.get("enabled"):
            return

        monitored_role_ids = set(movcall.get("monitored_role_ids") or [])
        if monitored_role_ids:
            membro_role_ids = {r.id for r in member.roles}
            if not (monitored_role_ids & membro_role_ids):
                return

        guild_sessions = _VOICE_SESSIONS.setdefault(guild.id, {})
        entrou = before.channel is None and after.channel is not None
        saiu = before.channel is not None and after.channel is None

        if entrou:
            guild_sessions[member.id] = datetime.datetime.now(tz=datetime.timezone.utc)
        elif saiu:
            entrada = guild_sessions.pop(member.id, None)
            if entrada is None:
                return
            agora = datetime.datetime.now(tz=datetime.timezone.utc)
            total_segundos = int((agora - entrada).total_seconds())
            total_minutos = total_segundos // 60
            minutes_per_cycle = int(movcall.get("minutes_per_cycle", 5)) or 1
            points_per_cycle = int(movcall.get("points_per_cycle", 30))

            result = _award_movcall_points(
                guild.id, member.id, minutes_spent=total_minutos,
                minutes_per_cycle=minutes_per_cycle, points_per_cycle=points_per_cycle,
            )

            data = _load_progress(guild.id)
            user_key = str(member.id)
            movcall_data = data.setdefault("movcall", {})
            user_data = movcall_data.setdefault(user_key, {"total_points": 0, "total_seconds": 0})
            user_data["total_seconds"] = user_data.get("total_seconds", 0) + total_segundos
            _save_progress(guild.id, data)

            embed = _build_movcall_log_embed(
                self.bot, guild, member, minutes_spent=total_minutos,
                seconds_spent=total_segundos, minutes_per_cycle=minutes_per_cycle,
                points_awarded=result["points_awarded"], total_points=result["total_points"],
            )
            await self._send_log(guild, section, embed, area_key="movcall")

    @commands.Cog.listener()
    async def on_staff_migracao_concluido(
        self, guild: discord.Guild, ator: discord.Member, membro_atendido: discord.Member | None, *_extra: Any
    ) -> None:
        await self._handle_standard_area_action("migration", guild, ator)

    @commands.Cog.listener()
    async def on_staff_recrutamento_concluido(self, guild: discord.Guild, ator: discord.Member, *_extra: Any) -> None:
        await self._handle_standard_area_action("recruitment", guild, ator)

    @commands.Cog.listener()
    async def on_staff_registro_concluido(self, guild: discord.Guild, registrador: discord.Member, membro: discord.Member) -> None:
        await self._handle_standard_area_action("registration", guild, registrador)


# ===========================================================================
# View de selecao de area para !addpontos (multiplas areas)
# ===========================================================================

class SelecionarAreaSelect(discord.ui.Select):
    def __init__(
        self, cog: PontuacaoCog, section: dict[str, Any],
        areas_permitidas: list[tuple[str, dict[str, Any]]],
        alvo: discord.Member, pontos: int, ctx: commands.Context,
    ) -> None:
        options = [
            discord.SelectOption(label=data.get("name", aid), value=aid, description=f"ID: {aid}")
            for aid, data in areas_permitidas[:25]
        ]
        super().__init__(placeholder="Selecione a area...", options=options, min_values=1, max_values=1)
        self.cog = cog
        self.section = section
        self.areas_map = {aid: data for aid, data in areas_permitidas}
        self.alvo = alvo
        self.pontos = pontos
        self.ctx = ctx

    async def callback(self, interaction: discord.Interaction) -> None:
        area_id = self.values[0]
        area_data = self.areas_map.get(area_id)
        if area_data is None:
            await interaction.response.send_message("Area nao encontrada.", ephemeral=True)
            return
        await self.cog._executar_addpontos(interaction, self.section, area_id, area_data, self.alvo, self.pontos)


class SelecionarAreaAddPontosView(discord.ui.View):
    def __init__(
        self, bot: OrionBot, cog: PontuacaoCog, section: dict[str, Any],
        areas_permitidas: list[tuple[str, dict[str, Any]]],
        alvo: discord.Member, pontos: int, ctx: commands.Context,
    ) -> None:
        super().__init__(timeout=60)
        self.add_item(SelecionarAreaSelect(cog, section, areas_permitidas, alvo, pontos, ctx))


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(PontuacaoCog(bot))