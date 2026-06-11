from __future__ import annotations

import copy
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Metadados do modulo
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Auto Respostas",
    "description": "Responde automaticamente a mensagens configuradas nos canais permitidos.",
}

SECTION     = "config_help_auto_respostas"
TITLE       = "Auto Respostas"
DESCRIPTION = "Responde automaticamente a mensagens configuradas nos canais permitidos."

DEFAULTS: dict[str, Any] = {
    "enabled":  False,
    "channels": [],  # [channel_id, ...]
    "messages": {},  # {trigger: resposta}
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
    cfg      = _cfg(bot, guild.id)
    enabled  = cfg.get("enabled", False)
    channels = cfg.get("channels", [])
    messages = cfg.get("messages", {})

    embed = discord.Embed(
        title=TITLE,
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    status_text   = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"
    canais_text   = ", ".join(f"<#{c}>" for c in channels) if channels else "Nenhum"
    msgs_text     = f"{len(messages)} configurada(s)." if messages else "Nada configurado."

    embed.add_field(
        name="<:info:1513674628629794889> Informacoes",
        value=(
            f"Status: {status_text}\n"
            f"Canais Permitidos: {canais_text}\n"
            f"Mensagens Configuradas: {msgs_text}"
        ),
        inline=False,
    )
    embed.add_field(
        name="<:info:1513674628629794889> Observacoes",
        value=(
            "> Adicione os IDs dos canais onde o bot deve monitorar e responder "
            "as Mensagens armazenadas."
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

        # row 0 — toggle + acoes principais (Voltar e Inicio injetados pelo menu)
        self.add_item(_ToggleButton(cfg["enabled"]))
        self.add_item(_ConfigurarCanaisButton())
        self.add_item(_AdicionarMensagemButton())
        self.add_item(_ListarConfigButton())

        # row 1 — acoes destrutivas
        self.add_item(_RemoverCanalButton())
        self.add_item(_RemoverMensagemButton())
        self.add_item(_ResetButton())

# ---------------------------------------------------------------------------
# Modal — Adicionar Mensagem
# ---------------------------------------------------------------------------

class _AdicionarMensagemModal(discord.ui.Modal, title="Adicionar Mensagem"):
    trigger = discord.ui.TextInput(
        label="Insira a sua mensagem",
        placeholder="Exemplo: ola",
        required=True,
        max_length=200,
    )
    resposta = discord.ui.TextInput(
        label="Insira a sua resposta",
        placeholder="Exemplo: ola, esta bem?",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )

    def __init__(self, view: ConfigView) -> None:
        super().__init__()
        self._view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        v   = self._view
        cfg = _cfg(v.bot, interaction.guild_id)
        cfg["messages"][self.trigger.value.strip().lower()] = self.resposta.value.strip()
        _save(v.bot)

        await interaction.response.defer()
        embed, nv = await build_panel(
            interaction.guild,
            v.bot,
            v.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        await interaction.message.edit(embed=embed, view=nv)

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


class _ConfigurarCanaisButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Canais", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            return

        panel_message = interaction.message

        select = discord.ui.ChannelSelect(
            placeholder="Selecione canais...",
            min_values=0,
            max_values=25,
            channel_types=[discord.ChannelType.text],
        )

        async def select_callback(sel_interaction: discord.Interaction) -> None:
            cfg2              = _cfg(v.bot, sel_interaction.guild_id)
            selected_ids      = [ch.id for ch in select.values]
            current: set[int] = set(cfg2.get("channels", []))

            for ch_id in selected_ids:
                if ch_id in current:
                    current.discard(ch_id)
                else:
                    current.add(ch_id)

            cfg2["channels"] = list(current)
            _save(v.bot)

            await sel_interaction.response.edit_message(
                content="Canais atualizados com sucesso.",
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


class _AdicionarMensagemButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Adicionar Mensagem", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            return
        await interaction.response.send_modal(_AdicionarMensagemModal(v))


class _ListarConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Configuracoes", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            return

        cfg      = _cfg(v.bot, interaction.guild_id)
        channels = cfg.get("channels", [])
        messages = cfg.get("messages", {})

        lines: list[str] = ["**Canais Permitidos:**"]
        if channels:
            for ch_id in channels:
                lines.append(f"<#{ch_id}>")
        else:
            lines.append("Nenhum canal configurado.")

        lines.append("")
        lines.append("**Mensagens Configuradas:**")
        if messages:
            for trigger, resposta in messages.items():
                lines.append(f"`{trigger}` -> {resposta}")
        else:
            lines.append("Nenhuma mensagem configurada.")

        await interaction.response.send_message("\n".join(lines), ephemeral=True)

# ---------------------------------------------------------------------------
# Botoes — row 1 (destrutivos)
# ---------------------------------------------------------------------------

class _RemoverCanalButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Remover Canal", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            return

        cfg      = _cfg(v.bot, interaction.guild_id)
        channels = cfg.get("channels", [])

        if not channels:
            await interaction.response.send_message(
                "Nenhum canal configurado para remover.", ephemeral=True
            )
            return

        panel_message = interaction.message

        options = [
            discord.SelectOption(label=f"Canal {ch_id}", value=str(ch_id))
            for ch_id in channels
        ]

        select = discord.ui.Select(
            placeholder="Selecione o canal a remover...",
            options=options,
            min_values=1,
            max_values=len(options),
        )

        async def select_callback(sel_interaction: discord.Interaction) -> None:
            cfg2 = _cfg(v.bot, sel_interaction.guild_id)
            ids_remover = {int(val) for val in select.values}
            cfg2["channels"] = [c for c in cfg2.get("channels", []) if c not in ids_remover]
            _save(v.bot)

            await sel_interaction.response.edit_message(
                content="Canal(is) removido(s) com sucesso.",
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
            "Selecione o canal que deseja remover.",
            view=select_view,
            ephemeral=True,
        )


class _RemoverMensagemButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Remover Mensagem", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            return

        cfg      = _cfg(v.bot, interaction.guild_id)
        messages = cfg.get("messages", {})

        if not messages:
            await interaction.response.send_message(
                "Nenhuma mensagem configurada para remover.", ephemeral=True
            )
            return

        panel_message = interaction.message

        options = [
            discord.SelectOption(
                label=trigger[:100],
                value=trigger[:100],
            )
            for trigger in list(messages.keys())[:25]
        ]

        select = discord.ui.Select(
            placeholder="Selecione o gatilho a remover...",
            options=options,
            min_values=1,
            max_values=len(options),
        )

        async def select_callback(sel_interaction: discord.Interaction) -> None:
            cfg2 = _cfg(v.bot, sel_interaction.guild_id)
            for val in select.values:
                cfg2["messages"].pop(val, None)
            _save(v.bot)

            await sel_interaction.response.edit_message(
                content="Mensagem(ns) removida(s) com sucesso.",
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
            "Selecione a mensagem (gatilho) que deseja remover.",
            view=select_view,
            ephemeral=True,
        )


class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=1)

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
# Listener Cog
# ---------------------------------------------------------------------------

class AutoRespostasListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot:
            return
        if not message.guild:
            return

        cfg = _cfg(self.bot, message.guild.id)

        if not cfg.get("enabled", False):
            return

        channels: list[int] = cfg.get("channels", [])
        if message.channel.id not in channels:
            return

        messages: dict[str, str] = cfg.get("messages", {})
        conteudo = message.content.strip().lower()

        if conteudo not in messages:
            return

        resposta = messages[conteudo]
        try:
            await message.channel.send(resposta)
        except discord.HTTPException:
            pass

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(AutoRespostasListener(bot))