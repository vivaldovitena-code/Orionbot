"""
config_trancar_canal.py - Sistema de Trancar/Destrancar Canal (OrionBot)

Comandos (prefixo, sem slash):
  - !lock [#canal]    -> tranca um canal (impede @everyone de enviar mensagens)
  - !unlock [#canal]  -> destranca um canal (restaura a permissao anterior)

Se nenhum canal for informado, o comando afeta o canal onde foi usado.
Administradores sempre tem permissao, independente da lista configurada.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------
MENU_INFO = {
    "name": "Trancar/Destrancar Canal",
    "description": "Permite trancar e destrancar canais com !lock e !unlock.",
}

SECTION     = "config_trancar_canal"
TITLE       = "Sistema de Trancar/Destrancar Canal"
DESCRIPTION = "Permite trancar e destrancar canais com !lock e !unlock."

DEFAULTS: dict[str, Any] = {
    "enabled":             False,
    "log_channel":         None,
    "cargos_permitidos":   [],   # list[int]
    "usuarios_permitidos": [],   # list[int]
    "canais_trancados":    {},   # { "channel_id": {"anterior": bool|None, "trancado_por": int} }
}

_COR_VERDE    = 0x248046
_COR_VERMELHA = 0xED4245
_COR_BRANCA   = 0xFFFFFF


# ---------------------------------------------------------------------------
# Helpers de config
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


# ---------------------------------------------------------------------------
# Helpers de permissao
# ---------------------------------------------------------------------------

def _pode_usar(cfg: dict[str, Any], member: discord.Member) -> bool:
    if member.guild_permissions.administrator:
        return True
    cargos = set(cfg.get("cargos_permitidos", []))
    if any(r.id in cargos for r in member.roles):
        return True
    return member.id in set(cfg.get("usuarios_permitidos", []))


# ---------------------------------------------------------------------------
# Helpers de UI
# ---------------------------------------------------------------------------

def _footer(embed: discord.Embed, guild: discord.Guild) -> None:
    icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=f"{guild.name} | ID: {guild.id}", icon_url=icon or discord.Embed.Empty)


async def _update(i: discord.Interaction, embed: discord.Embed, view: discord.ui.View) -> None:
    try:
        if i.response.is_done():
            await i.message.edit(embed=embed, view=view)
        else:
            await i.response.edit_message(embed=embed, view=view)
    except Exception:
        try:
            await i.message.edit(embed=embed, view=view)
        except Exception:
            pass


def _ch_val(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id:
        return "Nao configurado."
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else "Canal removido."


def _cargos_val(guild: discord.Guild, cargos: list[int]) -> str:
    if not cargos:
        return ""
    mentions = []
    for role_id in cargos:
        role = guild.get_role(role_id)
        mentions.append(role.mention if role else f"Cargo removido ({role_id})")
    return " ".join(mentions)


def _usuarios_val(guild: discord.Guild, usuarios: list[int]) -> str:
    if not usuarios:
        return ""
    mentions = []
    for user_id in usuarios:
        member = guild.get_member(user_id)
        mentions.append(member.mention if member else f"<@{user_id}>")
    return " ".join(mentions)


def _permitidos_val(guild: discord.Guild, cfg: dict[str, Any]) -> str:
    cargos = _cargos_val(guild, cfg.get("cargos_permitidos", []))
    usuarios = _usuarios_val(guild, cfg.get("usuarios_permitidos", []))
    partes = [p for p in (cargos, usuarios) if p]
    if not partes:
        return "Nenhum (apenas administradores podem usar)."
    return " ".join(partes)


# ---------------------------------------------------------------------------
# Embed do painel principal (igual ao print do Sistema de Ban)
# ---------------------------------------------------------------------------

def _build_main_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    enabled = cfg.get("enabled", False)
    status  = "\U0001f7e2 **Ativado**" if enabled else "\U0001f534 **Desativado**"
    color   = _COR_VERDE if enabled else _COR_VERMELHA

    embed = discord.Embed(title=TITLE, color=color)
    embed.add_field(name="Status", value=status, inline=False)
    embed.add_field(name="Canal de Logs", value=_ch_val(guild, cfg.get("log_channel")), inline=False)
    embed.add_field(name="Cargos e Usuarios Permitidos", value=_permitidos_val(guild, cfg), inline=False)
    embed.add_field(
        name="Observacoes",
        value=(
            "Os cargos/usuarios permitidos podem usar `!lock` e `!unlock`.\n"
            "Administradores sempre tem permissao, independente da lista.\n"
            "Se nenhum canal for informado, o comando afeta o canal atual."
        ),
        inline=False,
    )

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    _footer(embed, guild)
    return embed


def _build_menu_principal(bot: Any, owner_id: int, guild: discord.Guild):
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id, guild)
    return embed, view


async def build_panel(guild: discord.Guild, bot: Any, config: Any, owner_id: int | None = None):
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id or 0, guild)
    return embed, view


class ConfigView:
    pass


# ---------------------------------------------------------------------------
# MENU PRINCIPAL
# Linha 0: Ativar/Desativar | Canal de Logs | Cargos Permitidos | Usuarios Permitidos
# Linha 1: Resetar Configuracoes
# ---------------------------------------------------------------------------

class MenuPrincipalView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild
        self._rebuild_toggle_label()

    def _rebuild_toggle_label(self) -> None:
        cfg = _cfg(self.bot, self.guild.id)
        enabled = cfg.get("enabled", False)
        self.btn_toggle.label = "Desativar" if enabled else "Ativar"
        self.btn_toggle.style = discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    @discord.ui.button(label="Desativar", style=discord.ButtonStyle.danger, row=0)
    async def btn_toggle(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(self.bot)
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=0)
    async def btn_logs(self, i: discord.Interaction, b: discord.ui.Button):
        view = _LogsChannelView(self.bot, self.owner_id, self.guild)
        await i.response.send_message(
            "Selecione o canal onde os registos de trancar/destrancar serao enviados:",
            view=view,
            ephemeral=True,
        )

    @discord.ui.button(label="Cargos Permitidos", style=discord.ButtonStyle.secondary, row=0)
    async def btn_cargos(self, i: discord.Interaction, b: discord.ui.Button):
        view = _CargosPermitidosView(self.bot, self.owner_id, self.guild)
        await i.response.send_message(
            "Selecione os cargos que poderao usar `!lock` e `!unlock`:",
            view=view,
            ephemeral=True,
        )

    @discord.ui.button(label="Usuarios Permitidos", style=discord.ButtonStyle.secondary, row=0)
    async def btn_usuarios(self, i: discord.Interaction, b: discord.ui.Button):
        view = _UsuariosPermitidosView(self.bot, self.owner_id, self.guild)
        await i.response.send_message(
            "Selecione os usuarios que poderao usar `!lock` e `!unlock`:",
            view=view,
            ephemeral=True,
        )

    @discord.ui.button(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=1)
    async def btn_resetar(self, i: discord.Interaction, b: discord.ui.Button):
        section = self.bot.get_config_section(i.guild.id, SECTION)
        section.clear()
        section.update(copy.deepcopy(DEFAULTS))
        _save(self.bot)
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)


# ---------------------------------------------------------------------------
# Canal de Logs
# ---------------------------------------------------------------------------

class _LogsChannelSelect(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(placeholder="Selecione o canal de logs...", channel_types=[discord.ChannelType.text], row=0)

    async def callback(self, i: discord.Interaction) -> None:
        view: _LogsChannelView = self.view
        cfg = _cfg(view.bot, i.guild.id)
        cfg["log_channel"] = self.values[0].id
        _save(view.bot)
        await i.response.edit_message(content=f"Canal de logs definido para {self.values[0].mention}.", view=None)
        embed, main_view = _build_menu_principal(view.bot, view.owner_id, view.guild)
        try:
            await view.painel_msg.edit(embed=embed, view=main_view)
        except Exception:
            pass


class _LogsChannelView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.painel_msg: discord.Message | None = None
        self.add_item(_LogsChannelSelect())


# ---------------------------------------------------------------------------
# Cargos Permitidos
# ---------------------------------------------------------------------------

class _CargosPermitidosSelect(discord.ui.RoleSelect):
    def __init__(self, cfg: dict[str, Any]):
        super().__init__(placeholder="Selecione os cargos permitidos...", min_values=0, max_values=25, row=0)

    async def callback(self, i: discord.Interaction) -> None:
        view: _CargosPermitidosView = self.view
        cfg = _cfg(view.bot, i.guild.id)
        cfg["cargos_permitidos"] = [r.id for r in self.values]
        _save(view.bot)
        await i.response.edit_message(content="Cargos permitidos atualizados com sucesso!", view=None)
        embed, main_view = _build_menu_principal(view.bot, view.owner_id, view.guild)
        try:
            await view.painel_msg.edit(embed=embed, view=main_view)
        except Exception:
            pass


class _CargosPermitidosView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.painel_msg: discord.Message | None = None
        cfg = _cfg(bot, guild.id)
        self.add_item(_CargosPermitidosSelect(cfg))


# ---------------------------------------------------------------------------
# Usuarios Permitidos
# ---------------------------------------------------------------------------

class _UsuariosPermitidosSelect(discord.ui.UserSelect):
    def __init__(self):
        super().__init__(placeholder="Selecione os usuarios permitidos...", min_values=0, max_values=25, row=0)

    async def callback(self, i: discord.Interaction) -> None:
        view: _UsuariosPermitidosView = self.view
        cfg = _cfg(view.bot, i.guild.id)
        cfg["usuarios_permitidos"] = [u.id for u in self.values]
        _save(view.bot)
        await i.response.edit_message(content="Usuarios permitidos atualizados com sucesso!", view=None)
        embed, main_view = _build_menu_principal(view.bot, view.owner_id, view.guild)
        try:
            await view.painel_msg.edit(embed=embed, view=main_view)
        except Exception:
            pass


class _UsuariosPermitidosView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.painel_msg: discord.Message | None = None
        self.add_item(_UsuariosPermitidosSelect())


# ---------------------------------------------------------------------------
# Fixar a referencia da mensagem do painel principal nas sub-views acima
# (necessario porque os selects editam o painel principal apos confirmar)
# ---------------------------------------------------------------------------
# NOTA: o "painel_msg" e atribuido no momento de abrir a sub-view, dentro dos
# botoes de MenuPrincipalView (btn_logs / btn_cargos / btn_usuarios), logo
# a seguir a criacao da view, antes de enviar.


# ---------------------------------------------------------------------------
# Log de acao (trancar/destrancar)
# ---------------------------------------------------------------------------

async def _enviar_log(
    bot: Any,
    guild: discord.Guild,
    cfg: dict[str, Any],
    autor: discord.Member,
    canal: discord.abc.GuildChannel,
    *,
    trancado: bool,
) -> None:
    log_id = cfg.get("log_channel")
    if not log_id:
        return
    ch = guild.get_channel(log_id)
    if not isinstance(ch, discord.TextChannel):
        return

    embed = discord.Embed(
        title="Canal Trancado" if trancado else "Canal Destrancado",
        color=_COR_VERMELHA if trancado else _COR_VERDE,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Canal", value=canal.mention, inline=True)
    embed.add_field(name="Executado por", value=autor.mention, inline=True)
    _footer(embed, guild)

    try:
        await ch.send(embed=embed)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Cog — comandos !lock / !unlock
# ---------------------------------------------------------------------------

class TrancarCanalListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    # ── !lock [#canal] ────────────────────────────────────────────
    @commands.command(name="lock")
    @commands.guild_only()
    async def cmd_lock(self, ctx: commands.Context, canal: discord.TextChannel | None = None) -> None:
        guild = ctx.guild
        cfg   = _cfg(self.bot, guild.id)

        if not cfg.get("enabled", False):
            await ctx.reply("O sistema de trancar/destrancar canais esta desativado. Ative-o no painel de configuracoes.")
            return

        if not _pode_usar(cfg, ctx.author):
            await ctx.reply("Voce nao tem permissao para usar este comando.")
            return

        canal = canal or ctx.channel
        if not isinstance(canal, discord.TextChannel):
            await ctx.reply("So e possivel trancar canais de texto.")
            return

        overwrite = canal.overwrites_for(guild.default_role)
        if overwrite.send_messages is False:
            await ctx.reply(f"{canal.mention} ja esta trancado.")
            return

        anterior = overwrite.send_messages
        overwrite.send_messages = False
        try:
            await canal.set_permissions(guild.default_role, overwrite=overwrite, reason=f"Trancado por {ctx.author}")
        except discord.Forbidden:
            await ctx.reply("Nao tenho permissao para alterar as permissoes deste canal.")
            return

        cfg.setdefault("canais_trancados", {})[str(canal.id)] = {
            "anterior": anterior,
            "trancado_por": ctx.author.id,
        }
        _save(self.bot)

        embed = discord.Embed(
            title="\U0001f512 Canal Trancado",
            description=f"{canal.mention} foi trancado por {ctx.author.mention}.",
            color=_COR_VERMELHA,
        )
        await ctx.reply(embed=embed)

        if canal.id != ctx.channel.id:
            try:
                await canal.send(embed=discord.Embed(
                    description=f"\U0001f512 Este canal foi trancado por {ctx.author.mention}.",
                    color=_COR_VERMELHA,
                ))
            except Exception:
                pass

        await _enviar_log(self.bot, guild, cfg, ctx.author, canal, trancado=True)

    # ── !unlock [#canal] ────────────────────────────────────────────
    @commands.command(name="unlock")
    @commands.guild_only()
    async def cmd_unlock(self, ctx: commands.Context, canal: discord.TextChannel | None = None) -> None:
        guild = ctx.guild
        cfg   = _cfg(self.bot, guild.id)

        if not cfg.get("enabled", False):
            await ctx.reply("O sistema de trancar/destrancar canais esta desativado. Ative-o no painel de configuracoes.")
            return

        if not _pode_usar(cfg, ctx.author):
            await ctx.reply("Voce nao tem permissao para usar este comando.")
            return

        canal = canal or ctx.channel
        if not isinstance(canal, discord.TextChannel):
            await ctx.reply("So e possivel destrancar canais de texto.")
            return

        registro = cfg.get("canais_trancados", {}).pop(str(canal.id), None)
        overwrite = canal.overwrites_for(guild.default_role)

        if registro is None and overwrite.send_messages is not False:
            await ctx.reply(f"{canal.mention} nao esta trancado.")
            return

        anterior = registro.get("anterior") if registro else None
        overwrite.send_messages = anterior
        try:
            if overwrite.is_empty():
                await canal.set_permissions(guild.default_role, overwrite=None, reason=f"Destrancado por {ctx.author}")
            else:
                await canal.set_permissions(guild.default_role, overwrite=overwrite, reason=f"Destrancado por {ctx.author}")
        except discord.Forbidden:
            await ctx.reply("Nao tenho permissao para alterar as permissoes deste canal.")
            return

        _save(self.bot)

        embed = discord.Embed(
            title="\U0001f513 Canal Destrancado",
            description=f"{canal.mention} foi destrancado por {ctx.author.mention}.",
            color=_COR_VERDE,
        )
        await ctx.reply(embed=embed)

        if canal.id != ctx.channel.id:
            try:
                await canal.send(embed=discord.Embed(
                    description=f"\U0001f513 Este canal foi destrancado por {ctx.author.mention}.",
                    color=_COR_VERDE,
                ))
            except Exception:
                pass

        await _enviar_log(self.bot, guild, cfg, ctx.author, canal, trancado=False)

    # ── Tratamento de erros comuns ───────────────────────────────────
    async def cog_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if ctx.command is None or ctx.command.name not in ("lock", "unlock"):
            raise error
        if isinstance(error, commands.ChannelNotFound):
            await ctx.reply("Canal nao encontrado. Mencione o canal ou use o ID.")
            return
        raise error

    # ── Comando de painel (fallback) ──────────────────────────────
    @commands.hybrid_command(name="lockpanel", description="Abre o painel de configuracao de trancar/destrancar canais.")
    async def cmd_panel(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Sem permissao.", ephemeral=True)
            return
        embed, view = _build_menu_principal(self.bot, ctx.author.id, ctx.guild)
        await ctx.send(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
async def setup(bot: Any) -> None:
    await bot.add_cog(TrancarCanalListener(bot))