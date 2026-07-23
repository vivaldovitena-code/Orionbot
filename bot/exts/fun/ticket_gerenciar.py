from __future__ import annotations

import asyncio
import re

import discord
from discord.ext import commands
from discord.http import Route

SECTION = "tickets"
TITLE = "Gerenciar Tickets"
_CUSTOM_EMOJI_RE = re.compile(r"<a?:[A-Za-z0-9_]{2,32}:\d{15,25}>")
_UNICODE_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F1E6-\U0001F1FF"
    "\U00002190-\U000021FF"
    "\U00002B00-\U00002BFF"
    "\U0001F900-\U0001F9FF"
    "\U00002700-\U000027BF"
    "\U0000FE0F"
    "]+"
)

WHITE_EMBED_COLOR = 0xFFFFFF


def _white_embed(description: str, *, title: str | None = None) -> discord.Embed:
    """Embed branco padrao usado para qualquer resposta simples do bot."""
    embed = discord.Embed(color=WHITE_EMBED_COLOR, description=description)
    if title:
        embed.title = title
    return embed


def _get_section(bot, guild_id: int) -> dict:
    config = bot.get_guild_config(guild_id)
    section = config.setdefault(SECTION, {})
    section.setdefault("registered_channel_ids", [])
    section.setdefault("panels", {})
    section.setdefault("tickets_configured", 0)
    section.setdefault("active_tickets", {})
    return section


def _get_active_ticket(section: dict, ticket_channel_id: int) -> dict:
    """State for one specific ticket channel (not the panel it came from).

    Keyed separately from ``panels`` because a single panel can spawn many
    ticket channels; this tracks who opened it, who is attending, and the
    moderation state for that one channel.
    """
    tickets = section.setdefault("active_tickets", {})
    ticket = tickets.setdefault(
        str(ticket_channel_id),
        {
            "panel_channel_id": None,
            "opened_by_id": None,
            "attendant_id": None,
            "selected_value": None,
        },
    )
    return ticket


_BUTTON_STYLE_NAMES = {
    discord.ButtonStyle.primary: "Azul",
    discord.ButtonStyle.secondary: "Cinza",
    discord.ButtonStyle.success: "Verde",
    discord.ButtonStyle.danger: "Vermelho",
}

_BUTTON_STYLE_CHOICES = [
    ("Azul", discord.ButtonStyle.primary),
    ("Cinza", discord.ButtonStyle.secondary),
    ("Verde", discord.ButtonStyle.success),
    ("Vermelho", discord.ButtonStyle.danger),
]

_V2_EMPTY_PREVIEW_DESC = (
    "Ainda nao ha nenhum bloco.\n"
    "Use **Adicionar item** para montar a mensagem."
)

_V2_BLOCK_TYPE_LABELS = {
    "section": "Texto / Secao",
    "gallery": "Galeria",
    "separator": "Separador",
    "selection": "Selecao",
}

# --- Sistema de atendimento (Atender / Moderacao / Fechar) ---------------
ATTEND_BUTTON_CUSTOM_ID_PREFIX = "ticket_attend"
MOD_BUTTON_CUSTOM_ID_PREFIX = "ticket_mod"
CLOSE_BUTTON_CUSTOM_ID_PREFIX = "ticket_close"
MOD_SELECT_CUSTOM_ID_PREFIX = "ticket_mod_select"
RATING_CUSTOM_ID_PREFIX = "ticket_rating"

_MOD_ACTION_OPTIONS = [
    ("add_user", "Adicionar Utilizador", None),
    ("remove_user", "Remover Utilizador", None),
    ("rename_ticket", "Renomear Ticket", None),
    ("transfer_ticket", "Transferir Ticket", None),
]


def _apply_ticket_embed_header(
    embed: discord.Embed,
    guild: discord.Guild,
    opener: discord.Member | discord.User | None,
) -> discord.Embed:
    """Apply the mandatory visual header to any embed sent inside a ticket channel.

    Required everywhere inside a ticket: small server icon + full server name
    in the author slot (icon + name + Discord's own timestamp cover "mini
    icon, name and date"), and the avatar of whoever opened the ticket in the
    top-right corner (the embed thumbnail).
    """
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )
    if opener is not None:
        embed.set_thumbnail(url=opener.display_avatar.url)
    embed.timestamp = discord.utils.utcnow()
    return embed


def _panel_defaults(channel_id: int) -> dict:
    return {
        "channel_id": channel_id,
        "log_channel_id": None,
        "category_id": None,
        "responsible_role_ids": [],
        "use_threads": False,
        "use_button": False,
        "use_select_menu": False,
        "schedule": None,
        "embed_title": "Abrir Ticket",
        "embed_description": "Clique para abrir um atendimento com a equipe.",
        "embed_color": 0x5865F2,
        "internal_embed_title": "Atendimento iniciado",
        "internal_embed_description": "Em breve a equipe ira lhe atender por aqui.",
        "panel_embed_configured": False,
        "internal_embed_configured": False,
        "panel_embed": {
            "color": 0x5865F2,
            "blocks": [
                {
                    "type": "section",
                    "image_url": "",
                    "text": "## Abrir Ticket\nClique para abrir um atendimento com a equipe.",
                }
            ],
        },
        "internal_embed": {
            "color": 0x5865F2,
            "blocks": [
                {
                    "type": "section",
                    "image_url": "",
                    "text": "## Atendimento iniciado\nEm breve a equipe ira lhe atender por aqui.",
                }
            ],
        },
        "button_label": "Abrir Ticket",
        "button_emoji": None,
        "button_style": int(discord.ButtonStyle.success.value),
        "select_options": [],
    }


def _get_panel(section: dict, channel_id: int) -> dict:
    panel = section.setdefault("panels", {}).setdefault(str(channel_id), _panel_defaults(channel_id))
    for key, value in _panel_defaults(channel_id).items():
        panel.setdefault(key, value)
    panel["channel_id"] = channel_id
    return panel


def _legacy_v2_config(panel: dict, kind: str) -> dict:
    if kind == "internal":
        title = str(panel.get("internal_embed_title") or "Atendimento iniciado").strip()
        description = str(panel.get("internal_embed_description") or "").strip()
    else:
        title = str(panel.get("embed_title") or "Abrir Ticket").strip()
        description = str(panel.get("embed_description") or "").strip()

    text_parts = []
    if title:
        text_parts.append(f"## {title}")
    if description:
        text_parts.append(description)

    return {
        "color": int(panel.get("embed_color") or 0x5865F2),
        "blocks": [
            {
                "type": "section",
                "image_url": "",
                "text": "\n".join(text_parts) or "## Ticket",
            }
        ],
    }


def _embed_config_key(kind: str) -> str:
    return "internal_embed" if kind == "internal" else "panel_embed"


def _ensure_embed_config(panel: dict, kind: str) -> dict:
    key = _embed_config_key(kind)
    cfg = panel.get(key)
    if not isinstance(cfg, dict):
        cfg = _legacy_v2_config(panel, kind)
        panel[key] = cfg
    cfg.setdefault("color", int(panel.get("embed_color") or 0x5865F2))
    blocks = cfg.setdefault("blocks", [])
    if not isinstance(blocks, list):
        cfg["blocks"] = []
    return cfg


def _sync_legacy_embed_fields(panel: dict, kind: str, cfg: dict) -> None:
    panel["embed_color"] = int(cfg.get("color") or panel.get("embed_color") or 0x5865F2)
    first_section = next(
        (block for block in cfg.get("blocks", []) if block.get("type") == "section"),
        None,
    )
    if not first_section:
        return

    text = str(first_section.get("text") or "").strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and lines[0].startswith("## "):
        title = lines[0][3:].strip()
        description = "\n".join(lines[1:]).strip()
    else:
        title = "Atendimento iniciado" if kind == "internal" else "Abrir Ticket"
        description = text

    if kind == "internal":
        panel["internal_embed_title"] = title or "Atendimento iniciado"
        panel["internal_embed_description"] = description
    else:
        panel["embed_title"] = title or "Abrir Ticket"
        panel["embed_description"] = description


def _is_embed_configured(panel: dict, kind: str) -> bool:
    cfg = panel.get(_embed_config_key(kind))
    return bool(panel.get(f"{_embed_config_key(kind)}_configured")) and isinstance(cfg, dict) and bool(cfg.get("blocks"))


def _find_ticket_option(panel: dict, selected_value: str | None = None) -> dict | None:
    options = _valid_select_options(panel)
    if selected_value is not None:
        selected_value = str(selected_value)
        for option in options:
            if str(option.get("value") or "") == selected_value:
                return option
    return options[0] if options else None


def build_default_internal_ticket_embed(
    guild: discord.Guild,
    member: discord.Member | discord.User,
    panel: dict,
    *,
    selected_value: str | None = None,
    reason: str | None = None,
) -> discord.Embed:
    """Build the fallback embed used inside a ticket when no internal V2 embed was saved."""
    option = _find_ticket_option(panel, selected_value)
    option_label = str(option.get("label") or "Ticket") if option else "Ticket"
    option_description = str(option.get("description") or "Sem descricao definida.") if option else "Sem descricao definida."
    option_emoji = str(option.get("emoji") or "").strip() if option else ""

    embed = discord.Embed(
        title=f"Ticket - {option_label}",
        description=f"{member.mention} abriu um ticket.",
        color=int(panel.get("embed_color") or 0x5865F2),
    )
    embed.add_field(
        name="Opcao escolhida",
        value=f"{option_emoji} **{option_label}**".strip(),
        inline=False,
    )
    embed.add_field(
        name="Descricao da opcao",
        value=option_description[:1024],
        inline=False,
    )
    clean_reason = str(reason or "").strip()
    if clean_reason:
        embed.add_field(name="Motivo", value=clean_reason[:1024], inline=False)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )
    _apply_ticket_embed_header(embed, guild, member)
    return embed


def _ticket_channel_name(member: discord.Member | discord.User, option: dict | None) -> str:
    base = str(option.get("label") or "ticket") if option else "ticket"
    raw = f"{base}-{member.name}"
    clean = re.sub(r"[^a-zA-Z0-9-]+", "-", raw.lower()).strip("-")
    clean = re.sub(r"-{2,}", "-", clean)
    return (clean or f"ticket-{member.id}")[:90]


def _ticket_mention_content(guild: discord.Guild, root_cfg: dict, panel: dict, member: discord.Member | discord.User) -> str | None:
    mentions = []
    if root_cfg.get("mention_member", True):
        mentions.append(member.mention)
    if root_cfg.get("mention_staff", True):
        for role_id in panel.get("responsible_role_ids") or []:
            role = guild.get_role(int(role_id))
            if role:
                mentions.append(role.mention)
    return " ".join(mentions) if mentions else None


def _internal_v2_payload(panel: dict) -> dict:
    cfg = _ensure_embed_config(panel, "internal")
    return {
        "components": _build_v2_top_components(
            cfg,
            panel,
            int(panel.get("channel_id") or 0),
            kind="internal",
            disabled_actions=True,
            include_action_fallback=False,
        ),
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


_ticket_open_locks: dict[int, asyncio.Lock] = {}


def _get_ticket_open_lock(user_id: int) -> asyncio.Lock:
    lock = _ticket_open_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _ticket_open_locks[user_id] = lock
    return lock


async def _create_ticket_from_panel(
    interaction: discord.Interaction,
    bot,
    panel_channel_id: int,
    *,
    selected_value: str | None = None,
    reason: str | None = None,
) -> None:
    if interaction.guild is None:
        if not interaction.response.is_done():
            await interaction.response.send_message(
                embed=_white_embed("Disponivel apenas em servidores."),
                ephemeral=True,
            )
        return

    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)

    guild = interaction.guild
    member = interaction.user
    section = _get_section(bot, guild.id)
    panel = _get_panel(section, panel_channel_id)
    option = _find_ticket_option(panel, selected_value)

    category_id = panel.get("category_id")
    category = guild.get_channel(int(category_id)) if category_id else None
    if not isinstance(category, discord.CategoryChannel):
        await interaction.followup.send(
            embed=_white_embed("A categoria deste ticket ainda nao foi configurada."),
            ephemeral=True,
        )
        return

    lock = _get_ticket_open_lock(member.id)
    if lock.locked():
        await interaction.followup.send(
            embed=_white_embed("Ja estou a criar um ticket para ti. Aguarda um instante."),
            ephemeral=True,
        )
        return

    async with lock:
        overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            ),
        }

        if guild.me:
            overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
            )

        for role_id in panel.get("responsible_role_ids") or []:
            role = guild.get_role(int(role_id))
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                )

        root_cfg = bot.get_guild_config(guild.id).get(SECTION, {})
        lock_role_id = root_cfg.get("lock_ticket_role_id")
        lock_role = guild.get_role(int(lock_role_id)) if lock_role_id else None
        if lock_role:
            overwrites[lock_role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            )

        try:
            channel = await guild.create_text_channel(
                name=_ticket_channel_name(member, option),
                category=category,
                overwrites=overwrites,
                reason=f"Ticket aberto por {member}",
            )
        except discord.HTTPException as exc:
            await interaction.followup.send(
                embed=_white_embed(f"Nao foi possivel criar o canal do ticket: {exc}"),
                ephemeral=True,
            )
            return

        content = _ticket_mention_content(guild, root_cfg, panel, member)
        if content:
            try:
                await channel.send(content=content, allowed_mentions=discord.AllowedMentions(users=True, roles=True))
            except discord.HTTPException:
                pass

        if _is_embed_configured(panel, "internal"):
            try:
                await _http_send_channel_message(channel, _internal_v2_payload(panel))
            except discord.HTTPException:
                fallback = build_default_internal_ticket_embed(
                    guild,
                    member,
                    panel,
                    selected_value=selected_value,
                    reason=reason,
                )
                await channel.send(embed=fallback)
        else:
            embed = build_default_internal_ticket_embed(
                guild,
                member,
                panel,
                selected_value=selected_value,
                reason=reason,
            )
            await channel.send(embed=embed)

        active_ticket = _get_active_ticket(section, channel.id)
        active_ticket["panel_channel_id"] = panel_channel_id
        active_ticket["opened_by_id"] = member.id
        active_ticket["attendant_id"] = None
        active_ticket["selected_value"] = str(selected_value) if selected_value is not None else None
        bot.save_guild_config()

        try:
            attend_embed = _build_attend_stage_embed(guild, member, option)
            await channel.send(embed=attend_embed, view=TicketAttendView(bot, channel.id))
        except discord.HTTPException:
            pass

        await interaction.followup.send(
            embed=_white_embed(f"Ticket criado: {channel.mention}"),
            ephemeral=True,
        )


def _is_ticket_staff(guild: discord.Guild, member: discord.Member, panel: dict) -> bool:
    """A staff member is anyone holding one of the panel's responsible roles."""
    role_ids = {int(role_id) for role_id in (panel.get("responsible_role_ids") or [])}
    if not role_ids:
        return False
    member_role_ids = {role.id for role in getattr(member, "roles", [])}
    return bool(role_ids & member_role_ids)


def _build_attend_stage_embed(
    guild: discord.Guild,
    opener: discord.Member | discord.User,
    option: dict | None,
) -> discord.Embed:
    option_label = str(option.get("label") or "Ticket") if option else "Ticket"
    embed = discord.Embed(
        title="Aguardando atendimento",
        description=(
            f"Ola {opener.mention}! Um membro da equipe ira atender este ticket em breve.\n"
            f"**Assunto:** {option_label}"
        ),
        color=0x5865F2,
    )
    _apply_ticket_embed_header(embed, guild, opener)
    return embed


def _build_attending_stage_embed(
    guild: discord.Guild,
    opener: discord.Member | discord.User,
    attendant: discord.Member,
) -> discord.Embed:
    embed = discord.Embed(
        title="Ticket em atendimento",
        description=(
            f"{attendant.mention} esta a atender este ticket.\n"
            "Use as opcoes de moderacao abaixo se precisares de gerir o ticket."
        ),
        color=0x2ECC71,
    )
    embed.add_field(name="Atendente", value=attendant.mention, inline=True)
    embed.add_field(name="Aberto por", value=opener.mention if opener else "`N/A`", inline=True)
    _apply_ticket_embed_header(embed, guild, opener)
    return embed


class TicketAttendView(discord.ui.View):
    """First-stage view shown right after a ticket is created: only the Atender button.

    NOTE: this button intentionally has no ``.callback`` assigned. All
    handling for this custom_id happens centrally in
    ``TicketPanelListener.on_interaction`` (same pattern already used for
    ``ticket_select``/``ticket_open``), so this view only renders the
    component without also processing the click - assigning both would
    make the interaction get acknowledged twice.
    """

    def __init__(self, bot, ticket_channel_id: int) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.ticket_channel_id = ticket_channel_id
        button = discord.ui.Button(
            label="Atender",
            style=discord.ButtonStyle.primary,
            custom_id=f"{ATTEND_BUTTON_CUSTOM_ID_PREFIX}:{ticket_channel_id}",
        )
        self.add_item(button)


async def _handle_attend_click(interaction: discord.Interaction, bot, ticket_channel_id: int) -> None:
    if interaction.guild is None:
        await interaction.response.send_message(
            embed=_white_embed("Disponivel apenas em servidores."),
            ephemeral=True,
        )
        return

    guild = interaction.guild
    section = _get_section(bot, guild.id)
    active_ticket = _get_active_ticket(section, ticket_channel_id)
    panel_channel_id = active_ticket.get("panel_channel_id")
    panel = _get_panel(section, int(panel_channel_id)) if panel_channel_id else None

    if panel is None or not _is_ticket_staff(guild, interaction.user, panel):
        await interaction.response.send_message(
            embed=_white_embed("Apenas um cargo responsavel por este ticket pode atender."),
            ephemeral=True,
        )
        return

    if active_ticket.get("attendant_id"):
        await interaction.response.send_message(
            embed=_white_embed("Este ticket ja esta a ser atendido."),
            ephemeral=True,
        )
        return

    active_ticket["attendant_id"] = interaction.user.id
    bot.save_guild_config()

    opener_id = active_ticket.get("opened_by_id")
    opener = guild.get_member(int(opener_id)) if opener_id else None
    if opener is None and opener_id:
        try:
            opener = await bot.fetch_user(int(opener_id))
        except discord.HTTPException:
            opener = None

    new_embed = _build_attending_stage_embed(guild, opener, interaction.user)
    new_view = TicketModerationView(bot, ticket_channel_id)
    await interaction.response.edit_message(embed=new_embed, view=new_view)


class TicketModerationView(discord.ui.View):
    """Second-stage view: Moderacao + Fechar Ticket, shown once someone attends.

    NOTE: like ``TicketAttendView``, these buttons have no ``.callback``
    assigned on purpose - all handling lives centrally in
    ``TicketPanelListener.on_interaction`` to avoid double-acknowledging
    the same interaction.
    """

    def __init__(self, bot, ticket_channel_id: int) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.ticket_channel_id = ticket_channel_id

        mod_button = discord.ui.Button(
            label="Moderacao",
            style=discord.ButtonStyle.secondary,
            custom_id=f"{MOD_BUTTON_CUSTOM_ID_PREFIX}:{ticket_channel_id}",
            row=0,
        )
        self.add_item(mod_button)

        close_button = discord.ui.Button(
            label="Fechar Ticket",
            style=discord.ButtonStyle.danger,
            custom_id=f"{CLOSE_BUTTON_CUSTOM_ID_PREFIX}:{ticket_channel_id}",
            row=0,
        )
        self.add_item(close_button)


class _TicketModerationActionSelect(discord.ui.Select):
    def __init__(self, bot, ticket_channel_id: int) -> None:
        self.bot = bot
        self.ticket_channel_id = ticket_channel_id
        options = [
            discord.SelectOption(label=label, value=value)
            for value, label, _emoji in _MOD_ACTION_OPTIONS
        ]
        super().__init__(
            placeholder="Selecione uma acao...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id=f"{MOD_SELECT_CUSTOM_ID_PREFIX}:{ticket_channel_id}",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        action = self.values[0]
        if action == "add_user":
            await interaction.response.send_message(
                embed=_white_embed("Selecione o utilizador a adicionar:"),
                view=_TicketUserPickerView(self.bot, self.ticket_channel_id, mode="add"),
                ephemeral=True,
            )
        elif action == "remove_user":
            await interaction.response.send_message(
                embed=_white_embed("Selecione o utilizador a remover:"),
                view=_TicketUserPickerView(self.bot, self.ticket_channel_id, mode="remove"),
                ephemeral=True,
            )
        elif action == "rename_ticket":
            await interaction.response.send_modal(_TicketRenameModal(self.bot, self.ticket_channel_id))
        elif action == "transfer_ticket":
            await interaction.response.send_message(
                embed=_white_embed("Selecione o novo atendente:"),
                view=_TicketTransferPickerView(self.bot, self.ticket_channel_id),
                ephemeral=True,
            )


class _TicketModerationActionView(discord.ui.View):
    def __init__(self, bot, ticket_channel_id: int) -> None:
        super().__init__(timeout=180)
        self.add_item(_TicketModerationActionSelect(bot, ticket_channel_id))


class _TicketUserPickerView(discord.ui.View):
    def __init__(self, bot, ticket_channel_id: int, *, mode: str) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.ticket_channel_id = ticket_channel_id
        self.mode = mode
        select = discord.ui.UserSelect(
            placeholder="Selecione um utilizador...",
            min_values=1,
            max_values=1,
        )
        select.callback = self._callback
        self.add_item(select)

    async def _callback(self, interaction: discord.Interaction) -> None:
        select: discord.ui.UserSelect = self.children[0]
        target = select.values[0]
        channel = interaction.guild.get_channel(self.ticket_channel_id)
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                embed=_white_embed("Canal do ticket nao encontrado."),
                ephemeral=True,
            )
            return

        try:
            if self.mode == "add":
                await channel.set_permissions(
                    target,
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    reason=f"Adicionado por {interaction.user}",
                )
                await interaction.response.send_message(
                    embed=_white_embed(f"{target.mention} foi adicionado ao ticket."),
                    ephemeral=True,
                )
                await channel.send(
                    embed=_white_embed(f"{target.mention} foi adicionado ao ticket por {interaction.user.mention}.")
                )
            else:
                await channel.set_permissions(target, overwrite=None, reason=f"Removido por {interaction.user}")
                await interaction.response.send_message(
                    embed=_white_embed(f"{target.mention} foi removido do ticket."),
                    ephemeral=True,
                )
                await channel.send(
                    embed=_white_embed(f"{target.mention} foi removido do ticket por {interaction.user.mention}.")
                )
        except discord.HTTPException as exc:
            await interaction.response.send_message(
                embed=_white_embed(f"Nao foi possivel concluir a acao: {exc}"),
                ephemeral=True,
            )


class _TicketRenameModal(discord.ui.Modal):
    def __init__(self, bot, ticket_channel_id: int) -> None:
        super().__init__(title="Renomear Ticket")
        self.bot = bot
        self.ticket_channel_id = ticket_channel_id
        self.new_name = discord.ui.TextInput(
            label="Novo nome do canal",
            placeholder="Ex: suporte-joao",
            max_length=90,
            required=True,
        )
        self.add_item(self.new_name)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        channel = interaction.guild.get_channel(self.ticket_channel_id)
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                embed=_white_embed("Canal do ticket nao encontrado."),
                ephemeral=True,
            )
            return

        raw = str(self.new_name.value).strip()
        clean = re.sub(r"[^a-zA-Z0-9-]+", "-", raw.lower()).strip("-")
        clean = re.sub(r"-{2,}", "-", clean)[:90] or channel.name

        try:
            await channel.edit(name=clean, reason=f"Renomeado por {interaction.user}")
        except discord.HTTPException as exc:
            await interaction.response.send_message(
                embed=_white_embed(f"Nao foi possivel renomear: {exc}"),
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            embed=_white_embed(f"Ticket renomeado para `{clean}`."),
            ephemeral=True,
        )


class _TicketTransferPickerView(discord.ui.View):
    def __init__(self, bot, ticket_channel_id: int) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.ticket_channel_id = ticket_channel_id
        select = discord.ui.UserSelect(
            placeholder="Selecione o novo atendente...",
            min_values=1,
            max_values=1,
        )
        select.callback = self._callback
        self.add_item(select)

    async def _callback(self, interaction: discord.Interaction) -> None:
        select: discord.ui.UserSelect = self.children[0]
        new_attendant = select.values[0]
        guild = interaction.guild
        section = _get_section(self.bot, guild.id)
        active_ticket = _get_active_ticket(section, self.ticket_channel_id)
        panel_channel_id = active_ticket.get("panel_channel_id")
        panel = _get_panel(section, int(panel_channel_id)) if panel_channel_id else None

        if panel is not None and not _is_ticket_staff(guild, new_attendant, panel):
            await interaction.response.send_message(
                embed=_white_embed("O novo atendente precisa de ter um dos cargos responsaveis por este ticket."),
                ephemeral=True,
            )
            return

        active_ticket["attendant_id"] = new_attendant.id
        self.bot.save_guild_config()

        channel = guild.get_channel(self.ticket_channel_id)
        if isinstance(channel, discord.TextChannel):
            await channel.send(
                embed=_white_embed(f"Ticket transferido para {new_attendant.mention} por {interaction.user.mention}.")
            )

        await interaction.response.send_message(
            embed=_white_embed(f"Ticket transferido para {new_attendant.mention}."),
            ephemeral=True,
        )


# --- Fechamento de ticket + integracao com o modulo de avaliacao ---------

def _rating_section(bot, guild_id: int) -> dict:
    config = bot.get_guild_config(guild_id)
    section = config.setdefault(SECTION, {})
    rating = section.setdefault("rating", {})
    rating.setdefault("enabled", False)
    rating.setdefault("ticket_channel_id", None)
    rating.setdefault("logs_channel_id", None)
    rating.setdefault("ranking_channel_id", None)
    rating.setdefault("attendant_role_ids", [])
    rating.setdefault("ranking", {})
    rating.setdefault("ratings", [])
    rating.setdefault("attendant_stats", {})
    rating.setdefault("pending_ratings", {})
    return rating


def _rating_applies_to_panel(rating: dict, panel_channel_id: int | None) -> bool:
    if not rating.get("enabled"):
        return False
    if panel_channel_id is None:
        return False
    configured_id = rating.get("ticket_channel_id")
    if configured_id is None:
        return False
    return int(configured_id) == int(panel_channel_id)


def _generate_protocol(ticket_channel_id: int) -> str:
    """Gera um numero de protocolo a partir do ID do canal do ticket + timestamp.

    Mantem-se apenas digitos para o protocolo ficar com o mesmo aspecto
    visto nos prints (ex: 145048785592).
    """
    timestamp_part = int(discord.utils.utcnow().timestamp())
    raw = f"{ticket_channel_id}{timestamp_part}"
    digits = re.sub(r"\D", "", raw)
    return digits[-12:].rjust(12, "0")


def _register_pending_rating(
    bot,
    guild_id: int,
    ticket_channel_id: int,
    *,
    attendant_id: int | None,
    protocol: str,
) -> None:
    """Guarda os dados da avaliacao pendente, indexados pelo canal do ticket.

    O custom_id dos botoes de estrela so leva guild_id/ticket_channel_id/stars
    (para nunca ultrapassar o limite de 100 caracteres do Discord). Os
    restantes dados (atendente, protocolo) ficam aqui e sao consultados
    quando a pessoa clica numa estrela.
    """
    rating = _rating_section(bot, guild_id)
    pending = rating.setdefault("pending_ratings", {})
    pending[str(ticket_channel_id)] = {
        "attendant_id": attendant_id,
        "protocol": protocol,
    }


def _pop_pending_rating(bot, guild_id: int, ticket_channel_id: int) -> dict | None:
    rating = _rating_section(bot, guild_id)
    pending = rating.setdefault("pending_ratings", {})
    return pending.pop(str(ticket_channel_id), None)


class _RatingStarButton(discord.ui.Button):
    """No ``callback`` assigned on purpose - handled centrally in
    ``TicketPanelListener.on_interaction`` (this interaction arrives via DM,
    where ``interaction.guild`` is ``None``, so it must be routed before the
    guild-only branches)."""

    def __init__(self, stars: int, guild_id: int, ticket_channel_id: int) -> None:
        super().__init__(
            label=f"{stars}",
            emoji="\u2b50",
            style=discord.ButtonStyle.secondary,
            custom_id=f"{RATING_CUSTOM_ID_PREFIX}:{guild_id}:{ticket_channel_id}:{stars}",
        )
        self.stars = stars


class TicketRatingView(discord.ui.View):
    """Sent via DM to whoever opened the ticket, once it's closed (if rating is enabled)."""

    def __init__(self, guild_id: int, ticket_channel_id: int) -> None:
        super().__init__(timeout=None)
        for stars in range(1, 6):
            self.add_item(_RatingStarButton(stars, guild_id, ticket_channel_id))


def _build_rating_dm_embed(
    closed_by: discord.Member | discord.User,
    protocol: str,
) -> discord.Embed:
    """Replica o embed do print: 'Ticket Fechado' com campos Fechado por / Protocolo."""
    embed = discord.Embed(
        title="Ticket Fechado",
        description=(
            "Seu ticket foi fechado com sucesso, avalie nosso atendimento "
            "clicando nas estrelas abaixo."
        ),
        color=WHITE_EMBED_COLOR,
    )
    embed.add_field(name="Fechado por:", value=closed_by.mention, inline=True)
    embed.add_field(name="Protocolo:", value=f"`{protocol}`", inline=True)
    embed.set_footer(text="Caso necessario, nao hesite em abrir ticket novamente!")
    embed.timestamp = discord.utils.utcnow()
    return embed


def _build_rating_log_embed(
    guild: discord.Guild,
    attendant: discord.Member | discord.User | None,
    rated_by: discord.Member | discord.User,
    stars: int,
    average: float,
    rating_count: int,
    protocol: str,
) -> discord.Embed:
    """Replica o embed do print: log de 'Nova Avaliacao de Ticket'."""
    attendant_label = attendant.mention if attendant else "`N/A`"
    attendant_id_label = f"({attendant.id})" if attendant else ""
    rated_by_id_label = f"({rated_by.id})"
    stars_display = "\u2b50" * stars

    embed = discord.Embed(title="Nova Avaliacao de Ticket", color=WHITE_EMBED_COLOR)
    embed.add_field(
        name="Avaliado:",
        value=f"{attendant_label}\n{attendant_id_label}".strip(),
        inline=True,
    )
    embed.add_field(
        name="Avaliacao:",
        value=f"{stars}/5\n{stars_display}",
        inline=True,
    )
    embed.add_field(
        name="Quem avaliou:",
        value=f"{rated_by.mention}\n{rated_by_id_label}",
        inline=False,
    )
    embed.add_field(
        name="Media Geral:",
        value=f"{average:.1f}/5 \u2b50\n{rating_count} avaliacao(oes)",
        inline=False,
    )
    embed.set_footer(text=f"Protocolo: {protocol}")
    embed.timestamp = discord.utils.utcnow()
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    return embed


async def _handle_rating_submission(interaction: discord.Interaction) -> None:
    bot = interaction.client
    parts = str(interaction.data.get("custom_id") or "").split(":")
    # ["ticket_rating", guild_id, ticket_channel_id, stars]
    if len(parts) != 4:
        await interaction.response.send_message(
            embed=_white_embed("Avaliacao invalida."),
            ephemeral=True,
        )
        return

    _, guild_id_raw, ticket_channel_id_raw, stars_raw = parts
    guild_id = int(guild_id_raw)
    ticket_channel_id = int(ticket_channel_id_raw)
    stars = int(stars_raw)

    guild = bot.get_guild(guild_id)
    if guild is None:
        await interaction.response.edit_message(
            content=None,
            embed=_white_embed("Este servidor ja nao esta disponivel."),
            view=None,
        )
        return

    pending = _pop_pending_rating(bot, guild_id, ticket_channel_id)
    if pending is None:
        await interaction.response.edit_message(
            content=None,
            embed=_white_embed("Esta avaliacao ja foi respondida ou expirou."),
            view=None,
        )
        return

    attendant_id = pending.get("attendant_id")
    protocol = str(pending.get("protocol") or "")

    rating = _rating_section(bot, guild_id)
    ratings_list = rating.setdefault("ratings", [])
    ratings_list.append(
        {
            "ticket_channel_id": ticket_channel_id,
            "attendant_id": attendant_id,
            "rated_by_id": interaction.user.id,
            "stars": stars,
            "protocol": protocol,
            "timestamp": discord.utils.utcnow().isoformat(),
        }
    )

    average = float(stars)
    rating_count = 1
    if attendant_id:
        ranking = rating.setdefault("ranking", {})
        key = str(attendant_id)
        ranking[key] = int(ranking.get(key, 0)) + stars

        stats = rating.setdefault("attendant_stats", {})
        attendant_stats = stats.setdefault(key, {"total_stars": 0, "rating_count": 0})
        attendant_stats["total_stars"] = int(attendant_stats.get("total_stars", 0)) + stars
        attendant_stats["rating_count"] = int(attendant_stats.get("rating_count", 0)) + 1
        rating_count = attendant_stats["rating_count"]
        average = attendant_stats["total_stars"] / rating_count if rating_count else float(stars)

    bot.save_guild_config()

    stars_text = "\u2b50" * stars
    await interaction.response.edit_message(
        content=None,
        embed=_white_embed(f"Obrigado pela tua avaliacao: {stars_text}"),
        view=None,
    )

    logs_channel_id = rating.get("logs_channel_id")
    logs_channel = guild.get_channel(int(logs_channel_id)) if logs_channel_id else None
    if isinstance(logs_channel, (discord.TextChannel, discord.Thread)):
        attendant_member = guild.get_member(attendant_id) if attendant_id else None
        if attendant_member is None and attendant_id:
            try:
                attendant_member = await bot.fetch_user(attendant_id)
            except discord.HTTPException:
                attendant_member = None

        log_embed = _build_rating_log_embed(
            guild,
            attendant_member,
            interaction.user,
            stars,
            average,
            rating_count,
            protocol,
        )
        try:
            await logs_channel.send(embed=log_embed)
        except discord.HTTPException:
            pass


async def _close_ticket_flow(interaction: discord.Interaction, bot, ticket_channel_id: int) -> None:
    guild = interaction.guild
    channel = guild.get_channel(ticket_channel_id)
    if not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message(
            embed=_white_embed("Canal do ticket nao encontrado."),
            ephemeral=True,
        )
        return

    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)

    section = _get_section(bot, guild.id)
    active_ticket = _get_active_ticket(section, ticket_channel_id)
    opener_id = active_ticket.get("opened_by_id")
    attendant_id = active_ticket.get("attendant_id")
    panel_channel_id = active_ticket.get("panel_channel_id")

    rating = _rating_section(bot, guild.id)
    should_rate = _rating_applies_to_panel(rating, panel_channel_id)
    protocol = _generate_protocol(ticket_channel_id)

    if should_rate and opener_id:
        opener_user = guild.get_member(int(opener_id))
        if opener_user is None:
            try:
                opener_user = await bot.fetch_user(int(opener_id))
            except discord.HTTPException:
                opener_user = None

        if opener_user is not None:
            rate_embed = _build_rating_dm_embed(interaction.user, protocol)
            _register_pending_rating(
                bot,
                guild.id,
                ticket_channel_id,
                attendant_id=attendant_id,
                protocol=protocol,
            )
            try:
                await opener_user.send(
                    embed=rate_embed,
                    view=TicketRatingView(guild.id, ticket_channel_id),
                )
            except discord.HTTPException:
                try:
                    await channel.send(
                        embed=_white_embed(
                            f"Nao foi possivel enviar a avaliacao: {opener_user.mention} esta com as DMs fechadas."
                        )
                    )
                except discord.HTTPException:
                    pass

    section.get("active_tickets", {}).pop(str(ticket_channel_id), None)
    bot.save_guild_config()

    try:
        await channel.delete(reason=f"Ticket fechado por {interaction.user}")
    except discord.HTTPException as exc:
        await interaction.followup.send(
            embed=_white_embed(f"Nao foi possivel fechar o ticket: {exc}"),
            ephemeral=True,
        )
        return

    try:
        await interaction.followup.send(embed=_white_embed("Ticket fechado."), ephemeral=True)
    except discord.HTTPException:
        pass


def _status(value: bool) -> str:
    return "Sim" if value else "Nao"


def _channel_text(guild: discord.Guild, channel_id: int | None, fallback: str = "N/A") -> str:
    channel = guild.get_channel(int(channel_id)) if channel_id else None
    return channel.mention if channel else f"`{fallback}`"


def _roles_text(guild: discord.Guild, role_ids: list[int]) -> str:
    mentions = []
    for role_id in role_ids:
        role = guild.get_role(int(role_id))
        if role is not None:
            mentions.append(role.mention)
    return ", ".join(mentions) if mentions else "`N/A`"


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
                    description="Clique para gerenciar este ticket",
                )
            )
    return options


def _build_select_embed(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    options = _ticket_options(guild, config)
    lines = [f"- <#{option.value}>" for option in options]

    embed = discord.Embed(
        title=TITLE,
        description="Selecione abaixo o canal do ticket que deseja gerenciar.",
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


def _build_manage_embed(guild: discord.Guild, bot, channel_id: int) -> discord.Embed:
    section = _get_section(bot, guild.id)
    panel = _get_panel(section, channel_id)
    channel = guild.get_channel(channel_id)
    category = guild.get_channel(panel.get("category_id")) if panel.get("category_id") else None

    embed = discord.Embed(title="Gerenciando um ticket!", color=0x9B59B6)
    embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.add_field(
        name="Informacoes",
        value=(
            f"Canal Painel: {channel.mention if channel else '`N/A`'}\n"
            f"Canal Logs: {_channel_text(guild, panel.get('log_channel_id'))}\n"
            f"Categoria: {category.mention if category else '`N/A`'}\n"
            f"Cargos Responsaveis: {_roles_text(guild, panel.get('responsible_role_ids') or [])}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Personalizar",
        value=(
            f"Usar Topico: `{_status(bool(panel.get('use_threads')))}`\n"
            f"Usar botao: `{_status(bool(panel.get('use_button')))}`\n"
            f"Menus de Selecao: `{_status(bool(panel.get('use_select_menu')))}`\n"
            f"Horarios do ticket: `{panel.get('schedule') or 'N/A'}`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Observacoes",
        value=(
            "Voce pode usar topicos ou canal de texto para o ticket, "
            "tambem pode usar um botao ou menu de selecao!"
        ),
        inline=False,
    )
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    embed.timestamp = discord.utils.utcnow()
    return embed


def _build_category_select_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        description="Selecione a categoria onde os tickets serao criados.",
        color=WHITE_EMBED_COLOR,
    )
    return embed


def _build_roles_select_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        description="Selecione ate 5 cargos que poderao administrar os tickets.",
        color=WHITE_EMBED_COLOR,
    )
    return embed


def _build_button_preview_embed(guild: discord.Guild, bot, panel: dict) -> discord.Embed:
    embed = discord.Embed(
        title=str(panel.get("embed_title") or "Titulo do Ticket"),
        description=(
            f"{panel.get('embed_description') or 'Uma descricao boladona sobre o ticket..'}\n"
            "O botao a baixo simula o botao que ficara no seu ticket apos configurado!\n\n"
            "**OBS:** Apos configurar, clique em salvar botao!"
        ),
        color=panel.get("embed_color") or 0x5865F2,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    return embed


def _build_panel_preview_embed(guild: discord.Guild, bot) -> discord.Embed:
    embed = discord.Embed(
        title="Leia atentamente!",
        description=(
            "**Embed Painel**\n"
            "sera a mensagem que ira para o canal onde os usuarios irao "
            "interagir para abrir um ticket!\n\n"
            "**Embed Interna**\n"
            "Sera a mensagem enviada dentro do ticket do usuario apos aberto!\n\n"
            "**OBS:** Voce precisa configurar os dois antes de enviar o painel."
        ),
        color=0x2B2D31,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    return embed


def _build_button_preview_button(panel: dict) -> discord.ui.Button:
    style_value = panel.get("button_style")
    try:
        style = discord.ButtonStyle(style_value)
    except ValueError:
        style = discord.ButtonStyle.success
    button = discord.ui.Button(
        label=str(panel.get("button_label") or "Abrir Ticket"),
        style=style,
        emoji=_safe_emoji(panel.get("button_emoji")),
        disabled=True,
    )
    return button


def _valid_select_options(panel: dict) -> list[dict]:
    options = panel.get("select_options") or []
    return [option for option in options if isinstance(option, dict)][:5]


def _extract_discord_emoji(value: str | None) -> str | None:
    """Extract a valid Discord emoji (custom or unicode) from free text.

    Returns the emoji string (custom format ``<a:name:id>`` or a unicode
    emoji), or ``None`` if nothing valid was found. This is intentionally
    conservative: anything that is not recognisably an emoji is dropped so
    we never send garbage to Discord's API (which raises
    ``Invalid Form Body ... Invalid emoji``).
    """
    raw = str(value or "").strip()
    if not raw:
        return None

    # Custom server emoji: <:name:id> or animated <a:name:id>
    custom_match = _CUSTOM_EMOJI_RE.search(raw)
    if custom_match:
        return custom_match.group(0)

    # Unicode emoji (covers most common ranges, including ZWJ sequences
    # combined with variation selectors like skin tones / flags).
    unicode_match = _UNICODE_EMOJI_RE.search(raw)
    if unicode_match:
        return unicode_match.group(0)

    return None


def _safe_emoji(value: str | None) -> discord.PartialEmoji | str | None:
    """Convert stored emoji text into something safe to pass to discord.py.

    discord.py validates ``PartialEmoji``/string emojis when building
    components. Passing arbitrary text (e.g. ``:ticket:`` without an id, or
    plain non-emoji text) causes Discord to reject the whole interaction
    with ``Invalid emoji``. This helper normalises and validates the value,
    returning ``None`` when it can't be confidently resolved.
    """
    extracted = _extract_discord_emoji(value)
    if not extracted:
        return None

    if extracted.startswith("<"):
        try:
            return discord.PartialEmoji.from_str(extracted)
        except Exception:
            return None

    return extracted


def _select_option_kwargs(option: dict, index: int, *, default_value_prefix: str) -> dict:
    kwargs = {
        "label": str(option.get("label") or f"Opcao {index}")[:100],
        "value": str(option.get("value") or f"{default_value_prefix}_{index}")[:100],
    }
    description = str(option.get("description") or "").strip()
    emoji = _safe_emoji(option.get("emoji"))
    if description:
        kwargs["description"] = description[:100]
    if emoji:
        kwargs["emoji"] = emoji
    return kwargs


def _raw_component_emoji(value: str | None) -> dict | None:
    extracted = _extract_discord_emoji(value)
    if not extracted:
        return None
    custom_match = _CUSTOM_EMOJI_RE.fullmatch(extracted)
    if custom_match:
        partial = discord.PartialEmoji.from_str(extracted)
        payload = {"name": partial.name, "id": str(partial.id)}
        if partial.animated:
            payload["animated"] = True
        return payload
    return {"name": extracted}


def _button_style_id(style_value: int | None) -> int:
    try:
        style = discord.ButtonStyle(style_value)
    except (TypeError, ValueError):
        style = discord.ButtonStyle.success
    return {
        discord.ButtonStyle.primary: 1,
        discord.ButtonStyle.secondary: 2,
        discord.ButtonStyle.success: 3,
        discord.ButtonStyle.danger: 4,
    }.get(style, 3)


def _build_raw_select_row(panel: dict, channel_id: int, *, disabled: bool) -> dict | None:
    options = []
    for index, option in enumerate(_valid_select_options(panel), start=1):
        option_payload = {
            "label": str(option.get("label") or f"Opcao {index}")[:100],
            "value": str(option.get("value") or f"ticket_option_{index}")[:100],
        }
        description = str(option.get("description") or "").strip()
        if description:
            option_payload["description"] = description[:100]
        emoji = _raw_component_emoji(option.get("emoji"))
        if emoji:
            option_payload["emoji"] = emoji
        options.append(option_payload)

    if not options:
        if not disabled:
            return None
        options = [
            {
                "label": "Configure opcoes no menu",
                "value": "_empty",
                "description": "Use Menus de Selecao antes de enviar.",
            }
        ]

    return {
        "type": 1,
        "components": [
            {
                "type": 3,
                "custom_id": f"ticket_select:{channel_id}",
                "placeholder": "Selecione uma opcao...",
                "min_values": 1,
                "max_values": 1,
                "options": options[:25],
                "disabled": disabled,
            }
        ],
    }


def _build_raw_button_row(panel: dict, channel_id: int, *, disabled: bool) -> dict:
    button_payload = {
        "type": 2,
        "style": _button_style_id(panel.get("button_style")),
        "label": str(panel.get("button_label") or "Abrir Ticket")[:80],
        "custom_id": f"ticket_open:{channel_id}",
        "disabled": disabled,
    }
    emoji = _raw_component_emoji(panel.get("button_emoji"))
    if emoji:
        button_payload["emoji"] = emoji
    return {"type": 1, "components": [button_payload]}


def _selection_block_exists(cfg: dict) -> bool:
    return any(block.get("type") == "selection" for block in cfg.get("blocks", []))


def _build_v2_top_components(
    cfg: dict,
    panel: dict,
    channel_id: int,
    *,
    kind: str,
    disabled_actions: bool,
    include_action_fallback: bool,
) -> list:
    color = cfg.get("color")
    top_components: list = []
    inner: list = []

    def flush_container() -> None:
        if not inner:
            return
        container = {"type": 17, "components": list(inner)}
        if color is not None:
            container["accent_color"] = int(color)
        top_components.append(container)
        inner.clear()

    for block in cfg.get("blocks", []):
        btype = block.get("type")
        if btype == "gallery":
            images = [str(url).strip() for url in block.get("images", []) if str(url).strip()]
            if images:
                inner.append({"type": 12, "items": [{"media": {"url": url}} for url in images[:10]]})
        elif btype == "section":
            image_url = str(block.get("image_url") or "").strip()
            text = str(block.get("text") or "").strip()
            if image_url:
                inner.append({"type": 12, "items": [{"media": {"url": image_url}}]})
            if text:
                inner.append({"type": 10, "content": text})
        elif btype == "separator":
            inner.append(
                {
                    "type": 14,
                    "divider": bool(block.get("has_line")),
                    "spacing": int(block.get("spacing") or 1),
                }
            )
        elif btype == "selection" and kind == "panel":
            select_row = _build_raw_select_row(panel, channel_id, disabled=disabled_actions)
            if select_row:
                placeholder = str(block.get("placeholder") or "").strip()
                if placeholder:
                    select_row["components"][0]["placeholder"] = placeholder[:150]
                inner.append(select_row)

    flush_container()

    if not top_components:
        container = {
            "type": 17,
            "components": [
                {"type": 10, "content": "## Preview da Mensagem V2"},
                {"type": 14, "divider": False, "spacing": 1},
                {"type": 10, "content": _V2_EMPTY_PREVIEW_DESC},
            ],
        }
        if color is not None:
            container["accent_color"] = int(color)
        top_components.append(container)

    if kind == "panel" and include_action_fallback and not _selection_block_exists(cfg):
        button_row = _build_raw_button_row(panel, channel_id, disabled=disabled_actions)
        if top_components and top_components[-1].get("type") == 17:
            top_components[-1].setdefault("components", []).append(button_row)
        else:
            container = {"type": 17, "components": [button_row]}
            if color is not None:
                container["accent_color"] = int(color)
            top_components.append(container)

    return top_components


def _v2_builder_payload(panel: dict, cfg: dict, builder_view: discord.ui.View, channel_id: int, kind: str) -> dict:
    top_components = _build_v2_top_components(
        cfg,
        panel,
        channel_id,
        kind=kind,
        disabled_actions=True,
        include_action_fallback=kind == "panel",
    )
    top_components.append({"type": 14, "divider": True, "spacing": 1})
    top_components.extend(builder_view.to_components())
    return {
        "components": top_components,
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


def _v2_public_panel_payload(panel: dict, channel_id: int) -> dict:
    cfg = _ensure_embed_config(panel, "panel")
    top_components = _build_v2_top_components(
        cfg,
        panel,
        channel_id,
        kind="panel",
        disabled_actions=False,
        include_action_fallback=True,
    )
    return {
        "components": top_components,
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


async def _http_post_followup(interaction: discord.Interaction, payload: dict) -> dict | None:
    route = Route(
        "POST",
        "/webhooks/{application_id}/{token}",
        application_id=interaction.application_id,
        token=interaction.token,
    )
    try:
        return await interaction.client.http.request(route, json=payload)
    except discord.HTTPException:
        return None


async def _http_patch_followup(interaction: discord.Interaction, message_id: int, payload: dict) -> None:
    route = Route(
        "PATCH",
        "/webhooks/{application_id}/{token}/messages/{message_id}",
        application_id=interaction.application_id,
        token=interaction.token,
        message_id=message_id,
    )
    try:
        await interaction.client.http.request(route, json=payload)
    except discord.HTTPException:
        pass


async def _http_send_channel_message(channel: discord.abc.Messageable, payload: dict) -> dict:
    route = Route("POST", "/channels/{channel_id}/messages", channel_id=channel.id)
    return await channel._state.http.request(route, json=payload)


def _build_select_menu_preview_embed(guild: discord.Guild, bot, panel: dict) -> discord.Embed:
    options = _valid_select_options(panel)
    if options:
        options_text = "\n".join(
            f"`{index}.` {option.get('emoji') or ''} **{option.get('label') or 'Sem titulo'}**"
            + (f" - {option.get('description')}" if option.get("description") else "")
            for index, option in enumerate(options, start=1)
        )
        obs = f"**Opcoes adicionadas:** `{len(options)}/5`\n{options_text}"
    else:
        obs = "**OBS:** Voce precisa adicionar opcoes ao menu de selecao!"

    embed = discord.Embed(
        title=str(panel.get("embed_title") or "Titulo do Ticket"),
        description=(
            f"{panel.get('embed_description') or 'Uma descricao boladona sobre o ticket..'}\n"
            "O menu de selecao a baixo simula o que ficara no seu ticket apos configurado!\n\n"
            f"{obs}"
        ),
        color=panel.get("embed_color") or 0x5865F2,
    )
    thumb_url = guild.icon.url if guild.icon else bot.user.display_avatar.url
    embed.set_thumbnail(url=thumb_url)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    return embed


def _build_select_preview_dropdown(panel: dict) -> discord.ui.Select:
    options = _valid_select_options(panel)
    if not options:
        select_options = [
            discord.SelectOption(
                label="Adicione opcoes ao menu",
                value="_empty",
                description="Use o botao Adicionar Opcoes.",
            )
        ]
    else:
        select_options = []
        for index, option in enumerate(options, start=1):
            select_options.append(
                discord.SelectOption(**_select_option_kwargs(option, index, default_value_prefix="option"))
            )

    return discord.ui.Select(
        placeholder="Selecione uma opcao...",
        min_values=1,
        max_values=1,
        options=select_options,
        disabled=True,
        row=0,
    )


def _build_panel_select_dropdown(panel: dict, channel_id: int) -> discord.ui.Select:
    select_options = []
    for index, option in enumerate(_valid_select_options(panel), start=1):
        select_options.append(
            discord.SelectOption(**_select_option_kwargs(option, index, default_value_prefix="ticket_option"))
        )

    return discord.ui.Select(
        custom_id=f"ticket_select:{channel_id}",
        placeholder="Selecione uma opcao...",
        min_values=1,
        max_values=1,
        options=select_options,
    )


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
        self.add_item(TicketChannelSelect(options))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message(
            embed=_white_embed("Voce nao tem permissao."),
            ephemeral=True,
        )
        return False


class TicketChannelSelect(discord.ui.Select):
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
            await interaction.response.send_message(
                embed=_white_embed("Disponivel apenas em servidores."),
                ephemeral=True,
            )
            return
        if self.values[0] == "_none":
            await interaction.response.send_message(
                embed=_white_embed("Nenhum ticket cadastrado ainda."),
                ephemeral=True,
            )
            return

        channel_id = int(self.values[0])
        section = _get_section(self.view.bot, interaction.guild.id)
        _get_panel(section, channel_id)
        self.view.bot.save_guild_config()
        await interaction.response.edit_message(
            embed=_build_manage_embed(interaction.guild, self.view.bot, channel_id),
            view=ManageTicketView(self.view.bot, self.view.owner_id, self.view.module_slug, channel_id),
        )


class ManageTicketView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, channel_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.channel_id = channel_id
        self._build_buttons()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message(
            embed=_white_embed("Voce nao tem permissao."),
            ephemeral=True,
        )
        return False

    def _build_buttons(self) -> None:
        buttons = [
            ("Voltar", discord.ButtonStyle.primary, self._back, 0),
            ("Setar Categoria", discord.ButtonStyle.secondary, self._set_category, 0),
            ("Cargos Responsaveis", discord.ButtonStyle.secondary, self._set_roles, 0),
            ("Usar Topico/Canal", discord.ButtonStyle.secondary, self._toggle_threads, 0),
            ("Editar Botao", discord.ButtonStyle.secondary, self._edit_button, 1),
            ("Menus de Selecao", discord.ButtonStyle.secondary, self._toggle_select_menu, 1),
            ("Horarios", discord.ButtonStyle.secondary, self._set_schedule, 1),
            ("Definir Logs", discord.ButtonStyle.secondary, self._set_logs, 2),
            ("Editar Embed", discord.ButtonStyle.secondary, self._edit_embed, 2),
            ("Deletar Ticket", discord.ButtonStyle.danger, self._delete_ticket, 2),
        ]
        for label, style, callback, row in buttons:
            button = discord.ui.Button(label=label, style=style, row=row)
            button.callback = callback
            self.add_item(button)

    async def _refresh_message(self, message: discord.Message, guild: discord.Guild) -> None:
        await message.edit(
            embed=_build_manage_embed(guild, self.bot, self.channel_id),
            view=ManageTicketView(self.bot, self.owner_id, self.module_slug, self.channel_id),
        )

    async def _back(self, interaction: discord.Interaction) -> None:
        config = self.bot.get_guild_config(interaction.guild.id)
        await interaction.response.edit_message(
            embed=_build_select_embed(interaction.guild, self.bot, config),
            view=ConfigView(self.bot, self.owner_id, self.module_slug, interaction.guild, config),
        )

    async def _set_category(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            embed=_build_category_select_embed(interaction.guild),
            view=_CategorySelectView(self, interaction.message),
            ephemeral=True,
        )

    async def _set_roles(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            embed=_build_roles_select_embed(interaction.guild),
            view=_RolesSelectView(self, interaction.message),
            ephemeral=True,
        )

    async def _set_logs(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            embed=_white_embed("Selecione o canal de logs."),
            view=_LogSelectView(self, interaction.message),
            ephemeral=True,
        )

    async def _toggle_threads(self, interaction: discord.Interaction) -> None:
        await self._toggle(interaction, "use_threads", "Modo topico/canal atualizado.")

    async def _toggle_button(self, interaction: discord.Interaction) -> None:
        await self._toggle(interaction, "use_button", "Botao do ticket atualizado.")

    async def _toggle_select_menu(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.bot, interaction.guild.id)
        panel = _get_panel(section, self.channel_id)
        await interaction.response.send_message(
            embed=_build_select_menu_preview_embed(interaction.guild, self.bot, panel),
            view=_SelectMenuPreviewView(self, interaction.message, panel),
            ephemeral=True,
        )

    async def _toggle(self, interaction: discord.Interaction, key: str, message: str) -> None:
        section = _get_section(self.bot, interaction.guild.id)
        panel = _get_panel(section, self.channel_id)
        panel[key] = not bool(panel.get(key))
        self.bot.save_guild_config()
        await interaction.response.send_message(embed=_white_embed(message), ephemeral=True)
        await self._refresh_message(interaction.message, interaction.guild)

    async def _set_schedule(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_ScheduleModal(self, interaction.message))

    async def _edit_button(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.bot, interaction.guild.id)
        panel = _get_panel(section, self.channel_id)
        await interaction.response.send_message(
            embed=_build_button_preview_embed(interaction.guild, self.bot, panel),
            view=_ButtonPreviewView(self, interaction.message, panel),
            ephemeral=True,
        )

    async def _edit_embed(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            embed=_build_panel_preview_embed(interaction.guild, self.bot),
            view=_PanelPreviewView(self, interaction.message),
            ephemeral=True,
        )

    async def _delete_ticket(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.bot, interaction.guild.id)
        ids = section.setdefault("registered_channel_ids", [])
        section["registered_channel_ids"] = [cid for cid in ids if int(cid) != self.channel_id]
        section.setdefault("panels", {}).pop(str(self.channel_id), None)
        section["tickets_configured"] = len(section["registered_channel_ids"])
        self.bot.save_guild_config()
        config = self.bot.get_guild_config(interaction.guild.id)
        await interaction.response.edit_message(
            embed=_build_select_embed(interaction.guild, self.bot, config),
            view=ConfigView(self.bot, self.owner_id, self.module_slug, interaction.guild, config),
        )


class _CategorySelectView(discord.ui.View):
    def __init__(self, parent: ManageTicketView, source_message: discord.Message) -> None:
        super().__init__(timeout=120)
        self.parent = parent
        self.source_message = source_message
        select = discord.ui.ChannelSelect(
            placeholder="Selecione uma categoria...",
            channel_types=[discord.ChannelType.category],
            min_values=1,
            max_values=1,
        )
        select.callback = self._callback
        self.add_item(select)

    async def _callback(self, interaction: discord.Interaction) -> None:
        select: discord.ui.ChannelSelect = self.children[0]
        category = select.values[0]
        section = _get_section(self.parent.bot, interaction.guild.id)
        _get_panel(section, self.parent.channel_id)["category_id"] = category.id
        self.parent.bot.save_guild_config()
        await self.parent._refresh_message(self.source_message, interaction.guild)
        await interaction.response.edit_message(
            content=None,
            embed=_white_embed(f"Categoria definida como {category.name}."),
            view=None,
        )


class _RolesSelectView(discord.ui.View):
    def __init__(self, parent: ManageTicketView, source_message: discord.Message) -> None:
        super().__init__(timeout=120)
        self.parent = parent
        self.source_message = source_message
        select = discord.ui.RoleSelect(
            placeholder="Selecione os cargos responsaveis...",
            min_values=1,
            max_values=5,
        )
        select.callback = self._callback
        self.add_item(select)

    async def _callback(self, interaction: discord.Interaction) -> None:
        select: discord.ui.RoleSelect = self.children[0]
        section = _get_section(self.parent.bot, interaction.guild.id)
        _get_panel(section, self.parent.channel_id)["responsible_role_ids"] = [
            role.id for role in select.values
        ]
        self.parent.bot.save_guild_config()
        await self.parent._refresh_message(self.source_message, interaction.guild)
        await interaction.response.edit_message(
            content=None,
            embed=_white_embed("Cargos responsaveis atualizados."),
            view=None,
        )


class _LogSelectView(discord.ui.View):
    def __init__(self, parent: ManageTicketView, source_message: discord.Message) -> None:
        super().__init__(timeout=120)
        self.parent = parent
        self.source_message = source_message
        select = discord.ui.ChannelSelect(
            placeholder="Selecione o canal de logs...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
        )
        select.callback = self._callback
        self.add_item(select)

    async def _callback(self, interaction: discord.Interaction) -> None:
        select: discord.ui.ChannelSelect = self.children[0]
        channel = select.values[0]
        section = _get_section(self.parent.bot, interaction.guild.id)
        _get_panel(section, self.parent.channel_id)["log_channel_id"] = channel.id
        self.parent.bot.save_guild_config()
        await self.parent._refresh_message(self.source_message, interaction.guild)
        await interaction.response.edit_message(
            content=None,
            embed=_white_embed(f"Canal de logs definido como {channel.mention}."),
            view=None,
        )


class _ButtonPreviewView(discord.ui.View):
    def __init__(self, parent: ManageTicketView, source_message: discord.Message, panel: dict) -> None:
        super().__init__(timeout=180)
        self.parent = parent
        self.source_message = source_message

        back_button = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.primary, row=1)
        back_button.callback = self._back
        edit_desc_button = discord.ui.Button(label="Editar Descricao", style=discord.ButtonStyle.secondary, row=1)
        edit_desc_button.callback = self._edit_description
        edit_emoji_button = discord.ui.Button(label="Editar Emoji", style=discord.ButtonStyle.secondary, row=1)
        edit_emoji_button.callback = self._edit_emoji
        edit_color_button = discord.ui.Button(label="Editar Cor", style=discord.ButtonStyle.secondary, row=1)
        edit_color_button.callback = self._edit_color
        save_button = discord.ui.Button(label="Salvar Botao", style=discord.ButtonStyle.success, row=1)
        save_button.callback = self._save

        self.add_item(_build_button_preview_button(panel))
        self.add_item(back_button)
        self.add_item(edit_desc_button)
        self.add_item(edit_emoji_button)
        self.add_item(edit_color_button)
        self.add_item(save_button)

    async def _refresh_preview(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.parent.channel_id)
        await interaction.message.edit(
            embed=_build_button_preview_embed(interaction.guild, self.parent.bot, panel),
            view=_ButtonPreviewView(self.parent, self.source_message, panel),
        )

    async def _back(self, interaction: discord.Interaction) -> None:
        await self.parent._refresh_message(self.source_message, interaction.guild)
        await interaction.response.edit_message(
            content=None,
            embed=_white_embed("Edicao do botao fechada."),
            view=None,
        )

    async def _edit_description(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.parent.channel_id)
        await interaction.response.send_modal(_ButtonDescriptionModal(self, panel))

    async def _edit_emoji(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.parent.channel_id)
        await interaction.response.send_modal(_ButtonEmojiModal(self, panel))

    async def _edit_color(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(view=_ButtonColorSelectView(self))

    async def _save(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.parent.channel_id)
        panel["use_button"] = True
        self.parent.bot.save_guild_config()
        await self.parent._refresh_message(self.source_message, interaction.guild)
        await interaction.response.edit_message(
            content=None,
            embed=_white_embed("Botao salvo com sucesso!"),
            view=None,
        )


class _ButtonColorSelectView(discord.ui.View):
    def __init__(self, preview: _ButtonPreviewView) -> None:
        super().__init__(timeout=180)
        self.preview = preview
        select = discord.ui.Select(
            placeholder="Selecione a cor do botao...",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label=name, value=str(int(style.value)))
                for name, style in _BUTTON_STYLE_CHOICES
            ],
        )
        select.callback = self._callback
        self.add_item(select)
        back_button = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.primary)
        back_button.callback = self._back
        self.add_item(back_button)

    async def _callback(self, interaction: discord.Interaction) -> None:
        select: discord.ui.Select = self.children[0]
        section = _get_section(self.preview.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.preview.parent.channel_id)
        panel["button_style"] = int(select.values[0])
        self.preview.parent.bot.save_guild_config()
        await interaction.response.edit_message(
            embed=_build_button_preview_embed(interaction.guild, self.preview.parent.bot, panel),
            view=_ButtonPreviewView(self.preview.parent, self.preview.source_message, panel),
        )

    async def _back(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.preview.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.preview.parent.channel_id)
        await interaction.response.edit_message(
            embed=_build_button_preview_embed(interaction.guild, self.preview.parent.bot, panel),
            view=_ButtonPreviewView(self.preview.parent, self.preview.source_message, panel),
        )


class _ButtonDescriptionModal(discord.ui.Modal):
    def __init__(self, preview: _ButtonPreviewView, panel: dict) -> None:
        super().__init__(title="Editar descricao do ticket")
        self.preview = preview
        self.title_input = discord.ui.TextInput(
            label="Titulo",
            default=str(panel.get("embed_title") or "Abrir Ticket"),
            max_length=120,
        )
        self.description_input = discord.ui.TextInput(
            label="Descricao",
            style=discord.TextStyle.paragraph,
            default=str(panel.get("embed_description") or ""),
            max_length=1000,
        )
        self.button_label_input = discord.ui.TextInput(
            label="Texto do botao",
            default=str(panel.get("button_label") or "Abrir Ticket"),
            max_length=80,
            required=False,
        )
        self.add_item(self.title_input)
        self.add_item(self.description_input)
        self.add_item(self.button_label_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.preview.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.preview.parent.channel_id)
        panel["embed_title"] = str(self.title_input.value).strip() or "Abrir Ticket"
        panel["embed_description"] = str(self.description_input.value).strip()
        panel["button_label"] = str(self.button_label_input.value).strip() or "Abrir Ticket"
        self.preview.parent.bot.save_guild_config()
        await interaction.response.edit_message(
            embed=_build_button_preview_embed(interaction.guild, self.preview.parent.bot, panel),
            view=_ButtonPreviewView(self.preview.parent, self.preview.source_message, panel),
        )


class _ButtonEmojiModal(discord.ui.Modal):
    def __init__(self, preview: _ButtonPreviewView, panel: dict) -> None:
        super().__init__(title="Editar emoji do botao")
        self.preview = preview
        self.emoji_input = discord.ui.TextInput(
            label="Emoji",
            placeholder="Ex: emoji unicode ou <:nome:id>",
            default=str(panel.get("button_emoji") or ""),
            max_length=80,
            required=False,
        )
        self.add_item(self.emoji_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.preview.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.preview.parent.channel_id)
        raw_emoji = str(self.emoji_input.value).strip()
        resolved = _safe_emoji(raw_emoji)

        if raw_emoji and resolved is None:
            # User typed something we couldn't validate as an emoji.
            # Don't save it and don't try to render a broken embed/button.
            panel["button_emoji"] = None
            self.preview.parent.bot.save_guild_config()
            await interaction.response.edit_message(
                content=None,
                embed=_build_button_preview_embed(interaction.guild, self.preview.parent.bot, panel),
                view=_ButtonPreviewView(self.preview.parent, self.preview.source_message, panel),
            )
            return

        # Store the normalised emoji string (so re-loading it later is stable).
        panel["button_emoji"] = str(resolved) if resolved else None
        self.preview.parent.bot.save_guild_config()
        await interaction.response.edit_message(
            content=None,
            embed=_build_button_preview_embed(interaction.guild, self.preview.parent.bot, panel),
            view=_ButtonPreviewView(self.preview.parent, self.preview.source_message, panel),
        )


class _SelectMenuPreviewView(discord.ui.View):
    def __init__(self, parent: ManageTicketView, source_message: discord.Message, panel: dict) -> None:
        super().__init__(timeout=180)
        self.parent = parent
        self.source_message = source_message

        back_button = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.primary, row=1)
        back_button.callback = self._back
        add_button = discord.ui.Button(label="Adicionar Opcoes", style=discord.ButtonStyle.secondary, row=1)
        add_button.callback = self._add_option
        remove_button = discord.ui.Button(label="Remover Opcoes", style=discord.ButtonStyle.secondary, row=1)
        remove_button.callback = self._remove_option

        self.add_item(_build_select_preview_dropdown(panel))
        self.add_item(back_button)
        self.add_item(add_button)
        self.add_item(remove_button)

    async def _refresh_preview(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.parent.channel_id)
        await interaction.message.edit(
            embed=_build_select_menu_preview_embed(interaction.guild, self.parent.bot, panel),
            view=_SelectMenuPreviewView(self.parent, self.source_message, panel),
        )

    async def _back(self, interaction: discord.Interaction) -> None:
        await self.parent._refresh_message(self.source_message, interaction.guild)
        await interaction.response.edit_message(
            content=None,
            embed=_white_embed("Edicao do menu de selecao fechada."),
            view=None,
        )

    async def _add_option(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.parent.channel_id)
        if len(_valid_select_options(panel)) >= 5:
            await interaction.response.send_message(
                embed=_white_embed("Voce so pode adicionar ate 5 opcoes."),
                ephemeral=True,
            )
            return

        draft = {"label": "", "emoji": "", "description": ""}
        await interaction.response.edit_message(
            embed=_build_select_option_draft_embed(interaction.guild, self.parent.bot, draft),
            view=_SelectOptionBuilderView(self, draft),
        )

    async def _remove_option(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.parent.channel_id)
        options = _valid_select_options(panel)
        if not options:
            await interaction.response.send_message(
                embed=_white_embed("Nao existem opcoes para remover."),
                ephemeral=True,
            )
            return
        await interaction.response.edit_message(
            embed=_build_select_remove_embed(interaction.guild, self.parent.bot, panel),
            view=_SelectOptionRemoveView(self, options),
        )


def _build_select_option_draft_embed(guild: discord.Guild, bot, draft: dict) -> discord.Embed:
    embed = discord.Embed(
        title="Adicionar opcao",
        description=(
            f"Titulo: `{draft.get('label') or 'N/A'}`\n"
            f"Emoji: `{draft.get('emoji') or 'N/A'}`\n"
            f"Descricao: `{draft.get('description') or 'N/A'}`\n\n"
            "Preencha os campos e clique em salvar opcao."
        ),
        color=WHITE_EMBED_COLOR,
    )
    thumb_url = guild.icon.url if guild.icon else bot.user.display_avatar.url
    embed.set_thumbnail(url=thumb_url)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    return embed


def _build_select_remove_embed(guild: discord.Guild, bot, panel: dict) -> discord.Embed:
    embed = discord.Embed(
        title="Remover opcoes",
        description="Selecione abaixo a opcao que deseja remover do menu.",
        color=WHITE_EMBED_COLOR,
    )
    thumb_url = guild.icon.url if guild.icon else bot.user.display_avatar.url
    embed.set_thumbnail(url=thumb_url)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)
    return embed


class _SelectOptionBuilderView(discord.ui.View):
    def __init__(self, preview: _SelectMenuPreviewView, draft: dict) -> None:
        super().__init__(timeout=180)
        self.preview = preview
        self.draft = draft

        title_button = discord.ui.Button(label="Titulo", style=discord.ButtonStyle.secondary, row=0)
        title_button.callback = self._edit_title
        emoji_button = discord.ui.Button(label="Emoji", style=discord.ButtonStyle.secondary, row=0)
        emoji_button.callback = self._edit_emoji
        description_button = discord.ui.Button(label="Descricao", style=discord.ButtonStyle.secondary, row=0)
        description_button.callback = self._edit_description
        save_button = discord.ui.Button(label="Salvar Opcao", style=discord.ButtonStyle.success, row=1)
        save_button.callback = self._save
        back_button = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.primary, row=1)
        back_button.callback = self._back

        self.add_item(title_button)
        self.add_item(emoji_button)
        self.add_item(description_button)
        self.add_item(save_button)
        self.add_item(back_button)

    async def _refresh(self, interaction: discord.Interaction) -> None:
        """Re-render the draft embed/view.

        NOTE: this is a plain helper coroutine, named differently from any
        discord.py internals on purpose (the library's ``View`` machinery
        does not define a method with this name, but keeping it explicit
        and always awaited from modal callbacks avoids the
        'coroutine was never awaited' warning that shows up when a
        callback forgets to await it).
        """
        await interaction.response.edit_message(
            embed=_build_select_option_draft_embed(
                interaction.guild,
                self.preview.parent.bot,
                self.draft,
            ),
            view=_SelectOptionBuilderView(self.preview, self.draft),
        )

    async def _edit_title(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_SelectOptionTitleModal(self))

    async def _edit_emoji(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_SelectOptionEmojiModal(self))

    async def _edit_description(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_SelectOptionDescriptionModal(self))

    async def _save(self, interaction: discord.Interaction) -> None:
        label = str(self.draft.get("label") or "").strip()
        if not label:
            await interaction.response.send_message(
                embed=_white_embed("Define primeiro o titulo da opcao."),
                ephemeral=True,
            )
            return

        section = _get_section(self.preview.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.preview.parent.channel_id)
        options = _valid_select_options(panel)
        if len(options) >= 5:
            await interaction.response.send_message(
                embed=_white_embed("Voce so pode adicionar ate 5 opcoes."),
                ephemeral=True,
            )
            return

        raw_emoji = str(self.draft.get("emoji") or "").strip()
        resolved_emoji = _safe_emoji(raw_emoji)
        if raw_emoji and resolved_emoji is None:
            await interaction.response.send_message(
                embed=_white_embed(
                    "Emoji invalido (use um emoji unicode ou um emoji custom do servidor). "
                    "Corrija o emoji ou deixe em branco antes de salvar."
                ),
                ephemeral=True,
            )
            return

        used_values = {str(option.get("value") or "") for option in options}
        option_index = 1
        while f"ticket_option_{option_index}" in used_values:
            option_index += 1
        options.append(
            {
                "label": label[:100],
                "emoji": str(resolved_emoji) if resolved_emoji else None,
                "description": str(self.draft.get("description") or "").strip()[:100],
                "value": f"ticket_option_{option_index}",
            }
        )
        panel["select_options"] = options
        panel["use_select_menu"] = True
        self.preview.parent.bot.save_guild_config()
        await self.preview.parent._refresh_message(self.preview.source_message, interaction.guild)
        await interaction.response.edit_message(
            embed=_build_select_menu_preview_embed(interaction.guild, self.preview.parent.bot, panel),
            view=_SelectMenuPreviewView(self.preview.parent, self.preview.source_message, panel),
        )

    async def _back(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.preview.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.preview.parent.channel_id)
        await interaction.response.edit_message(
            embed=_build_select_menu_preview_embed(interaction.guild, self.preview.parent.bot, panel),
            view=_SelectMenuPreviewView(self.preview.parent, self.preview.source_message, panel),
        )


class _SelectOptionTitleModal(discord.ui.Modal):
    def __init__(self, builder: _SelectOptionBuilderView) -> None:
        super().__init__(title="Titulo da opcao")
        self.builder = builder
        self.input = discord.ui.TextInput(
            label="Titulo",
            default=str(builder.draft.get("label") or ""),
            max_length=100,
        )
        self.add_item(self.input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.builder.draft["label"] = str(self.input.value).strip()
        await self.builder._refresh(interaction)


class _SelectOptionEmojiModal(discord.ui.Modal):
    def __init__(self, builder: _SelectOptionBuilderView) -> None:
        super().__init__(title="Emoji da opcao")
        self.builder = builder
        self.input = discord.ui.TextInput(
            label="Emoji",
            placeholder="Ex: emoji unicode ou <:nome:id>",
            default=str(builder.draft.get("emoji") or ""),
            max_length=80,
            required=False,
        )
        self.add_item(self.input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw_emoji = str(self.input.value).strip()
        resolved = _safe_emoji(raw_emoji)
        if raw_emoji and resolved is None:
            # Keep the draft's previous emoji untouched and warn the user,
            # instead of saving something that will break later when the
            # option is rendered as a SelectOption.
            await interaction.response.send_message(
                embed=_white_embed(
                    "Emoji invalido (use um emoji unicode ou um emoji custom do servidor). "
                    "O emoji nao foi alterado."
                ),
                ephemeral=True,
            )
            return
        self.builder.draft["emoji"] = str(resolved) if resolved else ""
        await self.builder._refresh(interaction)


class _SelectOptionDescriptionModal(discord.ui.Modal):
    def __init__(self, builder: _SelectOptionBuilderView) -> None:
        super().__init__(title="Descricao da opcao")
        self.builder = builder
        self.input = discord.ui.TextInput(
            label="Descricao",
            default=str(builder.draft.get("description") or ""),
            max_length=100,
            required=False,
        )
        self.add_item(self.input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.builder.draft["description"] = str(self.input.value).strip()
        await self.builder._refresh(interaction)


class _SelectOptionRemoveView(discord.ui.View):
    def __init__(self, preview: _SelectMenuPreviewView, options: list[dict]) -> None:
        super().__init__(timeout=180)
        self.preview = preview
        select_options = [
            discord.SelectOption(
                label=str(option.get("label") or f"Opcao {index}")[:100],
                value=str(index - 1),
                description=str(option.get("description") or "")[:100] or None,
                emoji=_safe_emoji(option.get("emoji")),
            )
            for index, option in enumerate(options, start=1)
        ]
        select = discord.ui.Select(
            placeholder="Selecione a opcao para remover...",
            min_values=1,
            max_values=1,
            options=select_options,
        )
        select.callback = self._remove
        back_button = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.primary)
        back_button.callback = self._back

        self.add_item(select)
        self.add_item(back_button)

    async def _remove(self, interaction: discord.Interaction) -> None:
        select: discord.ui.Select = self.children[0]
        remove_index = int(select.values[0])
        section = _get_section(self.preview.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.preview.parent.channel_id)
        options = _valid_select_options(panel)
        if 0 <= remove_index < len(options):
            options.pop(remove_index)
        panel["select_options"] = options
        panel["use_select_menu"] = bool(options)
        self.preview.parent.bot.save_guild_config()
        await self.preview.parent._refresh_message(self.preview.source_message, interaction.guild)
        await interaction.response.edit_message(
            embed=_build_select_menu_preview_embed(interaction.guild, self.preview.parent.bot, panel),
            view=_SelectMenuPreviewView(self.preview.parent, self.preview.source_message, panel),
        )

    async def _back(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.preview.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.preview.parent.channel_id)
        await interaction.response.edit_message(
            embed=_build_select_menu_preview_embed(interaction.guild, self.preview.parent.bot, panel),
            view=_SelectMenuPreviewView(self.preview.parent, self.preview.source_message, panel),
        )


class _TicketV2SeparatorTypeSelect(discord.ui.Select):
    def __init__(self, sep_view: "_TicketV2SeparatorView") -> None:
        self.sep_view = sep_view
        options = [
            discord.SelectOption(
                label="Com linha",
                value="line",
                description="Adiciona uma linha divisoria visivel",
                default=sep_view.has_line is True,
            ),
            discord.SelectOption(
                label="Sem linha",
                value="space",
                description="Apenas espacamento entre blocos",
                default=sep_view.has_line is False,
            ),
        ]
        super().__init__(placeholder="Escolha o tipo do separador", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        self.sep_view.has_line = self.values[0] == "line"
        await interaction.response.defer()
        await self.sep_view.refresh(interaction)


class _TicketV2SeparatorSpacingSelect(discord.ui.Select):
    def __init__(self, sep_view: "_TicketV2SeparatorView") -> None:
        self.sep_view = sep_view
        options = [
            discord.SelectOption(
                label="Pequeno",
                value="1",
                description="Espacamento reduzido",
                default=sep_view.spacing == 1,
            ),
            discord.SelectOption(
                label="Grande",
                value="2",
                description="Espacamento amplo",
                default=sep_view.spacing == 2,
            ),
        ]
        super().__init__(placeholder="Escolha o tamanho do espacamento", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        self.sep_view.spacing = int(self.values[0])
        await interaction.response.defer()
        await self.sep_view.refresh(interaction)


class _TicketV2SeparatorConfirmButton(discord.ui.Button):
    def __init__(self, sep_view: "_TicketV2SeparatorView") -> None:
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self.sep_view = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.sep_view.has_line is None:
            await interaction.response.send_message(
                embed=_white_embed("Escolhe o tipo antes de confirmar."),
                ephemeral=True,
            )
            return

        block = {
            "type": "separator",
            "has_line": self.sep_view.has_line,
            "spacing": self.sep_view.spacing,
        }
        blocks = self.sep_view.builder.cfg.setdefault("blocks", [])
        index = self.sep_view.edit_index
        if index is not None and 0 <= index < len(blocks):
            blocks[index] = block
        else:
            blocks.append(block)

        try:
            await interaction.response.defer()
            await interaction.delete_original_response()
        except discord.HTTPException:
            pass
        await _patch_ticket_v2_builder(interaction, self.sep_view.builder)


class _TicketV2SeparatorCancelButton(discord.ui.Button):
    def __init__(self, sep_view: "_TicketV2SeparatorView") -> None:
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=2)
        self.sep_view = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            await interaction.response.defer()
            await interaction.delete_original_response()
        except discord.HTTPException:
            pass


class _TicketV2SeparatorView(discord.ui.View):
    def __init__(self, builder: "_TicketV2BuilderView", *, edit_index: int | None = None) -> None:
        super().__init__(timeout=120)
        self.builder = builder
        self.edit_index = edit_index
        self.message_id: int | None = None
        if edit_index is not None:
            block = builder.cfg["blocks"][edit_index]
            self.has_line = bool(block.get("has_line"))
            self.spacing = int(block.get("spacing") or 1)
        else:
            self.has_line = None
            self.spacing = 1
        self.rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await self.builder.interaction_check(interaction)

    def rebuild(self) -> None:
        self.clear_items()
        self.add_item(_TicketV2SeparatorTypeSelect(self))
        self.add_item(_TicketV2SeparatorSpacingSelect(self))
        self.add_item(_TicketV2SeparatorConfirmButton(self))
        self.add_item(_TicketV2SeparatorCancelButton(self))

    async def refresh(self, interaction: discord.Interaction) -> None:
        self.rebuild()
        try:
            await interaction.edit_original_response(
                content=None,
                embed=_white_embed(
                    "Escolha o tipo e o espacamento do separador.",
                    title="Configurar Separador",
                ),
                view=self,
            )
            if self.message_id:
                interaction.client._connection.store_view(self, self.message_id)
        except discord.HTTPException:
            pass


async def _open_ticket_v2_separator(
    interaction: discord.Interaction,
    builder: "_TicketV2BuilderView",
    edit_index: int | None = None,
) -> None:
    view = _TicketV2SeparatorView(builder, edit_index=edit_index)
    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)
    try:
        msg = await interaction.followup.send(
            embed=_white_embed(
                "Escolha o tipo e o espacamento do separador.",
                title="Configurar Separador",
            ),
            view=view,
            ephemeral=True,
            wait=True,
        )
        view.message_id = msg.id
        interaction.client._connection.store_view(view, msg.id)
    except discord.HTTPException as exc:
        await interaction.followup.send(
            embed=_white_embed(f"Nao foi possivel abrir o configurador do separador. ({exc})"),
            ephemeral=True,
        )


class _TicketV2SectionModal(discord.ui.Modal):
    def __init__(self, builder: "_TicketV2BuilderView", *, edit_index: int | None = None) -> None:
        super().__init__(title="Texto / Secao")
        self.builder = builder
        self.edit_index = edit_index
        block = builder.cfg["blocks"][edit_index] if edit_index is not None else {}
        self.image_url = discord.ui.TextInput(
            label="URL da imagem (opcional)",
            style=discord.TextStyle.short,
            required=False,
            max_length=512,
            default=str(block.get("image_url") or ""),
            placeholder="https://exemplo.com/banner.png",
        )
        self.text = discord.ui.TextInput(
            label="Texto",
            style=discord.TextStyle.paragraph,
            required=True,
            max_length=2000,
            default=str(block.get("text") or ""),
            placeholder="Use markdown do Discord. Ex: ## Central de Suporte",
        )
        self.add_item(self.image_url)
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        block = {
            "type": "section",
            "image_url": str(self.image_url.value).strip(),
            "text": str(self.text.value).strip(),
        }
        blocks = self.builder.cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_ticket_v2_builder(interaction, self.builder)


class _TicketV2GalleryModal(discord.ui.Modal):
    def __init__(self, builder: "_TicketV2BuilderView", *, edit_index: int | None = None) -> None:
        super().__init__(title="Galeria")
        self.builder = builder
        self.edit_index = edit_index
        block = builder.cfg["blocks"][edit_index] if edit_index is not None else {}
        images = block.get("images") or []
        position = "topo" if block.get("position", "header") == "header" else "rodape"
        self.links = discord.ui.TextInput(
            label="Links de imagens (um por linha)",
            style=discord.TextStyle.paragraph,
            required=True,
            max_length=4000,
            default="\n".join(str(url) for url in images[:10]),
            placeholder="https://exemplo.com/imagem1.png",
        )
        self.position = discord.ui.TextInput(
            label="Posicao [topo / rodape]",
            style=discord.TextStyle.short,
            required=True,
            max_length=10,
            default=position,
        )
        self.add_item(self.links)
        self.add_item(self.position)

    @staticmethod
    def _parse_position(raw: str) -> str:
        value = raw.strip().lower()
        if value in ("rodape", "footer", "baixo", "abaixo", "2"):
            return "footer"
        return "header"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        images = [url.strip() for url in str(self.links.value).splitlines() if url.strip()][:10]
        if not images:
            await interaction.response.send_message(
                embed=_white_embed("Adiciona pelo menos um link de imagem."),
                ephemeral=True,
            )
            return
        block = {
            "type": "gallery",
            "images": images,
            "position": self._parse_position(str(self.position.value)),
        }
        blocks = self.builder.cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_ticket_v2_builder(interaction, self.builder)


class _TicketV2SelectionModal(discord.ui.Modal):
    def __init__(self, builder: "_TicketV2BuilderView", *, edit_index: int | None = None) -> None:
        super().__init__(title="Selecao")
        self.builder = builder
        self.edit_index = edit_index
        block = builder.cfg["blocks"][edit_index] if edit_index is not None else {}
        self.placeholder = discord.ui.TextInput(
            label="Placeholder do dropdown",
            style=discord.TextStyle.short,
            required=False,
            max_length=150,
            default=str(block.get("placeholder") or "Selecione uma opcao..."),
        )
        self.add_item(self.placeholder)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        block = {
            "type": "selection",
            "placeholder": str(self.placeholder.value).strip() or "Selecione uma opcao...",
        }
        blocks = self.builder.cfg.setdefault("blocks", [])
        existing_index = next(
            (index for index, item in enumerate(blocks) if item.get("type") == "selection"),
            None,
        )
        index = self.edit_index if self.edit_index is not None else existing_index
        if index is not None and 0 <= index < len(blocks):
            blocks[index] = block
        else:
            blocks.append(block)
        await _patch_ticket_v2_builder(interaction, self.builder)


class _TicketV2ColorModal(discord.ui.Modal):
    def __init__(self, builder: "_TicketV2BuilderView") -> None:
        super().__init__(title="Cor")
        self.builder = builder
        self.hex_color = discord.ui.TextInput(
            label="Cor em hexadecimal (sem #)",
            placeholder="Ex: 2ECC71",
            max_length=7,
            required=True,
            default=hex(int(builder.cfg.get("color") or 0x5865F2))[2:].upper(),
        )
        self.add_item(self.hex_color)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = str(self.hex_color.value).strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            await interaction.response.send_message(
                embed=_white_embed("Cor invalida. Use hexadecimal sem #, ex: `2ECC71`."),
                ephemeral=True,
            )
            return
        self.builder.cfg["color"] = color
        await _patch_ticket_v2_builder(interaction, self.builder)


class _TicketV2AddItemSelect(discord.ui.Select):
    def __init__(self, builder: "_TicketV2BuilderView") -> None:
        self.builder = builder
        options = [
            discord.SelectOption(
                label="Texto / Secao",
                value="section",
                description="Adiciona texto e imagem opcional",
            ),
            discord.SelectOption(
                label="Galeria",
                value="gallery",
                description="Adiciona imagens no topo ou rodape",
            ),
            discord.SelectOption(
                label="Separador",
                value="separator",
                description="Linha ou espaco entre blocos",
            ),
        ]
        if builder.kind == "panel":
            options.append(
                discord.SelectOption(
                    label="Selecao",
                    value="selection",
                    description="Usa as opcoes configuradas em Menus de Selecao",
                )
            )
        options.append(
            discord.SelectOption(
                label="Resetar Tudo",
                value="reset",
                description="Remove todos os blocos configurados",
            )
        )
        super().__init__(placeholder="Adicionar item", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        value = self.values[0]
        if value == "reset":
            await interaction.response.defer()
            self.builder.cfg["blocks"] = []
            await _patch_ticket_v2_builder(interaction, self.builder)
        elif value == "section":
            await interaction.response.send_modal(_TicketV2SectionModal(self.builder))
        elif value == "gallery":
            await interaction.response.send_modal(_TicketV2GalleryModal(self.builder))
        elif value == "separator":
            await _open_ticket_v2_separator(interaction, self.builder)
        elif value == "selection":
            await interaction.response.send_modal(_TicketV2SelectionModal(self.builder))


class _TicketV2EditItemSelect(discord.ui.Select):
    def __init__(self, builder: "_TicketV2BuilderView") -> None:
        self.builder = builder
        options = []
        for index, block in enumerate(builder.cfg.get("blocks", [])):
            btype = block.get("type", "")
            label = _V2_BLOCK_TYPE_LABELS.get(btype, btype)
            if btype == "section":
                preview = str(block.get("text") or "-").replace("\n", " ")[:50]
            elif btype == "gallery":
                position = "topo" if block.get("position", "header") == "header" else "rodape"
                preview = f"{len(block.get('images') or [])} imagem(ns) - {position}"
            elif btype == "separator":
                preview = "com linha" if block.get("has_line") else "sem linha"
            elif btype == "selection":
                preview = str(block.get("placeholder") or "Selecione uma opcao...")[:50]
            else:
                preview = "Clica para editar"
            options.append(
                discord.SelectOption(
                    label=f"[{index + 1}] {label}"[:100],
                    value=str(index),
                    description=preview[:100],
                )
            )

        disabled = not options
        if disabled:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]
        super().__init__(placeholder="Editar item", options=options, disabled=disabled, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.values[0] == "_none":
            await interaction.response.defer()
            return
        index = int(self.values[0])
        block = self.builder.cfg["blocks"][index]
        btype = block.get("type")
        if btype == "section":
            await interaction.response.send_modal(_TicketV2SectionModal(self.builder, edit_index=index))
        elif btype == "gallery":
            await interaction.response.send_modal(_TicketV2GalleryModal(self.builder, edit_index=index))
        elif btype == "separator":
            await _open_ticket_v2_separator(interaction, self.builder, edit_index=index)
        elif btype == "selection":
            await interaction.response.send_modal(_TicketV2SelectionModal(self.builder, edit_index=index))
        else:
            await interaction.response.defer()


class _TicketV2ColorButton(discord.ui.Button):
    def __init__(self, builder: "_TicketV2BuilderView") -> None:
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_TicketV2ColorModal(self.builder))


class _TicketV2SaveButton(discord.ui.Button):
    def __init__(self, builder: "_TicketV2BuilderView") -> None:
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            await interaction.response.defer()

        if not self.builder.cfg.get("blocks"):
            payload = {
                "components": [{"type": 10, "content": "Adiciona pelo menos um bloco antes de salvar."}],
                "flags": 1 << 15,
                "embeds": [],
                "attachments": [],
                "content": "",
            }
            if self.builder.message_id:
                await _http_patch_followup(interaction, self.builder.message_id, payload)
            else:
                await interaction.followup.send(
                    embed=_white_embed("Adiciona pelo menos um bloco antes de salvar."),
                    ephemeral=True,
                )
            return

        section = _get_section(self.builder.parent.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.builder.parent.parent.channel_id)
        key = _embed_config_key(self.builder.kind)
        panel[key] = self.builder.cfg
        panel[f"{key}_configured"] = True
        _sync_legacy_embed_fields(panel, self.builder.kind, self.builder.cfg)
        self.builder.parent.parent.bot.save_guild_config()
        await self.builder.parent.parent._refresh_message(self.builder.parent.source_message, interaction.guild)

        confirm_payload = {
            "components": [{"type": 10, "content": f"**{self.builder.label} guardado com sucesso!**"}],
            "flags": 1 << 15,
            "embeds": [],
            "attachments": [],
            "content": "",
        }
        if self.builder.message_id:
            await _http_patch_followup(interaction, self.builder.message_id, confirm_payload)
        else:
            await interaction.followup.send(
                embed=_white_embed(f"{self.builder.label} guardado com sucesso!"),
                ephemeral=True,
            )


class _TicketV2BuilderView(discord.ui.View):
    def __init__(
        self,
        parent: "_PanelPreviewView",
        kind: str,
        panel: dict,
        cfg: dict,
    ) -> None:
        super().__init__(timeout=600)
        self.parent = parent
        self.kind = kind
        self.panel = panel
        self.cfg = cfg
        self.message_id: int | None = None
        self.label = "Embed Interno" if kind == "internal" else "Embed Painel"
        self.rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.parent.parent.owner_id:
            return True
        await interaction.response.send_message(
            embed=_white_embed("Voce nao tem permissao."),
            ephemeral=True,
        )
        return False

    def rebuild(self) -> None:
        self.clear_items()
        self.add_item(_TicketV2AddItemSelect(self))
        self.add_item(_TicketV2EditItemSelect(self))
        self.add_item(_TicketV2ColorButton(self))
        self.add_item(_TicketV2SaveButton(self))


async def _patch_ticket_v2_builder(interaction: discord.Interaction, builder: _TicketV2BuilderView) -> None:
    builder.rebuild()
    payload = _v2_builder_payload(
        builder.panel,
        builder.cfg,
        builder,
        builder.parent.parent.channel_id,
        builder.kind,
    )
    if not interaction.response.is_done():
        await interaction.response.defer()
    if builder.message_id:
        await _http_patch_followup(interaction, builder.message_id, payload)
        try:
            interaction.client._connection.store_view(builder, builder.message_id)
        except Exception:
            pass


async def _open_ticket_v2_builder(
    interaction: discord.Interaction,
    preview: "_PanelPreviewView",
    kind: str,
) -> None:
    section = _get_section(preview.parent.bot, interaction.guild.id)
    panel = _get_panel(section, preview.parent.channel_id)
    cfg = _ensure_embed_config(panel, kind)
    builder = _TicketV2BuilderView(preview, kind, panel, cfg)
    payload = _v2_builder_payload(panel, cfg, builder, preview.parent.channel_id, kind)

    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)

    data = await _http_post_followup(interaction, payload)
    if data and data.get("id"):
        try:
            builder.message_id = int(data["id"])
            interaction.client._connection.store_view(builder, builder.message_id)
        except (KeyError, ValueError):
            pass
    else:
        await interaction.followup.send(
            embed=_white_embed("Nao foi possivel abrir o editor V2. Tente novamente."),
            ephemeral=True,
        )


class _PanelPreviewView(discord.ui.View):
    def __init__(self, parent: ManageTicketView, source_message: discord.Message) -> None:
        super().__init__(timeout=180)
        self.parent = parent
        self.source_message = source_message

        back_button = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.primary)
        back_button.callback = self._back
        panel_embed_button = discord.ui.Button(label="Embed Painel", style=discord.ButtonStyle.secondary)
        panel_embed_button.callback = self._edit_panel_embed
        internal_embed_button = discord.ui.Button(label="Embed Interna", style=discord.ButtonStyle.secondary)
        internal_embed_button.callback = self._edit_internal_embed
        send_button = discord.ui.Button(label="Enviar Painel", style=discord.ButtonStyle.success)
        send_button.callback = self._send_panel

        self.add_item(back_button)
        self.add_item(panel_embed_button)
        self.add_item(internal_embed_button)
        self.add_item(send_button)

    async def _back(self, interaction: discord.Interaction) -> None:
        await self.parent._refresh_message(self.source_message, interaction.guild)
        await interaction.response.edit_message(
            content=None,
            embed=_white_embed("Edicao do painel fechada."),
            view=None,
        )

    async def _edit_panel_embed(self, interaction: discord.Interaction) -> None:
        await _open_ticket_v2_builder(interaction, self, "panel")

    async def _edit_internal_embed(self, interaction: discord.Interaction) -> None:
        await _open_ticket_v2_builder(interaction, self, "internal")

    async def _send_panel(self, interaction: discord.Interaction) -> None:
        channel = interaction.guild.get_channel(self.parent.channel_id)
        if channel is None:
            await interaction.response.edit_message(
                content=None,
                embed=_white_embed("Canal do painel nao encontrado."),
                view=None,
            )
            return
        await self._send_panel_to_channel(interaction, channel)

    async def _send_panel_to_channel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | discord.Thread | discord.ForumChannel,
    ) -> None:
        section = _get_section(self.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.parent.channel_id)
        if channel is None:
            await interaction.response.edit_message(
                content=None,
                embed=_white_embed("Canal do painel nao encontrado."),
                view=None,
            )
            return

        panel_cfg = _ensure_embed_config(panel, "panel")
        try:
            if panel_cfg.get("blocks"):
                await _http_send_channel_message(channel, _v2_public_panel_payload(panel, self.parent.channel_id))
            else:
                embed = discord.Embed(
                    title=str(panel.get("embed_title") or "Abrir Ticket"),
                    description=str(panel.get("embed_description") or ""),
                    color=panel.get("embed_color") or 0x5865F2,
                )
                if interaction.guild.icon:
                    embed.set_thumbnail(url=interaction.guild.icon.url)
                embed.set_footer(text=interaction.guild.name, icon_url=interaction.guild.icon.url if interaction.guild.icon else None)

                view = discord.ui.View(timeout=None)
                if panel.get("use_select_menu") and _valid_select_options(panel):
                    view.add_item(_build_panel_select_dropdown(panel, self.parent.channel_id))
                else:
                    view.add_item(_build_button_preview_button(panel))
                    view.children[0].disabled = False
                    view.children[0].custom_id = f"ticket_open:{self.parent.channel_id}"

                await channel.send(embed=embed, view=view)
        except discord.HTTPException as exc:
            await interaction.response.edit_message(
                content=None,
                embed=_white_embed(f"Nao foi possivel enviar o painel: {exc}"),
                view=None,
            )
            return

        ids = section.setdefault("registered_channel_ids", [])
        if self.parent.channel_id not in [int(cid) for cid in ids]:
            ids.append(self.parent.channel_id)
        section["tickets_configured"] = len(ids)
        self.parent.bot.save_guild_config()

        await self.parent._refresh_message(self.source_message, interaction.guild)
        await interaction.response.edit_message(
            content=None,
            embed=_white_embed(f"Painel enviado em {channel.mention}!"),
            view=None,
        )


class _PanelSendChannelSelectView(discord.ui.View):
    def __init__(self, preview: _PanelPreviewView) -> None:
        super().__init__(timeout=120)
        self.preview = preview
        select = discord.ui.ChannelSelect(
            placeholder="Selecione o canal para enviar o painel...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
        )
        select.callback = self._callback
        self.add_item(select)
        back_button = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.primary)
        back_button.callback = self._back
        self.add_item(back_button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.preview.parent.owner_id:
            return True
        await interaction.response.send_message(
            embed=_white_embed("Voce nao tem permissao."),
            ephemeral=True,
        )
        return False

    async def _callback(self, interaction: discord.Interaction) -> None:
        select: discord.ui.ChannelSelect = self.children[0]
        channel = select.values[0]
        await self.preview._send_panel_to_channel(interaction, channel)

    async def _back(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(
            content=None,
            embed=_build_panel_preview_embed(interaction.guild, self.preview.parent.bot),
            view=_PanelPreviewView(self.preview.parent, self.preview.source_message),
        )


class _PanelEmbedModal(discord.ui.Modal):
    def __init__(self, preview: _PanelPreviewView, panel: dict) -> None:
        super().__init__(title="Editar embed do painel")
        self.preview = preview
        self.title_input = discord.ui.TextInput(
            label="Titulo",
            default=str(panel.get("embed_title") or "Abrir Ticket"),
            max_length=120,
        )
        self.description_input = discord.ui.TextInput(
            label="Descricao",
            style=discord.TextStyle.paragraph,
            default=str(panel.get("embed_description") or ""),
            max_length=1000,
        )
        self.add_item(self.title_input)
        self.add_item(self.description_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.preview.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.preview.parent.channel_id)
        panel["embed_title"] = str(self.title_input.value).strip() or "Abrir Ticket"
        panel["embed_description"] = str(self.description_input.value).strip()
        self.preview.parent.bot.save_guild_config()
        await interaction.response.edit_message(
            embed=_build_panel_preview_embed(interaction.guild, self.preview.parent.bot),
            view=_PanelPreviewView(self.preview.parent, self.preview.source_message),
        )


class _InternalEmbedModal(discord.ui.Modal):
    def __init__(self, preview: _PanelPreviewView, panel: dict) -> None:
        super().__init__(title="Editar embed interna do ticket")
        self.preview = preview
        self.title_input = discord.ui.TextInput(
            label="Titulo",
            default=str(panel.get("internal_embed_title") or "Atendimento iniciado"),
            max_length=120,
        )
        self.description_input = discord.ui.TextInput(
            label="Descricao",
            style=discord.TextStyle.paragraph,
            default=str(panel.get("internal_embed_description") or ""),
            max_length=1000,
        )
        self.add_item(self.title_input)
        self.add_item(self.description_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.preview.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.preview.parent.channel_id)
        panel["internal_embed_title"] = str(self.title_input.value).strip() or "Atendimento iniciado"
        panel["internal_embed_description"] = str(self.description_input.value).strip()
        self.preview.parent.bot.save_guild_config()
        await interaction.response.edit_message(
            embed=_build_panel_preview_embed(interaction.guild, self.preview.parent.bot),
            view=_PanelPreviewView(self.preview.parent, self.preview.source_message),
        )


class _ScheduleModal(discord.ui.Modal):
    def __init__(self, parent: ManageTicketView, source_message: discord.Message) -> None:
        super().__init__(title="Horarios do ticket")
        self.parent = parent
        self.source_message = source_message
        self.schedule = discord.ui.TextInput(
            label="Horarios",
            placeholder="Ex: Segunda a Sexta, 09:00 - 18:00",
            required=False,
            max_length=200,
        )
        self.add_item(self.schedule)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.parent.bot, interaction.guild.id)
        _get_panel(section, self.parent.channel_id)["schedule"] = str(self.schedule.value).strip() or None
        self.parent.bot.save_guild_config()
        await self.parent._refresh_message(self.source_message, interaction.guild)
        await interaction.response.send_message(
            embed=_white_embed("Horarios atualizados."),
            ephemeral=True,
        )


class _TicketEmbedModal(discord.ui.Modal):
    def __init__(self, parent: ManageTicketView, source_message: discord.Message, panel: dict) -> None:
        super().__init__(title="Editar embed do ticket")
        self.parent = parent
        self.source_message = source_message
        self.title_input = discord.ui.TextInput(
            label="Titulo",
            default=str(panel.get("embed_title") or "Abrir Ticket"),
            max_length=120,
        )
        self.description_input = discord.ui.TextInput(
            label="Descricao",
            style=discord.TextStyle.paragraph,
            default=str(panel.get("embed_description") or ""),
            max_length=1000,
        )
        self.add_item(self.title_input)
        self.add_item(self.description_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        section = _get_section(self.parent.bot, interaction.guild.id)
        panel = _get_panel(section, self.parent.channel_id)
        panel["embed_title"] = str(self.title_input.value).strip() or "Abrir Ticket"
        panel["embed_description"] = str(self.description_input.value).strip()
        self.parent.bot.save_guild_config()
        await self.parent._refresh_message(self.source_message, interaction.guild)
        await interaction.response.send_message(
            embed=_white_embed("Embed do ticket atualizado."),
            ephemeral=True,
        )


class _TicketOpenReasonModal(discord.ui.Modal):
    def __init__(self, bot, panel_channel_id: int, selected_value: str | None) -> None:
        super().__init__(title="Motivo do Ticket")
        self.bot = bot
        self.panel_channel_id = panel_channel_id
        self.selected_value = selected_value
        self.reason = discord.ui.TextInput(
            label="Motivo",
            style=discord.TextStyle.paragraph,
            required=True,
            max_length=1000,
            placeholder="Explique o motivo para abrir este ticket.",
        )
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await _create_ticket_from_panel(
            interaction,
            self.bot,
            self.panel_channel_id,
            selected_value=self.selected_value,
            reason=str(self.reason.value).strip(),
        )


class TicketPanelListener(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if not interaction.data:
            return

        custom_id = str(interaction.data.get("custom_id") or "")

        # Avaliacao por estrelas chega via DM (sem guild) - trata primeiro.
        if custom_id.startswith(f"{RATING_CUSTOM_ID_PREFIX}:"):
            await _handle_rating_submission(interaction)
            return

        if interaction.guild is None:
            return

        if custom_id.startswith("ticket_select:"):
            raw_channel_id = custom_id.split(":", 1)[1]
            selected_value = None
            values = interaction.data.get("values") or []
            if values:
                selected_value = str(values[0])
            try:
                panel_channel_id = int(raw_channel_id)
            except ValueError:
                await interaction.response.send_message(
                    embed=_white_embed("Painel de ticket invalido."),
                    ephemeral=True,
                )
                return
            await self._open_ticket(interaction, panel_channel_id, selected_value)
            return

        if custom_id.startswith("ticket_open:"):
            raw_channel_id = custom_id.split(":", 1)[1]
            try:
                panel_channel_id = int(raw_channel_id)
            except ValueError:
                await interaction.response.send_message(
                    embed=_white_embed("Painel de ticket invalido."),
                    ephemeral=True,
                )
                return
            await self._open_ticket(interaction, panel_channel_id, None)
            return

        if custom_id.startswith(f"{ATTEND_BUTTON_CUSTOM_ID_PREFIX}:"):
            raw_ticket_id = custom_id.split(":", 1)[1]
            try:
                ticket_channel_id = int(raw_ticket_id)
            except ValueError:
                return
            await _handle_attend_click(interaction, self.bot, ticket_channel_id)
            return

        if custom_id.startswith(f"{MOD_BUTTON_CUSTOM_ID_PREFIX}:"):
            raw_ticket_id = custom_id.split(":", 1)[1]
            try:
                ticket_channel_id = int(raw_ticket_id)
            except ValueError:
                return
            section = _get_section(self.bot, interaction.guild.id)
            active_ticket = _get_active_ticket(section, ticket_channel_id)
            panel_channel_id = active_ticket.get("panel_channel_id")
            panel = _get_panel(section, int(panel_channel_id)) if panel_channel_id else None
            if panel is None or not _is_ticket_staff(interaction.guild, interaction.user, panel):
                await interaction.response.send_message(
                    embed=_white_embed("Apenas um cargo responsavel por este ticket pode usar isto."),
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(
                embed=_white_embed("Selecione uma acao de moderacao:"),
                view=_TicketModerationActionView(self.bot, ticket_channel_id),
                ephemeral=True,
            )
            return

        if custom_id.startswith(f"{CLOSE_BUTTON_CUSTOM_ID_PREFIX}:"):
            raw_ticket_id = custom_id.split(":", 1)[1]
            try:
                ticket_channel_id = int(raw_ticket_id)
            except ValueError:
                return
            section = _get_section(self.bot, interaction.guild.id)
            active_ticket = _get_active_ticket(section, ticket_channel_id)
            panel_channel_id = active_ticket.get("panel_channel_id")
            panel = _get_panel(section, int(panel_channel_id)) if panel_channel_id else None
            if panel is None or not _is_ticket_staff(interaction.guild, interaction.user, panel):
                await interaction.response.send_message(
                    embed=_white_embed("Apenas um cargo responsavel por este ticket pode usar isto."),
                    ephemeral=True,
                )
                return
            await _close_ticket_flow(interaction, self.bot, ticket_channel_id)
            return

    async def _open_ticket(
        self,
        interaction: discord.Interaction,
        panel_channel_id: int,
        selected_value: str | None,
    ) -> None:
        root_cfg = self.bot.get_guild_config(interaction.guild.id).get(SECTION, {})
        if root_cfg.get("require_reason_open", False):
            await interaction.response.send_modal(
                _TicketOpenReasonModal(self.bot, panel_channel_id, selected_value)
            )
            return

        await _create_ticket_from_panel(
            interaction,
            self.bot,
            panel_channel_id,
            selected_value=selected_value,
        )


async def build_panel(guild: discord.Guild, bot, config: dict):
    return _build_select_embed(guild, bot, config), ConfigView(bot, 0, "fun", guild, config)


async def setup(bot) -> None:
    await bot.add_cog(TicketPanelListener(bot))