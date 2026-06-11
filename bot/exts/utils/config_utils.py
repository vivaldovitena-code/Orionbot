from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Utils", "emoji": "🧰", "description": "Reminders, pastebin e thread bumper"}
SECTION = "utils"
TITLE = "Utils"
DESCRIPTION = "Configure lembretes, upload pastebin e bump de threads."
DEFAULTS = {"enabled": True, "reminders": True, "pastebin": True, "thread_bumper": True}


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
