from __future__ import annotations

from tests.helpers import make_guild_config


def test_make_guild_config() -> None:
    assert make_guild_config(prefix="!") == {"1": {"prefix": "!"}}
