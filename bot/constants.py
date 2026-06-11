from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXTENSIONS_PATH = PROJECT_ROOT / "bot" / "exts"
DATA_PATH = PROJECT_ROOT / "data"
LOGS_PATH = PROJECT_ROOT / "logs"

DEFAULT_PREFIX = os.getenv("DEFAULT_PREFIX", "!")
GUILD_CONFIG_PATH = os.getenv("GUILD_CONFIG_PATH", str(DATA_PATH / "guild_config.json"))
DEFAULT_EMBED_COLOR = int(os.getenv("EMBED_COLOR", "0x5865F2"), 0)

IGNORED_MENU_NAMES = {"__pycache__"}
