from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.panels import SectionConfigView, build_section_panel

# ---------------------------------------------------------------------------
# Registo no menu
# ---------------------------------------------------------------------------
MENU_INFO = {
    "name":        "Indicação",
    "description": "Sistema de rastreamento de indicações e convites do servidor.",
}

SECTION     = "config_help_referral"
TITLE       = "Indicação"
DESCRIPTION = "Sistema de rastreamento de indicações e convites do servidor."

DEFAULTS: dict[str, Any] = {
    "enabled":            False,
    "log_channel_id":     None,
    "ranking_channel_id": None,
    "anti_fraud_enabled": True,
    "rewards_enabled":    True,
    "rewards":            [],
    "blocked_users":      [],
    "invite_data":        {},
    "fraud_log":          [],
}


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = copy.deepcopy(value)
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


def _get_user_data(cfg: dict, user_id: str) -> dict:
    uid = str(user_id)
    if uid not in cfg["invite_data"]:
        cfg["invite_data"][uid] = {
            "total": 0, "week": 0, "month": 0,
            "week_start": _now_ts(), "month_start": _now_ts(),
        }
    return cfg["invite_data"][uid]


def _reset_periods(ud: dict) -> None:
    now = _now_ts()
    if now - ud.get("week_start",  0) > 7  * 86400:
        ud["week"]  = 0
        ud["week_start"]  = now
    if now - ud.get("month_start", 0) > 30 * 86400:
        ud["month"] = 0
        ud["month_start"] = now


def _is_blocked(cfg: dict, user_id: int) -> bool:
    return user_id in cfg.get("blocked_users", [])


def _total_invites(cfg: dict) -> int:
    return sum(v.get("total", 0) for v in cfg.get("invite_data", {}).values())


def _top_inviter(cfg: dict, guild: discord.Guild, key: str = "total") -> str:
    data: dict = cfg.get("invite_data", {})
    if not data:
        return "nenhum"
    top = max(data.items(), key=lambda x: x[1].get(key, 0))
    if top[1].get(key, 0) == 0:
        return "nenhum"
    m = guild.get_member(int(top[0]))
    name = m.display_name if m else f"ID {top[0]}"
    return f"{name} ({top[1].get(key, 0)})"


def _status(enabled: bool) -> str:
    return "Ativo" if enabled else "Inativo"


# ---------------------------------------------------------------------------
# Branding dos embeds
# ---------------------------------------------------------------------------

def _apply_branding(
    embed: discord.Embed,
    bot: Any,
    guild: discord.Guild,
    footer_text: str,
) -> discord.Embed:
    bot_user: discord.ClientUser | None = getattr(bot, "user", None)
    if bot_user and bot_user.display_avatar:
        embed.set_thumbnail(url=bot_user.display_avatar.url)
    guild_icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=f"{guild.name}  |  {footer_text}", icon_url=guild_icon)
    embed.timestamp = discord.utils.utcnow()
    return embed


# ---------------------------------------------------------------------------
# Panel builder  (compatibilidade com o menu principal do bot)
# ---------------------------------------------------------------------------

async def build_panel(
    guild:    discord.Guild,
    bot:      Any,
    config:   Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, discord.ui.View]:
    real_owner = owner_id or (guild.owner_id or 0)
    view  = MainPanelView(bot, guild, real_owner)
    embed = view._embed()
    return embed, view


# ---------------------------------------------------------------------------
# Config view  (compatibilidade com o menu)
# ---------------------------------------------------------------------------

class ConfigView(SectionConfigView):
    def __init__(self, bot: Any, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot, owner_id, module_slug,
            section=SECTION, title=TITLE,
            description=DESCRIPTION, defaults=DEFAULTS,
        )


# ===========================================================================
# _BasePanelView — mixin partilhado por todos os sub-painéis
# ===========================================================================

class _BasePanelView(discord.ui.View):

    def __init__(self, bot: Any, guild: discord.Guild, owner_id: int) -> None:
        super().__init__(timeout=600)
        self.bot      = bot
        self.guild    = guild
        self.owner_id = owner_id
        self._msg: discord.Message | None = None

    def attach_message(self, msg: discord.Message) -> None:
        self._msg = msg

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Apenas quem abriu este painel pode interagir.", ephemeral=True
            )
            return False
        return True

    async def on_timeout(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True
        if self._msg:
            try:
                await self._msg.edit(view=self)
            except (discord.NotFound, discord.HTTPException):
                pass

    async def _atualizar(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(embed=self._embed(), view=self)

    def _go_main(self) -> tuple[discord.Embed, "MainPanelView"]:
        """Retorna embed + view do painel principal prontos para usar."""
        view  = MainPanelView(self.bot, self.guild, self.owner_id)
        embed = view._embed()
        return embed, view

    def _embed(self) -> discord.Embed:  # pragma: no cover
        raise NotImplementedError


# ===========================================================================
# PAINEL PRINCIPAL
#
#  Layout de botões (4 por linha, organizado e didático):
#
#  Row 0 │ [         Ativar / Desativar Sistema         ]   ← toggle full width
#  Row 1 │ [ Travar Convites ] [ Recompensas ] [ Ranking ] [ Logs ]
#  Row 2 │ [ Configurações  ] [ Listas       ]
# ===========================================================================

class MainPanelView(_BasePanelView):

    def __init__(self, bot: Any, guild: discord.Guild, owner_id: int) -> None:
        super().__init__(bot, guild, owner_id)
        self._sync_toggle()

    def _sync_toggle(self) -> None:
        enabled = _cfg(self.bot, self.guild.id).get("enabled", False)
        for child in self.children:
            if isinstance(child, discord.ui.Button) and child.custom_id == "main_toggle":
                child.label = "Desativar Sistema" if enabled else "Ativar Sistema"
                child.style = (
                    discord.ButtonStyle.danger if enabled
                    else discord.ButtonStyle.success
                )
                break

    def _embed(self) -> discord.Embed:
        cfg         = _cfg(self.bot, self.guild.id)
        enabled     = cfg.get("enabled",            False)
        rewards_on  = cfg.get("rewards_enabled",    True)
        fraud_on    = cfg.get("anti_fraud_enabled",  True)
        log_ch      = self.guild.get_channel(cfg.get("log_channel_id")     or 0)
        rank_ch     = self.guild.get_channel(cfg.get("ranking_channel_id") or 0)
        total_inv   = _total_invites(cfg)
        tracked     = len(cfg.get("invite_data",   {}))
        blocked     = len(cfg.get("blocked_users", []))
        rewards_cnt = len(cfg.get("rewards",       []))
        frauds      = len(cfg.get("fraud_log",     []))
        top         = _top_inviter(cfg, self.guild)

        embed = discord.Embed(title="Sistema de Indicações e Convites", color=0x5865F2)

        embed.add_field(
            name="Status do Sistema",
            value=(
                f"Sistema        `{_status(enabled)}`\n"
                f"Recompensas    `{_status(rewards_on)}`\n"
                f"Anti-Fraude    `{_status(fraud_on)}`"
            ),
            inline=True,
        )
        embed.add_field(
            name="Estatísticas",
            value=(
                f"Total de convites    `{total_inv}`\n"
                f"Membros rastreados   `{tracked}`\n"
                f"Top convidador       {top}"
            ),
            inline=True,
        )
        embed.add_field(name="\u200b", value="\u200b", inline=False)
        embed.add_field(
            name="Controlo",
            value=(
                f"Usuários bloqueados    `{blocked}`\n"
                f"Recompensas config.    `{rewards_cnt}`\n"
                f"Alertas de fraude      `{frauds}`"
            ),
            inline=True,
        )
        embed.add_field(
            name="Canais Configurados",
            value=(
                f"Logs       {log_ch.mention  if log_ch  else '`não definido`'}\n"
                f"Ranking    {rank_ch.mention if rank_ch else '`não definido`'}"
            ),
            inline=True,
        )
        return _apply_branding(embed, self.bot, self.guild, "Painel Principal")

    async def _atualizar(self, interaction: discord.Interaction) -> None:
        self._sync_toggle()
        await interaction.response.edit_message(embed=self._embed(), view=self)

    # ── Row 0 — toggle (único, destaque) ──────────────────────────────────
    @discord.ui.button(
        label="Ativar Sistema",
        style=discord.ButtonStyle.success,
        custom_id="main_toggle",
        row=0,
    )
    async def btn_toggle(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, self.guild.id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(self.bot)
        await self._atualizar(interaction)

    # ── Row 1 — 4 botões de navegação ─────────────────────────────────────
    @discord.ui.button(label="Travar Convites", style=discord.ButtonStyle.secondary, row=1)
    async def btn_travar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        view = TravarConvitesView(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=view._embed(), view=view)

    @discord.ui.button(label="Recompensas", style=discord.ButtonStyle.secondary, row=1)
    async def btn_recompensas(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        view = RecompensasView(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=view._embed(), view=view)

    @discord.ui.button(label="Ranking", style=discord.ButtonStyle.secondary, row=1)
    async def btn_ranking(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        view = RankingView(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=view._embed(), view=view)

    @discord.ui.button(label="Logs", style=discord.ButtonStyle.secondary, row=1)
    async def btn_logs(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        view = LogsView(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=view._embed(), view=view)

    # ── Row 2 — botões restantes ───────────────────────────────────────────
    @discord.ui.button(label="Configurações", style=discord.ButtonStyle.secondary, row=2)
    async def btn_config(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        view = ConfiguraçõesView(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=view._embed(), view=view)

    @discord.ui.button(label="Listas", style=discord.ButtonStyle.secondary, row=2)
    async def btn_listas(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        view = ListasView(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=view._embed(), view=view)


# ===========================================================================
# TRAVAR CONVITES
#
#  Row 0 │ [ Bloquear Usuário ]  [ Desbloquear Usuário ]
#  Row 1 │ [ Atualizar     ]  [ Início           ]
# ===========================================================================

class TravarConvitesView(_BasePanelView):

    def _embed(self) -> discord.Embed:
        cfg     = _cfg(self.bot, self.guild.id)
        blocked: list = cfg.get("blocked_users", [])

        lines = []
        for uid in blocked[:10]:
            m    = self.guild.get_member(uid)
            name = m.display_name if m else f"ID {uid}"
            ref  = m.mention if m else f"`{uid}`"
            lines.append(f"{ref}  ({name})")

        blocked_text = "\n".join(lines) if lines else "Nenhum usuário bloqueado."
        if len(blocked) > 10:
            blocked_text += f"\n... e mais {len(blocked) - 10}"

        embed = discord.Embed(title="Controlo de Convites — Travamento", color=0xED4245)
        embed.add_field(
            name="Resumo",
            value=(
                f"Usuários bloqueados    `{len(blocked)}`\n"
                "Convites de bloqueados são removidos automaticamente."
            ),
            inline=False,
        )
        embed.add_field(name="Lista de Bloqueados", value=blocked_text, inline=False)
        return _apply_branding(embed, self.bot, self.guild, "Travar Convites")

    # Row 0
    @discord.ui.button(label="Bloquear Usuário",    style=discord.ButtonStyle.danger,   row=0)
    async def btn_block(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(BlockUserModal(self.bot, self.guild, self))

    @discord.ui.button(label="Desbloquear Usuário", style=discord.ButtonStyle.success,  row=0)
    async def btn_unblock(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(UnblockUserModal(self.bot, self.guild, self))

    # Row 1
    @discord.ui.button(label="Atualizar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._atualizar(interaction)

    @discord.ui.button(label="Início", style=discord.ButtonStyle.primary, row=1)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed, view = self._go_main()
        await interaction.response.edit_message(embed=embed, view=view)


class BlockUserModal(discord.ui.Modal, title="Bloquear Usuário"):
    user_id = discord.ui.TextInput(
        label="ID do Usuário",
        placeholder="Ex: 123456789012345678",
        max_length=30,
    )

    def __init__(self, bot: Any, guild: discord.Guild, parent: TravarConvitesView) -> None:
        super().__init__()
        self.bot    = bot
        self.guild  = guild
        self.parent = parent

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            uid = int(self.user_id.value.strip())
        except ValueError:
            await interaction.response.send_message("ID inválido.", ephemeral=True)
            return
        cfg     = _cfg(self.bot, self.guild.id)
        blocked: list = cfg.setdefault("blocked_users", [])
        if uid in blocked:
            await interaction.response.send_message("Usuário já está bloqueado.", ephemeral=True)
            return
        blocked.append(uid)
        _save(self.bot)
        m    = self.guild.get_member(uid)
        name = m.display_name if m else f"ID {uid}"
        await interaction.response.edit_message(embed=self.parent._embed(), view=self.parent)
        await interaction.followup.send(
            embed=discord.Embed(
                title="Convites Bloqueados",
                description=(
                    f"Usuário: {m.mention if m else name}\n\n"
                    "Todos os convites criados por este usuário serão removidos automaticamente."
                ),
                color=0xED4245,
            ),
            ephemeral=True,
        )


class UnblockUserModal(discord.ui.Modal, title="Desbloquear Usuário"):
    user_id = discord.ui.TextInput(
        label="ID do Usuário",
        placeholder="Ex: 123456789012345678",
        max_length=30,
    )

    def __init__(self, bot: Any, guild: discord.Guild, parent: TravarConvitesView) -> None:
        super().__init__()
        self.bot    = bot
        self.guild  = guild
        self.parent = parent

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            uid = int(self.user_id.value.strip())
        except ValueError:
            await interaction.response.send_message("ID inválido.", ephemeral=True)
            return
        cfg     = _cfg(self.bot, self.guild.id)
        blocked: list = cfg.get("blocked_users", [])
        if uid not in blocked:
            await interaction.response.send_message("Usuário não está bloqueado.", ephemeral=True)
            return
        blocked.remove(uid)
        _save(self.bot)
        m    = self.guild.get_member(uid)
        name = m.display_name if m else f"ID {uid}"
        await interaction.response.edit_message(embed=self.parent._embed(), view=self.parent)
        await interaction.followup.send(
            embed=discord.Embed(
                title="Bloqueio Removido",
                description=f"Usuário: {m.mention if m else name}\n\nPode criar convites normalmente.",
                color=0x57F287,
            ),
            ephemeral=True,
        )


# ===========================================================================
# RECOMPENSAS
#
#  Row 0 │ [ Adicionar Recompensa ]  [ Remover Recompensa ]
#  Row 1 │ [ Ativar / Desativar   ]  [ Resetar Todas     ]
#  Row 2 │ [ Atualizar            ]  [ Início            ]
# ===========================================================================

class RecompensasView(_BasePanelView):

    def _embed(self) -> discord.Embed:
        cfg        = _cfg(self.bot, self.guild.id)
        rewards    = cfg.get("rewards",          [])
        rewards_on = cfg.get("rewards_enabled", True)

        if rewards:
            lines = []
            for r in sorted(rewards, key=lambda x: x["invites"]):
                role  = self.guild.get_role(r["role_id"])
                rname = role.mention if role else f"ID {r['role_id']}"
                lines.append(f"{r['invites']:>4} convites   {rname}")
            table = "\n".join(lines)
        else:
            table = "Nenhuma recompensa configurada.\nUse Adicionar Recompensa para criar."

        embed = discord.Embed(title="Sistema de Recompensas", color=0xFEE75C)
        embed.add_field(
            name="Status",
            value=(
                f"Módulo    `{_status(rewards_on)}`\n"
                f"Total     `{len(rewards)}` recompensas configuradas"
            ),
            inline=False,
        )
        embed.add_field(name="Tabela de Recompensas", value=table, inline=False)
        return _apply_branding(embed, self.bot, self.guild, "Recompensas")

    # Row 0
    @discord.ui.button(label="Adicionar Recompensa", style=discord.ButtonStyle.success, row=0)
    async def btn_add(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(AddRewardModal(self.bot, self.guild, self))

    @discord.ui.button(label="Remover Recompensa", style=discord.ButtonStyle.danger, row=0)
    async def btn_remove(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(RemoveRewardModal(self.bot, self.guild, self))

    # Row 1
    @discord.ui.button(label="Ativar / Desativar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_toggle(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, self.guild.id)
        cfg["rewards_enabled"] = not cfg.get("rewards_enabled", True)
        _save(self.bot)
        await self._atualizar(interaction)

    @discord.ui.button(label="Resetar Todas", style=discord.ButtonStyle.danger, row=1)
    async def btn_reset(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, self.guild.id)
        cfg["rewards"] = []
        _save(self.bot)
        await self._atualizar(interaction)

    # Row 2
    @discord.ui.button(label="Atualizar", style=discord.ButtonStyle.secondary, row=2)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._atualizar(interaction)

    @discord.ui.button(label="Início", style=discord.ButtonStyle.primary, row=2)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed, view = self._go_main()
        await interaction.response.edit_message(embed=embed, view=view)


class AddRewardModal(discord.ui.Modal, title="Adicionar Recompensa"):
    invites = discord.ui.TextInput(
        label="Número de Convites",
        placeholder="Ex: 5",
        max_length=6,
    )
    role_id = discord.ui.TextInput(
        label="ID do Cargo",
        placeholder="Ex: 123456789012345678",
        max_length=30,
    )

    def __init__(self, bot: Any, guild: discord.Guild, parent: RecompensasView) -> None:
        super().__init__()
        self.bot    = bot
        self.guild  = guild
        self.parent = parent

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            inv = int(self.invites.value.strip())
            rid = int(self.role_id.value.strip())
        except ValueError:
            await interaction.response.send_message("Valores inválidos.", ephemeral=True)
            return
        role = self.guild.get_role(rid)
        if not role:
            await interaction.response.send_message("Cargo não encontrado.", ephemeral=True)
            return
        cfg = _cfg(self.bot, self.guild.id)
        cfg["rewards"] = [r for r in cfg.setdefault("rewards", []) if r["invites"] != inv]
        cfg["rewards"].append({"invites": inv, "role_id": rid})
        _save(self.bot)
        await interaction.response.edit_message(embed=self.parent._embed(), view=self.parent)
        await interaction.followup.send(
            embed=discord.Embed(
                title="Recompensa Adicionada",
                description=f"{inv} convites   {role.mention}",
                color=0x57F287,
            ),
            ephemeral=True,
        )


class RemoveRewardModal(discord.ui.Modal, title="Remover Recompensa"):
    invites = discord.ui.TextInput(
        label="Número de Convites da Recompensa",
        placeholder="Ex: 5",
        max_length=6,
    )

    def __init__(self, bot: Any, guild: discord.Guild, parent: RecompensasView) -> None:
        super().__init__()
        self.bot    = bot
        self.guild  = guild
        self.parent = parent

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            inv = int(self.invites.value.strip())
        except ValueError:
            await interaction.response.send_message("Valor inválido.", ephemeral=True)
            return
        cfg = _cfg(self.bot, self.guild.id)
        old = cfg.get("rewards", [])
        new = [r for r in old if r["invites"] != inv]
        if len(new) == len(old):
            await interaction.response.send_message(
                f"Nenhuma recompensa para {inv} convites.", ephemeral=True
            )
            return
        cfg["rewards"] = new
        _save(self.bot)
        await interaction.response.edit_message(embed=self.parent._embed(), view=self.parent)
        await interaction.followup.send(
            embed=discord.Embed(
                title="Recompensa Removida",
                description=f"Recompensa de {inv} convites foi removida.",
                color=0xED4245,
            ),
            ephemeral=True,
        )


# ===========================================================================
# RANKING
#
#  Row 0 │ [ Geral ]  [ Semanal ]  [ Mensal ]    ← modo activo = primary
#  Row 1 │ [ Atualizar ]  [ Início ]
# ===========================================================================

class RankingView(_BasePanelView):
    _MODES = {
        "total": "Ranking Geral",
        "week":  "Ranking Semanal",
        "month": "Ranking Mensal",
    }

    def __init__(
        self,
        bot:      Any,
        guild:    discord.Guild,
        owner_id: int,
        mode:     str = "total",
    ) -> None:
        super().__init__(bot, guild, owner_id)
        self.mode = mode
        self._highlight_mode()

    def _highlight_mode(self) -> None:
        mapping = {
            "total": self.btn_geral,
            "week":  self.btn_semanal,
            "month": self.btn_mensal,
        }
        for key, btn in mapping.items():
            btn.style = (
                discord.ButtonStyle.primary if key == self.mode
                else discord.ButtonStyle.secondary
            )

    def _embed(self) -> discord.Embed:
        cfg    = _cfg(self.bot, self.guild.id)
        data   = cfg.get("invite_data", {})
        medals = ["1.", "2.", "3."]
        top10  = sorted(
            data.items(), key=lambda x: x[1].get(self.mode, 0), reverse=True
        )[:10]

        lines = []
        for i, (uid, ud) in enumerate(top10):
            count = ud.get(self.mode, 0)
            if count == 0:
                break
            pos  = medals[i] if i < 3 else f"{i+1}."
            m    = self.guild.get_member(int(uid))
            name = m.display_name if m else f"ID {uid}"
            ref  = m.mention if m else f"`{uid}`"
            lines.append(f"{pos}  {ref}  {name}  `{count}` convites")

        ranking_text  = "\n".join(lines) if lines else "Nenhum dado disponível ainda."
        total_periodo = sum(v.get(self.mode, 0) for v in data.values())
        ativos        = sum(1 for v in data.values() if v.get(self.mode, 0) > 0)

        embed = discord.Embed(title=self._MODES[self.mode], color=0xF1C40F)
        embed.add_field(
            name="Estatísticas do Período",
            value=(
                f"Convites registados    `{total_periodo}`\n"
                f"Membros ativos         `{ativos}`"
            ),
            inline=False,
        )
        embed.add_field(name="Classificação", value=ranking_text, inline=False)
        return _apply_branding(embed, self.bot, self.guild, self._MODES[self.mode])

    # Row 0 — seleção de modo
    @discord.ui.button(label="Geral",   style=discord.ButtonStyle.primary,   row=0)
    async def btn_geral(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.mode = "total"
        self._highlight_mode()
        await self._atualizar(interaction)

    @discord.ui.button(label="Semanal", style=discord.ButtonStyle.secondary, row=0)
    async def btn_semanal(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.mode = "week"
        self._highlight_mode()
        await self._atualizar(interaction)

    @discord.ui.button(label="Mensal",  style=discord.ButtonStyle.secondary, row=0)
    async def btn_mensal(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.mode = "month"
        self._highlight_mode()
        await self._atualizar(interaction)

    # Row 1
    @discord.ui.button(label="Atualizar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._atualizar(interaction)

    @discord.ui.button(label="Início", style=discord.ButtonStyle.primary, row=1)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed, view = self._go_main()
        await interaction.response.edit_message(embed=embed, view=view)


# ===========================================================================
# LOGS
#
#  Row 0 │ [ Ver Contribuidores ]  [ Convites Bloqueados ]
#  Row 1 │ [ Log Anti-Fraude   ]  [ Atualizar        ]
#  Row 2 │ [ Início                                   ]
# ===========================================================================

class LogsView(_BasePanelView):

    def _embed(self) -> discord.Embed:
        cfg         = _cfg(self.bot, self.guild.id)
        log_ch      = self.guild.get_channel(cfg.get("log_channel_id") or 0)
        fraud_count = len(cfg.get("fraud_log",     []))
        blocked_cnt = len(cfg.get("blocked_users", []))
        total       = _total_invites(cfg)
        tracked     = len(cfg.get("invite_data",   {}))

        embed = discord.Embed(title="Sistema de Logs e Auditoria", color=0x5865F2)
        embed.add_field(
            name="Canal de Logs",
            value=log_ch.mention if log_ch else "Não configurado — aceda a Configurações",
            inline=False,
        )
        embed.add_field(
            name="Resumo de Atividade",
            value=(
                f"Convites totais registados    `{total}`\n"
                f"Membros rastreados            `{tracked}`\n"
                f"Usuários bloqueados           `{blocked_cnt}`\n"
                f"Alertas anti-fraude           `{fraud_count}`"
            ),
            inline=False,
        )
        embed.add_field(
            name="O que é Registado",
            value=(
                "Entradas de novos membros com origem do convite\n"
                "Saídas de membros do servidor\n"
                "Convites bloqueados e removidos automaticamente\n"
                "Alertas de fraude e auto-convites detetados"
            ),
            inline=False,
        )
        return _apply_branding(embed, self.bot, self.guild, "Logs")

    # Row 0
    @discord.ui.button(label="Ver Contribuidores",  style=discord.ButtonStyle.secondary, row=0)
    async def btn_entries(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg  = _cfg(self.bot, self.guild.id)
        data = cfg.get("invite_data", {})
        lines = []
        for uid, ud in sorted(
            data.items(), key=lambda x: x[1].get("total", 0), reverse=True
        )[:15]:
            if ud.get("total", 0) == 0:
                continue
            m    = self.guild.get_member(int(uid))
            name = m.display_name if m else f"ID {uid}"
            lines.append(
                f"{name}    total `{ud['total']}`    "
                f"semana `{ud.get('week', 0)}`    mês `{ud.get('month', 0)}`"
            )
        desc  = "\n".join(lines) if lines else "Nenhum dado de contribuidores."
        embed = discord.Embed(title="Contribuidores Registados", description=desc, color=0x57F287)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Convites Bloqueados", style=discord.ButtonStyle.danger, row=0)
    async def btn_blocked(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg     = _cfg(self.bot, self.guild.id)
        blocked = cfg.get("blocked_users", [])
        if not blocked:
            desc = "Nenhum convite bloqueado registado."
        else:
            lines = []
            for uid in blocked:
                m    = self.guild.get_member(uid)
                name = m.display_name if m else f"ID {uid}"
                lines.append(
                    f"{m.mention if m else f'`{uid}`'}    {name}    convites invalidados"
                )
            desc = "\n".join(lines)
        embed = discord.Embed(title="Convites Bloqueados", description=desc, color=0xED4245)
        embed.set_footer(text=f"Total: {len(blocked)} bloqueados")
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # Row 1
    @discord.ui.button(label="Log Anti-Fraude", style=discord.ButtonStyle.danger, row=1)
    async def btn_fraud(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg       = _cfg(self.bot, self.guild.id)
        fraud_log = cfg.get("fraud_log", [])
        desc      = "\n".join(fraud_log[-15:]) if fraud_log else "Nenhuma atividade suspeita detetada."
        embed     = discord.Embed(title="Log Anti-Fraude", description=desc, color=0xFEE75C)
        embed.set_footer(text=f"Total de alertas: {len(fraud_log)}")
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Atualizar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._atualizar(interaction)

    # Row 2
    @discord.ui.button(label="Início", style=discord.ButtonStyle.primary, row=2)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed, view = self._go_main()
        await interaction.response.edit_message(embed=embed, view=view)


# ===========================================================================
# CONFIGURAÇÕES
#
#  Row 0 │ [ Definir Canal de Logs ]  [ Definir Canal de Ranking ]
#  Row 1 │ [ Recompensas Ativ/Des  ]  [ Anti-Fraude Ativ/Des     ]
#  Row 2 │ [ Atualizar          ]  [ Início               ]
# ===========================================================================

class ConfiguraçõesView(_BasePanelView):

    def _embed(self) -> discord.Embed:
        cfg        = _cfg(self.bot, self.guild.id)
        log_ch     = self.guild.get_channel(cfg.get("log_channel_id")     or 0)
        rank_ch    = self.guild.get_channel(cfg.get("ranking_channel_id") or 0)
        rewards_on = cfg.get("rewards_enabled",   True)
        fraud_on   = cfg.get("anti_fraud_enabled", True)

        embed = discord.Embed(title="Configurações do Sistema", color=0x5865F2)
        embed.add_field(
            name="Canais",
            value=(
                f"Canal de Logs       {log_ch.mention  if log_ch  else '`não definido`'}\n"
                f"Canal de Ranking    {rank_ch.mention if rank_ch else '`não definido`'}"
            ),
            inline=False,
        )
        embed.add_field(
            name="Módulos",
            value=(
                f"Recompensas    `{_status(rewards_on)}`\n"
                f"Anti-Fraude    `{_status(fraud_on)}`"
            ),
            inline=False,
        )
        return _apply_branding(embed, self.bot, self.guild, "Configurações")

    # Row 0
    @discord.ui.button(label="Canal de Logs",    style=discord.ButtonStyle.secondary, row=0)
    async def btn_log_ch(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            SetChannelModal(self.bot, self.guild, self, "log_channel_id", "Canal de Logs")
        )

    @discord.ui.button(label="Canal de Ranking", style=discord.ButtonStyle.secondary, row=0)
    async def btn_rank_ch(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            SetChannelModal(self.bot, self.guild, self, "ranking_channel_id", "Canal de Ranking")
        )

    # Row 1
    @discord.ui.button(label="Recompensas Ativar/Desativar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_rewards(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, self.guild.id)
        cfg["rewards_enabled"] = not cfg.get("rewards_enabled", True)
        _save(self.bot)
        await self._atualizar(interaction)

    @discord.ui.button(label="Anti-Fraude Ativar/Desativar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_fraud(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, self.guild.id)
        cfg["anti_fraud_enabled"] = not cfg.get("anti_fraud_enabled", True)
        _save(self.bot)
        await self._atualizar(interaction)

    # Row 2
    @discord.ui.button(label="Atualizar", style=discord.ButtonStyle.secondary, row=2)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._atualizar(interaction)

    @discord.ui.button(label="Início", style=discord.ButtonStyle.primary, row=2)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed, view = self._go_main()
        await interaction.response.edit_message(embed=embed, view=view)


class SetChannelModal(discord.ui.Modal):
    channel_id_input = discord.ui.TextInput(
        label="ID do Canal",
        placeholder="Cole o ID do canal aqui...",
        max_length=30,
    )

    def __init__(
        self,
        bot:        Any,
        guild:      discord.Guild,
        parent:     ConfiguraçõesView,
        config_key: str,
        label:      str,
    ) -> None:
        super().__init__(title=f"Definir {label}")
        self.bot        = bot
        self.guild      = guild
        self.parent     = parent
        self.config_key = config_key
        self.label_txt  = label

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            cid = int(self.channel_id_input.value.strip())
        except ValueError:
            await interaction.response.send_message("ID inválido.", ephemeral=True)
            return
        ch = self.guild.get_channel(cid)
        if not ch:
            await interaction.response.send_message("Canal não encontrado.", ephemeral=True)
            return
        cfg = _cfg(self.bot, self.guild.id)
        cfg[self.config_key] = cid
        _save(self.bot)
        await interaction.response.edit_message(embed=self.parent._embed(), view=self.parent)
        await interaction.followup.send(
            f"{self.label_txt} definido como {ch.mention}", ephemeral=True
        )


# ===========================================================================
# LISTAS
#
#  Row 0 │ [ Usuários Bloqueados ]  [ Recompensas Ativas   ]
#  Row 1 │ [ Estatísticas Completas ]  [ Atualizar      ]
#  Row 2 │ [ Início                                     ]
# ===========================================================================

class ListasView(_BasePanelView):

    def _embed(self) -> discord.Embed:
        cfg         = _cfg(self.bot, self.guild.id)
        blocked     = len(cfg.get("blocked_users", []))
        rewards_cnt = len(cfg.get("rewards",       []))
        data        = cfg.get("invite_data",        {})
        total_inv   = _total_invites(cfg)
        week_inv    = sum(v.get("week",  0) for v in data.values())
        month_inv   = sum(v.get("month", 0) for v in data.values())
        top_geral   = _top_inviter(cfg, self.guild, "total")
        top_semana  = _top_inviter(cfg, self.guild, "week")

        embed = discord.Embed(title="Dados do Sistema", color=0x5865F2)
        embed.add_field(
            name="Estatísticas Gerais",
            value=(
                f"Total de convites    `{total_inv}`\n"
                f"Esta semana          `{week_inv}`\n"
                f"Este mês             `{month_inv}`\n"
                f"Membros rastreados   `{len(data)}`"
            ),
            inline=True,
        )
        embed.add_field(
            name="Destaques",
            value=(
                f"Top geral      {top_geral}\n"
                f"Top semana     {top_semana}\n"
                f"Bloqueados     `{blocked}`\n"
                f"Recompensas    `{rewards_cnt}`"
            ),
            inline=True,
        )
        return _apply_branding(embed, self.bot, self.guild, "Listas")

    # Row 0
    @discord.ui.button(label="Usuários Bloqueados", style=discord.ButtonStyle.secondary, row=0)
    async def btn_blocked(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg     = _cfg(self.bot, self.guild.id)
        blocked = cfg.get("blocked_users", [])
        if not blocked:
            desc = "Nenhum usuário bloqueado."
        else:
            lines = []
            for i, uid in enumerate(blocked, 1):
                m    = self.guild.get_member(uid)
                name = m.display_name if m else f"ID {uid}"
                lines.append(f"{i}. {name}")
            desc = "\n".join(lines)
        embed = discord.Embed(title="Usuários Bloqueados", description=desc, color=0xED4245)
        embed.set_footer(text=f"Total: {len(blocked)}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Recompensas Ativas", style=discord.ButtonStyle.secondary, row=0)
    async def btn_rewards(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg     = _cfg(self.bot, self.guild.id)
        rewards = cfg.get("rewards", [])
        if not rewards:
            desc = "Nenhuma recompensa configurada."
        else:
            lines = []
            for r in sorted(rewards, key=lambda x: x["invites"]):
                role  = self.guild.get_role(r["role_id"])
                rname = role.mention if role else f"ID {r['role_id']}"
                lines.append(f"{r['invites']} convites   {rname}")
            desc = "\n".join(lines)
        embed = discord.Embed(title="Recompensas Ativas", description=desc, color=0xFEE75C)
        embed.set_footer(text=f"Total: {len(rewards)}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # Row 1
    @discord.ui.button(label="Estatísticas Completas", style=discord.ButtonStyle.primary, row=1)
    async def btn_stats(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg   = _cfg(self.bot, self.guild.id)
        data  = cfg.get("invite_data", {})
        embed = discord.Embed(title="Estatísticas Completas", color=0x5865F2)
        embed.add_field(
            name="Convites",
            value=(
                f"Total       `{_total_invites(cfg)}`\n"
                f"Semana      `{sum(v.get('week',  0) for v in data.values())}`\n"
                f"Mês         `{sum(v.get('month', 0) for v in data.values())}`"
            ),
            inline=True,
        )
        embed.add_field(
            name="Sistema",
            value=(
                f"Bloqueados      `{len(cfg.get('blocked_users', []))}`\n"
                f"Recompensas     `{len(cfg.get('rewards', []))}`\n"
                f"Rastreados      `{len(data)}`\n"
                f"Alertas fraude  `{len(cfg.get('fraud_log', []))}`"
            ),
            inline=True,
        )
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Atualizar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._atualizar(interaction)

    # Row 2
    @discord.ui.button(label="Início", style=discord.ButtonStyle.primary, row=2)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed, view = self._go_main()
        await interaction.response.edit_message(embed=embed, view=view)


# ===========================================================================
# LISTENER COG  — rastreamento de convites em tempo real
# ===========================================================================

class IndicacaoListener(commands.Cog):

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self._invite_cache: dict[int, dict[str, discord.Invite]] = {}

    async def _cache_invites(self, guild: discord.Guild) -> None:
        try:
            invites = await guild.invites()
            self._invite_cache[guild.id] = {inv.code: inv for inv in invites}
        except (discord.Forbidden, discord.HTTPException):
            pass

    def _find_used_invite(
        self,
        guild:       discord.Guild,
        new_invites: list[discord.Invite],
    ) -> discord.Invite | None:
        old     = self._invite_cache.get(guild.id, {})
        new_map = {inv.code: inv for inv in new_invites}
        for code, inv in new_map.items():
            old_inv = old.get(code)
            if (
                old_inv
                and inv.uses is not None
                and old_inv.uses is not None
                and inv.uses > old_inv.uses
            ):
                return inv
            if not old_inv and inv.uses == 1:
                return inv
        return None

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        for guild in self.bot.guilds:
            await self._cache_invites(guild)

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild) -> None:
        await self._cache_invites(guild)

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite) -> None:
        guild = invite.guild
        if not isinstance(guild, discord.Guild):
            return
        cfg = _cfg(self.bot, guild.id)
        if invite.inviter and _is_blocked(cfg, invite.inviter.id):
            try:
                await invite.delete(reason="Convite de usuário bloqueado")
                log_ch_id = cfg.get("log_channel_id")
                if log_ch_id:
                    log_ch = guild.get_channel(log_ch_id)
                    if isinstance(log_ch, discord.TextChannel):
                        embed = discord.Embed(
                            title="Convite Bloqueado Automaticamente",
                            description=(
                                f"Usuário: {invite.inviter.mention}\n"
                                f"Código: `{invite.code}`\n"
                                "Motivo: Travamento ativo\n"
                                "Ação: Remoção automática"
                            ),
                            color=0xED4245,
                        )
                        embed.timestamp = discord.utils.utcnow()
                        await log_ch.send(embed=embed)
            except (discord.HTTPException, discord.Forbidden):
                pass
            return
        await self._cache_invites(guild)

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite) -> None:
        guild = invite.guild
        if not isinstance(guild, discord.Guild):
            return
        await self._cache_invites(guild)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        guild = member.guild
        cfg   = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return

        log_ch_id = cfg.get("log_channel_id")

        try:
            new_invites = await guild.invites()
        except (discord.Forbidden, discord.HTTPException):
            new_invites = []

        used_invite = self._find_used_invite(guild, new_invites)
        await self._cache_invites(guild)

        inviter: discord.Member | discord.User | None = None
        invite_code = "desconhecido"

        if used_invite and used_invite.inviter:
            inviter     = guild.get_member(used_invite.inviter.id) or used_invite.inviter
            invite_code = used_invite.code

            # Anti-fraude: auto-convite
            if cfg.get("anti_fraud_enabled", True) and inviter.id == member.id:
                entry = f"Auto-convite: {member} usou o próprio convite `{invite_code}`"
                cfg.setdefault("fraud_log", []).append(entry)
                _save(self.bot)
                if log_ch_id:
                    log_ch = guild.get_channel(log_ch_id)
                    if isinstance(log_ch, discord.TextChannel):
                        embed = discord.Embed(
                            title="Anti-Fraude — Auto-Convite Detetado",
                            description=(
                                f"Membro: {member.mention}\n"
                                f"Convite: `{invite_code}`\n"
                                "Pontos não atribuídos."
                            ),
                            color=0xFEE75C,
                        )
                        embed.timestamp = discord.utils.utcnow()
                        await log_ch.send(embed=embed)
                return

            # Registar convite
            uid = str(inviter.id)
            ud  = _get_user_data(cfg, uid)
            _reset_periods(ud)
            ud["total"] += 1
            ud["week"]  += 1
            ud["month"] += 1
            _save(self.bot)

            # Verificar recompensas
            if cfg.get("rewards_enabled", True):
                await _check_and_grant_rewards(guild, inviter, cfg)

        # Log de entrada
        if log_ch_id:
            log_ch = guild.get_channel(log_ch_id)
            if isinstance(log_ch, discord.TextChannel):
                inviter_ref = inviter.mention if inviter else "`desconhecido`"
                embed = discord.Embed(
                    title="Novo Membro",
                    description=(
                        f"Membro: {member.mention}\n"
                        f"Convidado por: {inviter_ref}\n"
                        f"Código do convite: `{invite_code}`"
                    ),
                    color=0x57F287,
                )
                embed.set_thumbnail(url=member.display_avatar.url)
                embed.timestamp = discord.utils.utcnow()
                await log_ch.send(embed=embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        guild = member.guild
        cfg   = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return
        log_ch_id = cfg.get("log_channel_id")
        if log_ch_id:
            log_ch = guild.get_channel(log_ch_id)
            if isinstance(log_ch, discord.TextChannel):
                embed = discord.Embed(
                    title="Membro Saiu",
                    description=f"{member} saiu do servidor.",
                    color=0xED4245,
                )
                embed.set_thumbnail(url=member.display_avatar.url)
                embed.timestamp = discord.utils.utcnow()
                await log_ch.send(embed=embed)


# ---------------------------------------------------------------------------
# Helper de recompensas
# ---------------------------------------------------------------------------

async def _check_and_grant_rewards(
    guild:  discord.Guild,
    member: discord.Member | discord.User,
    cfg:    dict,
) -> None:
    real = guild.get_member(member.id)
    if not real:
        return
    uid     = str(member.id)
    ud      = cfg.get("invite_data", {}).get(uid, {})
    total   = ud.get("total", 0)
    rewards = cfg.get("rewards", [])
    for reward in sorted(rewards, key=lambda x: x["invites"]):
        if total >= reward["invites"]:
            role = guild.get_role(reward["role_id"])
            if role and role not in real.roles:
                try:
                    await real.add_roles(
                        role, reason=f"Recompensa: {reward['invites']} convites"
                    )
                except (discord.HTTPException, discord.Forbidden):
                    pass


# ===========================================================================
# COMANDOS SLASH
# ===========================================================================

class IndicacaoCog(commands.Cog):

    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @app_commands.command(
        name="invites-painel",
        description="Abre o painel de gestão do sistema de convites.",
    )
    @app_commands.default_permissions(manage_guild=True)
    async def invites_painel(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Apenas em servidores.", ephemeral=True)
            return
        view  = MainPanelView(self.bot, interaction.guild, interaction.user.id)
        embed = view._embed()
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        msg = await interaction.original_response()
        view.attach_message(msg)

    @app_commands.command(
        name="invites",
        description="Vê os seus convites ou os de outro membro.",
    )
    async def invites_check(
        self,
        interaction: discord.Interaction,
        member: discord.Member | None = None,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Apenas em servidores.", ephemeral=True)
            return
        target = member or interaction.user
        cfg    = _cfg(self.bot, interaction.guild.id)
        if not cfg.get("enabled", False):
            await interaction.response.send_message(
                "O sistema de convites está desativado.", ephemeral=True
            )
            return
        uid   = str(target.id)
        ud    = cfg.get("invite_data", {}).get(uid, {})
        embed = discord.Embed(
            title=f"Convites de {target.display_name}",
            color=0x5865F2,
        )
        embed.add_field(name="Total",        value=f"`{ud.get('total', 0)}`", inline=True)
        embed.add_field(name="Esta semana",  value=f"`{ud.get('week',  0)}`", inline=True)
        embed.add_field(name="Este mês",     value=f"`{ud.get('month', 0)}`", inline=True)
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed)

    @app_commands.command(
        name="ranking-invites",
        description="Mostra o ranking de convites do servidor.",
    )
    async def ranking_cmd(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Apenas em servidores.", ephemeral=True)
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        if not cfg.get("enabled", False):
            await interaction.response.send_message(
                "O sistema de convites está desativado.", ephemeral=True
            )
            return
        view  = RankingView(self.bot, interaction.guild, interaction.user.id)
        embed = view._embed()
        await interaction.response.send_message(embed=embed, view=view)
        msg = await interaction.original_response()
        view.attach_message(msg)


# ===========================================================================
# SETUP
# ===========================================================================

async def setup(bot: Any) -> None:
    await bot.add_cog(IndicacaoListener(bot))
    await bot.add_cog(IndicacaoCog(bot))