"""
bate_ponto.py  -  Modulo completo de Bate Ponto para Discord Bot
=================================================================
Funcionalidades implementadas:
  1. Configuracao de cargos autorizados (adicionar/remover via chat)
  2. Configuracao de tempo de pausa (3 min ~ 3 h, padrao 15 min)
  3. Configuracao de embed principal (titulo, descricao, imagem, imagem de canto)
  4. Dropdown na embed: Iniciar Ponto | Informacoes | Ranking
  5. Criacao automatica de canal de ponto por categoria
  6. Fluxo completo: Finalizar | Pausar (com motivo) | Cancelar (com motivo)
  7. Controle de pausa com aviso de 1 min antes do cancelamento automatico
  8. Gerenciamento manual de pontos (adicionar/remover/resetar tempo)
  9. Reset Geral de todo o servidor
 10. Logs detalhados: inicio, pausa, retomada, cancelamento e finalizacao
 11. Limpeza automatica de mensagens antigas no canal apos eventos
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Optional

import discord
from discord.ext import commands
import datetime

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Bate Ponto",
    "description": "Gerenciamento e registro de bate ponto de staff ou moderadores.",
}

SECTION = "config_help_clockin"
TITLE = "Bate Ponto"
DESCRIPTION = "Gerenciamento e registro de bate ponto de staff ou moderadores."

EMBED_COLOR = 0xFFFFFF

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "staff_role_ids": [],
    "main_embed_channel_id": None,
    "main_embed_message_id": None,
    "point_category_id": None,
    "point_logs_channel_id": None,
    "pause_logs_channel_id": None,
    "cancel_logs_channel_id": None,
    "pause_duration_minutes": 15,
    "embed_title": "Bate Ponto",
    "embed_description": "Use o menu abaixo para gerenciar seu ponto.",
    "embed_image_url": None,
    "embed_thumbnail_url": None,
    "points": {},
}

MIN_PAUSE_MINUTES = 3
MAX_PAUSE_MINUTES = 180

_active_sessions: dict[int, dict[int, "ActiveSession"]] = {}

PANEL_ICON_URL: str | None = None


# ---------------------------------------------------------------------------
# Modelo de sessao ativa
# ---------------------------------------------------------------------------

class ActiveSession:
    """Representa um ponto ativo de um usuario."""

    def __init__(
        self,
        user: discord.Member,
        channel: discord.TextChannel,
        start_time: datetime.datetime,
        role: Optional[discord.Role] = None,
    ) -> None:
        self.user = user
        self.channel = channel
        self.start_time = start_time
        self.role = role

        self.is_paused = False
        self.pause_start: Optional[datetime.datetime] = None
        self.total_pause_seconds: int = 0
        self.pause_reasons: list[str] = []
        self.last_messages: list[discord.Message] = []
        self.pause_task: Optional[asyncio.Task] = None

        # Mensagem da embed ativa no canal de ponto (editada a cada mudanca de estado)
        self.active_embed_msg: Optional[discord.Message] = None

    def elapsed_net(self) -> int:
        """Retorna segundos liquidos (descontando pausas)."""
        now = datetime.datetime.now(datetime.timezone.utc)
        total = (now - self.start_time).total_seconds()
        paused = self.total_pause_seconds
        if self.is_paused and self.pause_start:
            paused += (now - self.pause_start).total_seconds()
        return max(0, int(total - paused))

    def current_pause_seconds(self) -> int:
        """Retorna segundos da pausa atual em andamento."""
        if self.is_paused and self.pause_start:
            now = datetime.datetime.now(datetime.timezone.utc)
            return int((now - self.pause_start).total_seconds())
        return 0

    @staticmethod
    def format_duration(seconds: int) -> str:
        h = seconds // 3600
        m = (seconds % 3600) // 60
        s = seconds % 60
        if h:
            return f"{h}h {m}m {s}s"
        if m:
            return f"{m}m {s}s"
        return f"{s}s"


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
    if "log_channel_id" in section and section.get("point_logs_channel_id") is None:
        section["point_logs_channel_id"] = section.get("log_channel_id")
        changed = True
    if "staff_role_id" in section:
        old_id = section.pop("staff_role_id", None)
        if old_id and old_id not in section.get("staff_role_ids", []):
            section.setdefault("staff_role_ids", []).append(old_id)
        changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _parse_channel_id(raw: str) -> Optional[int]:
    value = raw.strip().replace("<#", "").replace(">", "").strip()
    if not value or not re.fullmatch(r"\d{5,30}", value):
        return None
    return int(value)


def _resolve_channel(
    guild: discord.Guild, channel_id: Optional[int]
) -> Optional[discord.abc.GuildChannel]:
    if not channel_id:
        return None
    return guild.get_channel(channel_id)


def _channel_text(guild: discord.Guild, channel_id: Optional[int]) -> str:
    ch = _resolve_channel(guild, channel_id)
    return ch.mention if ch else "Nao definido"


def _panel_icon_url(bot: Any) -> str | None:
    if PANEL_ICON_URL:
        return PANEL_ICON_URL
    user = getattr(bot, "user", None)
    if user:
        av = getattr(user, "display_avatar", None)
        if av:
            return str(av.url)
    return None


def _parse_time_str(raw: str) -> Optional[int]:
    raw = raw.strip().lower()
    m_h = re.fullmatch(r"(\d+)\s*h", raw)
    m_m = re.fullmatch(r"(\d+)\s*m", raw)
    m_s = re.fullmatch(r"(\d+)\s*s", raw)
    m_n = re.fullmatch(r"(\d+)", raw)
    if m_h:
        return int(m_h.group(1)) * 3600
    if m_m:
        return int(m_m.group(1)) * 60
    if m_s:
        return int(m_s.group(1))
    if m_n:
        return int(m_n.group(1)) * 60
    return None


def _fmt_seconds(seconds: int) -> str:
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    if h:
        return f"{h}h {m}m {s}s"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


async def _safe_delete_after(msg: discord.Message, delay: float = 5.0) -> None:
    await asyncio.sleep(delay)
    try:
        await msg.delete()
    except Exception:
        pass


def _member_is_authorized(member: discord.Member, cfg: dict) -> bool:
    role_ids: list[int] = cfg.get("staff_role_ids", [])
    if not role_ids:
        return True
    return any(r.id in role_ids for r in member.roles)


def _get_sessions(guild_id: int) -> dict[int, ActiveSession]:
    return _active_sessions.setdefault(guild_id, {})


def _get_point_data(cfg: dict, user_id: int) -> dict:
    points: dict = cfg.setdefault("points", {})
    uid = str(user_id)
    if uid not in points:
        points[uid] = {"total_seconds": 0, "sessions": 0, "pauses": 0}
    return points[uid]


# ---------------------------------------------------------------------------
# Embeds de log - estilo referencia
# ---------------------------------------------------------------------------

def _log_footer(guild: discord.Guild, bot: Any) -> dict:
    icon_url = _panel_icon_url(bot)
    guild_icon = guild.icon.url if guild.icon else None
    return {
        "text": f"Powered by {guild.name}",
        "icon_url": guild_icon or icon_url,
    }


def _build_log_inicio(
    guild: discord.Guild,
    bot: Any,
    member: discord.Member,
    role: Optional[discord.Role],
    start_time: datetime.datetime,
) -> discord.Embed:
    embed = discord.Embed(
        title="Ponto iniciado",
        color=EMBED_COLOR,
        timestamp=start_time,
    )
    embed.add_field(
        name="Usuario:",
        value=f"Tag: {member.name}\nID: {member.id}",
        inline=True,
    )
    cargo_text = role.mention if role else "Nenhum cargo de ponto"
    embed.add_field(name="Cargo(s) de Ponto:", value=cargo_text, inline=False)
    embed.add_field(
        name="Inicio do Ponto:",
        value=discord.utils.format_dt(start_time, "R"),
        inline=False,
    )
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(**_log_footer(guild, bot))
    return embed


def _build_log_pausa(
    guild: discord.Guild,
    bot: Any,
    member: discord.Member,
    motivo: str,
    pause_time: datetime.datetime,
    start_time: datetime.datetime,
    elapsed_net: int,
) -> discord.Embed:
    embed = discord.Embed(
        title="Ponto pausado",
        color=EMBED_COLOR,
        timestamp=pause_time,
    )
    embed.add_field(
        name="Usuario:",
        value=f"Tag: {member.name}\nID: {member.id}",
        inline=True,
    )
    embed.add_field(
        name="Inicio do Ponto:",
        value=discord.utils.format_dt(start_time, "R"),
        inline=False,
    )
    embed.add_field(name="Tempo Trabalhado:", value=_fmt_seconds(elapsed_net), inline=True)
    embed.add_field(name="Motivo da Pausa:", value=motivo, inline=False)
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(**_log_footer(guild, bot))
    return embed


def _build_log_retomada(
    guild: discord.Guild,
    bot: Any,
    member: discord.Member,
    resume_time: datetime.datetime,
    pause_duration: int,
    start_time: datetime.datetime,
) -> discord.Embed:
    embed = discord.Embed(
        title="Ponto retomado",
        color=EMBED_COLOR,
        timestamp=resume_time,
    )
    embed.add_field(
        name="Usuario:",
        value=f"Tag: {member.name}\nID: {member.id}",
        inline=True,
    )
    embed.add_field(
        name="Inicio do Ponto:",
        value=discord.utils.format_dt(start_time, "R"),
        inline=False,
    )
    embed.add_field(name="Duracao da Pausa:", value=_fmt_seconds(pause_duration), inline=True)
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(**_log_footer(guild, bot))
    return embed


def _build_log_finalizacao(
    guild: discord.Guild,
    bot: Any,
    member: discord.Member,
    start_time: datetime.datetime,
    net_seconds: int,
    total_pause_seconds: int,
    pause_reasons: list[str],
    end_time: datetime.datetime,
) -> discord.Embed:
    embed = discord.Embed(
        title="Ponto Finalizado",
        color=EMBED_COLOR,
        timestamp=end_time,
    )
    embed.add_field(
        name="Usuario:",
        value=f"Tag: {member.name}\nID: {member.id}",
        inline=True,
    )
    embed.add_field(
        name="Inicio do Ponto:",
        value=discord.utils.format_dt(start_time, "R"),
        inline=False,
    )
    embed.add_field(name="Tempo Pausas:", value=_fmt_seconds(total_pause_seconds), inline=True)
    embed.add_field(name="Tempo Total:", value=_fmt_seconds(net_seconds), inline=True)
    if pause_reasons:
        embed.add_field(
            name="Motivos Pausas:",
            value="\n".join(f"- {r}" for r in pause_reasons),
            inline=False,
        )
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(**_log_footer(guild, bot))
    return embed


def _build_log_cancelamento(
    guild: discord.Guild,
    bot: Any,
    member: discord.Member,
    motivo: str,
    start_time: datetime.datetime,
    elapsed_net: int,
    total_pause_seconds: int,
    cancel_time: datetime.datetime,
    auto: bool = False,
) -> discord.Embed:
    embed = discord.Embed(
        title="Ponto Cancelado",
        color=EMBED_COLOR,
        timestamp=cancel_time,
    )
    embed.add_field(
        name="Usuario:",
        value=f"Tag: {member.name}\nID: {member.id}",
        inline=True,
    )
    embed.add_field(
        name="Inicio do Ponto:",
        value=discord.utils.format_dt(start_time, "R"),
        inline=False,
    )
    embed.add_field(name="Tempo Trabalhado:", value=_fmt_seconds(elapsed_net), inline=True)
    embed.add_field(name="Tempo Pausas:", value=_fmt_seconds(total_pause_seconds), inline=True)
    embed.add_field(name="Motivo:", value=motivo, inline=False)
    embed.add_field(
        name="Tipo:",
        value="Automatico (pausa excessiva)" if auto else "Manual",
        inline=False,
    )
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(**_log_footer(guild, bot))
    return embed


# ---------------------------------------------------------------------------
# Embed do canal de ponto ativo (painel do usuario)
# ---------------------------------------------------------------------------

def _build_active_point_embed(session: ActiveSession) -> discord.Embed:
    """
    Embed principal do canal de ponto.
    Quando pausado, exibe o estado de pausa claramente e oculta o tempo de inicio
    para nao confundir o usuario.
    """
    if session.is_paused:
        embed = discord.Embed(
            title=f"Ponto - {session.user.display_name}",
            description="Informacoes do ponto",
            color=EMBED_COLOR,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        embed.add_field(name="Membro", value=session.user.mention, inline=True)
        embed.add_field(name="Status", value="Pausado", inline=True)
        embed.add_field(
            name="Pausado desde",
            value=discord.utils.format_dt(session.pause_start, "R") if session.pause_start else "agora",
            inline=False,
        )
        embed.add_field(
            name="Tempo liquido ate pausa",
            value=_fmt_seconds(session.elapsed_net()),
            inline=True,
        )
        if session.pause_reasons:
            embed.add_field(
                name="Motivo da pausa",
                value=session.pause_reasons[-1],
                inline=False,
            )
    else:
        embed = discord.Embed(
            title=f"Ponto - {session.user.display_name}",
            description="Informacoes do ponto",
            color=EMBED_COLOR,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        embed.add_field(name="Membro", value=session.user.mention, inline=True)
        embed.add_field(name="Status", value="Ativo", inline=True)
        embed.add_field(
            name="Inicio do Ponto",
            value=discord.utils.format_dt(session.start_time, "R"),
            inline=False,
        )

    if session.user.display_avatar:
        embed.set_thumbnail(url=session.user.display_avatar.url)
    embed.set_footer(text="Use os botoes abaixo para gerenciar seu ponto")
    return embed


# ---------------------------------------------------------------------------
# Embeds do painel de configuracao
# ---------------------------------------------------------------------------

def _build_panel_embed(guild: discord.Guild, bot: Any, cfg: dict) -> discord.Embed:
    embed = discord.Embed(
        title=cfg.get("embed_title", "Bate Ponto"),
        description=cfg.get("embed_description", "Use o menu abaixo para gerenciar seu ponto."),
        color=EMBED_COLOR,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    icon_url = _panel_icon_url(bot)
    if icon_url:
        embed.set_author(name="Painel de Bate Ponto", icon_url=icon_url)
    if cfg.get("embed_thumbnail_url"):
        embed.set_thumbnail(url=cfg["embed_thumbnail_url"])
    if cfg.get("embed_image_url"):
        embed.set_image(url=cfg["embed_image_url"])
    guild_icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=guild.name, icon_url=guild_icon)
    return embed


def _build_config_panel_embed(guild: discord.Guild, bot: Any, cfg: dict) -> discord.Embed:
    embed = discord.Embed(
        color=EMBED_COLOR,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    icon_url = _panel_icon_url(bot)
    if icon_url:
        embed.set_author(name="Painel de Bate Ponto", icon_url=icon_url)
        embed.set_thumbnail(url=icon_url)
    else:
        embed.set_author(name="Painel de Bate Ponto - Nix")

    role_ids: list[int] = cfg.get("staff_role_ids", [])
    roles_text = ", ".join(f"<@&{rid}>" for rid in role_ids) if role_ids else "Nao definido"
    pause_duration = cfg.get("pause_duration_minutes", 15)
    enabled = cfg.get("enabled", False)
    status_text = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"

    embed.add_field(name="<:info:1513674628629794889> informações", value=(
        f"Status: **{status_text}**\n"
        f"Cargos autorizados: {roles_text}\n"
        f"Canal Embed: {_channel_text(guild, cfg.get('main_embed_channel_id'))}\n"
        f"Tempo Pausa: {pause_duration} minutos"
    ), inline=False)
    embed.add_field(name="<:info:1513674628629794889> Logs", value=(
        f"Inicio/Fim: {_channel_text(guild, cfg.get('point_logs_channel_id'))}\n"
        f"Pausas: {_channel_text(guild, cfg.get('pause_logs_channel_id'))}\n"
        f"Cancelados: {_channel_text(guild, cfg.get('cancel_logs_channel_id'))}"
    ), inline=False)
    embed.add_field(
        name="Observacoes",
        value="Confira comandos disponíveis e como configurar o sistema",
        inline=False,
    )
    guild_icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=guild.name, icon_url=guild_icon)
    return embed


# ---------------------------------------------------------------------------
# Dropdown da embed principal
# ---------------------------------------------------------------------------

class PontoDropdown(discord.ui.Select):
    def __init__(self) -> None:
        super().__init__(
            placeholder="Selecione uma opcao",
            custom_id="bate_ponto:main_dropdown",
            options=[
                discord.SelectOption(
                    label="Iniciar Ponto", 
                    value="iniciar", 
                    emoji="<:relogio:1513699337602072637>"
                ),
                discord.SelectOption(
                    label="Informacoes", 
                    value="informacoes", 
                    emoji="<:info1:1513699333332275403>"
                ),
                discord.SelectOption(
                    label="Ranking", 
                    value="ranking", 
                    emoji="<:trophy:1513699340420386857>"
                ),
            ],
            min_values=1,
            max_values=1,
        )
    async def callback(self, interaction: discord.Interaction) -> None:
        value = self.values[0]
        if value == "iniciar":
            await _handle_iniciar_ponto(interaction)
        elif value == "informacoes":
            await _handle_informacoes(interaction)
        elif value == "ranking":
            await _handle_ranking(interaction)


class PontoDropdownView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)
        self.add_item(PontoDropdown())


# ---------------------------------------------------------------------------
# Handlers do dropdown
# ---------------------------------------------------------------------------

async def _handle_iniciar_ponto(interaction: discord.Interaction) -> None:
    if not interaction.guild:
        await interaction.response.send_message("Apenas dentro de um servidor.", ephemeral=True)
        return

    bot: Any = interaction.client
    cfg = _cfg(bot, interaction.guild.id)

    if not cfg.get("enabled", False):
        await interaction.response.send_message(
            "O sistema de Bate Ponto esta desativado.", ephemeral=True
        )
        return

    member = interaction.user
    if not isinstance(member, discord.Member):
        await interaction.response.send_message("Erro ao obter dados do membro.", ephemeral=True)
        return

    if not _member_is_authorized(member, cfg):
        await interaction.response.send_message(
            "Voce nao tem um cargo autorizado para usar o ponto.", ephemeral=True
        )
        return

    sessions = _get_sessions(interaction.guild.id)
    if member.id in sessions:
        await interaction.response.send_message("Voce ja tem um ponto ativo!", ephemeral=True)
        return

    category_id = cfg.get("point_category_id")
    category = interaction.guild.get_channel(category_id) if category_id else None

    channel_name = f"ponto-{member.display_name.lower().replace(' ', '-')}"
    overwrites = {
        interaction.guild.default_role: discord.PermissionOverwrite(read_messages=False),
        member: discord.PermissionOverwrite(read_messages=True, send_messages=True),
        interaction.guild.me: discord.PermissionOverwrite(
            read_messages=True, send_messages=True, manage_messages=True
        ),
    }

    try:
        point_channel = await interaction.guild.create_text_channel(
            name=channel_name,
            category=category if isinstance(category, discord.CategoryChannel) else None,
            overwrites=overwrites,
            reason=f"Canal de ponto de {member.display_name}",
        )
    except discord.Forbidden:
        await interaction.response.send_message("Sem permissao para criar canais.", ephemeral=True)
        return

    now = datetime.datetime.now(datetime.timezone.utc)
    role = next((r for r in member.roles if r.id in cfg.get("staff_role_ids", [])), None)
    session = ActiveSession(user=member, channel=point_channel, start_time=now, role=role)
    sessions[member.id] = session

    pdata = _get_point_data(cfg, member.id)
    pdata["sessions"] = pdata.get("sessions", 0) + 1
    _save(bot)

    # Log de inicio
    log_ch = _resolve_channel(interaction.guild, cfg.get("point_logs_channel_id"))
    if log_ch and isinstance(log_ch, discord.TextChannel):
        try:
            await log_ch.send(
                embed=_build_log_inicio(interaction.guild, bot, member, role, now)
            )
        except Exception:
            pass

    # Embed ativa no canal de ponto
    embed = _build_active_point_embed(session)
    view = ActivePointView(session)
    try:
        msg = await point_channel.send(embed=embed, view=view)
        session.active_embed_msg = msg
        session.last_messages.append(msg)
    except Exception:
        pass

    await interaction.response.send_message(
        f"Ponto iniciado! Acesse seu canal: {point_channel.mention}",
        ephemeral=True,
    )


async def _handle_informacoes(interaction: discord.Interaction) -> None:
    if not interaction.guild:
        await interaction.response.send_message("Apenas dentro de um servidor.", ephemeral=True)
        return
    bot: Any = interaction.client
    cfg = _cfg(bot, interaction.guild.id)
    member = interaction.user
    if not isinstance(member, discord.Member):
        return

    pdata = _get_point_data(cfg, member.id)
    sessions = _get_sessions(interaction.guild.id)
    active = sessions.get(member.id)

    embed = discord.Embed(
        title="Suas Informacoes de Ponto",
        color=EMBED_COLOR,
    )
    embed.add_field(name="Membro", value=member.mention, inline=True)
    embed.add_field(
        name="Total Acumulado",
        value=_fmt_seconds(pdata.get("total_seconds", 0)),
        inline=True,
    )
    embed.add_field(name="Sessoes", value=str(pdata.get("sessions", 0)), inline=True)
    embed.add_field(name="Pausas", value=str(pdata.get("pauses", 0)), inline=True)
    if active:
        embed.add_field(
            name="Ponto Ativo",
            value=f"Sim - {active.format_duration(active.elapsed_net())} liquidos",
            inline=False,
        )
    else:
        embed.add_field(name="Ponto Ativo", value="Nao", inline=False)
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def _handle_ranking(interaction: discord.Interaction) -> None:
    if not interaction.guild:
        await interaction.response.send_message("Apenas dentro de um servidor.", ephemeral=True)
        return
    bot: Any = interaction.client
    cfg = _cfg(bot, interaction.guild.id)
    points: dict = cfg.get("points", {})

    sorted_pts = sorted(
        points.items(), key=lambda x: x[1].get("total_seconds", 0), reverse=True
    )
    top = sorted_pts[:10]

    embed = discord.Embed(title="Ranking de Ponto", color=EMBED_COLOR)
    if not top:
        embed.description = "Nenhum dado registrado ainda."
    else:
        lines = []
        medals = ["1.", "2.", "3."]
        for i, (uid, data) in enumerate(top):
            medal = medals[i] if i < 3 else f"{i + 1}."
            m = interaction.guild.get_member(int(uid))
            name = m.display_name if m else f"ID:{uid}"
            lines.append(f"{medal} {name} - {_fmt_seconds(data.get('total_seconds', 0))}")
        embed.description = "\n".join(lines)
    await interaction.response.send_message(embed=embed, ephemeral=True)


# ---------------------------------------------------------------------------
# View do ponto ativo
# ---------------------------------------------------------------------------

class ActivePointView(discord.ui.View):
    def __init__(self, session: ActiveSession) -> None:
        super().__init__(timeout=None)
        self.session = session

    def _can_interact(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.session.user.id:
            return True
        if isinstance(interaction.user, discord.Member):
            return interaction.user.guild_permissions.administrator
        return False

    @discord.ui.button(
        label="Finalizar",
        style=discord.ButtonStyle.success,
        custom_id="ap:finalizar",
    )
    async def finalizar(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not self._can_interact(interaction):
            await interaction.response.send_message(
                "Apenas o dono do ponto ou um administrador pode fazer isso.",
                ephemeral=True,
            )
            return
        await _finalizar_ponto(interaction, self.session)

    @discord.ui.button(
        label="Pausar",
        style=discord.ButtonStyle.primary,
        custom_id="ap:pausar",
    )
    async def pausar(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not self._can_interact(interaction):
            await interaction.response.send_message(
                "Apenas o dono do ponto ou um administrador pode fazer isso.",
                ephemeral=True,
            )
            return
        if self.session.is_paused:
            await _retomar_ponto(interaction, self.session)
        else:
            await _pausar_ponto(interaction, self.session)

    @discord.ui.button(
        label="Cancelar",
        style=discord.ButtonStyle.danger,
        custom_id="ap:cancelar",
    )
    async def cancelar(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not self._can_interact(interaction):
            await interaction.response.send_message(
                "Apenas o dono do ponto ou um administrador pode fazer isso.",
                ephemeral=True,
            )
            return
        await _solicitar_motivo(interaction, self.session, action="cancelar")


# ---------------------------------------------------------------------------
# Acoes do ponto
# ---------------------------------------------------------------------------

async def _pausar_ponto(interaction: discord.Interaction, session: ActiveSession) -> None:
    """Pede motivo da pausa, registra, edita a embed ativa para estado pausado."""
    await interaction.response.defer(ephemeral=True)
    bot: Any = interaction.client
    cfg = _cfg(bot, interaction.guild.id)
    pause_minutes = cfg.get("pause_duration_minutes", 15)

    ask_embed = discord.Embed(
        description=(
            f"{session.user.mention}, qual o motivo da pausa?\n\n"
            "Digite o motivo abaixo ou `cancelar` para abortar."
        ),
        color=EMBED_COLOR,
    )
    ask_msg = await session.channel.send(embed=ask_embed)

    def check(m: discord.Message) -> bool:
        return m.author.id == interaction.user.id and m.channel.id == session.channel.id

    try:
        reply = await bot.wait_for("message", check=check, timeout=60.0)
    except asyncio.TimeoutError:
        try:
            await ask_msg.delete()
        except Exception:
            pass
        await session.channel.send("Tempo esgotado. Pausa cancelada.", delete_after=5)
        return

    try:
        await reply.delete()
    except Exception:
        pass

    if reply.content.strip().lower() == "cancelar":
        try:
            await ask_msg.delete()
        except Exception:
            pass
        await session.channel.send("Pausa cancelada.", delete_after=5)
        return

    motivo = reply.content.strip() or "Sem motivo"
    now = datetime.datetime.now(datetime.timezone.utc)
    elapsed_before_pause = session.elapsed_net()

    session.is_paused = True
    session.pause_start = now
    session.pause_reasons.append(motivo)

    pdata = _get_point_data(cfg, session.user.id)
    pdata["pauses"] = pdata.get("pauses", 0) + 1
    _save(bot)

    # Log de pausa
    pause_log_ch = _resolve_channel(interaction.guild, cfg.get("pause_logs_channel_id"))
    if pause_log_ch and isinstance(pause_log_ch, discord.TextChannel):
        try:
            await pause_log_ch.send(
                embed=_build_log_pausa(
                    interaction.guild, bot, session.user,
                    motivo, now, session.start_time, elapsed_before_pause,
                )
            )
        except Exception:
            pass

    # Deletar a embed de pergunta
    try:
        await ask_msg.delete()
    except Exception:
        pass

    # Editar a embed ativa para refletir estado pausado
    # Se conseguir editar, mantemos a mesma mensagem; caso contrario, reenviamos
    updated_embed = _build_active_point_embed(session)
    if session.active_embed_msg:
        try:
            await session.active_embed_msg.edit(
                embed=updated_embed,
                view=ActivePointView(session),
            )
        except Exception:
            # Mensagem nao existe mais, reenvia
            try:
                new_msg = await session.channel.send(
                    embed=updated_embed, view=ActivePointView(session)
                )
                session.active_embed_msg = new_msg
            except Exception:
                pass
    else:
        try:
            new_msg = await session.channel.send(
                embed=updated_embed, view=ActivePointView(session)
            )
            session.active_embed_msg = new_msg
        except Exception:
            pass

    # Watchdog de pausa
    if session.pause_task:
        session.pause_task.cancel()
    session.pause_task = asyncio.create_task(
        _pause_watchdog(interaction.guild, session, pause_minutes, bot)
    )


async def _pause_watchdog(
    guild: discord.Guild,
    session: ActiveSession,
    max_minutes: int,
    bot: Any,
) -> None:
    """Avisa antes do limite e cancela automaticamente se nao retomado."""
    total_secs = max_minutes * 60
    warn_secs = total_secs - 60 if total_secs > 60 else total_secs // 2

    await asyncio.sleep(warn_secs)

    if not session.is_paused:
        return

    warn_embed = discord.Embed(
        description=(
            f"{session.user.mention}, falta 1 minuto para o cancelamento automatico "
            "do seu ponto por pausa excessiva!"
        ),
        color=EMBED_COLOR,
    )
    try:
        warn_msg = await session.channel.send(embed=warn_embed)
        session.last_messages.append(warn_msg)
    except Exception:
        pass

    await asyncio.sleep(60)

    if not session.is_paused:
        return

    await _cancelar_ponto(
        guild, session, bot,
        motivo="Pausa excedida automaticamente",
        auto=True,
    )


async def _retomar_ponto(interaction: discord.Interaction, session: ActiveSession) -> None:
    if not session.is_paused:
        await interaction.response.send_message("O ponto nao esta pausado.", ephemeral=True)
        return

    now = datetime.datetime.now(datetime.timezone.utc)
    pause_duration = 0
    if session.pause_start:
        pause_duration = int((now - session.pause_start).total_seconds())
        session.total_pause_seconds += pause_duration
    session.is_paused = False
    session.pause_start = None

    if session.pause_task:
        session.pause_task.cancel()
        session.pause_task = None

    bot: Any = interaction.client
    cfg = _cfg(bot, interaction.guild.id)

    # Log de retomada
    pause_log_ch = _resolve_channel(interaction.guild, cfg.get("pause_logs_channel_id"))
    if pause_log_ch and isinstance(pause_log_ch, discord.TextChannel):
        try:
            await pause_log_ch.send(
                embed=_build_log_retomada(
                    interaction.guild, bot, session.user,
                    now, pause_duration, session.start_time,
                )
            )
        except Exception:
            pass

    # Limpar mensagens auxiliares de pausa (avisos, etc.)
    for msg in session.last_messages:
        if msg != session.active_embed_msg:
            asyncio.create_task(_safe_delete_after(msg, 1))
    session.last_messages = [session.active_embed_msg] if session.active_embed_msg else []

    # Editar a embed ativa para refletir estado ativo novamente
    updated_embed = _build_active_point_embed(session)
    if session.active_embed_msg:
        try:
            await session.active_embed_msg.edit(
                embed=updated_embed,
                view=ActivePointView(session),
            )
        except Exception:
            try:
                new_msg = await session.channel.send(
                    embed=updated_embed, view=ActivePointView(session)
                )
                session.active_embed_msg = new_msg
                session.last_messages = [new_msg]
            except Exception:
                pass
    else:
        try:
            new_msg = await session.channel.send(
                embed=updated_embed, view=ActivePointView(session)
            )
            session.active_embed_msg = new_msg
            session.last_messages = [new_msg]
        except Exception:
            pass

    await interaction.response.send_message("Ponto retomado!", ephemeral=True)


async def _solicitar_motivo(
    interaction: discord.Interaction,
    session: ActiveSession,
    action: str,
) -> None:
    await interaction.response.defer(ephemeral=True)
    bot: Any = interaction.client

    ask_embed = discord.Embed(
        description=(
            f"Qual o motivo para **{'cancelar' if action == 'cancelar' else 'finalizar'}** o ponto?\n"
            "Digite o motivo ou `cancelar` para abortar."
        ),
        color=EMBED_COLOR,
    )
    ask_msg = await session.channel.send(embed=ask_embed)

    def check(m: discord.Message) -> bool:
        return m.author.id == interaction.user.id and m.channel.id == session.channel.id

    try:
        reply = await bot.wait_for("message", check=check, timeout=60.0)
    except asyncio.TimeoutError:
        try:
            await ask_msg.delete()
        except Exception:
            pass
        await session.channel.send("Tempo esgotado.", delete_after=5)
        return

    try:
        await reply.delete()
    except Exception:
        pass

    if reply.content.strip().lower() == "cancelar":
        try:
            await ask_msg.delete()
        except Exception:
            pass
        await session.channel.send("Operacao cancelada.", delete_after=5)
        return

    motivo = reply.content.strip() or "Sem motivo"
    try:
        await ask_msg.delete()
    except Exception:
        pass

    if action == "cancelar":
        await _cancelar_ponto(interaction.guild, session, bot, motivo=motivo, auto=False)
    else:
        await _finalizar_ponto_direto(interaction.guild, session, bot)


async def _finalizar_ponto(interaction: discord.Interaction, session: ActiveSession) -> None:
    await interaction.response.defer(ephemeral=True)
    bot: Any = interaction.client
    await _finalizar_ponto_direto(interaction.guild, session, bot)


async def _finalizar_ponto_direto(
    guild: discord.Guild,
    session: ActiveSession,
    bot: Any,
) -> None:
    now = datetime.datetime.now(datetime.timezone.utc)

    if session.is_paused and session.pause_start:
        session.total_pause_seconds += int((now - session.pause_start).total_seconds())
        session.is_paused = False

    if session.pause_task:
        session.pause_task.cancel()
        session.pause_task = None

    cfg = _cfg(bot, guild.id)
    net_seconds = session.elapsed_net()
    pdata = _get_point_data(cfg, session.user.id)
    pdata["total_seconds"] = pdata.get("total_seconds", 0) + net_seconds
    _save(bot)

    sessions = _get_sessions(guild.id)
    sessions.pop(session.user.id, None)

    # Log de finalizacao
    log_ch = _resolve_channel(guild, cfg.get("point_logs_channel_id"))
    if log_ch and isinstance(log_ch, discord.TextChannel):
        try:
            await log_ch.send(
                embed=_build_log_finalizacao(
                    guild, bot, session.user,
                    session.start_time,
                    net_seconds,
                    session.total_pause_seconds,
                    session.pause_reasons,
                    now,
                )
            )
        except Exception:
            pass

    # Mensagem final e delecao do canal
    try:
        await session.channel.send(
            embed=discord.Embed(
                description=(
                    f"Ponto finalizado!\n"
                    f"**Tempo liquido:** {_fmt_seconds(net_seconds)}\n"
                    f"**Tempo em pausa:** {_fmt_seconds(session.total_pause_seconds)}\n\n"
                    
                ),
                color=EMBED_COLOR,
            )
        )
    except Exception:
        pass

    await asyncio.sleep(10)
    try:
        await session.channel.delete(reason="Ponto finalizado")
    except Exception:
        pass


async def _cancelar_ponto(
    guild: discord.Guild,
    session: ActiveSession,
    bot: Any,
    motivo: str = "N/A",
    auto: bool = False,
) -> None:
    now = datetime.datetime.now(datetime.timezone.utc)

    if session.pause_task:
        session.pause_task.cancel()
        session.pause_task = None

    current_pause = session.current_pause_seconds()
    total_pause = session.total_pause_seconds + current_pause
    elapsed = session.elapsed_net()

    cfg = _cfg(bot, guild.id)
    sessions = _get_sessions(guild.id)
    sessions.pop(session.user.id, None)

    # Log de cancelamento
    cancel_ch = _resolve_channel(guild, cfg.get("cancel_logs_channel_id"))
    if cancel_ch and isinstance(cancel_ch, discord.TextChannel):
        try:
            await cancel_ch.send(
                embed=_build_log_cancelamento(
                    guild, bot, session.user,
                    motivo, session.start_time,
                    elapsed, total_pause, now, auto=auto,
                )
            )
        except Exception:
            pass

    # Tambem no canal de logs geral se for diferente
    log_ch = _resolve_channel(guild, cfg.get("point_logs_channel_id"))
    if log_ch and isinstance(log_ch, discord.TextChannel) and log_ch != cancel_ch:
        try:
            await log_ch.send(
                embed=_build_log_cancelamento(
                    guild, bot, session.user,
                    motivo, session.start_time,
                    elapsed, total_pause, now, auto=auto,
                )
            )
        except Exception:
            pass

    try:
        await session.channel.send(
            embed=discord.Embed(
                description=(
                    f"Ponto cancelado.\n"
                    f"**Motivo:** {motivo}\n"
                    f"**Tempo trabalhado:** {_fmt_seconds(elapsed)}\n\n"
                    "Este canal sera deletado em 10 segundos."
                ),
                color=EMBED_COLOR,
            )
        )
    except Exception:
        pass

    await asyncio.sleep(10)
    try:
        await session.channel.delete(reason="Ponto cancelado")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Modais de configuracao
# ---------------------------------------------------------------------------

class ChannelConfigModal(discord.ui.Modal):
    def __init__(
        self, bot: Any, guild: discord.Guild, owner_id: Optional[int] = None
    ) -> None:
        super().__init__(title="Definir Canais")
        self.bot = bot
        self.guild = guild
        self.owner_id = owner_id

        self.main_embed_channel = discord.ui.TextInput(
            label="ID DO CANAL DA EMBED PRINCIPAL",
            placeholder="Ex: 123456789012345678",
            required=True,
            max_length=30,
        )
        self.point_logs_channel = discord.ui.TextInput(
            label="ID DOS LOGS DE INICIO/FIM",
            placeholder="Ex: 123456789012345678",
            required=True,
            max_length=30,
        )
        self.pause_logs_channel = discord.ui.TextInput(
            label="ID DOS LOGS DE PAUSAS",
            placeholder="Ex: 123456789012345678",
            required=True,
            max_length=30,
        )
        self.cancel_logs_channel = discord.ui.TextInput(
            label="ID DOS LOGS DE CANCELAMENTOS",
            placeholder="Ex: 123456789012345678",
            required=True,
            max_length=30,
        )
        for item in [
            self.main_embed_channel,
            self.point_logs_channel,
            self.pause_logs_channel,
            self.cancel_logs_channel,
        ]:
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        ids = {
            "main_embed_channel_id": _parse_channel_id(str(self.main_embed_channel.value)),
            "point_logs_channel_id": _parse_channel_id(str(self.point_logs_channel.value)),
            "pause_logs_channel_id": _parse_channel_id(str(self.pause_logs_channel.value)),
            "cancel_logs_channel_id": _parse_channel_id(str(self.cancel_logs_channel.value)),
        }
        for name, val in ids.items():
            if val is None:
                await interaction.response.send_message(
                    f"ID invalido para: {name}", ephemeral=True
                )
                return
        cfg = _cfg(self.bot, self.guild.id)
        cfg.update(ids)
        _save(self.bot)
        await interaction.response.send_message(
            "Canais configurados com sucesso.", ephemeral=True
        )


class EmbedConfigModal(discord.ui.Modal):
    def __init__(self, bot: Any, owner_id: Optional[int] = None) -> None:
        super().__init__(title="Configurar Embed")
        self.bot = bot
        self.owner_id = owner_id

        self.embed_title = discord.ui.TextInput(
            label="TITULO DA EMBED",
            placeholder="Ex: Bate Ponto",
            required=True,
            max_length=100,
        )
        self.embed_description = discord.ui.TextInput(
            label="DESCRICAO",
            style=discord.TextStyle.paragraph,
            placeholder="Texto da embed...",
            required=True,
            max_length=500,
        )
        self.embed_image = discord.ui.TextInput(
            label="URL DA IMAGEM PRINCIPAL (opcional)",
            placeholder="https://...",
            required=False,
            max_length=300,
        )
        self.embed_thumbnail = discord.ui.TextInput(
            label="URL DA IMAGEM DE CANTO (opcional)",
            placeholder="https://...",
            required=False,
            max_length=300,
        )
        for item in [
            self.embed_title,
            self.embed_description,
            self.embed_image,
            self.embed_thumbnail,
        ]:
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Apenas em servidores.", ephemeral=True)
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["embed_title"] = str(self.embed_title.value).strip()
        cfg["embed_description"] = str(self.embed_description.value).strip()
        img = str(self.embed_image.value).strip()
        thumb = str(self.embed_thumbnail.value).strip()
        cfg["embed_image_url"] = img if img.startswith("http") else None
        cfg["embed_thumbnail_url"] = thumb if thumb.startswith("http") else None
        _save(self.bot)
        await interaction.response.send_message(
            "Embed configurada com sucesso.", ephemeral=True
        )


class ResetConfirmModal(discord.ui.Modal):
    def __init__(self, bot: Any, owner_id: Optional[int] = None) -> None:
        super().__init__(title="Confirmar Reset")
        self.bot = bot
        self.owner_id = owner_id
        self.confirm = discord.ui.TextInput(
            label='DIGITE "RESETAR" PARA CONFIRMAR',
            placeholder="RESETAR",
            required=True,
            max_length=10,
        )
        self.add_item(self.confirm)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        if str(self.confirm.value).strip().upper() != "RESETAR":
            await interaction.response.send_message(
                "Reset cancelado. Texto incorreto.", ephemeral=True
            )
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        for key, value in DEFAULTS.items():
            cfg[key] = value
        _save(self.bot)
        await interaction.response.send_message(
            "Todas as configuracoes do Bate Ponto foram resetadas.", ephemeral=True
        )


# ---------------------------------------------------------------------------
# ConfigView principal
# ---------------------------------------------------------------------------

class ConfigView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.owner_id = owner_id

    def _check_owner(self, interaction: discord.Interaction) -> bool:
        return not self.owner_id or interaction.user.id == self.owner_id

    async def _owner_only(self, interaction: discord.Interaction) -> bool:
        if not self._check_owner(interaction):
            await interaction.response.send_message(
                "Apenas o dono desta configuracao pode fazer isso.", ephemeral=True
            )
            return False
        return True

    # Row 0
    @discord.ui.button(
        label="Definir Canais",
        style=discord.ButtonStyle.primary,
        custom_id="cfg:definir_canais",
    )
    async def definir_canais(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not interaction.guild or not await self._owner_only(interaction):
            return
        await interaction.response.send_modal(
            ChannelConfigModal(self.bot, interaction.guild, owner_id=self.owner_id)
        )

    @discord.ui.button(
        label="Listar Cargos",
        style=discord.ButtonStyle.primary,
        custom_id="cfg:listar_cargos",
    )
    async def listar_cargos(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not interaction.guild or not await self._owner_only(interaction):
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        role_ids: list[int] = cfg.get("staff_role_ids", [])

        if not role_ids:
            embed = discord.Embed(
                title="Cargos Autorizados",
                description=(
                    "Nenhum cargo configurado ainda.\n"
                    "Envie `@cargo` no chat para adicionar, ou `remover @cargo` para remover."
                ),
                color=EMBED_COLOR,
            )
        else:
            lines = []
            for rid in role_ids:
                role = interaction.guild.get_role(rid)
                if role:
                    lines.append(f"- {role.mention} (`{rid}`)")
                else:
                    lines.append(f"- ID `{rid}` (cargo nao encontrado)")
            embed = discord.Embed(
                title="Cargos Autorizados",
                description="\n".join(lines),
                color=EMBED_COLOR,
            )
            embed.set_footer(text="Para adicionar: @cargo | Para remover: remover @cargo")

        await interaction.response.send_message(embed=embed, ephemeral=True)
        await _wait_role_management(interaction, self.bot, cfg)

    @discord.ui.button(
        label="Tempo Pausa",
        style=discord.ButtonStyle.primary,
        custom_id="cfg:tempo_pausa",
    )
    async def tempo_pausa(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self._owner_only(interaction):
            return
        await interaction.response.defer(ephemeral=True)

        ask_embed = discord.Embed(
            description=(
                "Envie no chat o tempo maximo (em numeros) que o membro podera ficar em pausa "
                "(o tempo sera considerado em minutos).\n\n"
                f"Minimo: **{MIN_PAUSE_MINUTES} min** | Maximo: **{MAX_PAUSE_MINUTES} min** | Padrao: **15 min**\n\n"
                "Ou digite `cancelar` para cancelar a operacao!"
            ),
            color=EMBED_COLOR,
        )
        if interaction.guild:
            guild_icon = interaction.guild.icon.url if interaction.guild.icon else None
            ask_embed.set_footer(text=interaction.guild.name, icon_url=guild_icon)

        msg = await interaction.followup.send(embed=ask_embed, ephemeral=False)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            reply = await self.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            try:
                await msg.delete()
            except Exception:
                pass
            return

        try:
            await reply.delete()
            await msg.delete()
        except Exception:
            pass

        if reply.content.strip().lower() == "cancelar":
            return

        raw = reply.content.strip()
        if not raw.isdigit():
            await interaction.channel.send(
                "Por favor, envie apenas um numero.", delete_after=5
            )
            return

        minutes = int(raw)
        if minutes < MIN_PAUSE_MINUTES:
            await interaction.channel.send(
                f"O tempo minimo e {MIN_PAUSE_MINUTES} minutos.", delete_after=5
            )
            return
        if minutes > MAX_PAUSE_MINUTES:
            await interaction.channel.send(
                f"O tempo maximo e {MAX_PAUSE_MINUTES} minutos.", delete_after=5
            )
            return

        if interaction.guild:
            cfg = _cfg(self.bot, interaction.guild.id)
            cfg["pause_duration_minutes"] = minutes
            _save(self.bot)

        await interaction.channel.send(
            f"Tempo de pausa definido para **{minutes} minuto(s)**.", delete_after=5
        )

    # Row 1
    @discord.ui.button(
        label="Configurar Embed",
        style=discord.ButtonStyle.success,
        custom_id="cfg:configurar_embed",
        row=1,
    )
    async def configurar_embed(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not interaction.guild or not await self._owner_only(interaction):
            return
        await interaction.response.send_modal(
            EmbedConfigModal(self.bot, owner_id=self.owner_id)
        )

    @discord.ui.button(
        label="Enviar Embed",
        style=discord.ButtonStyle.success,
        custom_id="cfg:enviar_embed",
        row=1,
    )
    async def enviar_embed(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not interaction.guild or not await self._owner_only(interaction):
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        channel_id = cfg.get("main_embed_channel_id")
        channel = _resolve_channel(interaction.guild, channel_id)

        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "Configure o canal da embed primeiro em **Definir Canais**.", ephemeral=True
            )
            return

        embed = _build_panel_embed(interaction.guild, self.bot, cfg)
        view = PontoDropdownView()

        try:
            msg = await channel.send(embed=embed, view=view)
            cfg["main_embed_message_id"] = msg.id
            _save(self.bot)
            await interaction.response.send_message(
                f"Embed enviada para {channel.mention}.", ephemeral=True
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                f"Sem permissao para enviar em {channel.mention}.", ephemeral=True
            )

    @discord.ui.button(
        label="Gerenciar Pontos",
        style=discord.ButtonStyle.success,
        custom_id="cfg:gerenciar_pontos",
        row=1,
    )
    async def gerenciar_pontos(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not interaction.guild or not await self._owner_only(interaction):
            return
        await _show_gerenciar_pontos(interaction, self.bot)

    # Row 2
    @discord.ui.button(
        label="Ativar/Desativar",
        style=discord.ButtonStyle.secondary,
        custom_id="cfg:toggle_enabled",
        row=2,
    )
    async def toggle_enabled(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not interaction.guild or not await self._owner_only(interaction):
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        current = cfg.get("enabled", False)
        cfg["enabled"] = not current
        _save(self.bot)
        estado = "**ativado**" if cfg["enabled"] else "**desativado**"
        await interaction.response.send_message(
            f"Sistema de Bate Ponto {estado} com sucesso.", ephemeral=True
        )

    @discord.ui.button(
        label="Resetar Tudo",
        style=discord.ButtonStyle.danger,
        custom_id="cfg:resetar_tudo",
        row=2,
    )
    async def resetar_tudo(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self._owner_only(interaction):
            return
        await interaction.response.send_modal(
            ResetConfirmModal(self.bot, owner_id=self.owner_id)
        )


# ---------------------------------------------------------------------------
# Gerenciamento de cargos via chat
# ---------------------------------------------------------------------------

async def _wait_role_management(
    interaction: discord.Interaction, bot: Any, cfg: dict
) -> None:
    def check(m: discord.Message) -> bool:
        return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

    try:
        reply = await bot.wait_for("message", check=check, timeout=30.0)
    except asyncio.TimeoutError:
        return

    content = reply.content.strip()

    if content.lower().startswith("remover"):
        match = re.search(r"<@&(\d+)>|(\d{5,30})", content)
        if match:
            role_id = int(match.group(1) or match.group(2))
            role_ids: list = cfg.setdefault("staff_role_ids", [])
            if role_id in role_ids:
                role_ids.remove(role_id)
                bot.save_guild_config()
                await reply.reply(f"Cargo `{role_id}` removido.", delete_after=5)
            else:
                await reply.reply("Cargo nao encontrado na lista.", delete_after=5)
        try:
            await reply.delete()
        except Exception:
            pass
        return

    match = re.search(r"<@&(\d+)>|(\d{5,30})", content)
    if match:
        role_id = int(match.group(1) or match.group(2))
        role_ids = cfg.setdefault("staff_role_ids", [])
        if role_id not in role_ids:
            role_ids.append(role_id)
            bot.save_guild_config()
            await reply.reply(f"Cargo `{role_id}` adicionado.", delete_after=5)
        else:
            await reply.reply("Esse cargo ja esta na lista.", delete_after=5)
    try:
        await reply.delete()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Gerenciar Pontos (painel admin)
# ---------------------------------------------------------------------------

async def _show_gerenciar_pontos(interaction: discord.Interaction, bot: Any) -> None:
    cfg = _cfg(bot, interaction.guild.id)
    embed = discord.Embed(
        title="Gerenciamento de Pontos - Nix",
        color=EMBED_COLOR,
    )
    embed.add_field(name="Gerenciando", value="Ninguem", inline=False)
    embed.add_field(
        name="Observacoes",
        value=(
            "Aqui voce podera gerenciar o tempo do ponto dos membros.\n"
            "**Reset Geral** reseta informacoes de ponto de todos os membros!"
        ),
        inline=False,
    )
    icon_url = _panel_icon_url(bot)
    if icon_url:
        embed.set_thumbnail(url=icon_url)
    guild_icon = interaction.guild.icon.url if interaction.guild.icon else None
    embed.set_footer(text=interaction.guild.name, icon_url=guild_icon)

    view = GerenciarPontosView(bot, interaction.user.id, cfg)
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class GerenciarPontosView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, cfg: dict) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.cfg = cfg
        self.selected_member: Optional[discord.Member] = None

    @discord.ui.button(
        label="Voltar", style=discord.ButtonStyle.secondary, custom_id="gp:voltar"
    )
    async def voltar(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.user.id != self.owner_id:
            return
        await interaction.response.defer(ephemeral=True)

    @discord.ui.button(
        label="Gerenciar Membro",
        style=discord.ButtonStyle.primary,
        custom_id="gp:gerenciar_membro",
    )
    async def gerenciar_membro(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.user.id != self.owner_id:
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(
            "Mencione o membro que deseja gerenciar (ex: `@Usuario`):", ephemeral=False
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            reply = await self.bot.wait_for("message", check=check, timeout=30.0)
        except asyncio.TimeoutError:
            return
        try:
            await reply.delete()
        except Exception:
            pass

        if reply.mentions:
            member = reply.mentions[0]
            if not isinstance(member, discord.Member):
                return
            self.selected_member = member
            pdata = _get_point_data(self.cfg, member.id)
            await interaction.channel.send(
                embed=discord.Embed(
                    description=(
                        f"Gerenciando: {member.mention}\n"
                        f"Tempo acumulado: **{_fmt_seconds(pdata.get('total_seconds', 0))}**"
                    ),
                    color=EMBED_COLOR,
                ),
                delete_after=10,
            )

    @discord.ui.button(
        label="Adicionar Tempo",
        style=discord.ButtonStyle.success,
        custom_id="gp:adicionar_tempo",
    )
    async def adicionar_tempo(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.user.id != self.owner_id:
            try:
                await interaction.response.send_message(
                    "Voce nao pode usar esse botao.", ephemeral=True
                )
            except (discord.NotFound, discord.HTTPException):
                pass
            return
        if not self.selected_member:
            try:
                await interaction.response.send_message(
                    "Selecione um membro primeiro.", ephemeral=True
                )
            except (discord.NotFound, discord.HTTPException):
                pass
            return
        try:
            await interaction.response.send_message(
                "Quanto tempo deseja adicionar? (ex: `5m`, `1h`, `30s`)", ephemeral=True
            )
        except discord.NotFound:
            return
        except discord.HTTPException:
            return

        try:
            seconds = await _wait_time_input(interaction, self.bot)
        except asyncio.TimeoutError:
            try:
                await interaction.followup.send("Tempo esgotado. Tente novamente.", ephemeral=True)
            except (discord.NotFound, discord.HTTPException):
                pass
            return
        except Exception:
            try:
                await interaction.followup.send(
                    "Ocorreu um erro ao aguardar o tempo.", ephemeral=True
                )
            except (discord.NotFound, discord.HTTPException):
                pass
            return

        if not seconds:
            try:
                await interaction.followup.send(
                    "Tempo invalido ou operacao cancelada.", ephemeral=True
                )
            except (discord.NotFound, discord.HTTPException):
                pass
            return

        try:
            pdata = _get_point_data(self.cfg, self.selected_member.id)
            pdata["total_seconds"] = int(pdata.get("total_seconds", 0)) + int(seconds)
            _save(self.bot)
        except Exception:
            try:
                await interaction.followup.send(
                    "Nao foi possivel salvar a alteracao.", ephemeral=True
                )
            except (discord.NotFound, discord.HTTPException):
                pass
            return

        try:
            if interaction.channel:
                await interaction.channel.send(
                    f"Adicionado **{_fmt_seconds(seconds)}** ao ponto de {self.selected_member.mention}. "
                    f"Total: **{_fmt_seconds(pdata['total_seconds'])}**",
                    delete_after=8,
                )
        except (discord.NotFound, discord.HTTPException):
            pass

        try:
            await interaction.followup.send("Tempo adicionado com sucesso.", ephemeral=True)
        except (discord.NotFound, discord.HTTPException):
            pass

    @discord.ui.button(
        label="Remover Tempo",
        style=discord.ButtonStyle.danger,
        custom_id="gp:remover_tempo",
    )
    async def remover_tempo(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.user.id != self.owner_id:
            return
        if not self.selected_member:
            await interaction.response.send_message("Selecione um membro primeiro.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(
            "Quanto tempo deseja remover? (ex: `5m`, `1h`, `30s`)", ephemeral=False
        )
        seconds = await _wait_time_input(interaction, self.bot)
        if seconds:
            pdata = _get_point_data(self.cfg, self.selected_member.id)
            pdata["total_seconds"] = max(0, pdata.get("total_seconds", 0) - seconds)
            _save(self.bot)
            await interaction.channel.send(
                f"Removido **{_fmt_seconds(seconds)}** do ponto de {self.selected_member.mention}. "
                f"Total: **{_fmt_seconds(pdata['total_seconds'])}**",
                delete_after=8,
            )

    @discord.ui.button(
        label="Resetar Membro",
        style=discord.ButtonStyle.danger,
        custom_id="gp:resetar_membro",
        row=1,
    )
    async def resetar_membro(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.user.id != self.owner_id:
            return
        if not self.selected_member:
            await interaction.response.send_message("Selecione um membro primeiro.", ephemeral=True)
            return
        points: dict = self.cfg.setdefault("points", {})
        uid = str(self.selected_member.id)
        points[uid] = {"total_seconds": 0, "sessions": 0, "pauses": 0}
        _save(self.bot)
        await interaction.response.send_message(
            f"Dados de {self.selected_member.mention} resetados.", ephemeral=True
        )

    @discord.ui.button(
        label="Reset Geral",
        style=discord.ButtonStyle.danger,
        custom_id="gp:reset_geral",
        row=1,
    )
    async def reset_geral(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.user.id != self.owner_id:
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(
            "ATENCAO! Isso vai apagar os dados de ponto de TODOS os membros. "
            "Digite `CONFIRMAR RESET GERAL` para prosseguir.",
            ephemeral=False,
        )

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            reply = await self.bot.wait_for("message", check=check, timeout=30.0)
        except asyncio.TimeoutError:
            return
        try:
            await reply.delete()
        except Exception:
            pass

        if reply.content.strip().upper() == "CONFIRMAR RESET GERAL":
            self.cfg["points"] = {}
            _save(self.bot)
            await interaction.channel.send(
                "Reset geral realizado. Todos os dados foram apagados.", delete_after=8
            )
        else:
            await interaction.channel.send("Reset cancelado.", delete_after=5)


async def _wait_time_input(interaction: discord.Interaction, bot: Any) -> Optional[int]:
    def check(m: discord.Message) -> bool:
        return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

    try:
        reply = await bot.wait_for("message", check=check, timeout=30.0)
    except asyncio.TimeoutError:
        return None

    try:
        await reply.delete()
    except Exception:
        pass

    if reply.content.strip().lower() == "cancelar":
        return None

    seconds = _parse_time_str(reply.content.strip())
    if seconds is None:
        await interaction.channel.send(
            "Formato invalido. Use: `5m`, `1h` ou `30s`.", delete_after=5
        )
    return seconds


# ---------------------------------------------------------------------------
# build_panel (entry point para o sistema de config)
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
):
    cfg = _cfg(bot, guild.id)
    embed = _build_config_panel_embed(guild, bot, cfg)
    view = ConfigView(bot, owner_id or 0)
    return embed, view


# ---------------------------------------------------------------------------
# Listener Cog
# ---------------------------------------------------------------------------

class BatePontoListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        bot.add_view(PontoDropdownView())

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        pass  # Views persistentes ja registradas via custom_id


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(BatePontoListener(bot))