from __future__ import annotations

from bot import constants


def test_extensions_path_points_to_exts() -> None:
    assert constants.EXTENSIONS_PATH.name == "exts"
