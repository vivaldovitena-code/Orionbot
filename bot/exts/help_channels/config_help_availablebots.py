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

MENU_INFO = {"name": "Bots Disponiveis", "description": "Mantem controle da disponibilidade online de bots publicos essenciais."}

SECTION = "config_help_availablebots"
TITLE = "Bots Disponiveis X"
DESCRIPTION = "Mantem controle da disponibilidade online de bots publicos essenciais."
DEFAULTS: dict[str, Any] = {'enabled': False, 'bots_to_monitor': [], 'log_channel_id': None}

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

class BotsDisponiveisListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_presence_update(self, before: discord.Member, after: discord.Member) -> None:
        if not after.bot:
            return
        cfg = _cfg(self.bot, after.guild.id)
        if not cfg.get("enabled", False):
            return
        bots_to_monitor = cfg.get("bots_to_monitor", [])
        if after.id not in bots_to_monitor:
            return
        if before.status != after.status and after.status == discord.Status.offline:
            log_channel_id = cfg.get("log_channel_id")
            if log_channel_id:
                log_ch = after.guild.get_channel(log_channel_id)
                if log_ch:
                    await log_ch.send(f"Alerta: O bot {after.name} ({after.id}) ficou offline!")


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(BotsDisponiveisListener(bot))
