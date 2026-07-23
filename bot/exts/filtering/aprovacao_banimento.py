from __future__ import annotations

import copy
from datetime import datetime

import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.panels import SectionConfigView

# ===========================================================================
# Metadados do modulo
# ===========================================================================

MENU_INFO = {"name": "Aprovacao de Banimentos", "description": "Fluxo de aprovacao para banimentos"}

SECTION = "aprovacao_banimento"
TITLE = "Sistema de Aprovacao de Banimentos"
DESCRIPTION = (
    "Configure o canal de aprovacao de banimentos, os cargos permitidos "
    "(que poderao banir para analise) e os cargos de aprovacao (que poderao "
    "aprovar ou recusar o banimento)."
)

DEFAULTS: dict = {
    "ativado": False,
    "canal_aprovacao_id": None,
    "cargos_permitidos": [],   # list[int] - podem pedir banimento para analise
    "cargos_aprovacao": [],    # list[int] - podem aprovar/recusar
    "pendentes": {},           # message_id (str) -> {alvo_id, autor_id, motivo}
}

_COR_PAINEL = 0x8B5CF6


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
        return "Nao definido."
    ch = guild.get_channel(channel_id)
    return ch.mention if ch else "Canal removido."


def _fmt_cargos(guild: discord.Guild, cargos: list[int]) -> str:
    if not cargos:
        return "Nenhum cargo definido."
    mentions = []
    for role_id in cargos:
        role = guild.get_role(role_id)
        mentions.append(role.mention if role else f"Cargo removido ({role_id})")
    return " ".join(mentions)


def _member_has_any_role(member: discord.Member, role_ids: list[int]) -> bool:
    member_role_ids = {r.id for r in member.roles}
    return bool(member_role_ids.intersection(role_ids))


# ===========================================================================
# build_panel — embed principal (igual ao print anexado)
# ===========================================================================

async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = _cfg(bot, guild.id)
    ativado = cfg.get("ativado", False)
    canal_id = cfg.get("canal_aprovacao_id")
    cargos_permitidos = cfg.get("cargos_permitidos", [])
    cargos_aprovacao = cfg.get("cargos_aprovacao", [])

    embed = discord.Embed(color=_COR_PAINEL)
    embed.set_author(
        name=f"{guild.name} - Sistema de Aprovacao de Banimentos",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )

    status_emoji = "\U0001f7e2" if ativado else "\U0001f534"
    status_txt = "(Ativado)" if ativado else "(Desativado)"
    info_txt = (
        f"Status: {status_emoji} **{status_txt}**\n"
        f"Canal de Aprovacao: {_fmt_canal(guild, canal_id)}\n"
        f"Cargos Permitidos: {_fmt_cargos(guild, cargos_permitidos)}\n"
        f"Cargos de Aprovacao: {_fmt_cargos(guild, cargos_aprovacao)}"
    )
    embed.add_field(name="\u2139\ufe0f Informacoes", value=info_txt, inline=False)
    embed.add_field(name="\U0001f464 Observacoes", value=DESCRIPTION, inline=False)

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
        self.add_item(_BtnConfigurarCargos(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnConfigurarCanal(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnResetar(self.bot, self.owner_id, self.module_slug))

        for item in to_keep:
            if type(item).__name__ == "HomeButton":
                self.add_item(item)


async def _refresh_panel_message(interaction: discord.Interaction, bot, owner_id: int, module_slug: str) -> None:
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
# Botao: Configurar Cargos (permitidos + aprovacao)
# ===========================================================================

class _CargosPermitidosSelect(discord.ui.RoleSelect):
    def __init__(self, cfg: dict):
        super().__init__(
            placeholder="Cargos Permitidos (podem pedir banimento p/ analise)...",
            min_values=0,
            max_values=25,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ConfigurarCargosView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        await interaction.response.defer()
        view.cargos_permitidos = [r.id for r in self.values]


class _CargosAprovacaoSelect(discord.ui.RoleSelect):
    def __init__(self, cfg: dict):
        super().__init__(
            placeholder="Cargos de Aprovacao (podem aprovar/recusar)...",
            min_values=0,
            max_values=25,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ConfigurarCargosView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        await interaction.response.defer()
        view.cargos_aprovacao = [r.id for r in self.values]


class _ConfirmarCargosButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ConfigurarCargosView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        if view.cargos_permitidos is not None:
            cfg["cargos_permitidos"] = view.cargos_permitidos
        if view.cargos_aprovacao is not None:
            cfg["cargos_aprovacao"] = view.cargos_aprovacao
        await _save(view.bot, guild.id)

        await interaction.response.edit_message(
            embed=_info_embed("Cargos atualizados com sucesso!", title="Configurar Cargos"), view=None
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _ConfigurarCargosView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict):
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.cargos_permitidos: list[int] | None = None
        self.cargos_aprovacao: list[int] | None = None
        self.add_item(_CargosPermitidosSelect(cfg))
        self.add_item(_CargosAprovacaoSelect(cfg))
        self.add_item(_ConfirmarCargosButton())


class _BtnConfigurarCargos(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Configurar Cargos", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        view = _ConfigurarCargosView(self._bot, self._owner_id, self._module_slug, cfg)
        await interaction.response.send_message(
            embed=_info_embed(
                "Selecione os cargos permitidos e os cargos de aprovacao e depois clique em Confirmar:",
                title="Configurar Cargos",
            ),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Botao: Configurar Canal
# ===========================================================================

class _CanalAprovacaoSelect(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(
            placeholder="Selecione o canal de aprovacao...",
            channel_types=[discord.ChannelType.text],
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ConfigurarCanalView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        cfg["canal_aprovacao_id"] = self.values[0].id
        await _save(view.bot, guild.id)

        await interaction.response.edit_message(
            embed=_info_embed(f"Canal de aprovacao definido para {self.values[0].mention}.", title="Configurar Canal"),
            view=None,
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _ConfigurarCanalView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_CanalAprovacaoSelect())


class _BtnConfigurarCanal(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Configurar Canal", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = _ConfigurarCanalView(self._bot, self._owner_id, self._module_slug)
        await interaction.response.send_message(
            embed=_info_embed("Selecione o canal onde os pedidos de banimento serao enviados para analise:", title="Configurar Canal"),
            view=view,
            ephemeral=True,
        )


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
            embed=_info_embed("Configuracoes do sistema de aprovacao de banimentos restauradas para o padrao."),
            view=None,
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
                "Isso desativa o sistema e remove o canal e os cargos configurados.",
                title="Resetar Aprovacao de Banimentos",
                color=0xE74C3C,
            ),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Fluxo de pedido de banimento
# ===========================================================================

def _build_pedido_embed(
    guild: discord.Guild,
    autor: discord.Member,
    alvo: discord.abc.User,
    motivo: str,
    status: str = "pendente",
) -> discord.Embed:
    cor_status = {"pendente": 0xF1C40F, "aprovado": 0x57F287, "recusado": 0xED4245}
    embed = discord.Embed(title="Pedido de Banimento para Analise", color=cor_status.get(status, 0xF1C40F))
    embed.add_field(name="Membro a banir", value=f"{alvo.mention} ({alvo.id})", inline=False)
    embed.add_field(name="Solicitado por", value=f"{autor.mention} ({autor.id})", inline=False)
    embed.add_field(name="Motivo", value=motivo or "Nao informado", inline=False)
    status_labels = {"pendente": "\u23f3 Pendente", "aprovado": "\u2705 Aprovado", "recusado": "\u274c Recusado"}
    embed.add_field(name="Status", value=status_labels.get(status, status), inline=False)
    if isinstance(alvo, (discord.Member, discord.User)):
        embed.set_thumbnail(url=alvo.display_avatar.url)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else discord.Embed.Empty)
    return embed


class _PedidoBanimentoView(discord.ui.View):
    """View persistente anexada a cada pedido de banimento enviado no canal de aprovacao."""

    def __init__(self, bot, guild_id: int, alvo_id: int, autor_id: int, motivo: str):
        super().__init__(timeout=None)
        self.bot = bot
        self.guild_id = guild_id
        self.alvo_id = alvo_id
        self.autor_id = autor_id
        self.motivo = motivo

    async def _pode_aprovar(self, interaction: discord.Interaction) -> bool:
        cfg = _cfg(self.bot, self.guild_id)
        cargos_aprovacao = cfg.get("cargos_aprovacao", [])
        if not isinstance(interaction.user, discord.Member):
            return False
        if interaction.user.guild_permissions.administrator:
            return True
        return _member_has_any_role(interaction.user, cargos_aprovacao)

    @discord.ui.button(label="Aprovar", style=discord.ButtonStyle.success, custom_id="aprovacao_ban:aprovar")
    async def aprovar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._pode_aprovar(interaction):
            await interaction.response.send_message(
                embed=_info_embed("Voce nao tem permissao para aprovar pedidos de banimento."), ephemeral=True
            )
            return

        guild = interaction.guild
        alvo = guild.get_member(self.alvo_id) or discord.Object(id=self.alvo_id)
        autor = guild.get_member(self.autor_id)

        try:
            await guild.ban(alvo, reason=f"Aprovado por {interaction.user} | Motivo: {self.motivo}")
        except discord.HTTPException:
            await interaction.response.send_message(
                embed=_info_embed("Nao foi possivel banir o membro. Verifique as permissoes do bot."), ephemeral=True
            )
            return

        for item in self.children:
            item.disabled = True

        embed = _build_pedido_embed(guild, autor or interaction.user, alvo, self.motivo, status="aprovado")
        embed.add_field(name="Aprovado por", value=interaction.user.mention, inline=False)
        await interaction.response.edit_message(embed=embed, view=self)

        cfg = _cfg(self.bot, self.guild_id)
        cfg.get("pendentes", {}).pop(str(interaction.message.id), None)
        await _save(self.bot, self.guild_id)

    @discord.ui.button(label="Recusar", style=discord.ButtonStyle.danger, custom_id="aprovacao_ban:recusar")
    async def recusar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._pode_aprovar(interaction):
            await interaction.response.send_message(
                embed=_info_embed("Voce nao tem permissao para recusar pedidos de banimento."), ephemeral=True
            )
            return

        guild = interaction.guild
        alvo = guild.get_member(self.alvo_id)
        autor = guild.get_member(self.autor_id)

        for item in self.children:
            item.disabled = True

        embed = _build_pedido_embed(
            guild, autor or interaction.user, alvo or discord.Object(id=self.alvo_id), self.motivo, status="recusado"
        )
        embed.add_field(name="Recusado por", value=interaction.user.mention, inline=False)
        await interaction.response.edit_message(embed=embed, view=self)

        cfg = _cfg(self.bot, self.guild_id)
        cfg.get("pendentes", {}).pop(str(interaction.message.id), None)
        await _save(self.bot, self.guild_id)


# ===========================================================================
# Cog — comando de pedido de banimento + reconstrucao das views persistentes
# ===========================================================================

class AprovacaoBanimentoCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.tree.add_command(self.banir_analise)

    def cog_unload(self) -> None:
        try:
            self.bot.tree.remove_command(self.banir_analise.name)
        except Exception:
            pass

    @app_commands.command(name="banir-analise", description="Envia um pedido de banimento para analise")
    @app_commands.describe(membro="Membro a ser banido", motivo="Motivo do banimento")
    async def banir_analise(
        self,
        interaction: discord.Interaction,
        membro: discord.Member,
        motivo: str = "Nao informado",
    ) -> None:
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                embed=_info_embed("Este comando so pode ser usado num servidor."), ephemeral=True
            )
            return

        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("ativado", False):
            await interaction.response.send_message(
                embed=_info_embed("O sistema de aprovacao de banimentos esta desativado."), ephemeral=True
            )
            return

        cargos_permitidos = cfg.get("cargos_permitidos", [])
        is_admin = isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.administrator
        if not is_admin and not _member_has_any_role(interaction.user, cargos_permitidos):
            await interaction.response.send_message(
                embed=_info_embed("Voce nao tem um cargo permitido para pedir banimentos."), ephemeral=True
            )
            return

        canal_id = cfg.get("canal_aprovacao_id")
        canal = guild.get_channel(canal_id) if canal_id else None
        if canal is None:
            await interaction.response.send_message(
                embed=_info_embed("Nenhum canal de aprovacao configurado. Use 'Configurar Canal' no painel."),
                ephemeral=True,
            )
            return

        embed = _build_pedido_embed(guild, interaction.user, membro, motivo, status="pendente")
        view = _PedidoBanimentoView(self.bot, guild.id, membro.id, interaction.user.id, motivo)

        try:
            msg = await canal.send(embed=embed, view=view)
        except discord.HTTPException:
            await interaction.response.send_message(
                embed=_info_embed("Nao foi possivel enviar o pedido para o canal de aprovacao."), ephemeral=True
            )
            return

        cfg.setdefault("pendentes", {})[str(msg.id)] = {
            "alvo_id": membro.id,
            "autor_id": interaction.user.id,
            "motivo": motivo,
        }
        await _save(self.bot, guild.id)

        await interaction.response.send_message(
            embed=_info_embed(f"Pedido de banimento enviado para analise em {canal.mention}."), ephemeral=True
        )


async def setup(bot: commands.Bot) -> None:
    cog = AprovacaoBanimentoCog(bot)
    await bot.add_cog(cog)
    # Reanexa as views persistentes dos pedidos ainda pendentes apos um restart.
    for guild in bot.guilds:
        cfg = _cfg(bot, guild.id)
        for _msg_id, dados in cfg.get("pendentes", {}).items():
            view = _PedidoBanimentoView(
                bot, guild.id, dados.get("alvo_id"), dados.get("autor_id"), dados.get("motivo", "")
            )
            bot.add_view(view)
