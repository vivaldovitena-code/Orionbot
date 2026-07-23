from __future__ import annotations

import asyncio
import re
import unicodedata
from datetime import timedelta
from typing import Any

import discord
from discord.ext import commands

from bot.utils.panels import (
    SectionConfigView,
    EditJsonButton,
    ToggleEnabledButton,
    ResetButton,
)
from bot.exts.backend.menu import BackToModuleButton, HomeButton

# ---------------------------------------------------------------------------
# Registo
# ---------------------------------------------------------------------------

MENU_INFO = []

SECTION = "config_filtering_links"
TITLE = "Filtro de Links"
DESCRIPTION = (
    "Monitoriza todas as mensagens em tempo real e bloqueia links externos e convites de "
    "outros servidores, incluindo tentativas de burla com espacos, simbolos ou caracteres alternativos."
)

DEFAULTS: dict[str, Any] = {
    "block_links":      False,
    "block_invites":    False,
    "exempt_roles":     [],
    "exempt_channels":  [],
    "exempt_members":   [],
    "log_channel_id":   None,
    "punishment":       "delete",
    "timeout_duration": 600,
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
# Builder do embed principal
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot: Any, config: Any) -> discord.Embed:
    cfg = _cfg(bot, guild.id)

    block_links   = cfg["block_links"]
    block_invites = cfg["block_invites"]
    exempt_roles  = cfg["exempt_roles"]
    exempt_chans  = cfg["exempt_channels"]
    exempt_members = cfg["exempt_members"]
    punishment    = cfg["punishment"]

    pun_labels = {
        "delete":  "Apagar mensagem",
        "kick":    "Expulsar membro",
        "ban":     "Banir membro",
        "timeout": "Silenciar membro",
    }
    pun_text = pun_labels.get(punishment, punishment)

    log_text = "Nao configurado"
    if cfg["log_channel_id"]:
        ch = guild.get_channel(cfg["log_channel_id"])
        log_text = ch.mention if ch else f"ID {cfg['log_channel_id']}"

    embed = discord.Embed(title=TITLE, color=0xFFFFFF)

    embed.add_field(name="Anti-Link",       value="Ativado" if block_links   else "Desativado", inline=True)
    embed.add_field(name="Anti-Invite",     value="Ativado" if block_invites else "Desativado", inline=True)
    embed.add_field(name="Accao",           value=pun_text,                                      inline=True)
    embed.add_field(name="Canal de logs",   value=log_text,                                      inline=True)
    embed.add_field(name="Cargos imunes",   value=str(len(exempt_roles)),                        inline=True)
    embed.add_field(name="Canais imunes",   value=str(len(exempt_chans)),                        inline=True)
    embed.add_field(name="Membros imunes",  value=str(len(exempt_members)),                      inline=True)
    embed.add_field(name="\u200b",          value="\u200b",                                      inline=True)
    embed.add_field(name="\u200b",          value="\u200b",                                      inline=True)

    embed.add_field(
        name="Observacao",
        value=(
            "Anti-Link bloqueia todo o tipo de link externo. "
            "Anti-Invite bloqueia convites de outros servidores Discord. "
            "Apenas os imunes configurados manualmente sao ignorados pelo filtro."
        ),
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


# ---------------------------------------------------------------------------
# Helper de permissao
# ---------------------------------------------------------------------------

def _perm_check(interaction: discord.Interaction, view: "ConfigView") -> bool:
    return interaction.user.id == view.owner_id


async def _refresh(interaction: discord.Interaction, view: "ConfigView") -> None:
    new_view = ConfigView(view.bot, view.owner_id, view.module_slug, guild_id=interaction.guild_id)
    embed    = await build_panel(interaction.guild, view.bot, _fetch_config(view.bot, interaction.guild_id))
    await interaction.message.edit(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# View principal
#
# Row 0: [ Anti-Invite ] [ Anti-Link ] [ Setar Imunes ] [ Canal de Logs ]
# Row 1: [ Listar Configuracoes ] [ Accao ] [ Inicio ] [ Voltar ]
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

        # Guardar Voltar e Inicio antes de remover tudo
        back_btn: discord.ui.Button | None = None
        home_btn: discord.ui.Button | None = None
        for child in list(self.children):
            if isinstance(child, BackToModuleButton):
                back_btn = child
            elif isinstance(child, HomeButton):
                home_btn = child
            self.remove_item(child)

        cfg           = _cfg(bot, guild_id) if guild_id is not None else dict(DEFAULTS)
        block_links   = cfg.get("block_links", False)
        block_invites = cfg.get("block_invites", False)
        punishment    = cfg.get("punishment", "delete")

        # Row 0
        self.add_item(AntiInviteToggleButton(block_invites))   # row=0
        self.add_item(AntiLinkToggleButton(block_links))       # row=0
        self.add_item(SetarImunesButton())                     # row=0
        self.add_item(CanalLogsButton())                       # row=0

        # Row 1
        self.add_item(ListarConfigButton())                    # row=1
        self.add_item(AccaoButton(punishment))                 # row=1

        if home_btn is not None:
            home_btn.row = 1
            self.add_item(home_btn)
        if back_btn is not None:
            back_btn.row = 1
            self.add_item(back_btn)


# ---------------------------------------------------------------------------
# Row 0 — Anti-Invite toggle
# ---------------------------------------------------------------------------

class AntiInviteToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Anti-Invite: Ativado" if active else "Anti-Invite: Desativado",
            style=discord.ButtonStyle.success if active else discord.ButtonStyle.danger,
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
# Row 0 — Anti-Link toggle
# ---------------------------------------------------------------------------

class AntiLinkToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Anti-Link: Ativado" if active else "Anti-Link: Desativado",
            style=discord.ButtonStyle.success if active else discord.ButtonStyle.danger,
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
# Row 0 — Setar Imunes
# ---------------------------------------------------------------------------

class SetarImunesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Setar Imunes", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Setar Imunes",
            description=(
                "Mencione ou envie o ID do cargo, canal ou membro que nao deve ser "
                "afectado pelo filtro de links.\n\n"
                "Para remover uma isencao, escreva `remover` seguido da mencao ou ID.\n\n"
                "**Exemplos:**\n"
                "`@Moderador` — adiciona o cargo\n"
                "`remover @Moderador` — remove o cargo\n"
                "`#geral` — adiciona o canal\n"
                "`remover 123456789012345678` — remove pelo ID\n\n"
                "Aguardo a sua mensagem..."
            ),
            color=0xFFFFFF,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await interaction.client.wait_for("message", timeout=60.0, check=check)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=discord.Embed(title="Tempo esgotado", description="Nao recebemos nenhuma resposta. Tente novamente.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        content = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        removing = False
        if content.lower().startswith("remover "):
            removing = True
            content = content[8:].strip()

        parsed_id = _parse_id(content)
        if parsed_id is None:
            await interaction.followup.send(
                embed=discord.Embed(title="Erro", description="ID invalido. Use uma mencao ou um ID numerico.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        guild  = interaction.guild
        role   = guild.get_role(parsed_id)
        ch     = guild.get_channel(parsed_id)
        member = guild.get_member(parsed_id)

        if role:
            key, tipo_nome = "exempt_roles", f"cargo **{role.name}**"
        elif ch:
            key, tipo_nome = "exempt_channels", f"canal {ch.mention}"
        elif member:
            key, tipo_nome = "exempt_members", f"membro **{member.display_name}**"
        else:
            await interaction.followup.send(
                embed=discord.Embed(
                    title="Nao encontrado",
                    description=f"Nao foi encontrado nenhum cargo, canal ou membro com o ID `{parsed_id}`.",
                    color=0xFFFFFF,
                ),
                ephemeral=True,
            )
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        lista: list[int] = list(cfg.get(key, []))

        if removing:
            if parsed_id in lista:
                lista.remove(parsed_id)
                msg_text = f"O {tipo_nome} foi removido das isencoes."
            else:
                msg_text = f"O {tipo_nome} nao estava na lista de isencoes."
        else:
            if parsed_id not in lista:
                lista.append(parsed_id)
                msg_text = f"O {tipo_nome} foi adicionado como isento."
            else:
                msg_text = f"O {tipo_nome} ja esta na lista de isencoes."

        cfg[key] = lista
        _save(view.bot)

        await interaction.followup.send(
            embed=discord.Embed(title="Imunes actualizados", description=msg_text, color=0xFFFFFF),
            ephemeral=True,
        )

        try:
            await _refresh(interaction, view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Row 0 — Canal de Logs
# ---------------------------------------------------------------------------

class CanalLogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Canal de Logs",
            description=(
                "Mencione o canal onde serao registados os logs do filtro de links "
                "ou envie o seu ID.\n\n"
                "**Exemplo:** `#mod-logs` ou `123456789012345678`\n\n"
                "Aguardo a sua mensagem..."
            ),
            color=0xFFFFFF,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await interaction.client.wait_for("message", timeout=60.0, check=check)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=discord.Embed(title="Tempo esgotado", description="Nao recebemos nenhuma resposta. Tente novamente.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        parsed_id = _parse_id(msg.content)
        try:
            await msg.delete()
        except Exception:
            pass

        if parsed_id is None:
            await interaction.followup.send(
                embed=discord.Embed(title="Erro", description="Canal invalido. Use uma mencao ou um ID numerico.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        channel = interaction.guild.get_channel(parsed_id)
        if channel is None:
            await interaction.followup.send(
                embed=discord.Embed(title="Erro", description=f"Canal com ID `{parsed_id}` nao encontrado neste servidor.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["log_channel_id"] = parsed_id
        _save(view.bot)

        await interaction.followup.send(
            embed=discord.Embed(
                title="Canal de Logs Definido",
                description=f"O canal de logs foi definido para {channel.mention}.",
                color=0xFFFFFF,
            ),
            ephemeral=True,
        )

        try:
            await _refresh(interaction, view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Row 1 — Listar Configuracoes
# ---------------------------------------------------------------------------

class ListarConfigButton(discord.ui.Button):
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

        embed = discord.Embed(title="Configuracoes Actuais — Filtro de Links", color=0xFFFFFF)

        embed.add_field(name="Anti-Link",    value="Ativado" if cfg["block_links"]   else "Desativado", inline=True)
        embed.add_field(name="Anti-Invite",  value="Ativado" if cfg["block_invites"] else "Desativado", inline=True)

        pun_labels = {
            "delete":  "Apagar mensagem",
            "kick":    "Expulsar membro",
            "ban":     "Banir membro",
            "timeout": f"Silenciar ({cfg.get('timeout_duration', 600)}s)",
        }
        embed.add_field(name="Accao",        value=pun_labels.get(cfg["punishment"], cfg["punishment"]), inline=True)

        log_id = cfg.get("log_channel_id")
        if log_id:
            ch = guild.get_channel(log_id)
            log_val = ch.mention if ch else str(log_id)
        else:
            log_val = "Nao configurado"
        embed.add_field(name="Canal de logs", value=log_val, inline=True)

        roles = cfg.get("exempt_roles", [])
        role_names = [(guild.get_role(r).name if guild.get_role(r) else str(r)) for r in roles]
        embed.add_field(name="Cargos imunes",  value=", ".join(role_names) if role_names else "Nenhum", inline=False)

        channels = cfg.get("exempt_channels", [])
        chan_names = [(guild.get_channel(c).mention if guild.get_channel(c) else str(c)) for c in channels]
        embed.add_field(name="Canais imunes",  value=", ".join(chan_names) if chan_names else "Nenhum", inline=False)

        members = cfg.get("exempt_members", [])
        mem_names = [(guild.get_member(m).display_name if guild.get_member(m) else str(m)) for m in members]
        embed.add_field(name="Membros imunes", value=", ".join(mem_names) if mem_names else "Nenhum", inline=False)

        await interaction.followup.send(embed=embed, ephemeral=True)


# ---------------------------------------------------------------------------
# Row 1 — Accao (dropdown)
# ---------------------------------------------------------------------------

class AccaoButton(discord.ui.Button):
    def __init__(self, current_punishment: str) -> None:
        self._current = current_punishment
        super().__init__(label="Accao", style=discord.ButtonStyle.primary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        current = cfg.get("punishment", "delete")

        embed = discord.Embed(
            title="Selecionar Accao",
            description="Escolha a accao que o bot deve executar ao detectar um link ou convite proibido.",
            color=0xFFFFFF,
        )
        await interaction.response.send_message(
            embed=embed,
            view=AccaoSelectView(view.bot, view.owner_id, view.module_slug, interaction.guild_id, current),
            ephemeral=True,
        )


class AccaoSelectView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int, current: str) -> None:
        super().__init__(timeout=60)
        self.bot         = bot
        self.owner_id    = owner_id
        self.module_slug = module_slug
        self.guild_id    = guild_id
        self.add_item(AccaoSelect(current))


class AccaoSelect(discord.ui.Select):
    def __init__(self, current: str) -> None:
        options = [
            discord.SelectOption(label="Apagar mensagem", value="delete",  description="Remove a mensagem sem punir o membro.", default=(current == "delete")),
            discord.SelectOption(label="Silenciar membro", value="timeout", description="Silencia temporariamente o membro.",     default=(current == "timeout")),
            discord.SelectOption(label="Expulsar membro",  value="kick",    description="Expulsa o membro do servidor.",          default=(current == "kick")),
            discord.SelectOption(label="Banir membro",     value="ban",     description="Bane o membro permanentemente.",         default=(current == "ban")),
        ]
        super().__init__(
            placeholder="Selecione a accao...",
            min_values=1, max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: AccaoSelectView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        cfg = _cfg(view.bot, view.guild_id)
        cfg["punishment"] = self.values[0]
        _save(view.bot)

        pun_labels = {
            "delete":  "Apagar mensagem",
            "timeout": "Silenciar membro",
            "kick":    "Expulsar membro",
            "ban":     "Banir membro",
        }
        await interaction.followup.send(
            embed=discord.Embed(
                title="Accao Actualizada",
                description=f"A accao foi definida para **{pun_labels.get(self.values[0], self.values[0])}**.",
                color=0xFFFFFF,
            ),
            ephemeral=True,
        )

        try:
            parent_view = ConfigView(view.bot, view.owner_id, view.module_slug, guild_id=view.guild_id)
            panel_embed = await build_panel(interaction.guild, view.bot, _fetch_config(view.bot, view.guild_id))
            await interaction.message.edit(embed=panel_embed, view=parent_view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Listener de mensagens
# Sem bypass automatico para admins. Apenas imunes configurados sao ignorados.
# Todas as accoes disparadas em paralelo para maxima velocidade.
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

        # Apenas imunes configurados manualmente sao ignorados
        if {role.id for role in member.roles} & set(cfg.get("exempt_roles", [])):
            return
        if message.channel.id in cfg.get("exempt_channels", []):
            return
        if member.id in cfg.get("exempt_members", []):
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

        # Apagar imediatamente em paralelo com a punicao
        asyncio.ensure_future(self._delete_message(message))
        asyncio.ensure_future(
            self._apply_punishment(message, member, punishment, timeout_dur, detected)
        )

        log_channel_id: int | None = cfg.get("log_channel_id")
        if log_channel_id:
            asyncio.ensure_future(
                self._send_log(message, member, detected, infraction, punishment, content, log_channel_id)
            )

    @staticmethod
    async def _delete_message(message: discord.Message) -> None:
        try:
            await message.delete()
        except (discord.Forbidden, discord.NotFound):
            pass

    @staticmethod
    async def _apply_punishment(
        message: discord.Message,
        member: discord.Member,
        punishment: str,
        timeout_dur: int,
        detected: str,
    ) -> None:
        if punishment == "timeout":
            try:
                await asyncio.gather(
                    member.timeout(timedelta(seconds=timeout_dur), reason=f"Filtro de Links: {detected}"),
                    message.channel.send(
                        f"{member.mention} foi silenciado por {timeout_dur}s por enviar um {detected}.",
                        delete_after=8,
                    ),
                )
            except (discord.Forbidden, discord.HTTPException):
                pass

        elif punishment == "kick":
            try:
                await asyncio.gather(
                    member.kick(reason=f"Filtro de Links: {detected}"),
                    message.channel.send(
                        f"{member.mention} foi expulso do servidor por enviar um {detected}.",
                        delete_after=8,
                    ),
                )
            except (discord.Forbidden, discord.HTTPException):
                pass

        elif punishment == "ban":
            try:
                await asyncio.gather(
                    message.guild.ban(member, reason=f"Filtro de Links: {detected}", delete_message_seconds=0),
                    message.channel.send(
                        f"{member.mention} foi banido do servidor por enviar um {detected}.",
                        delete_after=8,
                    ),
                )
            except (discord.Forbidden, discord.HTTPException):
                pass

    @staticmethod
    async def _send_log(
        message: discord.Message,
        member: discord.Member,
        detected: str,
        infraction: str,
        punishment: str,
        content: str,
        log_channel_id: int,
    ) -> None:
        log_ch = message.guild.get_channel(log_channel_id)
        if not log_ch or not isinstance(log_ch, discord.TextChannel):
            return

        pun_labels = {
            "delete":  "Apagar mensagem",
            "timeout": "Silenciar membro",
            "kick":    "Expulsar membro",
            "ban":     "Banir membro",
        }

        log_embed = discord.Embed(
            title="Filtro de Links — Infraccao Detectada",
            color=0xFFFFFF,
            timestamp=message.created_at,
        )
        log_embed.add_field(name="Membro",         value=f"{member} ({member.id})",               inline=True)
        log_embed.add_field(name="Canal",          value=message.channel.mention,                  inline=True)
        log_embed.add_field(name="Tipo detectado", value=detected,                                 inline=True)
        log_embed.add_field(name="Regra ativada",  value=infraction,                               inline=True)
        log_embed.add_field(name="Accao executada",value=pun_labels.get(punishment, punishment),   inline=True)
        log_embed.add_field(name="Mensagem",       value=content[:500] or "(vazia)",               inline=False)

        if message.guild.me and message.guild.me.display_avatar:
            log_embed.set_thumbnail(url=message.guild.me.display_avatar.url)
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