from __future__ import annotations

import copy
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Metadados do modulo
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name":        "Reações Personalizadas",
    "description": "Reage automaticamente nas mensagens de usuários específicos com emojis configurados.",
}

SECTION     = "config_help_reacoes_usuario"
TITLE       = "Reações Personalizadas"
DESCRIPTION = "Reage automaticamente nas mensagens de usuários específicos com emojis configurados."

DEFAULTS: dict[str, Any] = {
    "enabled":  False,
    "users":    {},   # {str(user_id): [emoji1, emoji2, ...]}
    "channels": [],   # [channel_id, ...]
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
    cfg     = _cfg(bot, guild.id)
    enabled = cfg.get("enabled", False)

    embed = discord.Embed(
        title=TITLE,
        color=0xFFFFFF,
    )

    status_emoji = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"
    embed.add_field(name="Status", value=status_emoji, inline=False)

    num_users = len(cfg.get("users", {}))
    embed.add_field(
        name="Usuarios Configurados",
        value=f"{num_users} usuario(s)",
        inline=False,
    )

    num_channels = len(cfg.get("channels", []))
    embed.add_field(
        name="Canais Permitidos",
        value=f"{num_channels} canal(ais)",
        inline=False,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "O bot ira reagir automaticamente nas mensagens apenas nos "
            "canais permitidos usando os emojis configurados para cada "
            "usuario especifico."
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
#
# Layout de botoes (4 por linha):
#
#   Row 0: ToggleButton | ManageChannelsButton | ManageUsersButton | ListConfigButton
#   Row 1: ResetButton
#
# Nota: Voltar e Inicio sao injetados automaticamente pelo router externo.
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

        # ── Row 0: toggle + configuracoes principais (4 botoes) ──
        self.add_item(_ToggleButton(cfg["enabled"]))   # verde/vermelho — posicao 1
        self.add_item(_ManageChannelsButton())          # cinza          — posicao 2
        self.add_item(_ManageUsersButton())             # cinza          — posicao 3
        self.add_item(_ListConfigButton())              # cinza          — posicao 4

        # ── Row 1: accao destrutiva ──
        self.add_item(_ResetButton())                   # vermelho       — posicao 1

        # Nota: Voltar e Inicio sao injetados automaticamente pelo router externo.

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
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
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


class _ManageChannelsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Gerenciar Canais", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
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
            "Selecione os canais que deseja adicionar ou remover.",
            view=select_view,
            ephemeral=True,
        )


class _ManageUsersButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Gerenciar Usuários", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        panel_message = interaction.message

        instrucoes = (
            "**Gerenciar Usuários - Reações Personalizadas**\n\n"
            "**Para adicionar/editar um usuário:**\n"
            "Digite: `@usuário (ou o ID) emoji1 emoji2 emoji3`\n\n"
            "**Para remover um usuário:**\n"
            "Digite: `remover @usuário (ou o ID)`\n\n"
            "**Exemplos:**\n"
            "`123456789012345678 emoji1 emoji2 emoji3`\n"
            "`remover 123456789012345678`\n\n"
            "Digite sua resposta na próxima mensagem (30 segundos)."
        )

        await interaction.response.send_message(instrucoes, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return (
                m.author.id    == interaction.user.id
                and m.channel.id == interaction.channel_id
            )

        try:
            msg = await v.bot.wait_for("message", timeout=30.0, check=check)
        except TimeoutError:
            return

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        parts = msg.content.strip().split()
        if not parts:
            return

        cfg   = _cfg(v.bot, interaction.guild_id)
        users: dict[str, list[str]] = cfg.setdefault("users", {})

        if parts[0].lower() == "remover":
            if len(parts) < 2:
                return
            user_id_str = parts[1].strip("<@!>")
            users.pop(user_id_str, None)
        else:
            user_id_str = parts[0].strip("<@!>")
            emojis      = parts[1:]
            if not emojis:
                return
            users[user_id_str] = emojis

        _save(v.bot)

        embed, nv = await build_panel(
            interaction.guild,
            v.bot,
            v.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        await panel_message.edit(embed=embed, view=nv)


class _ListConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Configurações", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v = self.view
        if not _perm_check(interaction, v):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        cfg      = _cfg(v.bot, interaction.guild_id)
        users    = cfg.get("users", {})
        channels = cfg.get("channels", [])
        enabled  = cfg.get("enabled", False)

        status_str = "Ativado" if enabled else "Desativado"

        lines: list[str] = [f"**Estado:** {status_str}\n"]

        lines.append(f"**Usuários Configurados:** {len(users)} usuário(s)")
        if users:
            for uid, emojis in users.items():
                lines.append(f"> <@{uid}>: {' '.join(emojis)}")

        lines.append("")

        lines.append(f"**Canais Permitidos:** {len(channels)} canal(ais)")
        if channels:
            for ch_id in channels:
                lines.append(f"> <#{ch_id}>")

        embed = discord.Embed(
            title="Configurações do Sistema",
            description="\n".join(lines),
            color=0xFFFFFF,
        )

        if interaction.guild.icon:
            embed.set_footer(
                text=interaction.guild.name,
                icon_url=interaction.guild.icon.url,
            )
        else:
            embed.set_footer(text=interaction.guild.name)

        await interaction.response.send_message(embed=embed, ephemeral=True)

# ---------------------------------------------------------------------------
# Botoes — row 1
# ---------------------------------------------------------------------------

class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Resetar Configurações",
            style=discord.ButtonStyle.danger,
            row=1,
        )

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
            interaction.guild,
            v.bot,
            v.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        await interaction.message.edit(embed=embed, view=nv)

# ---------------------------------------------------------------------------
# Listener Cog
# ---------------------------------------------------------------------------

class ReacoesUsuarioListener(commands.Cog):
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

        users: dict[str, list[str]] = cfg.get("users", {})
        user_id_str = str(message.author.id)
        if user_id_str not in users:
            return

        for emoji in users[user_id_str]:
            try:
                await message.add_reaction(emoji)
            except discord.HTTPException:
                pass

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(ReacoesUsuarioListener(bot))