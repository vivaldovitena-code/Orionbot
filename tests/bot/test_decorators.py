from __future__ import annotations

from bot.decorators import module_enabled


def test_module_enabled_decorator_factory() -> None:
    assert callable(module_enabled("warn"))
