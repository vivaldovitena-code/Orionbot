from __future__ import annotations

import discord


def is_protected_role(bot, guild_id: int, role: discord.Role) -> bool:
    config = bot.get_config_section(guild_id, "role")
    return role.id in set(config.get("protected_role_ids", []))
