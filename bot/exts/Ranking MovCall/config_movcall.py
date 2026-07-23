from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import discord
from discord.ext import commands

try:
    from zoneinfo import ZoneInfo
    BRASILIA_TZ = ZoneInfo("America/Sao_Paulo")
except Exception:
    # Fallback caso zoneinfo/tzdata não esteja disponível — Brasília é UTC-3
    # o ano todo desde o fim do horário de verão no Brasil (2019).
    BRASILIA_TZ = timezone(timedelta(hours=-3))

DAY_NAMES = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Mov Call",
    "description": "Contabiliza o tempo em call dos membros, por cargo e categoria, com horário em dobro.",
}

SECTION = "config_movcall"
TITLE = "Central de Configurações"
DESCRIPTION = "Contabiliza o tempo em call dos membros, por cargo e categoria, com horário em dobro."

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "role_ids": [],
    "category_ids": [],
    "count_muted": False,
    "double_time": {
        "enabled": False,
        "start": None,   # "09:00"
        "end": None,      # "18:00"
        "days": [],       # 0=Segunda ... 6=Domingo
    },
    "last_reset": None,
    "users": {},          # {"user_id": {"total_seconds": int, "session_start": iso|None}}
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
    if "double_time" in section:
        for key, value in DEFAULTS["double_time"].items():
            if key not in section["double_time"]:
                section["double_time"][key] = value.copy() if isinstance(value, list) else value
                changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


def _channel_display(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "`Nenhum`"
    channel = guild.get_channel(channel_id)
    return channel.mention if channel else "`Canal removido`"


def _role_display(guild: discord.Guild, role_id: int | None) -> str:
    if not role_id:
        return "`Nenhum`"
    role = guild.get_role(role_id)
    return role.mention if role else "`Cargo removido`"


def _list_summary(ids: list[int], singular: str, plural: str) -> str:
    if not ids:
        return "`Nenhum`"
    word = singular if len(ids) == 1 else plural
    return f"Configurado ({len(ids)} {word})"


def _last_reset_display(last_reset: str | None) -> str:
    dt = _parse_iso(last_reset)
    if not dt:
        return "`Não foi resetado até o momento.`"
    return discord.utils.format_dt(dt, "f")


def _double_time_summary(cfg: dict[str, Any]) -> str:
    dt_cfg = cfg.get("double_time", {})
    if not dt_cfg.get("enabled") or not dt_cfg.get("start") or not dt_cfg.get("end") or not dt_cfg.get("days"):
        return "`N/A`"
    days_txt = ", ".join(DAY_NAMES[d] for d in sorted(dt_cfg["days"]))
    return f"`{dt_cfg['start']} às {dt_cfg['end']}` ({days_txt})"


def _format_duration(total_seconds: int) -> str:
    total_seconds = max(0, int(total_seconds))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    parts = []
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if not parts:
        parts.append(f"{seconds}s")
    return " ".join(parts)


def _is_double_time_now(cfg: dict[str, Any]) -> bool:
    dt_cfg = cfg.get("double_time", {})
    if not dt_cfg.get("enabled"):
        return False
    start, end, days = dt_cfg.get("start"), dt_cfg.get("end"), dt_cfg.get("days", [])
    if not start or not end or not days:
        return False

    now = datetime.now(BRASILIA_TZ)
    if now.weekday() not in days:
        return False

    start_h, start_m = map(int, start.split(":"))
    end_h, end_m = map(int, end.split(":"))
    start_minutes = start_h * 60 + start_m
    end_minutes = end_h * 60 + end_m
    now_minutes = now.hour * 60 + now.minute

    if start_minutes <= end_minutes:
        return start_minutes <= now_minutes < end_minutes
    # Janela que cruza a meia-noite (ex: 22:00|02:00)
    return now_minutes >= start_minutes or now_minutes < end_minutes


def _is_tracked_channel(channel: discord.abc.GuildChannel | None, cfg: dict[str, Any]) -> bool:
    if not channel or not isinstance(channel, discord.VoiceChannel):
        return False
    category_ids = cfg.get("category_ids", [])
    if not category_ids:
        return False
    return channel.category_id in category_ids


def _has_tracked_role(member: discord.Member, cfg: dict[str, Any]) -> bool:
    role_ids = cfg.get("role_ids", [])
    if not role_ids:
        return False
    return any(r.id in role_ids for r in member.roles)


def _should_count(member: discord.Member, channel: discord.abc.GuildChannel | None, muted: bool, cfg: dict[str, Any]) -> bool:
    if not _is_tracked_channel(channel, cfg):
        return False
    if not _has_tracked_role(member, cfg):
        return False
    if muted and not cfg.get("count_muted", False):
        return False
    return True


async def _refresh_panel(bot: Any, guild: discord.Guild, message: discord.Message | None, owner_id: int) -> None:
    if message is None:
        return
    embed, view = await build_panel(guild, bot, bot.get_guild_config(guild.id), owner_id=owner_id)
    try:
        await message.edit(embed=embed, view=view)
    except discord.HTTPException:
        pass


async def _refresh_horarios_panel(bot: Any, guild: discord.Guild, message: discord.Message | None, owner_id: int) -> None:
    if message is None:
        return
    embed, view = await build_horarios_panel(guild, bot, owner_id)
    try:
        await message.edit(embed=embed, view=view)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# Panel builder — Central de Configurações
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

    roles_text = _list_summary(cfg.get("role_ids", []), "cargo", "cargos")
    cats_text = _list_summary(cfg.get("category_ids", []), "categoria", "categorias")

    embed = discord.Embed(
        title="Central de Configurações",
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Informações",
        value=(
            f"Status: {status_icon} ({status_text})\n"
            f"Cargos: {roles_text}\n"
            f"Categorias: {cats_text}\n"
            f"Último Reset: {_last_reset_display(cfg.get('last_reset'))}\n"
            f"Contar tempo Mutado: `{'Sim' if cfg.get('count_muted') else 'Não'}`\n"
            f"Horário de tempo em dobro: {_double_time_summary(cfg)}"
        ),
        inline=False,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "Você precisa definir os **cargos e as categorias** que o bot irá "
            "contar o tempo em call dos membros!"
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

    view = ConfigView(bot, owner_id or 0, "config_movcall", guild_id=guild.id)
    return embed, view


# ---------------------------------------------------------------------------
# Config View — painel principal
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
        self.add_item(_ManageRolesButton())
        self.add_item(_ManageCategoriesButton())
        self.add_item(_HorariosButton())

        # Row 1 — extras e resets
        self.add_item(_TempoMutadoButton())
        self.add_item(_ListConfigsButton())
        self.add_item(_ResetTempoGlobalButton())
        self.add_item(_ResetConfigsButton())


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
# Gerenciar Cargos / Gerenciar Categorias
# ---------------------------------------------------------------------------

class _ManageRolesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Gerenciar Cargos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, mencione o cargo ou envie o ID do cargo que deseja "
                "adicionar/remover da contagem de tempo em call.\n"
                "Se o cargo já estiver na lista, ele será removido.\n"
                "Digite `resetar` para limpar todos os cargos.\n"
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
            cfg["role_ids"] = []
            _save(view.bot)
            await interaction.followup.send("Lista de cargos limpa.", ephemeral=True)
            await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)
            return

        match = re.search(r"\d{15,20}", val)
        if not match:
            await interaction.followup.send("Mencione o cargo ou envie um ID válido.", ephemeral=True)
            return

        role_id = int(match.group())
        role = interaction.guild.get_role(role_id)
        if not role:
            await interaction.followup.send("Cargo não encontrado.", ephemeral=True)
            return

        roles = cfg["role_ids"]
        if role_id in roles:
            roles.remove(role_id)
            _save(view.bot)
            await interaction.followup.send(f"Cargo {role.mention} removido da contagem.", ephemeral=True)
        else:
            roles.append(role_id)
            _save(view.bot)
            await interaction.followup.send(f"Cargo {role.mention} adicionado à contagem.", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


class _ManageCategoriesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Gerenciar Categorias", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, envie o ID da categoria que deseja "
                "adicionar/remover da contagem de tempo em call.\n"
                "Se a categoria já estiver na lista, ela será removida.\n"
                "Digite `resetar` para limpar todas as categorias.\n"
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
            cfg["category_ids"] = []
            _save(view.bot)
            await interaction.followup.send("Lista de categorias limpa.", ephemeral=True)
            await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)
            return

        match = re.search(r"\d{15,20}", val)
        if not match:
            await interaction.followup.send("Envie um ID de categoria válido.", ephemeral=True)
            return

        category_id = int(match.group())
        category = interaction.guild.get_channel(category_id)
        if not category or not isinstance(category, discord.CategoryChannel):
            await interaction.followup.send("Categoria não encontrada.", ephemeral=True)
            return

        categories = cfg["category_ids"]
        if category_id in categories:
            categories.remove(category_id)
            _save(view.bot)
            await interaction.followup.send(f"Categoria **{category.name}** removida da contagem.", ephemeral=True)
        else:
            categories.append(category_id)
            _save(view.bot)
            await interaction.followup.send(f"Categoria **{category.name}** adicionada à contagem.", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Horários (abre o sub-painel de horário em dobro)
# ---------------------------------------------------------------------------

class _HorariosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Horários", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        embed, horarios_view = await build_horarios_panel(interaction.guild, view.bot, view.owner_id)
        await interaction.response.send_message(embed=embed, view=horarios_view, ephemeral=True)
        horarios_view.panel_message = await interaction.original_response()


# ---------------------------------------------------------------------------
# Tempo Mutado / Listar Configs
# ---------------------------------------------------------------------------

class _TempoMutadoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Tempo Mutado", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["count_muted"] = not cfg.get("count_muted", False)
        _save(view.bot)
        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


class _ListConfigsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Configs", style=discord.ButtonStyle.primary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        guild = interaction.guild

        roles = cfg.get("role_ids", [])
        roles_text = (
            "\n".join(f"• {_role_display(guild, rid)}" for rid in roles)
            if roles else "`Nenhum cargo configurado`"
        )

        categories = cfg.get("category_ids", [])
        cats_text = (
            "\n".join(f"• {_channel_display(guild, cid)}" for cid in categories)
            if categories else "`Nenhuma categoria configurada`"
        )

        embed = discord.Embed(title="Configurações Atuais — Mov Call", color=0x5865F2)
        embed.add_field(
            name="Status", value="🟢 Ativado" if cfg.get("enabled") else "🔴 Desativado", inline=False
        )
        embed.add_field(name="Cargos Contados", value=roles_text, inline=False)
        embed.add_field(name="Categorias Contadas", value=cats_text, inline=False)
        embed.add_field(
            name="Contar Tempo Mutado", value="`Sim`" if cfg.get("count_muted") else "`Não`", inline=False
        )
        embed.add_field(name="Tempo em Dobro", value=_double_time_summary(cfg), inline=False)

        await interaction.response.send_message(embed=embed, ephemeral=True)


# ---------------------------------------------------------------------------
# Resetar Tempo Global (com confirmação) / Resetar Configs
# ---------------------------------------------------------------------------

class _ResetTempoGlobalButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Tempo Global", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        confirm_view = _ConfirmResetTimeView(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_message(
            "⚠️ Isso vai **apagar todo o tempo em call registrado** de todos os membros. Tem certeza?",
            view=confirm_view,
            ephemeral=True,
        )


class _ConfirmResetTimeView(discord.ui.View):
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
        cfg["last_reset"] = _now_iso()
        _save(self.bot)
        await interaction.response.edit_message(content="✅ Tempo global resetado.", view=None)
        await _refresh_panel(self.bot, interaction.guild, self.panel_message, self.owner_id)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="Operação cancelada.", view=None)


class _ResetConfigsButton(discord.ui.Button):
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
        cfg["role_ids"] = []
        cfg["category_ids"] = []
        cfg["count_muted"] = DEFAULTS["count_muted"]
        cfg["double_time"] = {"enabled": False, "start": None, "end": None, "days": []}
        _save(view.bot)
        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Sub-painel — Configurações de Horários (tempo em dobro)
# ---------------------------------------------------------------------------

async def build_horarios_panel(
    guild: discord.Guild, bot: Any, owner_id: int
) -> tuple[discord.Embed, "_HorariosView"]:
    cfg = _cfg(bot, guild.id)
    dt_cfg = cfg.get("double_time", {})

    start = dt_cfg.get("start") or "Não configurado"
    end = dt_cfg.get("end") or "Não configurado"
    days = dt_cfg.get("days", [])
    days_display = ", ".join(DAY_NAMES[d] for d in sorted(days)) if days else "Nenhum dia configurado"

    embed = discord.Embed(
        title="Configurações de Horários",
        description="Gerencie os horários de funcionamento do tempo call em dobro",
        color=0x5865F2,
    )
    embed.add_field(name="Horários", value=f"Início: `{start}`\nTérmino: `{end}`", inline=False)
    embed.add_field(name="Dias", value=f"`{days_display}`", inline=False)
    embed.add_field(
        name="Como Configurar",
        value="Clique no botão abaixo para configurar os horários que serão contados",
        inline=False,
    )
    embed.timestamp = datetime.now(timezone.utc)

    view = _HorariosView(bot, owner_id, guild.id)
    return embed, view


class _HorariosView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild_id = guild_id
        self.panel_message: discord.Message | None = None

        cfg = _cfg(bot, guild_id)
        enabled = cfg.get("double_time", {}).get("enabled", False)

        self.add_item(_AtivarEventoButton(enabled))
        self.add_item(_HoraAtendimentoButton())
        self.add_item(_ResetarHorariosButton())


class _AtivarEventoButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar Evento" if active else "Ativar Evento",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _HorariosView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["double_time"]["enabled"] = not cfg["double_time"].get("enabled", False)
        _save(view.bot)
        await _refresh_horarios_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


class _HoraAtendimentoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Hora Atendimento", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _HorariosView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                "Envie o horário de contar o tempo em call no formato:\n\n"
                "`HH:MM|HH:MM`\n\n"
                "Exemplo: `09:00|18:00`\n\n"
                "*Horário de Brasília (24h)*\n"
                "Você tem 2 minutos para responder"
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

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        match = re.match(r"^([01]\d|2[0-3]):([0-5]\d)\|([01]\d|2[0-3]):([0-5]\d)$", val)
        if not match:
            await interaction.followup.send(
                "Formato inválido! Use `HH:MM|HH:MM`, exemplo: `09:00|18:00`.", ephemeral=True
            )
            return

        start_time = f"{match.group(1)}:{match.group(2)}"
        end_time = f"{match.group(3)}:{match.group(4)}"

        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["double_time"]["start"] = start_time
        cfg["double_time"]["end"] = end_time
        _save(view.bot)

        day_view = _WeekdaySelectView(view.bot, view.owner_id, view.panel_message)
        await interaction.followup.send(
            "Horário salvo! Agora selecione os dias da semana que serão contados:",
            view=day_view,
            ephemeral=True,
        )


class _ResetarHorariosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Horários", style=discord.ButtonStyle.danger, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _HorariosView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["double_time"] = {"enabled": False, "start": None, "end": None, "days": []}
        _save(view.bot)
        await _refresh_horarios_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


class _WeekdaySelect(discord.ui.Select):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        options = [discord.SelectOption(label=name, value=str(idx)) for idx, name in enumerate(DAY_NAMES)]
        super().__init__(placeholder="Selecione os dias da semana...", min_values=1, max_values=7, options=options)
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        days = sorted(int(v) for v in self.values)
        cfg = _cfg(self.bot, interaction.guild_id)
        cfg["double_time"]["days"] = days
        _save(self.bot)

        days_txt = ", ".join(DAY_NAMES[d] for d in days)
        await interaction.response.edit_message(content=f"Dias configurados: `{days_txt}`", view=None)
        await _refresh_horarios_panel(self.bot, interaction.guild, self.panel_message, self.owner_id)


class _WeekdaySelectView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(timeout=120)
        self.add_item(_WeekdaySelect(bot, owner_id, panel_message))


# ---------------------------------------------------------------------------
# Listener Cog — rastreamento de tempo em call
# ---------------------------------------------------------------------------

class MovCallListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        for guild in self.bot.guilds:
            try:
                await self._reconcile_guild(guild)
            except Exception:
                continue

    async def _reconcile_guild(self, guild: discord.Guild) -> None:
        """Fecha sessões penduradas de quando o bot ficou offline e abre
        sessões para quem já está numa call contabilizável ao reconectar."""
        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return

        users = cfg.setdefault("users", {})

        for uid, data in list(users.items()):
            if not data.get("session_start"):
                continue
            member = guild.get_member(int(uid))
            voice_state = member.voice if member else None
            muted = bool(voice_state.mute or voice_state.self_mute) if voice_state else False
            channel = voice_state.channel if voice_state else None
            if not member or not _should_count(member, channel, muted, cfg):
                start = _parse_iso(data["session_start"])
                if start:
                    elapsed = (datetime.now(timezone.utc) - start).total_seconds()
                    multiplier = 2 if _is_double_time_now(cfg) else 1
                    data["total_seconds"] = data.get("total_seconds", 0) + int(elapsed * multiplier)
                data["session_start"] = None

        for member in guild.members:
            voice_state = member.voice
            if not voice_state or not voice_state.channel:
                continue
            muted = bool(voice_state.mute or voice_state.self_mute)
            if _should_count(member, voice_state.channel, muted, cfg):
                user_data = users.setdefault(str(member.id), {"total_seconds": 0, "session_start": None})
                if not user_data.get("session_start"):
                    user_data["session_start"] = _now_iso()

        _save(self.bot)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return

        before_muted = bool(before.mute or before.self_mute)
        after_muted = bool(after.mute or after.self_mute)

        was_counting = _should_count(member, before.channel, before_muted, cfg)
        now_counting = _should_count(member, after.channel, after_muted, cfg)

        if was_counting == now_counting:
            return

        users = cfg.setdefault("users", {})
        user_data = users.setdefault(str(member.id), {"total_seconds": 0, "session_start": None})

        if now_counting and not was_counting:
            user_data["session_start"] = _now_iso()
        elif was_counting and not now_counting:
            start = _parse_iso(user_data.get("session_start"))
            if start:
                elapsed = (datetime.now(timezone.utc) - start).total_seconds()
                multiplier = 2 if _is_double_time_now(cfg) else 1
                user_data["total_seconds"] = user_data.get("total_seconds", 0) + int(elapsed * multiplier)
            user_data["session_start"] = None

        _save(self.bot)

    @commands.command(name="tempocall")
    async def tempocall_command(self, ctx: commands.Context) -> None:
        if not ctx.guild:
            return
        cfg = _cfg(self.bot, ctx.guild.id)
        users = cfg.get("users", {})
        data = users.get(str(ctx.author.id), {"total_seconds": 0, "session_start": None})

        total = data.get("total_seconds", 0)
        if data.get("session_start"):
            start = _parse_iso(data["session_start"])
            if start:
                total += int((datetime.now(timezone.utc) - start).total_seconds())

        embed = discord.Embed(
            title=f"🎙️ Tempo em Call de {ctx.author.display_name}",
            description=f"Tempo total contabilizado: `{_format_duration(total)}`",
            color=0x5865F2,
        )
        if ctx.author.display_avatar:
            embed.set_thumbnail(url=ctx.author.display_avatar.url)

        await ctx.send(embed=embed)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(MovCallListener(bot))
