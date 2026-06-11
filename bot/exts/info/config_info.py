from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Info", "emoji": "ℹ️", "description": "Comandos informativos"}
SECTION = "info"
TITLE = "Info"
DESCRIPTION = "Configure cache, permissões e comandos informativos."
DEFAULTS = {"enabled": True, "cache_seconds": 300, "restricted_role_ids": []}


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
