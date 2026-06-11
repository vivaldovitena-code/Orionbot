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

MENU_INFO = {"name": "Sistema de CL", "description": "Sistema de controle e limpeza de chat automatizado."}

SECTION = "config_help_clsystem"
TITLE = "Sistema de CL"
DESCRIPTION = "Sistema de controle e limpeza de chat automatizado."
DEFAULTS: dict[str, Any] = {'enabled': False, 'log_channel_id': None}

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

class SistemaDeCLListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return
        if message.content.startswith("!limpar"):
            try:
                deleted = await message.channel.purge(limit=100)
                log_channel_id = cfg.get("log_channel_id")
                if log_channel_id:
                    log_ch = message.guild.get_channel(log_channel_id)
                    if log_ch:
                        await log_ch.send(f"Sistema de CL: {message.author.mention} limpou {len(deleted)} mensagens.")
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(SistemaDeCLListener(bot))
