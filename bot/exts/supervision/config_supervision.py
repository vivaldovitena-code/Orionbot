from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Supervision", "emoji": "👁️", "description": "Logs de mensagens, voz e perfis"}
SECTION = "supervision"
TITLE = "Supervision"
DESCRIPTION = "Configure logs de mensagens, joins/leaves, voz, moderação e perfis."
DEFAULTS = {
    "enabled": True,
    "message_logs": True,
    "voice_logs": True,
    "profile_logs": True,
    "logs_channel_id": None,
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
