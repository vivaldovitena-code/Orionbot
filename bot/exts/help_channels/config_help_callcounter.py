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

MENU_INFO = {"name": "Contador em Call", "description": "Mostra o total de membros conectados em chamadas de voz no nome de um canal."}

SECTION = "config_help_callcounter"
TITLE = "Contador em Call X"
DESCRIPTION = "Mostra o total de membros conectados em chamadas de voz no nome de um canal."
DEFAULTS: dict[str, Any] = {'enabled': False, 'channel_id': None}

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

class ContadorEmCallListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return
        channel_id = cfg.get("channel_id")
        if not channel_id:
            return
        channel = member.guild.get_channel(channel_id)
        if channel:
            in_call = sum(len(c.members) for c in member.guild.voice_channels)
            try:
                await channel.edit(name=f"Em Call: {in_call}")
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(ContadorEmCallListener(bot))
