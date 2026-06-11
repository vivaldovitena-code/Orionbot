from __future__ import annotations


def profile_diff(before, after) -> dict[str, tuple[str, str]]:
    changes = {}
    if before.display_name != after.display_name:
        changes["display_name"] = (before.display_name, after.display_name)
    return changes
