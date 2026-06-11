from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


def add_infraction(bot: Any, guild_id: int, member_id: int, moderator_id: int, reason: str) -> dict[str, Any]:
    guild_config = bot.get_guild_config(guild_id)
    infractions = guild_config.setdefault("infractions", {})
    member_infractions = infractions.setdefault(str(member_id), [])
    record = {
        "type": "warn",
        "moderator_id": moderator_id,
        "reason": reason,
        "created_at": datetime.now(UTC).isoformat(),
    }
    member_infractions.append(record)
    bot.save_guild_config()
    return record


def list_infractions(bot: Any, guild_id: int, member_id: int) -> list[dict[str, Any]]:
    guild_config = bot.get_guild_config(guild_id)
    infractions = guild_config.setdefault("infractions", {})
    return list(infractions.get(str(member_id), []))


def clear_infractions(bot: Any, guild_id: int, member_id: int) -> int:
    guild_config = bot.get_guild_config(guild_id)
    infractions = guild_config.setdefault("infractions", {})
    removed = len(infractions.get(str(member_id), []))
    infractions[str(member_id)] = []
    bot.save_guild_config()
    return removed
