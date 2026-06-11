from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Welcome", "emoji": "👋", "description": "Boas-vindas e cargo automático"}
SECTION = "welcome"
TITLE = "Welcome"
DESCRIPTION = "Configure DM ou servidor, embed, mensagem customizada e cargo automático."
DEFAULTS = {
    "enabled": True,
    "send_dm": False,
    "channel_id": None,
    "message": "Bem-vindo(a), {member}!",
    "auto_role_id": None,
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
