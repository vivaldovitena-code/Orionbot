from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Mod Log", "emoji": "📜", "description": "Canal, tipos de logs e estilo"}
SECTION = "mod_log"
TITLE = "Mod Log"
DESCRIPTION = "Configure canal de logs, tipos registrados e estilo dos embeds."
DEFAULTS = {
    "enabled": True,
    "channel_id": None,
    "events": ["ban", "kick", "mute", "warn", "clean"],
    "embed_style": "default",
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
