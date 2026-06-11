from __future__ import annotations

from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Util", "emoji": "🛠️", "description": "Slowmode e logs de nickname"}
SECTION = "moderation_util"
TITLE = "Utilidades de Moderação"
DESCRIPTION = "Configure slowmode padrão e logs de alteração de nickname."
DEFAULTS = {"enabled": True, "default_slowmode_seconds": 0, "nick_logs": True}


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
