"""
config_ban.py - Sistema de Ban (OrionBot)

Painel de configuracao + comandos /ban e /bantempo (tambem disponiveis via
prefixo !ban e !bantempo). Cargos permitidos definem quem pode usar os
comandos, alem de administradores, que sempre tem permissao.
"""
from __future__ import annotations

import asyncio
import copy
import time
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.bot_permissions import action_has_custom_grants, can_use_action

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Sistema de Ban",
    "description": "Comandos /ban e /bantempo com log detalhado e cargos permitidos.",
}

SECTION = "config_ban"
TITLE = "Sistema de Ban"
DESCRIPTION = (
    "Configure o canal de logs e os cargos permitidos a usar os comandos "
    "de banimento. Administradores sempre tem permissao, independente da lista."
)

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "log_channel_id": None,
    "cargos_permitidos": [],   # list[int] - podem usar /ban e /bantempo
    "temp_bans": {},           # {"user_id": end_timestamp} - bans temporarios pendentes
}

_COR_LOG = 0xED4245
_COR_PAINEL = 0xFFFFFF

# ---------------------------------------------------------------------------
# Helpers de config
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


def _has_ban_perm(bot: Any, guild_id: int, member: discord.Member, cfg: dict[str, Any]) -> bool:
    """Admins sempre tem permissao. Outros precisam de um cargo permitido."""
    if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
        return True
    if action_has_custom_grants(bot, guild_id, "banimentos"):
        return can_use_action(
            bot,
            guild_id,
            member,
            "banimentos",
            default_permissions=("ban_members",),
        )
    permitidos = cfg.get("cargos_permitidos", [])
    return any(r.id in permitidos for r in member.roles)


def _fmt_cargos(guild: discord.Guild, cargos: list[int]) -> str:
    if not cargos:
        return "Nenhum (apenas administradores podem usar)."
    mentions = []
    for rid in cargos:
        r = guild.get_role(rid)
        mentions.append(r.mention if r else f"Cargo removido (`{rid}`)")
    return ", ".join(mentions)


def _fmt_canal(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id:
        return "Nao configurado."
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else "Canal removido."


def _info_embed(text: str, *, title: str | None = None, color: int = _COR_PAINEL) -> discord.Embed:
    embed = discord.Embed(description=text, color=color)
    if title:
        embed.title = title
    return embed

# ---------------------------------------------------------------------------
# Embed de log — estrutura conforme solicitado
# ---------------------------------------------------------------------------

def _build_ban_log_embed(
    guild: discord.Guild,
    alvo: discord.abc.User,
    moderador: discord.abc.User | None,
    motivo: str,
    evidencia: str | None,
    duration_seconds: int | None,
) -> discord.Embed:
    embed = discord.Embed(color=_COR_LOG)
    embed.set_author(name="Banimento Aplicado")
    embed.title = guild.name

    # Quem foi banido — identificador unico da conta (mencao + tag + ID)
    embed.add_field(
        name="Usuario Banido",
        value=f"{alvo.mention} (`{alvo}`)\nID: `{alvo.id}`",
        inline=False,
    )

    # Quem aplicou — ID do moderador ou "Sistema Automatico"
    if moderador:
        aplicado_por = f"{moderador.mention} (`{moderador}`)\nID: `{moderador.id}`"
    else:
        aplicado_por = "Sistema Automatico"
    embed.add_field(name="Aplicado Por", value=aplicado_por, inline=False)

    # Motivo e prova (evidencia minima)
    prova_txt = evidencia if evidencia else "Nenhuma prova fornecida."
    embed.add_field(
        name="Motivo e Prova",
        value=f"**Motivo:** {motivo}\n**Prova:** {prova_txt}",
        inline=False,
    )

    # Contagem regressiva — apenas se for banimento temporario (bantempo)
    if duration_seconds is not None:
        end_ts = int(time.time()) + duration_seconds
        embed.add_field(name="Duracao", value=f"<t:{end_ts}:R>", inline=False)

    avatar = getattr(alvo, "display_avatar", None)
    if avatar:
        embed.set_thumbnail(url=avatar.url)

    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)
    embed.timestamp = discord.utils.utcnow()

    return embed


async def _enviar_log(
    bot: Any,
    guild: discord.Guild,
    cfg: dict[str, Any],
    *,
    alvo: discord.abc.User,
    moderador: discord.abc.User | None,
    motivo: str,
    evidencia: str | None,
    duration_seconds: int | None,
    unban_id: int | None = None,
) -> None:
    log_channel_id = cfg.get("log_channel_id")
    if not log_channel_id:
        return
    channel = guild.get_channel(log_channel_id)
    if not isinstance(channel, discord.TextChannel):
        return

    embed = _build_ban_log_embed(guild, alvo, moderador, motivo, evidencia, duration_seconds)
    view = _BanLogView(bot, guild.id, alvo.id) if duration_seconds is not None else None

    try:
        await channel.send(embed=embed, view=view)
    except discord.HTTPException:
        pass


class _BanLogView(discord.ui.View):
    """Botao de desbanir cedo, anexado apenas aos logs de bantempo."""

    def __init__(self, bot: Any, guild_id: int, user_id: int) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.guild_id = guild_id
        self.user_id = user_id

    @discord.ui.button(label="Desbanir Agora", style=discord.ButtonStyle.success, emoji="🔓")
    async def desbanir(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, self.guild_id)
        if not _has_ban_perm(self.bot, self.guild_id, interaction.user, cfg):  # type: ignore[arg-type]
            await interaction.response.send_message(
                embed=_info_embed("Voce nao tem permissao para desbanir."), ephemeral=True
            )
            return

        guild = interaction.guild
        try:
            await guild.unban(discord.Object(id=self.user_id), reason=f"Desbanido antecipadamente por {interaction.user}")
        except discord.NotFound:
            await interaction.response.send_message(
                embed=_info_embed("Este usuario ja nao esta banido."), ephemeral=True
            )
            return
        except discord.HTTPException as exc:
            await interaction.response.send_message(
                embed=_info_embed(f"Nao foi possivel desbanir: {exc}"), ephemeral=True
            )
            return

        cfg.get("temp_bans", {}).pop(str(self.user_id), None)
        _save(self.bot)

        for item in self.children:
            item.disabled = True

        embed = interaction.message.embeds[0]
        embed.color = 0x57F287
        for i, field in enumerate(embed.fields):
            if field.name == "Duracao":
                embed.set_field_at(i, name="Duracao", value="Desbanido manualmente.", inline=False)
                break
        await interaction.response.edit_message(embed=embed, view=self)

# ---------------------------------------------------------------------------
# Logica compartilhada de banimento (usada por slash e por prefixo)
# ---------------------------------------------------------------------------

async def _executar_ban(
    bot: Any,
    guild: discord.Guild,
    ator: discord.Member,
    alvo: discord.Member,
    motivo: str,
    evidencia: str | None,
    duration_seconds: int | None,
) -> str:
    """Aplica o ban, agenda desbanimento se temporario, envia log.
    Retorna uma mensagem de resultado (texto) para responder ao autor."""
    cfg = _cfg(bot, guild.id)

    if not cfg.get("enabled", False):
        return "O sistema de banimentos esta desativado. Ative-o no painel de configuracoes."

    if not _has_ban_perm(bot, guild.id, ator, cfg):
        return "Voce nao tem permissao para usar este comando."

    if alvo.id == ator.id:
        return "Voce nao pode banir a si mesmo."

    if alvo.bot:
        return "Nao e possivel banir bots por este comando."

    if alvo.top_role >= ator.top_role and ator.id != guild.owner_id:
        return "Voce nao pode banir um membro com cargo igual ou superior ao seu."

    try:
        await guild.ban(alvo, reason=f"{motivo} | Aplicado por {ator}", delete_message_seconds=0)
    except discord.Forbidden:
        return "Sem permissao para banir este membro (verifique a hierarquia de cargos do bot)."
    except discord.HTTPException as exc:
        return f"Nao foi possivel banir o membro: {exc}"

    if duration_seconds is not None:
        end_ts = int(time.time()) + duration_seconds
        cfg.setdefault("temp_bans", {})[str(alvo.id)] = end_ts
        _save(bot)
        asyncio.create_task(_agendar_unban(bot, guild.id, alvo.id, duration_seconds))

    await _enviar_log(
        bot, guild, cfg,
        alvo=alvo, moderador=ator, motivo=motivo, evidencia=evidencia,
        duration_seconds=duration_seconds,
    )

    if duration_seconds is not None:
        return f"{alvo.mention} foi banido temporariamente. Motivo: {motivo}"
    return f"{alvo.mention} foi banido permanentemente. Motivo: {motivo}"


async def _agendar_unban(bot: Any, guild_id: int, user_id: int, delay_seconds: int) -> None:
    await asyncio.sleep(delay_seconds)
    guild = bot.get_guild(guild_id)
    if guild is None:
        return
    cfg = _cfg(bot, guild_id)
    if str(user_id) not in cfg.get("temp_bans", {}):
        # Ja foi desbanido manualmente antes do tempo expirar.
        return
    try:
        await guild.unban(discord.Object(id=user_id), reason="Tempo de banimento temporario expirado (Auto)")
    except (discord.NotFound, discord.HTTPException):
        pass
    cfg.get("temp_bans", {}).pop(str(user_id), None)
    _save(bot)

# ---------------------------------------------------------------------------
# Painel — build_panel (alias de compatibilidade com o OrionBot)
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)

    embed = discord.Embed(title=TITLE, color=_COR_PAINEL)

    status = "🟢 **Ativado**" if cfg.get("enabled", False) else "🔴 **Desativado**"
    embed.add_field(name="Status", value=status, inline=False)
    embed.add_field(name="Canal de Logs", value=_fmt_canal(guild, cfg.get("log_channel_id")), inline=False)
    embed.add_field(
        name="Cargos Permitidos",
        value=_fmt_cargos(guild, cfg.get("cargos_permitidos", [])),
        inline=False,
    )
    embed.add_field(
        name="Observacoes",
        value=(
            "Os cargos permitidos podem usar `/ban` e `/bantempo` (ou `!ban` / `!bantempo`).\n"
            "Administradores sempre tem permissao, independente da lista.\n"
            "`/bantempo` aplica um banimento temporario com desbanimento automatico."
        ),
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    if guild.icon:
        embed.set_footer(text=f"{guild.name}  |  ID: {guild.id}", icon_url=guild.icon.url)
    else:
        embed.set_footer(text=f"{guild.name}  |  ID: {guild.id}")

    view = ConfigView(bot, owner_id or 0, guild_id=guild.id)
    return embed, view


class ConfigView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, *, guild_id: int | None = None) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild_id = guild_id

        cfg = _cfg(bot, guild_id) if guild_id else copy.deepcopy(DEFAULTS)

        self.add_item(_ToggleButton(cfg.get("enabled", False)))
        self.add_item(_ConfigLogsButton())
        self.add_item(_CargosPermitidosButton())
        self.add_item(_ResetButton())

    def _perm_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id


class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(v.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await interaction.message.edit(embed=embed, view=nv)


class _ConfigLogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = _info_embed(
            "Mencione o **canal** onde os logs de banimento serao enviados.\n\n"
            "Para remover o canal configurado, escreva:\n`remover`\n\n"
            "Voce tem **30 segundos** para responder.",
            title="Configurar Canal de Logs",
        )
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
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await panel_message.edit(embed=embed, view=nv)


class _CargosPermitidosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Cargos Permitidos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = _info_embed(
            "Mencione um ou mais **cargos** que poderao usar `/ban` e `/bantempo`.\n\n"
            "Para remover um cargo, escreva:\n`remover @cargo`\n\n"
            "**Exemplo para adicionar:**\n`@Moderador @Admin`\n\n"
            "Voce tem **30 segundos** para responder.",
            title="Cargos Permitidos",
        )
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
        permitidos: list[int] = cfg.setdefault("cargos_permitidos", [])
        parts = msg.content.strip().split()

        if parts and parts[0].lower() == "remover":
            to_remove = [r.id for r in msg.role_mentions]
            cfg["cargos_permitidos"] = [rid for rid in permitidos if rid not in to_remove]
        else:
            for role in msg.role_mentions:
                if role.id not in permitidos:
                    permitidos.append(role.id)

        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await panel_message.edit(embed=embed, view=nv)


class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(v.bot, interaction.guild_id)
        temp_bans = cfg.get("temp_bans", {})  # preserva bans temporarios pendentes
        for key, value in DEFAULTS.items():
            cfg[key] = copy.deepcopy(value)
        cfg["temp_bans"] = temp_bans
        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await interaction.message.edit(embed=embed, view=nv)

# ---------------------------------------------------------------------------
# Cog — comandos slash + prefixo
# ---------------------------------------------------------------------------

class SistemaBanCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    # ── /ban (slash) ───────────────────────────────────────────────

    @app_commands.command(name="ban", description="Bane um membro permanentemente do servidor.")
    @app_commands.describe(
        membro="Membro a ser banido",
        motivo="Motivo do banimento",
        evidencia="Prova do motivo (link, descricao, etc.) - opcional",
    )
    async def ban_slash(
        self,
        interaction: discord.Interaction,
        membro: discord.Member,
        motivo: str = "Sem motivo informado",
        evidencia: Optional[str] = None,
    ) -> None:
        await interaction.response.defer(ephemeral=False)
        resultado = await _executar_ban(
            self.bot, interaction.guild, interaction.user, membro, motivo, evidencia, None
        )
        await interaction.followup.send(embed=_info_embed(resultado))

    # ── !ban (prefixo) ─────────────────────────────────────────────

    @commands.command(name="ban")
    async def ban_prefix(
        self,
        ctx: commands.Context,
        membro: discord.Member,
        *,
        motivo: str = "Sem motivo informado",
    ) -> None:
        evidencia = ctx.message.attachments[0].url if ctx.message.attachments else None
        resultado = await _executar_ban(self.bot, ctx.guild, ctx.author, membro, motivo, evidencia, None)
        await ctx.send(embed=_info_embed(resultado))

    # ── /bantempo (slash) ────────────────────────────────────────────

    @app_commands.command(name="bantempo", description="Bane um membro temporariamente (desbanimento automatico).")
    @app_commands.describe(
        membro="Membro a ser banido",
        tempo="Duracao do banimento (ex: 10m, 2h, 1d, 30s)",
        motivo="Motivo do banimento",
        evidencia="Prova do motivo (link, descricao, etc.) - opcional",
    )
    async def bantempo_slash(
        self,
        interaction: discord.Interaction,
        membro: discord.Member,
        tempo: str,
        motivo: str = "Sem motivo informado",
        evidencia: Optional[str] = None,
    ) -> None:
        duration = _parse_duration(tempo)
        if duration is None or duration <= 0:
            await interaction.response.send_message(
                embed=_info_embed("Duracao invalida. Use formatos como `30s`, `10m`, `2h`, `1d`."),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=False)
        resultado = await _executar_ban(
            self.bot, interaction.guild, interaction.user, membro, motivo, evidencia, duration
        )
        await interaction.followup.send(embed=_info_embed(resultado))

    # ── !bantempo (prefixo) ───────────────────────────────────────────

    @commands.command(name="bantempo")
    async def bantempo_prefix(
        self,
        ctx: commands.Context,
        membro: discord.Member,
        tempo: str,
        *,
        motivo: str = "Sem motivo informado",
    ) -> None:
        duration = _parse_duration(tempo)
        if duration is None or duration <= 0:
            await ctx.send(embed=_info_embed("Duracao invalida. Use formatos como `30s`, `10m`, `2h`, `1d`."))
            return

        evidencia = ctx.message.attachments[0].url if ctx.message.attachments else None
        resultado = await _executar_ban(self.bot, ctx.guild, ctx.author, membro, motivo, evidencia, duration)
        await ctx.send(embed=_info_embed(resultado))

    # ── /unban (bonus — necessario para reverter bans manualmente) ──

    @app_commands.command(name="unban", description="Remove o banimento de um usuario pelo ID.")
    @app_commands.describe(user_id="ID do usuario a desbanir", motivo="Motivo do desbanimento")
    async def unban_slash(
        self,
        interaction: discord.Interaction,
        user_id: str,
        motivo: str = "Desbanimento manual",
    ) -> None:
        cfg = _cfg(self.bot, interaction.guild_id)
        if not _has_ban_perm(self.bot, interaction.guild_id, interaction.user, cfg):  # type: ignore[arg-type]
            await interaction.response.send_message(
                embed=_info_embed("Voce nao tem permissao para usar este comando."), ephemeral=True
            )
            return

        if not user_id.isdigit():
            await interaction.response.send_message(
                embed=_info_embed("Informe um ID de usuario valido (apenas numeros)."), ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=False)
        try:
            await interaction.guild.unban(
                discord.Object(id=int(user_id)), reason=f"{motivo} | Por {interaction.user}"
            )
        except discord.NotFound:
            await interaction.followup.send(embed=_info_embed("Este usuario nao esta banido."))
            return
        except discord.HTTPException as exc:
            await interaction.followup.send(embed=_info_embed(f"Nao foi possivel desbanir: {exc}"))
            return

        cfg.get("temp_bans", {}).pop(user_id, None)
        _save(self.bot)
        await interaction.followup.send(embed=_info_embed(f"Usuario `{user_id}` foi desbanido. Motivo: {motivo}"))

    # ── Comando de painel (fallback) ────────────────────────────────

    @commands.hybrid_command(name="banpanel", description="Abre o painel de configuracao do sistema de ban.")
    async def cmd_panel(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        embed, view = await build_panel(ctx.guild, self.bot, ctx.bot.get_guild_config(ctx.guild.id), owner_id=ctx.author.id)
        await ctx.send(embed=embed, view=view, ephemeral=True)


def _parse_duration(raw: str) -> int | None:
    """Converte strings como '10m', '2h', '1d', '30s' em segundos."""
    raw = raw.strip().lower()
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    if len(raw) >= 2 and raw[-1] in units and raw[:-1].isdigit():
        return int(raw[:-1]) * units[raw[-1]]
    if raw.isdigit():
        return int(raw)
    return None

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(SistemaBanCog(bot))

    # Reagenda os desbanimentos automaticos de bantempo pendentes apos um
    # restart do bot, preservando o tempo restante correto.
    now = int(time.time())
    for guild in bot.guilds:
        cfg = _cfg(bot, guild.id)
        for user_id_str, end_ts in list(cfg.get("temp_bans", {}).items()):
            remaining = end_ts - now
            if remaining <= 0:
                asyncio.create_task(_agendar_unban(bot, guild.id, int(user_id_str), 0))
            else:
                asyncio.create_task(_agendar_unban(bot, guild.id, int(user_id_str), remaining))
