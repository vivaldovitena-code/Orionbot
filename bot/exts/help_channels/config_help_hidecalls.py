from __future__ import annotations

import copy
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Metadados do modulo
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Esconder Call",
    "description": "Esconde canais de voz vazios e os torna visiveis quando alguem se conectar.",
}

SECTION     = "config_help_esconder_call"
TITLE       = "Esconder Call"
DESCRIPTION = "Esconde canais de voz vazios e os torna visiveis quando alguem se conectar."

DEFAULTS: dict[str, Any] = {
    "enabled":        False,
    "voice_channels": [],   # [channel_id, ...]
    "log_channel":    None, # channel_id | None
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


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id

# ---------------------------------------------------------------------------
# build_panel
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg             = _cfg(bot, guild.id)
    enabled         = cfg.get("enabled", False)
    voice_channels  = cfg.get("voice_channels", [])
    log_channel_id  = cfg.get("log_channel", None)

    embed = discord.Embed(
        title=TITLE,
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    status_text = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"
    calls_text  = ", ".join(f"<#{c}>" for c in voice_channels) if voice_channels else "<a:81101loading:1513668187659567294>"
    logs_text   = f"<#{log_channel_id}>" if log_channel_id else "<a:81101loading:1513668187659567294>"

    embed.add_field(
        name="<:info:1513674628629794889> Informações",
        value=(
            f"Status: {status_text}\n"
            f"Canais de voz: {calls_text}\n"
            f"Canal de Logs: {logs_text}"
        ),
        inline=False,
    )
    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "> Voce pode definir quais canais de voz voce quer esconder no seu "
            "servidor caso nao haja ninguem conectado a eles. Os canais se "
            "tornarao visiveis apenas se alguem se conectar."
        ),
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)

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
        self.bot         = bot
        self.owner_id    = owner_id
        self.module_slug = module_slug
        self.guild_id    = guild_id

        cfg = _cfg(bot, guild_id) if guild_id else copy.deepcopy(DEFAULTS)

        # row 0 — toggle + acoes (Voltar e Inicio injetados pelo menu)
        self.add_item(_ToggleButton(cfg["enabled"]))
        self.add_item(_GerenciarCallsButton())
        self.add_item(_DefinirLogsButton())
        self.add_item(_VerCallsButton())

        # row 1 — acao destrutiva
        self.add_item(_ResetButton())

# ---------------------------------------------------------------------------
# Botoes — row 0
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
            return
        await interaction.response.defer()
        cfg            = _cfg(v.bot, interaction.guild_id)
        cfg["enabled"] = not cfg["enabled"]
        _save(v.bot)
        embed, nv = await build_panel(
            interaction.guild,
            v.bot,
            v.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        await interaction.message.edit(embed=embed, view=nv)


class _GerenciarCallsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Gerenciar Calls", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            return

        panel_message = interaction.message

        select = discord.ui.ChannelSelect(
            placeholder="Selecione canais...",
            min_values=0,
            max_values=25,
            channel_types=[discord.ChannelType.voice],
        )

        async def select_callback(sel_interaction: discord.Interaction) -> None:
            cfg2              = _cfg(v.bot, sel_interaction.guild_id)
            selected_ids      = [ch.id for ch in select.values]
            current: set[int] = set(cfg2.get("voice_channels", []))

            for ch_id in selected_ids:
                if ch_id in current:
                    current.discard(ch_id)
                else:
                    current.add(ch_id)

            cfg2["voice_channels"] = list(current)
            _save(v.bot)

            await sel_interaction.response.edit_message(
                content="Canais de voz atualizados com sucesso.",
                view=None,
            )
            embed, nv = await build_panel(
                sel_interaction.guild,
                v.bot,
                v.bot.get_guild_config(sel_interaction.guild_id),
                owner_id=v.owner_id,
            )
            await panel_message.edit(embed=embed, view=nv)

        select.callback = select_callback
        select_view = discord.ui.View(timeout=60)
        select_view.add_item(select)

        await interaction.response.send_message(
            "Selecione canais que deseja adicionar ou remover.",
            view=select_view,
            ephemeral=True,
        )


class _DefinirLogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Definir Logs", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            return

        panel_message = interaction.message

        select = discord.ui.ChannelSelect(
            placeholder="Selecione o canal de logs...",
            min_values=1,
            max_values=1,
            channel_types=[discord.ChannelType.text],
        )

        async def select_callback(sel_interaction: discord.Interaction) -> None:
            cfg2                = _cfg(v.bot, sel_interaction.guild_id)
            cfg2["log_channel"] = select.values[0].id
            _save(v.bot)

            await sel_interaction.response.edit_message(
                content="Canal de logs definido com sucesso.",
                view=None,
            )
            embed, nv = await build_panel(
                sel_interaction.guild,
                v.bot,
                v.bot.get_guild_config(sel_interaction.guild_id),
                owner_id=v.owner_id,
            )
            await panel_message.edit(embed=embed, view=nv)

        select.callback = select_callback
        select_view = discord.ui.View(timeout=60)
        select_view.add_item(select)

        await interaction.response.send_message(
            "Selecione o canal de texto para registar os logs.",
            view=select_view,
            ephemeral=True,
        )


class _VerCallsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ver Calls", style=discord.ButtonStyle.primary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            return

        cfg            = _cfg(v.bot, interaction.guild_id)
        voice_channels = cfg.get("voice_channels", [])
        log_channel_id = cfg.get("log_channel", None)

        lines: list[str] = ["**Canais de Voz Monitorados:**"]
        if voice_channels:
            for ch_id in voice_channels:
                lines.append(f"<#{ch_id}>")
        else:
            lines.append("Nenhum canal configurado.")

        lines.append("")
        lines.append("**Canal de Logs:**")
        lines.append(f"<#{log_channel_id}>" if log_channel_id else "<a:81101loading:1513668187659567294>")

        await interaction.response.send_message("\n".join(lines), ephemeral=True)

# ---------------------------------------------------------------------------
# Botoes — row 1
# ---------------------------------------------------------------------------

class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            return
        await interaction.response.defer()
        cfg = _cfg(v.bot, interaction.guild_id)
        for key, value in DEFAULTS.items():
            cfg[key] = copy.deepcopy(value)
        _save(v.bot)
        embed, nv = await build_panel(
            interaction.guild,
            v.bot,
            v.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        await interaction.message.edit(embed=embed, view=nv)

# ---------------------------------------------------------------------------
# Helpers do listener
# ---------------------------------------------------------------------------

async def _hide_channel(channel: discord.VoiceChannel) -> None:
    """Esconde o canal para @everyone."""
    overwrite = channel.overwrites_for(channel.guild.default_role)
    overwrite.view_channel = False
    try:
        await channel.set_permissions(channel.guild.default_role, overwrite=overwrite)
    except discord.HTTPException:
        pass


async def _show_channel(channel: discord.VoiceChannel) -> None:
    """Torna o canal visivel para @everyone."""
    overwrite = channel.overwrites_for(channel.guild.default_role)
    overwrite.view_channel = True
    try:
        await channel.set_permissions(channel.guild.default_role, overwrite=overwrite)
    except discord.HTTPException:
        pass


async def _send_log(
    bot: Any,
    log_channel_id: int | None,
    guild: discord.Guild,
    message: str,
) -> None:
    if not log_channel_id:
        return
    channel = guild.get_channel(log_channel_id)
    if not channel or not isinstance(channel, discord.TextChannel):
        return
    try:
        await channel.send(message)
    except discord.HTTPException:
        pass

# ---------------------------------------------------------------------------
# Listener Cog
# ---------------------------------------------------------------------------

class EsconderCallListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        guild = member.guild
        cfg   = _cfg(self.bot, guild.id)

        if not cfg.get("enabled", False):
            return

        monitored: list[int] = cfg.get("voice_channels", [])
        log_channel_id       = cfg.get("log_channel", None)

        # canal que o membro deixou
        if before.channel and before.channel.id in monitored:
            channel = before.channel
            if len(channel.members) == 0:
                await _hide_channel(channel)
                await _send_log(
                    self.bot,
                    log_channel_id,
                    guild,
                    f"Canal de voz `{channel.name}` escondido (sem membros conectados).",
                )

        # canal que o membro entrou
        if after.channel and after.channel.id in monitored:
            channel = after.channel
            if len(channel.members) == 1:
                # primeiro membro a entrar — tornar visivel
                await _show_channel(channel)
                await _send_log(
                    self.bot,
                    log_channel_id,
                    guild,
                    f"Canal de voz `{channel.name}` tornado visivel ({member.display_name} conectou).",
                )

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(EsconderCallListener(bot))