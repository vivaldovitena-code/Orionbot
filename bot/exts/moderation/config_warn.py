from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Sistema de Warn",
    "description": "Aplica avisos aos membros, com timeout progressivo e punição final configurável.",
}

SECTION = "config_warn"
TITLE = "Painel de Warn"
DESCRIPTION = "Aplica avisos aos membros, com timeout progressivo e punição final configurável."

PANEL_COLOR = 0x2B2D42   # Roxo/azul escuro para o painel de configuração
WHITE_COLOR = 0xFFFFFF   # Branco para a DM de aviso

MAX_WARN_LIMIT = 5  # teto absoluto — o admin pode configurar até esse valor

DEFAULTS: dict[str, Any] = {
    "mod_role_ids": [],
    "log_channel_id": None,
    "action": None,       # "ban" | "kick" | "remove_roles" | None
    "warn_limit": 3,
    "warn_times": {},     # {"1": segundos|None, "2": ..., ...} — tempo de timeout até o warn anterior ao limite
    "immune_role_ids": [],
    "warns": {},           # {"user_id": [ {"id","mod_id","reason","timestamp"}, ... ]}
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


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


def parse_duration(raw: str) -> int | None:
    """
    Converte uma string de duração em segundos.
    Formatos aceitos: 60s | 10m | 1h | 24h | 30d | 0
    Retorna None para '0' ou '' (sem punição intermediária).
    Retorna -1 para formato inválido.
    """
    s = raw.strip().lower()
    if s in ("", "0"):
        return None
    m = re.fullmatch(r"(\d+)(s|m|h|d)", s)
    if not m:
        return -1
    n, u = int(m.group(1)), m.group(2)
    total = n * {"s": 1, "m": 60, "h": 3600, "d": 86400}[u]
    return total or None


def fmt_dur(secs: int | None) -> str:
    """Formata segundos em uma string legível."""
    if secs is None:
        return "Nenhum"
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h"
    return f"{secs // 86400}d"


def _action_label(action: str | None) -> str:
    return {
        "ban": "Banir",
        "kick": "Expulsar",
        "remove_roles": "Remover Cargos",
    }.get(action or "", "Nenhuma")


def new_warn_id() -> str:
    return uuid.uuid4().hex[:8].upper()


def _channel_display(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "`Não definido`"
    channel = guild.get_channel(channel_id)
    return channel.mention if channel else "`Canal removido`"


def _role_list_display(guild: discord.Guild, role_ids: list[int]) -> str:
    if not role_ids:
        return "`Nenhum`"
    mentions = [guild.get_role(rid).mention for rid in role_ids if guild.get_role(rid)]
    return " ".join(mentions) if mentions else "`Nenhum`"


def _is_mod(member: discord.Member, cfg: dict[str, Any]) -> bool:
    if member.guild_permissions.administrator:
        return True
    mod_ids = set(cfg.get("mod_role_ids", []))
    return any(r.id in mod_ids for r in member.roles)


async def _refresh_panel(bot: Any, guild: discord.Guild, message: discord.Message | None, owner_id: int) -> None:
    if message is None:
        return
    embed, view = await build_panel(guild, bot, bot.get_guild_config(guild.id), owner_id=owner_id)
    try:
        await message.edit(embed=embed, view=view)
    except discord.HTTPException:
        pass


async def _refresh_subpanel(bot: Any, guild: discord.Guild, panel_message: discord.Message | None, target_id: int) -> None:
    if panel_message is None:
        return
    cfg = _cfg(bot, guild.id)
    member = guild.get_member(target_id)
    if not member:
        return
    embed = _build_warn_subpanel_embed(guild, cfg, member)
    try:
        await panel_message.edit(embed=embed)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# Aplicação de warns (DM, log, timeout progressivo, ação final)
# ---------------------------------------------------------------------------

async def _apply_timeout(member: discord.Member, secs: int) -> None:
    try:
        until = datetime.now(timezone.utc) + timedelta(seconds=secs)
        await member.timeout(until, reason="Timeout automático por warn.")
    except Exception:
        pass


async def _apply_final_action(guild: discord.Guild, member: discord.Member, action: str) -> None:
    try:
        if action == "ban":
            await member.ban(reason="Limite de warns atingido.")
        elif action == "kick":
            await member.kick(reason="Limite de warns atingido.")
        elif action == "remove_roles":
            removable = [r for r in member.roles if r.is_assignable() and not r.is_default()]
            if removable:
                await member.remove_roles(*removable, reason="Limite de warns atingido.")
    except Exception:
        pass


async def _send_warn_dm(
    guild: discord.Guild, member: discord.Member, moderator: discord.Member, reason: str, count: int, wid: str
) -> None:
    icon = guild.icon.url if guild.icon else None
    embed = discord.Embed(
        title=f"Aviso recebido, {member.display_name}",
        description=(
            f"Olá, {member.display_name}. Este é um aviso de que você violou as "
            "diretrizes e as regras da nossa comunidade."
        ),
        color=WHITE_COLOR,
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_author(name=guild.name, icon_url=icon)
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Motivo da Punição", value=f"`{reason}`", inline=False)
    embed.add_field(name="Avisos Acumulados", value=f"Você possui atualmente **{count}** aviso(s).", inline=False)
    embed.add_field(name="ID do Aviso", value=f"`{wid}`", inline=True)
    embed.add_field(name="Moderador", value=f"{moderator.mention}", inline=True)
    embed.set_footer(text=guild.name, icon_url=icon)
    try:
        await member.send(embed=embed)
    except discord.Forbidden:
        pass


async def _send_warn_log(
    guild: discord.Guild,
    cfg: dict[str, Any],
    member: discord.Member,
    moderator: discord.Member,
    reason: str,
    count: int,
    wid: str,
) -> None:
    channel_id = cfg.get("log_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if not channel:
        return
    icon = guild.icon.url if guild.icon else None
    embed = discord.Embed(title="Aviso Registrado", color=PANEL_COLOR, timestamp=datetime.now(timezone.utc))
    embed.set_author(name=guild.name, icon_url=icon)
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Membro", value=f"{member.mention} (`{member.id}`)", inline=False)
    embed.add_field(name="Moderador", value=f"{moderator.mention} (`{moderator.id}`)", inline=False)
    embed.add_field(name="Motivo", value=f"`{reason}`", inline=False)
    embed.add_field(name="ID do Aviso", value=f"`{wid}`", inline=True)
    embed.add_field(name="Total de Avisos", value=f"**{count}**", inline=True)
    embed.set_footer(text=f"ID do Membro: {member.id}")
    try:
        await channel.send(embed=embed)
    except discord.Forbidden:
        pass


async def _apply_warn(
    guild: discord.Guild,
    bot: Any,
    cfg: dict[str, Any],
    member: discord.Member,
    moderator: discord.Member,
    reason: str,
) -> tuple[str, int]:
    warns = cfg.setdefault("warns", {})
    user_list = warns.setdefault(str(member.id), [])
    new_level = len(user_list) + 1

    wid = new_warn_id()
    user_list.append(
        {
            "id": wid,
            "mod_id": moderator.id,
            "reason": reason,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    )
    _save(bot)

    count = len(user_list)
    limit = cfg.get("warn_limit", 3)
    times = cfg.get("warn_times", {})

    await _send_warn_dm(guild, member, moderator, reason, count, wid)
    await _send_warn_log(guild, cfg, member, moderator, reason, count, wid)

    # Timeout intermediário (warns que não são o último)
    if new_level < limit:
        secs = times.get(str(new_level))
        if secs:
            await _apply_timeout(member, secs)

    # Punição final ao atingir o limite
    if count >= limit and cfg.get("action"):
        await _apply_final_action(guild, member, cfg["action"])

    return wid, count


# ---------------------------------------------------------------------------
# Painel de configuração (admin)
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)

    limit = cfg.get("warn_limit", DEFAULTS["warn_limit"])
    times = cfg.get("warn_times", {})
    action = cfg.get("action")

    info_lines = [
        f"Cargos de Moderação: {_role_list_display(guild, cfg.get('mod_role_ids', []))}",
        f"Canal de Logs: {_channel_display(guild, cfg.get('log_channel_id'))}",
        f"Ação Final: {_action_label(action)}",
        f"Limite de Warns: `{limit}` (máximo {MAX_WARN_LIMIT})",
    ]
    for i in range(1, limit + 1):
        if i == limit:
            info_lines.append(f"\u2000• Warn {i}: {_action_label(action)} (Punição Final)")
        else:
            info_lines.append(f"\u2000• Warn {i}: {fmt_dur(times.get(str(i)))}")

    embed = discord.Embed(title="Painel de Warn", color=PANEL_COLOR)
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    embed.add_field(
        name="<:info:1513674628629794889> Informações",
        value="\n".join(info_lines),
        inline=False,
    )
    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "Defina os cargos de moderação, a ação final e os tempos de mute intermediários!\n\n"
            "Comando de ações: `!warnpainel @membro`"
        ),
        inline=False,
    )
    embed.add_field(
        name="🛡️ Cargos Imunes",
        value=_role_list_display(guild, cfg.get("immune_role_ids", [])),
        inline=False,
    )

    embed.timestamp = datetime.now(timezone.utc)
    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)

    view = ConfigView(bot, owner_id or 0, "config_warn", guild_id=guild.id)
    return embed, view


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

        # Row 0
        self.add_item(_BackButton(module_slug))
        self.add_item(_LimiteTemposButton())
        self.add_item(_CargosModeracaoButton())
        self.add_item(_AcaoFinalButton())

        # Row 1
        self.add_item(_CanalLogsButton())
        self.add_item(_CargosImunesButton())
        self.add_item(_ResetarConfigButton())


class _BackButton(discord.ui.Button):
    def __init__(self, module_slug: str) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)
        self.module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        from bot.exts.backend.menu import go_back_to_module
        await go_back_to_module(interaction, self.module_slug)


# ---------------------------------------------------------------------------
# Limite & Tempos
# ---------------------------------------------------------------------------

class _LimitModal(discord.ui.Modal, title="Configurar Limite e Tempos de Warn"):
    warn_limit = discord.ui.TextInput(
        label=f"Limite de warns por pessoa (1 a {MAX_WARN_LIMIT})",
        placeholder="Exemplo: 3",
        required=True,
        max_length=1,
    )
    t1 = discord.ui.TextInput(
        label="Tempo do Warn 1 (60s / 10m / 1h / 24h / 0)",
        placeholder="Vazio se limite=1 | 0 = sem timeout intermediário",
        required=False,
        max_length=10,
    )
    t2 = discord.ui.TextInput(
        label="Tempo do Warn 2 (60s / 10m / 1h / 24h / 0)",
        placeholder="Vazio se limite<=2 | 0 = sem timeout intermediário",
        required=False,
        max_length=10,
    )
    t3 = discord.ui.TextInput(
        label="Tempo do Warn 3 (60s / 10m / 1h / 24h / 0)",
        placeholder="Vazio se limite<=3 | 0 = sem timeout intermediário",
        required=False,
        max_length=10,
    )
    t4 = discord.ui.TextInput(
        label="Tempo do Warn 4 (60s / 10m / 1h / 24h / 0)",
        placeholder="Vazio se limite<=4 | 0 = sem timeout intermediário",
        required=False,
        max_length=10,
    )

    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = str(self.warn_limit.value).strip()
        if not raw.isdigit() or not (1 <= int(raw) <= MAX_WARN_LIMIT):
            await interaction.response.send_message(
                f"Limite inválido. Envie um número inteiro de 1 a {MAX_WARN_LIMIT}.", ephemeral=True
            )
            return

        limit = int(raw)
        raw_times = [str(self.t1.value), str(self.t2.value), str(self.t3.value), str(self.t4.value)]
        times: dict[str, int | None] = {}

        for i in range(1, limit):
            secs = parse_duration(raw_times[i - 1])
            if secs == -1:
                await interaction.response.send_message(
                    f"Formato inválido para o Warn {i}: `{raw_times[i - 1]}`.\n"
                    "Exemplos válidos: 60s, 10m, 1h, 24h ou 0 para nenhum.",
                    ephemeral=True,
                )
                return
            times[str(i)] = secs

        cfg = _cfg(self.bot, interaction.guild_id)
        cfg["warn_limit"] = limit
        cfg["warn_times"] = times
        _save(self.bot)

        await interaction.response.send_message(
            f"Limite definido: **{limit}** warns. Tempos atualizados com sucesso.", ephemeral=True
        )
        await _refresh_panel(self.bot, interaction.guild, self.panel_message, self.owner_id)


class _LimiteTemposButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Limite & Tempos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        modal = _LimitModal(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_modal(modal)


# ---------------------------------------------------------------------------
# Cargos de Moderação
# ---------------------------------------------------------------------------

class _ModRoleSelect(discord.ui.RoleSelect):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(placeholder="Selecione os cargos de moderador...", min_values=0, max_values=10)
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        cfg = _cfg(self.bot, interaction.guild_id)
        cfg["mod_role_ids"] = [r.id for r in self.values]
        _save(self.bot)
        roles_txt = ", ".join(r.mention for r in self.values) if self.values else "Nenhum"
        await interaction.response.edit_message(content=f"Cargos de moderação definidos: {roles_txt}", embed=None, view=None)
        await _refresh_panel(self.bot, interaction.guild, self.panel_message, self.owner_id)


class _ModRoleSelectView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(timeout=120)
        self.add_item(_ModRoleSelect(bot, owner_id, panel_message))


class _CargosModeracaoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Cargos de Moderação", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        embed = discord.Embed(
            title="Cargos de Moderação",
            description="Selecione os cargos que terão permissão de usar o sistema de warns.",
            color=0x5865F2,
        )
        select_view = _ModRoleSelectView(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_message(embed=embed, view=select_view, ephemeral=True)


# ---------------------------------------------------------------------------
# Ação Final
# ---------------------------------------------------------------------------

class _AcaoFinalSelect(discord.ui.Select):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        options = [
            discord.SelectOption(label="Banir", value="ban", description="Bane o membro permanentemente do servidor."),
            discord.SelectOption(label="Expulsar", value="kick", description="Expulsa o membro (ele pode entrar novamente)."),
            discord.SelectOption(
                label="Remover Cargos", value="remove_roles", description="Remove todos os cargos atribuíveis do membro."
            ),
        ]
        super().__init__(placeholder="Escolha a ação de punição final...", options=options)
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        cfg = _cfg(self.bot, interaction.guild_id)
        cfg["action"] = self.values[0]
        _save(self.bot)
        await interaction.response.edit_message(
            content=f"Ação final definida: **{_action_label(self.values[0])}**.", embed=None, view=None
        )
        await _refresh_panel(self.bot, interaction.guild, self.panel_message, self.owner_id)


class _AcaoFinalSelectView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(timeout=60)
        self.add_item(_AcaoFinalSelect(bot, owner_id, panel_message))


class _AcaoFinalButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ação Final", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        embed = discord.Embed(
            title="Ação de Punição Final",
            description="Escolha o que acontece quando o membro atingir o limite de warns.",
            color=0x5865F2,
        )
        select_view = _AcaoFinalSelectView(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_message(embed=embed, view=select_view, ephemeral=True)


# ---------------------------------------------------------------------------
# Canal de Logs
# ---------------------------------------------------------------------------

class _CanalLogsSelect(discord.ui.ChannelSelect):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(
            placeholder="Selecione o canal de logs...",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1,
        )
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        channel = self.values[0]
        cfg = _cfg(self.bot, interaction.guild_id)
        cfg["log_channel_id"] = channel.id
        _save(self.bot)
        await interaction.response.edit_message(content=f"Canal de logs definido: {channel.mention}", embed=None, view=None)
        await _refresh_panel(self.bot, interaction.guild, self.panel_message, self.owner_id)


class _CanalLogsSelectView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(timeout=60)
        self.add_item(_CanalLogsSelect(bot, owner_id, panel_message))


class _CanalLogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        embed = discord.Embed(
            title="Canal de Logs",
            description="Selecione o canal de texto onde as notificações de warns serão enviadas.",
            color=0x5865F2,
        )
        select_view = _CanalLogsSelectView(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_message(embed=embed, view=select_view, ephemeral=True)


# ---------------------------------------------------------------------------
# Cargos Imunes
# ---------------------------------------------------------------------------

class _ImmuneRoleSelect(discord.ui.RoleSelect):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(placeholder="Selecione os cargos imunes a warns...", min_values=0, max_values=10)
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        cfg = _cfg(self.bot, interaction.guild_id)
        cfg["immune_role_ids"] = [r.id for r in self.values]
        _save(self.bot)
        roles_txt = ", ".join(r.mention for r in self.values) if self.values else "Nenhum"
        await interaction.response.edit_message(content=f"Cargos imunes definidos: {roles_txt}", embed=None, view=None)
        await _refresh_panel(self.bot, interaction.guild, self.panel_message, self.owner_id)


class _ImmuneRoleSelectView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(timeout=120)
        self.add_item(_ImmuneRoleSelect(bot, owner_id, panel_message))


class _CargosImunesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Cargos Imunes", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        embed = discord.Embed(
            title="Cargos Imunes",
            description="Selecione os cargos que **nunca** podem receber avisos (Administradores, VIPs, etc.).",
            color=0x5865F2,
        )
        select_view = _ImmuneRoleSelectView(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_message(embed=embed, view=select_view, ephemeral=True)


# ---------------------------------------------------------------------------
# Resetar Configuração (não apaga os avisos já aplicados)
# ---------------------------------------------------------------------------

class _ResetarConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configuração", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        confirm_view = _ConfirmResetConfigView(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_message(
            "⚠️ Isso vai voltar **todas as configurações** do sistema de warns para o padrão de fábrica "
            "(cargos, canal de logs, ação, limite e tempos). Os avisos já aplicados **não** serão apagados. "
            "Tem certeza?",
            view=confirm_view,
            ephemeral=True,
        )


class _ConfirmResetConfigView(discord.ui.View):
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
        cfg["mod_role_ids"] = []
        cfg["log_channel_id"] = None
        cfg["action"] = None
        cfg["warn_limit"] = DEFAULTS["warn_limit"]
        cfg["warn_times"] = {}
        cfg["immune_role_ids"] = []
        _save(self.bot)
        await interaction.response.edit_message(content="✅ Configuração restaurada para o padrão.", view=None)
        await _refresh_panel(self.bot, interaction.guild, self.panel_message, self.owner_id)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="Operação cancelada.", view=None)


# ---------------------------------------------------------------------------
# Sub-painel de ações (!warnpainel @membro)
# ---------------------------------------------------------------------------

def _build_warn_subpanel_embed(guild: discord.Guild, cfg: dict[str, Any], member: discord.Member) -> discord.Embed:
    warns = cfg.get("warns", {}).get(str(member.id), [])
    limit = cfg.get("warn_limit", DEFAULTS["warn_limit"])

    embed = discord.Embed(title=f"Painel de Warn — {member.display_name}", color=PANEL_COLOR)
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)

    embed.add_field(name="Avisos", value=f"**{len(warns)}/{limit}**", inline=True)
    embed.add_field(name="Ação Final", value=_action_label(cfg.get("action")), inline=True)

    if warns:
        lines = []
        for w in warns[-5:]:
            date = w["timestamp"][:10]
            lines.append(f"`{w['id']}` — {date} — {w['reason']}")
        embed.add_field(name="Últimos avisos", value="\n".join(lines), inline=False)
    else:
        embed.add_field(name="Últimos avisos", value="Nenhum aviso registrado.", inline=False)

    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)

    return embed


class _WarnReasonModal(discord.ui.Modal, title="Aplicar Warn"):
    reason_input = discord.ui.TextInput(
        label="Motivo",
        placeholder="Descreva o motivo do aviso",
        required=True,
        max_length=200,
        style=discord.TextStyle.paragraph,
    )

    def __init__(self, bot: Any, subpanel_view: "_WarnSubpanelView", member: discord.Member) -> None:
        super().__init__()
        self.bot = bot
        self.subpanel_view = subpanel_view
        self.member = member

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.bot, interaction.guild_id)
        wid, count = await _apply_warn(
            interaction.guild, self.bot, cfg, self.member, interaction.user, str(self.reason_input.value)
        )
        limit = cfg.get("warn_limit", DEFAULTS["warn_limit"])
        await interaction.response.send_message(
            f"Aviso aplicado a {self.member.mention}. ID: `{wid}` — Total: **{count}/{limit}**",
            ephemeral=True,
        )
        await _refresh_subpanel(self.bot, interaction.guild, self.subpanel_view.panel_message, self.member.id)


class _DarWarnButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Dar Warn", style=discord.ButtonStyle.success, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _WarnSubpanelView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Apenas quem abriu o painel pode usar isso.", ephemeral=True)
            return

        member = interaction.guild.get_member(view.target_id)
        if not member:
            await interaction.response.send_message("Membro não encontrado no servidor.", ephemeral=True)
            return
        if member.id == interaction.user.id:
            await interaction.response.send_message("Você não pode se advertir.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        immune_ids = set(cfg.get("immune_role_ids", []))
        if any(r.id in immune_ids for r in member.roles):
            await interaction.response.send_message("Este membro possui um cargo imune a advertências.", ephemeral=True)
            return

        modal = _WarnReasonModal(view.bot, view, member)
        await interaction.response.send_modal(modal)


class _UnwarnSelect(discord.ui.Select):
    def __init__(
        self, bot: Any, owner_id: int, target_id: int, panel_message: discord.Message | None, warns: list[dict[str, Any]]
    ) -> None:
        options = [
            discord.SelectOption(label=f"{w['id']} — {w['reason'][:80]}", value=w["id"])
            for w in warns[-25:]
        ]
        super().__init__(placeholder="Selecione um aviso...", options=options)
        self.bot = bot
        self.owner_id = owner_id
        self.target_id = target_id
        self.panel_message = panel_message

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        wid = self.values[0]
        cfg = _cfg(self.bot, interaction.guild_id)
        warns = cfg.get("warns", {}).get(str(self.target_id), [])
        new_list = [w for w in warns if w["id"] != wid]
        removed = len(new_list) != len(warns)
        cfg.setdefault("warns", {})[str(self.target_id)] = new_list
        _save(self.bot)

        await interaction.response.edit_message(
            content=f"Aviso `{wid}` removido." if removed else "Aviso não encontrado.",
            view=None,
        )
        await _refresh_subpanel(self.bot, interaction.guild, self.panel_message, self.target_id)


class _UnwarnSelectView(discord.ui.View):
    def __init__(
        self, bot: Any, owner_id: int, target_id: int, panel_message: discord.Message | None, warns: list[dict[str, Any]]
    ) -> None:
        super().__init__(timeout=60)
        self.add_item(_UnwarnSelect(bot, owner_id, target_id, panel_message, warns))


class _UnwarnButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Unwarn", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _WarnSubpanelView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Apenas quem abriu o painel pode usar isso.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        warns = cfg.get("warns", {}).get(str(view.target_id), [])
        if not warns:
            await interaction.response.send_message("Este membro não possui avisos.", ephemeral=True)
            return

        select_view = _UnwarnSelectView(view.bot, view.owner_id, view.target_id, view.panel_message, warns)
        await interaction.response.send_message("Selecione o aviso que deseja remover:", view=select_view, ephemeral=True)


class _ConfirmClearWarnsView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, target_id: int, panel_message: discord.Message | None) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.owner_id = owner_id
        self.target_id = target_id
        self.panel_message = panel_message

    @discord.ui.button(label="Confirmar", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        cfg = _cfg(self.bot, interaction.guild_id)
        count = len(cfg.get("warns", {}).get(str(self.target_id), []))
        cfg.setdefault("warns", {})[str(self.target_id)] = []
        _save(self.bot)
        await interaction.response.edit_message(content=f"{count} aviso(s) removido(s).", view=None)
        await _refresh_subpanel(self.bot, interaction.guild, self.panel_message, self.target_id)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="Operação cancelada.", view=None)


class _LimparTodosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Limpar Todos os Warns", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _WarnSubpanelView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Apenas quem abriu o painel pode usar isso.", ephemeral=True)
            return

        confirm_view = _ConfirmClearWarnsView(view.bot, view.owner_id, view.target_id, view.panel_message)
        await interaction.response.send_message(
            "⚠️ Isso vai **apagar todos os avisos** deste membro. Tem certeza?",
            view=confirm_view,
            ephemeral=True,
        )


class _VerHistoricoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ver Histórico", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _WarnSubpanelView = self.view
        cfg = _cfg(view.bot, interaction.guild_id)
        warns = cfg.get("warns", {}).get(str(view.target_id), [])
        member = interaction.guild.get_member(view.target_id)
        name = member.display_name if member else f"ID {view.target_id}"

        embed = discord.Embed(title=f"Histórico de Avisos — {name}", color=PANEL_COLOR)
        if member and member.display_avatar:
            embed.set_thumbnail(url=member.display_avatar.url)
        embed.add_field(name="Total de Avisos", value=str(len(warns)), inline=True)
        embed.add_field(name="Limite", value=str(cfg.get("warn_limit", DEFAULTS["warn_limit"])), inline=True)

        if warns:
            lines = []
            for w in warns:
                date = w["timestamp"][:10]
                mod = interaction.guild.get_member(w["mod_id"])
                mod_txt = mod.mention if mod else f"`{w['mod_id']}`"
                lines.append(f"`{w['id']}` — {date} — {mod_txt}\n> {w['reason']}")
            text = "\n".join(lines[-15:])
            if len(text) > 1000:
                text = text[-1000:]
            embed.add_field(name="Histórico", value=text, inline=False)
        else:
            embed.add_field(name="Histórico", value="Nenhum aviso registrado.", inline=False)

        await interaction.response.send_message(embed=embed, ephemeral=True)


class _WarnSubpanelView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, target_id: int) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.target_id = target_id
        self.panel_message: discord.Message | None = None

        self.add_item(_DarWarnButton())
        self.add_item(_UnwarnButton())
        self.add_item(_VerHistoricoButton())
        self.add_item(_LimparTodosButton())


# ---------------------------------------------------------------------------
# Cog / comando !warnpainel
# ---------------------------------------------------------------------------

class WarnCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.command(name="warnpainel")
    async def warnpainel_command(self, ctx: commands.Context, member: discord.Member = None) -> None:
        if not ctx.guild:
            return

        cfg = _cfg(self.bot, ctx.guild.id)
        if not _is_mod(ctx.author, cfg):
            await ctx.send("Você não tem permissão para usar este comando.")
            return

        if member is None:
            await ctx.send("Mencione o membro: `!warnpainel @membro`")
            return
        if member.bot:
            await ctx.send("Não é possível abrir o painel de warns para bots.")
            return

        embed = _build_warn_subpanel_embed(ctx.guild, cfg, member)
        view = _WarnSubpanelView(self.bot, ctx.author.id, member.id)
        sent = await ctx.send(embed=embed, view=view)
        view.panel_message = sent


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(WarnCog(bot))