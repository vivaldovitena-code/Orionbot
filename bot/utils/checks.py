from __future__ import annotations

import discord


def has_any_role_id(member: discord.Member, role_ids: list[int]) -> bool:
    member_role_ids = {role.id for role in member.roles}
    return bool(member_role_ids.intersection(role_ids))


def is_admin(member: discord.Member) -> bool:
    return member.guild_permissions.administrator or member.guild_permissions.manage_guild
