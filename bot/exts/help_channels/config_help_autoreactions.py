from __future__ import annotations

import asyncio
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------



MENU_INFO = {
    "name": "Auto Reacoes",
    "description": "Adiciona reações automáticas em mensagens específicas.",
}

SECTION = "config_help_autoreactions"
TITLE = "Auto Reacoes"
DESCRIPTION = "Adiciona reações automáticas em mensagens específicas."

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "reactions": [],
}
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


def _reactions_display(guild: discord.Guild, reactions: list[dict]) -> str:
    if not reactions:
        return "`Nada Configurado`"
    lines = []
    for r in reactions:
        ch = guild.get_channel(r.get("channel_id") or 0)
        ch_txt = ch.mention if ch else "`Canal removido`"
        emojis = " ".join(r.get("emojis", [])) or "`Sem emojis`"
        lines.append(f"{ch_txt} — {emojis}")
    return "\n".join(lines)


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
    reactions = cfg.get("reactions", [])

    status_text = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"

    embed = discord.Embed(
        title=TITLE,
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    embed.add_field(
        name="<:info:1513674628629794889> informações",
        value=(
            f"Status: **{status_text}**\n"
            f"Reacoes Configuradas: {_reactions_display(guild, reactions)}"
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
# Refresh helper
# ---------------------------------------------------------------------------

async def _refresh(interaction: discord.Interaction, view: "ConfigView") -> None:
    embed, new_view = await build_panel(
        interaction.guild,
        view.bot,
        view.bot.get_guild_config(interaction.guild_id),
        owner_id=view.owner_id,
    )
    await interaction.message.edit(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# Config View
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
        self.add_item(_AddReactionButton())
        self.add_item(_ListConfigsButton())
        self.add_item(_RemoveReactionButton())

        # Row 1
        self.add_item(_ResetButton())


# ---------------------------------------------------------------------------
# Botoes
# ---------------------------------------------------------------------------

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
        await _refresh(interaction, view)


class _AddReactionButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Adicionar Reacao", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        # Canais de texto disponiveis (max 25 para o Select)
        text_channels = [
            ch for ch in interaction.guild.text_channels
        ][:25]

        if not text_channels:
            await interaction.response.send_message("Nenhum canal de texto encontrado.", ephemeral=True)
            return

        # Guardar referencia do painel antes de abrir o efemero
        panel_message = interaction.message

        # --- Step 1: Select de canal ---
        channel_select = discord.ui.Select(
            placeholder="Selecione um canal",
            options=[
                discord.SelectOption(
                    label=f"# {ch.name}",
                    value=str(ch.id),
                    description=str(ch.id),
                )
                for ch in text_channels
            ],
        )

        async def channel_callback(ch_interaction: discord.Interaction) -> None:
            chosen_id = int(channel_select.values[0])
            chosen_ch = interaction.guild.get_channel(chosen_id)

            # Atualiza o efemero pedindo os emojis
            await ch_interaction.response.edit_message(
                content=(
                    f"Envie os emojis desejados para o canal (voce pode enviar varios emojis, separados por espaco).\n"
                    f"Para cancelar a operacao digite: `cancelar`"
                ),
                view=None,
            )

            # --- Step 2: wait_for emojis no chat ---
            def check(m: discord.Message) -> bool:
                return (
                    m.author.id == interaction.user.id
                    and m.channel.id == interaction.channel_id
                )

            try:
                msg = await view.bot.wait_for("message", check=check, timeout=60.0)
            except asyncio.TimeoutError:
                await ch_interaction.followup.send("Tempo esgotado.", ephemeral=True)
                return

            val = msg.content.strip()
            try:
                await msg.delete()
            except Exception:
                pass

            if val.lower() == "cancelar":
                await ch_interaction.followup.send("Operacao cancelada.", ephemeral=True)
                return

            emojis = val.split()
            if not emojis:
                await ch_interaction.followup.send("Nenhum emoji valido enviado.", ephemeral=True)
                return

            # Salva no config
            cfg = _cfg(view.bot, interaction.guild_id)
            reactions: list[dict] = cfg.get("reactions", [])

            # Atualiza se o canal ja existir, senao adiciona
            existing = next((r for r in reactions if r.get("channel_id") == chosen_id), None)
            if existing:
                existing["emojis"] = emojis
            else:
                reactions.append({"channel_id": chosen_id, "emojis": emojis})

            cfg["reactions"] = reactions
            _save(view.bot)

            ch_name = chosen_ch.mention if chosen_ch else f"`{chosen_id}`"
            await ch_interaction.followup.send(
                f"Reacoes configuradas para {ch_name}: {' '.join(emojis)}",
                ephemeral=True,
            )

            # Atualiza o painel principal
            embed, new_view = await build_panel(
                interaction.guild,
                view.bot,
                view.bot.get_guild_config(interaction.guild_id),
                owner_id=view.owner_id,
            )
            await panel_message.edit(embed=embed, view=new_view)

        channel_select.callback = channel_callback
        select_view = discord.ui.View(timeout=60)
        select_view.add_item(channel_select)

        await interaction.response.send_message(
            content="Envie no seletor o canal desejado para adicionar reacoes.",
            view=select_view,
            ephemeral=True,
        )


class _ListConfigsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Configuracoes", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        cfg = _cfg(view.bot, interaction.guild_id)
        reactions = cfg.get("reactions", [])

        if not reactions:
            await interaction.response.send_message("Nenhuma reacao configurada.", ephemeral=True)
            return

        embed = discord.Embed(title="Reacoes Configuradas", color=0x3498DB)
        for i, r in enumerate(reactions, 1):
            ch = interaction.guild.get_channel(r.get("channel_id") or 0)
            ch_txt = ch.mention if ch else "`Canal removido`"
            emojis = " ".join(r.get("emojis", [])) or "`Sem emojis`"
            embed.add_field(
                name=f"Configuracao {i}",
                value=f"Canal: {ch_txt}\nEmojis: {emojis}",
                inline=False,
            )

        await interaction.response.send_message(embed=embed, ephemeral=True)


class _RemoveReactionButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Remover Reacao", style=discord.ButtonStyle.danger, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        reactions: list[dict] = cfg.get("reactions", [])

        if not reactions:
            await interaction.response.send_message("Nenhuma reacao para remover.", ephemeral=True)
            return

        panel_message = interaction.message

        options = []
        for i, r in enumerate(reactions):
            ch = interaction.guild.get_channel(r.get("channel_id") or 0)
            label = f"# {ch.name}" if ch else f"Canal {r.get('channel_id')}"
            emojis_preview = " ".join(r.get("emojis", []))[:50]
            options.append(
                discord.SelectOption(
                    label=label[:100],
                    value=str(i),
                    description=emojis_preview[:100] if emojis_preview else "Sem emojis",
                )
            )

        remove_select = discord.ui.Select(
            placeholder="Selecione a configuracao a remover",
            options=options[:25],
        )

        async def remove_callback(rem_interaction: discord.Interaction) -> None:
            idx = int(remove_select.values[0])
            cfg2 = _cfg(view.bot, interaction.guild_id)
            reacts = cfg2.get("reactions", [])
            if 0 <= idx < len(reacts):
                removed = reacts.pop(idx)
                cfg2["reactions"] = reacts
                _save(view.bot)
                ch = interaction.guild.get_channel(removed.get("channel_id") or 0)
                ch_txt = ch.mention if ch else "`Canal removido`"
                await rem_interaction.response.edit_message(
                    content=f"Reacao removida para {ch_txt}.", view=None
                )
            else:
                await rem_interaction.response.edit_message(
                    content="Indice invalido.", view=None
                )

            embed, new_view = await build_panel(
                interaction.guild,
                view.bot,
                view.bot.get_guild_config(interaction.guild_id),
                owner_id=view.owner_id,
            )
            await panel_message.edit(embed=embed, view=new_view)

        remove_select.callback = remove_callback
        rem_view = discord.ui.View(timeout=60)
        rem_view.add_item(remove_select)

        await interaction.response.send_message(
            content="Selecione a configuracao que deseja remover:",
            view=rem_view,
            ephemeral=True,
        )


class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)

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
        await _refresh(interaction, view)


# ---------------------------------------------------------------------------
# Listener Cog
# ---------------------------------------------------------------------------

class AutoReacoesListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return

        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return

        reactions: list[dict] = cfg.get("reactions", [])
        for r in reactions:
            if message.channel.id != r.get("channel_id"):
                continue
            for emoji in r.get("emojis", []):
                try:
                    await message.add_reaction(emoji)
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(AutoReacoesListener(bot))