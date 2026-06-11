from __future__ import annotations


def increment_stat(config: dict, key: str) -> int:
    stats = config.setdefault("help_stats", {})
    stats[key] = int(stats.get(key, 0)) + 1
    return stats[key]
