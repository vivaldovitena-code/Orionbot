from __future__ import annotations


async def apply_branding(bot, guild_id: int) -> None:
    config = bot.get_config_section(guild_id, "appearance")
    _ = config
