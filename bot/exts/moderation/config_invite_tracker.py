from __future__ import annotations

import asyncio
import copy
import datetime
from typing import Any, Awaitable, Callable, Optional

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Rastreador de Convites",
    "description": "Rastreia quem convidou quem, detecta contas fake e da cargos de recompensa por convites.",
}

SECTION = "config_invite_tracker"
TITLE = "Rastreador de Convites"

_COLOR = 0x2B2D31
_PANEL_COLOR = 0x5865F2
_SUCCESS_COLOR = 0x57F287
_ERROR_COLOR = 0xED4245

# Contas com menos dias de conta do que isto sao contadas como "fake" no
# lugar de "regular" (heuristica comum de anti-fake-invite; nao e perfeita).
# Este valor e apenas o padrao inicial; cada servidor pode alterar via o
# botao "Configurar Dias Fake" (fica salvo em cfg["fake_days"]).
FAKE_ACCOUNT_MIN_AGE_DAYS = 7

# Tempo que os embeds temporarios (!invitediv, !rankdiv) ficam visiveis
# antes de se autodeletarem.
STATS_EMBED_AUTODELETE_SECONDS = 5

# Quantidade maxima de posicoes exibidas no !rankdiv.
RANKING_LIMIT = 10

_MEDALHAS = {1: "\U0001f947", 2: "\U0001f948", 3: "\U0001f949"}  # 🥇🥈🥉

DEFAULTS: dict[str, Any] = {
    "enabled": True,               # se False, o rastreamento fica pausado
    "log_channel_id": None,        # canal onde entradas/saidas sao logadas
    "ranking_channel_id": None,    # canal onde o ranking e mantido atualizado
    "ranking_message_id": None,    # id da mensagem de ranking auto-atualizada
    "fake_days": FAKE_ACCOUNT_MIN_AGE_DAYS,
    "reward_roles": {},   # {"10": role_id, "25": role_id, ...} chave = qtd de convites necessarios
    "users": {},          # {"user_id": {"regular": int, "leave": int, "fake": int, "bonus": int}}
    "joins": {},          # {"member_id": {"inviter_id": int|None, "code": str|None, "fake": bool}}
}

# ---------------------------------------------------------------------------
# Helpers de config / stats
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


def _user_stats(cfg: dict[str, Any], user_id: int) -> dict[str, int]:
    users: dict[str, Any] = cfg.setdefault("users", {})
    key = str(user_id)
    if key not in users:
        users[key] = {"regular": 0, "leave": 0, "fake": 0, "bonus": 0}
    return users[key]


def _total_valid(stats: dict[str, int]) -> int:
    # "regular" conta TODOS os joins atribuidos a este inviter (mesmo os que
    # depois saíram ou foram detectados como fake). O total valido/ranking
    # subtrai saidas e fakes e soma os convites bonus.
    total = (
        stats.get("regular", 0)
        - stats.get("leave", 0)
        - stats.get("fake", 0)
        + stats.get("bonus", 0)
    )
    return max(0, total)


def _pluralize(n: int, singular: str, plural: str) -> str:
    return singular if n == 1 else plural


def _fmt_channel(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "Não foi definido."
    channel = guild.get_channel(channel_id)
    return channel.mention if channel else f"<#{channel_id}> (canal removido)"

# ---------------------------------------------------------------------------
# Embed de estatisticas — estilo do print "Convites de s1forever"
# ---------------------------------------------------------------------------

def _build_stats_embed(bot: Any, guild: discord.Guild, target: discord.Member) -> discord.Embed:
    cfg = _cfg(bot, guild.id)
    stats = _user_stats(cfg, target.id)
    total = _total_valid(stats)

    embed = discord.Embed(color=_COLOR, timestamp=discord.utils.utcnow())

    avatar_url = target.display_avatar.url if target.display_avatar else None
    embed.set_author(name=f"Convites de {target.display_name}", icon_url=avatar_url)
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)

    embed.add_field(name="Total", value=f"`{total}`", inline=True)
    embed.add_field(name="Regulares", value=f"`{stats.get('regular', 0)}`", inline=True)
    embed.add_field(name="Saídas", value=f"`{stats.get('leave', 0)}`", inline=False)
    embed.add_field(name="Fakes", value=f"`{stats.get('fake', 0)}`", inline=False)
    embed.add_field(name="Bônus", value=f"`{stats.get('bonus', 0)}`", inline=True)

    join_info = cfg.get("joins", {}).get(str(target.id))
    inviter_id = join_info.get("inviter_id") if join_info else None
    if inviter_id:
        inviter = guild.get_member(inviter_id)
        convidado_por = inviter.mention if inviter else f"<@{inviter_id}>"
    else:
        convidado_por = "Não detectado"
    embed.add_field(name="Convidado por", value=convidado_por, inline=True)

    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)

    return embed

# ---------------------------------------------------------------------------
# Embed de ranking — estilo do print "Ranking de Convites"
# ---------------------------------------------------------------------------

def _build_ranking_embed(bot: Any, guild: discord.Guild, cfg: dict[str, Any], limit: int = RANKING_LIMIT) -> discord.Embed:
    users: dict[str, Any] = cfg.get("users", {})

    ranking: list[tuple[str, dict[str, int], int]] = []
    for user_id_str, stats in users.items():
        total = _total_valid(stats)
        if total <= 0 and stats.get("fake", 0) == 0 and stats.get("leave", 0) == 0:
            continue
        ranking.append((user_id_str, stats, total))

    ranking.sort(key=lambda item: (item[2], item[1].get("regular", 0)), reverse=True)
    ranking = ranking[:limit]

    embed = discord.Embed(color=_COLOR)
    embed.set_author(
        name=f"\U0001f3c6 Ranking de Convites — {guild.name}",
        icon_url=guild.icon.url if guild.icon else None,
    )
    if bot.user is not None:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    if not ranking:
        embed.description = "Ninguém convidou ninguém ainda."
    else:
        linhas = []
        for idx, (user_id_str, stats, total) in enumerate(ranking, start=1):
            marcador = _MEDALHAS.get(idx, f"{idx}.")
            member = guild.get_member(int(user_id_str))
            mention = member.mention if member else f"<@{user_id_str}>"

            regular = stats.get("regular", 0)
            leave = stats.get("leave", 0)
            fake = stats.get("fake", 0)

            linhas.append(
                f"{marcador} {mention} — **{total}** {_pluralize(total, 'convite', 'convites')} "
                f"*({regular} {_pluralize(regular, 'regular', 'regulares')}, "
                f"{leave} {_pluralize(leave, 'saída', 'saídas')}, "
                f"{fake} {_pluralize(fake, 'fake', 'fakes')})*"
            )
        embed.description = "\n".join(linhas)

    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)
    embed.timestamp = discord.utils.utcnow()

    return embed


async def _update_ranking_channel(bot: Any, guild: discord.Guild, cfg: dict[str, Any]) -> None:
    """Mantem a mensagem de ranking do canal configurado sempre atualizada."""
    channel_id = cfg.get("ranking_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if channel is None:
        return

    embed = _build_ranking_embed(bot, guild, cfg)
    message_id = cfg.get("ranking_message_id")
    message: discord.Message | None = None

    if message_id:
        try:
            message = await channel.fetch_message(message_id)
        except discord.HTTPException:
            message = None

    try:
        if message:
            await message.edit(embed=embed)
        else:
            sent = await channel.send(embed=embed)
            cfg["ranking_message_id"] = sent.id
            _save(bot)
    except discord.HTTPException:
        pass


async def _send_log(bot: Any, guild: discord.Guild, cfg: dict[str, Any], description: str, color: int = _COLOR) -> None:
    channel_id = cfg.get("log_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if channel is None:
        return
    embed = discord.Embed(description=description, color=color, timestamp=discord.utils.utcnow())
    try:
        await channel.send(embed=embed)
    except discord.HTTPException:
        pass

# ---------------------------------------------------------------------------
# Painel "Gerenciar Cargos de Recompensa" — estilo dos prints 2 e 3
# ---------------------------------------------------------------------------

def _build_rewards_embed(guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    embed = discord.Embed(title="Gerenciar Cargos de Recompensa", color=_COLOR)
    reward_roles: dict[str, int] = cfg.get("reward_roles", {})

    if not reward_roles:
        embed.description = "Nenhum cargo configurado ainda."
    else:
        linhas = []
        for amount_str, role_id in sorted(reward_roles.items(), key=lambda kv: int(kv[0])):
            role = guild.get_role(role_id)
            role_txt = role.mention if role else f"ID: {role_id} (removido)"
            linhas.append(f"`{amount_str}` convites → {role_txt}")
        embed.description = "\n".join(linhas)

    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)
    return embed


class RewardRolesView(discord.ui.View):
    def __init__(
        self,
        bot: Any,
        guild: discord.Guild,
        owner_id: int,
        back_callback: Optional[Callable[[discord.Interaction], Awaitable[None]]] = None,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.guild = guild
        self.owner_id = owner_id
        self.back_callback = back_callback
        self.panel_message: discord.Message | None = None

        add_btn = discord.ui.Button(label="Adicionar Cargo", style=discord.ButtonStyle.success, row=0)
        add_btn.callback = self._on_add
        self.add_item(add_btn)

        rem_btn = discord.ui.Button(label="Remover Cargo", style=discord.ButtonStyle.danger, row=0)
        rem_btn.callback = self._on_remove
        self.add_item(rem_btn)

        back_btn = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.secondary, row=0)
        back_btn.callback = self._on_back
        self.add_item(back_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao pode interagir com este painel.", ephemeral=True)
            return False
        return True

    async def refresh(self) -> None:
        if self.panel_message is None:
            return
        cfg = _cfg(self.bot, self.guild.id)
        embed = _build_rewards_embed(self.guild, cfg)
        try:
            await self.panel_message.edit(embed=embed, view=self)
        except discord.HTTPException:
            pass

    async def _on_add(self, interaction: discord.Interaction) -> None:
        view = _AddRewardRoleView(self)
        embed = discord.Embed(
            title="Adicionar Cargo de Recompensa",
            description="Selecione o cargo que sera dado ao atingir a quantidade de convites.",
            color=_COLOR,
        )
        await interaction.response.edit_message(embed=embed, view=view)

    async def _on_remove(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.bot, self.guild.id)
        reward_roles = cfg.get("reward_roles", {})
        if not reward_roles:
            await interaction.response.send_message("Nao ha cargos de recompensa configurados.", ephemeral=True)
            return
        view = _RemoveRewardRoleView(self, reward_roles)
        embed = discord.Embed(
            title="Remover Cargo de Recompensa",
            description="Selecione o cargo que deseja remover da lista de recompensas.",
            color=_COLOR,
        )
        await interaction.response.edit_message(embed=embed, view=view)

    async def _on_back(self, interaction: discord.Interaction) -> None:
        if self.back_callback is not None:
            await self.back_callback(interaction)
            return
        # Painel autonomo (sem menu geral por tras): apenas fecha.
        for item in self.children:
            item.disabled = True
        try:
            await interaction.response.edit_message(content="Painel fechado.", embed=None, view=self)
        except discord.HTTPException:
            pass
        self.stop()


class _CancelOnlyView(discord.ui.View):
    def __init__(self, manage_view: RewardRolesView) -> None:
        super().__init__(timeout=35)
        self.manage_view = manage_view
        cancel_btn = discord.ui.Button(label="Cancelar", style=discord.ButtonStyle.danger, row=0)
        cancel_btn.callback = self._on_cancel
        self.add_item(cancel_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await self.manage_view.interaction_check(interaction)

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.manage_view.bot, self.manage_view.guild.id)
        embed = _build_rewards_embed(self.manage_view.guild, cfg)
        await interaction.response.edit_message(embed=embed, view=self.manage_view)


class _RewardRoleSelect(discord.ui.RoleSelect):
    def __init__(self, parent: "_AddRewardRoleView") -> None:
        super().__init__(placeholder="Selecione o cargo...", min_values=1, max_values=1, row=0)
        self.parent_add_view = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        role = self.values[0]
        manage_view = self.parent_add_view.manage_view

        # Estilo do print 3: pede a quantidade de convites via chat, com
        # um botao "Cancelar" disponivel enquanto espera a resposta.
        instrucoes = discord.Embed(
            description=(
                f"Agora, digite a **quantidade de convites** necessários "
                f"para receber o cargo {role.mention}:"
            ),
            color=_COLOR,
        )
        cancel_view = _CancelOnlyView(manage_view)
        await interaction.response.edit_message(embed=instrucoes, view=cancel_view)

        def check(m: discord.Message) -> bool:
            return m.author.id == manage_view.owner_id and m.channel.id == interaction.channel_id

        try:
            msg = await manage_view.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            return

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        conteudo = msg.content.strip()
        if not conteudo.isdigit() or int(conteudo) <= 0:
            await interaction.followup.send(
                "Quantidade inválida. Use um número inteiro maior que zero. Tente novamente pelo botão Adicionar Cargo.",
                ephemeral=True,
            )
            await manage_view.refresh()
            return

        cfg = _cfg(manage_view.bot, manage_view.guild.id)
        cfg["reward_roles"][str(int(conteudo))] = role.id
        _save(manage_view.bot)

        await manage_view.refresh()


class _AddRewardRoleView(discord.ui.View):
    def __init__(self, manage_view: RewardRolesView) -> None:
        super().__init__(timeout=120)
        self.manage_view = manage_view
        self.add_item(_RewardRoleSelect(self))

        cancel_btn = discord.ui.Button(label="Cancelar", style=discord.ButtonStyle.secondary, row=1)
        cancel_btn.callback = self._on_cancel
        self.add_item(cancel_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await self.manage_view.interaction_check(interaction)

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.manage_view.bot, self.manage_view.guild.id)
        embed = _build_rewards_embed(self.manage_view.guild, cfg)
        await interaction.response.edit_message(embed=embed, view=self.manage_view)


class _RemoveRewardRoleSelect(discord.ui.Select):
    def __init__(self, parent: "_RemoveRewardRoleView", reward_roles: dict[str, int]) -> None:
        guild = parent.manage_view.guild
        options: list[discord.SelectOption] = []
        for amount_str, role_id in reward_roles.items():
            role = guild.get_role(role_id)
            nome = role.name if role else "cargo removido"
            options.append(discord.SelectOption(label=f"{amount_str} convites - {nome}"[:100], value=amount_str))
        super().__init__(placeholder="Selecione o cargo a remover...", min_values=1, max_values=1, options=options, row=0)
        self.parent_remove_view = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        amount_str = self.values[0]
        manage_view = self.parent_remove_view.manage_view
        cfg = _cfg(manage_view.bot, manage_view.guild.id)
        cfg.get("reward_roles", {}).pop(amount_str, None)
        _save(manage_view.bot)

        embed = _build_rewards_embed(manage_view.guild, cfg)
        await interaction.response.edit_message(embed=embed, view=manage_view)


class _RemoveRewardRoleView(discord.ui.View):
    def __init__(self, manage_view: RewardRolesView, reward_roles: dict[str, int]) -> None:
        super().__init__(timeout=120)
        self.manage_view = manage_view
        self.add_item(_RemoveRewardRoleSelect(self, reward_roles))

        cancel_btn = discord.ui.Button(label="Cancelar", style=discord.ButtonStyle.secondary, row=1)
        cancel_btn.callback = self._on_cancel
        self.add_item(cancel_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await self.manage_view.interaction_check(interaction)

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.manage_view.bot, self.manage_view.guild.id)
        embed = _build_rewards_embed(self.manage_view.guild, cfg)
        await interaction.response.edit_message(embed=embed, view=self.manage_view)

# ---------------------------------------------------------------------------
# Painel principal — estilo do print "Painel do Invite Tracker"
# ---------------------------------------------------------------------------

def _build_main_panel_embed(bot: Any, guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    embed = discord.Embed(color=_PANEL_COLOR)
    embed.set_author(
        name=f"Painel do Invite Tracker - {guild.name}",
        icon_url=guild.icon.url if guild.icon else None,
    )
    if bot.user is not None:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    status_txt = "\U0001f7e2 (Ativado)" if cfg.get("enabled", True) else "\U0001f534 (Desativado)"
    info_lines = [
        f"**Status:** {status_txt}",
        f"**Canal logs:** {_fmt_channel(guild, cfg.get('log_channel_id'))}",
        f"**Canal ranking:** {_fmt_channel(guild, cfg.get('ranking_channel_id'))}",
        f"**Dias fake:** {cfg.get('fake_days', FAKE_ACCOUNT_MIN_AGE_DAYS)}",
    ]
    embed.add_field(name="\u2139\ufe0f Informações", value="\n".join(info_lines), inline=False)

    reward_roles: dict[str, int] = cfg.get("reward_roles", {})
    if not reward_roles:
        cargos_txt = "Nenhum cargo configurado."
    else:
        linhas = []
        for amount_str, role_id in sorted(reward_roles.items(), key=lambda kv: int(kv[0])):
            role = guild.get_role(role_id)
            role_txt = role.mention if role else f"ID: {role_id} (removido)"
            linhas.append(f"`{amount_str}` convites → {role_txt}")
        cargos_txt = "\n".join(linhas)
    embed.add_field(name="\u2139\ufe0f Cargos de Recompensa", value=cargos_txt, inline=False)

    embed.add_field(
        name="\u2139\ufe0f Observações",
        value=(
            "O Invite Tracker permite monitorar e registrar quem convidou "
            "novos membros para o servidor. Configure o canal de logs para "
            "receber notificações sobre novos convites e quem os realizou."
        ),
        inline=False,
    )

    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)
    embed.timestamp = discord.utils.utcnow()
    return embed


def _build_main_panel(bot: Any, guild: discord.Guild, owner_id: int) -> tuple[discord.Embed, "MainPanelView"]:
    cfg = _cfg(bot, guild.id)
    embed = _build_main_panel_embed(bot, guild, cfg)
    view = MainPanelView(bot, guild, owner_id, cfg)
    return embed, view


class MainPanelView(discord.ui.View):
    def __init__(self, bot: Any, guild: discord.Guild, owner_id: int, cfg: dict[str, Any]) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.guild = guild
        self.owner_id = owner_id

        enabled = cfg.get("enabled", True)

        voltar_btn = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.primary, row=0)
        voltar_btn.callback = self._on_back
        self.add_item(voltar_btn)

        toggle_btn = discord.ui.Button(
            label="Desativar" if enabled else "Ativar",
            style=discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success,
            row=0,
        )
        toggle_btn.callback = self._on_toggle
        self.add_item(toggle_btn)

        logs_btn = discord.ui.Button(label="Configurar Logs", style=discord.ButtonStyle.secondary, row=0)
        logs_btn.callback = self._on_logs
        self.add_item(logs_btn)

        ranking_btn = discord.ui.Button(label="Configurar Ranking", style=discord.ButtonStyle.secondary, row=0)
        ranking_btn.callback = self._on_ranking
        self.add_item(ranking_btn)

        cargos_btn = discord.ui.Button(label="Configurar Cargos", style=discord.ButtonStyle.secondary, row=1)
        cargos_btn.callback = self._on_cargos
        self.add_item(cargos_btn)

        dias_btn = discord.ui.Button(label="Configurar Dias Fake", style=discord.ButtonStyle.secondary, row=1)
        dias_btn.callback = self._on_dias_fake
        self.add_item(dias_btn)

        reset_btn = discord.ui.Button(label="Resetar Configurações", style=discord.ButtonStyle.danger, row=1)
        reset_btn.callback = self._on_reset
        self.add_item(reset_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao pode interagir com este painel.", ephemeral=True)
            return False
        return True

    async def _show_main(self, interaction: discord.Interaction) -> None:
        embed, view = _build_main_panel(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)

    async def _on_back(self, interaction: discord.Interaction) -> None:
        # Painel autonomo: apenas fecha. Se este modulo for aberto a partir
        # de um menu geral (bot.exts.backend.menu), o proprio menu geral
        # pode sobrepor este botao chamando build_panel novamente.
        for item in self.children:
            item.disabled = True
        try:
            await interaction.response.edit_message(content="Painel fechado.", embed=None, view=self)
        except discord.HTTPException:
            pass
        self.stop()

    async def _on_toggle(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.bot, self.guild.id)
        cfg["enabled"] = not cfg.get("enabled", True)
        _save(self.bot)
        await self._show_main(interaction)

    async def _on_logs(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            description="Selecione o canal onde as entradas e saídas de membros serão logadas:",
            color=_COLOR,
        )
        view = _ChannelSelectView(self.bot, self.guild, self.owner_id, "log_channel_id", "logs")
        await interaction.response.edit_message(embed=embed, view=view)

    async def _on_ranking(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            description="Selecione o canal onde o ranking de convites será mantido atualizado automaticamente:",
            color=_COLOR,
        )
        view = _ChannelSelectView(self.bot, self.guild, self.owner_id, "ranking_channel_id", "ranking")
        await interaction.response.edit_message(embed=embed, view=view)

    async def _on_cargos(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.bot, self.guild.id)
        embed = _build_rewards_embed(self.guild, cfg)
        view = RewardRolesView(self.bot, self.guild, self.owner_id, back_callback=self._show_main)
        await interaction.response.edit_message(embed=embed, view=view)
        view.panel_message = interaction.message

    async def _on_dias_fake(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            description=(
                "Digite o número de dias mínimos de idade da conta para **não** ser considerada fake.\n\n"
                "**Exemplo:** `7` (contas com menos de 7 dias serão marcadas como fake)"
            ),
            color=_COLOR,
        )
        cancel_view = _FakeDaysCancelView(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=cancel_view)
        painel_msg = interaction.message

        def check(m: discord.Message) -> bool:
            return m.author.id == self.owner_id and m.channel.id == interaction.channel_id

        try:
            msg = await self.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            return

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        conteudo = msg.content.strip()
        if not conteudo.isdigit() or int(conteudo) < 0:
            try:
                aviso = await msg.channel.send("Valor inválido. Use um número inteiro maior ou igual a zero.")
                await aviso.delete(delay=6)
            except discord.HTTPException:
                pass
        else:
            cfg = _cfg(self.bot, self.guild.id)
            cfg["fake_days"] = int(conteudo)
            _save(self.bot)

        embed, view = _build_main_panel(self.bot, self.guild, self.owner_id)
        try:
            await painel_msg.edit(embed=embed, view=view)
        except discord.HTTPException:
            pass

    async def _on_reset(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="\u26a0\ufe0f Resetar Configurações",
            description=(
                "Tem certeza que deseja resetar **todas** as configurações do Invite Tracker "
                "(incluindo estatísticas de convites, cargos de recompensa e canais configurados)?\n\n"
                "**Esta ação não pode ser desfeita!**"
            ),
            color=_ERROR_COLOR,
        )
        view = _ResetConfirmView(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)


class _ChannelSelectView(discord.ui.View):
    def __init__(self, bot: Any, guild: discord.Guild, owner_id: int, config_key: str, label: str) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.guild = guild
        self.owner_id = owner_id
        self.config_key = config_key

        self.select = discord.ui.ChannelSelect(
            placeholder=f"Selecione o canal de {label}...",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1,
            row=0,
        )
        self.select.callback = self._on_select
        self.add_item(self.select)

        cancel_btn = discord.ui.Button(label="Cancelar", style=discord.ButtonStyle.secondary, row=1)
        cancel_btn.callback = self._on_cancel
        self.add_item(cancel_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao pode interagir com este painel.", ephemeral=True)
            return False
        return True

    async def _on_select(self, interaction: discord.Interaction) -> None:
        channel = self.select.values[0]
        cfg = _cfg(self.bot, self.guild.id)
        cfg[self.config_key] = channel.id
        _save(self.bot)

        embed, view = _build_main_panel(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        embed, view = _build_main_panel(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)


class _FakeDaysCancelView(discord.ui.View):
    def __init__(self, bot: Any, guild: discord.Guild, owner_id: int) -> None:
        super().__init__(timeout=35)
        self.bot = bot
        self.guild = guild
        self.owner_id = owner_id
        cancel_btn = discord.ui.Button(label="Cancelar", style=discord.ButtonStyle.danger, row=0)
        cancel_btn.callback = self._on_cancel
        self.add_item(cancel_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao pode interagir com este painel.", ephemeral=True)
            return False
        return True

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        embed, view = _build_main_panel(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)


class _ResetConfirmView(discord.ui.View):
    def __init__(self, bot: Any, guild: discord.Guild, owner_id: int) -> None:
        super().__init__(timeout=30)
        self.bot = bot
        self.guild = guild
        self.owner_id = owner_id

        confirm_btn = discord.ui.Button(label="Confirmar Reset", style=discord.ButtonStyle.danger, row=0)
        confirm_btn.callback = self._on_confirm
        self.add_item(confirm_btn)

        cancel_btn = discord.ui.Button(label="Cancelar", style=discord.ButtonStyle.secondary, row=0)
        cancel_btn.callback = self._on_cancel
        self.add_item(cancel_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Voce nao pode interagir com este painel.", ephemeral=True)
            return False
        return True

    async def _on_confirm(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.bot, self.guild.id)
        cfg.clear()
        cfg.update(copy.deepcopy(DEFAULTS))
        _save(self.bot)

        embed, view = _build_main_panel(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        embed, view = _build_main_panel(self.bot, self.guild, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)


async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "MainPanelView"]:
    """Ponto de entrada para o sistema de menu geral (bot.exts.backend.menu),
    seguindo o mesmo contrato (embed, view) usado nos outros modulos.

    Abre o painel PRINCIPAL do Invite Tracker (estilo "Painel do Invite
    Tracker"). O gerenciamento de cargos de recompensa fica acessivel a
    partir dele, pelo botao "Configurar Cargos"."""
    return _build_main_panel(bot, guild, owner_id or 0)

# ---------------------------------------------------------------------------
# Cog — rastreamento + comandos
# ---------------------------------------------------------------------------

class InviteTrackerCog(commands.Cog):
    """
    IMPORTANTE (requisitos de intents/permissoes):
    - O bot precisa da intent `members` habilitada (Server Members Intent no
      portal do Discord) para os eventos on_member_join/on_member_remove
      dispararem corretamente.
    - O bot precisa da permissao "Gerenciar Servidor" para poder ler
      `guild.invites()` e assim descobrir qual convite foi usado.
    - A atribuicao de convite e feita comparando a contagem de usos de cada
      convite antes/depois do join (heuristica padrao de bots de convite).
      Convites de vanity URL e convites criados por outros bots/OAuth podem
      nao ser detectados perfeitamente; nesses casos "Convidado por" fica
      "Não detectado", igual ao print de referencia.
    - Enquanto cfg["enabled"] estiver False (botao "Desativar" no painel),
      o rastreamento de estatisticas fica pausado, mas o cache de convites
      continua sendo atualizado normalmente.
    """

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.invite_cache: dict[int, dict[str, int]] = {}

    # ── Cache de convites ────────────────────────────────────────────────

    async def _refresh_cache(self, guild: discord.Guild) -> None:
        try:
            invites = await guild.invites()
            self.invite_cache[guild.id] = {inv.code: inv.uses or 0 for inv in invites}
        except discord.HTTPException:
            self.invite_cache[guild.id] = {}

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        for guild in self.bot.guilds:
            await self._refresh_cache(guild)

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild) -> None:
        await self._refresh_cache(guild)

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite) -> None:
        if invite.guild is None:
            return
        self.invite_cache.setdefault(invite.guild.id, {})[invite.code] = invite.uses or 0

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite) -> None:
        if invite.guild is None:
            return
        self.invite_cache.get(invite.guild.id, {}).pop(invite.code, None)

    # ── Entrada / saida de membros ──────────────────────────────────────

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        guild = member.guild
        cfg = _cfg(self.bot, guild.id)

        inviter_id: int | None = None
        code_used: str | None = None

        before = self.invite_cache.get(guild.id, {})
        try:
            current_invites = await guild.invites()
        except discord.HTTPException:
            current_invites = []

        after = {inv.code: inv.uses or 0 for inv in current_invites}
        for inv in current_invites:
            if after.get(inv.code, 0) > before.get(inv.code, 0):
                inviter_id = inv.inviter.id if inv.inviter else None
                code_used = inv.code
                break
        self.invite_cache[guild.id] = after

        if not cfg.get("enabled", True):
            return

        fake_days = cfg.get("fake_days", FAKE_ACCOUNT_MIN_AGE_DAYS)
        fake = (discord.utils.utcnow() - member.created_at) < datetime.timedelta(days=fake_days)

        cfg["joins"][str(member.id)] = {
            "inviter_id": inviter_id,
            "code": code_used,
            "fake": fake,
        }

        if inviter_id is not None:
            stats = _user_stats(cfg, inviter_id)
            stats["regular"] += 1
            if fake:
                stats["fake"] += 1

        _save(self.bot)

        if inviter_id is not None:
            inviter_mention = f"<@{inviter_id}>"
            descricao = f"\U0001f4e5 {member.mention} entrou usando o convite de {inviter_mention} (`{code_used}`)."
        elif code_used is not None:
            descricao = f"\U0001f4e5 {member.mention} entrou usando o convite `{code_used}`."
        else:
            descricao = f"\U0001f4e5 {member.mention} entrou no servidor. Convite não detectado."
        if fake:
            descricao += "\n\u26a0\ufe0f Conta detectada como possível fake (conta muito recente)."
        await _send_log(self.bot, guild, cfg, descricao, color=_ERROR_COLOR if fake else _COLOR)

        if inviter_id is not None:
            await self._check_reward_roles(guild, inviter_id, cfg)

        await _update_ranking_channel(self.bot, guild, cfg)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        guild = member.guild
        cfg = _cfg(self.bot, guild.id)
        join_info = cfg["joins"].pop(str(member.id), None)

        if not cfg.get("enabled", True):
            _save(self.bot)
            return

        if join_info and join_info.get("inviter_id") is not None and not join_info.get("fake"):
            stats = _user_stats(cfg, join_info["inviter_id"])
            stats["leave"] += 1

        _save(self.bot)

        descricao = f"\U0001f4e4 {member.mention} saiu do servidor."
        if join_info and join_info.get("inviter_id") is not None:
            descricao += f"\nFoi convidado por <@{join_info['inviter_id']}>."
        await _send_log(self.bot, guild, cfg, descricao)

        await _update_ranking_channel(self.bot, guild, cfg)

    # ── Cargos de recompensa ────────────────────────────────────────────

    async def _check_reward_roles(self, guild: discord.Guild, user_id: int, cfg: dict[str, Any]) -> None:
        member = guild.get_member(user_id)
        if member is None:
            return

        stats = _user_stats(cfg, user_id)
        total = _total_valid(stats)
        reward_roles: dict[str, int] = cfg.get("reward_roles", {})

        for amount_str, role_id in reward_roles.items():
            try:
                amount = int(amount_str)
            except ValueError:
                continue
            if total < amount:
                continue
            role = guild.get_role(role_id)
            if role and role not in member.roles:
                try:
                    await member.add_roles(role, reason="Cargo de recompensa por convites")
                except discord.HTTPException:
                    pass

    # ── !invitetracker / !painelconvites (painel principal) ─────────────

    @commands.command(
        name="invitetracker",
        aliases=("painelconvites", "configconvites"),
        help="Abre o painel principal do Invite Tracker.",
    )
    @commands.guild_only()
    async def invitetracker_cmd(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Sem permissão.")
            return

        embed, view = _build_main_panel(self.bot, ctx.guild, ctx.author.id)
        await ctx.send(embed=embed, view=view)

    # ── !cargosrecompensa (atalho direto para o painel de cargos) ───────

    @commands.command(
        name="cargosrecompensa",
        aliases=("recompensasconvite", "inviterewards"),
        help="Abre o painel de cargos de recompensa por convites.",
    )
    @commands.guild_only()
    async def cargos_recompensa_cmd(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Sem permissão.")
            return

        cfg = _cfg(self.bot, ctx.guild.id)
        embed = _build_rewards_embed(ctx.guild, cfg)
        view = RewardRolesView(self.bot, ctx.guild, ctx.author.id)
        message = await ctx.send(embed=embed, view=view)
        view.panel_message = message

    # ── !invites (estatisticas, sem autodelete) ─────────────────────────

    @commands.command(
        name="invites",
        aliases=("convites",),
        help="Mostra as estatisticas de convites de um membro. Uso: !invites [@membro]",
    )
    @commands.guild_only()
    async def invites_cmd(self, ctx: commands.Context, membro: discord.Member | None = None) -> None:
        alvo = membro or ctx.author
        embed = _build_stats_embed(self.bot, ctx.guild, alvo)
        await ctx.send(embed=embed)

    # ── !invitediv (estatisticas, some em 7s — print 4) ─────────────────

    @commands.command(
        name="invitediv",
        aliases=("convitesdiv",),
        help="Mostra suas estatisticas de convites em um embed temporario (some em 5s). Uso: !invitediv [@membro]",
    )
    @commands.guild_only()
    async def invitediv_cmd(self, ctx: commands.Context, membro: discord.Member | None = None) -> None:
        alvo = membro or ctx.author
        embed = _build_stats_embed(self.bot, ctx.guild, alvo)
        msg = await ctx.send(embed=embed)

        try:
            await ctx.message.delete()
        except discord.HTTPException:
            pass

        await asyncio.sleep(STATS_EMBED_AUTODELETE_SECONDS)

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

    # ── !rankdiv (ranking de convites do servidor) ───────────────────────

    @commands.command(
        name="rankdiv",
        aliases=("rankconvites", "topconvites"),
        help="Mostra o ranking de convites do servidor (some em 5s).",
    )
    @commands.guild_only()
    async def rankdiv_cmd(self, ctx: commands.Context) -> None:
        cfg = _cfg(self.bot, ctx.guild.id)
        embed = _build_ranking_embed(self.bot, ctx.guild, cfg)
        msg = await ctx.send(embed=embed)

        try:
            await ctx.message.delete()
        except discord.HTTPException:
            pass

        await asyncio.sleep(STATS_EMBED_AUTODELETE_SECONDS)

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

    # ── Convites bonus (necessario para o campo "Bônus" ter utilidade) ──

    @commands.command(
        name="addbonusinvite",
        aliases=("addinvitebonus",),
        help="Adiciona convites bonus a um membro. Uso: !addbonusinvite @membro quantidade",
    )
    @commands.guild_only()
    async def addbonus_cmd(self, ctx: commands.Context, membro: discord.Member, quantidade: int) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Sem permissão.")
            return
        if quantidade <= 0:
            await ctx.send("A quantidade precisa ser maior que zero.")
            return

        cfg = _cfg(self.bot, ctx.guild.id)
        stats = _user_stats(cfg, membro.id)
        stats["bonus"] += quantidade
        _save(self.bot)

        await ctx.send(
            f"Adicionados **{quantidade}** convite(s) bônus a {membro.mention}. "
            f"Total de bônus agora: `{stats['bonus']}`."
        )
        await self._check_reward_roles(ctx.guild, membro.id, cfg)
        await _update_ranking_channel(self.bot, ctx.guild, cfg)

    @commands.command(
        name="removebonusinvite",
        aliases=("rembonusinvite",),
        help="Remove convites bonus de um membro. Uso: !removebonusinvite @membro quantidade",
    )
    @commands.guild_only()
    async def removebonus_cmd(self, ctx: commands.Context, membro: discord.Member, quantidade: int) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Sem permissão.")
            return
        if quantidade <= 0:
            await ctx.send("A quantidade precisa ser maior que zero.")
            return

        cfg = _cfg(self.bot, ctx.guild.id)
        stats = _user_stats(cfg, membro.id)
        stats["bonus"] -= quantidade
        _save(self.bot)

        await ctx.send(
            f"Removidos **{quantidade}** convite(s) bônus de {membro.mention}. "
            f"Total de bônus agora: `{stats['bonus']}`."
        )
        await _update_ranking_channel(self.bot, ctx.guild, cfg)

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(InviteTrackerCog(bot))