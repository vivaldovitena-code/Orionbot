from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Fun", "emoji": "🎲", "description": "Comandos de diversão"}
SECTION = "fun"
TITLE = "Fun"
DESCRIPTION = "Ative comandos, ajuste cooldowns e defina canais permitidos."
DEFAULTS = {
    "enabled": True,
    "cooldown_seconds": 5,
    "allowed_channel_ids": [],
    "blacklist_channel_ids": [],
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
