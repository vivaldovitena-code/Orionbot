from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Warn", "emoji": "⚠️", "description": "Sistema de advertências"}
SECTION = "warn"
TITLE = "Warn"
DESCRIPTION = "Configure limite de warns, timeout progressivo, ação final, logs e reset."
DEFAULTS = {
    "enabled": True,
    "limit": 3,
    "logs_channel_id": None,
    "final_action": "timeout",
    "progressive_timeout_minutes": [10, 60, 1440],
}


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
