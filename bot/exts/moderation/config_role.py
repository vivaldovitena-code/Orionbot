from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Role", "emoji": "🏷️", "description": "Cargos protegidos e whitelist"}
SECTION = "role"
TITLE = "Role"
DESCRIPTION = "Configure cargos protegidos, logs e whitelist de cargos."
DEFAULTS = {
    "enabled": True,
    "protected_role_ids": [],
    "whitelist_role_ids": [],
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
