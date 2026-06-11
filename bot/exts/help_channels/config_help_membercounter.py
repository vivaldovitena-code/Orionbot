"""
config_help_membercounter.py - Modulo de Contador de Membros (OrionBot)

Fluxo guiado via embeds brancos:
  1. Admin digita o comando -> bot pede o canal de texto
  2. Admin menciona o canal -> bot pede a mensagem com {counter}
  3. Admin envia a mensagem -> bot confirma e ativa

O bot atualiza o ASSUNTO (topic) do canal de texto configurado
com a mensagem, substituindo {counter} pelo total de membros
convertido com os emojis configurados por digito.
"""
from __future__ import annotations

import asyncio
import copy
import time
from datetime import datetime, timezone
from typing import Any

import discord
from discord.ext import commands, tasks

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------
MENU_INFO = {
    "name": "Contador de Membros",
    "description": "Atualiza o assunto de um canal de texto com o total de membros do servidor.",
}

SECTION     = "config_help_membercounter"
TITLE       = "Contador de Membros"
DESCRIPTION = "Atualiza o assunto de um canal de texto com o total de membros do servidor."

DEFAULTS: dict[str, Any] = {
    "enabled":           False,
    "topic_channel_id":  None,
    "topic_message":     None,
    "emojis":            {str(d): str(d) for d in range(10)},
    "last_topic_count":  None,
    "last_topic_update": 0.0,
}

# Cooldown entre atualizacoes do topic (segundos)
_COOLDOWN_TOPIC = 60

# Cores
_COR_BRANCA    = 0xFFFFFF
_COR_ATIVA     = 0x248046
_COR_DESATIVA  = 0xED4245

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
    emojis = section.setdefault("emojis", {})
    for d in range(10):
        k = str(d)
        if k not in emojis:
            emojis[k] = k
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


# ---------------------------------------------------------------------------
# Helpers de UI
# ---------------------------------------------------------------------------

def _footer(embed: discord.Embed, guild: discord.Guild, bot: Any) -> None:
    icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=guild.name, icon_url=icon or discord.Embed.Empty)
    if bot.user and bot.user.avatar:
        embed.set_thumbnail(url=bot.user.avatar.url)
    embed.timestamp = datetime.now(timezone.utc)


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


def _parse_channel(guild: discord.Guild, text: str) -> discord.abc.GuildChannel | None:
    text = text.strip().lstrip("<#").rstrip(">")
    try:
        return guild.get_channel(int(text))
    except (ValueError, AttributeError):
        return None


def _digitos_para_emojis(numero: int, emojis: dict[str, str]) -> str:
    return "".join(emojis.get(d, d) for d in str(numero))


def _build_topic(cfg: dict[str, Any], member_count: int) -> str:
    emojis = cfg.get("emojis", {str(d): str(d) for d in range(10)})
    msg    = cfg.get("topic_message") or ""
    if not msg:
        return _digitos_para_emojis(member_count, emojis)
    if "{counter}" in msg:
        converted = _digitos_para_emojis(member_count, emojis)
        return msg.replace("{counter}", converted)
    return msg


# ---------------------------------------------------------------------------
# Embeds
# ---------------------------------------------------------------------------

def _embed_principal(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    enabled  = cfg.get("enabled", False)
    status   = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"
    color    = _COR_ATIVA if enabled else _COR_DESATIVA

    ch_txt   = guild.get_channel(cfg["topic_channel_id"]) if cfg.get("topic_channel_id") else None
    val_txt  = ch_txt.mention if ch_txt else "<a:81101loading:1513668187659567294>"

    # Usando os caracteres Unicode reais dos emojis para garantir a renderização no embed
    emojis_padrao = {
        "0": "0️⃣", "1": "1️⃣", "2": "2️⃣", "3": "3️⃣", "4": "4️⃣",
        "5": "5️⃣", "6": "6️⃣", "7": "7️⃣", "8": "8️⃣", "9": "9️⃣"
    }
    
    # Pega os emojis salvos no banco de dados (se houver)
    emojis_salvos = cfg.get("emojis", {})
    
    # Monta a linha verificando um por um
    lista_emojis = []
    for d in range(10):
        chave = str(d)
        emoji_atual = emojis_salvos.get(chave, chave)
        
        # Se o emoji salvo for igual ao número puro (ex: está salvo "1" em vez do emoji),
        # nós forçamos a usar o emoji visual azul padrão.
        if emoji_atual == chave:
            emoji_atual = emojis_padrao[chave]
            
        lista_emojis.append(emoji_atual)
        
    emojis_linha = " ".join(lista_emojis)

    total    = guild.member_count or 0
    preview  = _build_topic(cfg, total)
    msg_val  = cfg.get("topic_message") or "Nao foi definida."

    embed = discord.Embed(
        title="Contador de Membros",
        description=(
            f"**Status:** {status}\n"
            f"**Canal do Contador:** {val_txt}\n"
            f"**Emojis:** {emojis_linha}"
        ),
        color=color,
    )
    embed.add_field(
        name="Mensagem:",
        value=f"```\n{msg_val}\n```",
        inline=False,
    )
    if cfg.get("topic_channel_id") and cfg.get("topic_message"):
        embed.add_field(
            name="Preview do assunto:",
            value=f"`{preview}`",
            inline=False,
        )
    _footer(embed, guild, bot)
    return embed


def _embed_branco(titulo: str, descricao: str, guild: discord.Guild, bot: Any) -> discord.Embed:
    """Embed branco padrao para todas as etapas do fluxo guiado."""
    embed = discord.Embed(title=titulo, description=descricao, color=_COR_BRANCA)
    _footer(embed, guild, bot)
    return embed


def _build_menu_principal(bot: Any, owner_id: int, guild: discord.Guild):
    cfg   = _cfg(bot, guild.id)
    embed = _embed_principal(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id, guild)
    return embed, view


def _embed_branco(titulo: str, descricao: str, guild: discord.Guild, bot: Any) -> discord.Embed:
    """Embed branco padrao para todas as etapas do fluxo guiado."""
    embed = discord.Embed(title=titulo, description=descricao, color=_COR_BRANCA)
    _footer(embed, guild, bot)
    return embed


def _build_menu_principal(bot: Any, owner_id: int, guild: discord.Guild):
    cfg   = _cfg(bot, guild.id)
    embed = _embed_principal(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id, guild)
    return embed, view

# ---------------------------------------------------------------------------
# Alias de compatibilidade com o framework do OrionBot
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot: Any, config: Any, owner_id: int | None = None):
    cfg   = _cfg(bot, guild.id)
    embed = _embed_principal(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id or 0, guild)
    return embed, view


class ConfigView:
    pass


# ---------------------------------------------------------------------------
# MENU PRINCIPAL
# Linha 0: Voltar | Ativar | Definir Canal | Configurar Mensagem | Configurar Emojis
# Linha 1: Resetar Tudo
# ---------------------------------------------------------------------------

class MenuPrincipalView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # O botão 'Voltar' foi removido daqui para evitar duplicação, 
    # já que o seu bot provavelmente já adiciona um automaticamente.

    @discord.ui.button(label="Ativar", style=discord.ButtonStyle.primary, row=0)
    async def btn_ativar(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(self.bot)
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Definir Canal", style=discord.ButtonStyle.secondary, row=0)
    async def btn_canal(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_canal(self.bot, i, self.owner_id)

    @discord.ui.button(label="Configurar Mensagem", style=discord.ButtonStyle.secondary, row=0)
    async def btn_mensagem(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_configurar_mensagem(self.bot, i, self.owner_id)

    @discord.ui.button(label="Configurar Emojis", style=discord.ButtonStyle.secondary, row=0)
    async def btn_emojis(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_emojis_panel(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)
    async def btn_resetar(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_resetar(self.bot, i, self.owner_id)


# ---------------------------------------------------------------------------
# FLUXO GUIADO: Definir Canal de Texto
# Etapa unica: bot pede o canal via embed branco -> usuario menciona -> bot confirma
# ---------------------------------------------------------------------------

async def _fluxo_definir_canal(bot: Any, i: discord.Interaction, owner_id: int) -> None:
    panel_msg = i.message
    guild     = i.guild

    # Etapa 1: embed branco pedindo o canal
    embed_pede = _embed_branco(
        titulo="Definir Canal do Contador",
        descricao=(
            "Mencione o canal de texto onde o assunto sera atualizado com o contador de membros.\n\n"
            "Exemplo: `#contador-membros`\n\n"
            "Para remover o canal atual, envie: `remover`\n\n"
            "Aguardando sua resposta por 60 segundos."
        ),
        guild=guild,
        bot=bot,
    )
    msg_guia = await i.followup.send(embed=embed_pede, ephemeral=True)

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=60)
    except asyncio.TimeoutError:
        embed_timeout = _embed_branco(
            "Tempo Esgotado",
            "Nenhum canal foi informado. A operacao foi cancelada.",
            guild, bot,
        )
        try:
            await msg_guia.edit(embed=embed_timeout)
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
        cfg["topic_channel_id"]  = None
        cfg["last_topic_count"]  = None
        cfg["last_topic_update"] = 0.0
        _save(bot)
        embed_ok = _embed_branco(
            "Canal Removido",
            "O canal do contador foi removido com sucesso.",
            guild, bot,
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

    ch = _parse_channel(guild, texto)
    if ch is None or not isinstance(ch, discord.TextChannel):
        embed_err = _embed_branco(
            "Canal Invalido",
            (
                "Nao foi possivel encontrar um canal de texto com essa informacao.\n\n"
                "Certifique-se de mencionar um canal de texto valido (ex: `#meu-canal`) e tente novamente."
            ),
            guild, bot,
        )
        try:
            await msg_guia.edit(embed=embed_err)
        except Exception:
            pass
        return

    cfg["topic_channel_id"]  = ch.id
    cfg["last_topic_count"]  = None
    cfg["last_topic_update"] = 0.0
    _save(bot)

    embed_ok = _embed_branco(
        "Canal Definido",
        (
            f"O canal {ch.mention} foi definido como canal do contador.\n\n"
            "O assunto do canal sera atualizado automaticamente com a mensagem configurada.\n\n"
            "Use o botao **Configurar Mensagem** para definir o texto do assunto."
        ),
        guild, bot,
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

    await _aplicar_contador(bot, guild, forcar=True)


# ---------------------------------------------------------------------------
# FLUXO GUIADO: Configurar Mensagem do Assunto
# Etapa unica: bot explica o {counter} via embed branco -> usuario envia -> bot confirma
# ---------------------------------------------------------------------------

async def _fluxo_configurar_mensagem(bot: Any, i: discord.Interaction, owner_id: int) -> None:
    panel_msg = i.message
    guild     = i.guild

    cfg = _cfg(bot, guild.id)
    ch  = guild.get_channel(cfg.get("topic_channel_id") or 0) if cfg.get("topic_channel_id") else None
    canal_info = f"Canal atual: {ch.mention}" if ch else "Nenhum canal definido ainda."

    # Embed branco explicando o {counter}
    embed_pede = _embed_branco(
        titulo="Configurar Mensagem do Assunto",
        descricao=(
            f"{canal_info}\n\n"
            "Defina o texto que aparecera no assunto do canal.\n\n"
            "Use `{counter}` para inserir o total de membros com os emojis configurados.\n\n"
            "Exemplos:\n"
            "`Servidor com {counter} membros`\n"
            "`Total de membros: {counter}`\n"
            "`{counter} membros registrados`\n\n"
            "Para remover a mensagem atual, envie: `remover`\n\n"
            "Aguardando sua resposta por 60 segundos."
        ),
        guild=guild,
        bot=bot,
    )
    msg_guia = await i.followup.send(embed=embed_pede, ephemeral=True)

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=60)
    except asyncio.TimeoutError:
        embed_timeout = _embed_branco(
            "Tempo Esgotado",
            "Nenhuma mensagem foi informada. A operacao foi cancelada.",
            guild, bot,
        )
        try:
            await msg_guia.edit(embed=embed_timeout)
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

    if texto.lower() == "remover":
        cfg["topic_message"] = None
        _save(bot)
        embed_ok = _embed_branco(
            "Mensagem Removida",
            "A mensagem do assunto foi removida. O contador exibira apenas os numeros.",
            guild, bot,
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
        await _aplicar_contador(bot, guild, forcar=True)
        return

    if len(texto) > 1024:
        embed_err = _embed_branco(
            "Mensagem Muito Longa",
            (
                f"A mensagem possui {len(texto)} caracteres.\n\n"
                "O limite do assunto de canal no Discord e de 1024 caracteres.\n\n"
                "Reduza o texto e tente novamente."
            ),
            guild, bot,
        )
        try:
            await msg_guia.edit(embed=embed_err)
        except Exception:
            pass
        return

    cfg["topic_message"] = texto
    _save(bot)

    total   = guild.member_count or 0
    preview = _build_topic(cfg, total)

    embed_ok = _embed_branco(
        "Mensagem Configurada",
        (
            f"A mensagem do assunto foi definida com sucesso.\n\n"
            f"**Texto configurado:**\n```\n{texto}\n```\n"
            f"**Preview atual:**\n`{preview}`\n\n"
            "O assunto do canal sera atualizado automaticamente."
        ),
        guild, bot,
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

    await _aplicar_contador(bot, guild, forcar=True)


# ---------------------------------------------------------------------------
# FLUXO GUIADO: Resetar Tudo
# ---------------------------------------------------------------------------

async def _fluxo_resetar(bot: Any, i: discord.Interaction, owner_id: int) -> None:
    panel_msg = i.message
    guild     = i.guild

    embed_pede = _embed_branco(
        titulo="Resetar Configuracoes",
        descricao=(
            "Esta acao ira remover todas as configuracoes do Contador de Membros, incluindo:\n\n"
            "- Canal do contador\n"
            "- Mensagem do assunto\n"
            "- Emojis personalizados\n\n"
            "Para confirmar, envie: `sim`\n"
            "Para cancelar, envie qualquer outra coisa.\n\n"
            "Aguardando sua resposta por 30 segundos."
        ),
        guild=guild,
        bot=bot,
    )
    msg_guia = await i.followup.send(embed=embed_pede, ephemeral=True)

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=30)
    except asyncio.TimeoutError:
        embed_timeout = _embed_branco(
            "Tempo Esgotado",
            "Nenhuma confirmacao recebida. A operacao foi cancelada.",
            guild, bot,
        )
        try:
            await msg_guia.edit(embed=embed_timeout)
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
        embed_cancel = _embed_branco(
            "Operacao Cancelada",
            "O reset foi cancelado. Nenhuma configuracao foi alterada.",
            guild, bot,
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

    embed_ok = _embed_branco(
        "Configuracoes Resetadas",
        "Todas as configuracoes do Contador de Membros foram removidas com sucesso.",
        guild, bot,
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
# PAINEL DE EMOJIS
# ---------------------------------------------------------------------------

def _build_emojis_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    emojis      = cfg.get("emojis", {str(d): str(d) for d in range(10)})
    emojis_desc = "  ".join(f"{d} {emojis.get(str(d), str(d))}" for d in range(10))
    total       = guild.member_count or 0
    preview     = _build_topic(cfg, total)

    embed = discord.Embed(
        title="Configurar Emojis",
        description=(
            "Configure o emoji correspondente a cada digito (0 a 9).\n"
            "Cada digito do total de membros sera substituido pelo emoji configurado.\n\n"
            f"**<:info:1513674628629794889> Emojis atuais:**\n{emojis_desc}\n\n"
            f"**<:info:1513674628629794889> Preview atual:** `{preview}`"
        ),
        color=_COR_BRANCA,
    )
    embed.add_field(
        name="<:info:1513674628629794889> Como configurar",
        value=(
            "Clique em **Definir Emoji** e envie o par `numero emoji` (um por linha).\n\n"
            "Exemplo:\n`0 0️⃣`\n`5 <:five:123456789>`"
        ),
        inline=False,
    )
    _footer(embed, guild, bot)
    return embed


def _build_emojis_panel(bot: Any, owner_id: int, guild: discord.Guild):
    cfg   = _cfg(bot, guild.id)
    embed = _build_emojis_embed(guild, bot, cfg)
    view  = EmojisView(bot, owner_id, guild)
    return embed, view


class EmojisView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    @discord.ui.button(label="Definir Emoji", style=discord.ButtonStyle.primary, row=0)
    async def btn_definir(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_emojis(self.bot, i, self.owner_id)

    @discord.ui.button(label="Resetar Emojis", style=discord.ButtonStyle.danger, row=0)
    async def btn_resetar_emojis(self, i: discord.Interaction, b: discord.ui.Button):
        cfg           = _cfg(self.bot, i.guild.id)
        cfg["emojis"] = {str(d): str(d) for d in range(10)}
        _save(self.bot)
        embed, view = _build_emojis_panel(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)
        await i.followup.send("Emojis resetados para os valores padrao.", ephemeral=True)
        await _aplicar_contador(self.bot, i.guild, forcar=True)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)


# ---------------------------------------------------------------------------
# FLUXO GUIADO: Definir Emojis
# ---------------------------------------------------------------------------

async def _fluxo_definir_emojis(bot: Any, i: discord.Interaction, owner_id: int) -> None:
    panel_msg = i.message
    guild     = i.guild

    embed_pede = _embed_branco(
        titulo="Definir Emojis",
        descricao=(
            "Envie um ou mais pares `numero emoji`, um por linha.\n\n"
            "Exemplos:\n"
            "`0 0️⃣`\n"
            "`1 1️⃣`\n"
            "`5 <:five:123456789>`\n\n"
            "Para cancelar, envie: `cancelar`\n\n"
            "Aguardando sua resposta por 120 segundos."
        ),
        guild=guild,
        bot=bot,
    )
    msg_guia = await i.followup.send(embed=embed_pede, ephemeral=True)

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=120)
    except asyncio.TimeoutError:
        embed_timeout = _embed_branco(
            "Tempo Esgotado",
            "Nenhuma entrada recebida. A operacao foi cancelada.",
            guild, bot,
        )
        try:
            await msg_guia.edit(embed=embed_timeout)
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
    if texto.lower() == "cancelar":
        embed_cancel = _embed_branco(
            "Operacao Cancelada",
            "A definicao de emojis foi cancelada.",
            guild, bot,
        )
        try:
            await msg_guia.edit(embed=embed_cancel)
        except Exception:
            pass
        return

    cfg    = _cfg(bot, guild.id)
    emojis = cfg.get("emojis", {str(d): str(d) for d in range(10)})
    erros, atualizados = [], []

    for linha in texto.splitlines():
        linha = linha.strip()
        if not linha:
            continue
        partes = linha.split(None, 1)
        if len(partes) < 2:
            erros.append(f"Formato invalido: `{linha}` (use `numero emoji`)")
            continue
        digito_str, emoji_str = partes[0].strip(), partes[1].strip()
        if digito_str not in [str(d) for d in range(10)]:
            erros.append(f"Digito invalido: `{digito_str}` (deve ser 0 a 9)")
            continue
        if not emoji_str:
            erros.append(f"Emoji vazio para o digito `{digito_str}`")
            continue
        emojis[digito_str] = emoji_str
        atualizados.append(f"`{digito_str}` -> {emoji_str}")

    if not atualizados and erros:
        embed_err = _embed_branco(
            "Nenhum Emoji Atualizado",
            "Erros encontrados:\n\n" + "\n".join(erros),
            guild, bot,
        )
        try:
            await msg_guia.edit(embed=embed_err)
        except Exception:
            pass
        return

    cfg["emojis"] = emojis
    _save(bot)

    total   = guild.member_count or 0
    preview = _build_topic(cfg, total)

    linhas_ok  = "\n".join(atualizados)
    linhas_err = ("\n\nErros encontrados:\n" + "\n".join(erros)) if erros else ""

    embed_ok = _embed_branco(
        "Emojis Atualizados",
        (
            f"Os seguintes emojis foram configurados:\n\n{linhas_ok}"
            f"{linhas_err}\n\n"
            f"**Preview atual:** `{preview}`"
        ),
        guild, bot,
    )
    try:
        await msg_guia.edit(embed=embed_ok)
    except Exception:
        pass

    embed_emojis, view_emojis = _build_emojis_panel(bot, owner_id, guild)
    try:
        await panel_msg.edit(embed=embed_emojis, view=view_emojis)
    except Exception:
        pass

    await _aplicar_contador(bot, guild, forcar=True)


# ---------------------------------------------------------------------------
# Logica de atualizacao do assunto do canal de texto
# ---------------------------------------------------------------------------

async def _aplicar_contador(bot: Any, guild: discord.Guild, forcar: bool = False) -> None:
    """
    Atualiza o ASSUNTO (topic) do canal de texto configurado.
    forcar=True ignora cooldown (usado apos mudancas de config).
    """
    cfg = _cfg(bot, guild.id)
    if not cfg.get("enabled", False):
        return

    ch_id = cfg.get("topic_channel_id")
    if not ch_id:
        return

    ch = guild.get_channel(ch_id)
    if not isinstance(ch, discord.TextChannel):
        return

    total = guild.member_count
    if total is None:
        return

    agora  = time.time()
    ultimo = cfg.get("last_topic_update", 0.0)

    if not forcar:
        if agora - ultimo < _COOLDOWN_TOPIC:
            return
        if cfg.get("last_topic_count") == total:
            return

    novo_topic = _build_topic(cfg, total)[:1024]

    if (ch.topic or "") == novo_topic and not forcar:
        cfg["last_topic_count"]  = total
        cfg["last_topic_update"] = agora
        _save(bot)
        return

    try:
        await ch.edit(topic=novo_topic)
        cfg["last_topic_count"]  = total
        cfg["last_topic_update"] = agora
        _save(bot)
    except discord.Forbidden:
        pass
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------

class ContadorDeMembrosListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self._tarefa_periodica.start()

    def cog_unload(self) -> None:
        self._tarefa_periodica.cancel()

    @tasks.loop(minutes=5)
    async def _tarefa_periodica(self) -> None:
        for guild in self.bot.guilds:
            try:
                await _aplicar_contador(self.bot, guild)
            except Exception:
                pass

    @_tarefa_periodica.before_loop
    async def _before_tarefa(self) -> None:
        await self.bot.wait_until_ready()

    @commands.hybrid_command(
        name="membercounter",
        description="Abre o painel do Contador de Membros.",
    )
    async def membercounter(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_channels
        ):
            await ctx.send("Voce nao tem permissao para usar este comando.", ephemeral=True)
            return
        embed, view = _build_menu_principal(self.bot, ctx.author.id, ctx.guild)
        await ctx.send(embed=embed, view=view, ephemeral=True)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        await _aplicar_contador(self.bot, member.guild)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        await _aplicar_contador(self.bot, member.guild)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
async def setup(bot: Any) -> None:
    await bot.add_cog(ContadorDeMembrosListener(bot))