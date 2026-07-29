from __future__ import annotations

import copy

import discord

from bot.utils.panels import SectionConfigView, build_section_panel
from bot.exts.backend.menu import BackToModuleButton

MENU_INFO = [
    {
        "name": "Configuracao de Tickets",
        "emoji": None,
        "description": "Configure regras gerais dos tickets",
        "slug": "config_fun",
    },
    {
        "name": "Cadastrar Ticket",
        "emoji": None,
        "description": "Cadastre o canal onde o painel de ticket sera enviado",
        "slug": "ticket_cadastrar",
    },
    {
        "name": "Gerenciar Tickets",
        "emoji": None,
        "description": "Gerencie os tickets cadastrados por canal",
        "slug": "ticket_gerenciar",
    },
    {
        "name": "Avaliacao e Ranking",
        "emoji": None,
        "description": "Configure avaliacoes e ranking dos atendentes",
        "slug": "ticket_avaliacao_ranking",
    },
]
SECTION = "tickets"
TITLE = "Configuracoes dos Tickets"
DESCRIPTION = "Configure o sistema de tickets do servidor."
DEFAULTS = {
    "log_channel_id": None,
    "mention_member": True,
    "mention_staff": True,
    "require_reason_open": False,
    "require_reason_close": True,
    "lock_ticket_role_id": None,
    "tickets_configured": 0,
    "registered_channel_ids": [],
    "panels": {},
    "rating": {
        "enabled": False,
        "ticket_channel_id": None,
        "logs_channel_id": None,
        "ranking_channel_id": None,
        "attendant_role_ids": [],
        "ranking": {},
        "ratings": [],
    },
}


async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = {**DEFAULTS, **config.get(SECTION, {})}

    log_channel = guild.get_channel(cfg["log_channel_id"]) if cfg["log_channel_id"] else None
    log_channel_mention = log_channel.mention if log_channel else "Nao definido"

    marcacao_valor = "Sim" if cfg["mention_member"] and cfg["mention_staff"] else "Nao"
    motivo_abrir = "Sim" if cfg["require_reason_open"] else "Nao"
    motivo_fechar = "Sim" if cfg["require_reason_close"] else "Nao"

    lock_role = guild.get_role(cfg["lock_ticket_role_id"]) if cfg["lock_ticket_role_id"] else None
    trava_valor = lock_role.mention if lock_role else "Nao definido"

    registered = cfg.get("registered_channel_ids") or []
    tickets_count = len(registered) if isinstance(registered, list) else cfg["tickets_configured"]

    informacoes = (
        f"Canal de Logs: {log_channel_mention}\n"
        f"Marcar membro/staff: `{marcacao_valor}`\n"
        f"Motivo Obrigatorio: Abrir: `{motivo_abrir}` | Fechar: `{motivo_fechar}`\n"
        f"Tickets Configurados: `{tickets_count} tickets`\n"
        f"Trava Ticket: {trava_valor}"
    )

    observacoes = (
        "1. Voce pode definir se quer marcar o membro e a staff ao abrir um ticket ou nao marcar.\n\n"
        "2. Voce pode definir se e obrigatorio informar um motivo ao fechar o ticket ou nao.\n\n"
        "3. Voce pode travar o fechamento do ticket para so quem assumiu o ticket atual poder "
        "fecha-lo ou enviar mensagem e, informar cargos imunes a isso."
    )

    embed = discord.Embed(color=0x5865F2)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )
    embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.add_field(name="Informacoes", value=informacoes, inline=False)
    embed.add_field(name="Observacoes", value=observacoes, inline=False)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )
    embed.timestamp = discord.utils.utcnow()

    return embed


def _build_motivo_embed(guild: discord.Guild, bot, cfg: dict) -> discord.Embed:
    status_abrir = "Ativado" if cfg.get("require_reason_open", False) else "Desativado"
    status_fechar = "Ativado" if cfg.get("require_reason_close", True) else "Desativado"

    embed = discord.Embed(color=0x5865F2)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )
    embed.set_thumbnail(url=bot.user.display_avatar.url)

    embed.add_field(
        name="Motivo ao Abrir",
        value=(
            f"Status: `{status_abrir}`\n"
            "Obs: Quando ativado, o usuario sera obrigado a informar um motivo ao **abrir** um ticket."
        ),
        inline=False,
    )
    embed.add_field(
        name="Motivo ao Fechar",
        value=(
            f"Status: `{status_fechar}`\n"
            "Obs: Quando ativado, sera obrigatorio informar um motivo ao **fechar** um ticket."
        ),
        inline=False,
    )

    embed.set_footer(
        text=f"{guild.name} | Clique nos botoes para alternar",
        icon_url=guild.icon.url if guild.icon else None,
    )
    embed.timestamp = discord.utils.utcnow()

    return embed


class _MotivoView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self._build_buttons()

    def _build_buttons(self) -> None:
        self.clear_items()

        motivo_abrir_btn = discord.ui.Button(
            label="Motivo Abrir",
            style=discord.ButtonStyle.secondary,
            row=0,
        )
        motivo_abrir_btn.callback = self._toggle_abrir
        self.add_item(motivo_abrir_btn)

        motivo_fechar_btn = discord.ui.Button(
            label="Motivo Fechar",
            style=discord.ButtonStyle.success,
            row=0,
        )
        motivo_fechar_btn.callback = self._toggle_fechar
        self.add_item(motivo_fechar_btn)

    async def _refresh(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        config = self.bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **config.get(SECTION, {})}
        embed = _build_motivo_embed(guild, self.bot, cfg)
        view = _MotivoView(self.bot, self.owner_id, self.module_slug)
        await interaction.edit_original_response(embed=embed, view=view)

    async def _toggle_abrir(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
            return

        await interaction.response.defer()

        config = self.bot.get_guild_config(interaction.guild.id)
        cfg = config.get(SECTION, {})
        atual = cfg.get("require_reason_open", DEFAULTS["require_reason_open"])
        config.setdefault(SECTION, {})["require_reason_open"] = not atual
        self.bot.save_guild_config()

        await self._refresh(interaction)

    async def _toggle_fechar(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
            return

        await interaction.response.defer()

        config = self.bot.get_guild_config(interaction.guild.id)
        cfg = config.get(SECTION, {})
        atual = cfg.get("require_reason_close", DEFAULTS["require_reason_close"])
        config.setdefault(SECTION, {})["require_reason_close"] = not atual
        self.bot.save_guild_config()

        await self._refresh(interaction)


class _LogChannelView(discord.ui.View):
    """View com dropdown nativo (ChannelSelect) para escolher o canal de logs."""

    def __init__(self, bot, owner_id: int, module_slug: str, parent_view: "ConfigView") -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.parent_view = parent_view

        select = discord.ui.ChannelSelect(
            placeholder="Selecione um canal...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
        )
        select.callback = self._on_select
        self.add_item(select)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        select: discord.ui.ChannelSelect = self.children[0]
        channel = select.values[0]

        config = self.bot.get_guild_config(interaction.guild.id)
        config.setdefault(SECTION, {})["log_channel_id"] = channel.id
        self.bot.save_guild_config()

        await interaction.edit_original_response(
            content=f"Canal de logs definido como {channel.mention}.",
            view=None,
        )

        await self.parent_view._refresh_panel(interaction)

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True


class _TravarTicketView(discord.ui.View):
    """View com dropdown nativo (RoleSelect) para escolher os cargos imunes a trava de ticket."""

    def __init__(self, bot, owner_id: int, module_slug: str, parent_view: "ConfigView") -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.parent_view = parent_view

        select = discord.ui.RoleSelect(
            placeholder="Selecione cargos...",
            min_values=1,
            max_values=1,
        )
        select.callback = self._on_select
        self.add_item(select)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        select: discord.ui.RoleSelect = self.children[0]
        role = select.values[0]

        config = self.bot.get_guild_config(interaction.guild.id)
        config.setdefault(SECTION, {})["lock_ticket_role_id"] = role.id
        self.bot.save_guild_config()

        await interaction.edit_original_response(
            content=f"Trava de ticket definida para {role.mention}.",
            view=None,
        )

        await self.parent_view._refresh_panel(interaction)

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True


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
        self._build_buttons()

    def _build_buttons(self) -> None:
        self.clear_items()

        canal_logs_btn = discord.ui.Button(
            label="Canal de Logs",
            style=discord.ButtonStyle.secondary,
            row=0,
        )
        canal_logs_btn.callback = self._canal_logs_callback
        self.add_item(canal_logs_btn)

        marcacao_btn = discord.ui.Button(
            label="Marcacao",
            style=discord.ButtonStyle.secondary,
            row=0,
        )
        marcacao_btn.callback = self._marcacao_callback
        self.add_item(marcacao_btn)

        motivo_btn = discord.ui.Button(
            label="Motivo",
            style=discord.ButtonStyle.secondary,
            row=0,
        )
        motivo_btn.callback = self._motivo_callback
        self.add_item(motivo_btn)

        travar_btn = discord.ui.Button(
            label="Travar Ticket",
            style=discord.ButtonStyle.secondary,
            row=0,
        )
        travar_btn.callback = self._travar_callback
        self.add_item(travar_btn)

        resetar_btn = discord.ui.Button(
            label="Resetar Tudo",
            style=discord.ButtonStyle.danger,
            row=1,
        )
        resetar_btn.callback = self._resetar_callback
        self.add_item(resetar_btn)

        self.add_item(BackToModuleButton(self.module_slug))

    async def _refresh_panel(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        config = self.bot.get_guild_config(guild.id)
        embed = await build_panel(guild, self.bot, config)
        view = ConfigView(self.bot, self.owner_id, self.module_slug)
        await interaction.edit_original_response(embed=embed, view=view)

    async def _canal_logs_callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
            return

        view = _LogChannelView(self.bot, self.owner_id, self.module_slug, self)
        await interaction.response.send_message(
            "Selecione o canal de logs que deseja definir.",
            view=view,
            ephemeral=True,
        )

    async def _marcacao_callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        config = self.bot.get_guild_config(interaction.guild.id)
        cfg = config.get(SECTION, {})
        atual = cfg.get("mention_member", DEFAULTS["mention_member"]) and cfg.get(
            "mention_staff", DEFAULTS["mention_staff"]
        )
        novo = not atual
        config.setdefault(SECTION, {}).update({"mention_member": novo, "mention_staff": novo})
        self.bot.save_guild_config()

        status = "ativada" if novo else "desativada"
        await interaction.followup.send(f"Marcacao {status}.", ephemeral=True)
        await self._refresh_panel(interaction)

    async def _motivo_callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        config = self.bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **config.get(SECTION, {})}

        embed = _build_motivo_embed(guild, self.bot, cfg)
        view = _MotivoView(self.bot, self.owner_id, self.module_slug)

        await interaction.followup.send(embed=embed, view=view, ephemeral=True)

    async def _travar_callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
            return

        view = _TravarTicketView(self.bot, self.owner_id, self.module_slug, self)
        await interaction.response.send_message(
            "Selecione os cargos que poderao fechar ou conversar em qualquer ticket "
            "(cargos imunes).",
            view=view,
            ephemeral=True,
        )

    async def _resetar_callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao tem permissao.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        config = self.bot.get_guild_config(interaction.guild.id)
        config[SECTION] = copy.deepcopy(DEFAULTS)
        self.bot.save_guild_config()

        await interaction.followup.send("Configuracoes resetadas para o padrao.", ephemeral=True)
        await self._refresh_panel(interaction)


async def setup(bot) -> None:
    pass
