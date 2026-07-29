"""
config_prisao.py - Sistema de Prisao (OrionBot)

Comandos:
  !prender <@membro> [tempo] [motivo]   - prende um membro (cria o cargo "Preso" se necessario)
  !rmprisao <@membro> [motivo]          - solta um membro preso

Quando "!prender" e usado pela primeira vez no servidor, o bot cria um cargo
"Preso" e aplica overwrites de permissao em TODOS os canais de texto e voz
existentes, impedindo quem tiver o cargo de enviar mensagens ou entrar em
calls. Novos canais criados depois tambem recebem a restricao automaticamente.

Se um tempo for informado (ex: 30m, 2h, 1d), a soltura acontece automatica-
mente ao final do periodo, mesmo apos um restart do bot (o tempo restante e
recalculado a partir do horario salvo na configuracao).
"""
from __future__ import annotations

import asyncio
import copy
import time
from typing import Any, Optional

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Sistema de Prisao",
    "description": "Prende membros bloqueando mensagens e calls em todo o servidor.",
}

SECTION = "config_prisao"
TITLE = "Sistema de Prisao"
DESCRIPTION = (
    "Prende membros criando/usando um cargo 'Preso' que bloqueia o envio de "
    "mensagens e a entrada em calls em todo o servidor."
)

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "log_channel_id": None,
    "cargo_preso_id": None,
    "allowed_roles": [],   # list[int] - podem usar !prender / !rmprisao
    "allowed_users": [],   # list[int] - idem, por usuario especifico
    "presos": {},          # {"user_id": end_timestamp | None}  None = sem prazo definido
}

_COR_PAINEL = 0xFFFFFF
_COR_PRENDER = 0xED4245
_COR_SOLTAR = 0x57F287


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


def _tem_permissao(member: discord.Member, cfg: dict[str, Any]) -> bool:
    if member.guild_permissions.administrator:
        return True
    if member.id in cfg.get("allowed_users", []):
        return True
    permitidos = cfg.get("allowed_roles", [])
    return any(r.id in permitidos for r in member.roles)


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


def _fmt_cargos(guild: discord.Guild, cargos: list[int]) -> str:
    if not cargos:
        return "Nenhum (apenas administradores podem usar)."
    mentions = []
    for rid in cargos:
        r = guild.get_role(rid)
        mentions.append(r.mention if r else f"Cargo removido (`{rid}`)")
    return ", ".join(mentions)


def _fmt_usuarios(usuarios: list[int]) -> str:
    if not usuarios:
        return "Nenhum."
    return ", ".join(f"<@{uid}>" for uid in usuarios)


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
# Cargo "Preso" — criacao e aplicacao de restricoes
# ---------------------------------------------------------------------------

async def _aplicar_restricao_em_canal(channel: discord.abc.GuildChannel, role: discord.Role) -> None:
    try:
        if isinstance(channel, (discord.TextChannel, discord.ForumChannel)):
            overwrite = channel.overwrites_for(role)
            overwrite.send_messages = False
            overwrite.add_reactions = False
            overwrite.create_public_threads = False
            overwrite.create_private_threads = False
            overwrite.send_messages_in_threads = False
            await channel.set_permissions(role, overwrite=overwrite, reason="Configuracao do cargo Preso")
        elif isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            overwrite = channel.overwrites_for(role)
            overwrite.connect = False
            overwrite.speak = False
            await channel.set_permissions(role, overwrite=overwrite, reason="Configuracao do cargo Preso")
    except discord.HTTPException:
        pass


async def _aplicar_restricoes_em_todos_canais(
    guild: discord.Guild,
    role: discord.Role,
    status_msg: discord.Message | None = None,
) -> None:
    canais = [
        c for c in guild.channels
        if isinstance(c, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel, discord.ForumChannel))
    ]
    total = len(canais)
    for i, canal in enumerate(canais):
        await _aplicar_restricao_em_canal(canal, role)
        await asyncio.sleep(0.35)
        if status_msg and (i % 10 == 0 or i == total - 1):
            try:
                await status_msg.edit(content=f"Configurando cargo Preso... {i + 1}/{total} canais.")
            except discord.HTTPException:
                pass


async def _garantir_cargo_preso(
    bot: Any,
    guild: discord.Guild,
    status_msg: discord.Message | None = None,
) -> discord.Role:
    cfg = _cfg(bot, guild.id)
    role_id = cfg.get("cargo_preso_id")
    role = guild.get_role(role_id) if role_id else None
    if role is not None:
        return role

    role = await guild.create_role(
        name="Preso",
        color=discord.Color.dark_gray(),
        reason="Cargo de prisao criado automaticamente pelo sistema de prisao",
    )
    cfg["cargo_preso_id"] = role.id
    _save(bot)

    await _aplicar_restricoes_em_todos_canais(guild, role, status_msg)
    return role


# ---------------------------------------------------------------------------
# Log de prisao/soltura
# ---------------------------------------------------------------------------

async def _enviar_log_prisao(
    bot: Any,
    guild: discord.Guild,
    cfg: dict[str, Any],
    alvo: discord.abc.User,
    moderador: discord.abc.User | None,
    motivo: str,
    duration_seconds: int | None,
    *,
    acao: str,
) -> None:
    log_channel_id = cfg.get("log_channel_id")
    if not log_channel_id:
        return
    channel = guild.get_channel(log_channel_id)
    if not isinstance(channel, discord.TextChannel):
        return

    cor = _COR_PRENDER if acao == "prender" else _COR_SOLTAR
    titulo = "Membro Preso" if acao == "prender" else "Membro Solto"

    embed = discord.Embed(color=cor)
    embed.set_author(name=titulo)
    embed.title = guild.name

    embed.add_field(
        name="Usuario",
        value=f"{alvo.mention} (`{alvo}`)\nID: `{alvo.id}`",
        inline=False,
    )
    aplicado_por = f"{moderador.mention} (`{moderador}`)\nID: `{moderador.id}`" if moderador else "Sistema Automatico"
    embed.add_field(name="Aplicado Por", value=aplicado_por, inline=False)
    embed.add_field(name="Motivo", value=motivo or "Sem motivo informado", inline=False)

    if acao == "prender" and duration_seconds is not None:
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

    try:
        await channel.send(embed=embed)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# Soltura automatica agendada
# ---------------------------------------------------------------------------

async def _agendar_soltura(bot: Any, guild_id: int, user_id: int, delay_seconds: int) -> None:
    await asyncio.sleep(delay_seconds)

    guild = bot.get_guild(guild_id)
    if guild is None:
        return

    cfg = _cfg(bot, guild_id)
    presos = cfg.get("presos", {})
    if str(user_id) not in presos:
        # Ja foi solto manualmente antes do tempo expirar.
        return

    role_id = cfg.get("cargo_preso_id")
    role = guild.get_role(role_id) if role_id else None
    membro = guild.get_member(user_id)

    if membro and role and role in membro.roles:
        try:
            await membro.remove_roles(role, reason="Tempo de prisao expirado (Auto)")
        except discord.HTTPException:
            pass

    presos.pop(str(user_id), None)
    _save(bot)

    if membro:
        await _enviar_log_prisao(
            bot, guild, cfg, membro, None, "Tempo de prisao expirado", None, acao="soltar"
        )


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
    status = "🟢 **Ativado**" if cfg.get("enabled", True) else "🔴 **Desativado**"
    embed.add_field(name="Status", value=status, inline=False)

    role_id = cfg.get("cargo_preso_id")
    role = guild.get_role(role_id) if role_id else None
    cargo_txt = role.mention if role else "Ainda nao criado (sera criado no primeiro uso de !prender)."
    embed.add_field(name="Cargo Preso", value=cargo_txt, inline=False)

    embed.add_field(name="Canal de Logs", value=_fmt_canal(guild, cfg.get("log_channel_id")), inline=False)
    embed.add_field(
        name="Cargos Permitidos",
        value=_fmt_cargos(guild, cfg.get("allowed_roles", [])),
        inline=False,
    )
    embed.add_field(
        name="Usuarios Permitidos",
        value=_fmt_usuarios(cfg.get("allowed_users", [])),
        inline=False,
    )

    n_presos = len(cfg.get("presos", {}))
    embed.add_field(name="Membros Presos Atualmente", value=str(n_presos), inline=False)

    embed.add_field(
        name="Observacoes",
        value=(
            "**Comandos disponiveis:**\n"
            "`!prender @membro [tempo] [motivo]` - prende um membro (ex: `!prender @fulano 2h briga`)\n"
            "`!rmprisao @membro [motivo]` - solta um membro preso\n\n"
            "Se nenhum tempo for informado, a prisao fica sem prazo definido "
            "ate ser removida manualmente com `!rmprisao`.\n\n"
            "Administradores sempre tem permissao para usar estes comandos, "
            "independente da lista de cargos/usuarios permitidos."
        ),
        inline=False,
    )

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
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

        self.add_item(_ToggleButton(cfg.get("enabled", True)))
        self.add_item(_ConfigLogsButton())
        self.add_item(_CargosPermitidosButton())
        self.add_item(_UsuariosPermitidosButton())
        self.add_item(_ReaplicarButton())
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
        cfg["enabled"] = not cfg.get("enabled", True)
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
            "Mencione o **canal** onde os logs de prisao serao enviados.\n\n"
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
        super().__init__(label="Cargos Permitidos", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = _info_embed(
            "Mencione um ou mais **cargos** que poderao usar `!prender` e `!rmprisao`.\n\n"
            "Para remover um cargo da lista, escreva:\n`remover @cargo`\n\n"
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
        permitidos: list[int] = cfg.setdefault("allowed_roles", [])
        parts = msg.content.strip().split()

        if parts and parts[0].lower() == "remover":
            to_remove = [r.id for r in msg.role_mentions]
            cfg["allowed_roles"] = [rid for rid in permitidos if rid not in to_remove]
        else:
            for role in msg.role_mentions:
                if role.id not in permitidos:
                    permitidos.append(role.id)

        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await panel_message.edit(embed=embed, view=nv)


class _UsuariosPermitidosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Usuarios Permitidos", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        panel_message = interaction.message
        instrucoes = _info_embed(
            "Mencione um ou mais **usuarios** que poderao usar `!prender` e `!rmprisao`.\n\n"
            "Para remover um usuario da lista, escreva:\n`remover @usuario`\n\n"
            "**Exemplo para adicionar:**\n`@fulano @ciclano`\n\n"
            "Voce tem **30 segundos** para responder.",
            title="Usuarios Permitidos",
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
        permitidos: list[int] = cfg.setdefault("allowed_users", [])
        parts = msg.content.strip().split()

        if parts and parts[0].lower() == "remover":
            to_remove = [u.id for u in msg.mentions]
            cfg["allowed_users"] = [uid for uid in permitidos if uid not in to_remove]
        else:
            for user in msg.mentions:
                if user.id not in permitidos:
                    permitidos.append(user.id)

        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await panel_message.edit(embed=embed, view=nv)


class _ReaplicarButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Reaplicar Restricoes", style=discord.ButtonStyle.primary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        await interaction.response.send_message(
            embed=_info_embed(
                "Reaplicando as restricoes do cargo Preso em todos os canais... "
                "isso pode demorar em servidores grandes."
            ),
            ephemeral=True,
        )
        status_msg = await interaction.original_response()

        role = await _garantir_cargo_preso(v.bot, interaction.guild, status_msg)
        await _aplicar_restricoes_em_todos_canais(interaction.guild, role, status_msg)

        try:
            await status_msg.edit(content=f"Restricoes do cargo {role.mention} reaplicadas com sucesso em todos os canais.")
        except discord.HTTPException:
            pass

        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        try:
            await interaction.message.edit(embed=embed, view=nv)
        except discord.HTTPException:
            pass


class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._perm_check(interaction):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(v.bot, interaction.guild_id)
        presos = cfg.get("presos", {})  # preserva a lista de presos atuais
        cargo_id = cfg.get("cargo_preso_id")  # preserva o cargo ja criado
        for key, value in DEFAULTS.items():
            cfg[key] = copy.deepcopy(value)
        cfg["presos"] = presos
        cfg["cargo_preso_id"] = cargo_id
        _save(v.bot)
        embed, nv = await build_panel(interaction.guild, v.bot, v.bot.get_guild_config(interaction.guild_id), owner_id=v.owner_id)
        await interaction.message.edit(embed=embed, view=nv)


# ---------------------------------------------------------------------------
# Cog — comandos + listener de novos canais
# ---------------------------------------------------------------------------

class PrisaoCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    def _checar_permissao(self, ctx: commands.Context) -> bool:
        cfg = _cfg(self.bot, ctx.guild.id)
        if not cfg.get("enabled", True):
            return False
        return _tem_permissao(ctx.author, cfg)

    async def _bloqueado(self, ctx: commands.Context) -> None:
        cfg = _cfg(self.bot, ctx.guild.id)
        if not cfg.get("enabled", True):
            await ctx.send(f"{ctx.author.mention}, o sistema de prisao esta desativado no momento.")
        else:
            await ctx.send(f"{ctx.author.mention}, voce nao tem permissao para usar este comando.")

    # ── Aplica a restricao automaticamente em canais novos ────────────────

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        cfg = _cfg(self.bot, channel.guild.id)
        role_id = cfg.get("cargo_preso_id")
        if not role_id:
            return
        role = channel.guild.get_role(role_id)
        if not role:
            return
        await _aplicar_restricao_em_canal(channel, role)

    # ── !prender ───────────────────────────────────────────────────────────

    @commands.command(name="prender")
    async def prender_cmd(
        self,
        ctx: commands.Context,
        membro: discord.Member,
        tempo: Optional[str] = None,
        *,
        motivo: str = "Sem motivo informado",
    ) -> None:
        if ctx.guild is None:
            return
        if not self._checar_permissao(ctx):
            await self._bloqueado(ctx)
            return

        if membro.id == ctx.author.id:
            await ctx.send("Voce nao pode prender a si mesmo.")
            return
        if membro.bot:
            await ctx.send("Nao e possivel prender bots.")
            return
        if membro.top_role >= ctx.author.top_role and ctx.author.id != ctx.guild.owner_id:
            await ctx.send("Voce nao pode prender um membro com cargo igual ou superior ao seu.")
            return

        duracao: int | None = None
        if tempo:
            duracao = _parse_duration(tempo)
            if duracao is None:
                # O "tempo" informado nao e uma duracao valida - provavelmente
                # o usuario nao informou tempo e isso ja faz parte do motivo.
                motivo = f"{tempo} {motivo}".strip()
                tempo = None

        cfg = _cfg(self.bot, ctx.guild.id)

        status = None
        if cfg.get("cargo_preso_id") is None:
            status = await ctx.send("Criando o cargo Preso e configurando as restricoes pela primeira vez...")

        role = await _garantir_cargo_preso(self.bot, ctx.guild, status)

        if role in membro.roles:
            await ctx.send(f"{membro.mention} ja esta preso.")
            if status:
                try:
                    await status.delete()
                except discord.HTTPException:
                    pass
            return

        try:
            await membro.add_roles(role, reason=f"Prisao por {ctx.author} | Motivo: {motivo}")
        except discord.Forbidden:
            await ctx.send("Sem permissao para atribuir o cargo Preso (verifique a hierarquia do bot).")
            return
        except discord.HTTPException as exc:
            await ctx.send(f"Nao foi possivel prender o membro: {exc}")
            return

        # Se o membro estiver numa call, desconecta - a overwrite ja impede
        # que ele entre em qualquer outra.
        if membro.voice and membro.voice.channel:
            try:
                await membro.move_to(None, reason="Prisao aplicada")
            except discord.HTTPException:
                pass

        presos = cfg.setdefault("presos", {})
        if duracao:
            presos[str(membro.id)] = int(time.time()) + duracao
            _save(self.bot)
            asyncio.create_task(_agendar_soltura(self.bot, ctx.guild.id, membro.id, duracao))
            dur_txt = _format_duration(duracao)
        else:
            presos[str(membro.id)] = None
            _save(self.bot)
            dur_txt = "sem prazo definido"

        if status:
            try:
                await status.delete()
            except discord.HTTPException:
                pass

        await ctx.send(f"{membro.mention} foi preso. Duracao: **{dur_txt}**. Motivo: {motivo}")
        await _enviar_log_prisao(self.bot, ctx.guild, cfg, membro, ctx.author, motivo, duracao, acao="prender")

    # ── !rmprisao ──────────────────────────────────────────────────────────

    @commands.command(name="rmprisao")
    async def rmprisao_cmd(
        self,
        ctx: commands.Context,
        membro: discord.Member,
        *,
        motivo: str = "Solto manualmente",
    ) -> None:
        if ctx.guild is None:
            return
        if not self._checar_permissao(ctx):
            await self._bloqueado(ctx)
            return

        cfg = _cfg(self.bot, ctx.guild.id)
        role_id = cfg.get("cargo_preso_id")
        role = ctx.guild.get_role(role_id) if role_id else None

        if role is None or role not in membro.roles:
            await ctx.send(f"{membro.mention} nao esta preso.")
            return

        try:
            await membro.remove_roles(role, reason=f"Prisao removida por {ctx.author} | {motivo}")
        except discord.Forbidden:
            await ctx.send("Sem permissao para remover o cargo Preso.")
            return
        except discord.HTTPException as exc:
            await ctx.send(f"Nao foi possivel soltar o membro: {exc}")
            return

        cfg.get("presos", {}).pop(str(membro.id), None)
        _save(self.bot)

        await ctx.send(f"{membro.mention} foi solto. Motivo: {motivo}")
        await _enviar_log_prisao(self.bot, ctx.guild, cfg, membro, ctx.author, motivo, None, acao="soltar")

    # ── Comando de painel (fallback) ─────────────────────────────────────

    @commands.hybrid_command(name="prisaopanel", description="Abre o painel do sistema de prisao.")
    async def cmd_panel(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        embed, view = await build_panel(ctx.guild, self.bot, ctx.bot.get_guild_config(ctx.guild.id), owner_id=ctx.author.id)
        await ctx.send(embed=embed, view=view, ephemeral=True)


async def setup(bot: Any) -> None:
    await bot.add_cog(PrisaoCog(bot))

    # Reagenda as solturas automaticas pendentes apos um restart do bot,
    # preservando o tempo restante correto.
    now = int(time.time())
    for guild in bot.guilds:
        cfg = _cfg(bot, guild.id)
        for user_id_str, end_ts in list(cfg.get("presos", {}).items()):
            if end_ts is None:
                continue  # prisao sem prazo definido - nao agenda nada
            remaining = end_ts - now
            if remaining <= 0:
                asyncio.create_task(_agendar_soltura(bot, guild.id, int(user_id_str), 0))
            else:
                asyncio.create_task(_agendar_soltura(bot, guild.id, int(user_id_str), remaining))
