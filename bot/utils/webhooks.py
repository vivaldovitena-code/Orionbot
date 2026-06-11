from __future__ import annotations

import discord


async def get_or_create_webhook(channel: discord.TextChannel, name: str) -> discord.Webhook:
    webhooks = await channel.webhooks()
    for webhook in webhooks:
        if webhook.name == name:
            return webhook
    return await channel.create_webhook(name=name)
