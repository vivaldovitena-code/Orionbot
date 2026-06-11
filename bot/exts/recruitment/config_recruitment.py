from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Recruitment", "emoji": "📝", "description": "Formulários, aprovação e votos"}
SECTION = "recruitment"
TITLE = "Recruitment"
DESCRIPTION = "Configure formulários, aprovação, nomeações e votação."
DEFAULTS = {
    "enabled": True,
    "applications_channel_id": None,
    "approval_role_ids": [],
    "votes_required": 3,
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
