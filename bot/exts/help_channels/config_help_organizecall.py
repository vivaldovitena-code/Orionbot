from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import discord
from discord.ext import commands
from bot.utils.panels import SectionConfigView, build_section_panel

# ---------------------------------------------------------------------------
# Registo no menu
# ---------------------------------------------------------------------------
MENU_INFO = {
    "name": "Organizar Call",
    "description": "Organiza e move utilizadores de voz de forma dinamica.",
}
SECTION     = "config_help_organizecall"
TITLE       = "Organizar Call"
DESCRIPTION = "Organiza e move utilizadores de voz de forma dinamica."
DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "log_channel_id": None,
    "ignored_roles": [],
    "ignored_users": [],
    "ignored_channels": [],
}

WHITE           = 0xFFFFFF
TIMEOUT_SECONDS = 60

# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = list(value) if isinstance(value, list) else value
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _is_ignored(member: discord.Member, cfg: dict[str, Any]) -> bool:
    if member.id in cfg.get("ignored_users", []):
        return True
    member_role_ids = {r.id for r in member.roles}
    if member_role_ids & set(cfg.get("ignored_roles", [])):
        return True
    return False


def _channel_is_ignored(channel_id: int, cfg: dict[str, Any]) -> bool:
    return channel_id in cfg.get("ignored_channels", [])


async def _send_log(
    bot: Any,
    guild: discord.Guild,
    cfg: dict[str, Any],
    executor: discord.Member,
    action: str,
    details: str,
    affected: list[discord.Member],
    origin: discord.VoiceChannel | None = None,
    destination: discord.VoiceChannel | None = None,
    filters: str | None = None,
) -> None:
    log_channel_id = cfg.get("log_channel_id")
    if not log_channel_id:
        return
    channel = guild.get_channel(log_channel_id)
    if not channel or not isinstance(channel, discord.TextChannel):
        return

    now = discord.utils.utcnow()
    embed = discord.Embed(
        title=f"Registo  —  {action}",
        color=discord.Color.blurple(),
        timestamp=now,
    )
    embed.add_field(name="Responsavel", value=f"{executor.mention} (`{executor}`)", inline=True)
    embed.add_field(name="Data / Hora", value=now.strftime("%d/%m/%Y %H:%M:%S"), inline=True)
    embed.add_field(name="Acao", value=action, inline=False)
    if origin:
        embed.add_field(name="Canal de Origem", value=origin.mention, inline=True)
    if destination:
        embed.add_field(name="Canal de Destino", value=destination.mention, inline=True)
    if affected:
        members_str = (
            "\n".join(f"- {m.mention}" for m in affected)
            if len(affected) <= 10
            else f"{len(affected)} membros afetados"
        )
        embed.add_field(name="Utilizadores Afetados", value=members_str, inline=False)
    if filters:
        embed.add_field(name="Filtros Aplicados", value=filters, inline=False)
    if details:
        embed.add_field(name="Detalhes", value=details, inline=False)
    embed.set_footer(text=f"Organizar Call  |  {guild.name}")
    await channel.send(embed=embed)


# ---------------------------------------------------------------------------
# Sistema wait_for
# ---------------------------------------------------------------------------

async def _ask_and_wait(
    bot: Any,
    interaction: discord.Interaction,
    prompt: str,
) -> discord.Message | None:
    await interaction.followup.send(prompt, ephemeral=True)

    def check(m: discord.Message) -> bool:
        return (
            m.author.id == interaction.user.id
            and m.channel.id == interaction.channel.id
        )

    try:
        msg: discord.Message = await bot.wait_for(
            "message", check=check, timeout=TIMEOUT_SECONDS
        )
        return msg
    except asyncio.TimeoutError:
        await interaction.followup.send(
            "Tempo esgotado. A operacao foi cancelada.", ephemeral=True
        )
        return None


def _parse_voice_channels(msg: discord.Message) -> list[discord.VoiceChannel]:
    return [ch for ch in msg.channel_mentions if isinstance(ch, discord.VoiceChannel)]


def _parse_text_channels(msg: discord.Message) -> list[discord.TextChannel]:
    return [ch for ch in msg.channel_mentions if isinstance(ch, discord.TextChannel)]


def _parse_roles(msg: discord.Message) -> list[discord.Role]:
    return list(msg.role_mentions)


def _parse_members(msg: discord.Message) -> list[discord.Member]:
    return list(msg.mentions)


# ---------------------------------------------------------------------------
# Embeds
# ---------------------------------------------------------------------------

def _build_main_embed(guild: discord.Guild, cfg: dict[str, Any], bot: Any = None) -> discord.Embed:
    enabled     = cfg.get("enabled", False)
    color       = discord.Color.green() if enabled else discord.Color.red()
    status_text = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"

    log_ch_id  = cfg.get("log_channel_id")
    log_ch     = guild.get_channel(log_ch_id) if log_ch_id else None
    log_value  = log_ch.mention if log_ch else "Nao definido"

    ignored_roles    = cfg.get("ignored_roles", [])
    ignored_users    = cfg.get("ignored_users", [])
    ignored_channels = cfg.get("ignored_channels", [])

    roles_value    = ", ".join(f"<@&{r}>" for r in ignored_roles)    or "Nenhum"
    users_value    = ", ".join(f"<@{u}>"  for u in ignored_users)    or "Nenhum"
    channels_value = ", ".join(f"<#{c}>"  for c in ignored_channels) or "Nenhum"

    embed_description = (
        f"**Estado:** {status_text}\n"
        f"**Canal de Logs:** {log_value}\n"
        f"**Cargos Ignorados:** {roles_value}\n"
        f"**Utilizadores Ignorados:** {users_value}\n"
        f"**Canais Ignorados:** {channels_value}"
    )

    embed = discord.Embed(
        title="Organizar Call",
        description=embed_description,
        color=color,
    )

    # Icone do bot no canto superior direito (thumbnail)
    if bot and bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "Este sistema facilita a moderacao em massa nos canais de voz,\n"
            "permitindo mover ou desconectar grupos inteiros de uma so vez.\n"
            "Os filtros de ignorados protegem a equipa e os canais de AFK\n"
            "de serem afetados acidentalmente por estas acoes em massa."
        ),
        inline=False,
    )

    # Footer com mini icon do servidor, nome do servidor e data
    now         = discord.utils.utcnow()
    footer_text = f"{guild.name}  |  {now.strftime('%d/%m/%Y %H:%M')}"
    icon_url    = guild.icon.url if guild.icon else None
    embed.set_footer(text=footer_text, icon_url=icon_url)

    return embed


def _build_mover_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        title="Mover  —  Organizar Call",
        description=(
            "Selecione uma das opcoes abaixo para mover utilizadores entre canais de voz.\n\n"
            "**Mover por Cargo** — Move todos os membros com um cargo especifico que estejam em voz.\n"
            "**Reunir Todos** — Move todos os membros de um canal para outro.\n"
            "**Limpar Canal** — Desconecta todos os membros de um canal de voz.\n"
            "**Por Status** — Move baseando-se no estado do utilizador."
        ),
        color=WHITE,
    )
    icon_url = guild.icon.url if guild.icon else None
    embed.set_footer(text=f"Organizar Call  |  {guild.name}", icon_url=icon_url)
    return embed


def _build_filtros_embed(guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    ignored_roles    = cfg.get("ignored_roles", [])
    ignored_users    = cfg.get("ignored_users", [])
    ignored_channels = cfg.get("ignored_channels", [])

    roles_value    = ", ".join(f"<@&{r}>" for r in ignored_roles)    or "Nenhum"
    users_value    = ", ".join(f"<@{u}>"  for u in ignored_users)    or "Nenhum"
    channels_value = ", ".join(f"<#{c}>"  for c in ignored_channels) or "Nenhum"

    embed = discord.Embed(
        title="Filtros  —  Organizar Call",
        description=(
            "Gerencie a lista de exclusao do modulo.\n"
            "Cargos, utilizadores e canais adicionados aqui serao ignorados em todas as operacoes."
        ),
        color=WHITE,
    )
    embed.add_field(name="Cargos Ignorados",       value=roles_value,    inline=False)
    embed.add_field(name="Utilizadores Ignorados", value=users_value,    inline=False)
    embed.add_field(name="Canais Ignorados",       value=channels_value, inline=False)
    icon_url = guild.icon.url if guild.icon else None
    embed.set_footer(text=f"Organizar Call  |  {guild.name}", icon_url=icon_url)
    return embed


def _build_setlogs_embed(guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    log_ch_id = cfg.get("log_channel_id")
    log_ch    = guild.get_channel(log_ch_id) if log_ch_id else None
    log_value = log_ch.mention if log_ch else "Nao definido"

    embed = discord.Embed(
        title="Canal de Logs  —  Organizar Call",
        description=(
            "Defina o canal onde todos os registos de auditoria serao enviados.\n\n"
            "Clique em **Definir Canal** e mencione o canal de texto no chat quando solicitado."
        ),
        color=WHITE,
    )
    embed.add_field(name="Canal Atual", value=log_value, inline=False)
    icon_url = guild.icon.url if guild.icon else None
    embed.set_footer(text=f"Organizar Call  |  {guild.name}", icon_url=icon_url)
    return embed


def _build_status_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        title="Por Status  —  Organizar Call",
        description=(
            "Escolha o estado dos utilizadores a mover.\n\n"
            "**Mutado** — Utilizadores com microfone desligado (self-mute ou server-mute).\n"
            "**Desmutado** — Utilizadores com microfone ativo.\n"
            "**Com Camera** — Utilizadores com camera ligada.\n"
            "**Sem Camera** — Utilizadores com camera desligada."
        ),
        color=WHITE,
    )
    icon_url = guild.icon.url if guild.icon else None
    embed.set_footer(text=f"Organizar Call  |  {guild.name}", icon_url=icon_url)
    return embed


# ---------------------------------------------------------------------------
# View principal
# ---------------------------------------------------------------------------

class MainView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int) -> None:
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Apenas quem abriu este painel pode interagir.", ephemeral=True
            )
            return False
        return True

    # Renomeado de _refresh para _atualizar_painel para evitar conflito
    # com o metodo interno discord.ui.View._refresh(components)
    async def _atualizar_painel(self, interaction: discord.Interaction) -> None:
        cfg   = _cfg(self.bot, interaction.guild.id)
        embed = _build_main_embed(interaction.guild, cfg, self.bot)
        await interaction.message.edit(embed=embed, view=self)

    # Row 0 — estado
    @discord.ui.button(label="Ativar",    style=discord.ButtonStyle.success, row=0)
    async def btn_ativar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["enabled"] = True
        _save(self.bot)
        await interaction.response.defer()
        await self._atualizar_painel(interaction)

    @discord.ui.button(label="Desativar", style=discord.ButtonStyle.danger, row=0)
    async def btn_desativar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["enabled"] = False
        _save(self.bot)
        await interaction.response.defer()
        await self._atualizar_painel(interaction)

    # Row 1 — funcionalidades
    @discord.ui.button(label="Mover",                 style=discord.ButtonStyle.primary,   row=1)
    async def btn_mover(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(
            embed=_build_mover_embed(interaction.guild),
            view=MoverView(self.bot, self.owner_id),
        )

    @discord.ui.button(label="Filtros",               style=discord.ButtonStyle.secondary, row=1)
    async def btn_filtros(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        await interaction.response.edit_message(
            embed=_build_filtros_embed(interaction.guild, cfg),
            view=FiltrosView(self.bot, self.owner_id),
        )

    @discord.ui.button(label="Definir Canal de Logs", style=discord.ButtonStyle.secondary, row=1)
    async def btn_setlogs(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        await interaction.response.edit_message(
            embed=_build_setlogs_embed(interaction.guild, cfg),
            view=SetLogsView(self.bot, self.owner_id),
        )


# ---------------------------------------------------------------------------
# View: Set Logs
# ---------------------------------------------------------------------------

class SetLogsView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int) -> None:
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Apenas quem abriu este painel pode interagir.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Definir Canal", style=discord.ButtonStyle.primary, row=0)
    async def btn_definir(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)

        msg = await _ask_and_wait(
            self.bot, interaction,
            f"{interaction.user.mention} Mencione o canal de texto para os logs (ex: #logs).",
        )
        if msg is None:
            return

        channels = _parse_text_channels(msg)
        if not channels:
            await interaction.followup.send("Nenhum canal de texto valido mencionado.", ephemeral=True)
            return

        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["log_channel_id"] = channels[0].id
        _save(self.bot)

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        await interaction.message.edit(
            embed=_build_setlogs_embed(interaction.guild, cfg),
            view=self,
        )
        await interaction.followup.send(
            f"Canal de logs definido para {channels[0].mention}.", ephemeral=True
        )

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=0)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        await interaction.response.edit_message(
            embed=_build_main_embed(interaction.guild, cfg, self.bot),
            view=MainView(self.bot, self.owner_id),
        )


# ---------------------------------------------------------------------------
# View: Mover
# ---------------------------------------------------------------------------

class MoverView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int) -> None:
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Apenas quem abriu este painel pode interagir.", ephemeral=True
            )
            return False
        return True

    # Row 0
    @discord.ui.button(label="Mover por Cargo", style=discord.ButtonStyle.primary, row=0)
    async def btn_mover_cargo(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)

        msg_cargo = await _ask_and_wait(
            self.bot, interaction,
            f"{interaction.user.mention} Mencione o cargo cujos membros deseja mover (ex: @Staff).",
        )
        if msg_cargo is None:
            return
        roles = _parse_roles(msg_cargo)
        if not roles:
            await interaction.followup.send("Nenhum cargo valido mencionado.", ephemeral=True)
            return
        role = roles[0]
        try:
            await msg_cargo.delete()
        except discord.HTTPException:
            pass

        msg_dest = await _ask_and_wait(
            self.bot, interaction,
            f"{interaction.user.mention} Mencione o canal de voz de **destino** (ex: #general).",
        )
        if msg_dest is None:
            return
        vchannels = _parse_voice_channels(msg_dest)
        if not vchannels:
            await interaction.followup.send("Nenhum canal de voz valido mencionado.", ephemeral=True)
            return
        destino = vchannels[0]
        try:
            await msg_dest.delete()
        except discord.HTTPException:
            pass

        if _channel_is_ignored(destino.id, cfg):
            await interaction.followup.send(f"O canal {destino.mention} esta na lista de exclusao.", ephemeral=True)
            return

        moved: list[discord.Member] = []
        for member in interaction.guild.members:
            if role not in member.roles:
                continue
            if not member.voice or not member.voice.channel:
                continue
            if _is_ignored(member, cfg):
                continue
            if _channel_is_ignored(member.voice.channel.id, cfg):
                continue
            await member.move_to(destino)
            moved.append(member)

        result = (
            f"{len(moved)} utilizador(es) com o cargo {role.mention} movidos para {destino.mention}."
            if moved else "Nenhum utilizador encontrado para mover."
        )
        await interaction.followup.send(result, ephemeral=True)

        if moved:
            await _send_log(
                self.bot, interaction.guild, cfg,
                executor=interaction.user,
                action="Mover por Cargo",
                details=f"Cargo: {role.name}",
                affected=moved,
                destination=destino,
                filters=f"Cargo: {role.name}",
            )

    @discord.ui.button(label="Reunir Todos", style=discord.ButtonStyle.primary, row=0)
    async def btn_reunir(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)

        msg_origem = await _ask_and_wait(
            self.bot, interaction,
            f"{interaction.user.mention} Mencione o canal de voz de **origem** (ex: #sala-1).",
        )
        if msg_origem is None:
            return
        vch_origem = _parse_voice_channels(msg_origem)
        if not vch_origem:
            await interaction.followup.send("Nenhum canal de voz valido mencionado.", ephemeral=True)
            return
        origem = vch_origem[0]
        try:
            await msg_origem.delete()
        except discord.HTTPException:
            pass

        msg_dest = await _ask_and_wait(
            self.bot, interaction,
            f"{interaction.user.mention} Mencione o canal de voz de **destino** (ex: #sala-2).",
        )
        if msg_dest is None:
            return
        vch_dest = _parse_voice_channels(msg_dest)
        if not vch_dest:
            await interaction.followup.send("Nenhum canal de voz valido mencionado.", ephemeral=True)
            return
        destino = vch_dest[0]
        try:
            await msg_dest.delete()
        except discord.HTTPException:
            pass

        if _channel_is_ignored(origem.id, cfg) or _channel_is_ignored(destino.id, cfg):
            await interaction.followup.send("Um dos canais esta na lista de exclusao.", ephemeral=True)
            return

        moved: list[discord.Member] = []
        for member in list(origem.members):
            if _is_ignored(member, cfg):
                continue
            await member.move_to(destino)
            moved.append(member)

        result = (
            f"{len(moved)} utilizador(es) movidos de {origem.mention} para {destino.mention}."
            if moved else "Nenhum utilizador para mover."
        )
        await interaction.followup.send(result, ephemeral=True)

        if moved:
            await _send_log(
                self.bot, interaction.guild, cfg,
                executor=interaction.user,
                action="Reunir Todos",
                details=f"De {origem.name} para {destino.name}.",
                affected=moved,
                origin=origem,
                destination=destino,
            )

    # Row 1
    @discord.ui.button(label="Limpar Canal", style=discord.ButtonStyle.danger, row=1)
    async def btn_limpar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)

        msg_canal = await _ask_and_wait(
            self.bot, interaction,
            f"{interaction.user.mention} Mencione o canal de voz que deseja esvaziar (ex: #sala-1).",
        )
        if msg_canal is None:
            return
        vchannels = _parse_voice_channels(msg_canal)
        if not vchannels:
            await interaction.followup.send("Nenhum canal de voz valido mencionado.", ephemeral=True)
            return
        canal = vchannels[0]
        try:
            await msg_canal.delete()
        except discord.HTTPException:
            pass

        if _channel_is_ignored(canal.id, cfg):
            await interaction.followup.send(f"O canal {canal.mention} esta na lista de exclusao.", ephemeral=True)
            return

        kicked: list[discord.Member] = []
        for member in list(canal.members):
            if _is_ignored(member, cfg):
                continue
            await member.move_to(None)
            kicked.append(member)

        result = (
            f"{len(kicked)} utilizador(es) desconectados de {canal.mention}."
            if kicked else "Nenhum utilizador no canal."
        )
        await interaction.followup.send(result, ephemeral=True)

        if kicked:
            await _send_log(
                self.bot, interaction.guild, cfg,
                executor=interaction.user,
                action="Limpar Canal",
                details=f"Canal {canal.name} esvaziado.",
                affected=kicked,
                origin=canal,
            )

    @discord.ui.button(label="Por Status", style=discord.ButtonStyle.secondary, row=1)
    async def btn_por_status(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(
            embed=_build_status_embed(interaction.guild),
            view=PorStatusView(self.bot, self.owner_id),
        )

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=2)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        await interaction.response.edit_message(
            embed=_build_main_embed(interaction.guild, cfg, self.bot),
            view=MainView(self.bot, self.owner_id),
        )


# ---------------------------------------------------------------------------
# View: Por Status
# ---------------------------------------------------------------------------

class PorStatusView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int) -> None:
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Apenas quem abriu este painel pode interagir.", ephemeral=True
            )
            return False
        return True

    async def _executar_status(
        self,
        interaction: discord.Interaction,
        estado: str,
        label: str,
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        cfg = _cfg(self.bot, interaction.guild.id)

        msg_origem = await _ask_and_wait(
            self.bot, interaction,
            f"{interaction.user.mention} Mencione o canal de voz de **origem** (ex: #sala-1).",
        )
        if msg_origem is None:
            return
        vch_origem = _parse_voice_channels(msg_origem)
        if not vch_origem:
            await interaction.followup.send("Nenhum canal de voz valido mencionado.", ephemeral=True)
            return
        canal = vch_origem[0]
        try:
            await msg_origem.delete()
        except discord.HTTPException:
            pass

        msg_dest = await _ask_and_wait(
            self.bot, interaction,
            f"{interaction.user.mention} Mencione o canal de voz de **destino** (ex: #sala-2).",
        )
        if msg_dest is None:
            return
        vch_dest = _parse_voice_channels(msg_dest)
        if not vch_dest:
            await interaction.followup.send("Nenhum canal de voz valido mencionado.", ephemeral=True)
            return
        destino = vch_dest[0]
        try:
            await msg_dest.delete()
        except discord.HTTPException:
            pass

        def _matches(m: discord.Member) -> bool:
            v = m.voice
            if estado == "muted":
                return v.self_mute or v.mute
            if estado == "unmuted":
                return not v.self_mute and not v.mute
            if estado == "camera":
                return v.self_video
            if estado == "no_camera":
                return not v.self_video
            return False

        moved: list[discord.Member] = []
        for member in list(canal.members):
            if _is_ignored(member, cfg):
                continue
            if member.voice and _matches(member):
                await member.move_to(destino)
                moved.append(member)

        result = (
            f"{len(moved)} utilizador(es) com estado '{label}' movidos para {destino.mention}."
            if moved else f"Nenhum utilizador com o estado '{label}' encontrado."
        )
        await interaction.followup.send(result, ephemeral=True)

        if moved:
            await _send_log(
                self.bot, interaction.guild, cfg,
                executor=interaction.user,
                action="Mover por Status",
                details=f"Estado: {label}",
                affected=moved,
                origin=canal,
                destination=destino,
                filters=f"Estado: {label}",
            )

    @discord.ui.button(label="Mutado",     style=discord.ButtonStyle.primary,   row=0)
    async def btn_mutado(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._executar_status(interaction, "muted", "Mutado")

    @discord.ui.button(label="Desmutado",  style=discord.ButtonStyle.primary,   row=0)
    async def btn_desmutado(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._executar_status(interaction, "unmuted", "Desmutado")

    @discord.ui.button(label="Com Camera", style=discord.ButtonStyle.secondary, row=1)
    async def btn_camera(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._executar_status(interaction, "camera", "Com Camera")

    @discord.ui.button(label="Sem Camera", style=discord.ButtonStyle.secondary, row=1)
    async def btn_sem_camera(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._executar_status(interaction, "no_camera", "Sem Camera")

    @discord.ui.button(label="Voltar",     style=discord.ButtonStyle.secondary, row=2)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(
            embed=_build_mover_embed(interaction.guild),
            view=MoverView(self.bot, self.owner_id),
        )


# ---------------------------------------------------------------------------
# View: Filtros
# ---------------------------------------------------------------------------

class FiltrosView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int) -> None:
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Apenas quem abriu este painel pode interagir.", ephemeral=True
            )
            return False
        return True

    # Renomeado de _refresh para _atualizar_painel para evitar conflito
    async def _atualizar_painel(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        await interaction.message.edit(
            embed=_build_filtros_embed(interaction.guild, cfg),
            view=self,
        )

    # Row 0
    @discord.ui.button(label="Ignorar Cargo",      style=discord.ButtonStyle.secondary, row=0)
    async def btn_ignorar_cargo(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)

        msg = await _ask_and_wait(
            self.bot, interaction,
            f"{interaction.user.mention} Mencione o cargo a adicionar a lista de exclusao (ex: @Staff).",
        )
        if msg is None:
            return
        roles = _parse_roles(msg)
        if not roles:
            await interaction.followup.send("Nenhum cargo valido mencionado.", ephemeral=True)
            return

        cfg = _cfg(self.bot, interaction.guild.id)
        added = []
        for role in roles:
            if role.id not in cfg["ignored_roles"]:
                cfg["ignored_roles"].append(role.id)
                added.append(role.mention)
        _save(self.bot)

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        await self._atualizar_painel(interaction)
        if added:
            await interaction.followup.send(
                f"Cargo(s) adicionado(s) a exclusao: {', '.join(added)}.", ephemeral=True
            )

    @discord.ui.button(label="Ignorar Utilizador", style=discord.ButtonStyle.secondary, row=0)
    async def btn_ignorar_user(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)

        msg = await _ask_and_wait(
            self.bot, interaction,
            f"{interaction.user.mention} Mencione o(s) utilizador(es) a adicionar a lista de exclusao (ex: @User).",
        )
        if msg is None:
            return
        members = _parse_members(msg)
        if not members:
            await interaction.followup.send("Nenhum utilizador valido mencionado.", ephemeral=True)
            return

        cfg = _cfg(self.bot, interaction.guild.id)
        added = []
        for member in members:
            if member.id not in cfg["ignored_users"]:
                cfg["ignored_users"].append(member.id)
                added.append(member.mention)
        _save(self.bot)

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        await self._atualizar_painel(interaction)
        if added:
            await interaction.followup.send(
                f"Utilizador(es) adicionado(s) a exclusao: {', '.join(added)}.", ephemeral=True
            )

    @discord.ui.button(label="Ignorar Canal",      style=discord.ButtonStyle.secondary, row=0)
    async def btn_ignorar_canal(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)

        msg = await _ask_and_wait(
            self.bot, interaction,
            f"{interaction.user.mention} Mencione o(s) canal(is) de voz a adicionar a lista de exclusao (ex: #sala-vip).",
        )
        if msg is None:
            return
        channels = _parse_voice_channels(msg)
        if not channels:
            await interaction.followup.send("Nenhum canal de voz valido mencionado.", ephemeral=True)
            return

        cfg = _cfg(self.bot, interaction.guild.id)
        added = []
        for ch in channels:
            if ch.id not in cfg["ignored_channels"]:
                cfg["ignored_channels"].append(ch.id)
                added.append(ch.mention)
        _save(self.bot)

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        await self._atualizar_painel(interaction)
        if added:
            await interaction.followup.send(
                f"Canal(is) adicionado(s) a exclusao: {', '.join(added)}.", ephemeral=True
            )

    # Row 1
    @discord.ui.button(label="Limpar Filtros", style=discord.ButtonStyle.danger,    row=1)
    async def btn_limpar_filtros(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["ignored_roles"]    = []
        cfg["ignored_users"]    = []
        cfg["ignored_channels"] = []
        _save(self.bot)
        await interaction.response.defer()
        await self._atualizar_painel(interaction)

    @discord.ui.button(label="Voltar",         style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)
        await interaction.response.edit_message(
            embed=_build_main_embed(interaction.guild, cfg, self.bot),
            view=MainView(self.bot, self.owner_id),
        )


# ---------------------------------------------------------------------------
# Panel builder
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
):
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, cfg, bot)
    view  = MainView(bot, owner_id)
    return embed, view


# ---------------------------------------------------------------------------
# Config view
# ---------------------------------------------------------------------------

class ConfigView(SectionConfigView):
    def __init__(self, bot: Any, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=SECTION,
            title=TITLE,
            description=DESCRIPTION,
            defaults=DEFAULTS,
        )


# ---------------------------------------------------------------------------
# Slash command  /mover
# ---------------------------------------------------------------------------

class OrganizarCallCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @discord.app_commands.command(
        name="mover",
        description="Move um utilizador para um canal de voz.",
    )
    @discord.app_commands.describe(
        utilizador="Utilizador a mover",
        canal="Canal de voz de destino",
    )
    @discord.app_commands.default_permissions(move_members=True)
    async def cmd_mover(
        self,
        interaction: discord.Interaction,
        utilizador: discord.Member,
        canal: discord.VoiceChannel,
    ) -> None:
        cfg = _cfg(self.bot, interaction.guild.id)

        if not cfg.get("enabled"):
            await interaction.response.send_message(
                "O modulo Organizar Call esta desativado.", ephemeral=True
            )
            return
        if _is_ignored(utilizador, cfg):
            await interaction.response.send_message(
                f"{utilizador.mention} esta na lista de exclusao e nao pode ser movido.", ephemeral=True
            )
            return
        if _channel_is_ignored(canal.id, cfg):
            await interaction.response.send_message(
                f"O canal {canal.mention} esta na lista de exclusao.", ephemeral=True
            )
            return
        if not utilizador.voice:
            await interaction.response.send_message(
                f"{utilizador.mention} nao esta em nenhum canal de voz.", ephemeral=True
            )
            return

        origin = utilizador.voice.channel
        await utilizador.move_to(canal)
        await interaction.response.send_message(
            f"{utilizador.mention} movido para {canal.mention}.", ephemeral=True
        )
        await _send_log(
            self.bot, interaction.guild, cfg,
            executor=interaction.user,
            action="Mover Utilizador",
            details=f"Movido de {origin.mention if origin else 'desconhecido'} para {canal.mention}.",
            affected=[utilizador],
            origin=origin,
            destination=canal,
        )


# ---------------------------------------------------------------------------
# Listener Cog
# ---------------------------------------------------------------------------

class OrganizarCallListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(OrganizarCallListener(bot))
    await bot.add_cog(OrganizarCallCog(bot))