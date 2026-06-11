from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Ban", "emoji": "🔨", "description": "Permissões, logs, motivo e DM"}
SECTION = "ban"
TITLE = "Ban"
DESCRIPTION = "Configure quem pode banir, logs, motivo obrigatório e DM automática."
DEFAULTS = {
    "enabled": True,
    "required_reason": True,
    "dm_user": True,
    "logs_channel_id": None,
    "allowed_role_ids": [],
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
