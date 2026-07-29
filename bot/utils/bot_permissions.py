from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Iterable

import discord
from discord import app_commands
from discord.ext import commands


SECTION = "bot_permissions"


@dataclass(frozen=True)
class PermissionAction:
    key: str
    label: str
    description: str
    commands: tuple[str, ...] = ()
    default_permissions: tuple[str, ...] = ()


PERMISSION_ACTIONS: dict[str, PermissionAction] = {
    "banimentos": PermissionAction(
        key="banimentos",
        label="Banimentos",
        description="Configurar permissoes de Ban/Bantempo/Unban",
        commands=("ban", "bantempo", "unban"),
        default_permissions=("ban_members",),
    ),
    "clear": PermissionAction(
        key="clear",
        label="Clear",
        description="Configurar permissoes de Clear/Clean",
        commands=("clean", "clear"),
        default_permissions=("manage_messages",),
    ),
    "criar_embed": PermissionAction(
        key="criar_embed",
        label="Criar Embed",
        description="Configurar permissoes de Criar Embed",
        commands=("embed",),
        default_permissions=("manage_messages",),
    ),
    "mute_unmute": PermissionAction(
        key="mute_unmute",
        label="Mute/Unmute",
        description="Configurar permissoes de Mute/Unmute",
        commands=("mute", "unmute"),
        default_permissions=("moderate_members",),
    ),
    "limpeza": PermissionAction(
        key="limpeza",
        label="Limpeza Avancada",
        description="Configurar permissoes do painel de limpeza",
        commands=("limpeza",),
        default_permissions=("manage_messages",),
    ),
    "cargo_call": PermissionAction(
        key="cargo_call",
        label="Cargo em Call",
        description="Configurar permissoes de Cargo em Call",
        commands=("cargocall",),
        default_permissions=("manage_roles",),
    ),
    "roleall": PermissionAction(
        key="roleall",
        label="Roleall/Unroleall",
        description="Configurar permissoes de Roleall/Unroleall",
        commands=("roleall", "unroleall"),
        default_permissions=("manage_roles",),
    ),
    "advertencias": PermissionAction(
        key="advertencias",
        label="Advertencias",
        description="Configurar permissoes de Advertencias",
        commands=("adv", "advrm"),
        default_permissions=("moderate_members",),
    ),
    "mute_unmute_canal": PermissionAction(
        key="mute_unmute_canal",
        label="Mute/Unmute em Canal",
        description="Configurar permissoes de Mute/Unmute em Canal",
        default_permissions=("manage_channels",),
    ),
    "mute_unmute_call": PermissionAction(
        key="mute_unmute_call",
        label="Mute/Unmute em Call",
        description="Configurar permissoes de Mute/Unmute em Call",
        default_permissions=("mute_members",),
    ),
    "trancar_canal": PermissionAction(
        key="trancar_canal",
        label="Trancar/Destrancar Canal",
        description="Configurar permissoes de Trancar/Destrancar Canal",
        default_permissions=("manage_channels",),
    ),
    "nukechat": PermissionAction(
        key="nukechat",
        label="Nukechat",
        description="Configurar permissoes de Nukechat",
        default_permissions=("manage_channels",),
    ),
    "adicionar_remover_cargos": PermissionAction(
        key="adicionar_remover_cargos",
        label="Adicionar/Remover Cargos",
        description="Configurar permissoes de Adicionar/Remover Cargos",
        default_permissions=("manage_roles",),
    ),
    "adicionar_remover_emojis": PermissionAction(
        key="adicionar_remover_emojis",
        label="Adicionar/Remover Emojis",
        description="Configurar permissoes de Adicionar/Remover Emojis",
        default_permissions=("manage_emojis",),
    ),
    "menu": PermissionAction(
        key="menu",
        label="Menu do Bot",
        description="Permite acessar o painel central de configuracoes (!menu)",
        commands=("menu",),
        default_permissions=("manage_guild",),
    ),
}


DEFAULT_ACTION_CONFIG: dict[str, list[int]] = {
    "role_ids": [],
    "user_ids": [],
}


class BotPermissionError(commands.CheckFailure):
    def __init__(self, action_key: str) -> None:
        self.action_key = action_key
        super().__init__("Voce nao tem permissao para usar este comando.")


class BotPermissionAppError(app_commands.CheckFailure):
    def __init__(self, action_key: str) -> None:
        self.action_key = action_key
        super().__init__("Voce nao tem permissao para usar este comando.")


def normalize_action_config(raw: Any) -> dict[str, list[int]]:
    if not isinstance(raw, dict):
        raw = {}

    cfg = copy.deepcopy(DEFAULT_ACTION_CONFIG)
    for key in cfg:
        values = raw.get(key, [])
        if not isinstance(values, list):
            values = []
        normalized: list[int] = []
        for value in values:
            try:
                normalized.append(int(value))
            except (TypeError, ValueError):
                continue
        cfg[key] = sorted(set(normalized))
    return cfg


def get_permissions_section(bot: Any, guild_id: int | str) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    actions = section.setdefault("actions", {})
    if not isinstance(actions, dict):
        actions = {}
        section["actions"] = actions
    return section


def get_action_config(bot: Any, guild_id: int | str, action_key: str) -> dict[str, list[int]]:
    section = get_permissions_section(bot, guild_id)
    actions = section.setdefault("actions", {})
    cfg = normalize_action_config(actions.get(action_key))
    actions[action_key] = cfg
    return cfg


def save_action_config(
    bot: Any,
    guild_id: int | str,
    action_key: str,
    *,
    role_ids: Iterable[int] | None = None,
    user_ids: Iterable[int] | None = None,
) -> dict[str, list[int]]:
    cfg = get_action_config(bot, guild_id, action_key)
    if role_ids is not None:
        cfg["role_ids"] = sorted(set(int(role_id) for role_id in role_ids))
    if user_ids is not None:
        cfg["user_ids"] = sorted(set(int(user_id) for user_id in user_ids))
    get_permissions_section(bot, guild_id)["actions"][action_key] = cfg
    bot.save_guild_config()
    return cfg


def action_has_custom_grants(bot: Any, guild_id: int | str, action_key: str) -> bool:
    cfg = get_action_config(bot, guild_id, action_key)
    return bool(cfg["role_ids"] or cfg["user_ids"])


def has_native_permission(member: discord.Member, permissions: Iterable[str]) -> bool:
    guild_permissions = member.guild_permissions
    return any(bool(getattr(guild_permissions, permission, False)) for permission in permissions)


def can_use_action(
    bot: Any,
    guild_id: int | str,
    member: discord.Member,
    action_key: str,
    *,
    default_permissions: Iterable[str] | None = None,
) -> bool:
    if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
        return True

    action = PERMISSION_ACTIONS.get(action_key)
    fallback = tuple(default_permissions or (action.default_permissions if action else ()))
    cfg = get_action_config(bot, guild_id, action_key)

    if cfg["user_ids"] or cfg["role_ids"]:
        if member.id in cfg["user_ids"]:
            return True
        member_role_ids = {role.id for role in getattr(member, "roles", [])}
        return bool(member_role_ids.intersection(cfg["role_ids"]))

    if fallback:
        return has_native_permission(member, fallback)
    return True


def bot_permission(
    action_key: str,
    *,
    default_permissions: Iterable[str] | None = None,
) -> Any:
    async def predicate(ctx: commands.Context) -> bool:
        if ctx.guild is None or not isinstance(ctx.author, discord.Member):
            return False
        if not can_use_action(
            ctx.bot,
            ctx.guild.id,
            ctx.author,
            action_key,
            default_permissions=default_permissions,
        ):
            raise BotPermissionError(action_key)
        return True

    return commands.check(predicate)


def bot_permission_app(
    action_key: str,
    *,
    default_permissions: Iterable[str] | None = None,
) -> Any:
    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            return False
        if not can_use_action(
            interaction.client,
            interaction.guild.id,
            interaction.user,
            action_key,
            default_permissions=default_permissions,
        ):
            raise BotPermissionAppError(action_key)
        return True

    return app_commands.check(predicate)
