"""
config_help_logs.py - Modulo de Logs (OrionBot)

Logs disponíveis:
  - Mensagem Editada
  - Mensagem Deletada
  - Entrada/Saida de Canal de Voz
  - Alteracao de Apelido
  - Foto de Perfil alterada

Cada log tem canal configuravel individualmente via fluxo guiado.
Os embeds de log seguem o layout: foto de perfil no thumbnail (canto superior direito),
nome do servidor no titulo, icone do servidor + nome + data no rodape.
"""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timezone
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------
MENU_INFO = {
    "name": "Logs",
    "description": "Auditoria automatica de eventos do servidor com embeds detalhados.",
}

SECTION     = "config_help_logs"
TITLE       = "Logs"
DESCRIPTION = "Auditoria automatica de eventos do servidor com embeds detalhados."

# Chaves de canal por tipo de log
_KEY_MSG_EDIT    = "log_msg_edit_channel_id"
_KEY_MSG_DELETE  = "log_msg_delete_channel_id"
_KEY_VOICE       = "log_voice_channel_id"
_KEY_NICKNAME    = "log_nickname_channel_id"
_KEY_AVATAR      = "log_avatar_channel_id"

DEFAULTS: dict[str, Any] = {
    "enabled":              False,
    _KEY_MSG_EDIT:          None,
    _KEY_MSG_DELETE:        None,
    _KEY_VOICE:             None,
    _KEY_NICKNAME:          None,
    _KEY_AVATAR:            None,
}

_COR_BRANCA = 0xFFFFFF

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
# Helpers de UI
# ---------------------------------------------------------------------------

def _footer(embed: discord.Embed, guild: discord.Guild) -> None:
    """Rodape padrao: icone do servidor + nome do servidor + data."""
    icon = guild.icon.url if guild.icon else None
    embed.set_footer(
        text=guild.name,
        icon_url=icon or discord.Embed.Empty,
    )
    embed.timestamp = datetime.now(timezone.utc)


def _embed_log(
    guild: discord.Guild,
    user: discord.User | discord.Member,
    titulo: str,
) -> discord.Embed:
    """
    Cria embed de log no padrao visual:
    - Cor branca
    - Titulo: nome do servidor
    - Thumbnail: foto de perfil do usuario (canto superior direito)
    - Rodape: icone do servidor + nome + data
    """
    embed = discord.Embed(
        title=guild.name,
        color=_COR_BRANCA,
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_author(name=titulo)
    if user.display_avatar:
        embed.set_thumbnail(url=user.display_avatar.url)
    _footer(embed, guild)
    return embed


def _embed_branco_guia(titulo: str, descricao: str, guild: discord.Guild) -> discord.Embed:
    """Embed branco para o fluxo guiado de configuracao."""
    embed = discord.Embed(title=titulo, description=descricao, color=_COR_BRANCA)
    icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=guild.name, icon_url=icon or discord.Embed.Empty)
    embed.timestamp = datetime.now(timezone.utc)
    return embed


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


def _parse_text_channel(guild: discord.Guild, text: str) -> discord.TextChannel | None:
    text = text.strip().lstrip("<#").rstrip(">")
    try:
        ch = guild.get_channel(int(text))
        if isinstance(ch, discord.TextChannel):
            return ch
    except (ValueError, AttributeError):
        pass
    return None


def _canal_str(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "Nao definido"
    ch = guild.get_channel(channel_id)
    return ch.mention if ch else "Canal removido"


# ---------------------------------------------------------------------------
# Embed do painel principal
# ---------------------------------------------------------------------------

def _build_main_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    enabled = cfg.get("enabled", False)
    status  = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"
    color   = 0x248046 if enabled else 0xED4245

    embed = discord.Embed(
        title="Logs",
        description=(
            f"**Status:** {status}\n\n"
            "Configure o canal de destino de cada tipo de log clicando nos botoes abaixo."
        ),
        color=color,
    )
    embed.add_field(
        name="Mensagem Editada",
        value=_canal_str(guild, cfg.get(_KEY_MSG_EDIT)),
        inline=True,
    )
    embed.add_field(
        name="Mensagem Deletada",
        value=_canal_str(guild, cfg.get(_KEY_MSG_DELETE)),
        inline=True,
    )
    embed.add_field(name="\u200b", value="\u200b", inline=True)  # spacer
    embed.add_field(
        name="Entrada/Saida de Call",
        value=_canal_str(guild, cfg.get(_KEY_VOICE)),
        inline=True,
    )
    embed.add_field(
        name="Alteracao de Apelido",
        value=_canal_str(guild, cfg.get(_KEY_NICKNAME)),
        inline=True,
    )
    embed.add_field(name="\u200b", value="\u200b", inline=True)  # spacer
    embed.add_field(
        name="Foto de Perfil",
        value=_canal_str(guild, cfg.get(_KEY_AVATAR)),
        inline=True,
    )
    icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=guild.name, icon_url=icon or discord.Embed.Empty)
    embed.timestamp = datetime.now(timezone.utc)
    return embed


def _build_menu_principal(bot: Any, owner_id: int, guild: discord.Guild):
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id, guild)
    return embed, view


# ---------------------------------------------------------------------------
# Alias de compatibilidade com o framework do OrionBot
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot: Any, config: Any, owner_id: int | None = None):
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id or 0, guild)
    return embed, view


class ConfigView:
    pass


# ---------------------------------------------------------------------------
# Fluxo generico de configurar canal por tipo de log
# ---------------------------------------------------------------------------

async def _fluxo_definir_canal(
    bot: Any,
    i: discord.Interaction,
    owner_id: int,
    config_key: str,
    nome_log: str,
) -> None:
    """
    Fluxo guiado padrao para qualquer tipo de log:
    - Exibe embed branco pedindo o canal
    - Aguarda mencao ou ID
    - Salva e atualiza o painel principal
    """
    panel_msg = i.message
    guild     = i.guild

    embed_pede = _embed_branco_guia(
        titulo=f"Configurar Canal — {nome_log}",
        descricao=(
            f"Mencione ou envie o ID do canal de texto onde os logs de **{nome_log}** serao enviados.\n\n"
            "Exemplo: `#logs-mensagens` ou `123456789012345678`\n\n"
            "Para remover o canal atual, envie: `remover`\n\n"
            "Aguardando sua resposta por 60 segundos."
        ),
        guild=guild,
    )
    msg_guia = await i.followup.send(embed=embed_pede, ephemeral=True)

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=60)
    except asyncio.TimeoutError:
        embed_t = _embed_branco_guia(
            "Tempo Esgotado",
            "Nenhum canal foi informado. A operacao foi cancelada.",
            guild,
        )
        try:
            await msg_guia.edit(embed=embed_t)
        except Exception:
            pass
        return
    finally:
        if msg:
            try:
                await msg.delete()
            except Exception:
                pass

    texto = msg.content.strip()
    cfg   = _cfg(bot, guild.id)

    if texto.lower() == "remover":
        cfg[config_key] = None
        _save(bot)
        embed_ok = _embed_branco_guia(
            "Canal Removido",
            f"O canal de logs de **{nome_log}** foi removido com sucesso.",
            guild,
        )
        try:
            await msg_guia.edit(embed=embed_ok)
        except Exception:
            pass
        embed_main, view_main = _build_menu_principal(bot, owner_id, guild)
        try:
            await panel_msg.edit(embed=embed_main, view=view_main)
        except Exception:
            pass
        return

    ch = _parse_text_channel(guild, texto)
    if ch is None:
        embed_err = _embed_branco_guia(
            "Canal Invalido",
            (
                "Nao foi possivel encontrar um canal de texto com essa informacao.\n\n"
                "Certifique-se de mencionar um canal de texto valido e tente novamente."
            ),
            guild,
        )
        try:
            await msg_guia.edit(embed=embed_err)
        except Exception:
            pass
        return

    cfg[config_key] = ch.id
    _save(bot)

    embed_ok = _embed_branco_guia(
        "Canal Definido",
        (
            f"Os logs de **{nome_log}** serao enviados para {ch.mention}.\n\n"
            "Lembre-se de ativar o modulo com o botao **Ativar** caso ainda nao esteja ativo."
        ),
        guild,
    )
    try:
        await msg_guia.edit(embed=embed_ok)
    except Exception:
        pass

    embed_main, view_main = _build_menu_principal(bot, owner_id, guild)
    try:
        await panel_msg.edit(embed=embed_main, view=view_main)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# MENU PRINCIPAL
# Linha 0: Voltar | Ativar
# Linha 1: Mensagem Editada | Mensagem Deletada
# Linha 2: Entrada/Saida de Call | Alteracao de Apelido
# Linha 3: Foto de Perfil
# Linha 4: Resetar Tudo
# ---------------------------------------------------------------------------

class MenuPrincipalView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Linha 0 ──────────────────────────────────────────────────────────
    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.success, row=0)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        if hasattr(self.bot, "open_module_menu"):
            await self.bot.open_module_menu(i)
        else:
            await i.message.delete()
            self.stop()

    @discord.ui.button(label="Ativar", style=discord.ButtonStyle.primary, row=0)
    async def btn_ativar(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(self.bot)
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    # ── Linha 1: Logs de mensagem ─────────────────────────────────────────
    @discord.ui.button(label="Mensagem Editada", style=discord.ButtonStyle.secondary, row=1)
    async def btn_msg_edit(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_canal(
            self.bot, i, self.owner_id,
            config_key=_KEY_MSG_EDIT,
            nome_log="Mensagem Editada",
        )

    @discord.ui.button(label="Mensagem Deletada", style=discord.ButtonStyle.secondary, row=1)
    async def btn_msg_delete(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_canal(
            self.bot, i, self.owner_id,
            config_key=_KEY_MSG_DELETE,
            nome_log="Mensagem Deletada",
        )

    # ── Linha 2: Logs de voz e apelido ───────────────────────────────────
    @discord.ui.button(label="Entrada/Saida de Call", style=discord.ButtonStyle.secondary, row=2)
    async def btn_voice(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_canal(
            self.bot, i, self.owner_id,
            config_key=_KEY_VOICE,
            nome_log="Entrada/Saida de Call",
        )

    @discord.ui.button(label="Alteracao de Apelido", style=discord.ButtonStyle.secondary, row=2)
    async def btn_nickname(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_canal(
            self.bot, i, self.owner_id,
            config_key=_KEY_NICKNAME,
            nome_log="Alteracao de Apelido",
        )

    # ── Linha 3: Log de foto de perfil ───────────────────────────────────
    @discord.ui.button(label="Foto de Perfil", style=discord.ButtonStyle.secondary, row=3)
    async def btn_avatar(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_canal(
            self.bot, i, self.owner_id,
            config_key=_KEY_AVATAR,
            nome_log="Foto de Perfil",
        )

    # ── Linha 4: Reset ────────────────────────────────────────────────────
    @discord.ui.button(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=4)
    async def btn_resetar(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_resetar(self.bot, i, self.owner_id)


# ---------------------------------------------------------------------------
# FLUXO: Resetar Tudo
# ---------------------------------------------------------------------------

async def _fluxo_resetar(bot: Any, i: discord.Interaction, owner_id: int) -> None:
    panel_msg = i.message
    guild     = i.guild

    embed_pede = _embed_branco_guia(
        titulo="Resetar Configuracoes",
        descricao=(
            "Esta acao ira remover todos os canais de log configurados e desativar o modulo.\n\n"
            "Para confirmar, envie: `sim`\n"
            "Para cancelar, envie qualquer outra coisa.\n\n"
            "Aguardando sua resposta por 30 segundos."
        ),
        guild=guild,
    )
    msg_guia = await i.followup.send(embed=embed_pede, ephemeral=True)

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=30)
    except asyncio.TimeoutError:
        embed_t = _embed_branco_guia(
            "Tempo Esgotado",
            "Nenhuma confirmacao recebida. A operacao foi cancelada.",
            guild,
        )
        try:
            await msg_guia.edit(embed=embed_t)
        except Exception:
            pass
        return
    finally:
        if msg:
            try:
                await msg.delete()
            except Exception:
                pass

    if msg.content.strip().lower() != "sim":
        embed_cancel = _embed_branco_guia(
            "Operacao Cancelada",
            "O reset foi cancelado. Nenhuma configuracao foi alterada.",
            guild,
        )
        try:
            await msg_guia.edit(embed=embed_cancel)
        except Exception:
            pass
        return

    cfg = _cfg(bot, guild.id)
    for key, value in DEFAULTS.items():
        cfg[key] = copy.deepcopy(value)
    _save(bot)

    embed_ok = _embed_branco_guia(
        "Configuracoes Resetadas",
        "Todas as configuracoes de logs foram removidas com sucesso.",
        guild,
    )
    try:
        await msg_guia.edit(embed=embed_ok)
    except Exception:
        pass

    embed_main, view_main = _build_menu_principal(bot, owner_id, guild)
    try:
        await panel_msg.edit(embed=embed_main, view=view_main)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Helpers de envio de log
# ---------------------------------------------------------------------------

async def _send_log(
    bot: Any,
    guild: discord.Guild,
    config_key: str,
    embed: discord.Embed,
) -> None:
    """Envia o embed de log no canal configurado para aquele tipo."""
    cfg = _cfg(bot, guild.id)
    if not cfg.get("enabled", False):
        return
    ch_id = cfg.get(config_key)
    if not ch_id:
        return
    ch = guild.get_channel(ch_id)
    if not isinstance(ch, discord.TextChannel):
        return
    try:
        await ch.send(embed=embed)
    except (discord.Forbidden, discord.HTTPException):
        pass


# ---------------------------------------------------------------------------
# Listener Cog
# ---------------------------------------------------------------------------

class LogsListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    # ── Mensagem Editada ──────────────────────────────────────────────────
    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        # Ignora bots e mensagens sem guild
        if not after.guild or after.author.bot:
            return
        # Ignora edicoes que nao alteraram o conteudo (ex: embed carregando)
        if before.content == after.content:
            return

        guild  = after.guild
        user   = after.author
        embed  = _embed_log(guild, user, "Mensagem Editada")

        embed.add_field(
            name="Usuario",
            value=f"{user.mention} (`{user.id}`)",
            inline=False,
        )
        embed.add_field(
            name="Canal",
            value=after.channel.mention,
            inline=True,
        )
        embed.add_field(
            name="Link da Mensagem",
            value=f"[Ir para a mensagem]({after.jump_url})",
            inline=True,
        )
        embed.add_field(
            name="Antes",
            value=before.content[:1024] if before.content else "*Sem conteudo de texto*",
            inline=False,
        )
        embed.add_field(
            name="Depois",
            value=after.content[:1024] if after.content else "*Sem conteudo de texto*",
            inline=False,
        )

        await _send_log(self.bot, guild, _KEY_MSG_EDIT, embed)

    # ── Mensagem Deletada ─────────────────────────────────────────────────
    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        if not message.guild or message.author.bot:
            return

        guild = message.guild
        user  = message.author
        embed = _embed_log(guild, user, "Mensagem Deletada")

        embed.add_field(
            name="Usuario",
            value=f"{user.mention} (`{user.id}`)",
            inline=False,
        )
        embed.add_field(
            name="Canal",
            value=message.channel.mention,
            inline=True,
        )
        conteudo = message.content[:1024] if message.content else "*Sem conteudo de texto*"
        embed.add_field(
            name="Conteudo Deletado",
            value=conteudo,
            inline=False,
        )

        # Anexos que existiam na mensagem
        if message.attachments:
            nomes = "\n".join(a.filename for a in message.attachments)
            embed.add_field(
                name=f"Anexos ({len(message.attachments)})",
                value=nomes[:1024],
                inline=False,
            )

        await _send_log(self.bot, guild, _KEY_MSG_DELETE, embed)

    # ── Entrada/Saida de Canal de Voz ─────────────────────────────────────
    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return

        guild = member.guild

        # Entrou em um canal de voz
        if before.channel is None and after.channel is not None:
            embed = _embed_log(guild, member, "Entrada em Canal de Voz")
            embed.add_field(
                name="Usuario",
                value=f"{member.mention} (`{member.id}`)",
                inline=False,
            )
            embed.add_field(
                name="Canal",
                value=after.channel.mention,
                inline=True,
            )
            await _send_log(self.bot, guild, _KEY_VOICE, embed)

        # Saiu de um canal de voz
        elif before.channel is not None and after.channel is None:
            embed = _embed_log(guild, member, "Saida de Canal de Voz")
            embed.add_field(
                name="Usuario",
                value=f"{member.mention} (`{member.id}`)",
                inline=False,
            )
            embed.add_field(
                name="Canal",
                value=before.channel.mention,
                inline=True,
            )
            await _send_log(self.bot, guild, _KEY_VOICE, embed)

        # Mudou de canal de voz
        elif (
            before.channel is not None
            and after.channel is not None
            and before.channel.id != after.channel.id
        ):
            embed = _embed_log(guild, member, "Mudanca de Canal de Voz")
            embed.add_field(
                name="Usuario",
                value=f"{member.mention} (`{member.id}`)",
                inline=False,
            )
            embed.add_field(
                name="Antes",
                value=before.channel.mention,
                inline=True,
            )
            embed.add_field(
                name="Depois",
                value=after.channel.mention,
                inline=True,
            )
            await _send_log(self.bot, guild, _KEY_VOICE, embed)

    # ── Alteracao de Apelido ──────────────────────────────────────────────
    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if after.bot:
            return

        guild = after.guild

        # Apelido alterado
        if before.nick != after.nick:
            embed = _embed_log(guild, after, "Alteracao de Apelido")
            embed.add_field(
                name="Usuario",
                value=f"{after.mention} (`{after.id}`)",
                inline=False,
            )
            embed.add_field(
                name="Antes",
                value=before.nick or "*Sem apelido*",
                inline=True,
            )
            embed.add_field(
                name="Depois",
                value=after.nick or "*Sem apelido*",
                inline=True,
            )
            await _send_log(self.bot, guild, _KEY_NICKNAME, embed)

    # ── Foto de Perfil Alterada ───────────────────────────────────────────
    @commands.Cog.listener()
    async def on_user_update(self, before: discord.User, after: discord.User) -> None:
        if after.bot:
            return
        if before.display_avatar.key == after.display_avatar.key:
            return

        # Precisa iterar pelos guilds para saber em quais servidores o usuario esta
        for guild in self.bot.guilds:
            member = guild.get_member(after.id)
            if not member:
                continue

            embed = _embed_log(guild, after, "Foto de Perfil Alterada")
            embed.add_field(
                name="Usuario",
                value=f"{after.mention} (`{after.id}`)",
                inline=False,
            )
            # Foto anterior como imagem pequena no campo
            if before.display_avatar:
                embed.add_field(
                    name="Foto Anterior",
                    value=f"[Ver foto anterior]({before.display_avatar.url})",
                    inline=True,
                )
            embed.add_field(
                name="Foto Nova",
                value=f"[Ver foto nova]({after.display_avatar.url})",
                inline=True,
            )
            # Mostra a nova foto como imagem principal
            embed.set_image(url=after.display_avatar.url)

            await _send_log(self.bot, guild, _KEY_AVATAR, embed)

    # ── Comando principal ─────────────────────────────────────────────────
    @commands.hybrid_command(
        name="logs",
        description="Abre o painel de configuracao de Logs.",
    )
    async def logs_command(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Voce nao tem permissao para usar este comando.", ephemeral=True)
            return
        embed, view = _build_menu_principal(self.bot, ctx.author.id, ctx.guild)
        await ctx.send(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
async def setup(bot: Any) -> None:
    await bot.add_cog(LogsListener(bot))