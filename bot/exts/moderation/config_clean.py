from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Clean", "emoji": "🧹", "description": "Limpeza de mensagens"}
SECTION = "clean"
TITLE = "Clean"
DESCRIPTION = "Configure limite máximo de limpeza e bypass de administradores."
DEFAULTS = {"enabled": True, "max_limit": 100, "admin_bypass": True}


async def build_panel(guild, bot, config):
    return await build_section_panel(
        guild, bot, config, section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS
    )


class ConfigView(SectionConfigView):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=SECTION,
            title=TITLE,
            description=DESCRIPTION,
            defaults=DEFAULTS,
        )
