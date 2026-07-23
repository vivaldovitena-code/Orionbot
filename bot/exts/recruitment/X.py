"""
X.py — Sistema X com Components V2 (cards estilo Twitter/X)
======================================================
Fluxo:
  1. Admin configura o embed via "Configurar Embed" (builder V2 ephemeral)
  2. Builder: Adicionar/Editar blocos, definir cor, Enviar (channel select), Salvar
  3. Embed publicado no canal com botão X cujo label é configurável
  4. Utilizador clica o botão → Modal de mensagem
  5. Escolhe anónimo / público → Seleciona destinatário (ou Pular)
  6. Ficha vai para canal_fichas com botões Aprovar / Rejeitar
  7. Aprovada:
       • Bot coleta avatar, nome, username e anexos do remetente
       • Preenche automaticamente o HTML do tweet estilo Twitter/X (tema escuro)
       • Playwright abre um Chromium headless e renderiza esse HTML
       • É capturado um screenshot em PNG de alta resolução
       • O bot envia essa imagem no CANAL X (channel_x) — NÃO no canal_fichas,
         que serve apenas como fila de revisão dos moderadores — com os botões:
           Curtir / Repostar / Comentar / Informações / Deletar
         (com fallback para o card nativo em Components V2 caso o
         Playwright falhe/não exista, e fallback de canal para canal_fichas
         caso o Canal X ainda não esteja configurado)
       • Log da aprovação é enviado em canal_logs
  8. Rejeitada: embed actualizado + log

Canais:
  • channel_x      → onde a ficha aprovada É PUBLICADA (o "feed" público de
                      tweets) E onde o embed/botão de envio vive.
  • channel_fichas  → fila de revisão (fichas pendentes com Aprovar/Rejeitar).
  • channel_logs    → log de todas as ações.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from datetime import datetime, timezone

import discord
from discord.ext import commands

log = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# INTEGRAÇÃO COM O twitter_renderer.py
# ─────────────────────────────────────────────────────────────────────────────
# O twitter_renderer depende de playwright/aiohttp. Se o ambiente ainda não
# tiver essas dependências instaladas (`pip install playwright aiohttp` +
# `playwright install chromium`), o import falharia e derrubaria o cog
# inteiro do X. Por isso importamos com fallback: se não estiver
# disponível, o sistema continua a funcionar normalmente usando apenas o
# card nativo em Components V2 (_card_payload), sem gerar a imagem PNG.
_TWITTER_RENDERER_AVAILABLE = False
_TWITTER_IMPORT_ERROR: Exception | None = None

try:
    from .X_renderer import (
        TwitterCardData,
        TwitterRenderError,
        close_renderer,
        render_tweet_card,
        start_renderer,
    )
    _TWITTER_RENDERER_AVAILABLE = True
except (ImportError, ValueError) as exc:
    _TWITTER_IMPORT_ERROR = exc

if not _TWITTER_RENDERER_AVAILABLE:
    try:
        from X_renderer import (
            TwitterCardData,
            TwitterRenderError,
            close_renderer,
            render_tweet_card,
            start_renderer,
        )
        _TWITTER_RENDERER_AVAILABLE = True
        _TWITTER_IMPORT_ERROR = None
    except ImportError as exc:
        _TWITTER_IMPORT_ERROR = exc

if not _TWITTER_RENDERER_AVAILABLE:
    log.warning(
        "X_renderer não pôde ser importado (%s). O sistema X "
        "vai usar apenas o card nativo V2 como fallback. Confirma que:\n"
        "  1) X_renderer.py está na MESMA pasta que este ficheiro;\n"
        "  2) as dependências estão instaladas:\n"
        "     pip install playwright aiohttp\n"
        "     playwright install chromium",
        _TWITTER_IMPORT_ERROR,
    )

    class TwitterRenderError(Exception):
        """Stub — twitter_renderer indisponível."""

    class TwitterCardData:  # stub mínimo, nunca chega a ser instanciado de facto
        def __init__(self, *args, **kwargs) -> None:
            raise TwitterRenderError("twitter_renderer não está instalado.")

    async def start_renderer() -> None:
        return None

    async def close_renderer() -> None:
        return None

    async def render_tweet_card(*args, **kwargs):
        raise TwitterRenderError("twitter_renderer não está instalado.")


# ─────────────────────────────────────────────────────────────────────────────
# INTEGRAÇÃO COM O twitter_interactions.py (botões Curtir / Repostar /
# Comentar / Informações / Deletar)
# ─────────────────────────────────────────────────────────────────────────────
_CARD_VIEW_AVAILABLE = False
_CARD_VIEW_IMPORT_ERROR: Exception | None = None

try:
    from .X_interactions import CardView, send_tweet_card
    _CARD_VIEW_AVAILABLE = True
except (ImportError, ValueError) as exc:
    _CARD_VIEW_IMPORT_ERROR = exc

if not _CARD_VIEW_AVAILABLE:
    try:
        from X_interactions import CardView, send_tweet_card
        _CARD_VIEW_AVAILABLE = True
        _CARD_VIEW_IMPORT_ERROR = None
    except ImportError as exc:
        _CARD_VIEW_IMPORT_ERROR = exc

if not _CARD_VIEW_AVAILABLE:
    log.warning(
        "X_interactions não pôde ser importado (%s). Os tweets "
        "aprovados vão ser enviados sem os botões Curtir / Repostar / "
        "Comentar / Informações / Deletar.",
        _CARD_VIEW_IMPORT_ERROR,
    )

    class CardView(discord.ui.View):  # stub — nunca chega a ser usado de facto
        def __init__(self) -> None:
            super().__init__(timeout=None)

    async def send_tweet_card(channel, data, *, content=None):
        raise TwitterRenderError("twitter_interactions não está instalado.")


# ─────────────────────────────────────────────────────────────────────────────
# METADADOS
# ─────────────────────────────────────────────────────────────────────────────

MENU_INFO   = {"name": "X", "description": "Sistema de Cards estilo X (Twitter)"}
SECTION     = "x_system"
TITLE       = "Sistema X (Cards estilo Twitter/X)"
DESCRIPTION = "Configure o sistema de mensagens anónimas no estilo X."

DEFAULTS: dict = {
    "enabled":           False,
    "channel_logs":      None,
    "channel_fichas":    None,
    "channel_x":  None,
    "responsible_roles": [],
    "embed_cfg":         {},
}

_PENDING: dict[int, dict] = {}

_BLOCK_LABELS = {
    "section":   "Texto / Seção",
    "gallery":   "Galeria",
    "separator": "Separador",
}
_EMPTY_PREVIEW = (
    "Nenhum bloco adicionado ainda.\n"
    "Use **Adicionar item** para construir o embed."
)

_ANON_AVATAR_URL = "https://cdn.discordapp.com/embed/avatars/0.png"


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS GERAIS
# ─────────────────────────────────────────────────────────────────────────────

def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    sec  = full.setdefault(SECTION, {})
    for k, v in DEFAULTS.items():
        sec.setdefault(k, copy.deepcopy(v) if isinstance(v, (list, dict)) else v)
    return sec


async def _persist(bot, guild_id: int) -> None:
    full = bot.get_guild_config(guild_id)
    for fn in (
        lambda: bot.save_guild_config(guild_id, full),
        lambda: bot.save_guild_config(guild_id),
        lambda: bot.save_guild_config(),
    ):
        try:
            r = fn()
            if hasattr(r, "__await__"):
                await r
            return
        except TypeError:
            continue


def _ch_fmt(guild: discord.Guild, cid) -> str:
    if not cid:
        return "Não definido"
    c = guild.get_channel(int(cid))
    return c.mention if c else "Canal removido"


def _status_fmt(v: bool) -> str:
    return "Ativo" if v else "Inativo"


def _error_embed(description: str) -> discord.Embed:
    """Embed padronizado para mensagens de erro (substitui texto simples)."""
    return discord.Embed(description=description, color=0xFFFFFF)


def _success_embed(description: str) -> discord.Embed:
    """Embed padronizado para mensagens de sucesso/confirmação."""
    return discord.Embed(description=description, color=0xFFFFFF)


def _info_embed(description: str) -> discord.Embed:
    """Embed padronizado para mensagens informativas neutras."""
    return discord.Embed(description=description, color=0xFFFFFF)


def _has_perm(i: discord.Interaction, cfg: dict) -> bool:
    m = i.user
    if m.guild_permissions.administrator:
        return True
    return bool(set(cfg.get("responsible_roles", [])) & {r.id for r in m.roles})


def _resolve_channel(guild: discord.Guild, raw: str) -> int | None:
    raw = raw.strip().lstrip("<#").rstrip(">")
    if not raw:
        return None
    try:
        c = guild.get_channel(int(raw))
        return c.id if c else None
    except ValueError:
        for c in guild.text_channels:
            if c.name == raw.lstrip("#"):
                return c.id
        return None


# ─────────────────────────────────────────────────────────────────────────────
# HTTP HELPERS V2 (ephemeral followup PATCH/POST + envio directo em canal)
# ─────────────────────────────────────────────────────────────────────────────

async def _http_post_followup(i: discord.Interaction, payload: dict) -> dict | None:
    try:
        route = discord.http.Route(
            "POST",
            f"/webhooks/{i.application_id}/{i.token}",
        )
        return await i.client.http.request(route, json=payload)
    except Exception:
        log.exception("Falha ao criar followup V2 (interaction=%s)", i.id)
        return None


async def _http_patch_followup(i: discord.Interaction, msg_id: int, payload: dict) -> None:
    try:
        route = discord.http.Route(
            "PATCH",
            f"/webhooks/{i.application_id}/{i.token}/messages/{msg_id}",
        )
        await i.client.http.request(route, json=payload)
    except Exception:
        log.exception("Falha ao editar followup V2 (message_id=%s)", msg_id)


async def _send_v2(channel: discord.abc.Messageable, payload: dict) -> discord.Message | None:
    """
    Envia uma mensagem com Components V2 directamente via HTTP raw.

    IMPORTANTE: discord.py não expõe um caminho de alto nível (Messageable.send)
    capaz de montar um payload V2 puro — o HTTPClient.send_message() interno
    espera um objecto MultipartParameters já processado, não kwargs soltos
    como content/embeds/components/flags. Por isso construímos e despachamos
    o pedido HTTP nós mesmos, tal como já é feito nos followups ephemeral.
    """
    try:
        route = discord.http.Route(
            "POST",
            "/channels/{channel_id}/messages",
            channel_id=channel.id,
        )
        data = await channel._state.http.request(route, json=payload)
        if not data:
            return None
        return discord.Message(state=channel._state, channel=channel, data=data)
    except Exception:
        log.exception("Falha ao enviar mensagem V2 no canal %s", getattr(channel, "id", None))
        return None


# ─────────────────────────────────────────────────────────────────────────────
# V2 PAYLOAD BUILDERS
# ─────────────────────────────────────────────────────────────────────────────

def _gallery_component(urls: list[str]) -> dict:
    """
    Media Gallery V2 (type 12) — forma correta de mostrar várias imagens
    "soltas". Um componente Section (type 9) exige 1-3 Text Display dentro
    de "components" e NÃO pode vir vazio, por isso não serve para galerias.
    """
    items = [{"media": {"url": u}} for u in urls[:10] if u and u.strip()]
    return {"type": 12, "items": items}


def _blocks_to_inner(blocks: list[dict]) -> list[dict]:
    """Converte lista de blocos em componentes V2 internos ao container."""
    inner: list[dict] = []

    # Galerias de topo
    for b in blocks:
        if b.get("type") == "gallery" and b.get("position") == "header":
            urls = [u for u in b.get("images", [])[:10] if u and u.strip()]
            if urls:
                inner.append(_gallery_component(urls))

    # Blocos principais (secções e separadores)
    for b in blocks:
        t = b.get("type", "")
        if t == "gallery":
            continue
        elif t == "section":
            text_content = b.get("text", "")
            img = b.get("image_url", "").strip()

            if img:
                inner.append({
                    "type": 9,
                    "components": [{"type": 10, "content": text_content}],
                    "accessory": {"type": 11, "media": {"url": img}},
                })
            else:
                inner.append({"type": 10, "content": text_content})

            btn_lbl = b.get("button_label", "").strip()
            if btn_lbl:
                inner.append({
                    "type": 1,  # Action Row
                    "components": [{
                        "type":      2,
                        "style":     1,
                        "label":     btn_lbl,
                        "custom_id": "telly_send_btn",
                    }],
                })
        elif t == "separator":
            inner.append({
                "type":    14,
                "divider": b.get("has_line", False),
                "spacing": b.get("spacing", 1),
            })

    # Galerias de rodapé
    for b in blocks:
        if b.get("type") == "gallery" and b.get("position") == "footer":
            urls = [u for u in b.get("images", [])[:10] if u and u.strip()]
            if urls:
                inner.append(_gallery_component(urls))

    return inner


def _submission_payload(embed_cfg: dict) -> dict:
    """Payload V2 final enviado no canal X."""
    blocks = embed_cfg.get("blocks", [])
    color  = embed_cfg.get("color", 0x5865F2)

    inner = _blocks_to_inner(blocks)
    has_btn = any(
        b.get("type") == "section" and b.get("button_label", "").strip()
        for b in blocks
    )

    if not inner:
        inner = [
            {"type": 10, "content": "## Enviar X"},
            {"type": 14, "divider": False, "spacing": 1},
            {
                "type":    10,
                "content": "Clique no botão abaixo para enviar uma mensagem anónima ou pública.",
            },
        ]

    if not has_btn:
        inner.append({
            "type": 1,
            "components": [{
                "type":      2,
                "style":     1,
                "label":     "Enviar X",
                "custom_id": "telly_send_btn",
            }],
        })

    return {
        "content":     "",
        "embeds":      [],
        "attachments": [],
        "flags":       1 << 15,
        "components":  [{"type": 17, "accent_color": color, "components": inner}],
    }


def _builder_payload(embed_cfg: dict, builder_view: discord.ui.View) -> dict:
    """Payload V2 do painel builder (preview + controles)."""
    blocks = embed_cfg.get("blocks", [])
    color  = embed_cfg.get("color")

    inner = _blocks_to_inner(blocks)

    if inner:
        container: dict = {"type": 17, "components": inner}
    else:
        container = {
            "type": 17,
            "components": [
                {"type": 10, "content": "## Preview do Embed X"},
                {"type": 14, "divider": False, "spacing": 1},
                {"type": 10, "content": _EMPTY_PREVIEW},
            ],
        }

    if color is not None:
        container["accent_color"] = color

    outer: list = [container, {"type": 14, "divider": True, "spacing": 1}]
    outer.extend(builder_view.to_components())

    return {
        "components":  outer,
        "flags":       1 << 15,
        "embeds":      [],
        "attachments": [],
        "content":     "",
    }


async def _open_builder(i: discord.Interaction, builder: "XBuilderView") -> None:
    payload = _builder_payload(builder.embed_cfg, builder)
    data    = await _http_post_followup(i, payload)
    if data and data.get("id"):
        try:
            msg_id             = int(data["id"])
            builder.message_id = msg_id
            i.client._connection.store_view(builder, msg_id)
        except (KeyError, ValueError):
            pass
    else:
        await i.followup.send(embed=_error_embed("Não foi possível abrir o builder."), ephemeral=True)


async def _patch_builder(i: discord.Interaction, builder: "XBuilderView") -> None:
    builder.rebuild()
    payload = _builder_payload(builder.embed_cfg, builder)

    if not i.response.is_done():
        try:
            await asyncio.wait_for(i.response.defer(), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    if builder.message_id:
        await _http_patch_followup(i, builder.message_id, payload)
        try:
            i.client._connection.store_view(builder, builder.message_id)
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────────────────────
# BUILDER — MODAIS
# ─────────────────────────────────────────────────────────────────────────────

class _SectionModal(discord.ui.Modal, title="Texto / Seção"):
    image_url = discord.ui.TextInput(
        label="URL da imagem (opcional)",
        style=discord.TextStyle.short,
        required=False, max_length=512,
        placeholder="https://exemplo.com/banner.png",
    )
    text = discord.ui.TextInput(
        label="Texto (suporta markdown do Discord)",
        style=discord.TextStyle.paragraph,
        required=True, max_length=2000,
        placeholder="Escreva o conteúdo da seção aqui...",
    )
    button_label = discord.ui.TextInput(
        label="Nome do botão X (opcional)",
        style=discord.TextStyle.short,
        required=False, max_length=80,
        placeholder="Ex: Enviar X",
    )

    def __init__(self, builder: "XBuilderView", *, edit_index: int | None = None) -> None:
        super().__init__()
        self.builder    = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.embed_cfg["blocks"][edit_index]
            self.image_url.default    = b.get("image_url", "")
            self.text.default         = b.get("text", "")
            self.button_label.default = b.get("button_label", "")

    async def on_submit(self, i: discord.Interaction) -> None:
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        block = {
            "type":         "section",
            "image_url":    self.image_url.value.strip(),
            "text":         self.text.value,
            "button_label": self.button_label.value.strip(),
        }
        blocks = self.builder.embed_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_builder(i, self.builder)


class _GalleryModal(discord.ui.Modal, title="Galeria de Imagens"):
    links = discord.ui.TextInput(
        label="Links de imagens (um por linha)",
        style=discord.TextStyle.paragraph,
        required=True, max_length=4000,
        placeholder="https://exemplo.com/img1.png\nhttps://exemplo.com/img2.png",
    )
    posicao = discord.ui.TextInput(
        label="Posição  [topo / rodapé]",
        style=discord.TextStyle.short,
        required=True, max_length=10,
        placeholder="topo  ou  rodapé",
        default="topo",
    )

    def __init__(self, builder: "XBuilderView", *, edit_index: int | None = None) -> None:
        super().__init__()
        self.builder    = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.embed_cfg["blocks"][edit_index]
            imgs  = block.get("images", [])
            if imgs:
                self.links.default = "\n".join(imgs[:10])
            self.posicao.default = "topo" if block.get("position", "header") == "header" else "rodapé"

    @staticmethod
    def _parse_pos(raw: str) -> str:
        val = raw.strip().lower()
        return "footer" if val in ("rodapé", "rodape", "footer", "f", "r", "baixo", "2") else "header"

    async def on_submit(self, i: discord.Interaction) -> None:
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        urls = [u.strip() for u in self.links.value.strip().splitlines() if u.strip()][:10]
        if not urls:
            try:
                await i.followup.send(embed=_error_embed("Nenhum link válido."), ephemeral=True)
            except Exception:
                pass
            return
        block  = {"type": "gallery", "images": urls, "position": self._parse_pos(self.posicao.value)}
        blocks = self.builder.embed_cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_builder(i, self.builder)


class _ColorModal(discord.ui.Modal, title="Definir Cor da Borda"):
    hex_color = discord.ui.TextInput(
        label="Cor em hexadecimal (sem #)",
        placeholder="Ex: 5865F2",
        max_length=7,
        required=True,
    )

    def __init__(self, builder: "XBuilderView") -> None:
        super().__init__()
        self.builder = builder
        self.hex_color.default = hex(builder.embed_cfg.get("color", 0x5865F2))[2:].upper()

    async def on_submit(self, i: discord.Interaction) -> None:
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            try:
                await i.followup.send(embed=_error_embed("Cor inválida. Use hex sem #, ex: `5865F2`."), ephemeral=True)
            except Exception:
                pass
            return
        self.builder.embed_cfg["color"] = color
        await _patch_builder(i, self.builder)


# ─────────────────────────────────────────────────────────────────────────────
# BUILDER — SEPARATOR VIEW (ephemeral secundário)
# ─────────────────────────────────────────────────────────────────────────────

class _SepTipoSelect(discord.ui.Select):
    def __init__(self, sv: "_SeparatorBuilderView") -> None:
        self._sv = sv
        super().__init__(
            placeholder="Tipo do separador",
            options=[
                discord.SelectOption(label="Com linha",  value="com_linha",
                    description="Linha divisória visível", default=sv._has_line is True),
                discord.SelectOption(label="Sem linha",  value="sem_linha",
                    description="Apenas espaçamento",      default=sv._has_line is False),
            ],
            row=0,
        )

    async def callback(self, i: discord.Interaction) -> None:
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._has_line = (self.values[0] == "com_linha")
        await self._sv._refresh(i)


class _SepEspacoSelect(discord.ui.Select):
    def __init__(self, sv: "_SeparatorBuilderView") -> None:
        self._sv = sv
        super().__init__(
            placeholder="Tamanho do espaçamento",
            options=[
                discord.SelectOption(label="Pequeno", value="1",
                    description="Espaçamento reduzido", default=sv._spacing == 1),
                discord.SelectOption(label="Grande",  value="2",
                    description="Espaçamento amplo",   default=sv._spacing == 2),
            ],
            row=1,
        )

    async def callback(self, i: discord.Interaction) -> None:
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._spacing = int(self.values[0])
        await self._sv._refresh(i)


class _SepConfirmBtn(discord.ui.Button):
    def __init__(self, sv: "_SeparatorBuilderView") -> None:
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self._sv = sv

    async def callback(self, i: discord.Interaction) -> None:
        if self._sv._has_line is None:
            if not i.response.is_done():
                await i.response.send_message(
                    embed=_error_embed("Escolhe o **Tipo** antes de confirmar."), ephemeral=True
                )
            return
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        block  = {"type": "separator", "has_line": self._sv._has_line, "spacing": self._sv._spacing}
        blocks = self._sv.builder.embed_cfg.setdefault("blocks", [])
        idx    = self._sv.edit_index
        if idx is not None and 0 <= idx < len(blocks):
            blocks[idx] = block
        else:
            blocks.append(block)
        try:
            await asyncio.wait_for(i.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass
        await _patch_builder(i, self._sv.builder)


class _SepCancelBtn(discord.ui.Button):
    def __init__(self, sv: "_SeparatorBuilderView") -> None:
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=2)
        self._sv = sv

    async def callback(self, i: discord.Interaction) -> None:
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        try:
            await asyncio.wait_for(i.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


class _SeparatorBuilderView(discord.ui.View):
    def __init__(self, builder: "XBuilderView", *, edit_index: int | None = None) -> None:
        super().__init__(timeout=120)
        self.builder    = builder
        self.edit_index = edit_index
        self._msg_id: int | None = None
        if edit_index is not None:
            b              = builder.embed_cfg["blocks"][edit_index]
            self._has_line = b.get("has_line", False)
            self._spacing  = b.get("spacing", 1)
        else:
            self._has_line = None
            self._spacing  = 1
        self._build()

    def _build(self) -> None:
        self.clear_items()
        self.add_item(_SepTipoSelect(self))
        self.add_item(_SepEspacoSelect(self))
        self.add_item(_SepConfirmBtn(self))
        self.add_item(_SepCancelBtn(self))

    async def _refresh(self, i: discord.Interaction) -> None:
        self._build()
        try:
            await asyncio.wait_for(
                i.edit_original_response(
                    content="### Configurar Separador\nEscolha o tipo e o espaçamento.",
                    view=self,
                ),
                timeout=5.0,
            )
            if self._msg_id:
                i.client._connection.store_view(self, self._msg_id)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


async def _open_separator_view(
    i: discord.Interaction,
    builder: "XBuilderView",
    edit_index: int | None = None,
) -> None:
    sv = _SeparatorBuilderView(builder, edit_index=edit_index)
    if not i.response.is_done():
        try:
            await asyncio.wait_for(i.response.defer(ephemeral=True), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass
    try:
        msg = await asyncio.wait_for(
            i.followup.send(
                content="### Configurar Separador\nEscolha o tipo e o espaçamento.",
                view=sv, ephemeral=True, wait=True,
            ),
            timeout=6.0,
        )
        sv._msg_id = msg.id
        i.client._connection.store_view(sv, msg.id)
    except (asyncio.TimeoutError, discord.HTTPException) as e:
        try:
            await i.followup.send(embed=_error_embed(f"Erro ao abrir separador: {e}"), ephemeral=True)
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────────────────────
# BUILDER — SELECTS E BOTÕES
# ─────────────────────────────────────────────────────────────────────────────

class _AddItemSelect(discord.ui.Select):
    def __init__(self, builder: "XBuilderView") -> None:
        super().__init__(
            placeholder="Adicionar item",
            options=[
                discord.SelectOption(label="Texto / Seção",  value="section",
                    description="Texto com imagem e botão X opcional"),
                discord.SelectOption(label="Galeria",        value="gallery",
                    description="Imagem grande acima ou abaixo do texto"),
                discord.SelectOption(label="Separador",      value="separator",
                    description="Linha ou espaço entre blocos"),
                discord.SelectOption(label="Resetar Tudo",   value="reset",
                    description="Remove todos os blocos configurados"),
            ],
            row=0,
        )
        self.builder = builder

    async def callback(self, i: discord.Interaction) -> None:
        if not self.builder._check(i):
            await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
            return
        btype = self.values[0]
        if btype == "reset":
            if not i.response.is_done():
                try:
                    await asyncio.wait_for(i.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            self.builder.embed_cfg["blocks"] = []
            await _patch_builder(i, self.builder)
        elif btype == "section":
            if not i.response.is_done():
                try:
                    await asyncio.wait_for(i.response.send_modal(_SectionModal(self.builder)), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        elif btype == "separator":
            await _open_separator_view(i, self.builder)
        elif btype == "gallery":
            if not i.response.is_done():
                try:
                    await asyncio.wait_for(i.response.send_modal(_GalleryModal(self.builder)), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class _EditItemSelect(discord.ui.Select):
    def __init__(self, builder: "XBuilderView") -> None:
        blocks  = builder.embed_cfg.get("blocks", [])
        options = []
        for idx, b in enumerate(blocks):
            t     = b.get("type", "")
            label = _BLOCK_LABELS.get(t, t)
            if t == "section":
                has_img = "img " if b.get("image_url", "").strip() else ""
                txt     = (b.get("text", "") or "-")[:35]
                preview = f"{has_img}{txt}".strip()
            elif t == "gallery":
                n   = len(b.get("images", []))
                pos = "topo" if b.get("position", "header") == "header" else "rodapé"
                preview = f"{n} imagem(ns) — {pos}"
            elif t == "separator":
                preview = "com linha" if b.get("has_line") else "sem linha"
            else:
                preview = ""
            options.append(discord.SelectOption(
                label=f"[{idx+1}] {label}",
                value=str(idx),
                description=(preview[:50] if preview else "Clica para editar"),
            ))

        disabled = not options
        if disabled:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]

        super().__init__(
            placeholder="Editar item",
            options=options,
            disabled=disabled,
            row=1,
        )
        self.builder = builder

    async def callback(self, i: discord.Interaction) -> None:
        if not self.builder._check(i):
            await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
            return
        if self.values[0] == "_none":
            if not i.response.is_done():
                try:
                    await asyncio.wait_for(i.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            return
        idx   = int(self.values[0])
        block = self.builder.embed_cfg["blocks"][idx]
        btype = block.get("type")
        if btype == "section":
            if not i.response.is_done():
                try:
                    await asyncio.wait_for(
                        i.response.send_modal(_SectionModal(self.builder, edit_index=idx)), timeout=2.5
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        elif btype == "separator":
            await _open_separator_view(i, self.builder, edit_index=idx)
        elif btype == "gallery":
            if not i.response.is_done():
                try:
                    await asyncio.wait_for(
                        i.response.send_modal(_GalleryModal(self.builder, edit_index=idx)), timeout=2.5
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        else:
            if not i.response.is_done():
                try:
                    await asyncio.wait_for(i.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class _ColorBtn(discord.ui.Button):
    def __init__(self, builder: "XBuilderView") -> None:
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, i: discord.Interaction) -> None:
        if not self.builder._check(i):
            await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
            return
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.send_modal(_ColorModal(self.builder)), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass


class _BuilderEnviarBtn(discord.ui.Button):
    """Abre o canal select para enviar o embed no servidor."""

    def __init__(self, builder: "XBuilderView") -> None:
        super().__init__(label="Enviar", style=discord.ButtonStyle.primary, row=2)
        self.builder = builder

    async def callback(self, i: discord.Interaction) -> None:
        if not self.builder._check(i):
            await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
            return
        if not self.builder.embed_cfg.get("blocks"):
            await i.response.send_message(
                embed=_error_embed("Adiciona pelo menos um bloco antes de enviar."), ephemeral=True
            )
            return
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        await i.followup.send(
            content="Selecione o canal onde deseja enviar o embed:",
            view=_ChannelSendView(self.builder),
            ephemeral=True,
        )


class _BuilderSaveBtn(discord.ui.Button):
    def __init__(self, builder: "XBuilderView") -> None:
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, i: discord.Interaction) -> None:
        if not self.builder._check(i):
            await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
            return
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        blocks = self.builder.embed_cfg.get("blocks", [])
        if not blocks:
            no_blocks = {
                "components":  [{"type": 10, "content": "Adiciona pelo menos um bloco antes de salvar."}],
                "flags":       1 << 15,
                "embeds":      [],
                "attachments": [],
                "content":     "",
            }
            if self.builder.message_id:
                await _http_patch_followup(i, self.builder.message_id, no_blocks)
            return

        bot = i.client
        cfg = _cfg(bot, i.guild_id)
        cfg["embed_cfg"] = copy.deepcopy(self.builder.embed_cfg)
        await _persist(bot, i.guild_id)

        ok_payload = {
            "components": [{
                "type": 17,
                "components": [
                    {"type": 10, "content": "## Embed guardado com sucesso!"},
                    {"type": 10, "content": "Usa **Enviar** para publicar no canal X."},
                ],
            }],
            "flags":       1 << 15,
            "embeds":      [],
            "attachments": [],
            "content":     "",
        }
        if self.builder.message_id:
            await _http_patch_followup(i, self.builder.message_id, ok_payload)
        else:
            await i.followup.send(embed=_success_embed("Guardado com sucesso!"), ephemeral=True)


# ─────────────────────────────────────────────────────────────────────────────
# BUILDER — CHANNEL SELECT (Enviar)
# ─────────────────────────────────────────────────────────────────────────────

class _ChannelSendSelect(discord.ui.ChannelSelect):
    def __init__(self, parent: "_ChannelSendView") -> None:
        super().__init__(
            placeholder="Selecione o canal...",
            channel_types=[discord.ChannelType.text],
            min_values=1, max_values=1,
            row=0,
        )
        self._p = parent

    async def callback(self, i: discord.Interaction) -> None:
        ch_obj = self.values[0]
        guild  = i.guild
        ch     = guild.get_channel(ch_obj.id)
        if not ch:
            await i.response.edit_message(content=None, embed=_error_embed("Canal não encontrado."), view=None)
            return

        payload = _submission_payload(self._p.builder.embed_cfg)
        msg     = await _send_v2(ch, payload)

        if msg:
            i.client.add_view(XChannelView())
            # CORREÇÃO: o canal onde o embed de envio é publicado passa a
            # ser automaticamente salvo como "Canal X" (channel_x) — o mesmo
            # canal onde os tweets aprovados serão publicados depois.
            cfg = _cfg(i.client, i.guild_id)
            cfg["channel_x"] = ch.id
            await _persist(i.client, i.guild_id)
            await i.response.edit_message(
                content=None, embed=_success_embed(f"Embed enviado para {ch.mention}!"), view=None
            )
        else:
            em_fb  = discord.Embed(
                title="Enviar X",
                description="Clique no botão abaixo para enviar uma mensagem anónima ou pública.",
                color=0xFFFFFF,
            )
            telly_view = XChannelView()
            try:
                await ch.send(embed=em_fb, view=telly_view)
                i.client.add_view(telly_view)
                cfg = _cfg(i.client, i.guild_id)
                cfg["channel_x"] = ch.id
                await _persist(i.client, i.guild_id)
                await i.response.edit_message(
                    content=None, embed=_success_embed(f"Enviado para {ch.mention} (fallback)."), view=None
                )
            except discord.HTTPException as e:
                await i.response.edit_message(content=None, embed=_error_embed(f"Erro: {e}"), view=None)


class _ChannelSendView(discord.ui.View):
    def __init__(self, builder: "XBuilderView") -> None:
        super().__init__(timeout=60)
        self.builder = builder
        self.add_item(_ChannelSendSelect(self))


# ─────────────────────────────────────────────────────────────────────────────
# BUILDER — VIEW PRINCIPAL
# ─────────────────────────────────────────────────────────────────────────────

class XBuilderView(discord.ui.View):
    """
    View do builder V2 (ephemeral).
    Layout:
      Row 0: Select "Adicionar item"
      Row 1: Select "Editar item"
      Row 2: [Cor] [Enviar] [Salvar]
    """

    def __init__(self, config_view: "ConfigView", embed_cfg: dict) -> None:
        super().__init__(timeout=600)
        self.config_view            = config_view
        self.embed_cfg: dict        = embed_cfg
        self.message_id: int | None = None
        self._build()

    def _build(self) -> None:
        self.clear_items()
        self.add_item(_AddItemSelect(self))
        self.add_item(_EditItemSelect(self))
        self.add_item(_ColorBtn(self))
        self.add_item(_BuilderEnviarBtn(self))
        self.add_item(_BuilderSaveBtn(self))

    def rebuild(self) -> None:
        self._build()

    def _check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.config_view._oid


# ─────────────────────────────────────────────────────────────────────────────
# V2 — FICHA PUBLICADA (visual dos prints) — usado como FALLBACK do PNG
# ─────────────────────────────────────────────────────────────────────────────

def _card_payload(
    sender: discord.Member | discord.User | None,
    tagged: list[discord.Member],
    text:   str,
    ts:     datetime,
) -> dict:
    anon    = sender is None
    s_name  = "Anônimo" if anon else sender.display_name
    s_user  = None if anon else f"@{sender.name}"
    s_icon  = _ANON_AVATAR_URL if anon else str(sender.display_avatar.url)
    ts_unix = int(ts.timestamp())

    inner: list[dict] = []

    if tagged:
        mentions = " ".join(m.mention for m in tagged)
        inner.append({"type": 10, "content": f"-# **Para:** {mentions}"})
        inner.append({"type": 14, "divider": False, "spacing": 1})

    sender_lines = [f"**{s_name}**"]
    if s_user:
        sender_lines.append(f"-# {s_user}")
    inner.append({
        "type": 9,
        "components": [{"type": 10, "content": "\n".join(sender_lines)}],
        "accessory": {"type": 11, "media": {"url": s_icon}, "description": s_name},
    })

    if tagged:
        label    = "Marcados" if len(tagged) > 1 else "Marcado"
        mentions = " ".join(m.mention for m in tagged)
        inner.append({
            "type": 9,
            "components": [{"type": 10, "content": f"-# **{label}**\n{mentions}"}],
            "accessory": {
                "type": 11,
                "media": {"url": str(tagged[0].display_avatar.url)},
                "description": label,
            },
        })

    inner += [
        {"type": 14, "divider": True,  "spacing": 1},
        {"type": 10, "content": text},
        {"type": 14, "divider": False, "spacing": 1},
        {"type": 10, "content": f"-# 0 comentários  •  <t:{ts_unix}:R>"},
    ]

    return {
        "content": "", "embeds": [], "attachments": [],
        "flags": 1 << 15,
        "components": [{"type": 17, "accent_color": 0x36393F, "components": inner}],
    }


# ─────────────────────────────────────────────────────────────────────────────
# CARD ESTILO TWITTER/X — geração do PNG via twitter_renderer
# ─────────────────────────────────────────────────────────────────────────────

def _build_twitter_card_data(data: dict) -> "TwitterCardData":
    """
    Coleta avatar, nome, username e anexos do remetente (ou do perfil
    anónimo) a partir dos dados guardados em _PENDING e monta o
    TwitterCardData que alimenta o HTML/CSS renderizado pelo Playwright.

    IMPORTANTE: author_id guarda sempre o ID real do Discord de quem enviou
    (mesmo em modo anónimo, onde o nome/avatar reais NUNCA são mostrados),
    exclusivamente para permitir que o próprio autor consiga apagar o seu
    tweet mais tarde através do botão Deletar.
    """
    sender: discord.Member | discord.User | None = data.get("sender")
    text:   str                                   = data.get("text", "")
    ts:     datetime                              = data.get("ts", datetime.now(timezone.utc))
    real_sender_id: int                           = data.get("sender_id")

    anon = sender is None
    display_name = "Anônimo" if anon else sender.display_name
    username     = "anonimo" if anon else sender.name
    avatar_url   = _ANON_AVATAR_URL if anon else str(sender.display_avatar.url)

    return TwitterCardData(
        display_name=display_name,
        username=username,
        avatar_url=avatar_url,
        text=text,
        timestamp=ts,
        anonymous=anon,
        author_id=real_sender_id,
    )


async def _send_twitter_card(channel: discord.abc.Messageable, data: dict) -> discord.Message | None:
    """
    Gera o tweet estilo Twitter/X em PNG (Chromium headless via Playwright) e
    envia-o no canal, já com os botões Curtir / Repostar / Comentar /
    Informações / Deletar anexados (quando o twitter_interactions estiver
    disponível). Devolve a mensagem enviada em caso de sucesso, ou None se
    algo falhou — nesse caso quem chamar deve usar o fallback V2.
    """
    if not _TWITTER_RENDERER_AVAILABLE:
        return None

    try:
        card_data = _build_twitter_card_data(data)
    except TwitterRenderError:
        log.exception("Não foi possível montar os dados do tweet.")
        return None

    tagged  = data.get("tagged", [])
    content = ("> Para: " + " ".join(m.mention for m in tagged)) if tagged else None

    try:
        if _CARD_VIEW_AVAILABLE:
            # send_tweet_card já trata da renderização, do envio com a
            # CardView e de guardar os dados originais no card_data_store.
            message = await send_tweet_card(channel, card_data, content=content)
        else:
            file = await render_tweet_card(card_data, filename="tweet.png")
            message = await channel.send(content=content, file=file)
    except TwitterRenderError:
        log.exception("Falha ao renderizar o tweet estilo Twitter/X (Playwright/Chromium).")
        return None
    except discord.HTTPException:
        log.exception("Falha ao enviar o tweet estilo Twitter/X no canal %s", getattr(channel, "id", None))
        return None
    except Exception:
        log.exception("Erro inesperado ao enviar o tweet estilo Twitter/X.")
        return None

    return message


# ─────────────────────────────────────────────────────────────────────────────
# EMBEDS DE REVISÃO / LOG
# ─────────────────────────────────────────────────────────────────────────────

def _base_log_embed(guild: discord.Guild | None, avatar_url: str | None) -> discord.Embed:
    em = discord.Embed(color=0xFFFFFF)
    if guild is not None:
        icon_url = guild.icon.url if guild.icon else None
        em.set_author(name=guild.name, icon_url=icon_url)
        em.set_footer(text=guild.name, icon_url=icon_url)
    if avatar_url:
        em.set_thumbnail(url=avatar_url)
    em.timestamp = datetime.now(timezone.utc)
    return em


def _review_embed(
    guild: discord.Guild,
    sender: discord.Member | discord.User | None,
    tagged: list[discord.Member],
    text: str,
    sender_id: int,
) -> discord.Embed:
    anon       = sender is None
    avatar_url = _ANON_AVATAR_URL if anon else str(sender.display_avatar.url)
    quem       = "Anônimo" if anon else sender.mention

    em = _base_log_embed(guild, avatar_url)
    em.description = (
        f"**Nova ficha recebida, {quem}**\n\n"
        "Esta ficha foi enviada para o X e aguarda revisão de um moderador responsável."
    )
    if tagged:
        label    = "Destinatários" if len(tagged) > 1 else "Destinatário"
        mentions = ", ".join(m.mention for m in tagged)
        em.add_field(name=label, value=mentions[:1024], inline=False)
    em.add_field(name="Mensagem Enviada", value=f"```{text}```"[:1024], inline=False)
    em.add_field(name="ID do Remetente",  value=f"`{sender_id}`", inline=True)
    em.add_field(name="Status",           value="PENDENTE",       inline=True)
    return em


def _log_approved(
    guild: discord.Guild,
    sender: discord.Member | discord.User | None,
    tagged: list[discord.Member],
    text: str,
    mod: discord.Member,
    ficha_id: int,
) -> discord.Embed:
    anon       = sender is None
    avatar_url = _ANON_AVATAR_URL if anon else str(sender.display_avatar.url)
    quem       = "Anônimo" if anon else sender.mention

    em = _base_log_embed(guild, avatar_url)
    em.description = (
        f"**Ficha aprovada, {quem}**\n\n"
        "Esta ficha foi revista e publicada com sucesso no X."
    )
    if tagged:
        em.add_field(name="Destinatário(s)", value=", ".join(m.mention for m in tagged)[:1024], inline=False)
    em.add_field(name="Mensagem", value=f"```{text}```"[:1024], inline=False)
    em.add_field(name="ID da Ficha", value=f"`{ficha_id}`", inline=True)
    em.add_field(name="Moderador",   value=mod.mention,     inline=True)
    return em


def _log_rejected(
    guild: discord.Guild,
    sender: discord.Member | discord.User | None,
    tagged: list[discord.Member],
    text: str,
    mod: discord.Member,
    reason: str,
    ficha_id: int,
) -> discord.Embed:
    anon       = sender is None
    avatar_url = _ANON_AVATAR_URL if anon else str(sender.display_avatar.url)
    quem       = "Anônimo" if anon else sender.mention

    em = _base_log_embed(guild, avatar_url)
    em.description = (
        f"**Ficha rejeitada, {quem}**\n\n"
        "Esta ficha foi revista e bloqueada por um moderador."
    )
    if tagged:
        em.add_field(name="Destinatário(s)", value=", ".join(m.mention for m in tagged)[:1024], inline=False)
    em.add_field(name="Mensagem",        value=f"```{text}```"[:1024], inline=False)
    em.add_field(name="Motivo da Rejeição", value=f"```{reason}```"[:1024], inline=False)
    em.add_field(name="ID da Ficha", value=f"`{ficha_id}`", inline=True)
    em.add_field(name="Moderador",   value=mod.mention,     inline=True)
    return em


# ─────────────────────────────────────────────────────────────────────────────
# FLUXO DE ENVIO: Modal → Anon/Público → Tag → Submit
# ─────────────────────────────────────────────────────────────────────────────

class _MessageModal(discord.ui.Modal, title="Enviar X"):
    text = discord.ui.TextInput(
        label="Sua mensagem",
        style=discord.TextStyle.paragraph,
        required=True, max_length=500,
        placeholder="Escreva sua mensagem aqui...",
    )

    async def on_submit(self, i: discord.Interaction) -> None:
        msg = self.text.value.strip()
        if not msg:
            await i.response.send_message(embed=_error_embed("Mensagem vazia."), ephemeral=True)
            return
        em = discord.Embed(
            title="Desejar enviar em anônimo?",
            description=(
                "**» Modo anônimo**\n"
                "Nem mesmo o criador do bot saberá que você enviou este X\n\n"
                "**» Modo público**\n"
                "Todos verão seu nome e avatar nesta publicação"
            ),
            color=0xFFFFFF,
        )
        await i.response.send_message(embed=em, view=_AnonView(msg), ephemeral=True)


class _AnonView(discord.ui.View):
    def __init__(self, text: str) -> None:
        super().__init__(timeout=120)
        self._text = text

    @discord.ui.button(label="Enviar em anônimo",   style=discord.ButtonStyle.secondary, row=0)
    async def btn_anon(self, i: discord.Interaction, _: discord.ui.Button) -> None:
        await self._next(i, True)

    @discord.ui.button(label="Enviar com meu nome", style=discord.ButtonStyle.primary,   row=0)
    async def btn_pub(self, i: discord.Interaction, _: discord.ui.Button) -> None:
        await self._next(i, False)

    async def _next(self, i: discord.Interaction, is_anon: bool) -> None:
        em = discord.Embed(
            title="Marcar usuário(s)",
            description=(
                "Se estiver usando Discord modificado não irá aparecer o menu abaixo.\n"
                "Podes selecionar um ou mais membros."
            ),
            color=0xFFFFFF,
        )
        await i.response.edit_message(embed=em, view=_TagView(self._text, i.user, is_anon))


class _TagView(discord.ui.View):
    def __init__(self, text: str, sender: discord.Member, is_anon: bool) -> None:
        super().__init__(timeout=120)
        self._text    = text
        self._sender  = sender
        self._is_anon = is_anon
        self._tagged: list[discord.Member] = []
        self.add_item(_UserSelect(self))

    async def submit(self, i: discord.Interaction) -> None:
        bot      = i.client
        guild_id = i.guild_id
        cfg      = _cfg(bot, guild_id)

        if not cfg.get("enabled"):
            return await i.response.edit_message(
                content=None, embed=_error_embed("Sistema desativado."), view=None)

        fid = cfg.get("channel_fichas")
        if not fid:
            return await i.response.edit_message(
                content=None, embed=_error_embed("Canal das Fichas não configurado."), view=None)

        fch = i.guild.get_channel(int(fid))
        if not fch:
            return await i.response.edit_message(
                content=None, embed=_error_embed("Canal das Fichas não encontrado."), view=None)

        sender_obj = None if self._is_anon else self._sender
        em         = _review_embed(i.guild, sender_obj, self._tagged, self._text, self._sender.id)
        rv         = _ReviewView()

        try:
            msg = await fch.send(embed=em, view=rv)
        except discord.HTTPException as e:
            return await i.response.edit_message(
                content=None, embed=_error_embed(f"Erro: {e}"), view=None)

        _PENDING[msg.id] = {
            "guild_id":  guild_id,
            "sender":    sender_obj,
            "sender_id": self._sender.id,
            "tagged":    self._tagged,
            "text":      self._text,
            "ts":        datetime.now(timezone.utc),
        }
        bot.add_view(rv, message_id=msg.id)

        await i.response.edit_message(
            content=None,
            embed=_success_embed("**Enviada para revisão!** Um moderador irá analisá-la em breve."),
            view=None,
        )

    @discord.ui.button(label="Pular", style=discord.ButtonStyle.secondary, row=1)
    async def skip(self, i: discord.Interaction, _: discord.ui.Button) -> None:
        await self.submit(i)


class _UserSelect(discord.ui.UserSelect):
    def __init__(self, parent: _TagView) -> None:
        super().__init__(
            placeholder="Selecione um ou mais membros",
            min_values=0, max_values=10, row=0,
        )
        self._p = parent

    async def callback(self, i: discord.Interaction) -> None:
        self._p._tagged = list(self.values)
        await self._p.submit(i)


# ─────────────────────────────────────────────────────────────────────────────
# REVISÃO — APROVAR / REJEITAR
# ─────────────────────────────────────────────────────────────────────────────

class _RejectModal(discord.ui.Modal, title="Motivo da Rejeição"):
    reason = discord.ui.TextInput(
        label="Motivo",
        style=discord.TextStyle.paragraph,
        required=True, max_length=300,
        placeholder="Ex: Conteúdo suspeito / spam",
    )

    async def on_submit(self, i: discord.Interaction) -> None:
        data = _PENDING.get(i.message.id)
        if not data:
            await i.response.send_message(embed=_error_embed("Ficha não encontrada."), ephemeral=True)
            return
        await _do_reject(i, data, self.reason.value.strip())


class _ReviewView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Aprovar", style=discord.ButtonStyle.success, custom_id="telly_approve")
    async def btn_approve(self, i: discord.Interaction, _: discord.ui.Button) -> None:
        data = _PENDING.get(i.message.id)
        if not data:
            return await i.response.send_message(embed=_error_embed("Ficha não encontrada."), ephemeral=True)
        if not _has_perm(i, _cfg(i.client, data["guild_id"])):
            return await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
        await i.response.defer()
        await _do_approve(i, data)

    @discord.ui.button(label="Rejeitar", style=discord.ButtonStyle.danger, custom_id="telly_reject")
    async def btn_reject(self, i: discord.Interaction, _: discord.ui.Button) -> None:
        data = _PENDING.get(i.message.id)
        if not data:
            return await i.response.send_message(embed=_error_embed("Ficha não encontrada."), ephemeral=True)
        if not _has_perm(i, _cfg(i.client, data["guild_id"])):
            return await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
        await i.response.send_modal(_RejectModal())


async def _do_approve(i: discord.Interaction, data: dict) -> None:
    bot    = i.client
    guild  = i.guild
    cfg    = _cfg(bot, data["guild_id"])

    # ── CORREÇÃO: o tweet aprovado é publicado no CANAL X (channel_x),
    # que é o canal "feed" público — NÃO no canal das Fichas, que serve
    # apenas como fila de revisão para os moderadores aprovarem/rejeitarem.
    # Só cai para o canal das Fichas como último recurso, se o Canal X
    # ainda não tiver sido configurado, para nunca perderes o tweet.
    publish_ch = guild.get_channel(int(cfg["channel_x"])) if cfg.get("channel_x") else None
    if not publish_ch:
        publish_ch = guild.get_channel(int(cfg["channel_fichas"])) if cfg.get("channel_fichas") else None
        if publish_ch:
            log.warning(
                "Servidor %s: 'Canal X' não está configurado — a publicar o "
                "tweet aprovado no canal das Fichas como fallback. Configura "
                "o Canal X em Configurações → Canal para corrigir isto.",
                guild.id,
            )

    if publish_ch:
        # 1) Tenta gerar/enviar o tweet estilo Twitter/X em PNG (fluxo completo:
        #    coleta avatar/nome/username → preenche o HTML → Playwright
        #    renderiza no Chromium headless → screenshot PNG → envia no Discord
        #    com os botões Curtir/Repostar/Comentar/Informações/Deletar).
        sent = await _send_twitter_card(publish_ch, data)

        # 2) Se falhar (Playwright ausente, Chromium não instalado, erro de
        #    rede, etc.), cai para o card nativo em Components V2.
        if not sent:
            payload = _card_payload(data["sender"], data["tagged"], data["text"], data["ts"])
            msg = await _send_v2(publish_ch, payload)
            if not msg:
                # 3) Último fallback: embed clássico.
                em_fb = discord.Embed(description=data["text"], color=0xFFFFFF)
                if data["tagged"]:
                    em_fb.title = "> Para: " + ", ".join(m.display_name for m in data["tagged"])
                n = data["sender"].display_name if data["sender"] else "Anônimo"
                ic = str(data["sender"].display_avatar.url) if data["sender"] else _ANON_AVATAR_URL
                em_fb.set_author(name=n, icon_url=ic)
                try:
                    await publish_ch.send(embed=em_fb)
                except discord.HTTPException:
                    pass
    else:
        log.error(
            "Servidor %s: nem o Canal X nem o canal das Fichas estão "
            "configurados — o tweet aprovado não foi publicado em lado nenhum.",
            guild.id,
        )

    log_ch = guild.get_channel(int(cfg["channel_logs"])) if cfg.get("channel_logs") else None
    if log_ch:
        try:
            await log_ch.send(embed=_log_approved(guild, data["sender"], data["tagged"], data["text"], i.user, i.message.id))
        except discord.HTTPException:
            pass

    _PENDING.pop(i.message.id, None)
    done = discord.Embed(title="FICHA APROVADA", color=0xFFFFFF,
        description=f"Aprovada por {i.user.mention}")
    done.add_field(name="Mensagem", value=data["text"][:200])
    try:
        await i.message.edit(embed=done, view=None)
    except discord.HTTPException:
        pass


async def _do_reject(i: discord.Interaction, data: dict, reason: str) -> None:
    bot   = i.client
    guild = i.guild
    cfg   = _cfg(bot, data["guild_id"])

    log_ch = guild.get_channel(int(cfg["channel_logs"])) if cfg.get("channel_logs") else None
    if log_ch:
        try:
            await log_ch.send(embed=_log_rejected(
                guild, data["sender"], data["tagged"], data["text"], i.user, reason, i.message.id))
        except discord.HTTPException:
            pass

    _PENDING.pop(i.message.id, None)
    done = discord.Embed(title="FICHA REJEITADA", color=0xFFFFFF,
        description=f"Rejeitada por {i.user.mention}\n**Motivo:** {reason}")
    done.add_field(name="Mensagem", value=data["text"][:200])
    try:
        await i.message.edit(embed=done, view=None)
    except discord.HTTPException:
        pass
    if not i.response.is_done():
        try:
            await i.response.defer()
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────────────────────
# BOTÃO PERSISTENTE NO CANAL X
# ─────────────────────────────────────────────────────────────────────────────

class _SendBtn(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Enviar X",
            style=discord.ButtonStyle.primary,
            custom_id="telly_send_btn",
        )

    async def callback(self, i: discord.Interaction) -> None:
        cfg = _cfg(i.client, i.guild_id)
        if not cfg.get("enabled"):
            await i.response.send_message(embed=_error_embed("Sistema desativado."), ephemeral=True)
            return
        await i.response.send_modal(_MessageModal())


class XChannelView(discord.ui.View):
    """View persistente com botão de envio — publicada no canal X."""

    def __init__(self) -> None:
        super().__init__(timeout=None)
        self.add_item(_SendBtn())


# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURAÇÃO — CARGOS (RoleSelect ephemeral)
# ─────────────────────────────────────────────────────────────────────────────

class _RoleSelectItem(discord.ui.RoleSelect):
    def __init__(self, parent: "_CargosSelectView") -> None:
        super().__init__(
            placeholder="Selecione os cargos responsáveis",
            min_values=0, max_values=10, row=0,
        )
        self._p = parent

    async def callback(self, i: discord.Interaction) -> None:
        cfg = _cfg(i.client, i.guild_id)
        cfg["responsible_roles"] = [r.id for r in self.values]
        await _persist(i.client, i.guild_id)
        if self._p._panel_msg:
            try:
                em  = await build_panel(i.guild, i.client, i.client.get_guild_config(i.guild_id))
                pv  = ConfigView(i.client, self._p._oid, self._p._slug)
                await self._p._panel_msg.edit(embed=em, view=pv)
            except Exception:
                pass
        roles_str = ", ".join(r.mention for r in self.values) if self.values else "nenhum"
        await i.response.edit_message(
            content=None, embed=_success_embed(f"Cargos responsáveis guardados: {roles_str}"), view=None)


class _CargosSelectView(discord.ui.View):
    def __init__(self, bot, owner_id: int, slug: str, panel_msg: "discord.Message | None") -> None:
        super().__init__(timeout=60)
        self._bot       = bot
        self._oid       = owner_id
        self._slug      = slug
        self._panel_msg = panel_msg
        self.add_item(_RoleSelectItem(self))


# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURAÇÃO — MODAL DE CANAIS
# ─────────────────────────────────────────────────────────────────────────────

class _CanaisModal(discord.ui.Modal, title="Configurar Canais"):
    ch_logs     = discord.ui.TextInput(label="Canal de Logs",               required=False, max_length=30, placeholder="ID ou #canal")
    ch_fichas   = discord.ui.TextInput(label="Canal das Fichas",            required=False, max_length=30, placeholder="ID ou #canal")
    ch_x = discord.ui.TextInput(label="Canal X (botão envio)",required=False, max_length=30, placeholder="ID ou #canal")

    def __init__(self, bot, owner_id: int, guild: discord.Guild) -> None:
        super().__init__()
        self._bot = bot
        self._oid = owner_id
        self._gid = guild.id
        cfg = _cfg(bot, guild.id)
        self.ch_logs.default     = str(cfg["channel_logs"])     if cfg["channel_logs"]     else ""
        self.ch_fichas.default   = str(cfg["channel_fichas"])   if cfg["channel_fichas"]   else ""
        self.ch_x.default = str(cfg["channel_x"]) if cfg["channel_x"] else ""

    async def on_submit(self, i: discord.Interaction) -> None:
        await i.response.defer()
        g   = i.guild
        cfg = _cfg(self._bot, self._gid)
        cfg["channel_logs"]     = _resolve_channel(g, self.ch_logs.value)
        cfg["channel_fichas"]   = _resolve_channel(g, self.ch_fichas.value)
        cfg["channel_x"] = _resolve_channel(g, self.ch_x.value)
        await _persist(self._bot, self._gid)
        em   = await build_panel(g, self._bot, self._bot.get_guild_config(self._gid))
        view = ConfigView(self._bot, self._oid, SECTION)
        await i.edit_original_response(embed=em, view=view)


# ─────────────────────────────────────────────────────────────────────────────
# PAINEL DE CONFIGURAÇÃO
# ─────────────────────────────────────────────────────────────────────────────

async def build_panel(guild: discord.Guild, bot, full_cfg: dict) -> discord.Embed:
    cfg = {**DEFAULTS, **full_cfg.get(SECTION, {})}
    roles_str = ", ".join(
        (guild.get_role(r).mention if guild.get_role(r) else f"<@&{r}>")
        for r in cfg.get("responsible_roles", [])
    ) or "Não definido"

    em = discord.Embed(title=f"Sistema X (Cards estilo Twitter/X) — {guild.name}", color=0xFFFFFF)
    em.add_field(
        name="Informações",
        value=(
            f"**Status:** {_status_fmt(cfg.get('enabled', False))}\n"
            f"**Canal de Logs:** {_ch_fmt(guild, cfg.get('channel_logs'))}\n"
            f"**Canal das Fichas:** {_ch_fmt(guild, cfg.get('channel_fichas'))}\n"
            f"**Canal X:** {_ch_fmt(guild, cfg.get('channel_x'))}\n"
            f"**Cargos Responsáveis:** {roles_str}"
        ),
        inline=False,
    )
    em.add_field(
        name="Observações",
        value=(
            "• **Canal das Fichas** → fila de revisão dos moderadores (Aprovar/Rejeitar).\n"
            "• **Canal X** → onde o embed de envio é publicado E onde os tweets aprovados "
            "são efetivamente publicados (o 'feed' público).\n"
            "• Use **Configurar Embed** para personalizar e publicar o embed de envio.\n"
            f"• Tweet de aprovação: {'Twitter/X (PNG via Playwright, com Curtir/Repostar/Comentar/Informações/Deletar)' if _TWITTER_RENDERER_AVAILABLE else 'Nativo V2 (fallback)'}"
        ),
        inline=False,
    )
    if guild.icon:
        em.set_thumbnail(url=guild.icon.url)
        em.set_footer(text=guild.name, icon_url=guild.icon.url)
    return em


class _DynBtn(discord.ui.Button):
    def __init__(self, label: str, style: discord.ButtonStyle, fn, *, row: int = 0) -> None:
        super().__init__(label=label, style=style, row=row)
        self._fn = fn

    async def callback(self, i: discord.Interaction) -> None:
        await self._fn(i)


class ConfigView(discord.ui.View):
    """
    Painel principal de configuração do módulo X.

    Layout:
    ┌─────────────────────────────────────────────────────────────────┐
    │ Voltar │ Ativar Sistema │ Canal │ Cargos Responsáveis          │
    │ Configurar Embed │ Home                                       │
    └─────────────────────────────────────────────────────────────────┘
    """

    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(timeout=300)
        self._bot  = bot
        self._oid  = owner_id
        self._slug = module_slug
        self._build()

    def _build(self) -> None:
        self.clear_items()
        B, S = _DynBtn, discord.ButtonStyle
        self.add_item(B("Voltar",              S.secondary, self._back,          row=0))
        self.add_item(B("Ativar Sistema",      S.primary,   self._toggle,        row=0))
        self.add_item(B("Canal",               S.secondary, self._canais,        row=0))
        self.add_item(B("Cargos Responsáveis", S.secondary, self._cargos,        row=0))
        self.add_item(B("Configurar Embed",    S.success,   self._config_embed,  row=1))
        self.add_item(B("Home",                S.secondary, self._home,          row=1))

    def _check(self, i: discord.Interaction) -> bool:
        return i.user.id == self._oid

    async def _back(self, i: discord.Interaction) -> None:
        if not self._check(i):
            return await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
        try:
            from bot.utils.panels import go_back_to_module
            await go_back_to_module(i, self._bot, self._oid, self._slug)
        except Exception:
            await i.response.defer()

    async def _home(self, i: discord.Interaction) -> None:
        if not self._check(i):
            return await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
        try:
            from bot.utils.panels import go_home
            await go_home(i, self._bot, self._oid)
        except Exception:
            await i.response.defer()

    async def _toggle(self, i: discord.Interaction) -> None:
        if not self._check(i):
            return await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
        await i.response.defer()
        cfg = _cfg(self._bot, i.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        await _persist(self._bot, i.guild_id)
        em   = await build_panel(i.guild, self._bot, self._bot.get_guild_config(i.guild_id))
        view = ConfigView(self._bot, self._oid, self._slug)
        await i.edit_original_response(embed=em, view=view)

    async def _canais(self, i: discord.Interaction) -> None:
        if not self._check(i):
            return await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
        await i.response.send_modal(_CanaisModal(self._bot, self._oid, i.guild))

    async def _cargos(self, i: discord.Interaction) -> None:
        if not self._check(i):
            return await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
        view = _CargosSelectView(self._bot, self._oid, self._slug, i.message)
        await i.response.send_message(
            content="Selecione os cargos que podem aprovar/rejeitar fichas:",
            view=view,
            ephemeral=True,
        )

    async def _config_embed(self, i: discord.Interaction) -> None:
        """Abre o builder V2 ephemeral para configurar o embed do canal X."""
        if not self._check(i):
            return await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)

        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        cfg         = _cfg(self._bot, i.guild_id)
        embed_cfg   = copy.deepcopy(cfg.get("embed_cfg", {}))
        builder     = XBuilderView(self, embed_cfg)
        await _open_builder(i, builder)


# ─────────────────────────────────────────────────────────────────────────────
# COG PRINCIPAL
# ─────────────────────────────────────────────────────────────────────────────

class XCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        self.bot.add_view(XChannelView())
        self.bot.add_view(_ReviewView())

        # Regista a view persistente dos botões Curtir/Repostar/Comentar/
        # Informações/Deletar anexados aos tweets aprovados, para continuarem
        # a responder mesmo depois de o bot reiniciar (custom_id fixo, sem
        # depender do message_id).
        if _CARD_VIEW_AVAILABLE:
            self.bot.add_view(CardView())

        # Liga o Chromium headless do twitter_renderer uma única vez, para
        # reaproveitar o mesmo browser em todas as aprovações em vez de abrir
        # um novo processo a cada tweet gerado.
        if _TWITTER_RENDERER_AVAILABLE:
            try:
                await start_renderer()
                log.info("twitter_renderer iniciado com sucesso (X).")
            except TwitterRenderError:
                log.exception(
                    "Não foi possível iniciar o twitter_renderer. As fichas "
                    "aprovadas vão usar o card nativo V2 como fallback."
                )

    async def cog_unload(self) -> None:
        if _TWITTER_RENDERER_AVAILABLE:
            try:
                await close_renderer()
            except Exception:
                log.exception("Erro ao encerrar o twitter_renderer.")


async def setup(bot: commands.Bot) -> None:
    # ── CORREÇÃO do erro "Cog named 'XCog' already loaded" ──
    # Isto acontece quando load_extension('bot.exts.recruitment.X') é
    # chamado mais do que uma vez (ex.: discovery duplicado de extensões,
    # um reload manual em cima de um load automático, etc.). Em vez de
    # deixar a exceção rebentar e impedir o arranque do bot, simplesmente
    # ignoramos o segundo carregamento.
    if bot.get_cog("XCog") is not None:
        log.warning(
            "XCog já estava carregado — a ignorar carregamento duplicado da "
            "extensão 'X'. Se isto for inesperado, confirma que não estás a "
            "descobrir/carregar o mesmo ficheiro X.py duas vezes (ex.: uma "
            "vez pelo discovery automático e outra vez por um load_extension "
            "manual, ou o ficheiro presente em dois caminhos diferentes)."
        )
        return
    await bot.add_cog(XCog(bot))