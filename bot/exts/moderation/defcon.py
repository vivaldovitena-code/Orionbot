from __future__ import annotations


def current_defcon(bot, guild_id: int) -> int:
    config = bot.get_config_section(guild_id, "defcon")
    return int(config.get("level", 5))
