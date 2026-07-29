from __future__ import annotations

import discord

SECTION = "tickets"
TITLE = "Avaliacao e Ranking - Ticket"


def _get_section(bot, guild_id: int) -> dict:
    config = bot.get_guild_config(guild_id)
    section = config.setdefault(SECTION, {})
    section.setdefault("registered_channel_ids", [])
    rating = section.setdefault("rating", {})
    rating.setdefault("enabled", False)
    rating.setdefault("ticket_channel_id", None)
    rating.setdefault("logs_channel_id", None)
    rating.setdefault("ranking_channel_id", None)
    rating.setdefault("attendant_role_ids", [])
    rating.setdefault("ranking", {})
    rating.setdefault("ratings", [])
    return section


def _channel_text(guild: discord.Guild, channel_id: int | None, fallback: str = "N/A") -> str:
    channel = guild.get_channel(int(channel_id)) if channel_id else None
    return channel.mention if channel else f"`{fallback}`"


def _ticket_options(guild: discord.Guild, config: dict) -> list[discord.SelectOption]:
    ids = config.get(SECTION, {}).get("registered_channel_ids") or []
    options = []
    for channel_id in ids[:25]:
        channel = guild.get_channel(int(channel_id))
        if channel is not None:
            options.append(
                discord.SelectOption(
                    label=f"#{channel.name}"[:100],
                    value=str(channel.id),
                    description="Configurar avaliacao deste ticket",
                )
            )
    return options


def _build_select_embed(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    options = _ticket_options(guild, config)
    lines = [f"- <#{option.value}>" for option in options]

    embed = discord.Embed(
        title=TITLE,
        description="Selecione o ticket que tera avaliacao e ranking configurados.",
        color=0x5865F2,
    )
    embed.set_author(name=guild.name, icon_url=guild.icon.url if guild.icon else None)
    embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.add_field(
        name="Tickets cadastrados",
        value="\n".join(lines) if lines else "`Nenhum ticket cadastrado.`",
        inline=False,
    )
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    embed.timestamp = discord.utils.utcnow()
    return embed


def _build_rating_embed(guild: discord.Guild, bot, ticket_channel_id: int) -> discord.Embed:
    section = _get_section(bot, guild.id)
    rating = section["rating"]
    status = "Ativada" if rating.get("enabled") else "Desativada"
    attendant_count = len(rating.get("attendant_role_ids") or [])

    embed = discord.Embed(title=TITLE, color=0x5865F2)
    embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.add_field(
        name="Informacoes",
        value=(
            f"Ticket Atual: {_channel_text(guild, ticket_channel_id)}\n"
            f"Status: `{status}`\n"
            f"Canal Logs: {_channel_text(guild, rating.get('logs_channel_id'))}\n"
            f"Canal Ranking: {_channel_text(guild, rating.get('ranking_channel_id'))}\n"
            f"Atendentes: `{attendant_count} atendentes`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Observacoes",
        value=(
            "Sistema de avaliacoes de seus atendentes. Monitore a performance "
            "de sua equipe com rankings e logs detalhados."
        ),
        inline=False,
    )
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    embed.timestamp = discord.utils.utcnow()
    return embed


class ConfigView(discord.ui.View):
    def __init__(
        self,
        bot,
        owner_id: int,
        module_slug: str,
        guild: discord.Guild | None = None,
        config: dict | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        options = _ticket_options(guild, config or {}) if guild is not None else []
        self.add_item(TicketSelect(options))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
        return False


class TicketSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]) -> None:
        if not options:
            options = [discord.SelectOption(label="Nenhum ticket cadastrado", value="_none")]
        super().__init__(
            placeholder="Selecione um ticket cadastrado...",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Disponivel apenas em servidores.", ephemeral=True)
            return
        if self.values[0] == "_none":
            await interaction.response.send_message("Nenhum ticket cadastrado ainda.", ephemeral=True)
            return

        ticket_channel_id = int(self.values[0])
        section = _get_section(self.view.bot, interaction.guild.id)
        section["rating"]["ticket_channel_id"] = ticket_channel_id
        self.view.bot.save_guild_config()
        await interaction.response.edit_message(
            embed=_build_rating_embed(interaction.guild, self.view.bot, ticket_channel_id),
            view=RatingView(self.view.bot, self.view.owner_id, self.view.module_slug, ticket_channel_id),
        )


class RatingView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, ticket_channel_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.ticket_channel_id = ticket_channel_id
        self._build_buttons()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
        return False

    def _build_buttons(self) -> None:
        buttons = [
            ("Voltar", discord.ButtonStyle.primary, self._back, 0),
            ("Ativar", discord.ButtonStyle.success, self._toggle_enabled, 0),
            ("Configurar Canais", discord.ButtonStyle.secondary, self._configure_channels, 0),
            ("Listar Atendentes", discord.ButtonStyle.primary, self._list_attendants, 0),
            ("Resetar Ranking", discord.ButtonStyle.danger, self._reset_ranking, 0),
            ("Resetar Avaliacoes", discord.ButtonStyle.danger, self._reset_ratings, 1),
            ("Resetar Tudo", discord.ButtonStyle.danger, self._reset_all, 1),
        ]
        for label, style, callback, row in buttons:
            button = discord.ui.Button(label=label, style=style, row=row)
            button.callback = callback
            self.add_item(button)

    async def _refresh_message(self, message: discord.Message, guild: discord.Guild) -> None:
        await message.edit(
            embed=_build_rating_embed(guild, self.bot, self.ticket_channel_id),
            view=RatingView(self.bot, self.owner_id, self.module_slug, self.ticket_channel_id),
        )

    async def _back(self, interaction: discord.Interaction) -> None:
        config = self.bot.get_guild_config(interaction.guild.id)
        await interaction.response.edit_message(
            embed=_build_select_embed(interaction.guild, self.bot, config),
            view=ConfigView(self.bot, self.owner_id, self.module_slug, interaction.guild, config),
        )

    async def _toggle_enabled(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.bot, interaction.guild.id)
        rating = section["rating"]
        rating["enabled"] = not bool(rating.get("enabled"))
        rating["ticket_channel_id"] = self.ticket_channel_id
        self.bot.save_guild_config()
        await interaction.response.send_message("Status da avaliacao atualizado.", ephemeral=True)
        await self._refresh_message(interaction.message, interaction.guild)

    async def _configure_channels(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            "Configure os canais e cargos da avaliacao.",
            view=_RatingConfigView(self, interaction.message),
            ephemeral=True,
        )

    async def _list_attendants(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.bot, interaction.guild.id)
        role_ids = section["rating"].get("attendant_role_ids") or []
        roles = [interaction.guild.get_role(int(role_id)) for role_id in role_ids]
        mentions = [role.mention for role in roles if role is not None]
        ranking = section["rating"].get("ranking") or {}
        ranking_lines = [
            f"<@{member_id}>: `{score}` pontos"
            for member_id, score in sorted(ranking.items(), key=lambda item: item[1], reverse=True)[:10]
        ]
        content = "\n".join(mentions) if mentions else "`Nenhum cargo de atendente definido.`"
        if ranking_lines:
            content += "\n\nRanking:\n" + "\n".join(ranking_lines)
        await interaction.response.send_message(content, ephemeral=True)

    async def _reset_ranking(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.bot, interaction.guild.id)
        section["rating"]["ranking"] = {}
        self.bot.save_guild_config()
        await interaction.response.send_message("Ranking resetado.", ephemeral=True)
        await self._refresh_message(interaction.message, interaction.guild)

    async def _reset_ratings(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.bot, interaction.guild.id)
        section["rating"]["ratings"] = []
        self.bot.save_guild_config()
        await interaction.response.send_message("Avaliacoes resetadas.", ephemeral=True)
        await self._refresh_message(interaction.message, interaction.guild)

    async def _reset_all(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.bot, interaction.guild.id)
        section["rating"] = {
            "enabled": False,
            "ticket_channel_id": self.ticket_channel_id,
            "logs_channel_id": None,
            "ranking_channel_id": None,
            "attendant_role_ids": [],
            "ranking": {},
            "ratings": [],
        }
        self.bot.save_guild_config()
        await interaction.response.send_message("Avaliacao e ranking resetados.", ephemeral=True)
        await self._refresh_message(interaction.message, interaction.guild)


class _RatingConfigView(discord.ui.View):
    def __init__(self, parent: RatingView, source_message: discord.Message) -> None:
        super().__init__(timeout=120)
        self.parent = parent
        self.source_message = source_message

        logs = discord.ui.ChannelSelect(
            placeholder="Canal de logs das avaliacoes...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
            row=0,
        )
        logs.callback = self._logs_callback
        self.add_item(logs)

        ranking = discord.ui.ChannelSelect(
            placeholder="Canal do ranking...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
            row=1,
        )
        ranking.callback = self._ranking_callback
        self.add_item(ranking)

        roles = discord.ui.RoleSelect(
            placeholder="Cargos atendentes...",
            min_values=1,
            max_values=10,
            row=2,
        )
        roles.callback = self._roles_callback
        self.add_item(roles)

    async def _update_source(self, interaction: discord.Interaction) -> None:
        await self.source_message.edit(
            embed=_build_rating_embed(interaction.guild, self.parent.bot, self.parent.ticket_channel_id),
            view=RatingView(self.parent.bot, self.parent.owner_id, "fun", self.parent.ticket_channel_id),
        )

    async def _logs_callback(self, interaction: discord.Interaction) -> None:
        select: discord.ui.ChannelSelect = self.children[0]
        channel = select.values[0]
        section = _get_section(self.parent.bot, interaction.guild.id)
        section["rating"]["logs_channel_id"] = channel.id
        self.parent.bot.save_guild_config()
        await self._update_source(interaction)
        await interaction.response.send_message(f"Canal de logs definido como {channel.mention}.", ephemeral=True)

    async def _ranking_callback(self, interaction: discord.Interaction) -> None:
        select: discord.ui.ChannelSelect = self.children[1]
        channel = select.values[0]
        section = _get_section(self.parent.bot, interaction.guild.id)
        section["rating"]["ranking_channel_id"] = channel.id
        self.parent.bot.save_guild_config()
        await self._update_source(interaction)
        await interaction.response.send_message(f"Canal de ranking definido como {channel.mention}.", ephemeral=True)

    async def _roles_callback(self, interaction: discord.Interaction) -> None:
        select: discord.ui.RoleSelect = self.children[2]
        section = _get_section(self.parent.bot, interaction.guild.id)
        section["rating"]["attendant_role_ids"] = [role.id for role in select.values]
        self.parent.bot.save_guild_config()
        await self._update_source(interaction)
        await interaction.response.send_message("Cargos atendentes atualizados.", ephemeral=True)


async def build_panel(guild: discord.Guild, bot, config: dict):
    return _build_select_embed(guild, bot, config), ConfigView(bot, 0, "fun", guild, config)


async def setup(bot) -> None:
    pass
