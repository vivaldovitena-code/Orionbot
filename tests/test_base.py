from __future__ import annotations

from tests.base import PROJECT_ROOT


def test_project_root_exists() -> None:
    assert PROJECT_ROOT.exists()
