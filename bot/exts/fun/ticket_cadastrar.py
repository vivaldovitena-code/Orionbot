from __future__ import annotations

import discord

SECTION = "tickets"
TITLE = "Cadastrar Ticket"
DESCRIPTION = "Escolha o canal onde o painel de ticket sera enviado."


def _get_ticket_section(bot, guild_id: int) -> dict:
    config = bot.get_guild_config(guild_id)
    section = config.setdefault(SECTION, {})
    section.setdefault("registered_channel_ids", [])
    section.setdefault("panels", {})
    section.setdefault("tickets_configured", 0)
    return section


def _ensure_panel(section: dict, channel: discord.abc.GuildChannel) -> dict:
    panels = section.setdefault("panels", {})
    panel = panels.setdefault(
        str(channel.id),
        {
            "channel_id": channel.id,
            "log_channel_id": None,
            "category_id": None,
            "responsible_role_ids": [],
            "use_threads": False,
            "use_button": False,
            "use_select_menu": False,
            "schedule": None,
            "embed_title": "Abrir Ticket",
            "embed_description": "Clique para abrir um atendimento com a equipe.",
        },
    )
    panel["channel_id"] = channel.id
    return panel


def _build_embed(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    section = config.get(SECTION, {})
    ids = section.get("registered_channel_ids") or []
    channels = []
    for channel_id in ids:
        channel = guild.get_channel(int(channel_id))
        if channel is not None:
            channels.append(channel.mention)

    embed = discord.Embed(title=TITLE, description=DESCRIPTION, color=0x5865F2)
    embed.set_author(name=guild.name, icon_url=guild.icon.url if guild.icon else None)
    embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.add_field(
        name="Canais cadastrados",
        value="\n".join(channels) if channels else "`Nenhum canal cadastrado.`",
        inline=False,
    )
    embed.add_field(
        name="Como funciona",
        value="Selecione abaixo o canal que recebera o painel do ticket.",
        inline=False,
    )
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    embed.timestamp = discord.utils.utcnow()
    return embed


class ConfigView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug

        select = discord.ui.ChannelSelect(
            placeholder="Selecione o canal do ticket...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
        )
        select.callback = self._on_channel_select
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
        return False

    async def _on_channel_select(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return

        select: discord.ui.ChannelSelect = self.children[0]
        channel = select.values[0]

        section = _get_ticket_section(self.bot, interaction.guild.id)
        registered = section.setdefault("registered_channel_ids", [])
        if channel.id not in registered:
            registered.append(channel.id)
        _ensure_panel(section, channel)
        section["tickets_configured"] = len(registered)
        self.bot.save_guild_config()

        embed = _build_embed(interaction.guild, self.bot, self.bot.get_guild_config(interaction.guild.id))
        view = ConfigView(self.bot, self.owner_id, self.module_slug)
        await interaction.response.edit_message(embed=embed, view=view)
        await interaction.followup.send(
            f"Ticket cadastrado para ser enviado em {channel.mention}.",
            ephemeral=True,
        )


async def build_panel(guild: discord.Guild, bot, config: dict):
    return _build_embed(guild, bot, config), ConfigView(bot, 0, "fun")


async def setup(bot) -> None:
    pass
