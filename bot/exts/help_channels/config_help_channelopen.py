from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView, build_section_panel

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "Abertura de Canal", "description": "Abre ou fecha canais automaticamente em horarios programados."}

SECTION = "config_help_channelopen"
TITLE = "Abertura de Canal"
DESCRIPTION = "Abre ou fecha canais automaticamente em horarios programados."
DEFAULTS: dict[str, Any] = {'enabled': False, 'channels_config': {}}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = value
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()

# ---------------------------------------------------------------------------
# Panel builder
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot: Any, config: Any, owner_id: int | None = None):
    return await build_section_panel(
        guild,
        bot,
        config,
        section=SECTION,
        title=TITLE,
        description=DESCRIPTION,
        defaults=DEFAULTS,
        owner_id=owner_id,
    )

# ---------------------------------------------------------------------------
# Config view
# ---------------------------------------------------------------------------

class ConfigView(SectionConfigView):
    def __init__(self, bot: Any, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=SECTION,
            title=TITLE,
            description=DESCRIPTION,
            defaults=DEFAULTS,
        )

# ---------------------------------------------------------------------------
# Listener Cog
# ---------------------------------------------------------------------------

class AberturaDeCanaisListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        if message.content.startswith("!abrir"):
            try:
                overwrite = message.channel.overwrites_for(message.guild.default_role)
                overwrite.send_messages = True
                await message.channel.set_permissions(message.guild.default_role, overwrite=overwrite)
                await message.reply("Canal aberto com sucesso!")
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(AberturaDeCanaisListener(bot))
