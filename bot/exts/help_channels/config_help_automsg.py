from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import discord
from discord.ext import commands, tasks

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------


# Informações do menu (usadas para registro da extensão)
MENU_INFO = {
    "name": "Auto Mensagem",
    "description": "Envio automatico de mensagens periodicas em canais especificos.",
}

# Configurações da seção
SECTION = "config_help_automsg"
TITLE = "Auto Mensagem"
DESCRIPTION = "Envio automatico de mensagens periodicas em canais especificos."

# Valores padrão para a configuração
DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "messages": [],
}
MAX_MESSAGES = 10
MIN_INTERVAL_SECONDS = 180  # 3 minutos

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = value
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


def _channel_display(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "`Nenhum canal`"
    ch = guild.get_channel(channel_id)
    return ch.mention if ch else "`Canal removido`"


def _parse_time(text: str) -> int | None:
    """Converte '10m', '2h', '1hr' em segundos."""
    match = re.match(r"^(\d+)\s*(m|min|h|hr)$", text.strip().lower())
    if not match:
        return None
    val = int(match.group(1))
    unit = match.group(2)
    return val * 3600 if unit.startswith("h") else val * 60


def _format_time(seconds: int | None) -> str:
    if not seconds:
        return "`Nenhum tempo definido`"
    if seconds >= 3600:
        return f"`{seconds // 3600}h`"
    return f"`{seconds // 60}m`"


# ---------------------------------------------------------------------------
# Embed principal
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)
    enabled = cfg.get("enabled", False)
    msgs = cfg.get("messages", [])

    status_text = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"

    embed = discord.Embed(
        title=TITLE,
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Informacoes",
        value=(
            f"Status: **{status_text}**\n"
            f"Mensagens Configuradas: `{len(msgs)}`"
        ),
        inline=False,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Observacoes",
        value=(
            f"> Voce pode configurar ate **{MAX_MESSAGES}** canais para mensagens "
            f" automaticas, com um limite minimo de envio de **3 minutos** entre as mensagens."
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
# Embed sub-painel (Configurar Mensagem)
# ---------------------------------------------------------------------------

def _build_sub_embed(
    guild: discord.Guild,
    bot: Any,
    owner_id: int,
    temp: dict[str, Any],
) -> discord.Embed:
    embed = discord.Embed(title=TITLE, color=0x3498DB)

    embed.add_field(
        name="Administrador",
        value=f"<@{owner_id}> (`{owner_id}`)",
        inline=False,
    )

    embed.add_field(
        name="Informacoes",
        value=(
            f"Canal: {_channel_display(guild, temp.get('channel_id'))}\n"
            f"Modo: `{temp.get('mode', 'Embed')}`\n"
            f"Tempo: {_format_time(temp.get('interval_seconds'))}\n"
            f"Mensagem:"
        ),
        inline=False,
    )

    msg_text = temp.get("message") or "Nada Configurado"
    embed.add_field(name="", value=f"```\n{msg_text[:200]}\n```", inline=False)

    embed.add_field(
        name="Observacoes",
        value="Preencha as informacoes clicando nos botoes abaixo.",
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)

    return embed


# ---------------------------------------------------------------------------
# Refresh helpers
# ---------------------------------------------------------------------------

async def _refresh_main(interaction: discord.Interaction, view: "ConfigView") -> None:
    embed, new_view = await build_panel(
        interaction.guild,
        view.bot,
        view.bot.get_guild_config(interaction.guild_id),
        owner_id=view.owner_id,
    )
    await interaction.message.edit(embed=embed, view=new_view)


async def _refresh_sub(
    interaction: discord.Interaction,
    view: "ConfigurarMensagemView",
) -> None:
    embed = _build_sub_embed(
        interaction.guild,
        view.bot,
        view.owner_id,
        view.temp,
    )
    await interaction.message.edit(embed=embed, view=view)


# ---------------------------------------------------------------------------
# View principal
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

        cfg = _cfg(bot, guild_id) if guild_id else dict(DEFAULTS)
        enabled = cfg.get("enabled", False)

        # Row 0
        self.add_item(_BackButton(module_slug))
        self.add_item(_ToggleButton(enabled))
        self.add_item(_OpenSubPanelButton())
        self.add_item(_ListMessagesButton())
        self.add_item(_ResetButton())


class _BackButton(discord.ui.Button):
    def __init__(self, module_slug: str) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)
        self.module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        from bot.exts.backend.menu import go_back_to_module
        await go_back_to_module(interaction, self.module_slug)


class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(view.bot)
        await _refresh_main(interaction, view)


class _OpenSubPanelButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Mensagens", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        if len(cfg.get("messages", [])) >= MAX_MESSAGES:
            await interaction.response.send_message(
                f"Limite de {MAX_MESSAGES} mensagens atingido.", ephemeral=True
            )
            return

        await interaction.response.defer()
        sub_view = ConfigurarMensagemView(view.bot, view.owner_id, view.module_slug, guild_id=view.guild_id)
        embed = _build_sub_embed(interaction.guild, view.bot, view.owner_id, sub_view.temp)
        await interaction.message.edit(embed=embed, view=sub_view)


class _ListMessagesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Mensagens", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        cfg = _cfg(view.bot, interaction.guild_id)
        msgs = cfg.get("messages", [])

        if not msgs:
            await interaction.response.send_message("Nenhuma mensagem configurada.", ephemeral=True)
            return

        embed = discord.Embed(title="Mensagens Configuradas", color=0x3498DB)
        for i, m in enumerate(msgs, 1):
            ch = interaction.guild.get_channel(m.get("channel_id") or 0)
            ch_txt = ch.mention if ch else "`Canal removido`"
            embed.add_field(
                name=f"Mensagem {i}",
                value=(
                    f"Canal: {ch_txt}\n"
                    f"Modo: `{m.get('mode', 'Embed')}`\n"
                    f"Tempo: {_format_time(m.get('interval_seconds'))}\n"
                    f"Texto: `{str(m.get('message', ''))[:80]}`"
                ),
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)


class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        for k, v in DEFAULTS.items():
            cfg[k] = v
        _save(view.bot)
        await _refresh_main(interaction, view)


# ---------------------------------------------------------------------------
# View sub-painel (configurar uma mensagem)
# ---------------------------------------------------------------------------

class ConfigurarMensagemView(discord.ui.View):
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

        # Estado temporario desta mensagem em configuracao
        self.temp: dict[str, Any] = {
            "channel_id": None,
            "mode": "Embed",
            "interval_seconds": None,
            "message": "",
        }

        # Row 0
        self.add_item(_SubBackButton())
        self.add_item(_AddChannelButton())
        self.add_item(_SelectModeButton())
        self.add_item(_AddTimeButton())
        self.add_item(_AddMessageButton())

        # Row 1
        self.add_item(_FinalizeButton())


class _SubBackButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigurarMensagemView = self.view
        await interaction.response.defer()
        main_view = ConfigView(view.bot, view.owner_id, view.module_slug, guild_id=view.guild_id)
        embed, _ = await build_panel(
            interaction.guild,
            view.bot,
            view.bot.get_guild_config(interaction.guild_id),
            owner_id=view.owner_id,
        )
        await interaction.message.edit(embed=embed, view=main_view)


class _AddChannelButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Adicionar Canal", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigurarMensagemView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            description="Mencione o canal no chat. Exemplo: `#anuncios`",
            color=0x3498DB,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        match = re.search(r"\d{17,20}", val)
        if match:
            ch = interaction.guild.get_channel(int(match.group()))
            if ch:
                view.temp["channel_id"] = ch.id
                await interaction.followup.send(f"Canal definido: {ch.mention}", ephemeral=True)
            else:
                await interaction.followup.send("Canal nao encontrado.", ephemeral=True)
        else:
            await interaction.followup.send("Mencione um canal valido.", ephemeral=True)

        await _refresh_sub(interaction, view)


class _SelectModeButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Selecionar Modo", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigurarMensagemView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        panel_message = interaction.message

        select = discord.ui.Select(
            placeholder="Selecione o modo de envio",
            options=[
                discord.SelectOption(label="Embed", value="Embed", default=view.temp.get("mode") == "Embed"),
                discord.SelectOption(label="Texto", value="Texto", default=view.temp.get("mode") == "Texto"),
            ],
        )

        async def select_callback(sel_interaction: discord.Interaction) -> None:
            chosen = select.values[0]
            view.temp["mode"] = chosen
            await sel_interaction.response.edit_message(
                content=f"Modo alterado com sucesso para: `{chosen}`.", view=None
            )
            embed = _build_sub_embed(sel_interaction.guild, view.bot, view.owner_id, view.temp)
            await panel_message.edit(embed=embed, view=view)

        select.callback = select_callback
        mode_view = discord.ui.View(timeout=30)
        mode_view.add_item(select)
        await interaction.response.send_message(view=mode_view, ephemeral=True)



class _AddTimeButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Adicionar Tempo", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigurarMensagemView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"<@{interaction.user.id}>, informe o tempo desejado. "
                "Exemplo: `10m`, `1hr`. Apenas minutos ou horas sao permitidos!"
            ),
            color=0x3498DB,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        seconds = _parse_time(val)
        if seconds is None:
            await interaction.followup.send("Formato invalido. Use `10m` ou `1h`.", ephemeral=True)
        elif seconds < MIN_INTERVAL_SECONDS:
            await interaction.followup.send(
                f"O tempo minimo e de **3 minutos**.", ephemeral=True
            )
        else:
            view.temp["interval_seconds"] = seconds
            await interaction.followup.send(
                f"Tempo definido: {_format_time(seconds)}", ephemeral=True
            )

        await _refresh_sub(interaction, view)


class _AddMessageButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Adicionar Mensagem", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigurarMensagemView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                "Envie no chat a mensagem desejada\n"
                "Para cancelar a operacao digite: `cancelar`"
            ),
            color=0x3498DB,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=120.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        if val.lower() == "cancelar":
            await interaction.followup.send("Operacao cancelada.", ephemeral=True)
            return

        view.temp["message"] = val
        await interaction.followup.send("Mensagem definida com sucesso!", ephemeral=True)
        await _refresh_sub(interaction, view)


class _FinalizeButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Finalizar", style=discord.ButtonStyle.success, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigurarMensagemView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        if not view.temp.get("channel_id"):
            await interaction.response.send_message("Defina um canal antes de finalizar.", ephemeral=True)
            return
        if not view.temp.get("message"):
            await interaction.response.send_message("Defina a mensagem antes de finalizar.", ephemeral=True)
            return
        if not view.temp.get("interval_seconds"):
            await interaction.response.send_message("Defina o tempo antes de finalizar.", ephemeral=True)
            return

        await interaction.response.defer()

        cfg = _cfg(view.bot, interaction.guild_id)
        msgs = cfg.get("messages", [])
        msgs.append(dict(view.temp))
        cfg["messages"] = msgs
        _save(view.bot)

        main_view = ConfigView(view.bot, view.owner_id, view.module_slug, guild_id=view.guild_id)
        embed, _ = await build_panel(
            interaction.guild,
            view.bot,
            view.bot.get_guild_config(interaction.guild_id),
            owner_id=view.owner_id,
        )
        await interaction.message.edit(embed=embed, view=main_view)


# ---------------------------------------------------------------------------
# Listener Cog com task de envio
# ---------------------------------------------------------------------------

class AutoMensagemListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        # (guild_id, msg_index) -> ultimo envio em timestamp
        self._last_sent: dict[tuple[int, int], float] = {}
        self._send_loop.start()

    def cog_unload(self) -> None:
        self._send_loop.cancel()

    @tasks.loop(minutes=1)
    async def _send_loop(self) -> None:
        now = time.time()
        for guild in self.bot.guilds:
            cfg = _cfg(self.bot, guild.id)
            if not cfg.get("enabled", False):
                continue
            for i, msg_cfg in enumerate(cfg.get("messages", [])):
                interval = msg_cfg.get("interval_seconds")
                if not interval:
                    continue
                key = (guild.id, i)
                last = self._last_sent.get(key, 0)
                if now - last < interval:
                    continue
                channel = guild.get_channel(msg_cfg.get("channel_id") or 0)
                if not channel:
                    continue
                text = msg_cfg.get("message", "")
                if not text:
                    continue
                try:
                    if msg_cfg.get("mode") == "Embed":
                        embed = discord.Embed(description=text, color=0x3498DB)
                        await channel.send(embed=embed)
                    else:
                        await channel.send(text)
                    self._last_sent[key] = now
                except Exception:
                    pass

    @_send_loop.before_loop
    async def _before_loop(self) -> None:
        await self.bot.wait_until_ready()


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(AutoMensagemListener(bot))