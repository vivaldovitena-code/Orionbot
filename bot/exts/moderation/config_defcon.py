from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Defcon", "emoji": "🚨", "description": "Níveis e lockdown automático"}
SECTION = "defcon"
TITLE = "Defcon"
DESCRIPTION = "Configure níveis, lockdown automático e verificações."
DEFAULTS = {"enabled": True, "level": 5, "auto_lockdown": False, "verification_required": False}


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
