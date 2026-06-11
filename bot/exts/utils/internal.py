from __future__ import annotations


def build_internal_state(bot) -> dict:
    return {"guilds": len(bot.guilds), "extensions": sorted(bot.extensions)}
