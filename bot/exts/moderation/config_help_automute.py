from __future__ import annotations

import asyncio
import copy
import datetime
import time
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.bot_permissions import action_has_custom_grants, can_use_action

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Sistema de Mute",
    "description": "Desmuta automaticamente utilizadores após o fim da punição.",
}

SECTION = "config_help_automute"
TITLE = "Desmute Automático"
DESCRIPTION = "Desmuta automaticamente utilizadores após o fim da punição."

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "mute_role_id": None,
    "mod_role_id": None,
    "log_channel_id": None,
    "immune_roles": [],
}

# ---------------------------------------------------------------------------
# Helpers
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


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


def _parse_duration(raw: str) -> int | None:
    """Converte strings como '10m', '2h', '1d', '30s' em segundos."""
    raw = raw.strip().lower()
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    if len(raw) >= 2 and raw[-1] in units and raw[:-1].isdigit():
        return int(raw[:-1]) * units[raw[-1]]
    if raw.isdigit():
        return int(raw)
    return None


def _format_duration(seconds: int) -> str:
    parts = []
    for label, val in [("d", 86400), ("h", 3600), ("m", 60), ("s", 1)]:
        if seconds >= val:
            parts.append(f"{seconds // val}{label}")
            seconds %= val
    return " ".join(parts) if parts else "0s"


def _has_mod_perm(bot: Any, member: discord.Member, guild_id: int, cfg: dict) -> bool:
    """Admins sempre têm permissão. Outros precisam do cargo mod configurado.

    Recebe `member` e `guild_id` diretamente (em vez de um discord.Interaction)
    para poder ser reaproveitada tanto pelos slash commands quanto pelos
    comandos por prefixo (commands.Context nao tem `.user`/`.guild_id`).
    """
    if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
        return True
    if action_has_custom_grants(bot, guild_id, "mute_unmute"):
        return can_use_action(
            bot,
            guild_id,
            member,
            "mute_unmute",
            default_permissions=("moderate_members",),
        )
    mod_role_id = cfg.get("mod_role_id")
    if mod_role_id and any(r.id == mod_role_id for r in member.roles):
        return True
    return False

# ---------------------------------------------------------------------------
# Mute / Unmute helpers de baixo nível
# ---------------------------------------------------------------------------

async def _apply_mute(
    member: discord.Member,
    duration: int,
    reason: str,
    mute_role: discord.Role | None,
) -> None:
    """Aplica mute via cargo ou timeout nativo."""
    if mute_role:
        await member.add_roles(mute_role, reason=reason)
    else:
        until = discord.utils.utcnow() + datetime.timedelta(seconds=duration)
        await member.timeout(until, reason=reason)


async def _remove_mute(
    member: discord.Member,
    reason: str,
    mute_role: discord.Role | None,
) -> None:
    """Remove mute via cargo ou timeout nativo."""
    if mute_role and mute_role in member.roles:
        await member.remove_roles(mute_role, reason=reason)
    elif member.is_timed_out():
        await member.timeout(None, reason=reason)


def _is_muted(member: discord.Member, mute_role: discord.Role | None) -> bool:
    if mute_role:
        return mute_role in member.roles
    return member.is_timed_out()

# ---------------------------------------------------------------------------
# Log embed — estilo do print
# ---------------------------------------------------------------------------

async def send_mute_log(
    guild: discord.Guild,
    bot: Any,
    *,
    muted_member: discord.Member,
    moderator: discord.Member | None,
    duration_seconds: int,
    reason: str = "Sem motivo informado",
    mute_role: discord.Role | None = None,
) -> discord.Message | None:
    cfg = _cfg(bot, guild.id)
    log_channel_id = cfg.get("log_channel_id")
    if not log_channel_id:
        return None
    channel = guild.get_channel(log_channel_id)
    if not channel:
        return None

    mod_str = moderator.mention if moderator else "Sistema"
    mod_display = f"{moderator.mention} ({moderator.display_name})" if moderator else "Sistema"
    end_timestamp = int(time.time()) + duration_seconds
    countdown = f"<t:{end_timestamp}:R>"

    embed = discord.Embed(color=0x2B2D31, timestamp=discord.utils.utcnow())

    # Cabeçalho: icon do servidor como author
    guild_name = guild.name
    if guild.icon:
        embed.set_author(name=guild_name, icon_url=guild.icon.url)
    else:
        embed.set_author(name=guild_name)

    # Avatar do membro mutado no thumbnail
    if muted_member.display_avatar:
        embed.set_thumbnail(url=muted_member.display_avatar.url)

    # Título estilo "Aviso recebido"
    embed.title = f"Mute aplicado, {muted_member.display_name}"

    # Descrição
    embed.description = (
        f"Olá, o usuario  {muted_member.mention}. foi mutado "
        
    )

    # Motivo da Punição
    embed.add_field(name="Motivo da Punição", value=f"`{reason}`", inline=False)

    # Duração em tempo real
    embed.add_field(name="Duração", value=countdown, inline=False)

    # Caso e Moderador lado a lado
    embed.add_field(name="Usuário Mutado", value=muted_member.mention, inline=True)
    embed.add_field(name="Moderador", value=mod_display, inline=True)

    # Rodapé: icon do servidor + nome + data automática via timestamp
    if guild.icon:
        embed.set_footer(text=guild_name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild_name)

    view = _MuteLogView(
        bot=bot,
        guild=guild,
        muted_member=muted_member,
        mute_role=mute_role,
        original_duration=duration_seconds,
    )

    try:
        msg = await channel.send(embed=embed, view=view)
        return msg
    except discord.HTTPException:
        return None

# ---------------------------------------------------------------------------
# View dos botões no log: Cancelar Mute | Aumentar Mute
# ---------------------------------------------------------------------------

class _MuteLogView(discord.ui.View):
    def __init__(
        self,
        *,
        bot: Any,
        guild: discord.Guild,
        muted_member: discord.Member,
        mute_role: discord.Role | None,
        original_duration: int,
    ) -> None:
        super().__init__(timeout=None)  # persistente enquanto o bot estiver online
        self.bot = bot
        self.guild = guild
        self.muted_member_id = muted_member.id
        self.mute_role = mute_role
        self.original_duration = original_duration
        self.extra_duration = 0  # segundos adicionados por "Aumentar Mute"

    def _get_member(self) -> discord.Member | None:
        return self.guild.get_member(self.muted_member_id)

    def _mod_check(self, interaction: discord.Interaction) -> bool:
        cfg = _cfg(self.bot, interaction.guild_id)
        return _has_mod_perm(self.bot, interaction.user, interaction.guild_id, cfg)

    @discord.ui.button(label="Cancelar Mute", style=discord.ButtonStyle.danger, emoji="🔇")
    async def cancel_mute(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not self._mod_check(interaction):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        member = self._get_member()
        if not member:
            await interaction.response.send_message("Membro não encontrado no servidor.", ephemeral=True)
            return

        if not _is_muted(member, self.mute_role):
            await interaction.response.send_message("Este membro não está mais mutado.", ephemeral=True)
            return

        await interaction.response.defer()
        await _remove_mute(member, f"Mute cancelado por {interaction.user}", self.mute_role)

        # Edita o embed do log para mostrar que foi cancelado
        embed = interaction.message.embeds[0]
        embed.color = 0x57F287
        embed.set_field_at(
            index=next(i for i, f in enumerate(embed.fields) if f.name == "Duração"),
            name="Duração",
            value="Mute cancelado manualmente.",
            inline=False,
        )

        # Desabilita todos os botões
        for item in self.children:
            item.disabled = True

        await interaction.message.edit(embed=embed, view=self)

    @discord.ui.button(label="Aumentar Mute", style=discord.ButtonStyle.secondary, emoji="⏫")
    async def increase_mute(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not self._mod_check(interaction):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        member = self._get_member()
        if not member:
            await interaction.response.send_message("Membro não encontrado no servidor.", ephemeral=True)
            return

        if not _is_muted(member, self.mute_role):
            await interaction.response.send_message("Este membro não está mais mutado.", ephemeral=True)
            return

        instrucoes = discord.Embed(
            title="Aumentar Duração do Mute",
            description=(
                "Quanto tempo deseja **adicionar** ao mute atual?\n\n"
                "Exemplos: `10m`, `1h`, `2d`\n\n"
                "Você tem **30 segundos** para responder."
            ),
            color=0xFFFFFF,
        )
        await interaction.response.send_message(embed=instrucoes, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await self.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            return

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        extra = _parse_duration(msg.content.strip())
        if not extra or extra <= 0:
            await interaction.followup.send("Duração inválida.", ephemeral=True)
            return

        self.extra_duration += extra

        # Recalcula o novo fim
        if self.mute_role:
            # Para cargo: agenda novo desmute (o anterior vai ignorar pois o cargo já terá sido removido ou estará sem efeito)
            # Não há como saber o tempo restante exato sem persistência — adicionamos ao original
            new_total = self.original_duration + self.extra_duration
            new_end = int(time.time()) + extra  # aproximado: adiciona à partir de agora
        else:
            # Para timeout nativo: calcula quanto tempo falta + extra
            if member.timed_out_until:
                remaining = (member.timed_out_until - discord.utils.utcnow()).total_seconds()
                remaining = max(0, int(remaining))
            else:
                remaining = 0
            new_total = remaining + extra
            new_end = int(time.time()) + new_total

            max_timeout = 28 * 24 * 3600
            if new_total > max_timeout:
                await interaction.followup.send(
                    "O timeout nativo do Discord tem limite máximo de **28 dias**.", ephemeral=True
                )
                return

            until = discord.utils.utcnow() + datetime.timedelta(seconds=new_total)
            try:
                await member.timeout(until, reason=f"Mute aumentado por {interaction.user}")
            except discord.HTTPException as e:
                await interaction.followup.send(f"Erro ao aumentar timeout: {e}", ephemeral=True)
                return

        # Agenda desmute do cargo com o tempo extra
        if self.mute_role:
            mute_role_ref = self.mute_role

            async def delayed_unmute_extra() -> None:
                await asyncio.sleep(extra)
                try:
                    m = self.guild.get_member(self.muted_member_id)
                    if m and mute_role_ref in m.roles:
                        await m.remove_roles(mute_role_ref, reason="Tempo de mute expirado (Auto)")
                except Exception:
                    pass

            asyncio.create_task(delayed_unmute_extra())

        # Atualiza embed do log
        embed = interaction.message.embeds[0]
        new_countdown = f"<t:{new_end}:R>"
        for i, field in enumerate(embed.fields):
            if field.name == "Duração":
                embed.set_field_at(i, name="Duração", value=new_countdown, inline=False)
                break

        await interaction.message.edit(embed=embed, view=self)
        await interaction.followup.send(
            f"Mute aumentado em **{_format_duration(extra)}**.", ephemeral=True
        )

    @discord.ui.button(label="Ver Perfil", style=discord.ButtonStyle.secondary, emoji="👤")
    async def view_profile(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        member = self._get_member()
        if not member:
            await interaction.response.send_message("Membro não encontrado.", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"Perfil — {member.display_name}",
            color=0xFFFFFF,
            timestamp=discord.utils.utcnow(),
        )
        if member.display_avatar:
            embed.set_thumbnail(url=member.display_avatar.url)

        embed.add_field(name="ID", value=str(member.id), inline=True)
        embed.add_field(name="Conta criada", value=f"<t:{int(member.created_at.timestamp())}:R>", inline=True)
        embed.add_field(name="Entrou no servidor", value=f"<t:{int(member.joined_at.timestamp())}:R>", inline=True)

        status = "Mutado" if _is_muted(member, self.mute_role) else "Não mutado"
        embed.add_field(name="Status de Mute", value=status, inline=False)

        await interaction.response.send_message(embed=embed, ephemeral=True)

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

    embed = discord.Embed(title=TITLE, color=0xFFFFFF)

    status_emoji = (
        "<a:38899greenloading:1513667812088873073>"
        if enabled
        else "<a:31830redloading:1513667612230418494>"
    )
    embed.add_field(name="Status", value=status_emoji, inline=False)

    mute_role_id = cfg.get("mute_role_id")
    if mute_role_id:
        role = guild.get_role(mute_role_id)
        mute_val = role.mention if role else f"ID: {mute_role_id} (removido)"
    else:
        mute_val = "Não configurado (usando timeout nativo)"
    embed.add_field(name="Cargo de Mute", value=mute_val, inline=False)

    mod_role_id = cfg.get("mod_role_id")
    if mod_role_id:
        role = guild.get_role(mod_role_id)
        mod_val = role.mention if role else f"ID: {mod_role_id} (removido)"
    else:
        mod_val = "Não configurado"
    embed.add_field(name="Cargo de Moderador", value=mod_val, inline=False)

    log_channel_id = cfg.get("log_channel_id")
    if log_channel_id:
        ch = guild.get_channel(log_channel_id)
        log_val = ch.mention if ch else f"ID: {log_channel_id} (removido)"
    else:
        log_val = "Não configurado"
    embed.add_field(name="Canal de Logs", value=log_val, inline=False)

    immune_roles: list[int] = cfg.get("immune_roles", [])
    if immune_roles:
        mentions = []
        for rid in immune_roles:
            r = guild.get_role(rid)
            mentions.append(r.mention if r else f"ID:{rid}")
        immune_val = ", ".join(mentions)
    else:
        immune_val = "Nenhum"
    embed.add_field(name="Cargos Imunes", value=immune_val, inline=False)

    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "Se um cargo de mute estiver configurado, o bot irá adicioná-lo ao membro. "
            "Caso contrário, será usado o timeout nativo do Discord. "
            "O desmute ocorre automaticamente após o tempo expirar. "
            "Administradores sempre têm permissão para usar os comandos."
        ),
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    if guild.icon:
        embed.set_footer(text=f"{guild.name}  |  ID: {guild.id}", icon_url=guild.icon.url)
    else:
        embed.set_footer(text=f"{guild.name}  |  ID: {guild.id}")

    view = ConfigView(bot, owner_id or 0, "help_channels", guild_id=guild.id)
    return embed, view

# ---------------------------------------------------------------------------
# ConfigView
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

        cfg = _cfg(bot, guild_id) if guild_id else copy.deepcopy(DEFAULTS)

        # Row 0
        self.add_item(_ToggleButton(cfg["enabled"]))
        self.add_item(_SetMuteRoleButton())
        self.add_item(_SetModRoleButton())
        self.add_item(_ConfigLogsButton())

        # Row 1
        self.add_item(_ImmuneRolesButton())
        self.add_item(_ResetButton())

# ---------------------------------------------------------------------------
# Botões do painel — row 0
# ---------------------------------------------------------------------------

class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(v.bot, interaction.guild_id)
        cfg["enabled"] = not cfg["enabled"]
        _save(v.bot)
        embed, nv = await build_panel(
            interaction.guild, v.bot,
            v.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        await interaction.message.edit(embed=embed, view=nv)


class _SetMuteRoleButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Setar Cargo Mute", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = discord.Embed(
            title="Setar Cargo de Mute",
            description=(
                "Mencione o cargo que será usado como **cargo de mute** no chat.\n\n"
                "Se não configurado, o bot usará o **timeout nativo** do Discord.\n\n"
                "Para remover o cargo configurado, escreva:\n"
                "`remover`\n\n"
                "Você tem **30 segundos** para responder."
            ),
            color=0xFFFFFF,
        )
        if interaction.guild.icon:
            instrucoes.set_footer(text=interaction.guild.name, icon_url=interaction.guild.icon.url)

        await interaction.response.send_message(embed=instrucoes, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await v.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            return

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        cfg = _cfg(v.bot, interaction.guild_id)
        if msg.content.strip().lower() == "remover":
            cfg["mute_role_id"] = None
        elif msg.role_mentions:
            cfg["mute_role_id"] = msg.role_mentions[0].id
        else:
            content = msg.content.strip().strip("<@&>")
            if content.isdigit():
                cfg["mute_role_id"] = int(content)

        _save(v.bot)
        embed, nv = await build_panel(
            interaction.guild, v.bot,
            v.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        await panel_message.edit(embed=embed, view=nv)


class _SetModRoleButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Setar Cargo Mod", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = discord.Embed(
            title="Setar Cargo de Moderador",
            description=(
                "Mencione o cargo que terá permissão para utilizar o **comando mute**.\n\n"
                "Administradores sempre têm acesso independentemente desta configuração.\n\n"
                "Para remover, escreva:\n"
                "`remover`\n\n"
                "Você tem **30 segundos** para responder."
            ),
            color=0xFFFFFF,
        )
        if interaction.guild.icon:
            instrucoes.set_footer(text=interaction.guild.name, icon_url=interaction.guild.icon.url)

        await interaction.response.send_message(embed=instrucoes, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await v.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            return

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        cfg = _cfg(v.bot, interaction.guild_id)
        if msg.content.strip().lower() == "remover":
            cfg["mod_role_id"] = None
        elif msg.role_mentions:
            cfg["mod_role_id"] = msg.role_mentions[0].id
        else:
            content = msg.content.strip().strip("<@&>")
            if content.isdigit():
                cfg["mod_role_id"] = int(content)

        _save(v.bot)
        embed, nv = await build_panel(
            interaction.guild, v.bot,
            v.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        await panel_message.edit(embed=embed, view=nv)


class _ConfigLogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Logs", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = discord.Embed(
            title="Configurar Canal de Logs",
            description=(
                "Mencione o **canal** onde os logs de mute serão enviados.\n\n"
                "Para remover o canal configurado, escreva:\n"
                "`remover`\n\n"
                "Você tem **30 segundos** para responder."
            ),
            color=0xFFFFFF,
        )
        if interaction.guild.icon:
            instrucoes.set_footer(text=interaction.guild.name, icon_url=interaction.guild.icon.url)

        await interaction.response.send_message(embed=instrucoes, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await v.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            return

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        cfg = _cfg(v.bot, interaction.guild_id)
        if msg.content.strip().lower() == "remover":
            cfg["log_channel_id"] = None
        elif msg.channel_mentions:
            cfg["log_channel_id"] = msg.channel_mentions[0].id
        else:
            content = msg.content.strip().strip("<#>")
            if content.isdigit():
                cfg["log_channel_id"] = int(content)

        _save(v.bot)
        embed, nv = await build_panel(
            interaction.guild, v.bot,
            v.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        await panel_message.edit(embed=embed, view=nv)

# ---------------------------------------------------------------------------
# Botões do painel — row 1
# ---------------------------------------------------------------------------

class _ImmuneRolesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Cargos Imunes", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = discord.Embed(
            title="Cargos Imunes ao Mute",
            description=(
                "Mencione um ou mais **cargos** que serão imunes ao comando mute.\n\n"
                "Para remover um cargo, escreva:\n"
                "`remover @cargo`\n\n"
                "**Exemplo para adicionar:**\n"
                "`@Admin @VIP`\n\n"
                "Você tem **30 segundos** para responder."
            ),
            color=0xFFFFFF,
        )
        if interaction.guild.icon:
            instrucoes.set_footer(text=interaction.guild.name, icon_url=interaction.guild.icon.url)

        await interaction.response.send_message(embed=instrucoes, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await v.bot.wait_for("message", timeout=30.0, check=check)
        except asyncio.TimeoutError:
            return

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        cfg = _cfg(v.bot, interaction.guild_id)
        immune: list[int] = cfg.setdefault("immune_roles", [])
        parts = msg.content.strip().split()

        if parts and parts[0].lower() == "remover":
            to_remove = [r.id for r in msg.role_mentions]
            cfg["immune_roles"] = [rid for rid in immune if rid not in to_remove]
        else:
            for role in msg.role_mentions:
                if role.id not in immune:
                    immune.append(role.id)

        _save(v.bot)
        embed, nv = await build_panel(
            interaction.guild, v.bot,
            v.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        await panel_message.edit(embed=embed, view=nv)


class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configurações", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(v.bot, interaction.guild_id)
        for key, value in DEFAULTS.items():
            cfg[key] = copy.deepcopy(value)
        _save(v.bot)
        embed, nv = await build_panel(
            interaction.guild, v.bot,
            v.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        await interaction.message.edit(embed=embed, view=nv)

# ---------------------------------------------------------------------------
# Listener + Comandos Cog (slash e prefixo)
# ---------------------------------------------------------------------------

class DesmutekAutomaticoListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    # ── /mute (slash) ───────────────────────────────────────────────────

    @app_commands.command(name="mute", description="Muta um membro por um determinado tempo.")
    @app_commands.describe(
        membro="Membro que será mutado",
        tempo="Duração do mute (ex: 10m, 2h, 1d, 30s)",
        motivo="Motivo do mute (opcional)",
    )
    async def mute_slash(
        self,
        interaction: discord.Interaction,
        membro: discord.Member,
        tempo: str,
        motivo: str = "Sem motivo informado",
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        cfg = _cfg(self.bot, interaction.guild_id)

        if not cfg.get("enabled", False):
            await interaction.followup.send("O módulo de mute está desativado.", ephemeral=True)
            return

        if not _has_mod_perm(self.bot, interaction.user, interaction.guild_id, cfg):
            await interaction.followup.send("Você não tem permissão para usar este comando.", ephemeral=True)
            return

        immune_roles: list[int] = cfg.get("immune_roles", [])
        if any(r.id in immune_roles for r in membro.roles):
            await interaction.followup.send(f"{membro.mention} possui um cargo imune ao mute.", ephemeral=True)
            return

        duration = _parse_duration(tempo)
        if duration is None or duration <= 0:
            await interaction.followup.send(
                "Duração inválida. Use formatos como `30s`, `10m`, `2h`, `1d`.", ephemeral=True
            )
            return

        mute_role_id = cfg.get("mute_role_id")
        mute_role = interaction.guild.get_role(mute_role_id) if mute_role_id else None

        # ── Modo 1: cargo de mute ────────────────────────────────────────
        if mute_role:
            if mute_role in membro.roles:
                await interaction.followup.send(f"{membro.mention} já está mutado.", ephemeral=True)
                return

            try:
                await membro.add_roles(mute_role, reason=f"Mute por {interaction.user} | {motivo}")
            except discord.HTTPException as e:
                await interaction.followup.send(f"Não foi possível mutar o membro: {e}", ephemeral=True)
                return

            dur_str = _format_duration(duration)
            await interaction.followup.send(
                f"{membro.mention} foi mutado por **{dur_str}**. Motivo: {motivo}", ephemeral=False
            )

            await send_mute_log(
                interaction.guild, self.bot,
                muted_member=membro,
                moderator=interaction.user,
                duration_seconds=duration,
                reason=motivo,
                mute_role=mute_role,
            )

            mute_role_ref = mute_role

            async def auto_unmute_role() -> None:
                await asyncio.sleep(duration)
                try:
                    member_now = interaction.guild.get_member(membro.id)
                    if member_now and mute_role_ref in member_now.roles:
                        await member_now.remove_roles(mute_role_ref, reason="Tempo de mute expirado (Auto)")
                except Exception:
                    pass

            asyncio.create_task(auto_unmute_role())

        # ── Modo 2: timeout nativo ───────────────────────────────────────
        else:
            max_timeout = 28 * 24 * 3600
            if duration > max_timeout:
                await interaction.followup.send(
                    "O timeout nativo do Discord tem limite máximo de **28 dias**.", ephemeral=True
                )
                return

            if membro.is_timed_out():
                await interaction.followup.send(f"{membro.mention} já está em timeout.", ephemeral=True)
                return

            until = discord.utils.utcnow() + datetime.timedelta(seconds=duration)
            try:
                await membro.timeout(until, reason=f"Mute por {interaction.user} | {motivo}")
            except discord.HTTPException as e:
                await interaction.followup.send(f"Não foi possível aplicar o timeout: {e}", ephemeral=True)
                return

            dur_str = _format_duration(duration)
            await interaction.followup.send(
                f"{membro.mention} foi mutado por **{dur_str}**. Motivo: {motivo}", ephemeral=False
            )

            await send_mute_log(
                interaction.guild, self.bot,
                muted_member=membro,
                moderator=interaction.user,
                duration_seconds=duration,
                reason=motivo,
                mute_role=None,
            )

    # ── /unmute (slash) ─────────────────────────────────────────────────

    @app_commands.command(name="unmute", description="Remove o mute de um membro.")
    @app_commands.describe(
        membro="Membro que terá o mute removido",
        motivo="Motivo do desmute (opcional)",
    )
    async def unmute_slash(
        self,
        interaction: discord.Interaction,
        membro: discord.Member,
        motivo: str = "Desmute manual",
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        cfg = _cfg(self.bot, interaction.guild_id)

        if not cfg.get("enabled", False):
            await interaction.followup.send("O módulo de mute está desativado.", ephemeral=True)
            return

        if not _has_mod_perm(self.bot, interaction.user, interaction.guild_id, cfg):
            await interaction.followup.send("Você não tem permissão para usar este comando.", ephemeral=True)
            return

        mute_role_id = cfg.get("mute_role_id")
        mute_role = interaction.guild.get_role(mute_role_id) if mute_role_id else None

        if not _is_muted(membro, mute_role):
            await interaction.followup.send(f"{membro.mention} não está mutado.", ephemeral=True)
            return

        try:
            await _remove_mute(membro, f"Desmute por {interaction.user} | {motivo}", mute_role)
        except discord.HTTPException as e:
            await interaction.followup.send(f"Não foi possível desmutar o membro: {e}", ephemeral=True)
            return

        await interaction.followup.send(
            f"Mute de {membro.mention} removido. Motivo: {motivo}", ephemeral=False
        )

    # ── !mute (prefixo) ─────────────────────────────────────────────────

    @commands.command(
        name="mute",
        aliases=("silenciar",),
        help="Muta um membro por um tempo determinado. Uso: !mute @membro <tempo> [motivo]",
    )
    @commands.guild_only()
    async def mute_prefix(
        self,
        ctx: commands.Context,
        membro: discord.Member,
        tempo: str,
        *,
        motivo: str = "Sem motivo informado",
    ) -> None:
        cfg = _cfg(self.bot, ctx.guild.id)

        if not cfg.get("enabled", False):
            await ctx.send("O módulo de mute está desativado.")
            return

        if not _has_mod_perm(self.bot, ctx.author, ctx.guild.id, cfg):
            await ctx.send("Você não tem permissão para usar este comando.")
            return

        immune_roles: list[int] = cfg.get("immune_roles", [])
        if any(r.id in immune_roles for r in membro.roles):
            await ctx.send(f"{membro.mention} possui um cargo imune ao mute.")
            return

        duration = _parse_duration(tempo)
        if duration is None or duration <= 0:
            await ctx.send("Duração inválida. Use formatos como `30s`, `10m`, `2h`, `1d`.")
            return

        mute_role_id = cfg.get("mute_role_id")
        mute_role = ctx.guild.get_role(mute_role_id) if mute_role_id else None

        # ── Modo 1: cargo de mute ────────────────────────────────────────
        if mute_role:
            if mute_role in membro.roles:
                await ctx.send(f"{membro.mention} já está mutado.")
                return

            try:
                await membro.add_roles(mute_role, reason=f"Mute por {ctx.author} | {motivo}")
            except discord.HTTPException as e:
                await ctx.send(f"Não foi possível mutar o membro: {e}")
                return

            dur_str = _format_duration(duration)
            await ctx.send(f"{membro.mention} foi mutado por **{dur_str}**. Motivo: {motivo}")

            await send_mute_log(
                ctx.guild, self.bot,
                muted_member=membro,
                moderator=ctx.author,
                duration_seconds=duration,
                reason=motivo,
                mute_role=mute_role,
            )

            mute_role_ref = mute_role

            async def auto_unmute_role() -> None:
                await asyncio.sleep(duration)
                try:
                    member_now = ctx.guild.get_member(membro.id)
                    if member_now and mute_role_ref in member_now.roles:
                        await member_now.remove_roles(mute_role_ref, reason="Tempo de mute expirado (Auto)")
                except Exception:
                    pass

            asyncio.create_task(auto_unmute_role())

        # ── Modo 2: timeout nativo ───────────────────────────────────────
        else:
            max_timeout = 28 * 24 * 3600
            if duration > max_timeout:
                await ctx.send("O timeout nativo do Discord tem limite máximo de **28 dias**.")
                return

            if membro.is_timed_out():
                await ctx.send(f"{membro.mention} já está em timeout.")
                return

            until = discord.utils.utcnow() + datetime.timedelta(seconds=duration)
            try:
                await membro.timeout(until, reason=f"Mute por {ctx.author} | {motivo}")
            except discord.HTTPException as e:
                await ctx.send(f"Não foi possível aplicar o timeout: {e}")
                return

            dur_str = _format_duration(duration)
            await ctx.send(f"{membro.mention} foi mutado por **{dur_str}**. Motivo: {motivo}")

            await send_mute_log(
                ctx.guild, self.bot,
                muted_member=membro,
                moderator=ctx.author,
                duration_seconds=duration,
                reason=motivo,
                mute_role=None,
            )

    @mute_prefix.error
    async def mute_prefix_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, commands.MemberNotFound):
            await ctx.send("Membro não encontrado. Mencione o membro ou use o ID/nome corretamente.")
        elif isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(
                "Uso correto: `!mute @membro <tempo> [motivo]`\n"
                "Exemplos de tempo: `2m`, `3h`, `2d`, `30s`."
            )
        else:
            raise error

    # ── !unmute (prefixo) ───────────────────────────────────────────────

    @commands.command(
        name="unmute",
        aliases=("desmutar", "dessilenciar"),
        help="Remove o mute de um membro. Uso: !unmute @membro [motivo]",
    )
    @commands.guild_only()
    async def unmute_prefix(
        self,
        ctx: commands.Context,
        membro: discord.Member,
        *,
        motivo: str = "Desmute manual",
    ) -> None:
        cfg = _cfg(self.bot, ctx.guild.id)

        if not cfg.get("enabled", False):
            await ctx.send("O módulo de mute está desativado.")
            return

        if not _has_mod_perm(self.bot, ctx.author, ctx.guild.id, cfg):
            await ctx.send("Você não tem permissão para usar este comando.")
            return

        mute_role_id = cfg.get("mute_role_id")
        mute_role = ctx.guild.get_role(mute_role_id) if mute_role_id else None

        if not _is_muted(membro, mute_role):
            await ctx.send(f"{membro.mention} não está mutado.")
            return

        try:
            await _remove_mute(membro, f"Desmute por {ctx.author} | {motivo}", mute_role)
        except discord.HTTPException as e:
            await ctx.send(f"Não foi possível desmutar o membro: {e}")
            return

        await ctx.send(f"Mute de {membro.mention} removido. Motivo: {motivo}")

    @unmute_prefix.error
    async def unmute_prefix_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, commands.MemberNotFound):
            await ctx.send("Membro não encontrado. Mencione o membro ou use o ID/nome corretamente.")
        elif isinstance(error, commands.MissingRequiredArgument):
            await ctx.send("Uso correto: `!unmute @membro [motivo]`")
        else:
            raise error

    # ── Listener: cargo de mute adicionado externamente ──────────────────

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        cfg = _cfg(self.bot, after.guild.id)
        if not cfg.get("enabled", False):
            return

        mute_role_id = cfg.get("mute_role_id")
        if not mute_role_id:
            return

        role = after.guild.get_role(mute_role_id)
        if not role:
            return

        if role in after.roles and role not in before.roles:
            duration = 600  # 10 minutos padrão para mutes externos

            await send_mute_log(
                after.guild, self.bot,
                muted_member=after,
                moderator=None,
                duration_seconds=duration,
                reason="Mute aplicado externamente (duração padrão: 10min)",
                mute_role=role,
            )

            async def auto_unmute() -> None:
                await asyncio.sleep(duration)
                try:
                    member_now = after.guild.get_member(after.id)
                    if member_now and role in member_now.roles:
                        await member_now.remove_roles(role, reason="Tempo de mute expirado (Auto)")
                except Exception:
                    pass

            asyncio.create_task(auto_unmute())

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(DesmutekAutomaticoListener(bot))