from __future__ import annotations

import re
import unicodedata
from datetime import timedelta
from typing import Any

import discord
from discord.ext import commands

from bot.utils.panels import (
    SectionConfigView,
    build_section_panel,
    EditJsonButton,
    ToggleEnabledButton,
    ResetButton,
)
from bot.exts.backend.menu import BackToModuleButton, HomeButton

# ---------------------------------------------------------------------------
# Registo no menu de filtragem
# ---------------------------------------------------------------------------

MENU_INFO = []

SECTION = "config_filtering_links"
TITLE = "Filtro de Links"
DESCRIPTION = (
    "Monitoriza todas as mensagens em tempo real e bloqueia links externos e convites de "
    "outros servidores, incluindo tentativas de burla com espacos, simbolos ou caracteres alternativos."
)

DEFAULTS: dict[str, Any] = {
    "block_links":        False,
    "block_invites":      False,
    "exempt_roles":       [],
    "exempt_channels":    [],
    "log_channel_id":     None,
    "punishment":         "delete",
    "timeout_duration":   600,
}

# ---------------------------------------------------------------------------
# Motor de deteccao com prevencao de bypass
# ---------------------------------------------------------------------------

_LEET_TABLE: dict[str, str] = {
    "@": "a", "4": "a",
    "3": "e",
    "1": "i", "!": "i",
    "0": "o",
    "5": "s", "$": "s",
    "7": "t", "+": "t",
}
_LEET_TRANS = str.maketrans(_LEET_TABLE)

_COMMON_TLDS = (
    "com", "net", "org", "io", "co", "gg", "dev", "app", "me",
    "br", "pt", "uk", "de", "fr", "ru", "xyz", "site", "online",
    "info", "biz", "tv", "ly", "link", "click", "page",
)


def _normalize_bypass(text: str) -> str:
    text = re.sub(r"[\u200B-\u200D\uFEFF\u00AD]", "", text)
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = text.translate(_LEET_TRANS)
    text = re.sub(r"\b(?:dot|punto|ponto|point)\b", ".", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:slash|barra)\b", "/", text, flags=re.IGNORECASE)
    text = text.replace("`", "")
    text = re.sub(r"([a-zA-Z])\s+(?=[a-zA-Z])", r"\1", text)
    return text.lower()


def _has_external_link(text: str) -> bool:
    normalized = _normalize_bypass(text)
    if re.search(r"(?:https?://|www\.)[^\s<>\"]+", normalized):
        return True
    tld_pattern = (
        r"(?<!\w)(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.)+(?:"
        + "|".join(_COMMON_TLDS)
        + r")(?:/[^\s]*)?(?!\w)"
    )
    return bool(re.search(tld_pattern, normalized))


def _has_discord_invite(text: str) -> bool:
    normalized = _normalize_bypass(text)
    return bool(
        re.search(
            r"(?:discord\.gg|discordapp\.com/invite|discord\.com/invite|dsc\.gg|discord\.me)/[a-z0-9\-]+",
            normalized,
        )
    )


# ---------------------------------------------------------------------------
# Helpers de parse
# ---------------------------------------------------------------------------

def _parse_id(text: str) -> int | None:
    text = text.strip()
    match = re.search(r"(\d{17,20})", text)
    return int(match.group(1)) if match else None


# ---------------------------------------------------------------------------
# Config helpers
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


def _fetch_config(bot: Any, guild_id: int) -> Any:
    return bot.get_guild_config(guild_id)


# ---------------------------------------------------------------------------
# Builder do embed — estrutura visual em tempo real
#
#  [Administrador]
#    @utilizador (id)
#
#  [Informacoes]
#    Status Ant Link:    🟢 (Ativado) / 🔴 (Desativado)
#    Status Ant Invite:  🟢 (Ativado) / 🔴 (Desativado)
#    Cargos Protegidos:  Nenhum / lista de nomes
#    Canais Permitidos:  n
#    Acao ao detectar:   `apagar`
#
#  [Observacoes]
#    texto explicativo fixo
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> discord.Embed:
    cfg = _cfg(bot, guild.id)

    block_links   = cfg["block_links"]
    block_invites = cfg["block_invites"]
    exempt_roles  = cfg["exempt_roles"]
    exempt_chans  = cfg["exempt_channels"]
    punishment    = cfg["punishment"]

    # Nomes dos cargos protegidos
    if exempt_roles:
        role_names = [
            (guild.get_role(r).name if guild.get_role(r) else str(r))
            for r in exempt_roles
        ]
        roles_text = ", ".join(role_names)
    else:
        roles_text = "Nenhum"

    # Texto da acao
    pun_labels = {
        "delete":  "apagar",
        "kick":    "expulsar",
        "ban":     "banir",
        "timeout": "silenciar",
    }
    pun_text = pun_labels.get(punishment, punishment)

    link_status   = "🟢 (Ativado)"   if block_links   else "🔴 (Desativado)"
    invite_status = "🟢 (Ativado)"   if block_invites else "🔴 (Desativado)"

    info_value = (
        f"Status Ant Link:    {link_status}\n"
        f"Status Ant Invite:  {invite_status}\n"
        f"Cargos Protegidos:  {roles_text}\n"
        f"Canais Permitidos:  {len(exempt_chans)}\n"
        f"Acao ao detectar:   `{pun_text}`"
    )

    obs_value = (
        "Ant link bloqueia todo tipo de link, ignora apenas administradores. "
        "Ant convite bloqueia apenas convites de servidores, tambem ignora administradores. "
        "Os cargos protegidos e canais permitidos nao serao afetados pelo sistema de protecao."
    )

    # Cor do embed: verde se pelo menos um filtro activo, vermelho se ambos inactivos
    active = block_links or block_invites
    embed = discord.Embed(title=TITLE, color=0x2ECC71 if active else 0xE74C3C)

    if owner_id:
        embed.add_field(
            name="Administrador",
            value=f"<@{owner_id}> ({owner_id})",
            inline=False,
        )

    embed.add_field(name="Informacoes",  value=info_value,  inline=False)
    embed.add_field(name="Observacoes",  value=obs_value,   inline=False)

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------

async def _refresh(interaction: discord.Interaction, view: "ConfigView") -> None:
    new_view = ConfigView(view.bot, view.owner_id, view.module_slug, guild_id=interaction.guild_id)
    embed    = await build_panel(
        interaction.guild,
        view.bot,
        _fetch_config(view.bot, interaction.guild_id),
        owner_id=view.owner_id,
    )
    await interaction.message.edit(embed=embed, view=new_view)


def _perm_check(interaction: discord.Interaction, view: "ConfigView") -> bool:
    return interaction.user.id == view.owner_id


# ---------------------------------------------------------------------------
# View principal
#
#  row 0 | [Voltar]  [🔴/🟢 Ant-Link]  [🔴/🟢 Ant-Invite]  [Cargos Protegidos]
#  row 1 | [Canais Permitidos]  [Listar Configuracoes]  [Banir]  [Expulsar]  [Apagar]
#  row 2 | [Canal de Logs]
# ---------------------------------------------------------------------------

class ConfigView(SectionConfigView):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        module_slug: str,
        *,
        guild_id: int | None = None,
    ) -> None:
        super().__init__(
            bot, owner_id, module_slug,
            section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS,
        )
        self.guild_id = guild_id

        # Remover todos os botoes do pai.
        # Guardar o BackToModuleButton (Voltar) para re-adicionar no row 0.
        voltar_btn: discord.ui.Item | None = None
        for child in list(self.children):
            self.remove_item(child)
            if isinstance(child, BackToModuleButton):
                child.row = 0
                voltar_btn = child

        cfg           = _cfg(bot, guild_id) if guild_id is not None else dict(DEFAULTS)
        block_links   = cfg.get("block_links", False)
        block_invites = cfg.get("block_invites", False)
        punishment    = cfg.get("punishment", "delete")

        # row 0
        if voltar_btn is not None:
            self.add_item(voltar_btn)
        self.add_item(AntiLinkToggleButton(block_links))
        self.add_item(AntiInviteToggleButton(block_invites))
        self.add_item(ExemptRolesButton())

        # row 1
        self.add_item(ExemptChannelsButton())
        self.add_item(ListConfigButton())
        self.add_item(_PunishmentButton("Banir",    "ban",    punishment))
        self.add_item(_PunishmentButton("Expulsar", "kick",   punishment))
        self.add_item(_PunishmentButton("Apagar",   "delete", punishment))

        # row 2
        self.add_item(LogsButton())


# ---------------------------------------------------------------------------
# row 0 — Ant-Link toggle
# ---------------------------------------------------------------------------

class AntiLinkToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        indicator = "🟢" if active else "🔴"
        super().__init__(
            label=f"{indicator} Ant-Link",
            style=discord.ButtonStyle.success if active else discord.ButtonStyle.secondary,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["block_links"] = not cfg.get("block_links", False)
        _save(view.bot)
        await _refresh(interaction, view)


# ---------------------------------------------------------------------------
# row 0 — Ant-Invite toggle
# ---------------------------------------------------------------------------

class AntiInviteToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        indicator = "🟢" if active else "🔴"
        super().__init__(
            label=f"{indicator} Ant-Invite",
            style=discord.ButtonStyle.success if active else discord.ButtonStyle.secondary,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["block_invites"] = not cfg.get("block_invites", False)
        _save(view.bot)
        await _refresh(interaction, view)


# ---------------------------------------------------------------------------
# row 0 — Cargos Protegidos
# ---------------------------------------------------------------------------

class ExemptRolesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Cargos Protegidos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Gerir cargos protegidos (isentos do filtro):",
            view=_ExemptTwoButtonView("cargo", view.bot, view.owner_id, view.module_slug, interaction.guild_id),
            ephemeral=True,
        )


# ---------------------------------------------------------------------------
# row 1 — Canais Permitidos
# ---------------------------------------------------------------------------

class ExemptChannelsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canais Permitidos", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Gerir canais permitidos (isentos do filtro):",
            view=_ExemptTwoButtonView("canal", view.bot, view.owner_id, view.module_slug, interaction.guild_id),
            ephemeral=True,
        )


# ---------------------------------------------------------------------------
# row 1 — Listar Configuracoes
# ---------------------------------------------------------------------------

class ListConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Configuracoes", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        cfg   = _cfg(view.bot, interaction.guild_id)
        guild = interaction.guild
        lines: list[str] = []

        roles = cfg.get("exempt_roles", [])
        if roles:
            names = [(guild.get_role(r).name if guild.get_role(r) else str(r)) for r in roles]
            lines.append(f"**Cargos protegidos:** {', '.join(names)}")
        else:
            lines.append("**Cargos protegidos:** Nenhum")

        channels = cfg.get("exempt_channels", [])
        if channels:
            names = [(guild.get_channel(c).mention if guild.get_channel(c) else str(c)) for c in channels]
            lines.append(f"**Canais permitidos:** {', '.join(names)}")
        else:
            lines.append("**Canais permitidos:** Nenhum")

        log_id = cfg.get("log_channel_id")
        if log_id:
            ch = guild.get_channel(log_id)
            lines.append(f"**Canal de logs:** {ch.mention if ch else str(log_id)}")
        else:
            lines.append("**Canal de logs:** Nao configurado")

        lines.append(f"**Duracao do silencio:** {cfg.get('timeout_duration', 600)}s")

        await interaction.followup.send("\n".join(lines), ephemeral=True)


# ---------------------------------------------------------------------------
# row 1 — Botoes de punicao (Banir / Expulsar / Apagar)
# O botao activo fica verde; os restantes ficam cinzentos.
# ---------------------------------------------------------------------------

class _PunishmentButton(discord.ui.Button):
    def __init__(self, label: str, value: str, current: str) -> None:
        self._pun_value = value
        super().__init__(
            label=label,
            style=discord.ButtonStyle.success if current == value else discord.ButtonStyle.secondary,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["punishment"] = self._pun_value
        _save(view.bot)
        await _refresh(interaction, view)


# ---------------------------------------------------------------------------
# row 2 — Canal de Logs
# ---------------------------------------------------------------------------

class LogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_modal(
            LogsModal(view.bot, view.owner_id, view.module_slug, interaction.guild_id)
        )


class LogsModal(discord.ui.Modal, title="Definir Canal de Logs"):
    canal = discord.ui.TextInput(
        label="Canal de logs",
        placeholder="Mencione o canal ou cole o ID  ex: #mod-logs  /  123456789",
        required=True,
        max_length=100,
    )

    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int) -> None:
        super().__init__()
        self.bot         = bot
        self.owner_id    = owner_id
        self.module_slug = module_slug
        self.guild_id    = guild_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        parsed_id = _parse_id(self.canal.value)
        if parsed_id is None:
            await interaction.followup.send("Canal invalido.", ephemeral=True)
            return
        channel = interaction.guild.get_channel(parsed_id)
        if channel is None:
            await interaction.followup.send(f"Canal com ID {parsed_id} nao encontrado.", ephemeral=True)
            return
        cfg = _cfg(self.bot, self.guild_id)
        cfg["log_channel_id"] = parsed_id
        _save(self.bot)
        new_view = ConfigView(self.bot, self.owner_id, self.module_slug, guild_id=self.guild_id)
        embed    = await build_panel(
            interaction.guild,
            self.bot,
            _fetch_config(self.bot, self.guild_id),
            owner_id=self.owner_id,
        )
        await interaction.message.edit(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# View interna de isencoes (Adicionar / Remover)
# ---------------------------------------------------------------------------

class _ExemptTwoButtonView(discord.ui.View):
    def __init__(self, tipo: str, bot: Any, owner_id: int, module_slug: str, guild_id: int) -> None:
        super().__init__(timeout=90)
        self.tipo        = tipo
        self.bot         = bot
        self.owner_id    = owner_id
        self.module_slug = module_slug
        self.guild_id    = guild_id

    @discord.ui.button(label="Adicionar", style=discord.ButtonStyle.success)
    async def add(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            _ExemptModal(
                f"Adicionar {self.tipo.capitalize()} Isento",
                self.tipo, "add",
                self.bot, self.owner_id, self.module_slug, self.guild_id,
            )
        )

    @discord.ui.button(label="Remover", style=discord.ButtonStyle.danger)
    async def remove(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            _ExemptModal(
                f"Remover {self.tipo.capitalize()} Isento",
                self.tipo, "remove",
                self.bot, self.owner_id, self.module_slug, self.guild_id,
            )
        )


class _ExemptModal(discord.ui.Modal):
    entrada = discord.ui.TextInput(
        label="Mencione ou cole o ID",
        placeholder="ex: @Moderador  /  #geral  /  123456789012345678",
        required=True,
        max_length=200,
    )

    def __init__(
        self,
        modal_title: str,
        tipo: str,
        acao: str,
        bot: Any,
        owner_id: int,
        module_slug: str,
        guild_id: int,
    ) -> None:
        super().__init__(title=modal_title)
        self.tipo        = tipo
        self.acao        = acao
        self.bot         = bot
        self.owner_id    = owner_id
        self.module_slug = module_slug
        self.guild_id    = guild_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        parsed_id = _parse_id(self.entrada.value)
        if parsed_id is None:
            await interaction.followup.send("ID invalido. Use uma mencao ou um ID numerico.", ephemeral=True)
            return

        cfg     = _cfg(self.bot, self.guild_id)
        key_map = {"cargo": "exempt_roles", "canal": "exempt_channels"}
        key     = key_map[self.tipo]
        lista: list[int] = list(cfg.get(key, []))

        if self.acao == "add":
            if parsed_id not in lista:
                lista.append(parsed_id)
                msg = f"ID {parsed_id} adicionado como {self.tipo} isento."
            else:
                msg = f"ID {parsed_id} ja esta isento."
        else:
            if parsed_id in lista:
                lista.remove(parsed_id)
                msg = f"ID {parsed_id} removido das isencoes."
            else:
                msg = f"ID {parsed_id} nao estava na lista."

        cfg[key] = lista
        _save(self.bot)
        await interaction.followup.send(msg, ephemeral=True)


# ---------------------------------------------------------------------------
# Listener de mensagens
# ---------------------------------------------------------------------------

class LinkFilterListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        cfg = _cfg(self.bot, message.guild.id)

        block_links   = cfg.get("block_links", False)
        block_invites = cfg.get("block_invites", False)

        if not block_links and not block_invites:
            return

        member = message.author
        if not isinstance(member, discord.Member):
            return

        if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
            return

        if {role.id for role in member.roles} & set(cfg.get("exempt_roles", [])):
            return
        if message.channel.id in cfg.get("exempt_channels", []):
            return

        content    = message.content
        detected   = None
        infraction = None

        if block_invites and _has_discord_invite(content):
            detected   = "convite de servidor Discord"
            infraction = "anti_invite"
        elif block_links and _has_external_link(content):
            detected   = "link externo"
            infraction = "anti_link"

        if detected is None:
            return

        punishment: str  = cfg.get("punishment", "delete")
        timeout_dur: int = cfg.get("timeout_duration", 600)

        try:
            await message.delete()
        except (discord.Forbidden, discord.NotFound):
            pass

        if punishment == "timeout":
            try:
                await member.timeout(
                    timedelta(seconds=timeout_dur),
                    reason=f"Filtro de Links: {detected}",
                )
                await message.channel.send(
                    f"{member.mention} foi silenciado por {timeout_dur}s por enviar um {detected}.",
                    delete_after=8,
                )
            except discord.Forbidden:
                pass

        elif punishment == "kick":
            try:
                await member.kick(reason=f"Filtro de Links: {detected}")
                await message.channel.send(
                    f"{member.mention} foi expulso do servidor por enviar um {detected}.",
                    delete_after=8,
                )
            except discord.Forbidden:
                pass

        elif punishment == "ban":
            try:
                await message.guild.ban(
                    member,
                    reason=f"Filtro de Links: {detected}",
                    delete_message_seconds=86400,
                )
                await message.channel.send(
                    f"{member.mention} foi banido do servidor por enviar um {detected}.",
                    delete_after=8,
                )
            except discord.Forbidden:
                pass

        log_channel_id: int | None = cfg.get("log_channel_id")
        if log_channel_id:
            log_ch = message.guild.get_channel(log_channel_id)
            if log_ch and isinstance(log_ch, discord.TextChannel):
                log_embed = discord.Embed(
                    title="Filtro de Links — Infracao Detetada",
                    color=0xE74C3C,
                    timestamp=message.created_at,
                )
                log_embed.add_field(name="Membro",         value=f"{member} ({member.id})", inline=True)
                log_embed.add_field(name="Canal",          value=message.channel.mention,   inline=True)
                log_embed.add_field(name="Tipo detetado",  value=detected,                  inline=True)
                log_embed.add_field(name="Regra ativada",  value=infraction,                inline=True)
                log_embed.add_field(name="Acao executada", value=punishment,                inline=True)
                log_embed.add_field(name="Mensagem",       value=content[:500] or "(vazia)", inline=False)
                if self.bot.user and self.bot.user.display_avatar:
                    log_embed.set_thumbnail(url=self.bot.user.display_avatar.url)
                log_embed.set_footer(
                    text=message.guild.name,
                    icon_url=message.guild.icon.url if message.guild.icon else None,
                )
                try:
                    await log_ch.send(embed=log_embed)
                except discord.Forbidden:
                    pass


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(LinkFilterListener(bot))