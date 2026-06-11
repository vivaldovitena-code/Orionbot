from __future__ import annotations


def ensure_guild(bot, guild_id: int) -> dict:
    config = bot.get_guild_config(guild_id)
    bot.save_guild_config()
    return config
