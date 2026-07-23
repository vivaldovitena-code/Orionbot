from __future__ import annotations

import asyncio
import time
from typing import Optional

import discord
from discord.ext import commands, tasks

from bot.utils.panels import SectionConfigView, build_section_panel

# ---------------------------------------------------------------------------
# Modulo: Protecao de Cargos
#
# Impede alteracoes nao autorizadas em cargos do servidor. Sempre que um
# cargo e adicionado ou removido de um membro, o bot verifica se quem
# aplicou a alteracao possui um cargo autorizado com permissao para
# gerir aquele cargo especifico. Se nao tiver, a alteracao e revertida
# automaticamente e o incidente e registado no canal de logs.
#
# Estrutura de configuracao (config[SECTION]):
#   enabled: bool
#   log_channel_id: int | None
#   authorized_roles: dict[str, list[int]]
#       chave   -> id (str) do cargo autorizado a gerir outros cargos
#       valores -> lista de ids dos cargos que esse cargo autorizado
#                  pode adicionar/remover de outros membros
#
# Devido ao sistema de cache interno, alteracoes na configuracao
# (ativar/desativar, lista de cargos, canal de logs) podem levar ate
# cerca de 1 minuto para entrarem em vigor no monitor de eventos.
# ---------------------------------------------------------------------------

SECTION = "protecao_cargos"
TITLE = "Protecao de Cargos"
DESCRIPTION = (
    "Impede alteracoes nao autorizadas em cargos, restaurando automaticamente"
    " cargos adicionados ou removidos indevidamente e registando todas as"
    " tentativas no canal de logs."
)

DEFAULTS: dict = {
    "enabled": False,
    "log_channel_id": None,
    "authorized_roles": {},
}

MENU_INFO = {
    "name": "Protecao de Cargos",
    "emoji": "",
    "description": DESCRIPTION[:50].rstrip() + "...",
    "slug": "config_protecao_cargos",
}

CACHE_REFRESH_SECONDS = 60


# ---------------------------------------------------------------------------
# Helpers de configuracao
# ---------------------------------------------------------------------------

async def _get_config(bot, guild_id: int) -> dict:
    section = bot.get_config_section(guild_id, SECTION, DEFAULTS)
    return section


def _save_config(bot, guild_id: int, section_config: dict) -> None:
    bot.save_guild_config(guild_id, SECTION, section_config)


def _fmt_role_mentions(guild: discord.Guild, role_ids: list[int]) -> str:
    if not role_ids:
        return "Nenhum cargo definido."
    mentions = []
    for rid in role_ids:
        role = guild.get_role(rid)
        mentions.append(role.mention if role else f"Cargo removido (`{rid}`)")
    return ", ".join(mentions)


# ---------------------------------------------------------------------------
# Builder de painel
# ---------------------------------------------------------------------------

async def build_panel(guild, bot, config):
    section_config = config.get(SECTION, DEFAULTS)

    status = "Ativado" if section_config.get("enabled") else "Desativado"
    log_channel_id = section_config.get("log_channel_id")
    log_channel_text = f"<#{log_channel_id}>" if log_channel_id else "Nao definido."
    total_authorized = len(section_config.get("authorized_roles", {}))

    description = (
        f"{DESCRIPTION}\n\n"
        f"**Informacoes**\n"
        f"Status: {status}\n"
        f"Cargos com Permissao: {total_authorized if total_authorized else 'Nao definido.'}\n"
        f"Canal Logs: {log_channel_text}\n\n"
        f"**Observacoes**\n"
        f"Ao ativar o sistema, a adicao de cargos no servidor sera bloqueada.\n"
        f"Membros com algum cargo permitido especifico so poderao setar"
        f" cargos da sua propria lista.\n\n"
        f"As alteracoes de configuracao podem levar ate cerca de 1 minuto"
        f" para entrarem em vigor devido ao sistema de cache."
    )

    return await build_section_panel(
        guild,
        bot,
        config,
        section=SECTION,
        title=TITLE,
        description=description,
        defaults=DEFAULTS,
    )


# ---------------------------------------------------------------------------
# Modais / fluxos de chat
# ---------------------------------------------------------------------------

class _WaitForCancelled(Exception):
    pass


async def _wait_for_role_mention(
    bot,
    interaction: discord.Interaction,
    prompt: str,
    timeout: int = 60,
) -> Optional[discord.Role]:
    """Pede ao utilizador para mencionar um cargo no chat. Aceita 'cancelar'."""
    channel = interaction.channel
    await interaction.followup.send(prompt, ephemeral=True)

    def check(message: discord.Message) -> bool:
        return message.author.id == interaction.user.id and message.channel.id == channel.id

    try:
        message = await bot.wait_for("message", check=check, timeout=timeout)
    except asyncio.TimeoutError:
        await interaction.followup.send("Tempo esgotado. Operacao cancelada.", ephemeral=True)
        raise _WaitForCancelled

    try:
        await message.delete()
    except discord.HTTPException:
        pass

    content = message.content.strip()
    if content.lower() in {"cancelar", "cancel"}:
        await interaction.followup.send("Operacao cancelada.", ephemeral=True)
        raise _WaitForCancelled

    if not message.role_mentions:
        await interaction.followup.send(
            "Nenhum cargo mencionado. Operacao cancelada.", ephemeral=True
        )
        raise _WaitForCancelled

    return message.role_mentions[0]


async def _wait_for_role_mentions(
    bot,
    interaction: discord.Interaction,
    prompt: str,
    timeout: int = 90,
) -> Optional[list[discord.Role]]:
    """Pede ao utilizador para mencionar um ou mais cargos no chat."""
    channel = interaction.channel
    await interaction.followup.send(prompt, ephemeral=True)

    def check(message: discord.Message) -> bool:
        return message.author.id == interaction.user.id and message.channel.id == channel.id

    try:
        message = await bot.wait_for("message", check=check, timeout=timeout)
    except asyncio.TimeoutError:
        await interaction.followup.send("Tempo esgotado. Operacao cancelada.", ephemeral=True)
        raise _WaitForCancelled

    try:
        await message.delete()
    except discord.HTTPException:
        pass

    content = message.content.strip()
    if content.lower() in {"cancelar", "cancel"}:
        await interaction.followup.send("Operacao cancelada.", ephemeral=True)
        raise _WaitForCancelled

    if not message.role_mentions:
        await interaction.followup.send(
            "Nenhum cargo mencionado. Operacao cancelada.", ephemeral=True
        )
        raise _WaitForCancelled

    return message.role_mentions


# ---------------------------------------------------------------------------
# View: Configurar Cargos (Adicionar / Editar Lista / Ver Lista)
# ---------------------------------------------------------------------------

class RoleConfigView(discord.ui.View):
    def __init__(self, bot, owner_id: int, guild_id: int, parent_view: "ConfigView") -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild_id = guild_id
        self.parent_view = parent_view

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Voce nao tem permissao para interagir com este painel.",
                ephemeral=True,
            )
            return False
        return True

    def _build_embed(self, editing_role: Optional[discord.Role] = None) -> discord.Embed:
        embed = discord.Embed(
            title=f"{self.parent_view.owner_display} - Editando Cargos",
            color=0xFFFFFF,
        )
        embed.add_field(
            name="Informacoes",
            value=(
                f"Editando cargo: {editing_role.mention if editing_role else 'Nenhum'}\n"
                f"Cargos na lista: Nao definido."
            ),
            inline=False,
        )
        embed.add_field(
            name="Observacoes",
            value=(
                "Clique no botao adicionar cargo para adicionar um cargo"
                " permitido ou editar a lista de um cargo permitido ja existente."
            ),
            inline=False,
        )
        return embed

    @discord.ui.button(label="Adicionar Cargo", style=discord.ButtonStyle.success, row=0)
    async def add_role(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        try:
            authorized_role = await _wait_for_role_mention(
                self.bot,
                interaction,
                "Mencione o cargo que tera permissao para gerir outros cargos.\n"
                "Envie `cancelar` para abortar.",
            )
        except _WaitForCancelled:
            return

        section_config = await _get_config(self.bot, self.guild_id)
        authorized_roles = section_config.setdefault("authorized_roles", {})
        key = str(authorized_role.id)
        if key in authorized_roles:
            await interaction.followup.send(
                "Esse cargo ja esta na lista de cargos autorizados. Use"
                " 'Editar Lista' para alterar os cargos que ele pode gerir.",
                ephemeral=True,
            )
            return

        try:
            managed_roles = await _wait_for_role_mentions(
                self.bot,
                interaction,
                f"Mencione agora quais cargos o cargo {authorized_role.mention}"
                " podera adicionar/remover de outros membros (pode mencionar"
                " varios de uma vez). Envie `cancelar` para abortar.",
            )
        except _WaitForCancelled:
            return

        authorized_roles[key] = [r.id for r in managed_roles]
        _save_config(self.bot, self.guild_id, section_config)
        self.bot.dispatch("protecao_cargos_config_updated", self.guild_id)

        await interaction.followup.send(
            f"Cargo {authorized_role.mention} adicionado com permissao para gerir:"
            f" {_fmt_role_mentions(guild, authorized_roles[key])}",
            ephemeral=True,
        )

    @discord.ui.button(label="Editar Lista", style=discord.ButtonStyle.primary, row=0)
    async def edit_list(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        section_config = await _get_config(self.bot, self.guild_id)
        authorized_roles = section_config.setdefault("authorized_roles", {})

        if not authorized_roles:
            await interaction.followup.send(
                "Ainda nao existem cargos autorizados. Use 'Adicionar Cargo' primeiro.",
                ephemeral=True,
            )
            return

        try:
            target_role = await _wait_for_role_mention(
                self.bot,
                interaction,
                "Mencione o cargo autorizado que deseja editar.\n"
                "Envie `cancelar` para abortar.",
            )
        except _WaitForCancelled:
            return

        key = str(target_role.id)
        if key not in authorized_roles:
            await interaction.followup.send(
                "Esse cargo nao esta na lista de cargos autorizados.",
                ephemeral=True,
            )
            return

        try:
            new_roles = await _wait_for_role_mentions(
                self.bot,
                interaction,
                f"Mencione a nova lista completa de cargos que"
                f" {target_role.mention} podera gerir (substitui a lista"
                " atual). Envie `cancelar` para abortar.",
            )
        except _WaitForCancelled:
            return

        authorized_roles[key] = [r.id for r in new_roles]
        _save_config(self.bot, self.guild_id, section_config)
        self.bot.dispatch("protecao_cargos_config_updated", self.guild_id)

        await interaction.followup.send(
            f"Lista de {target_role.mention} atualizada:"
            f" {_fmt_role_mentions(guild, authorized_roles[key])}",
            ephemeral=True,
        )

    @discord.ui.button(label="Ver Lista", style=discord.ButtonStyle.secondary, row=0)
    async def view_list(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        embed = await _build_list_embed(self.bot, interaction.guild, self.guild_id)
        await interaction.followup.send(embed=embed, ephemeral=True)


async def _build_list_embed(bot, guild: discord.Guild, guild_id: int) -> discord.Embed:
    section_config = await _get_config(bot, guild_id)
    authorized_roles = section_config.get("authorized_roles", {})

    embed = discord.Embed(title="Cargos Autorizados", color=0xFFFFFF)
    if not authorized_roles:
        embed.description = "Nenhum cargo autorizado configurado."
        return embed

    for role_id, managed_ids in authorized_roles.items():
        role = guild.get_role(int(role_id))
        role_name = role.mention if role else f"Cargo removido (`{role_id}`)"
        embed.add_field(
            name=role_name,
            value=_fmt_role_mentions(guild, managed_ids),
            inline=False,
        )
    return embed


# ---------------------------------------------------------------------------
# Modal / view de canal de logs
# ---------------------------------------------------------------------------

async def _wait_for_channel_mention(
    bot,
    interaction: discord.Interaction,
    prompt: str,
    timeout: int = 60,
) -> Optional[discord.TextChannel]:
    channel = interaction.channel
    await interaction.followup.send(prompt, ephemeral=True)

    def check(message: discord.Message) -> bool:
        return message.author.id == interaction.user.id and message.channel.id == channel.id

    try:
        message = await bot.wait_for("message", check=check, timeout=timeout)
    except asyncio.TimeoutError:
        await interaction.followup.send("Tempo esgotado. Operacao cancelada.", ephemeral=True)
        raise _WaitForCancelled

    try:
        await message.delete()
    except discord.HTTPException:
        pass

    content = message.content.strip()
    if content.lower() in {"cancelar", "cancel"}:
        await interaction.followup.send("Operacao cancelada.", ephemeral=True)
        raise _WaitForCancelled

    if not message.channel_mentions:
        await interaction.followup.send(
            "Nenhum canal mencionado. Operacao cancelada.", ephemeral=True
        )
        raise _WaitForCancelled

    return message.channel_mentions[0]


class ConfirmResetView(discord.ui.View):
    def __init__(self, owner_id: int) -> None:
        super().__init__(timeout=60)
        self.owner_id = owner_id
        self.confirmed: Optional[bool] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Voce nao tem permissao para interagir com este painel.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Confirmar Reset", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.confirmed = True
        await interaction.response.defer()
        self.stop()

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.confirmed = False
        await interaction.response.defer()
        self.stop()


# ---------------------------------------------------------------------------
# View principal do modulo
# ---------------------------------------------------------------------------

class ConfigView(SectionConfigView):
    """
    Painel principal de Protecao de Cargos.
    Herda toggle (Ativar/Desativar) e Voltar do SectionConfigView.
    Acrescenta: Configurar Cargos, Canal Logs, Listar Cargos, Resetar Tudo.
    """

    def __init__(self, bot, owner_id: int, module_slug: str, owner_display: str = "") -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=SECTION,
            title=TITLE,
            description=DESCRIPTION,
            defaults=DEFAULTS,
        )
        self.owner_display = owner_display

        configurar = discord.ui.Button(
            label="Configurar Cargos", style=discord.ButtonStyle.primary, row=1
        )
        configurar.callback = self._configurar_cargos
        self.add_item(configurar)

        canal_logs = discord.ui.Button(
            label="Canal Logs", style=discord.ButtonStyle.secondary, row=1
        )
        canal_logs.callback = self._canal_logs
        self.add_item(canal_logs)

        listar = discord.ui.Button(
            label="Listar Cargos", style=discord.ButtonStyle.secondary, row=1
        )
        listar.callback = self._listar_cargos
        self.add_item(listar)

        resetar = discord.ui.Button(
            label="Resetar Tudo", style=discord.ButtonStyle.danger, row=2
        )
        resetar.callback = self._resetar_tudo
        self.add_item(resetar)

    async def _configurar_cargos(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Voce nao tem permissao para interagir com este painel.",
                ephemeral=True,
            )
            return
        view = RoleConfigView(self.bot, self.owner_id, interaction.guild.id, self)
        embed = view._build_embed()
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    async def _canal_logs(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Voce nao tem permissao para interagir com este painel.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            channel = await _wait_for_channel_mention(
                self.bot,
                interaction,
                "Mencione o canal onde os logs de protecao de cargos serao enviados.\n"
                "Envie `cancelar` para abortar.",
            )
        except _WaitForCancelled:
            return

        section_config = await _get_config(self.bot, interaction.guild.id)
        section_config["log_channel_id"] = channel.id
        _save_config(self.bot, interaction.guild.id, section_config)
        self.bot.dispatch("protecao_cargos_config_updated", interaction.guild.id)

        await interaction.followup.send(
            f"Canal de logs definido para {channel.mention}.", ephemeral=True
        )
        await self.refresh_panel(interaction)

    async def _listar_cargos(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Voce nao tem permissao para interagir com este painel.",
                ephemeral=True,
            )
            return
        embed = await _build_list_embed(self.bot, interaction.guild, interaction.guild.id)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _resetar_tudo(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Voce nao tem permissao para interagir com este painel.",
                ephemeral=True,
            )
            return

        confirm_view = ConfirmResetView(self.owner_id)
        await interaction.response.send_message(
            "Tem a certeza que deseja resetar toda a configuracao de"
            " Protecao de Cargos? Esta acao e irreversivel.",
            view=confirm_view,
            ephemeral=True,
        )
        await confirm_view.wait()

        if not confirm_view.confirmed:
            await interaction.followup.send("Operacao cancelada.", ephemeral=True)
            return

        _save_config(self.bot, interaction.guild.id, dict(DEFAULTS))
        self.bot.dispatch("protecao_cargos_config_updated", interaction.guild.id)
        await interaction.followup.send(
            "Configuracao de Protecao de Cargos resetada.", ephemeral=True
        )
        await self.refresh_panel(interaction)

    async def refresh_panel(self, interaction: discord.Interaction) -> None:
        """Atualiza o embed do painel apos uma alteracao, se possivel."""
        if hasattr(self, "update_panel"):
            try:
                await self.update_panel(interaction)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Cog: monitor de alteracoes de cargos + cache
# ---------------------------------------------------------------------------

class ProtecaoCargosCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        # cache[guild_id] = {"enabled": bool, "log_channel_id": int|None,
        #                     "authorized_roles": {role_id: set(managed_ids)},
        #                     "loaded_at": float}
        self._cache: dict[int, dict] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self.cache_refresh_loop.start()

    def cog_unload(self) -> None:
        self.cache_refresh_loop.cancel()

    def _get_lock(self, guild_id: int) -> asyncio.Lock:
        return self._locks.setdefault(guild_id, asyncio.Lock())

    async def _load_cache(self, guild_id: int) -> dict:
        section_config = await _get_config(self.bot, guild_id)
        authorized_roles = {
            int(role_id): set(managed_ids)
            for role_id, managed_ids in section_config.get("authorized_roles", {}).items()
        }
        data = {
            "enabled": section_config.get("enabled", False),
            "log_channel_id": section_config.get("log_channel_id"),
            "authorized_roles": authorized_roles,
            "loaded_at": time.monotonic(),
        }
        self._cache[guild_id] = data
        return data

    async def _get_cache(self, guild_id: int) -> dict:
        cached = self._cache.get(guild_id)
        if cached is None:
            async with self._get_lock(guild_id):
                cached = self._cache.get(guild_id)
                if cached is None:
                    cached = await self._load_cache(guild_id)
        return cached

    @tasks.loop(seconds=CACHE_REFRESH_SECONDS)
    async def cache_refresh_loop(self) -> None:
        for guild_id in list(self._cache.keys()):
            try:
                await self._load_cache(guild_id)
            except Exception:
                continue

    @cache_refresh_loop.before_loop
    async def _before_cache_refresh(self) -> None:
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_protecao_cargos_config_updated(self, guild_id: int) -> None:
        # Forca recarregamento imediato quando o painel altera a configuracao.
        try:
            await self._load_cache(guild_id)
        except Exception:
            pass

    async def _get_responsible_moderator(
        self, guild: discord.Guild, member: discord.Member
    ) -> Optional[discord.Member]:
        """Consulta o audit log para descobrir quem alterou os cargos do membro."""
        try:
            async for entry in guild.audit_logs(
                limit=5, action=discord.AuditLogAction.member_role_update
            ):
                if entry.target and entry.target.id == member.id:
                    if isinstance(entry.user, discord.Member):
                        return entry.user
                    return guild.get_member(entry.user.id)
        except discord.Forbidden:
            return None
        return None

    async def _send_log(
        self,
        guild: discord.Guild,
        cache: dict,
        infrator: discord.abc.User,
        action: str,
        restored_roles: list[discord.Role],
        authorized_role: Optional[discord.Role],
        reason: str,
    ) -> None:
        log_channel_id = cache.get("log_channel_id")
        if not log_channel_id:
            return

        try:
            channel = guild.get_channel(log_channel_id) or await guild.fetch_channel(log_channel_id)
        except (discord.NotFound, discord.Forbidden):
            return

        embed = discord.Embed(title="Protecao de Cargos", color=0xFFFFFF)
        embed.add_field(
            name="Infrator",
            value=f"Tag: {infrator}\nID: {infrator.id}",
            inline=False,
        )
        acao_label = "adicionar" if action == "add" else "remover"
        embed.add_field(
            name=f"Tentou {acao_label} cargos de:",
            value=f"Tag: {infrator}\nID: {infrator.id}",
            inline=False,
        )
        restaurados_label = "Cargos removidos" if action == "add" else "Cargos restaurados"
        embed.add_field(
            name=restaurados_label,
            value=", ".join(r.mention for r in restored_roles) if restored_roles else "Nenhum",
            inline=False,
        )
        embed.add_field(name="Motivo", value=reason, inline=False)

        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if before.roles == after.roles:
            return

        guild = after.guild
        cache = await self._get_cache(guild.id)
        if not cache.get("enabled"):
            return

        before_ids = {r.id for r in before.roles}
        after_ids = {r.id for r in after.roles}
        added_ids = after_ids - before_ids
        removed_ids = before_ids - after_ids
        if not added_ids and not removed_ids:
            return

        moderator = await self._get_responsible_moderator(guild, after)
        if moderator is None or moderator.id == self.bot.user.id:
            return
        if moderator.id == after.id:
            # Auto-atribuicao (ex: cargos de reacao) nao e tratada aqui.
            return
        if moderator.guild_permissions.administrator:
            return

        authorized_roles: dict[int, set] = cache.get("authorized_roles", {})
        moderator_role_ids = {r.id for r in moderator.roles}
        allowed_managed_ids: set = set()
        matching_authorized_role: Optional[discord.Role] = None
        for role_id in moderator_role_ids:
            if role_id in authorized_roles:
                allowed_managed_ids |= authorized_roles[role_id]
                if matching_authorized_role is None:
                    matching_authorized_role = guild.get_role(role_id)

        unauthorized_added = [
            rid for rid in added_ids if rid not in allowed_managed_ids
        ]
        unauthorized_removed = [
            rid for rid in removed_ids if rid not in allowed_managed_ids
        ]

        if not unauthorized_added and not unauthorized_removed:
            return

        target_roles = list(after.roles)
        restored: list[discord.Role] = []

        for rid in unauthorized_added:
            role = guild.get_role(rid)
            if role and role in target_roles:
                target_roles.remove(role)
                restored.append(role)

        for rid in unauthorized_removed:
            role = guild.get_role(rid)
            if role and role not in target_roles:
                target_roles.append(role)
                restored.append(role)

        if not restored:
            return

        try:
            await after.edit(roles=target_roles, reason="Protecao de Cargos: alteracao nao autorizada")
        except discord.Forbidden:
            return
        except discord.HTTPException:
            return

        if unauthorized_added and not unauthorized_removed:
            action = "add"
            reason = "Utilizador nao possui cargo com permissao para adicionar cargos"
        elif unauthorized_removed and not unauthorized_added:
            action = "remove"
            reason = "Utilizador nao possui cargo com permissao para remover cargos"
        else:
            action = "add"
            reason = "Utilizador nao possui cargo com permissao para alterar cargos"

        await self._send_log(
            guild,
            cache,
            moderator,
            action,
            restored,
            matching_authorized_role,
            reason,
        )


async def setup(bot) -> None:
    await bot.add_cog(ProtecaoCargosCog(bot))
