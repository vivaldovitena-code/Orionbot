from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView

# ===========================================================================
# Metadados do modulo
# ===========================================================================

MENU_INFO = {"name": "Blacklist", "description": "Aplica uma acao automatica a usuarios na blacklist"}

SECTION = "blacklist"
TITLE = "Blacklist"
DESCRIPTION = "Configure o sistema e defina quem pode usar a blacklist e qual acao sera aplicada."

DEFAULTS: dict = {
    "ativado": False,
    "cargos_permitidos": [],   # list[int] - podem gerenciar a blacklist
    "acao": "kick",            # kick | ban | mute
    "log_channel_id": None,
    "usuarios": {},            # user_id (str) -> {"motivo": str, "adicionado_por": int, "timestamp": int}
}

_ACOES = {"kick": "Expulsar", "ban": "Banir", "mute": "Mutar"}
_COR_PAINEL = 0x8B5CF6
_MUTE_DURATION = timedelta(days=28)  # maximo permitido pelo Discord para timeout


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


def _info_embed(text: str, *, title: str | None = None, color: int = _COR_PAINEL) -> discord.Embed:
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


def _fmt_cargos(guild: discord.Guild, cargos: list[int]) -> str:
    if not cargos:
        return "`Nao definido`"
    mentions = []
    for role_id in cargos:
        role = guild.get_role(role_id)
        mentions.append(role.mention if role else f"Cargo removido ({role_id})")
    return " ".join(mentions)


def _member_has_any_role(member: discord.Member, role_ids: list[int]) -> bool:
    member_role_ids = {r.id for r in member.roles}
    return bool(member_role_ids.intersection(role_ids))


def _pode_gerenciar(interaction: discord.Interaction, cfg: dict) -> bool:
    user = interaction.user
    if isinstance(user, discord.Member) and user.guild_permissions.administrator:
        return True
    if isinstance(user, discord.Member):
        return _member_has_any_role(user, cfg.get("cargos_permitidos", []))
    return False


# ===========================================================================
# build_panel — embed principal (igual ao print anexado)
# ===========================================================================

async def build_panel(
    guild: discord.Guild,
    bot,
    config: dict,
    *,
    admin: discord.abc.User | None = None,
) -> discord.Embed:
    cfg = _cfg(bot, guild.id)
    ativado = cfg.get("ativado", False)
    cargos_permitidos = cfg.get("cargos_permitidos", [])
    acao = cfg.get("acao", "kick")
    log_channel_id = cfg.get("log_channel_id")

    embed = discord.Embed(color=_COR_PAINEL)
    embed.set_author(
        name=f"Blacklist - {guild.name}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )

    if admin is not None:
        embed.add_field(
            name="\U0001f6e1\ufe0f Administrador",
            value=f"{admin.mention}\n`({admin.id})`",
            inline=False,
        )

    status_emoji = "\U0001f7e2" if ativado else "\U0001f534"
    status_txt = "(Ativado)" if ativado else "(Desativado)"
    info_txt = f"Status: {status_emoji} **{status_txt}**\nCanal de Logs: {_fmt_canal(guild, log_channel_id)}"
    embed.add_field(name="\u2139\ufe0f Informacoes", value=info_txt, inline=False)

    protecao_txt = (
        f"Cargos Permitidos: {_fmt_cargos(guild, cargos_permitidos)}\n"
        f"Acao: `{_ACOES.get(acao, acao)}`"
    )
    embed.add_field(name="\u2139\ufe0f Protecao", value=protecao_txt, inline=False)

    embed.add_field(name="\u2139\ufe0f Observacoes", value=DESCRIPTION, inline=False)

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    embed.set_footer(
        text=f"{guild.name} \u00a9 \u2022 Hoje as {datetime.now().strftime('%H:%M')}",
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
        self.add_item(_BtnCargosPermitidos(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnAcao(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnCanalDeLogs(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnListarUsuarios(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnListarConfiguracoes(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnResetar(self.bot, self.owner_id, self.module_slug))

        for item in to_keep:
            if type(item).__name__ == "HomeButton":
                self.add_item(item)


async def _refresh_panel_message(interaction: discord.Interaction, bot, owner_id: int, module_slug: str) -> None:
    try:
        guild = interaction.guild
        full_config = bot.get_guild_config(guild.id)
        original = interaction.message
        admin = None
        if original is not None and original.embeds:
            admin = owner_id and guild.get_member(owner_id)
        embed = await build_panel(guild, bot, full_config, admin=admin)
        view = ConfigView(bot, owner_id, module_slug)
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

        embed = await build_panel(guild, self._bot, self._bot.get_guild_config(guild.id), admin=interaction.user)
        view = ConfigView(self._bot, self._owner_id, self._module_slug)
        await interaction.response.edit_message(embed=embed, view=view)


# ===========================================================================
# Botao: Cargos Permitidos
# ===========================================================================

class _CargosPermitidosSelect(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(placeholder="Selecione os cargos permitidos...", min_values=0, max_values=25, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _CargosPermitidosView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        cfg["cargos_permitidos"] = [r.id for r in self.values]
        await _save(view.bot, guild.id)

        await interaction.response.edit_message(
            embed=_info_embed("Cargos permitidos atualizados com sucesso!", title="Cargos Permitidos"), view=None
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _CargosPermitidosView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_CargosPermitidosSelect())


class _BtnCargosPermitidos(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Cargos Permitidos", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = _CargosPermitidosView(self._bot, self._owner_id, self._module_slug)
        await interaction.response.send_message(
            embed=_info_embed("Selecione os cargos que poderao gerenciar a blacklist:", title="Cargos Permitidos"),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Botao: Acao (Expulsar / Banir / Mutar)
# ===========================================================================

class _AcaoSelect(discord.ui.Select):
    def __init__(self, cfg: dict):
        atual = cfg.get("acao", "kick")
        options = [
            discord.SelectOption(label="Expulsar", value="kick", description="Kick imediato ao entrar", default=atual == "kick"),
            discord.SelectOption(label="Banir", value="ban", description="Ban imediato ao entrar", default=atual == "ban"),
            discord.SelectOption(label="Mutar", value="mute", description="Timeout de 28 dias ao entrar", default=atual == "mute"),
        ]
        super().__init__(placeholder="Escolha a acao aplicada...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _AcaoView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        cfg["acao"] = self.values[0]
        await _save(view.bot, guild.id)

        await interaction.response.edit_message(
            embed=_info_embed(f"Acao definida para **{_ACOES[self.values[0]]}**.", title="Acao"), view=None
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _AcaoView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_AcaoSelect(cfg))


class _BtnAcao(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Acao", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        view = _AcaoView(self._bot, self._owner_id, self._module_slug, cfg)
        await interaction.response.send_message(
            embed=_info_embed(
                "Escolha a acao que sera aplicada automaticamente quando um usuario da blacklist entrar no servidor:",
                title="Acao",
            ),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Botao: Canal de Logs
# ===========================================================================

class _LogChannelSelect(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(placeholder="Selecione o canal de logs...", channel_types=[discord.ChannelType.text], row=0)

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
            embed=_info_embed("Selecione o canal onde as acoes da blacklist serao registadas:", title="Canal de Logs"),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Botao: Listar Usuarios (adicionar / remover)
# ===========================================================================

def _build_usuarios_embed(guild: discord.Guild, cfg: dict) -> discord.Embed:
    usuarios = cfg.get("usuarios", {})
    embed = discord.Embed(title="Usuarios na Blacklist", color=_COR_PAINEL)
    if not usuarios:
        embed.description = "Nenhum usuario na blacklist."
        return embed
    lines = []
    for user_id, dados in list(usuarios.items())[:25]:
        motivo = dados.get("motivo", "Nao informado")
        lines.append(f"<@{user_id}> (`{user_id}`) - {motivo}")
    embed.description = "\n".join(lines)
    if len(usuarios) > 25:
        embed.set_footer(text=f"Mostrando 25 de {len(usuarios)} usuarios.")
    return embed


class _AdicionarUsuarioSelect(discord.ui.UserSelect):
    def __init__(self):
        super().__init__(placeholder="Adicionar usuario a blacklist...", row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ListaUsuariosView = self.view
        if not _pode_gerenciar(interaction, _cfg(view.bot, view.guild.id)):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        await interaction.response.send_modal(_MotivoModal(view, self.values[0]))


class _MotivoModal(discord.ui.Modal, title="Adicionar a Blacklist"):
    motivo = discord.ui.TextInput(
        label="Motivo", style=discord.TextStyle.paragraph, required=False, max_length=200, placeholder="Opcional"
    )

    def __init__(self, view: "_ListaUsuariosView", alvo: discord.User):
        super().__init__()
        self._view = view
        self._alvo = alvo

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self._view.bot, self._view.guild.id)
        cfg.setdefault("usuarios", {})[str(self._alvo.id)] = {
            "motivo": self.motivo.value.strip() or "Nao informado",
            "adicionado_por": interaction.user.id,
            "timestamp": int(datetime.now(timezone.utc).timestamp()),
        }
        await _save(self._view.bot, self._view.guild.id)

        embed = _build_usuarios_embed(self._view.guild, cfg)
        new_view = _ListaUsuariosView(self._view.bot, self._view.owner_id, self._view.module_slug, self._view.guild, cfg)
        await interaction.response.edit_message(embed=embed, view=new_view)
        await _refresh_panel_message(interaction, self._view.bot, self._view.owner_id, self._view.module_slug)


class _RemoverUsuarioSelect(discord.ui.Select):
    def __init__(self, usuarios: dict, row: int):
        options = []
        for user_id in list(usuarios.keys())[:25]:
            options.append(discord.SelectOption(label=f"ID: {user_id}", value=user_id))
        if not options:
            options = [discord.SelectOption(label="Nenhum usuario", value="_none")]
        super().__init__(
            placeholder="Remover usuario da blacklist...",
            options=options,
            disabled=(options[0].value == "_none"),
            row=row,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ListaUsuariosView = self.view
        if self.values[0] == "_none":
            await interaction.response.defer()
            return
        if not _pode_gerenciar(interaction, _cfg(view.bot, view.guild.id)):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        cfg = _cfg(view.bot, view.guild.id)
        cfg.get("usuarios", {}).pop(self.values[0], None)
        await _save(view.bot, view.guild.id)

        embed = _build_usuarios_embed(view.guild, cfg)
        new_view = _ListaUsuariosView(view.bot, view.owner_id, view.module_slug, view.guild, cfg)
        await interaction.response.edit_message(embed=embed, view=new_view)
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _ListaUsuariosView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, guild: discord.Guild, cfg: dict):
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild = guild
        self.add_item(_AdicionarUsuarioSelect())
        self.add_item(_RemoverUsuarioSelect(cfg.get("usuarios", {}), row=1))


class _BtnListarUsuarios(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Listar Usuarios", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        embed = _build_usuarios_embed(guild, cfg)
        view = _ListaUsuariosView(self._bot, self._owner_id, self._module_slug, guild, cfg)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ===========================================================================
# Botao: Listar Configuracoes
# ===========================================================================

class _BtnListarConfiguracoes(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Listar Configuracoes", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)

        embed = discord.Embed(title="Configuracoes Atuais da Blacklist", color=_COR_PAINEL)
        embed.add_field(
            name="Status",
            value="\U0001f7e2 Ativado" if cfg.get("ativado") else "\U0001f534 Desativado",
            inline=False,
        )
        embed.add_field(name="Acao", value=_ACOES.get(cfg.get("acao", "kick")), inline=False)
        embed.add_field(name="Cargos Permitidos", value=_fmt_cargos(guild, cfg.get("cargos_permitidos", [])), inline=False)
        embed.add_field(name="Canal de Logs", value=_fmt_canal(guild, cfg.get("log_channel_id")), inline=False)
        embed.add_field(name="Usuarios na Blacklist", value=str(len(cfg.get("usuarios", {}))), inline=False)

        await interaction.response.send_message(embed=embed, ephemeral=True)


# ===========================================================================
# Botao: Resetar Configuracoes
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
            embed=_info_embed("Configuracoes da blacklist restauradas para o padrao."), view=None
        )
        await _refresh_panel_message(interaction, self._bot, self._owner_id, self._module_slug)


class _ResetCancelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(embed=_info_embed("Reset cancelado."), view=None)


class _BtnResetar(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=1)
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
                "Isso desativa a blacklist e remove cargos, canal, acao e usuarios configurados.",
                title="Resetar Blacklist",
                color=0xE74C3C,
            ),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Log de acao aplicada
# ===========================================================================

async def _send_log(bot, guild: discord.Guild, member: discord.abc.User, acao: str, motivo: str) -> None:
    cfg = _cfg(bot, guild.id)
    channel_id = cfg.get("log_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if channel is None:
        return

    embed = discord.Embed(title="Blacklist - Acao Aplicada", color=_COR_PAINEL)
    embed.add_field(name="Usuario", value=f"{member.mention} ({member.id})", inline=False)
    embed.add_field(name="Acao", value=_ACOES.get(acao, acao), inline=False)
    embed.add_field(name="Motivo", value=motivo or "Nao informado", inline=False)
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else discord.Embed.Empty)

    try:
        await channel.send(embed=embed)
    except discord.HTTPException:
        pass


# ===========================================================================
# Cog — aplica a acao automaticamente quando um membro na blacklist entra
# ===========================================================================

class BlacklistCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        guild = member.guild
        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("ativado", False):
            return

        entrada = cfg.get("usuarios", {}).get(str(member.id))
        if entrada is None:
            return

        acao = cfg.get("acao", "kick")
        motivo = entrada.get("motivo", "Usuario na blacklist")

        try:
            if acao == "kick":
                await member.kick(reason=f"Blacklist: {motivo}")
            elif acao == "ban":
                await member.ban(reason=f"Blacklist: {motivo}")
            elif acao == "mute":
                until = discord.utils.utcnow() + _MUTE_DURATION
                await member.timeout(until, reason=f"Blacklist: {motivo}")
        except discord.HTTPException:
            pass

        await _send_log(self.bot, guild, member, acao, motivo)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(BlacklistCog(bot))