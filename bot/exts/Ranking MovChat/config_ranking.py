from __future__ import annotations

import asyncio
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import discord
from discord.ext import commands, tasks

try:
    from zoneinfo import ZoneInfo
    BRASILIA_TZ = ZoneInfo("America/Sao_Paulo")
except Exception:
    # Fallback caso zoneinfo/tzdata não esteja disponível — Brasília é UTC-3
    # o ano todo desde o fim do horário de verão no Brasil (2019).
    BRASILIA_TZ = timezone(timedelta(hours=-3))

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Central de Ranking",
    "description": "Sistema de ranking por mensagens, com níveis e cargos automáticos.",
}

SECTION = "config_ranking"
TITLE = "Central de Ranking"
DESCRIPTION = "Sistema de ranking por mensagens, com níveis e cargos automáticos."

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "count_channels": [],
    "log_channel_id": None,
    "messages_per_level": 100,
    "level_roles": {},   # {"5": role_id, "10": role_id, ...}
    "users": {},         # {"user_id": {"messages": int, "level": int}}
    "rank_channel_id": None,
    "rank_message_id": None,
    "banner_url": None,       # imagem/gif exibido no rank ("pular" = sem banner)
    "embed_color": 0x9B59B6,  # cor do embed/container do rank (roxo por padrão)
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = value.copy() if isinstance(value, (dict, list)) else value
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _channel_display(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "`Não definido`"
    channel = guild.get_channel(channel_id)
    return channel.mention if channel else "`Canal removido`"


def _role_display(guild: discord.Guild, role_id: int | None) -> str:
    if not role_id:
        return "`Nenhum`"
    role = guild.get_role(role_id)
    return role.mention if role else "`Cargo removido`"


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


def _rank_command_display(bot: Any) -> str:
    prefix = getattr(bot, "command_prefix", "!")
    if callable(prefix) or not isinstance(prefix, str):
        prefix = "!"
    return f"{prefix}rank"


async def _log_action(guild: discord.Guild, bot: Any, message: str) -> None:
    cfg = _cfg(bot, guild.id)
    channel_id = cfg.get("log_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if not channel:
        return
    embed = discord.Embed(description=message, color=0x5865F2, timestamp=datetime.now(timezone.utc))
    embed.set_footer(text="Central de Ranking • Logs")
    try:
        await channel.send(embed=embed)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Contadores diário/semanal (usados pelo comando !msg)
# ---------------------------------------------------------------------------
#
# Em vez de rodar uma tarefa periódica para "zerar" os contadores, o reset é
# feito de forma preguiçosa (lazy): guardamos a data do último dia/semana em
# que o contador foi incrementado, e comparamos com a data atual (fuso de
# Brasília) sempre que o usuário manda uma mensagem OU quando o !msg é usado
# para exibir os valores. Se a data mudou, o valor exibido/usado já é 0.

def _today_str() -> str:
    return datetime.now(BRASILIA_TZ).strftime("%Y-%m-%d")


def _week_start_str() -> str:
    now = datetime.now(BRASILIA_TZ)
    monday = now - timedelta(days=now.weekday())
    return monday.strftime("%Y-%m-%d")


def _get_display_counts(user_data: dict[str, Any]) -> tuple[int, int, int]:
    """Retorna (mensagens hoje, mensagens na semana, mensagens totais) já
    considerando o reset diário/semanal, sem precisar escrever no config."""
    today = _today_str()
    week_start = _week_start_str()

    daily = user_data.get("daily_messages", 0) if user_data.get("daily_date") == today else 0
    weekly = user_data.get("weekly_messages", 0) if user_data.get("week_start") == week_start else 0
    total = user_data.get("messages", 0)
    return daily, weekly, total


MEDALS = ["<:Gemini_Generated_Image_h7ne4wh7n:1525834308244471889>", "<:Gemini_Generated_Image_4ebbi14eb:1525834353672720656> ", "<:Gemini_Generated_Image_gthzyggth:1525834399113805945>"]


def _rank_lines(guild: discord.Guild, totals: dict[str, int], limit: int = 10) -> tuple[list[str], discord.Member | None]:
    ranking = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)

    lines: list[str] = []
    for idx, (uid, count) in enumerate(ranking[:limit]):
        member = guild.get_member(int(uid))
        name = member.display_name if member else f"ID {uid}"
        if idx < 3:
            prefix = MEDALS[idx]
        else:
            prefix = f"**{idx + 1}#**"
        lines.append(f"**{prefix} {name} <:fullstop1:1527655315284431080> {max(0, int(count))}** mensagens")

    top1_member = None
    if ranking:
        top1_member = guild.get_member(int(ranking[0][0]))

    return lines, top1_member


def _build_rank_view(guild: discord.Guild, cfg: dict[str, Any], totals: dict[str, int]) -> "discord.ui.LayoutView":
    """Monta o embed de rank usando Components V2 (Container/Section/TextDisplay/
    Thumbnail/MediaGallery) — a mesma lógica usada no módulo Recompensa Mov Call,
    só que mostrando mensagens enviadas em vez de tempo em call."""
    lines, top1_member = _rank_lines(guild, totals, limit=10)

    # Usando o caractere invisível \u2800 para forçar o Discord a pular a linha
    body = "### <:window:1528493052526854164> **Ranking Top 10 — Mov. Chat**\n\u2800\n"
    body += "\n".join(lines) if lines else "Ninguém enviou mensagens ainda."

    thumbnail_url = None
    if top1_member and top1_member.display_avatar:
        thumbnail_url = top1_member.display_avatar.url
    elif guild.icon:
        thumbnail_url = guild.icon.url

    children: list[Any] = []

    if thumbnail_url:
        header = discord.ui.Section(
            discord.ui.TextDisplay(body),
            accessory=discord.ui.Thumbnail(media=thumbnail_url),
        )
    else:
        header = discord.ui.TextDisplay(body)
    children.append(header)

    banner_url = cfg.get("banner_url")
    if banner_url:
        children.append(discord.ui.Separator())
        children.append(discord.ui.MediaGallery(discord.MediaGalleryItem(media=banner_url)))

    container = discord.ui.Container(
        *children, accent_colour=discord.Colour(cfg.get("embed_color", DEFAULTS["embed_color"]))
    )

    layout = discord.ui.LayoutView()
    layout.add_item(container)
    return layout


def _build_rank_fallback_embed(guild: discord.Guild, cfg: dict[str, Any], totals: dict[str, int]) -> discord.Embed:
    """Usado apenas se a versão da discord.py instalada não suportar Components V2."""
    lines, top1_member = _rank_lines(guild, totals, limit=10)

    embed = discord.Embed(
        title="### <:window:1528493052526854164> **Ranking Top 10 — Mov. Chat**\n\n\n\n",
        description="\n".join(lines) if lines else "Ninguém enviou mensagens ainda.",
        color=discord.Colour(cfg.get("embed_color", DEFAULTS["embed_color"])),
    )
    if top1_member and top1_member.display_avatar:
        embed.set_thumbnail(url=top1_member.display_avatar.url)

    banner_url = cfg.get("banner_url")
    if banner_url:
        embed.set_image(url=banner_url)

    return embed


# ---------------------------------------------------------------------------
# Embed de estatísticas de mensagens (comando !msg) — também em Components V2
# ---------------------------------------------------------------------------

def _build_msg_stats_view(
    guild: discord.Guild,
    member: discord.Member,
    cfg: dict[str, Any],
    daily: int,
    weekly: int,
    total: int,
    position: int | None,
) -> "discord.ui.LayoutView":
    header_text = f"<:window:1528493052526854164> **Mensagens • {member.mention}**"

    stats_text = (
        f"- **Hoje**: {daily} mensagens\n"
        f"- **Semanal**: {weekly} mensagens"
    )

    position_display = f"#{position}" if position else "`Sem posição`"
    footer_text = f"-# {position_display} Ranking — {total} mensagens"

    header = discord.ui.Section(
        discord.ui.TextDisplay(header_text),
        accessory=discord.ui.Thumbnail(media=member.display_avatar.url),
    )

    container = discord.ui.Container(
        header,
        discord.ui.Separator(),
        discord.ui.TextDisplay(stats_text),
        discord.ui.Separator(),
        discord.ui.TextDisplay(footer_text),
        accent_colour=discord.Colour(cfg.get("embed_color", DEFAULTS["embed_color"])),
    )

    layout = discord.ui.LayoutView()
    layout.add_item(container)
    return layout


def _build_msg_stats_fallback_embed(
    guild: discord.Guild,
    member: discord.Member,
    cfg: dict[str, Any],
    daily: int,
    weekly: int,
    total: int,
    position: int | None,
) -> discord.Embed:
    """Usado apenas se a versão da discord.py instalada não suportar Components V2."""
    embed = discord.Embed(
        title=f"Mensagens • {member.display_name}",
        description=f"- **Hoje**: {daily} mensagens\n- **Semanal**: {weekly} mensagens",
        color=discord.Colour(cfg.get("embed_color", DEFAULTS["embed_color"])),
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    position_display = f"#{position}" if position else "Sem posição"
    embed.set_footer(text=f"{position_display} Ranking — {total} mensagens")
    return embed


async def _refresh_panel(bot: Any, guild: discord.Guild, message: discord.Message | None, owner_id: int) -> None:
    if message is None:
        return
    embed, view = await build_panel(guild, bot, bot.get_guild_config(guild.id), owner_id=owner_id)
    try:
        await message.edit(embed=embed, view=view)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# Panel builder
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)
    enabled = cfg.get("enabled", False)

    status_icon = "🟢" if enabled else "🔴"
    status_text = "Ativado" if enabled else "Desativado"

    channels = cfg.get("count_channels", [])
    channel_word = "canal" if len(channels) == 1 else "canais"
    channels_text = f"Configurado ({len(channels)} {channel_word})" if channels else "`Não configurado`"

    level_roles = cfg.get("level_roles", {})
    role_word = "cargo" if len(level_roles) == 1 else "cargos"
    roles_text = f"Configurado ({len(level_roles)} {role_word})" if level_roles else "`Não configurado`"

    embed = discord.Embed(
        title="Central de Ranking",
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Informações",
        value=(
            f"Rank Status: {status_icon} **{status_text}**\n"
            f"Canais de Contagem: {channels_text}\n"
            f"Canal de Logs: {_channel_display(guild, cfg.get('log_channel_id'))}\n"
            f"Canal de Rank: {_channel_display(guild, cfg.get('rank_channel_id'))}\n"
            f"Cargos por Level: {roles_text}\n"
            f"Mensagens por Level: `{cfg.get('messages_per_level', 100)} mensagens/level`"
        ),
        inline=False,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "> O botão **Configurar Mensagens** define a quantidade de mensagens "
            "necessárias para subir de nível!\n\n"
            f"Comando de Rank: `{_rank_command_display(bot)}`"
        ),
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    embed.timestamp = datetime.now(timezone.utc)
    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)

    view = ConfigView(bot, owner_id or 0, "config_ranking", guild_id=guild.id)
    return embed, view


# ---------------------------------------------------------------------------
# Config View
# ---------------------------------------------------------------------------

class ConfigView(discord.ui.View):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        module_slug: str,
        *,
        guild_id: int | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

        cfg = _cfg(bot, guild_id) if guild_id else dict(DEFAULTS)
        enabled = cfg.get("enabled", False)

        # Row 0 — navegação e configurações principais
        self.add_item(_BackButton(module_slug))
        self.add_item(_ToggleButton(enabled))
        self.add_item(_ConfigChannelsButton())
        self.add_item(_ConfigMessagesButton())
        self.add_item(_ConfigLevelButton())

        # Row 1 — logs, listagem e embed
        self.add_item(_LogChannelButton())
        self.add_item(_ListConfigButton())
        self.add_item(_ConfigurarEmbedButton())
        self.add_item(_CorEmbedButton())
        self.add_item(_ResetConfigButton())

        # Row 2 — canal de rank e resets destrutivos
        self.add_item(_CanalRankButton())
        self.add_item(_ResetRankingButton())
        self.add_item(_DeleteLevelRoleButton())


class _BackButton(discord.ui.Button):
    def __init__(self, module_slug: str) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)
        self.module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        from bot.exts.backend.menu import go_back_to_module
        await go_back_to_module(interaction, self.module_slug)


class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(view.bot)
        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Configurar Canais (lista de canais que contam mensagens)
# ---------------------------------------------------------------------------

class _ConfigChannelsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Canais", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                "Envie no chat o (#canal/id) do canal desejado.\n"
                "Se o canal já estiver na lista, ele será removido.\n"
                "Digite `resetar` para limpar todos os canais.\n"
                "Para cancelar a operação digite: `cancelar`"
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
            await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)
            return

        if val.lower() == "resetar":
            cfg["count_channels"] = []
            _save(view.bot)
            await interaction.followup.send("Lista de canais limpa.", ephemeral=True)
            await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)
            return

        match = re.search(r"\d{15,20}", val)
        if not match:
            await interaction.followup.send("Mencione o canal ou envie um ID válido.", ephemeral=True)
            return

        channel_id = int(match.group())
        channel = interaction.guild.get_channel(channel_id)
        if not channel or not isinstance(channel, discord.TextChannel):
            await interaction.followup.send("Canal de texto não encontrado.", ephemeral=True)
            return

        channels = cfg["count_channels"]
        if channel_id in channels:
            channels.remove(channel_id)
            _save(view.bot)
            await interaction.followup.send(f"Canal {channel.mention} removido da contagem.", ephemeral=True)
        else:
            channels.append(channel_id)
            _save(view.bot)
            await interaction.followup.send(f"Canal {channel.mention} adicionado à contagem.", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Configurar Mensagens (mensagens necessárias por level)
# ---------------------------------------------------------------------------

class _ConfigMessagesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Mensagens", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                "Informe a **quantidade de mensagens** necessárias para subir de nível!\n\n"
                "__Exemplo:__ `100` < usuário precisará de 100 mensagens para subir de nível!\n\n"
                "Ou Digite `resetar` para resetar as configurações para o padrão (100 mensagens)!\n\n"
                "Para cancelar a operação digite: `cancelar`"
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
        elif val.lower() == "resetar":
            cfg["messages_per_level"] = DEFAULTS["messages_per_level"]
            _save(view.bot)
            await interaction.followup.send("Configuração resetada para `100` mensagens/level.", ephemeral=True)
        elif val.isdigit() and int(val) > 0:
            cfg["messages_per_level"] = int(val)
            _save(view.bot)
            await interaction.followup.send(
                f"Agora são necessárias `{val}` mensagens para subir de nível.", ephemeral=True
            )
        else:
            await interaction.followup.send("Envie um número válido (maior que 0).", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Configurar Level (cargo <-> level, em duas etapas: seleção de cargo + modal)
# ---------------------------------------------------------------------------
# Nota: o print de referência mostra um único modal com um seletor de cargo
# dentro dele. Isso depende do suporte a "select menus em modais" (Components
# V2), disponível apenas em versões recentes da discord.py/API do Discord.
# Para garantir compatibilidade, a lógica abaixo usa um fluxo em duas etapas
# (RoleSelect em uma View, depois um Modal só com o level) que funciona em
# qualquer versão atual da discord.py e produz o mesmo resultado final.

class _ConfigLevelButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Level", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Configurar Cargo por Level",
            description="Selecione o cargo que será entregue ao atingir o level desejado.",
            color=0x5865F2,
        )
        select_view = _RoleSelectView(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_message(embed=embed, view=select_view, ephemeral=True)


class _RoleSelect(discord.ui.RoleSelect):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(placeholder="Escolha o cargo que será dado", min_values=1, max_values=1)
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        role = self.values[0]
        modal = _LevelInputModal(self.bot, self.owner_id, self.panel_message, role.id)
        await interaction.response.send_modal(modal)


class _RoleSelectView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(timeout=120)
        self.add_item(_RoleSelect(bot, owner_id, panel_message))


class _LevelInputModal(discord.ui.Modal, title="Configurar Cargo por Level"):
    level_input = discord.ui.TextInput(
        label="Level Necessário",
        placeholder="Ex: 5 (usuário precisará atingir level 5)",
        required=True,
        max_length=5,
    )

    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None, role_id: int) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message
        self.role_id = role_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        val = str(self.level_input.value).strip()
        if not val.isdigit() or int(val) <= 0:
            await interaction.response.send_message(
                "Envie um número de level válido (maior que 0).", ephemeral=True
            )
            return

        level = int(val)
        cfg = _cfg(self.bot, interaction.guild_id)
        cfg["level_roles"][str(level)] = self.role_id
        _save(self.bot)

        role = interaction.guild.get_role(self.role_id)
        await interaction.response.send_message(
            f"Cargo {role.mention if role else '`desconhecido`'} definido para o level `{level}`.",
            ephemeral=True,
        )
        await _refresh_panel(self.bot, interaction.guild, self.panel_message, self.owner_id)


# ---------------------------------------------------------------------------
# Canal de Logs
# ---------------------------------------------------------------------------

class _LogChannelButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                "Envie no chat o (#canal/id) do canal desejado.\n"
                "Digite `resetar` para remover o canal de logs.\n"
                "Para cancelar a operação digite: `cancelar`"
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
        elif val.lower() == "resetar":
            cfg["log_channel_id"] = None
            _save(view.bot)
            await interaction.followup.send("Canal de logs removido.", ephemeral=True)
        else:
            match = re.search(r"\d{15,20}", val)
            if match:
                channel_id = int(match.group())
                channel = interaction.guild.get_channel(channel_id)
                if channel and isinstance(channel, discord.TextChannel):
                    cfg["log_channel_id"] = channel_id
                    _save(view.bot)
                    await interaction.followup.send(f"Canal de logs definido: {channel.mention}", ephemeral=True)
                else:
                    await interaction.followup.send("Canal de texto não encontrado.", ephemeral=True)
            else:
                await interaction.followup.send("Mencione o canal ou envie um ID válido.", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Listar Configurações
# ---------------------------------------------------------------------------

class _ListConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Configurações", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        guild = interaction.guild

        channels = cfg.get("count_channels", [])
        channels_text = (
            "\n".join(f"• {_channel_display(guild, cid)}" for cid in channels)
            if channels else "`Nenhum canal configurado`"
        )

        level_roles = cfg.get("level_roles", {})
        if level_roles:
            sorted_levels = sorted(level_roles.items(), key=lambda kv: int(kv[0]))
            roles_text = "\n".join(
                f"• Level `{lvl}` → {_role_display(guild, rid)}" for lvl, rid in sorted_levels
            )
        else:
            roles_text = "`Nenhum cargo configurado`"

        embed = discord.Embed(title="Configurações Atuais — Ranking", color=0x5865F2)
        embed.add_field(
            name="Status", value="🟢 Ativado" if cfg.get("enabled") else "🔴 Desativado", inline=False
        )
        embed.add_field(name="Canais de Contagem", value=channels_text, inline=False)
        embed.add_field(name="Canal de Logs", value=_channel_display(guild, cfg.get("log_channel_id")), inline=False)
        embed.add_field(name="Canal de Rank", value=_channel_display(guild, cfg.get("rank_channel_id")), inline=False)
        embed.add_field(name="Mensagens por Level", value=f"`{cfg.get('messages_per_level')}`", inline=False)
        embed.add_field(name="Cargos por Level", value=roles_text, inline=False)
        embed.add_field(
            name="Banner do Rank",
            value="`Definido`" if cfg.get("banner_url") else "`Não definido.`",
            inline=False,
        )
        embed.add_field(
            name="Cor do Embed",
            value=f"`#{cfg.get('embed_color', DEFAULTS['embed_color']):06X}`",
            inline=False,
        )

        await interaction.response.send_message(embed=embed, ephemeral=True)


# ---------------------------------------------------------------------------
# Canal de Rank
# ---------------------------------------------------------------------------

class _CanalRankButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal de Rank", style=discord.ButtonStyle.secondary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                "Envie no chat o (#canal/id) do canal onde o rank será enviado.\n"
                "O rank se atualizará sozinho neste canal a cada 5 minutos!\n"
                "Digite `resetar` para remover o canal de rank.\n"
                "Para cancelar a operação digite: `cancelar`"
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
        elif val.lower() == "resetar":
            cfg["rank_channel_id"] = None
            cfg["rank_message_id"] = None
            _save(view.bot)
            await interaction.followup.send("Canal de rank removido.", ephemeral=True)
        else:
            match = re.search(r"\d{15,20}", val)
            if match:
                channel_id = int(match.group())
                channel = interaction.guild.get_channel(channel_id)
                if channel and isinstance(channel, discord.TextChannel):
                    cfg["rank_channel_id"] = channel_id
                    cfg["rank_message_id"] = None  # força o reenvio no novo canal
                    _save(view.bot)
                    await interaction.followup.send(f"Canal de rank definido: {channel.mention}", ephemeral=True)
                else:
                    await interaction.followup.send("Canal de texto não encontrado.", ephemeral=True)
            else:
                await interaction.followup.send("Mencione o canal ou envie um ID válido.", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Configurar Embed (banner) / Cor do Embed
# ---------------------------------------------------------------------------

class _ConfigurarEmbedButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Embed", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, qual vai ser o **banner** do embed do rank?\n\n"
                "Envie uma **imagem/gif** (como anexo) ou o **link direto** da imagem.\n"
                "Digite `pular` para o embed ser enviado sem banner."
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=120.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        content = msg.content.strip()
        attachment_url = msg.attachments[0].url if msg.attachments else None
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if content.lower() == "pular" and not attachment_url:
            cfg["banner_url"] = None
            _save(view.bot)
            await interaction.followup.send("O embed de rank será enviado sem banner.", ephemeral=True)
        elif attachment_url:
            cfg["banner_url"] = attachment_url
            cfg["rank_message_id"] = None
            _save(view.bot)
            await interaction.followup.send("Banner do embed de rank atualizado!", ephemeral=True)
        elif content.startswith("http://") or content.startswith("https://"):
            cfg["banner_url"] = content
            cfg["rank_message_id"] = None
            _save(view.bot)
            await interaction.followup.send("Banner do embed de rank atualizado!", ephemeral=True)
        else:
            await interaction.followup.send(
                "Envie uma imagem/gif, um link válido, ou digite `pular`.", ephemeral=True
            )
            return

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


class _CorEmbedButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Cor do Embed", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, qual vai ser a **cor** do embed do rank?\n\n"
                "Envie um código hexadecimal, exemplo: `#9B59B6` ou `9B59B6`.\n"
                "Digite `resetar` para voltar à cor padrão (roxo)."
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "resetar":
            cfg["embed_color"] = DEFAULTS["embed_color"]
            _save(view.bot)
            await interaction.followup.send("Cor do embed resetada para o padrão.", ephemeral=True)
        else:
            hex_val = val.lstrip("#")
            if not re.fullmatch(r"[0-9A-Fa-f]{6}", hex_val):
                await interaction.followup.send(
                    "Código de cor inválido! Envie no formato `#RRGGBB`, exemplo: `#9B59B6`.", ephemeral=True
                )
                return
            cfg["embed_color"] = int(hex_val, 16)
            _save(view.bot)
            await interaction.followup.send(f"Cor do embed definida para `#{hex_val.upper()}`.", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Resetar Configs (mantém o progresso dos usuários)
# ---------------------------------------------------------------------------

class _ResetConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configs", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = DEFAULTS["enabled"]
        cfg["count_channels"] = []
        cfg["log_channel_id"] = DEFAULTS["log_channel_id"]
        cfg["messages_per_level"] = DEFAULTS["messages_per_level"]
        cfg["level_roles"] = {}
        cfg["rank_channel_id"] = None
        cfg["rank_message_id"] = None
        cfg["banner_url"] = None
        cfg["embed_color"] = DEFAULTS["embed_color"]
        _save(view.bot)
        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Resetar Ranking Geral (apaga o progresso de todos os usuários)
# ---------------------------------------------------------------------------

class _ResetRankingButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Ranking Geral", style=discord.ButtonStyle.danger, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        confirm_view = _ConfirmResetRankingView(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_message(
            "⚠️ Isso vai **apagar o progresso de todos os usuários** (mensagens e levels). Tem certeza?",
            view=confirm_view,
            ephemeral=True,
        )


class _ConfirmResetRankingView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    @discord.ui.button(label="Confirmar", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        cfg = _cfg(self.bot, interaction.guild_id)
        cfg["users"] = {}
        _save(self.bot)
        await interaction.response.edit_message(content="✅ Ranking geral resetado.", view=None)
        await _refresh_panel(self.bot, interaction.guild, self.panel_message, self.owner_id)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="Operação cancelada.", view=None)


# ---------------------------------------------------------------------------
# Deletar Cargo/Level
# ---------------------------------------------------------------------------

class _DeleteLevelRoleButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Deletar Cargo/Level", style=discord.ButtonStyle.danger, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        level_roles = cfg.get("level_roles", {})
        if not level_roles:
            await interaction.response.send_message("Nenhum cargo por level configurado.", ephemeral=True)
            return

        select_view = _DeleteLevelRoleView(
            view.bot, view.owner_id, interaction.guild, interaction.message, level_roles
        )
        await interaction.response.send_message(
            "Selecione o level que deseja remover:", view=select_view, ephemeral=True
        )


class _DeleteLevelRoleSelect(discord.ui.Select):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        guild: discord.Guild,
        panel_message: discord.Message | None,
        level_roles: dict[str, int],
    ) -> None:
        sorted_levels = sorted(level_roles.items(), key=lambda kv: int(kv[0]))
        options = []
        for lvl, role_id in sorted_levels[:25]:
            role = guild.get_role(role_id)
            role_name = role.name if role else "Cargo removido"
            options.append(discord.SelectOption(label=f"Level {lvl} — {role_name}", value=lvl))
        super().__init__(placeholder="Selecione um level...", options=options)
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        level = self.values[0]
        cfg = _cfg(self.bot, interaction.guild_id)
        cfg["level_roles"].pop(level, None)
        _save(self.bot)
        await interaction.response.edit_message(content=f"Configuração do level `{level}` removida.", view=None)
        await _refresh_panel(self.bot, interaction.guild, self.panel_message, self.owner_id)


class _DeleteLevelRoleView(discord.ui.View):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        guild: discord.Guild,
        panel_message: discord.Message | None,
        level_roles: dict[str, int],
    ) -> None:
        super().__init__(timeout=60)
        self.add_item(_DeleteLevelRoleSelect(bot, owner_id, guild, panel_message, level_roles))


# ---------------------------------------------------------------------------
# Listener Cog — contagem de mensagens, cargos automáticos e comando de rank
# ---------------------------------------------------------------------------

class RankingListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.rank_update_loop.start()

    def cog_unload(self) -> None:
        self.rank_update_loop.cancel()

    # -- Atualização automática do embed de rank, a cada 5 minutos ---------

    @tasks.loop(minutes=5)
    async def rank_update_loop(self) -> None:
        for guild in self.bot.guilds:
            try:
                await self._update_rank_message(guild)
            except Exception:
                continue

    @rank_update_loop.before_loop
    async def before_rank_update_loop(self) -> None:
        await self.bot.wait_until_ready()

    async def _update_rank_message(self, guild: discord.Guild) -> None:
        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return

        channel_id = cfg.get("rank_channel_id")
        if not channel_id:
            return
        channel = guild.get_channel(channel_id)
        if not channel:
            return

        users = cfg.get("users", {})
        totals = {uid: data.get("messages", 0) for uid, data in users.items()}

        # Apaga a mensagem de rank anterior — a cada atualização (a cada 5
        # minutos) o embed antigo é removido e um novo é enviado já com os
        # dados atualizados (quem mandou mais mensagens sobe no ranking).
        message_id = cfg.get("rank_message_id")
        if message_id:
            try:
                old_message = await channel.fetch_message(message_id)
                await old_message.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
            cfg["rank_message_id"] = None
            _save(self.bot)

        try:
            layout = _build_rank_view(guild, cfg, totals)
            new_message = await channel.send(view=layout)
        except AttributeError:
            # discord.py instalada não tem Components V2 (LayoutView/Container/etc.) — usa embed clássico.
            embed = _build_rank_fallback_embed(guild, cfg, totals)
            try:
                new_message = await channel.send(embed=embed)
            except discord.HTTPException:
                return
        except discord.HTTPException:
            return

        cfg["rank_message_id"] = new_message.id
        _save(self.bot)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return

        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return

        count_channels = cfg.get("count_channels", [])
        if not count_channels or message.channel.id not in count_channels:
            return

        users = cfg.setdefault("users", {})
        user_data = users.setdefault(str(message.author.id), {"messages": 0, "level": 0})

        # Reset preguiçoso dos contadores diário/semanal (ver _get_display_counts)
        today = _today_str()
        week_start = _week_start_str()

        if user_data.get("daily_date") != today:
            user_data["daily_date"] = today
            user_data["daily_messages"] = 0
        if user_data.get("week_start") != week_start:
            user_data["week_start"] = week_start
            user_data["weekly_messages"] = 0

        user_data["daily_messages"] = user_data.get("daily_messages", 0) + 1
        user_data["weekly_messages"] = user_data.get("weekly_messages", 0) + 1
        user_data["messages"] += 1

        messages_per_level = max(1, cfg.get("messages_per_level", 100))
        new_level = user_data["messages"] // messages_per_level

        if new_level > user_data.get("level", 0):
            old_level = user_data.get("level", 0)
            user_data["level"] = new_level
            _save(self.bot)
            # Permite que outros módulos (ex: Mensagem Level Up) reajam ao evento
            # sem precisar de acoplamento direto com este arquivo.
            self.bot.dispatch("member_level_up", message.guild, message.author, new_level)
            await self._handle_level_up(message.guild, message.author, cfg, old_level, new_level)
        else:
            _save(self.bot)

    async def _handle_level_up(
        self,
        guild: discord.Guild,
        member: discord.Member,
        cfg: dict[str, Any],
        old_level: int,
        new_level: int,
    ) -> None:
        level_roles = cfg.get("level_roles", {})
        if not level_roles:
            return

        # Cargo mais alto cujo requisito de level já foi atingido
        eligible = [(int(lvl), rid) for lvl, rid in level_roles.items() if int(lvl) <= new_level]
        if not eligible:
            return

        eligible.sort(key=lambda x: x[0], reverse=True)
        target_level, target_role_id = eligible[0]
        target_role = guild.get_role(target_role_id)
        if not target_role:
            return

        # Remove outros cargos de level configurados que o membro já tenha,
        # mantendo apenas o cargo correspondente ao level mais alto atingido.
        all_configured_role_ids = set(level_roles.values())
        roles_to_remove = [
            guild.get_role(rid)
            for rid in all_configured_role_ids
            if rid != target_role_id
        ]
        roles_to_remove = [r for r in roles_to_remove if r is not None and r in member.roles]

        try:
            if target_role not in member.roles:
                await member.add_roles(target_role, reason="Ranking — subiu de level")
            if roles_to_remove:
                await member.remove_roles(*roles_to_remove, reason="Ranking — troca de cargo por level")
        except discord.Forbidden:
            pass

        await _log_action(
            guild, self.bot,
            f"⬆️ {member.mention} subiu para o level `{new_level}` e recebeu {target_role.mention}",
        )

    @commands.command(name="rank")
    async def rank_command(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        cfg = _cfg(self.bot, ctx.guild.id)
        users = cfg.get("users", {})

        ranking = sorted(users.items(), key=lambda kv: kv[1].get("messages", 0), reverse=True)
        position = next((i + 1 for i, (uid, _) in enumerate(ranking) if uid == str(ctx.author.id)), None)

        lines: list[str] = []
        for idx, (uid, data) in enumerate(ranking[:10]):
            member = ctx.guild.get_member(int(uid))
            mention = member.mention if member else f"<@{uid}>"
            count = data.get("messages", 0)
            prefix = MEDALS[idx] if idx < 3 else f"**#{idx + 1}**"
            lines.append(f"{prefix} {mention} • {count} msg")

        embed = discord.Embed(
            title="**Top mensagens semanal**",
            description="\n".join(lines) if lines else "Ninguém enviou mensagens ainda.",
            color=discord.Colour(cfg.get("embed_color", DEFAULTS["embed_color"])),
        )
        if ctx.author.display_avatar:
            embed.set_thumbnail(url=ctx.author.display_avatar.url)

        embed.set_footer(text=f"> Seu ranking: #{position}" if position else "Seu ranking: sem posição ainda")

        await ctx.send(embed=embed)

    @commands.command(name="leaderboard")
    async def leaderboard_command(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        cfg = _cfg(self.bot, ctx.guild.id)
        users = cfg.get("users", {})

        entries = sorted(
            users.items(),
            key=lambda kv: (kv[1].get("level", 0), kv[1].get("messages", 0)),
            reverse=True,
        )

        view = _LeaderboardView(self.bot, ctx.guild, entries, ctx.author.id)
        await ctx.send(embed=view.build_embed(), view=view)

    @commands.command(name="msg")
    async def msg_command(self, ctx: commands.Context, member: discord.Member = None) -> None:
        if not ctx.guild:
            return

        target = member or ctx.author
        cfg = _cfg(self.bot, ctx.guild.id)
        users = cfg.get("users", {})
        user_data = users.get(str(target.id), {"messages": 0, "level": 0})

        daily, weekly, total = _get_display_counts(user_data)

        ranking = sorted(users.items(), key=lambda kv: kv[1].get("messages", 0), reverse=True)
        position = next((i + 1 for i, (uid, _) in enumerate(ranking) if uid == str(target.id)), None)

        try:
            layout = _build_msg_stats_view(ctx.guild, target, cfg, daily, weekly, total, position)
            await ctx.send(view=layout)
        except AttributeError:
            # discord.py instalada não tem Components V2 (LayoutView/Container/etc.) — usa embed clássico.
            embed = _build_msg_stats_fallback_embed(ctx.guild, target, cfg, daily, weekly, total, position)
            await ctx.send(embed=embed)


# ---------------------------------------------------------------------------
# Ranking paginado (comando !leaderboard)
# ---------------------------------------------------------------------------

LEADERBOARD_PAGE_SIZE = 10


class _LeaderboardView(discord.ui.View):
    def __init__(
        self,
        bot: Any,
        guild: discord.Guild,
        entries: list[tuple[str, dict[str, Any]]],
        author_id: int,
    ) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.guild = guild
        self.entries = entries
        self.author_id = author_id
        self.page = 0
        self.total_pages = max(1, math.ceil(len(entries) / LEADERBOARD_PAGE_SIZE))
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= self.total_pages - 1

    def build_embed(self) -> discord.Embed:
        cfg = _cfg(self.bot, self.guild.id)
        start = self.page * LEADERBOARD_PAGE_SIZE
        page_entries = self.entries[start:start + LEADERBOARD_PAGE_SIZE]

        lines: list[str] = []
        for idx, (uid, data) in enumerate(page_entries, start=start + 1):
            member = self.guild.get_member(int(uid))
            name = member.display_name if member else f"ID {uid}"
            lines.append(
                f"• {idx}. {name}\n"
                f"> Level: `{data.get('level', 0)}` | Mensagens: `{data.get('messages', 0)}`"
            )

        embed = discord.Embed(
            title="Ranking",
            description="\n\n".join(lines) if lines else "Ninguém está no ranking ainda.",
            color=discord.Colour(cfg.get("embed_color", DEFAULTS["embed_color"])),
        )
        embed.set_author(
            name=f"{self.guild.name} - Área de Ranking",
            icon_url=self.guild.icon.url if self.guild.icon else None,
        )
        if self.guild.icon:
            embed.set_thumbnail(url=self.guild.icon.url)
        embed.timestamp = datetime.now(timezone.utc)
        embed.set_footer(text=f"Página {self.page + 1}/{self.total_pages}")
        return embed

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Apenas quem usou o comando pode navegar.", ephemeral=True)
            return
        self.page = max(0, self.page - 1)
        self._update_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Apenas quem usou o comando pode navegar.", ephemeral=True)
            return
        self.page = min(self.total_pages - 1, self.page + 1)
        self._update_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(RankingListener(bot))