from __future__ import annotations

import asyncio
import os

import discord
from dotenv import load_dotenv

from bot.bot import OrionBot, get_prefix
from bot.log import setup_logging


async def main() -> None:
    load_dotenv()
    setup_logging()

    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN nao foi definido no .env")

    intents = discord.Intents.default()
    intents.guilds = True
    intents.members = True
    intents.messages = True
    intents.message_content = True
    intents.moderation = True

    bot = OrionBot(
        command_prefix=get_prefix,
        intents=intents,
        help_command=None,
    )
    async with bot:
        await bot.start(token)


if __name__ == "__main__":
    asyncio.run(main())
