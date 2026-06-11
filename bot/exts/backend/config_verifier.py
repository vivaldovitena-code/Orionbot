from __future__ import annotations

from discord.ext import commands

from bot.bot import OrionBot
from bot.utils.panels import SectionConfigView, build_section_panel

MENU_INFO = {"name": "Verifier", "emoji": "✅", "description": "Verificação automática de configurações"}
SECTION = "config_verifier"
TITLE = "Config Verifier"
DESCRIPTION = "Configure a verificação automática das configurações por servidor."
DEFAULTS = {"enabled": True, "repair_missing_sections": True, "log_repairs": True}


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


class ConfigVerifier(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_guild_join(self, guild) -> None:
        self.bot.get_guild_config(guild.id)
        self.bot.save_guild_config()


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(ConfigVerifier(bot))
