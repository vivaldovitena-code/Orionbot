from __future__ import annotations

from bot.converters import ExtensionName


def test_extension_converter_class_exists() -> None:
    assert ExtensionName.__name__ == "ExtensionName"
