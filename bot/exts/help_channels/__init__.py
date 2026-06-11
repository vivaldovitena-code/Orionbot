from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Auto-discovery de submodulos
# ---------------------------------------------------------------------------

_PACKAGE = __name__  # "bot.exts.help_channels"
_HERE = Path(__file__).parent

# Lista ordenada de todos os slugs de submodulo
SUBMODULE_SLUGS: list[str] = sorted(
    mod.name
    for mod in pkgutil.iter_modules([str(_HERE)])
    if mod.name.startswith("config_help_")
)

# Registo completo: slug -> modulo importado
_registry: dict[str, Any] = {}


def _load_registry() -> None:
    for slug in SUBMODULE_SLUGS:
        mod = importlib.import_module(f"{_PACKAGE}.{slug}")
        _registry[slug] = mod


_load_registry()


# ---------------------------------------------------------------------------
# Dropdown helpers
# ---------------------------------------------------------------------------

def get_dropdown_options() -> list[dict[str, str]]:
    """
    Retorna lista de opcoes para o discord.ui.Select do dropdown.
    Cada entrada tem:
        label       -> TITLE do submodulo
        value       -> SECTION (slug)
        description -> DESCRIPTION do submodulo
    """
    options = []
    for slug, mod in _registry.items():
        info = getattr(mod, "MENU_INFO", {})
        options.append(
            {
                "label": info.get("name", getattr(mod, "TITLE", slug)),
                "value": getattr(mod, "SECTION", slug),
                "description": info.get("description", getattr(mod, "DESCRIPTION", "")),
            }
        )
    return options


def get_submodule(slug: str) -> Any | None:
    """Retorna o modulo correspondente ao slug, ou None."""
    return _registry.get(slug)


# ---------------------------------------------------------------------------
# Setup — carrega todos os cogs ao iniciar
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    for slug, mod in _registry.items():
        setup_fn = getattr(mod, "setup", None)
        if callable(setup_fn):
            await setup_fn(bot)
