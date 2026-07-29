from __future__ import annotations

import copy

import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.panels import SectionConfigView

# ===========================================================================
# Metadados do modulo
# ===========================================================================

MENU_INFO = {"name": "Bloqueio de Comandos", "description": "Restringe comandos a canais especificos"}

SECTION = "bloqueio_comandos"
TITLE = "Sistema de Bloqueio de Comandos"
DESCRIPTION = (
    "Configure os canais onde os comandos serao permitidos quando o sistema "
    "estiver ativado. Em outros canais, os comandos serao bloqueados."
)

DEFAULTS: dict = {
    "ativado": False,
    "canais_permitidos": [],   # list[int]
    "log_channel_id": None,
}

_COR_ATIVADO = 0x57F287
_COR_DESATIVADO = 0xED4245


# ===========================================================================
# Helpers
# ===========================================================================

def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    section = full.setdefault(SECTION, {})
    merged = copy.deepcopy(DEFAULTS)
    merged.update(section)
    full[SECTION] = merged
    return merged


async def _save(bot, guild_id: int) -> None:
    full_config = bot.get_guild_config(guild_id)
    try:
        result = bot.save_guild_config(guild_id, full_config)
        if hasattr(result, "__await__"):
            await result
    except TypeError:
        try:
            result = bot.save_guild_config(guild_id)
            if hasattr(result, "__await__"):
                await result
        except TypeError:
            result = bot.save_guild_config()
            if hasattr(result, "__await__"):
                await result


def _info_embed(text: str, *, title: str | None = None, color: int = 0x8B5CF6) -> discord.Embed:
    embed = discord.Embed(description=text, color=color)
    if title:
        embed.title = title
    return embed


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


def _fmt_canal(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "`Nao definido.`"
    ch = guild.get_channel(channel_id)
    return ch.mention if ch else "`Canal removido.`"


# ===========================================================================
# build_panel — embed principal (igual ao print anexado)
# ===========================================================================

async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = _cfg(bot, guild.id)
    ativado = cfg.get("ativado", False)
    canais = cfg.get("canais_permitidos", [])
    log_channel_id = cfg.get("log_channel_id")

    embed = discord.Embed(
        title=f"Sistema de Bloqueio de Comandos - {guild.name}",
        color=_COR_ATIVADO if ativado else _COR_DESATIVADO,
    )

    status_txt = "**(Ativado)**" if ativado else "**(Desativado)**"
    linhas = (
        f"Status: {status_txt}\n"
        f"Canais Permitidos: **{len(canais)}**\n"
        f"Canal de Logs: {_fmt_canal(guild, log_channel_id)}"
    )
    embed.description = f"{linhas}\n\n{DESCRIPTION}"

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    embed.set_footer(
        text=f"{guild.name} \u00a9",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ===========================================================================
# ConfigView principal
# ===========================================================================

class ConfigView(SectionConfigView):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=SECTION,
            title=TITLE,
            description=DESCRIPTION,
            defaults=DEFAULTS,
        )
        self._setup_items()

    def _setup_items(self) -> None:
        to_keep = []
        for item in self.children:
            cls_name = type(item).__name__
            if cls_name in ("BackToModuleButton", "HomeButton"):
                to_keep.append(item)

        self.clear_items()

        guild_id = getattr(self.bot, "_last_guild_id", None)
        cfg = dict(DEFAULTS)
        if guild_id:
            cfg = _cfg(self.bot, guild_id)

        for item in to_keep:
            if type(item).__name__ == "BackToModuleButton":
                self.add_item(item)

        self.add_item(_BtnToggleAtivo(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnConfigurarCanais(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnCanalDeLogs(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnListarCanais(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnResetar(self.bot, self.owner_id, self.module_slug))

        for item in to_keep:
            if type(item).__name__ == "HomeButton":
                self.add_item(item)


async def _refresh_panel_message(interaction: discord.Interaction, bot, owner_id: int, module_slug: str) -> None:
    """Atualiza a mensagem original do painel (se ainda existir e pertencer ao bot)."""
    try:
        guild = interaction.guild
        full_config = bot.get_guild_config(guild.id)
        embed = await build_panel(guild, bot, full_config)
        view = ConfigView(bot, owner_id, module_slug)
        original = interaction.message
        if original is not None and original.author.id == bot.user.id:
            await original.edit(embed=embed, view=view)
    except Exception:
        pass


# ===========================================================================
# Botao: Ativar / Desativar
# ===========================================================================

class _BtnToggleAtivo(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict):
        ativado = cfg.get("ativado", False)
        super().__init__(
            label="Desativar" if ativado else "Ativar",
            style=discord.ButtonStyle.danger if ativado else discord.ButtonStyle.success,
            row=0,
        )
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        cfg["ativado"] = not cfg.get("ativado", False)
        await _save(self._bot, guild.id)

        embed = await build_panel(guild, self._bot, self._bot.get_guild_config(guild.id))
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.response.edit_message(embed=embed, view=view)


# ===========================================================================
# Botao: Configurar Canais (adiciona canais a lista de permitidos)
# ===========================================================================

class _CanaisPermitidosSelect(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(
            placeholder="Selecione ate 25 canais permitidos...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.voice, discord.ChannelType.forum],
            min_values=1,
            max_values=25,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ConfigurarCanaisView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        permitidos = set(cfg.get("canais_permitidos", []))
        for ch in self.values:
            permitidos.add(ch.id)
        cfg["canais_permitidos"] = list(permitidos)
        await _save(view.bot, guild.id)

        await interaction.response.edit_message(
            embed=_info_embed(
                f"{len(self.values)} canal(is) adicionado(s) a lista de permitidos.\n"
                f"Total atual: **{len(permitidos)}** canal(is).",
                title="Configurar Canais",
            ),
            view=view,
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _ConfigurarCanaisView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_CanaisPermitidosSelect())


class _BtnConfigurarCanais(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Configurar Canais", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = _ConfigurarCanaisView(self._bot, self._owner_id, self._module_slug)
        await interaction.response.send_message(
            embed=_info_embed(
                "Selecione os canais onde os comandos continuarao funcionando "
                "quando o sistema estiver ativado:",
                title="Configurar Canais",
            ),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Botao: Canal de Logs
# ===========================================================================

class _LogChannelSelect(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(
            placeholder="Selecione o canal de logs...",
            channel_types=[discord.ChannelType.text],
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _CanalDeLogsView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        cfg["log_channel_id"] = self.values[0].id
        await _save(view.bot, guild.id)

        await interaction.response.edit_message(
            embed=_info_embed(f"Canal de logs definido para {self.values[0].mention}.", title="Canal de Logs"),
            view=None,
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _CanalDeLogsView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_LogChannelSelect())


class _BtnCanalDeLogs(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = _CanalDeLogsView(self._bot, self._owner_id, self._module_slug)
        await interaction.response.send_message(
            embed=_info_embed("Selecione o canal onde os registos de bloqueio serao enviados:", title="Canal de Logs"),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Botao: Listar Canais (mostra e permite remover)
# ===========================================================================

def _build_lista_canais_embed(guild: discord.Guild, cfg: dict) -> discord.Embed:
    canais = cfg.get("canais_permitidos", [])
    embed = discord.Embed(title="Canais Permitidos", color=0x8B5CF6)
    if not canais:
        embed.description = "Nenhum canal permitido configurado."
        return embed
    lines = []
    for ch_id in canais:
        ch = guild.get_channel(ch_id)
        lines.append(ch.mention if ch else f"Canal removido ({ch_id})")
    embed.description = "\n".join(lines)
    return embed


class _RemoverCanalSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild, canais: list[int]):
        options = []
        for ch_id in canais:
            ch = guild.get_channel(ch_id)
            label = f"#{ch.name}" if ch else f"Canal removido ({ch_id})"
            options.append(discord.SelectOption(label=label[:100], value=str(ch_id)))
        if not options:
            options = [discord.SelectOption(label="Nenhum canal", value="_none")]
        super().__init__(
            placeholder="Remover canal permitido...",
            options=options,
            disabled=(options[0].value == "_none"),
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ListarCanaisView = self.view
        if self.values[0] == "_none":
            await interaction.response.defer()
            return
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        canais = [c for c in cfg.get("canais_permitidos", []) if str(c) != self.values[0]]
        cfg["canais_permitidos"] = canais
        await _save(view.bot, guild.id)

        embed = _build_lista_canais_embed(guild, cfg)
        new_view = _ListarCanaisView(view.bot, view.owner_id, view.module_slug, guild, cfg)
        await interaction.response.edit_message(embed=embed, view=new_view)
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _ListarCanaisView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, guild: discord.Guild, cfg: dict):
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_RemoverCanalSelect(guild, cfg.get("canais_permitidos", [])))


class _BtnListarCanais(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Listar Canais", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        embed = _build_lista_canais_embed(guild, cfg)
        view = _ListarCanaisView(self._bot, self._owner_id, self._module_slug, guild, cfg)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ===========================================================================
# Botao: Resetar
# ===========================================================================

class _ResetConfirmButton(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Confirmar Reset", style=discord.ButtonStyle.danger, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        full_config[SECTION] = copy.deepcopy(DEFAULTS)
        await _save(self._bot, guild.id)

        await interaction.response.edit_message(
            embed=_info_embed("Configuracoes do bloqueio de comandos restauradas para o padrao."), view=None
        )
        await _refresh_panel_message(interaction, self._bot, self._owner_id, self._module_slug)


class _ResetCancelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(embed=_info_embed("Reset cancelado."), view=None)


class _BtnResetar(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Resetar", style=discord.ButtonStyle.danger, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = discord.ui.View(timeout=60)
        view.add_item(_ResetConfirmButton(self._bot, self._owner_id, self._module_slug))
        view.add_item(_ResetCancelButton())
        await interaction.response.send_message(
            embed=_info_embed(
                "Tem certeza que deseja restaurar as configuracoes deste modulo? "
                "Isso desativa o sistema e remove todos os canais permitidos e o canal de logs.",
                title="Resetar Bloqueio de Comandos",
                color=0xE74C3C,
            ),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Log de bloqueio
# ===========================================================================

async def _send_log(bot, guild: discord.Guild, interaction: discord.Interaction, comando: str) -> None:
    cfg = _cfg(bot, guild.id)
    channel_id = cfg.get("log_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if channel is None:
        return

    embed = discord.Embed(title="Comando Bloqueado", color=_COR_DESATIVADO)
    embed.add_field(name="Utilizador", value=f"{interaction.user.mention} ({interaction.user.id})", inline=False)
    embed.add_field(
        name="Canal",
        value=interaction.channel.mention if interaction.channel else "Desconhecido",
        inline=False,
    )
    embed.add_field(name="Comando", value=f"`/{comando}`", inline=False)
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    try:
        await channel.send(embed=embed)
    except discord.HTTPException:
        pass


# ===========================================================================
# Cog — aplica o bloqueio globalmente nos comandos de barra (app commands)
# ===========================================================================

class BloqueioComandosCog(commands.Cog):
    """Registra um check global na CommandTree que bloqueia slash commands
    fora dos canais permitidos, quando o sistema estiver ativado."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._previous_interaction_check = None
        self._installed_interaction_check = None

    async def cog_load(self) -> None:
        previous_check = self.bot.tree.interaction_check

        async def interaction_check(interaction: discord.Interaction) -> bool:
            if not await previous_check(interaction):
                return False
            return await self._global_check(interaction)

        self._previous_interaction_check = previous_check
        self._installed_interaction_check = interaction_check
        self.bot.tree.interaction_check = interaction_check  # type: ignore[method-assign]

    def cog_unload(self) -> None:
        if (
            self._previous_interaction_check is not None
            and self.bot.tree.interaction_check is self._installed_interaction_check
        ):
            self.bot.tree.interaction_check = self._previous_interaction_check  # type: ignore[method-assign]

    async def _global_check(self, interaction: discord.Interaction) -> bool:
        guild = interaction.guild
        if guild is None:
            return True

        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("ativado", False):
            return True

        # Administradores nunca ficam bloqueados, para evitar lock-out do
        # proprio painel de configuracao.
        if isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.administrator:
            return True

        permitidos = cfg.get("canais_permitidos", [])
        if interaction.channel_id in permitidos:
            return True

        comando = interaction.command.qualified_name if interaction.command else "desconhecido"
        try:
            await interaction.response.send_message(
                embed=_info_embed(
                    "Este comando nao pode ser usado neste canal.",
                    title="Comando Bloqueado",
                    color=_COR_DESATIVADO,
                ),
                ephemeral=True,
            )
        except discord.HTTPException:
            pass

        await _send_log(self.bot, guild, interaction, comando)
        return False


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(BloqueioComandosCog(bot))
