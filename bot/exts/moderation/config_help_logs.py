"""
config_help_logs.py - Modulo de Logs / Central de Configuracoes (OrionBot)

Categorias de log disponiveis (estilo "Central de Configuracoes"):
  - Banimentos e expulsoes: Banimentos, Desbanimentos, Expulsoes
  - Cargos: Criar, Deletar, Editar, Adicionar (em membro), Remover (de membro)
  - Canais: Criar, Deletar, Atualizar
  - Membros silenciados: Silenciados chat (timeout), Silenciados voz (mute)
  - Bots adicionados
  - Entrada e Saida: Entrada de membros, Saida de membros
  - Mensagens: Mensagens apagadas (com recuperacao de midia), Mensagens atualizadas
  - Trafego de voz: entrada/saida/mudanca de canal de voz

Cada item tem um canal configuravel individualmente via fluxo guiado
(mencione o canal ou envie o ID; envie "remover" para limpar).

Os embeds de log seguem o layout: foto de perfil no thumbnail (canto
superior direito), nome do servidor no titulo, icone do servidor + nome +
data no rodape.
"""
from __future__ import annotations

import asyncio
import copy
import time
from datetime import datetime, timezone
from io import BytesIO
from typing import Any, Awaitable, Callable

import discord
from discord.ext import commands, tasks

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

_COR_BRANCA = 0xFFFFFF

# ---------------------------------------------------------------------------
# Chaves de canal por tipo de log
# ---------------------------------------------------------------------------

_KEY_BAN            = "log_ban_channel_id"
_KEY_UNBAN          = "log_unban_channel_id"
_KEY_KICK           = "log_kick_channel_id"

_KEY_ROLE_CREATE    = "log_role_create_channel_id"
_KEY_ROLE_DELETE    = "log_role_delete_channel_id"
_KEY_ROLE_EDIT      = "log_role_edit_channel_id"
_KEY_ROLE_ADD       = "log_role_add_channel_id"
_KEY_ROLE_REMOVE    = "log_role_remove_channel_id"

_KEY_CH_CREATE      = "log_channel_create_channel_id"
_KEY_CH_DELETE      = "log_channel_delete_channel_id"
_KEY_CH_UPDATE      = "log_channel_update_channel_id"

_KEY_MUTE_CHAT      = "log_mute_chat_channel_id"
_KEY_MUTE_VOICE     = "log_mute_voice_channel_id"

_KEY_BOT_ADD        = "log_bot_add_channel_id"

_KEY_MEMBER_JOIN    = "log_member_join_channel_id"
_KEY_MEMBER_LEAVE   = "log_member_leave_channel_id"

_KEY_MSG_DELETE     = "log_msg_delete_channel_id"
_KEY_MSG_EDIT       = "log_msg_edit_channel_id"

_KEY_VOICE_TRAFFIC  = "log_voice_channel_id"

DEFAULTS: dict[str, Any] = {
    _KEY_BAN: None, _KEY_UNBAN: None, _KEY_KICK: None,
    _KEY_ROLE_CREATE: None, _KEY_ROLE_DELETE: None, _KEY_ROLE_EDIT: None,
    _KEY_ROLE_ADD: None, _KEY_ROLE_REMOVE: None,
    _KEY_CH_CREATE: None, _KEY_CH_DELETE: None, _KEY_CH_UPDATE: None,
    _KEY_MUTE_CHAT: None, _KEY_MUTE_VOICE: None,
    _KEY_BOT_ADD: None,
    _KEY_MEMBER_JOIN: None, _KEY_MEMBER_LEAVE: None,
    _KEY_MSG_DELETE: None, _KEY_MSG_EDIT: None,
    _KEY_VOICE_TRAFFIC: None,
}

# ---------------------------------------------------------------------------
# Estrutura das categorias (usada para montar o embed principal e os botoes)
# ---------------------------------------------------------------------------
# Cada categoria tem: titulo do campo no embed, emoji, e a lista de itens
# (config_key, label). "botao" indica como a categoria aparece na barra de
# botoes do painel principal:
#   - "submenu"  -> um botao que abre um submenu com um botao por item
#   - "direto"   -> um botao por item, direto ja abre o fluxo de canal
CATEGORIAS: list[dict[str, Any]] = [
    {
        "id": "banimentos",
        "titulo": "Banimentos e expulsões",
        "emoji": "\U0001f6d1",
        "modo_botao": "submenu",
        "label_botao": "Banimentos",
        "itens": [
            (_KEY_BAN, "Banimentos"),
            (_KEY_UNBAN, "Desbanimentos"),
            (_KEY_KICK, "Expulsões"),
        ],
    },
    {
        "id": "cargos",
        "titulo": "Cargos",
        "emoji": "\U0001f3f7\ufe0f",
        "modo_botao": "submenu",
        "label_botao": "Cargos",
        "itens": [
            (_KEY_ROLE_CREATE, "Criar cargos"),
            (_KEY_ROLE_DELETE, "Deletar cargos"),
            (_KEY_ROLE_EDIT, "Editar cargos"),
            (_KEY_ROLE_ADD, "Adicionar cargos"),
            (_KEY_ROLE_REMOVE, "Remover Cargos"),
        ],
    },
    {
        "id": "canais",
        "titulo": "Canais",
        "emoji": "\U0001f4c1",
        "modo_botao": "submenu",
        "label_botao": "Canais",
        "itens": [
            (_KEY_CH_CREATE, "Criar canais"),
            (_KEY_CH_DELETE, "Deletar canais"),
            (_KEY_CH_UPDATE, "Atualizar canais"),
        ],
    },
    {
        "id": "silenciados",
        "titulo": "Membros silenciados",
        "emoji": "\U0001f507",
        "modo_botao": "submenu",
        "label_botao": "Membros Silenciados",
        "itens": [
            (_KEY_MUTE_CHAT, "Silenciados chat"),
            (_KEY_MUTE_VOICE, "Silenciados voz"),
        ],
    },
    {
        "id": "bots",
        "titulo": "Bots adicionados",
        "emoji": "\U0001f916",
        "modo_botao": "direto",
        "itens": [
            (_KEY_BOT_ADD, "Bots adicionados"),
        ],
    },
    {
        "id": "entrada_saida",
        "titulo": "Entrada e Saída",
        "emoji": "\U0001f6aa",
        "modo_botao": "direto",
        "itens": [
            (_KEY_MEMBER_JOIN, "Entrada de membros"),
            (_KEY_MEMBER_LEAVE, "Saída de membros"),
        ],
    },
    {
        "id": "mensagens",
        "titulo": "Mensagens",
        "emoji": "#️⃣",
        "modo_botao": "submenu",
        "label_botao": "Mensagens",
        "itens": [
            (_KEY_MSG_DELETE, "Mensagens apagadas"),
            (_KEY_MSG_EDIT, "Mensagens atualizadas"),
        ],
    },
    {
        "id": "voz",
        "titulo": "Tráfego de voz",
        "emoji": "\U0001f50a",
        "modo_botao": "direto",
        "itens": [
            (_KEY_VOICE_TRAFFIC, "Tráfego de voz"),
        ],
    },
]

# Cache de midia (imagem/gif/video) para recuperar em mensagens deletadas
_MIDIA_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".mov", ".webm")
_ATTACHMENT_MAX_SIZE = 8 * 1024 * 1024   # 8 MB por anexo (limite padrao de upload)
_ATTACHMENT_CACHE_MAX_AGE = 2 * 3600     # 2 horas
_MAX_CACHED_MESSAGES = 200               # limite de mensagens guardadas em memoria

_IMG_GIF_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")

# Janela de tempo para associar um member_remove a uma entrada de auditoria
# de kick/ban (heuristica padrao: se o audit log tiver uma entrada recente
# o suficiente com o membro como alvo, tratamos como expulsao/banimento).
_AUDIT_LOOKUP_WINDOW_SECONDS = 5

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
# Helpers de midia
# ---------------------------------------------------------------------------

def _is_midia(attachment: discord.Attachment) -> bool:
    if attachment.content_type:
        return attachment.content_type.startswith("image/") or attachment.content_type.startswith("video/")
    return attachment.filename.lower().endswith(_MIDIA_EXTS)


def _is_imagem_ou_gif(filename: str) -> bool:
    return filename.lower().endswith(_IMG_GIF_EXTS)


# ---------------------------------------------------------------------------
# Helpers de UI
# ---------------------------------------------------------------------------

def _footer(embed: discord.Embed, guild: discord.Guild) -> None:
    """Rodape padrao: icone do servidor + nome do servidor + data."""
    icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=guild.name, icon_url=icon)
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
    embed.set_footer(text=guild.name, icon_url=icon)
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
        return "Nenhum canal"
    ch = guild.get_channel(channel_id)
    return ch.mention if ch else "Canal removido"


# ---------------------------------------------------------------------------
# Embed do painel principal — "Central de Configuracoes"
# ---------------------------------------------------------------------------

def _build_main_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    embed = discord.Embed(
        title=f"Central de Configurações - {guild.name}",
        color=_COR_BRANCA,
    )
    embed.set_author(name=f"Central de Configurações - {guild.name}", icon_url=guild.icon.url if guild.icon else None)
    if bot.user is not None:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    for categoria in CATEGORIAS:
        linhas = [
            f"{label} » {_canal_str(guild, cfg.get(key))}"
            for key, label in categoria["itens"]
        ]
        embed.add_field(
            name=f"{categoria['emoji']} {categoria['titulo']}",
            value="\n".join(linhas),
            inline=False,
        )

    _footer(embed, guild)
    return embed


def _build_sub_embed(guild: discord.Guild, categoria: dict[str, Any], cfg: dict[str, Any]) -> discord.Embed:
    linhas = [
        f"{label} » {_canal_str(guild, cfg.get(key))}"
        for key, label in categoria["itens"]
    ]
    embed = discord.Embed(
        title=f"{categoria['emoji']} {categoria['titulo']}",
        description="\n".join(linhas),
        color=_COR_BRANCA,
    )
    _footer(embed, guild)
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
    return _build_menu_principal(bot, owner_id or 0, guild)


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
    voltar_builder: Callable[[], Any],
) -> None:
    """
    Fluxo guiado padrao para qualquer tipo de log:
    - Exibe embed branco pedindo o canal
    - Aguarda mencao ou ID
    - Salva e atualiza o painel (principal ou submenu, conforme voltar_builder)

    `voltar_builder` e uma funcao sem argumentos que retorna (embed, view)
    do painel para o qual devemos voltar apos a configuracao (o painel
    principal ou o submenu da categoria de onde o fluxo foi iniciado).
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
        embed_main, view_main = voltar_builder()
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
        f"Os logs de **{nome_log}** serao enviados para {ch.mention}.",
        guild,
    )
    try:
        await msg_guia.edit(embed=embed_ok)
    except Exception:
        pass

    embed_main, view_main = voltar_builder()
    try:
        await panel_msg.edit(embed=embed_main, view=view_main)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Submenu generico (usado por categorias com mais de 1 item: Banimentos,
# Cargos, Canais, Membros Silenciados, Mensagens)
# ---------------------------------------------------------------------------

class _SubMenuView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild, categoria: dict[str, Any]) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self.categoria = categoria

        for config_key, label in categoria["itens"]:
            btn = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary, row=0)
            btn.callback = self._make_callback(config_key, label)
            self.add_item(btn)

        voltar_btn = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.success, row=1)
        voltar_btn.callback = self._on_voltar
        self.add_item(voltar_btn)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    def _make_callback(self, config_key: str, label: str) -> Callable[[discord.Interaction], Awaitable[None]]:
        async def _cb(i: discord.Interaction) -> None:
            await i.response.defer(ephemeral=True, thinking=False)
            await _fluxo_definir_canal(
                self.bot, i, self.owner_id,
                config_key=config_key,
                nome_log=label,
                voltar_builder=self._build_self,
            )
        return _cb

    def _build_self(self):
        cfg = _cfg(self.bot, self.guild.id)
        embed = _build_sub_embed(self.guild, self.categoria, cfg)
        view = _SubMenuView(self.bot, self.owner_id, self.guild, self.categoria)
        return embed, view

    async def _on_voltar(self, i: discord.Interaction) -> None:
        embed, view = _build_menu_principal(self.bot, self.owner_id, self.guild)
        await _update(i, embed, view)


# ---------------------------------------------------------------------------
# MENU PRINCIPAL
# Linha 0: Banimentos | Cargos | Canais | Mensagens | Trafego de voz
# Linha 1: Bots Adicionados | Entrada de Membros | Saida de Membros |
#          Membros Silenciados | Voltar
# ---------------------------------------------------------------------------

def _categoria_por_id(cat_id: str) -> dict[str, Any]:
    return next(c for c in CATEGORIAS if c["id"] == cat_id)


class MenuPrincipalView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    async def _abrir_submenu(self, i: discord.Interaction, cat_id: str) -> None:
        categoria = _categoria_por_id(cat_id)
        cfg = _cfg(self.bot, i.guild.id)
        embed = _build_sub_embed(i.guild, categoria, cfg)
        view = _SubMenuView(self.bot, self.owner_id, i.guild, categoria)
        await i.response.edit_message(embed=embed, view=view)

    async def _abrir_fluxo_direto(self, i: discord.Interaction, config_key: str, nome_log: str) -> None:
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_definir_canal(
            self.bot, i, self.owner_id,
            config_key=config_key,
            nome_log=nome_log,
            voltar_builder=lambda: _build_menu_principal(self.bot, self.owner_id, self.guild),
        )

    # ── Linha 0 ─────────────────────────────────────────────────────────
    @discord.ui.button(label="Banimentos", style=discord.ButtonStyle.secondary, row=0)
    async def btn_banimentos(self, i: discord.Interaction, b: discord.ui.Button):
        await self._abrir_submenu(i, "banimentos")

    @discord.ui.button(label="Cargos", style=discord.ButtonStyle.secondary, row=0)
    async def btn_cargos(self, i: discord.Interaction, b: discord.ui.Button):
        await self._abrir_submenu(i, "cargos")

    @discord.ui.button(label="Canais", style=discord.ButtonStyle.secondary, row=0)
    async def btn_canais(self, i: discord.Interaction, b: discord.ui.Button):
        await self._abrir_submenu(i, "canais")

    @discord.ui.button(label="Mensagens", style=discord.ButtonStyle.secondary, row=0)
    async def btn_mensagens(self, i: discord.Interaction, b: discord.ui.Button):
        await self._abrir_submenu(i, "mensagens")

    @discord.ui.button(label="Tráfego de voz", style=discord.ButtonStyle.secondary, row=0)
    async def btn_trafego_voz(self, i: discord.Interaction, b: discord.ui.Button):
        await self._abrir_fluxo_direto(i, _KEY_VOICE_TRAFFIC, "Tráfego de voz")

    # ── Linha 1 ─────────────────────────────────────────────────────────
    @discord.ui.button(label="Bots Adicionados", style=discord.ButtonStyle.secondary, row=1)
    async def btn_bots_adicionados(self, i: discord.Interaction, b: discord.ui.Button):
        await self._abrir_fluxo_direto(i, _KEY_BOT_ADD, "Bots adicionados")

    @discord.ui.button(label="Entrada de Membros", style=discord.ButtonStyle.secondary, row=1)
    async def btn_entrada_membros(self, i: discord.Interaction, b: discord.ui.Button):
        await self._abrir_fluxo_direto(i, _KEY_MEMBER_JOIN, "Entrada de membros")

    @discord.ui.button(label="Saída de Membros", style=discord.ButtonStyle.secondary, row=1)
    async def btn_saida_membros(self, i: discord.Interaction, b: discord.ui.Button):
        await self._abrir_fluxo_direto(i, _KEY_MEMBER_LEAVE, "Saída de membros")

    @discord.ui.button(label="Membros Silenciados", style=discord.ButtonStyle.secondary, row=1)
    async def btn_membros_silenciados(self, i: discord.Interaction, b: discord.ui.Button):
        await self._abrir_submenu(i, "silenciados")

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.primary, row=1)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        if hasattr(self.bot, "open_module_menu"):
            await self.bot.open_module_menu(i)
        else:
            try:
                await i.response.edit_message(content="Painel fechado.", embed=None, view=None)
            except Exception:
                try:
                    await i.message.delete()
                except Exception:
                    pass
            self.stop()


# ---------------------------------------------------------------------------
# Helpers de envio de log
# ---------------------------------------------------------------------------

async def _send_log(
    bot: Any,
    guild: discord.Guild,
    config_key: str,
    embed: discord.Embed,
    *,
    files: list[discord.File] | None = None,
) -> None:
    """Envia o embed de log no canal configurado para aquele tipo."""
    cfg = _cfg(bot, guild.id)
    ch_id = cfg.get(config_key)
    if not ch_id:
        return
    ch = guild.get_channel(ch_id)
    if not isinstance(ch, discord.TextChannel):
        return
    try:
        await ch.send(embed=embed, files=files or [])
    except (discord.Forbidden, discord.HTTPException):
        pass


async def _buscar_executor_audit(
    guild: discord.Guild,
    action: discord.AuditLogAction,
    target_id: int,
) -> discord.User | None:
    """Procura no audit log recente quem executou uma acao sobre um alvo especifico."""
    try:
        async for entry in guild.audit_logs(action=action, limit=5):
            if entry.target and getattr(entry.target, "id", None) == target_id:
                idade = (datetime.now(timezone.utc) - entry.created_at).total_seconds()
                if idade <= _AUDIT_LOOKUP_WINDOW_SECONDS * 12:  # janela um pouco maior para achar o executor
                    return entry.user
    except (discord.Forbidden, discord.HTTPException):
        pass
    return None


# ---------------------------------------------------------------------------
# Listener Cog
# ---------------------------------------------------------------------------

class LogsListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        # message_id -> {"files": [(filename, bytes)], "cached_at": float}
        self._attachment_cache: dict[int, dict[str, Any]] = {}
        self._cache_cleanup_loop.start()

    def cog_unload(self) -> None:
        self._cache_cleanup_loop.cancel()

    @tasks.loop(minutes=30)
    async def _cache_cleanup_loop(self) -> None:
        now = time.monotonic()
        expirados = [
            mid for mid, data in self._attachment_cache.items()
            if now - data["cached_at"] > _ATTACHMENT_CACHE_MAX_AGE
        ]
        for mid in expirados:
            self._attachment_cache.pop(mid, None)

    @_cache_cleanup_loop.before_loop
    async def _before_cleanup(self) -> None:
        await self.bot.wait_until_ready()

    # =======================================================================
    # Mensagens (apagadas / atualizadas)
    # =======================================================================

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if not message.guild or message.author.bot:
            return
        if not message.attachments:
            return

        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get(_KEY_MSG_DELETE):
            return

        midia = [a for a in message.attachments if _is_midia(a)]
        if not midia:
            return

        arquivos: list[tuple[str, bytes]] = []
        for anexo in midia[:10]:
            if anexo.size > _ATTACHMENT_MAX_SIZE:
                continue
            try:
                dados = await anexo.read()
            except (discord.HTTPException, discord.NotFound):
                continue
            arquivos.append((anexo.filename, dados))

        if not arquivos:
            return

        self._attachment_cache[message.id] = {"files": arquivos, "cached_at": time.monotonic()}

        if len(self._attachment_cache) > _MAX_CACHED_MESSAGES:
            mais_antigo = next(iter(self._attachment_cache))
            self._attachment_cache.pop(mais_antigo, None)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if not after.guild or after.author.bot:
            return
        if before.content == after.content:
            return

        guild = after.guild
        user  = after.author
        embed = _embed_log(guild, user, "Mensagem Atualizada")

        embed.add_field(name="Usuario", value=f"{user.mention} (`{user.id}`)", inline=False)
        embed.add_field(name="Canal", value=after.channel.mention, inline=True)
        embed.add_field(name="Link da Mensagem", value=f"[Ir para a mensagem]({after.jump_url})", inline=True)
        embed.add_field(name="Antes", value=before.content[:1024] if before.content else "*Sem conteudo de texto*", inline=False)
        embed.add_field(name="Depois", value=after.content[:1024] if after.content else "*Sem conteudo de texto*", inline=False)

        await _send_log(self.bot, guild, _KEY_MSG_EDIT, embed)

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        if not message.guild or message.author.bot:
            return

        guild = message.guild
        user  = message.author
        embed = _embed_log(guild, user, "Mensagem Apagada")

        embed.add_field(name="Usuario", value=f"{user.mention} (`{user.id}`)", inline=False)
        embed.add_field(name="Canal", value=message.channel.mention, inline=True)
        conteudo = message.content[:1024] if message.content else "*Sem conteudo de texto*"
        embed.add_field(name="Conteudo Deletado", value=conteudo, inline=False)

        cache_entry = self._attachment_cache.pop(message.id, None)
        arquivos_discord: list[discord.File] = []

        if cache_entry:
            for filename, dados in cache_entry["files"]:
                arquivos_discord.append(discord.File(BytesIO(dados), filename=filename))

            embed.add_field(
                name=f"Midia Recuperada ({len(cache_entry['files'])})",
                value="A midia anexada foi recuperada e reenviada abaixo.",
                inline=False,
            )

            primeira_imagem = next((f for f in cache_entry["files"] if _is_imagem_ou_gif(f[0])), None)
            if primeira_imagem:
                embed.set_image(url=f"attachment://{primeira_imagem[0]}")

        elif message.attachments:
            nomes = "\n".join(a.filename for a in message.attachments)
            embed.add_field(name=f"Anexos ({len(message.attachments)})", value=nomes[:1024], inline=False)

        await _send_log(self.bot, guild, _KEY_MSG_DELETE, embed, files=arquivos_discord)

    # =======================================================================
    # Trafego de voz
    # =======================================================================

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

        # ── Mute/desmute de voz (silenciado por moderacao) ──────────────
        if before.mute != after.mute:
            titulo = "Membro Silenciado (Voz)" if after.mute else "Silenciamento de Voz Removido"
            embed = _embed_log(guild, member, titulo)
            embed.add_field(name="Usuario", value=f"{member.mention} (`{member.id}`)", inline=False)
            await _send_log(self.bot, guild, _KEY_MUTE_VOICE, embed)

        # ── Entrada/saida/mudanca de canal de voz ───────────────────────
        if before.channel is None and after.channel is not None:
            embed = _embed_log(guild, member, "Entrada em Canal de Voz")
            embed.add_field(name="Usuario", value=f"{member.mention} (`{member.id}`)", inline=False)
            embed.add_field(name="Canal", value=after.channel.mention, inline=True)
            await _send_log(self.bot, guild, _KEY_VOICE_TRAFFIC, embed)

        elif before.channel is not None and after.channel is None:
            embed = _embed_log(guild, member, "Saida de Canal de Voz")
            embed.add_field(name="Usuario", value=f"{member.mention} (`{member.id}`)", inline=False)
            embed.add_field(name="Canal", value=before.channel.mention, inline=True)
            await _send_log(self.bot, guild, _KEY_VOICE_TRAFFIC, embed)

        elif (
            before.channel is not None
            and after.channel is not None
            and before.channel.id != after.channel.id
        ):
            embed = _embed_log(guild, member, "Mudanca de Canal de Voz")
            embed.add_field(name="Usuario", value=f"{member.mention} (`{member.id}`)", inline=False)
            embed.add_field(name="Antes", value=before.channel.mention, inline=True)
            embed.add_field(name="Depois", value=after.channel.mention, inline=True)
            await _send_log(self.bot, guild, _KEY_VOICE_TRAFFIC, embed)

    # =======================================================================
    # Cargos: criar / deletar / editar / adicionar-remover em membro
    # =======================================================================

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role) -> None:
        guild = role.guild
        embed = discord.Embed(title=guild.name, color=_COR_BRANCA, timestamp=datetime.now(timezone.utc))
        embed.set_author(name="Cargo Criado")
        embed.add_field(name="Cargo", value=f"{role.mention} (`{role.id}`)", inline=False)
        embed.add_field(name="Cor", value=str(role.color), inline=True)
        _footer(embed, guild)
        await _send_log(self.bot, guild, _KEY_ROLE_CREATE, embed)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        guild = role.guild
        embed = discord.Embed(title=guild.name, color=_COR_BRANCA, timestamp=datetime.now(timezone.utc))
        embed.set_author(name="Cargo Deletado")
        embed.add_field(name="Cargo", value=f"**{role.name}** (`{role.id}`)", inline=False)
        _footer(embed, guild)
        await _send_log(self.bot, guild, _KEY_ROLE_DELETE, embed)

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role) -> None:
        if before.name == after.name and before.color == after.color and before.permissions == after.permissions and before.hoist == after.hoist and before.mentionable == after.mentionable:
            return

        guild = after.guild
        embed = discord.Embed(title=guild.name, color=_COR_BRANCA, timestamp=datetime.now(timezone.utc))
        embed.set_author(name="Cargo Editado")
        embed.add_field(name="Cargo", value=f"{after.mention} (`{after.id}`)", inline=False)

        if before.name != after.name:
            embed.add_field(name="Nome Antes", value=before.name, inline=True)
            embed.add_field(name="Nome Depois", value=after.name, inline=True)
        if before.color != after.color:
            embed.add_field(name="Cor Antes", value=str(before.color), inline=True)
            embed.add_field(name="Cor Depois", value=str(after.color), inline=True)
        if before.permissions != after.permissions:
            embed.add_field(name="Permissões", value="As permissões deste cargo foram alteradas.", inline=False)
        if before.hoist != after.hoist:
            embed.add_field(name="Exibir Separado", value=f"{before.hoist} → {after.hoist}", inline=True)
        if before.mentionable != after.mentionable:
            embed.add_field(name="Mencionavel", value=f"{before.mentionable} → {after.mentionable}", inline=True)

        _footer(embed, guild)
        await _send_log(self.bot, guild, _KEY_ROLE_EDIT, embed)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        guild = after.guild

        # ── Alteracao de cargos do membro ───────────────────────────────
        cargos_antes = set(before.roles)
        cargos_depois = set(after.roles)
        adicionados = [r for r in (cargos_depois - cargos_antes) if r.name != "@everyone"]
        removidos = [r for r in (cargos_antes - cargos_depois) if r.name != "@everyone"]

        if adicionados and not after.bot:
            embed = _embed_log(guild, after, "Cargo Adicionado a Membro")
            embed.add_field(name="Usuario", value=f"{after.mention} (`{after.id}`)", inline=False)
            embed.add_field(name="Cargo(s)", value=", ".join(r.mention for r in adicionados), inline=False)
            await _send_log(self.bot, guild, _KEY_ROLE_ADD, embed)

        if removidos and not after.bot:
            embed = _embed_log(guild, after, "Cargo Removido de Membro")
            embed.add_field(name="Usuario", value=f"{after.mention} (`{after.id}`)", inline=False)
            embed.add_field(name="Cargo(s)", value=", ".join(r.mention for r in removidos), inline=False)
            await _send_log(self.bot, guild, _KEY_ROLE_REMOVE, embed)

        if after.bot:
            return

        # ── Timeout (silenciado no chat) ────────────────────────────────
        if before.timed_out_until != after.timed_out_until:
            if after.timed_out_until is not None:
                embed = _embed_log(guild, after, "Membro Silenciado (Chat)")
                embed.add_field(name="Usuario", value=f"{after.mention} (`{after.id}`)", inline=False)
                embed.add_field(name="Expira em", value=f"<t:{int(after.timed_out_until.timestamp())}:R>", inline=True)
                await _send_log(self.bot, guild, _KEY_MUTE_CHAT, embed)
            else:
                embed = _embed_log(guild, after, "Silenciamento de Chat Removido")
                embed.add_field(name="Usuario", value=f"{after.mention} (`{after.id}`)", inline=False)
                await _send_log(self.bot, guild, _KEY_MUTE_CHAT, embed)

    # =======================================================================
    # Canais: criar / deletar / atualizar
    # =======================================================================

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        guild = channel.guild
        embed = discord.Embed(title=guild.name, color=_COR_BRANCA, timestamp=datetime.now(timezone.utc))
        embed.set_author(name="Canal Criado")
        mencao = channel.mention if isinstance(channel, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel, discord.ForumChannel)) else f"**{channel.name}**"
        embed.add_field(name="Canal", value=f"{mencao} (`{channel.id}`)", inline=False)
        embed.add_field(name="Tipo", value=str(channel.type).replace("_", " ").title(), inline=True)
        _footer(embed, guild)
        await _send_log(self.bot, guild, _KEY_CH_CREATE, embed)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        guild = channel.guild
        embed = discord.Embed(title=guild.name, color=_COR_BRANCA, timestamp=datetime.now(timezone.utc))
        embed.set_author(name="Canal Deletado")
        embed.add_field(name="Canal", value=f"**#{channel.name}** (`{channel.id}`)", inline=False)
        embed.add_field(name="Tipo", value=str(channel.type).replace("_", " ").title(), inline=True)
        _footer(embed, guild)
        await _send_log(self.bot, guild, _KEY_CH_DELETE, embed)

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel) -> None:
        if before.name == after.name and getattr(before, "topic", None) == getattr(after, "topic", None) and before.category == after.category:
            return

        guild = after.guild
        embed = discord.Embed(title=guild.name, color=_COR_BRANCA, timestamp=datetime.now(timezone.utc))
        embed.set_author(name="Canal Atualizado")
        mencao = after.mention if isinstance(after, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel, discord.ForumChannel)) else f"**{after.name}**"
        embed.add_field(name="Canal", value=f"{mencao} (`{after.id}`)", inline=False)

        if before.name != after.name:
            embed.add_field(name="Nome Antes", value=before.name, inline=True)
            embed.add_field(name="Nome Depois", value=after.name, inline=True)
        if getattr(before, "topic", None) != getattr(after, "topic", None):
            embed.add_field(name="Topico Antes", value=(getattr(before, "topic", None) or "*Nenhum*")[:1024], inline=False)
            embed.add_field(name="Topico Depois", value=(getattr(after, "topic", None) or "*Nenhum*")[:1024], inline=False)
        if before.category != after.category:
            embed.add_field(name="Categoria Antes", value=before.category.name if before.category else "*Nenhuma*", inline=True)
            embed.add_field(name="Categoria Depois", value=after.category.name if after.category else "*Nenhuma*", inline=True)

        _footer(embed, guild)
        await _send_log(self.bot, guild, _KEY_CH_UPDATE, embed)

    # =======================================================================
    # Banimentos / Desbanimentos / Expulsoes
    # =======================================================================

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User) -> None:
        embed = _embed_log(guild, user, "Membro Banido")
        embed.add_field(name="Usuario", value=f"{user.mention} (`{user.id}`)", inline=False)

        executor = await _buscar_executor_audit(guild, discord.AuditLogAction.ban, user.id)
        if executor:
            embed.add_field(name="Banido por", value=executor.mention, inline=True)

        await _send_log(self.bot, guild, _KEY_BAN, embed)

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User) -> None:
        embed = _embed_log(guild, user, "Membro Desbanido")
        embed.add_field(name="Usuario", value=f"{user.mention} (`{user.id}`)", inline=False)

        executor = await _buscar_executor_audit(guild, discord.AuditLogAction.unban, user.id)
        if executor:
            embed.add_field(name="Desbanido por", value=executor.mention, inline=True)

        await _send_log(self.bot, guild, _KEY_UNBAN, embed)

    # =======================================================================
    # Entrada de membros / Bots adicionados
    # =======================================================================

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        guild = member.guild

        if member.bot:
            embed = _embed_log(guild, member, "Bot Adicionado")
            embed.add_field(name="Bot", value=f"{member.mention} (`{member.id}`)", inline=False)

            executor = await _buscar_executor_audit(guild, discord.AuditLogAction.bot_add, member.id)
            if executor:
                embed.add_field(name="Adicionado por", value=executor.mention, inline=True)

            await _send_log(self.bot, guild, _KEY_BOT_ADD, embed)
            return

        embed = _embed_log(guild, member, "Entrada de Membro")
        embed.add_field(name="Usuario", value=f"{member.mention} (`{member.id}`)", inline=False)
        embed.add_field(name="Conta Criada", value=f"<t:{int(member.created_at.timestamp())}:R>", inline=True)
        await _send_log(self.bot, guild, _KEY_MEMBER_JOIN, embed)

    # =======================================================================
    # Saida de Membro / Expulsao (kick) — diferenciados via audit log
    # =======================================================================

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if member.bot:
            return

        guild = member.guild

        # Tenta identificar se foi uma expulsao (kick) checando o audit log
        # recente. Se encontrar uma entrada de kick com este membro como
        # alvo e criada ha poucos segundos, tratamos como expulsao em vez
        # de saida espontanea.
        expulso_por: discord.User | None = None
        try:
            async for entry in guild.audit_logs(action=discord.AuditLogAction.kick, limit=5):
                if entry.target and entry.target.id == member.id:
                    idade = (datetime.now(timezone.utc) - entry.created_at).total_seconds()
                    if idade <= _AUDIT_LOOKUP_WINDOW_SECONDS:
                        expulso_por = entry.user
                        break
        except (discord.Forbidden, discord.HTTPException):
            pass

        if expulso_por is not None:
            embed = _embed_log(guild, member, "Membro Expulso")
            embed.add_field(name="Usuario", value=f"{member} (`{member.id}`)", inline=False)
            embed.add_field(name="Expulso por", value=expulso_por.mention, inline=True)
            await _send_log(self.bot, guild, _KEY_KICK, embed)
            return

        embed = _embed_log(guild, member, "Saída de Membro")
        embed.add_field(name="Usuario", value=f"{member} (`{member.id}`)", inline=False)
        if member.joined_at:
            embed.add_field(name="Entrou no Servidor", value=f"<t:{int(member.joined_at.timestamp())}:R>", inline=True)
        embed.add_field(name="Conta Criada", value=f"<t:{int(member.created_at.timestamp())}:R>", inline=True)

        cargos = [r.mention for r in member.roles if r.name != "@everyone"]
        embed.add_field(
            name=f"Cargos que Possuia ({len(cargos)})",
            value=", ".join(cargos) if cargos else "Nenhum",
            inline=False,
        )

        await _send_log(self.bot, guild, _KEY_MEMBER_LEAVE, embed)

    # =======================================================================
    # Comando principal
    # =======================================================================

    @commands.command(
        name="logs",
        aliases=("central", "centralconfig"),
        help="Abre a Central de Configuracoes de Logs.",
    )
    @commands.guild_only()
    async def logs_command(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Voce nao tem permissao para usar este comando.")
            return
        embed, view = _build_menu_principal(self.bot, ctx.author.id, ctx.guild)
        await ctx.send(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
async def setup(bot: Any) -> None:
    await bot.add_cog(LogsListener(bot))