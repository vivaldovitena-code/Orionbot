from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone

import discord
from discord.ext import commands, tasks

from bot.utils.panels import SectionConfigView

# ---------------------------------------------------------------------------
# Metadados do modulo
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "VIP", "description": "Sistema de VIP"}

SECTION = "vip"
TITLE = "Sistema de VIP"
DESCRIPTION = (
    "Configure os cargos de VIP vinculados, conceda ou remova beneficios de "
    "membros e defina o canal responsavel pelos registos do modulo."
)

DEFAULTS: dict = {
    "linked_roles": {},   # role_id (str) -> {"seconds": int, "label": str}
    "log_channel_id": None,
    "active_vips": {},    # member_id (str) -> list[{"role_id", "granted_at", "expires_at", "label"}]
}


# ---------------------------------------------------------------------------
# Helpers de duracao
# ---------------------------------------------------------------------------

_DURATION_RE = re.compile(r"(\d+)\s*([dhm])", re.IGNORECASE)
_UNIT_SECONDS = {"d": 86400, "h": 3600, "m": 60}
_UNIT_NAME = {"d": "Dia", "h": "Hora", "m": "Minuto"}


def _parse_duration(raw: str) -> tuple[int, str] | None:
    """Converte algo como '30d', '48h' ou '1d12h' em (segundos, label legivel)."""
    matches = _DURATION_RE.findall(raw.strip())
    if not matches:
        return None

    total_seconds = 0
    parts: list[str] = []
    for value_str, unit in matches:
        value = int(value_str)
        unit = unit.lower()
        total_seconds += value * _UNIT_SECONDS[unit]
        name = _UNIT_NAME[unit]
        parts.append(f"{value} {name}{'s' if value != 1 else ''}")

    if total_seconds <= 0:
        return None

    return total_seconds, " ".join(parts)


def _fmt_duration_from_seconds(seconds: int) -> str:
    dias, resto = divmod(max(seconds, 0), 86400)
    horas, resto = divmod(resto, 3600)
    minutos, _ = divmod(resto, 60)

    parts = []
    if dias:
        parts.append(f"{dias} Dia{'s' if dias != 1 else ''}")
    if horas:
        parts.append(f"{horas} Hora{'s' if horas != 1 else ''}")
    if minutos:
        parts.append(f"{minutos} Minuto{'s' if minutos != 1 else ''}")
    return " ".join(parts) if parts else "0 Minutos"


# ---------------------------------------------------------------------------
# Helpers de resolucao
# ---------------------------------------------------------------------------


def _resolve_role(guild: discord.Guild, raw: str) -> discord.Role | None:
    raw = raw.strip().lstrip("<@&").rstrip(">")
    if not raw:
        return None
    try:
        return guild.get_role(int(raw))
    except ValueError:
        return discord.utils.find(lambda r: r.name.lower() == raw.lower(), guild.roles)


def _resolve_channel(guild: discord.Guild, raw: str) -> int | None:
    raw = raw.strip().lstrip("<#").rstrip(">")
    if not raw:
        return None
    try:
        ch = guild.get_channel(int(raw))
        return ch.id if ch else None
    except ValueError:
        return None


async def _save(bot, guild_id: int, full_config: dict) -> None:
    """Salva a config do guild de forma compativel com diferentes assinaturas."""
    try:
        result = bot.save_guild_config(guild_id, full_config)
        if hasattr(result, "__await__"):
            await result
    except TypeError:
        try:
            result = bot.save_guild_config(guild_id)
            if hasattr(result, "__await__"):
                await result
        except TypeError:
            result = bot.save_guild_config()
            if hasattr(result, "__await__"):
                await result


def _get_member_vips(cfg: dict, member_id: int) -> list[dict]:
    return cfg.get("active_vips", {}).get(str(member_id), [])


def _info_embed(text: str, *, title: str | None = None, color: int = 0x8B5CF6) -> discord.Embed:
    """Embed simples usado para toda mensagem avulsa do bot (avisos, erros, prompts)."""
    embed = discord.Embed(description=text, color=color)
    if title:
        embed.title = title
    return embed


# ---------------------------------------------------------------------------
# build_panel — painel de configuracao principal
# ---------------------------------------------------------------------------


def _fmt_linked_roles(guild: discord.Guild, linked_roles: dict) -> str:
    if not linked_roles:
        return "Nenhum cargo vinculado."
    lines = []
    for role_id, data in linked_roles.items():
        role = guild.get_role(int(role_id))
        role_txt = role.mention if role else f"Cargo removido ({role_id})"
        label = data.get("label") or _fmt_duration_from_seconds(data.get("seconds", 0))
        lines.append(f"{role_txt} • Duração: {label}")
    return "\n".join(lines)


def _fmt_logs(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "Não foi definido."
    ch = guild.get_channel(channel_id)
    return ch.mention if ch else "Canal removido"


async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = {**DEFAULTS, **config.get(SECTION, {})}
    linked_roles = cfg.get("linked_roles", {})
    log_channel_id = cfg.get("log_channel_id")

    embed = discord.Embed(color=0x8B5CF6)
    embed.set_author(
        name="Nix - Painel de VIP",
        icon_url=bot.user.display_avatar.url if bot.user else discord.Embed.Empty,
    )
    embed.description = (
        f"Olá! Bem-vindo(a) ao painel dos VIP'S {guild.name}.\n"
        "Para obter mais informações, clique em algum botão abaixo."
    )
    embed.add_field(
        name="Cargos vinculados:",
        value=_fmt_linked_roles(guild, linked_roles),
        inline=False,
    )
    embed.add_field(
        name="Logs Vip",
        value=_fmt_logs(guild, log_channel_id),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(
        text=f"Página: VIP • Hoje às {datetime.now().strftime('%H:%M')}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ---------------------------------------------------------------------------
# Log de auditoria
# ---------------------------------------------------------------------------


async def _send_log(
    bot,
    guild: discord.Guild,
    action: str,
    member: discord.Member,
    role: discord.Role | None,
    admin: discord.abc.User,
    duration_label: str | None = None,
    expires_at: int | None = None,
    reason: str | None = None,
) -> None:
    full_config = bot.get_guild_config(guild.id)
    cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
    channel_id = cfg.get("log_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if channel is None:
        return

    embed = discord.Embed(title="Registo de VIP", color=0x8B5CF6)
    embed.add_field(name="Membro", value=f"{member.mention} ({member.id})", inline=False)
    embed.add_field(name="Responsável", value=f"{admin.mention} ({admin.id})", inline=False)
    embed.add_field(name="Ação", value=action, inline=False)
    embed.add_field(
        name="Cargo VIP",
        value=role.mention if role else "Cargo removido",
        inline=False,
    )
    if duration_label:
        expira_txt = f"<t:{expires_at}:F>" if expires_at else "Indefinido"
        embed.add_field(name="Duração", value=f"{duration_label}\nExpira: {expira_txt}", inline=False)
    if reason:
        embed.add_field(name="Motivo", value=reason, inline=False)

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(
        text=f"{guild.name} • {datetime.now().strftime('%d/%m/%Y %H:%M')}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )

    try:
        await channel.send(embed=embed)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# Modal — Remover cargo VIP do sistema
# ---------------------------------------------------------------------------


class RemoverVipModal(discord.ui.Modal, title="Remover Cargo VIP"):
    entrada = discord.ui.TextInput(
        label="Cargo VIP",
        placeholder="Mencione ou informe o ID do cargo vinculado",
        required=True,
        max_length=30,
    )

    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__()
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        guild = interaction.guild
        role = _resolve_role(guild, self.entrada.value)

        full_config = self._bot.get_guild_config(guild.id)
        section_cfg = full_config.setdefault(SECTION, {})
        linked_roles = section_cfg.setdefault("linked_roles", {})

        if role is not None:
            linked_roles.pop(str(role.id), None)
            await _save(self._bot, guild.id, full_config)

        embed = await build_panel(guild, self._bot, full_config)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.edit_original_response(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Modal — Definir canal de Logs
# ---------------------------------------------------------------------------


class LogsModal(discord.ui.Modal, title="Definir Canal de Logs"):
    canal = discord.ui.TextInput(
        label="Canal de Logs (ID ou #nome)",
        placeholder="Ex: 123456789012345678 ou deixe vazio para remover",
        required=False,
        max_length=30,
    )

    def __init__(self, bot, owner_id: int, module_slug: str, current_cfg: dict) -> None:
        super().__init__()
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        if current_cfg.get("log_channel_id"):
            self.canal.default = str(current_cfg["log_channel_id"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        guild = interaction.guild

        full_config = self._bot.get_guild_config(guild.id)
        section_cfg = full_config.setdefault(SECTION, {})
        section_cfg["log_channel_id"] = _resolve_channel(guild, self.canal.value)
        await _save(self._bot, guild.id, full_config)

        embed = await build_panel(guild, self._bot, full_config)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.edit_original_response(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Modal — Prolongar VIP existente
# ---------------------------------------------------------------------------


class ProlongarModal(discord.ui.Modal, title="Prolongar VIP"):
    duracao = discord.ui.TextInput(
        label="Tempo adicional",
        placeholder="Ex: 7d, 12h, 30m",
        required=True,
        max_length=30,
    )

    def __init__(self, member_card_view: "MemberCardView") -> None:
        super().__init__()
        self._view = member_card_view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        parsed = _parse_duration(self.duracao.value)
        if parsed is None:
            await interaction.response.send_message(embed=_info_embed("Duração inválida."), ephemeral=True)
            return
        seconds, label = parsed
        await self._view.prolongar(interaction, seconds, label)


# ---------------------------------------------------------------------------
# Botoes do painel de configuracao
# ---------------------------------------------------------------------------


class _BtnAdicionarVip(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Adicionar VIP", style=discord.ButtonStyle.success, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        prompt_embed = _info_embed(
            "Mencione o cargo VIP e a duração diretamente no chat.\n\n"
            "**Exemplo:** `@vip 30d`  |  `@vip 48h`  |  `@vip 1d12h`\n\n"
            "Você tem 60 segundos para responder.",
            title="Adicionar Cargo VIP",
        )
        await interaction.response.send_message(embed=prompt_embed, ephemeral=True)

        guild = interaction.guild
        channel = interaction.channel
        panel_message = interaction.message

        def check(m: discord.Message) -> bool:
            return m.author.id == self._owner_id and m.channel.id == channel.id

        try:
            msg = await interaction.client.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=_info_embed("Tempo esgotado. Clique novamente em Adicionar VIP para tentar de novo."),
                ephemeral=True,
            )
            return

        raw = msg.content.strip()
        tokens = raw.split(None, 1)

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        if len(tokens) < 2:
            await interaction.followup.send(
                embed=_info_embed("Formato inválido. Utilize por exemplo: `@vip 30d`."), ephemeral=True
            )
            return

        role = _resolve_role(guild, tokens[0])
        if role is None:
            await interaction.followup.send(
                embed=_info_embed("Não encontrei esse cargo no servidor."), ephemeral=True
            )
            return

        parsed = _parse_duration(tokens[1])
        if parsed is None:
            await interaction.followup.send(
                embed=_info_embed(
                    "Duração inválida. Utilize combinações de `d` (dias), `h` (horas) e "
                    "`m` (minutos). Ex: `30d`, `48h`, `1d12h`."
                ),
                ephemeral=True,
            )
            return

        seconds, label = parsed

        full_config = self._bot.get_guild_config(guild.id)
        section_cfg = full_config.setdefault(SECTION, {})
        linked_roles = section_cfg.setdefault("linked_roles", {})
        linked_roles[str(role.id)] = {"seconds": seconds, "label": label}
        await _save(self._bot, guild.id, full_config)

        embed = await build_panel(guild, self._bot, full_config)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        if panel_message is not None:
            try:
                await panel_message.edit(embed=embed, view=view)
            except discord.HTTPException:
                pass

        await interaction.followup.send(
            embed=_info_embed(f"Cargo {role.mention} vinculado com sucesso! Duração: {label}."),
            ephemeral=True,
        )


class _BtnRemoverVip(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Remover VIP", style=discord.ButtonStyle.danger, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return
        await interaction.response.send_modal(
            RemoverVipModal(self._bot, self._owner_id, self._module_slug)
        )


class _BtnDefinirLogs(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Definir Logs", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return
        await interaction.response.send_modal(
            LogsModal(self._bot, self._owner_id, self._module_slug, self._cfg)
        )


class _BtnGerenciarMembro(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Gerenciar VIP do Membro", style=discord.ButtonStyle.primary, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
        linked_roles = cfg.get("linked_roles", {})

        if not linked_roles:
            await interaction.response.send_message(
                embed=_info_embed("Nenhum cargo VIP vinculado. Utilize Adicionar VIP primeiro."),
                ephemeral=True,
            )
            return

        view = RoleFilterView(self._bot, self._owner_id, self._module_slug, linked_roles, guild)
        embed = _info_embed(
            "Selecione o cargo VIP para ver os membros que o possuem:",
            title="Gerenciar VIP do Membro",
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# ConfigView principal
# ---------------------------------------------------------------------------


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
        self._setup_items()

    def _setup_items(self) -> None:
        module_slug = self.module_slug

        to_keep = []
        for item in self.children:
            cls_name = type(item).__name__
            if cls_name in ("BackToModuleButton", "HomeButton"):
                to_keep.append(item)

        self.clear_items()

        guild_id = getattr(self.bot, "_last_guild_id", None)
        cfg: dict = dict(DEFAULTS)
        if guild_id:
            full = self.bot.get_guild_config(guild_id)
            cfg = {**DEFAULTS, **full.get(SECTION, {})}

        for item in to_keep:
            if type(item).__name__ == "BackToModuleButton":
                self.add_item(item)

        self.add_item(_BtnAdicionarVip(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnRemoverVip(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnDefinirLogs(self.bot, self.owner_id, module_slug, cfg))
        self.add_item(_BtnGerenciarMembro(self.bot, self.owner_id, module_slug))

        for item in to_keep:
            if type(item).__name__ == "HomeButton":
                self.add_item(item)


# ---------------------------------------------------------------------------
# Selecao de cargo + membro — "Gerenciar VIP do Membro"
# ---------------------------------------------------------------------------


class _LinkedRoleFilterSelect(discord.ui.Select):
    """Mostra apenas os cargos presentes em 'Cargos vinculados:'."""

    def __init__(self, guild: discord.Guild, linked_roles: dict) -> None:
        options = []
        for role_id, data in linked_roles.items():
            role = guild.get_role(int(role_id))
            label = role.name if role else f"Cargo removido ({role_id})"
            label_dur = data.get("label", "")
            options.append(discord.SelectOption(label=f"{label} • {label_dur}"[:100], value=role_id))
        super().__init__(placeholder="Selecione o cargo VIP...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: RoleFilterView = self.view
        await view.show_members(interaction, self.values[0])


class RoleFilterView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, linked_roles: dict, guild: discord.Guild) -> None:
        super().__init__(timeout=180)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self.add_item(_LinkedRoleFilterSelect(guild, linked_roles))

    async def show_members(self, interaction: discord.Interaction, role_id_str: str) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        role = guild.get_role(int(role_id_str))

        if role is None:
            embed = _info_embed(
                "Este cargo não existe mais no servidor.",
                title="Gerenciar VIP do Membro",
            )
            await interaction.response.edit_message(embed=embed, view=self)
            return

        # Usa a filiação real do cargo no Discord (fonte da verdade), e não apenas
        # o historico interno em active_vips — assim funciona mesmo que o cargo
        # tenha sido atribuido manualmente ou fora do fluxo do bot.
        members = [m for m in role.members if not m.bot]

        if not members:
            embed = _info_embed(
                "Nenhum membro possui este cargo VIP no momento.",
                title="Gerenciar VIP do Membro",
            )
            await interaction.response.edit_message(embed=embed, view=self)
            return

        options = [
            discord.SelectOption(label=m.display_name[:100], value=str(m.id), description=f"ID: {m.id}")
            for m in members[:25]
        ]

        view = MemberFilterSelectView(self._bot, self._owner_id, self._module_slug, options)
        embed = _info_embed(
            f"Selecione um membro com o cargo {role.mention}:",
            title="Gerenciar VIP do Membro",
        )
        await interaction.response.edit_message(embed=embed, view=view)


class _MemberFilterSelect(discord.ui.Select):
    def __init__(self, bot, owner_id: int, module_slug: str, options: list[discord.SelectOption]) -> None:
        super().__init__(placeholder="Selecione um membro...", options=options, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        member = guild.get_member(int(self.values[0]))
        if member is None:
            await interaction.response.send_message(
                embed=_info_embed("Membro não encontrado no servidor."), ephemeral=True
            )
            return

        full_config = self._bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

        embed = _build_member_card_embed(guild, member, cfg)
        view = MemberCardView(self._bot, self._owner_id, self._module_slug, member.id, guild, cfg)
        await interaction.response.edit_message(embed=embed, view=view)


class MemberFilterSelectView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, options: list[discord.SelectOption]) -> None:
        super().__init__(timeout=180)
        self.add_item(_MemberFilterSelect(bot, owner_id, module_slug, options))


# ---------------------------------------------------------------------------
# Ficha de VIP do membro
# ---------------------------------------------------------------------------


def _build_member_card_embed(guild: discord.Guild, member: discord.Member, cfg: dict) -> discord.Embed:
    vips = _get_member_vips(cfg, member.id)

    embed = discord.Embed(title=f"Ficha de VIP • {member.display_name}", color=0x8B5CF6)
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Membro", value=f"{member.mention} ({member.id})", inline=False)

    if not vips:
        embed.add_field(name="VIPs Ativos", value="Este membro não possui VIP ativo.", inline=False)
    else:
        for idx, vip in enumerate(vips, start=1):
            role = guild.get_role(vip["role_id"])
            role_txt = role.mention if role else f"Cargo removido ({vip['role_id']})"
            inicio = f"<t:{vip['granted_at']}:f>"
            fim = f"<t:{vip['expires_at']}:R>"
            embed.add_field(
                name=f"VIP #{idx} — {role_txt}",
                value=f"Início: {inicio}\nExpira: {fim}",
                inline=False,
            )

    # Avisa se o membro possui algum cargo vinculado que nao esta registado no
    # sistema (ex.: cargo atribuido manualmente por fora do painel).
    linked_roles = cfg.get("linked_roles", {})
    tracked_role_ids = {vip["role_id"] for vip in vips}
    untracked = []
    for role_id_str in linked_roles:
        role = guild.get_role(int(role_id_str))
        if role and role in member.roles and role.id not in tracked_role_ids:
            untracked.append(role.mention)
    if untracked:
        embed.add_field(
            name="Cargos sem registo",
            value=(
                "Este membro possui " + ", ".join(untracked) + " sem controle de expiração no sistema "
                "(atribuído manualmente). Utilize o menu acima para vincular corretamente."
            ),
            inline=False,
        )

    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


class _GrantRoleSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild, linked_roles: dict) -> None:
        options = []
        for role_id, data in linked_roles.items():
            role = guild.get_role(int(role_id))
            label = role.name if role else f"Cargo removido ({role_id})"
            label_dur = data.get("label", "")
            options.append(discord.SelectOption(label=f"{label} • {label_dur}"[:100], value=role_id))
        super().__init__(placeholder="Conceder / alterar cargo VIP...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: MemberCardView = self.view
        await view.handle_role_select(interaction, self.values[0])


class _ExistingVipSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild, vips: list[dict]) -> None:
        options = []
        for idx, vip in enumerate(vips):
            role = guild.get_role(vip["role_id"])
            label = role.name if role else f"Cargo removido ({vip['role_id']})"
            options.append(discord.SelectOption(label=f"#{idx + 1} — {label}"[:100], value=str(idx)))
        super().__init__(placeholder="Selecione o VIP ativo...", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: MemberCardView = self.view
        view.selected_index = int(self.values[0])
        await interaction.response.defer()


class MemberCardView(discord.ui.View):
    def __init__(
        self,
        bot,
        owner_id: int,
        module_slug: str,
        member_id: int,
        guild: discord.Guild,
        cfg: dict,
    ) -> None:
        super().__init__(timeout=300)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self.member_id = member_id
        self.selected_index: int | None = None
        self._altering = False
        self._build_items(guild, cfg)

    def _reload(self, guild: discord.Guild) -> tuple[dict, dict]:
        full_config = self._bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
        return full_config, cfg

    def _build_items(self, guild: discord.Guild, cfg: dict) -> None:
        self.clear_items()
        linked_roles = cfg.get("linked_roles", {})
        vips = _get_member_vips(cfg, self.member_id)

        if linked_roles:
            self.add_item(_GrantRoleSelect(guild, linked_roles))

        if vips:
            self.add_item(_ExistingVipSelect(guild, vips))
            if self.selected_index is None or self.selected_index >= len(vips):
                self.selected_index = 0
        else:
            self.selected_index = None

        disabled = self.selected_index is None

        btn_renovar = discord.ui.Button(label="Renovar", style=discord.ButtonStyle.success, row=2, disabled=disabled)
        btn_renovar.callback = self._on_renovar
        self.add_item(btn_renovar)

        btn_prolongar = discord.ui.Button(label="Prolongar", style=discord.ButtonStyle.primary, row=2, disabled=disabled)
        btn_prolongar.callback = self._on_prolongar
        self.add_item(btn_prolongar)

        btn_alterar = discord.ui.Button(label="Alterar", style=discord.ButtonStyle.secondary, row=2, disabled=disabled)
        btn_alterar.callback = self._on_alterar
        self.add_item(btn_alterar)

        btn_remover = discord.ui.Button(label="Remover", style=discord.ButtonStyle.danger, row=2, disabled=disabled)
        btn_remover.callback = self._on_remover
        self.add_item(btn_remover)

    def _check_owner(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self._owner_id

    async def handle_role_select(self, interaction: discord.Interaction, role_id_str: str) -> None:
        if not self._check_owner(interaction):
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        full_config, cfg = self._reload(guild)
        linked_roles = cfg.get("linked_roles", {})
        data = linked_roles.get(role_id_str)
        role = guild.get_role(int(role_id_str))
        member = guild.get_member(self.member_id)

        if data is None or role is None or member is None:
            await interaction.response.send_message(
                embed=_info_embed("Cargo vinculado ou membro nao encontrado."), ephemeral=True
            )
            return

        seconds = data.get("seconds", 0)
        label = data.get("label") or _fmt_duration_from_seconds(seconds)
        now_ts = int(datetime.now(timezone.utc).timestamp())
        expires_at = now_ts + seconds

        section_cfg = full_config.setdefault(SECTION, {})
        active_vips = section_cfg.setdefault("active_vips", {})
        member_vips = active_vips.setdefault(str(self.member_id), [])

        is_alter = self._altering and self.selected_index is not None and self.selected_index < len(member_vips)

        if is_alter:
            old = member_vips[self.selected_index]
            old_role = guild.get_role(old["role_id"])
            if old_role and old_role in member.roles:
                try:
                    await member.remove_roles(old_role, reason="VIP alterado")
                except discord.HTTPException:
                    pass
            member_vips[self.selected_index] = {
                "role_id": role.id,
                "granted_at": now_ts,
                "expires_at": expires_at,
                "label": label,
            }
            action = "Alterar"
        else:
            member_vips.append({
                "role_id": role.id,
                "granted_at": now_ts,
                "expires_at": expires_at,
                "label": label,
            })
            action = "Conceder"

        try:
            await member.add_roles(role, reason=f"VIP concedido por {interaction.user}")
        except discord.HTTPException:
            pass

        self._altering = False
        await _save(self._bot, guild.id, full_config)
        await _send_log(self._bot, guild, action, member, role, interaction.user, label, expires_at)

        _, cfg2 = self._reload(guild)
        embed = _build_member_card_embed(guild, member, cfg2)
        self._build_items(guild, cfg2)
        await interaction.response.edit_message(embed=embed, view=self)

    async def _on_renovar(self, interaction: discord.Interaction) -> None:
        if not self._check_owner(interaction):
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        full_config, cfg = self._reload(guild)
        member_vips = cfg.get("active_vips", {}).get(str(self.member_id), [])
        if self.selected_index is None or self.selected_index >= len(member_vips):
            await interaction.response.send_message(embed=_info_embed("Selecione um VIP válido."), ephemeral=True)
            return

        vip = member_vips[self.selected_index]
        role = guild.get_role(vip["role_id"])
        member = guild.get_member(self.member_id)

        linked = cfg.get("linked_roles", {}).get(str(vip["role_id"]))
        seconds = linked.get("seconds") if linked else max(vip["expires_at"] - vip["granted_at"], 0)
        label = (linked.get("label") if linked else vip.get("label")) or _fmt_duration_from_seconds(seconds)

        now_ts = int(datetime.now(timezone.utc).timestamp())
        vip["granted_at"] = now_ts
        vip["expires_at"] = now_ts + seconds
        vip["label"] = label

        section_cfg = full_config.setdefault(SECTION, {})
        active_vips = section_cfg.setdefault("active_vips", {})
        active_vips[str(self.member_id)] = member_vips
        await _save(self._bot, guild.id, full_config)

        if member and role:
            await _send_log(self._bot, guild, "Renovar", member, role, interaction.user, label, vip["expires_at"])

        _, cfg2 = self._reload(guild)
        embed = _build_member_card_embed(guild, member, cfg2)
        self._build_items(guild, cfg2)
        await interaction.response.edit_message(embed=embed, view=self)

    async def _on_prolongar(self, interaction: discord.Interaction) -> None:
        if not self._check_owner(interaction):
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return
        if self.selected_index is None:
            await interaction.response.send_message(embed=_info_embed("Selecione um VIP válido."), ephemeral=True)
            return
        await interaction.response.send_modal(ProlongarModal(self))

    async def prolongar(self, interaction: discord.Interaction, seconds: int, label: str) -> None:
        guild = interaction.guild
        full_config, cfg = self._reload(guild)
        member_vips = cfg.get("active_vips", {}).get(str(self.member_id), [])
        if self.selected_index is None or self.selected_index >= len(member_vips):
            await interaction.response.send_message(embed=_info_embed("Selecione um VIP válido."), ephemeral=True)
            return

        vip = member_vips[self.selected_index]
        vip["expires_at"] = vip["expires_at"] + seconds

        section_cfg = full_config.setdefault(SECTION, {})
        active_vips = section_cfg.setdefault("active_vips", {})
        active_vips[str(self.member_id)] = member_vips
        await _save(self._bot, guild.id, full_config)

        member = guild.get_member(self.member_id)
        role = guild.get_role(vip["role_id"])
        if member and role:
            await _send_log(self._bot, guild, "Prolongar", member, role, interaction.user, label, vip["expires_at"])

        _, cfg2 = self._reload(guild)
        embed = _build_member_card_embed(guild, member, cfg2)
        self._build_items(guild, cfg2)
        await interaction.response.edit_message(embed=embed, view=self)

    async def _on_alterar(self, interaction: discord.Interaction) -> None:
        if not self._check_owner(interaction):
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return
        if self.selected_index is None:
            await interaction.response.send_message(embed=_info_embed("Selecione um VIP válido."), ephemeral=True)
            return
        self._altering = True
        await interaction.response.send_message(
            embed=_info_embed(
                "Selecione o novo cargo no menu 'Conceder / alterar cargo VIP' acima para concluir a alteração."
            ),
            ephemeral=True,
        )

    async def _on_remover(self, interaction: discord.Interaction) -> None:
        if not self._check_owner(interaction):
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        full_config, cfg = self._reload(guild)
        member_vips = cfg.get("active_vips", {}).get(str(self.member_id), [])
        if self.selected_index is None or self.selected_index >= len(member_vips):
            await interaction.response.send_message(embed=_info_embed("Selecione um VIP válido."), ephemeral=True)
            return

        vip = member_vips.pop(self.selected_index)
        role = guild.get_role(vip["role_id"])
        member = guild.get_member(self.member_id)

        if member and role and role in member.roles:
            try:
                await member.remove_roles(role, reason=f"VIP removido por {interaction.user}")
            except discord.HTTPException:
                pass

        section_cfg = full_config.setdefault(SECTION, {})
        active_vips = section_cfg.setdefault("active_vips", {})
        if member_vips:
            active_vips[str(self.member_id)] = member_vips
        else:
            active_vips.pop(str(self.member_id), None)
        await _save(self._bot, guild.id, full_config)

        if member and role:
            await _send_log(self._bot, guild, "Remover", member, role, interaction.user, vip.get("label"), vip.get("expires_at"))

        self.selected_index = None
        _, cfg2 = self._reload(guild)
        embed = _build_member_card_embed(guild, member, cfg2)
        self._build_items(guild, cfg2)
        await interaction.response.edit_message(embed=embed, view=self)


# ---------------------------------------------------------------------------
# Cog — verificacao automatica de expiracao
# ---------------------------------------------------------------------------


class VipCog(commands.Cog, name="VippVipCog"):
    """Remove automaticamente cargos VIP expirados e regista no canal de logs."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._check_expired.start()

    def cog_unload(self) -> None:
        self._check_expired.cancel()

    @tasks.loop(minutes=5)
    async def _check_expired(self) -> None:
        now_ts = int(datetime.now(timezone.utc).timestamp())

        for guild in self.bot.guilds:
            full_config = self.bot.get_guild_config(guild.id)
            cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
            active_vips = cfg.get("active_vips", {})
            changed = False

            for member_id_str, vips in list(active_vips.items()):
                remaining = []
                for vip in vips:
                    if vip.get("expires_at", 0) <= now_ts:
                        member = guild.get_member(int(member_id_str))
                        role = guild.get_role(vip["role_id"])

                        if member and role and role in member.roles:
                            try:
                                await member.remove_roles(role, reason="VIP expirado")
                            except discord.HTTPException:
                                pass

                        if member and role:
                            await _send_log(
                                self.bot,
                                guild,
                                "Remover (expirado)",
                                member,
                                role,
                                self.bot.user,
                                vip.get("label"),
                                vip.get("expires_at"),
                            )

                        changed = True
                    else:
                        remaining.append(vip)

                if remaining:
                    active_vips[member_id_str] = remaining
                else:
                    active_vips.pop(member_id_str, None)

            if changed:
                section_cfg = full_config.setdefault(SECTION, {})
                section_cfg["active_vips"] = active_vips
                await _save(self.bot, guild.id, full_config)

    @_check_expired.before_loop
    async def _before_check(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(VipCog(bot))
