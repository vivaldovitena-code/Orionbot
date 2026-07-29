"""
config_ban_aprovacao.py - Sistema de Aprovacao de Banimentos (OrionBot)

IMPORTANTE — sobre o !ban ja existente no bot:
Este modulo NAO regista um novo comando "!ban" (isso quebraria o bot, porque o
discord.py nao permite dois comandos com o mesmo nome registados ao mesmo
tempo — daria `CommandRegistrationError: Command ban is already registered`).

Em vez disso, este modulo faz um "patch" cirurgico no callback do comando
!ban ja existente (seja qual for o modulo que o registou):
  - Se o sistema de aprovacao estiver DESATIVADO, ou o autor nao tiver um
    cargo permitido, o !ban original continua a funcionar exatamente como
    antes (nada muda).
  - Se estiver ATIVADO e o autor tiver um cargo permitido, o comportamento
    original e substituido pelo fluxo de solicitacao/aprovacao abaixo, e o
    !ban original NAO executa (ninguem e banido diretamente).

O callback original e guardado e restaurado em cog_unload(), para o bot
poder recarregar este modulo sem duplicar o patch nem perder o !ban original.
"""
from __future__ import annotations

import copy
import logging
import re
import secrets
from datetime import datetime

import discord
from discord.ext import commands

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------
MENU_INFO = {
    "name": "Aprovacao de Banimentos",
    "description": "Banimentos passam por analise antes de serem executados.",
}

SECTION     = "ban_aprovacao"
TITLE       = "Sistema de Aprovacao de Banimentos"
DESCRIPTION = (
    "Configure o canal de aprovacao de banimentos, os cargos permitidos "
    "(que poderao banir para analise) e os cargos de aprovacao (que poderao "
    "aprovar ou recusar o banimento)."
)

DEFAULTS: dict = {
    "ativado":            False,
    "canal_aprovacao_id": None,
    "cargos_permitidos":  [],   # list[int] - podem usar !ban para pedir analise
    "cargos_aprovacao":   [],   # list[int] - podem aprovar/recusar
    "pendentes":          {},   # request_id (str) -> dados da solicitacao
}

_COR_PAINEL = 0x8B5CF6
_MENTION_RE = re.compile(r"<@!?(\d+)>")


# ---------------------------------------------------------------------------
# Helpers de config (padrao OrionBot: bot.get_config_section / save_guild_config)
# ---------------------------------------------------------------------------

def _cfg(bot, guild_id: int) -> dict:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = copy.deepcopy(value)
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot) -> None:
    bot.save_guild_config()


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


# ---------------------------------------------------------------------------
# build_panel — embed principal (igual ao print 1)
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot, config, owner_id: int | None = None):
    cfg = _cfg(bot, guild.id)
    ativado           = cfg.get("ativado", False)
    canal_id          = cfg.get("canal_aprovacao_id")
    cargos_permitidos = cfg.get("cargos_permitidos", [])
    cargos_aprovacao  = cfg.get("cargos_aprovacao", [])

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

    view = ConfigView(bot, owner_id or 0, guild)
    return embed, view


# ---------------------------------------------------------------------------
# ConfigView principal
# ---------------------------------------------------------------------------

class ConfigView(discord.ui.View):
    def __init__(self, bot, owner_id: int, guild: discord.Guild) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self._setup_items()

    def _setup_items(self) -> None:
        self.clear_items()
        cfg = _cfg(self.bot, self.guild.id)
        self.add_item(_BtnVoltar())
        self.add_item(_BtnToggleAtivo(self.bot, self.owner_id, cfg))
        self.add_item(_BtnConfigurarCargos(self.bot, self.owner_id))
        self.add_item(_BtnConfigurarCanal(self.bot, self.owner_id))
        self.add_item(_BtnResetar(self.bot, self.owner_id))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id


async def _refresh_panel_message(interaction: discord.Interaction, bot, owner_id: int) -> None:
    try:
        guild = interaction.guild
        embed, view = await build_panel(guild, bot, None, owner_id)
        original = interaction.message
        if original is not None and original.author.id == bot.user.id:
            await original.edit(embed=embed, view=view)
    except Exception:
        log.exception("Falha ao atualizar o painel de aprovacao de banimentos")


class _BtnVoltar(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        if hasattr(interaction.client, "open_module_menu"):
            await interaction.client.open_module_menu(interaction)
        else:
            await interaction.response.defer()
            try:
                await interaction.message.delete()
            except discord.HTTPException:
                pass


# ---------------------------------------------------------------------------
# Botao: Ativar / Desativar
# ---------------------------------------------------------------------------

class _BtnToggleAtivo(discord.ui.Button):
    def __init__(self, bot, owner_id: int, cfg: dict):
        ativado = cfg.get("ativado", False)
        super().__init__(
            label="Desativar" if ativado else "Ativar",
            style=discord.ButtonStyle.danger if ativado else discord.ButtonStyle.success,
            row=0,
        )
        self._bot = bot
        self._owner_id = owner_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        cfg["ativado"] = not cfg.get("ativado", False)
        _save(self._bot)

        embed, view = await build_panel(guild, self._bot, None, self._owner_id)
        await interaction.response.edit_message(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Botao: Configurar Cargos (permitidos + aprovacao)
# ---------------------------------------------------------------------------

class _CargosPermitidosSelect(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(placeholder="Cargos Permitidos (podem pedir banimento p/ analise)...", min_values=0, max_values=25, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ConfigurarCargosView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        await interaction.response.defer()
        view.cargos_permitidos = [r.id for r in self.values]


class _CargosAprovacaoSelect(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(placeholder="Cargos de Aprovacao (podem aprovar/recusar)...", min_values=0, max_values=25, row=1)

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
        _save(view.bot)

        await interaction.response.edit_message(
            embed=_info_embed("Cargos atualizados com sucesso!", title="Configurar Cargos"), view=None
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id)


class _ConfigurarCargosView(discord.ui.View):
    def __init__(self, bot, owner_id: int):
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.cargos_permitidos: list[int] | None = None
        self.cargos_aprovacao: list[int] | None = None
        self.add_item(_CargosPermitidosSelect())
        self.add_item(_CargosAprovacaoSelect())
        self.add_item(_ConfirmarCargosButton())


class _BtnConfigurarCargos(discord.ui.Button):
    def __init__(self, bot, owner_id: int):
        super().__init__(label="Configurar Cargos", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot
        self._owner_id = owner_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = _ConfigurarCargosView(self._bot, self._owner_id)
        await interaction.response.send_message(
            embed=_info_embed(
                "Selecione os cargos permitidos e os cargos de aprovacao e depois clique em Confirmar:",
                title="Configurar Cargos",
            ),
            view=view,
            ephemeral=True,
        )


# ---------------------------------------------------------------------------
# Botao: Configurar Canal
# ---------------------------------------------------------------------------

class _CanalAprovacaoSelect(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(placeholder="Selecione o canal de aprovacao...", channel_types=[discord.ChannelType.text], row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ConfigurarCanalView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        cfg["canal_aprovacao_id"] = self.values[0].id
        _save(view.bot)

        await interaction.response.edit_message(
            embed=_info_embed(f"Canal de aprovacao definido para {self.values[0].mention}.", title="Configurar Canal"),
            view=None,
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id)


class _ConfigurarCanalView(discord.ui.View):
    def __init__(self, bot, owner_id: int):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.add_item(_CanalAprovacaoSelect())


class _BtnConfigurarCanal(discord.ui.Button):
    def __init__(self, bot, owner_id: int):
        super().__init__(label="Configurar Canal", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot
        self._owner_id = owner_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = _ConfigurarCanalView(self._bot, self._owner_id)
        await interaction.response.send_message(
            embed=_info_embed("Selecione o canal onde os pedidos de banimento serao enviados para analise:", title="Configurar Canal"),
            view=view,
            ephemeral=True,
        )


# ---------------------------------------------------------------------------
# Botao: Resetar Configuracoes
# ---------------------------------------------------------------------------

class _ResetConfirmButton(discord.ui.Button):
    def __init__(self, bot, owner_id: int):
        super().__init__(label="Confirmar Reset", style=discord.ButtonStyle.danger, row=0)
        self._bot = bot
        self._owner_id = owner_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        section = self._bot.get_config_section(guild.id, SECTION)
        section.clear()
        section.update(copy.deepcopy(DEFAULTS))
        _save(self._bot)

        await interaction.response.edit_message(
            embed=_info_embed("Configuracoes do sistema de aprovacao de banimentos restauradas para o padrao."),
            view=None,
        )
        await _refresh_panel_message(interaction, self._bot, self._owner_id)


class _ResetCancelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(embed=_info_embed("Reset cancelado."), view=None)


class _BtnResetar(discord.ui.Button):
    def __init__(self, bot, owner_id: int):
        super().__init__(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=1)
        self._bot = bot
        self._owner_id = owner_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = discord.ui.View(timeout=60)
        view.add_item(_ResetConfirmButton(self._bot, self._owner_id))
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


# ---------------------------------------------------------------------------
# Parsing do "!ban {user} {motivo}" a partir do conteudo cru da mensagem
# ---------------------------------------------------------------------------

def _parse_ban_args(ctx: commands.Context) -> tuple[discord.Member | None, str]:
    content = ctx.message.content
    prefix = ctx.prefix or ""
    body = content[len(prefix):].strip() if content.startswith(prefix) else content.strip()
    partes = body.split(maxsplit=1)
    resto = partes[1].strip() if len(partes) > 1 else ""

    membro: discord.Member | None = None
    motivo = ""

    match = _MENTION_RE.match(resto)
    if match:
        membro = ctx.guild.get_member(int(match.group(1)))
        motivo = resto[match.end():].strip()
    else:
        tokens = resto.split(maxsplit=1)
        if tokens and tokens[0].isdigit():
            membro = ctx.guild.get_member(int(tokens[0]))
            motivo = tokens[1].strip() if len(tokens) > 1 else ""
        elif tokens:
            motivo = resto  # nao conseguiu identificar um alvo

    if not motivo:
        motivo = "Nenhum motivo inserido."

    return membro, motivo


# ---------------------------------------------------------------------------
# Embeds do fluxo de aprovacao (igual aos prints 2 e 3)
# ---------------------------------------------------------------------------

def _build_solicitacao_embed(
    guild: discord.Guild,
    alvo: discord.abc.User,
    autor: discord.Member,
    motivo: str,
    request_id: str,
) -> discord.Embed:
    embed = discord.Embed(
        description="Uma solicitacao de banimento foi enviada para analise.",
        color=_COR_PAINEL,
    )
    embed.set_author(
        name=f"{guild.name} \u2013 Ban em analise",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.add_field(name="Usuario alvo", value=f"{alvo.mention} ({alvo.id})", inline=False)
    embed.add_field(name="Solicitado por", value=f"{autor.mention} ({autor.id})", inline=False)
    embed.add_field(name="Motivo:", value=f"`{motivo}`", inline=False)
    embed.set_footer(text=f"ID da solicitacao: {request_id}")
    embed.timestamp = discord.utils.utcnow()
    return embed


def _build_dm_decisao_embed(
    guild: discord.Guild,
    alvo: discord.abc.User,
    decisor: discord.Member,
    motivo_ban: str,
    *,
    aprovado: bool,
    motivo_recusa: str | None = None,
) -> discord.Embed:
    if aprovado:
        descricao = f"Seu banimento para {alvo.mention} foi aprovado."
    else:
        descricao = f"Seu banimento para {alvo.mention} foi recusado."

    embed = discord.Embed(description=descricao, color=_COR_PAINEL)
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.add_field(
        name="Aprovado por" if aprovado else "Recusado por",
        value=f"{decisor.mention} ({decisor.id})",
        inline=False,
    )
    embed.add_field(name="Motivo do Banimento:", value=f"`{motivo_ban}`", inline=False)
    if not aprovado:
        embed.add_field(name="Motivo da Recusa:", value=f"`{motivo_recusa}`", inline=False)
    embed.timestamp = discord.utils.utcnow()
    return embed


class _RecusaModal(discord.ui.Modal, title="Recusar Banimento"):
    motivo_recusa = discord.ui.TextInput(
        label="Motivo da recusa", style=discord.TextStyle.paragraph,
        required=True, max_length=300, placeholder="Explique por que o banimento nao sera aprovado",
    )

    def __init__(self, cog: "BanAprovacaoCog", request_id: str):
        super().__init__()
        self.cog = cog
        self.request_id = request_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog._resolver_solicitacao(
            interaction, self.request_id, aprovado=False, motivo_recusa=self.motivo_recusa.value.strip()
        )


class _SolicitacaoView(discord.ui.View):
    """View persistente anexada a cada pedido de banimento enviado no canal
    de aprovacao. custom_id inclui o request_id para sobreviver a restarts."""

    def __init__(self, cog: "BanAprovacaoCog", request_id: str):
        super().__init__(timeout=None)
        self.cog = cog
        self.request_id = request_id
        self.children[0].custom_id = f"ban_aprovacao:aprovar:{request_id}"
        self.children[1].custom_id = f"ban_aprovacao:recusar:{request_id}"

    @discord.ui.button(label="Aprovar Ban", style=discord.ButtonStyle.success)
    async def aprovar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.cog._resolver_solicitacao(interaction, self.request_id, aprovado=True)

    @discord.ui.button(label="Recusar Ban", style=discord.ButtonStyle.danger)
    async def recusar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self.cog._pode_aprovar(interaction):
            await interaction.response.send_message(
                embed=_info_embed("Voce nao tem permissao para recusar pedidos de banimento."), ephemeral=True
            )
            return
        await interaction.response.send_modal(_RecusaModal(self.cog, self.request_id))


# ---------------------------------------------------------------------------
# Cog — intercepta o !ban existente e trata o fluxo de aprovacao
# ---------------------------------------------------------------------------

class BanAprovacaoCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._original_ban_callback = None
        self._patched_command: commands.Command | None = None

    async def cog_load(self) -> None:
        self._tentar_patch()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if self._patched_command is None:
            self._tentar_patch()
        # Reanexa as views persistentes dos pedidos ainda pendentes.
        for guild in self.bot.guilds:
            cfg = _cfg(self.bot, guild.id)
            for request_id in cfg.get("pendentes", {}):
                self.bot.add_view(_SolicitacaoView(self, request_id))

    def cog_unload(self) -> None:
        if self._patched_command is not None and self._original_ban_callback is not None:
            self._patched_command.callback = self._original_ban_callback
            log.info("!ban restaurado ao callback original (modulo de aprovacao de banimentos descarregado).")
        self._patched_command = None
        self._original_ban_callback = None

    def _tentar_patch(self) -> None:
        cmd = self.bot.get_command("ban")
        if cmd is None:
            log.warning(
                "Comando 'ban' ainda nao encontrado — o modulo de aprovacao de "
                "banimentos vai tentar novamente em on_ready."
            )
            return
        if cmd is self._patched_command:
            return

        self._original_ban_callback = cmd.callback
        cmd.callback = self._make_wrapper(self._original_ban_callback)
        self._patched_command = cmd
        log.info("Comando !ban interceptado com sucesso pelo modulo de aprovacao de banimentos.")

    def _make_wrapper(self, original_callback):
        cog_self = self

        async def wrapper(*args, **kwargs):
            if args and isinstance(args[0], commands.Context):
                ctx: commands.Context = args[0]
                passthrough_args = args
            else:
                ctx = args[1]
                passthrough_args = args

            guild = ctx.guild
            if guild is None:
                return await original_callback(*passthrough_args, **kwargs)

            cfg = _cfg(cog_self.bot, guild.id)
            autor_permitido = cfg.get("ativado", False) and (
                ctx.author.guild_permissions.administrator
                or _member_has_any_role(ctx.author, cfg.get("cargos_permitidos", []))
            )

            if not autor_permitido:
                return await original_callback(*passthrough_args, **kwargs)

            await cog_self._iniciar_solicitacao(ctx, cfg)

        return wrapper

    # -----------------------------------------------------------------
    # Fluxo: criar a solicitacao (substitui o !ban original quando ativo)
    # -----------------------------------------------------------------
    async def _iniciar_solicitacao(self, ctx: commands.Context, cfg: dict) -> None:
        guild = ctx.guild

        canal_id = cfg.get("canal_aprovacao_id")
        canal = guild.get_channel(canal_id) if canal_id else None
        if canal is None:
            await ctx.reply(
                embed=_info_embed(
                    "O sistema de aprovacao de banimentos esta ativado, mas nenhum canal de "
                    "aprovacao foi configurado. Use 'Configurar Canal' no painel do modulo."
                )
            )
            return

        alvo, motivo = _parse_ban_args(ctx)
        if alvo is None:
            await ctx.reply(embed=_info_embed("Usa: `!ban @membro <motivo>`"))
            return

        request_id = secrets.token_hex(12)
        embed = _build_solicitacao_embed(guild, alvo, ctx.author, motivo, request_id)
        view = _SolicitacaoView(self, request_id)

        try:
            msg = await canal.send(embed=embed, view=view)
        except discord.HTTPException:
            await ctx.reply(embed=_info_embed("Nao foi possivel enviar a solicitacao para o canal de aprovacao."))
            return

        cfg.setdefault("pendentes", {})[request_id] = {
            "alvo_id": alvo.id,
            "autor_id": ctx.author.id,
            "motivo": motivo,
            "message_id": msg.id,
            "channel_id": canal.id,
        }
        _save(self.bot)

        await ctx.reply(embed=_info_embed(f"Solicitacao de banimento enviada para analise em {canal.mention}."))

    # -----------------------------------------------------------------
    # Permissao para aprovar/recusar
    # -----------------------------------------------------------------
    async def _pode_aprovar(self, interaction: discord.Interaction) -> bool:
        cfg = _cfg(self.bot, interaction.guild.id)
        if not isinstance(interaction.user, discord.Member):
            return False
        if interaction.user.guild_permissions.administrator:
            return True
        return _member_has_any_role(interaction.user, cfg.get("cargos_aprovacao", []))

    # -----------------------------------------------------------------
    # Resolver a solicitacao (aprovar ou recusar)
    # -----------------------------------------------------------------
    async def _resolver_solicitacao(
        self,
        interaction: discord.Interaction,
        request_id: str,
        *,
        aprovado: bool,
        motivo_recusa: str | None = None,
    ) -> None:
        guild = interaction.guild
        cfg = _cfg(self.bot, guild.id)
        dados = cfg.get("pendentes", {}).get(request_id)

        if dados is None:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    embed=_info_embed("Esta solicitacao ja foi tratada ou nao existe mais."), ephemeral=True
                )
            return

        if not await self._pode_aprovar(interaction):
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    embed=_info_embed("Voce nao tem permissao para tratar pedidos de banimento."), ephemeral=True
                )
            return

        if not interaction.response.is_done():
            await interaction.response.defer()

        alvo = guild.get_member(dados["alvo_id"]) or await self._safe_fetch_user(dados["alvo_id"])
        motivo_ban = dados.get("motivo", "Nenhum motivo inserido.")
        decisor = interaction.user

        # DM primeiro (enquanto ainda partilhamos o servidor, se for o caso
        # de aprovacao), so depois executa o ban de fato.
        if alvo is not None:
            dm_embed = _build_dm_decisao_embed(
                guild, alvo, decisor, motivo_ban, aprovado=aprovado, motivo_recusa=motivo_recusa
            )
            try:
                await alvo.send(embed=dm_embed)
            except discord.HTTPException:
                pass

        if aprovado and alvo is not None:
            try:
                await guild.ban(alvo, reason=f"Aprovado por {decisor} | Motivo: {motivo_ban}")
            except discord.HTTPException:
                try:
                    await interaction.followup.send(
                        embed=_info_embed("Nao foi possivel banir o membro. Verifica as permissoes do bot."),
                        ephemeral=True,
                    )
                except Exception:
                    pass

        # Apaga a mensagem de solicitacao (aprovado ou recusado).
        canal = guild.get_channel(dados.get("channel_id"))
        if canal is not None:
            try:
                msg = await canal.fetch_message(dados["message_id"])
                await msg.delete()
            except discord.HTTPException:
                pass

        cfg.get("pendentes", {}).pop(request_id, None)
        _save(self.bot)

        try:
            await interaction.followup.send(
                embed=_info_embed(
                    "Banimento aprovado e executado." if aprovado else "Banimento recusado.",
                    color=0x57F287 if aprovado else 0xED4245,
                ),
                ephemeral=True,
            )
        except Exception:
            pass

    async def _safe_fetch_user(self, user_id: int) -> discord.User | None:
        try:
            return await self.bot.fetch_user(user_id)
        except discord.HTTPException:
            return None


async def setup(bot) -> None:
    await bot.add_cog(BanAprovacaoCog(bot))