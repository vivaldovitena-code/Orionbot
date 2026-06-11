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

MENU_INFO = {"name": "Desmute Automatico", "description": "Desmuta automaticamente utilizadores apos o fim da punicao."}

SECTION = "config_help_automute"
TITLE = "Desmute Automatico"
DESCRIPTION = "Desmuta automaticamente utilizadores apos o fim da punicao."
DEFAULTS: dict[str, Any] = {'enabled': False, 'mute_role_id': None}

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

class DesmutekAutomaticoListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        cfg = _cfg(self.bot, after.guild.id)
        if not cfg.get("enabled", False):
            return
        mute_role_id = cfg.get("mute_role_id")
        if not mute_role_id:
            return
        role = after.guild.get_role(mute_role_id)
        if role and role in after.roles and role not in before.roles:
            async def auto_unmute():
                await asyncio.sleep(600)
                try:
                    await after.remove_roles(role, reason="Tempo de mute expirado (Auto)")
                except Exception:
                    pass
            asyncio.create_task(auto_unmute())


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(DesmutekAutomaticoListener(bot))
