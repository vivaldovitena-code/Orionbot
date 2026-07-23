"""
twitter_renderer.py — Renderizador de Cards estilo Tellonym (HTML + CSS + Playwright)
========================================================================================
Gera imagens PNG em alta resolução que imitam visualmente um card do Tellonym
(avatar, nome, username, secção "Marcados", texto, e footer com contagem de
respostas + hora relativa), renderizando HTML/CSS num Chromium headless
controlado via Playwright.

NÃO usa Pillow para desenhar manualmente — tudo é HTML + CSS convertido em PNG.

Tudo num único ficheiro: config, dataclasses de dados, cache de imagens (aiohttp),
template HTML, CSS, ícones SVG embutidos, classe renderizadora (ciclo de vida do
Playwright), funções de conveniência, sistema de comentários persistente e um Cog
opcional com um comando de teste.

────────────────────────────────────────────────────────────────────────────
INSTALAÇÃO (uma vez só, fora do código):

    pip install playwright aiohttp
    playwright install chromium

────────────────────────────────────────────────────────────────────────────
USO A PARTIR DE OUTRO MÓDULO (ex.: tellonym.py), SEM MODIFICAR A LÓGICA DELE:

    from twitter_renderer import render_tweet_card, TwitterCardData, TaggedUser

    data = TwitterCardData(
        display_name=sender.display_name,
        username=sender.name,
        avatar_url=str(sender.display_avatar.url),
        text="Te amo bb",
        reply_count=0,
        tagged=[
            TaggedUser(name="do_m_red", avatar_url=str(marcado.display_avatar.url)),
        ],
        theme="light",
    )
    file = await render_tweet_card(data)      # -> discord.File pronto a enviar
    await canal.send(content="Para: @† K7", file=file)

Para os botões interativos de comentar / ver comentários, usa o módulo
tellonym_interactions.py (send_tellonym_card, CardView, CommentModal), que
constrói em cima das funções e classes deste ficheiro sem alterar nada aqui.

Nota: a linha "Para: @alguém" que aparece por cima do card no Discord é o
conteúdo de texto da própria mensagem (ou de uma reply nativa do Discord) —
não faz parte da imagem gerada. A imagem gerada por este módulo é apenas o
cartão branco/escuro com o conteúdo do Tellonym.

Lembra de chamar `await start_renderer()` uma vez no arranque do bot (ex. no
`on_ready`) e `await close_renderer()` no encerramento, para reaproveitar o
mesmo Chromium entre chamadas em vez de abrir um novo a cada card.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html as html_lib
import io
import json
import logging
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiohttp
import discord
from discord.ext import commands

try:
    from playwright.async_api import Browser, BrowserContext, Playwright, async_playwright
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "Playwright não está instalado. Executa:\n"
        "    pip install playwright aiohttp\n"
        "    playwright install chromium"
    ) from exc

log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURAÇÃO
# ─────────────────────────────────────────────────────────────────────────────

CACHE_DIR = Path.home() / ".cache" / "twitter_renderer"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

CACHE_TTL_SECONDS   = 60 * 60 * 24  # 24h de cache em disco/memória para avatares/imagens
DEVICE_SCALE_FACTOR = 3             # "3x" — boa nitidez sem pesar demasiado a renderização
VIEWPORT_WIDTH       = 620
MAX_IMAGES           = 4
MAX_TAGGED           = 4
HTTP_TIMEOUT        = aiohttp.ClientTimeout(total=15)

_FALLBACK_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)

# Avatar genérico (silhueta) usado quando a ficha é anónima — gerado como SVG
# embutido, sem necessidade de descarregar nada nem depender de URLs externas.
_ANON_AVATAR_DATA_URI = (
    "data:image/svg+xml;base64,"
    + base64.b64encode(
        (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">'
            '<circle cx="24" cy="24" r="24" fill="#8b98a5"/>'
            '<circle cx="24" cy="19" r="8" fill="#e7e9ea"/>'
            '<path d="M8 42c2-9 9-14 16-14s14 5 16 14" fill="#e7e9ea"/>'
            "</svg>"
        ).encode()
    ).decode()
)


class TwitterRenderError(Exception):
    """Erro ao gerar o card estilo Tellonym."""


# ─────────────────────────────────────────────────────────────────────────────
# DADOS DO CARD
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(slots=True)
class TaggedUser:
    """Um utilizador "marcado" na ficha (secção 'Marcados' no canto superior direito)."""
    name:       str
    avatar_url: str


@dataclass(slots=True)
class TwitterCardData:
    display_name:    str
    username:        str
    avatar_url:      str
    text:            str
    timestamp:       datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    verified:        bool = False
    theme:           str = "light"          # obsoleto — o card é sempre branco, mantido só por compatibilidade
    images:          list[str] = field(default_factory=list)   # urls de imagens/gif anexadas
    video_thumbnail: Optional[str] = None
    mentioned:       list[str] = field(default_factory=list)   # nomes/handles a destacar no texto
    tagged:          list[TaggedUser] = field(default_factory=list)  # secção "Marcados"
    reply_count:     int = 0
    anonymous:       bool = False  # True → esconde avatar/username reais, mostra "Anônimo"


# ─────────────────────────────────────────────────────────────────────────────
# CACHE DE IMAGENS (avatar / anexos) → data URI base64
# ─────────────────────────────────────────────────────────────────────────────

class _ImageCache:
    """Descarrega imagens via aiohttp e guarda em cache (memória + disco) como
    data URI base64, para poderem ser embutidas directamente no HTML sem
    depender de file:// nem de latência de rede a cada render."""

    def __init__(self) -> None:
        self._mem: dict[str, tuple[str, float]] = {}
        self._session: Optional[aiohttp.ClientSession] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=HTTP_TIMEOUT)
        return self._session

    async def get_data_uri(self, url: str) -> str:
        now = time.time()

        cached = self._mem.get(url)
        if cached and (now - cached[1]) < CACHE_TTL_SECONDS:
            return cached[0]

        disk_path = CACHE_DIR / (hashlib.sha256(url.encode()).hexdigest() + ".bin")
        if disk_path.exists() and (now - disk_path.stat().st_mtime) < CACHE_TTL_SECONDS:
            try:
                raw = disk_path.read_bytes()
                uri = f"data:{_guess_mime(url)};base64,{base64.b64encode(raw).decode()}"
                self._mem[url] = (uri, now)
                return uri
            except OSError:
                pass

        mime = _guess_mime(url)
        try:
            session = await self._get_session()
            async with session.get(url) as resp:
                resp.raise_for_status()
                raw = await resp.read()
                mime = resp.content_type or mime
        except Exception:
            log.exception("Falha ao descarregar imagem para o card: %s", url)
            raw = _FALLBACK_PIXEL_PNG
            mime = "image/png"

        try:
            disk_path.write_bytes(raw)
        except OSError:
            log.debug("Não foi possível gravar cache em disco para %s", url)

        uri = f"data:{mime};base64,{base64.b64encode(raw).decode()}"
        self._mem[url] = (uri, now)
        return uri

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()


def _guess_mime(url: str) -> str:
    lower = url.split("?", 1)[0].lower()
    if lower.endswith(".png"):
        return "image/png"
    if lower.endswith(".gif"):
        return "image/gif"
    if lower.endswith(".webp"):
        return "image/webp"
    return "image/jpeg"


_cache = _ImageCache()


# ─────────────────────────────────────────────────────────────────────────────
# TEXTO: escapar + realçar menções / hashtags / links
# ─────────────────────────────────────────────────────────────────────────────

_MENTION_RE = re.compile(r"(?<!\w)@([A-Za-z0-9_.]{2,32})")
_HASHTAG_RE = re.compile(r"(?<!\w)#([A-Za-z0-9_]{2,64})")
_URL_RE     = re.compile(r"(https?://[^\s<]+)")


def _format_text(raw: str) -> str:
    escaped = html_lib.escape(raw)
    escaped = _URL_RE.sub(r'<a class="tw-link" href="\1" target="_blank" rel="noopener">\1</a>', escaped)
    escaped = _MENTION_RE.sub(r'<span class="tw-mention">@\1</span>', escaped)
    escaped = _HASHTAG_RE.sub(r'<span class="tw-hashtag">#\1</span>', escaped)
    return escaped.replace("\n", "<br>")


def _relative_time(ts: datetime) -> str:
    """Devolve a hora relativa em português, no formato usado pelo Tellonym
    (ex.: 'há poucos segundos', 'há 5 min', 'há 2 h', 'há 3 d')."""
    now = datetime.now(timezone.utc)
    seconds = int((now - ts).total_seconds())
    seconds = max(seconds, 0)

    if seconds < 60:
        return "há poucos segundos"
    minutes = seconds // 60
    if minutes < 60:
        return f"há {minutes} min"
    hours = minutes // 60
    if hours < 24:
        return f"há {hours} h"
    days = hours // 24
    if days < 7:
        return f"há {days} d"
    return ts.strftime("%d/%m/%Y")


def _format_count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}".rstrip("0").rstrip(".") + "K"
    return str(n)


# ─────────────────────────────────────────────────────────────────────────────
# ÍCONES SVG EMBUTIDOS (sem dependências externas / CDNs)
# ─────────────────────────────────────────────────────────────────────────────

_ICON_VERIFIED = (
    '<svg viewBox="0 0 22 22" class="tw-badge" fill="#1d9bf0" xmlns="http://www.w3.org/2000/svg">'
    '<path d="M20.396 11c-.018-.646-.215-1.275-.57-1.816-.354-.54-.852-.972-1.438-1.246.223-.607.27-'
    '1.264.14-1.897-.131-.634-.437-1.218-.882-1.687-.47-.445-1.053-.75-1.687-.882-.633-.13-1.29-.083-'
    '1.897.14-.273-.587-.704-1.086-1.245-1.44S11.647 1.62 11 1.604c-.646.018-1.275.215-1.816.57-.54.'
    '354-.972.852-1.246 1.438-.607-.223-1.264-.27-1.897-.14-.634.131-1.218.437-1.687.882-.445.47-.75 '
    '1.053-.882 1.687-.13.633-.083 1.29.14 1.897-.587.274-1.086.706-1.44 1.246-.353.54-.55 1.17-.568 '
    '1.816.018.646.215 1.275.57 1.816.354.54.852.972 1.438 1.246-.223.607-.27 1.264-.14 1.897.131.634.'
    '437 1.218.882 1.687.47.445 1.053.75 1.687.882.633.13 1.29.083 1.897-.14.274.587.706 1.086 1.246 '
    '1.44.54.353 1.17.55 1.816.568.646-.018 1.275-.215 1.816-.57.54-.354.972-.852 1.246-1.438.607.223 '
    '1.264.27 1.897.14.634-.131 1.218-.437 1.687-.882.445-.47.75-1.053.882-1.687.13-.633.083-1.29-.14-'
    '1.897.587-.274 1.086-.704 1.44-1.245.353-.54.55-1.17.568-1.816zM9.662 14.85l-3.429-3.428 1.293-1.'
    '293 2.136 2.136 4.136-4.136 1.293 1.293-5.429 5.428z"/></svg>'
)

# Ícone de balão de conversa (contorno) — usado junto à contagem de respostas.
_ICON_COMMENT = (
    '<svg viewBox="0 0 24 24" class="tw-icon-comment" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
    'xmlns="http://www.w3.org/2000/svg">'
    '<path d="M20 4H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h3v4l4.5-4H20a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2z"/>'
    '</svg>'
)

# Ícone de balão de conversa (preenchido) — usado dentro do botão de resposta.
_ICON_REPLY_BTN = (
    '<svg viewBox="0 0 24 24" class="tw-icon-reply-btn" fill="currentColor" '
    'xmlns="http://www.w3.org/2000/svg">'
    '<path d="M20 4H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h3v4l4.5-4H20a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2z"/>'
    '</svg>'
)

_ICON_PLAY = (
    '<svg viewBox="0 0 24 24" class="tw-play" xmlns="http://www.w3.org/2000/svg">'
    '<circle cx="12" cy="12" r="12" fill="rgba(0,0,0,.6)"/>'
    '<path fill="#fff" d="M9.5 7.5v9l7-4.5z"/></svg>'
)


# ─────────────────────────────────────────────────────────────────────────────
# CSS — imita o cartão do Tellonym, com suporte a tema claro/escuro
# ─────────────────────────────────────────────────────────────────────────────

_CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }

body {
    background: transparent;
    font-family: -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}

.tw-card {
    width: 600px;
    padding: 18px 20px;
    background: #ffffff;
    border: 1px solid #eceff1;
    border-radius: 20px;
    color: #0f1419;
}

.tw-header {
    display: flex;
    align-items: flex-start;
    gap: 12px;
}

.tw-avatar {
    width: 40px;
    height: 40px;
    border-radius: 50%;
    object-fit: cover;
    flex-shrink: 0;
    background: #ccc;
}

.tw-header-info {
    display: flex;
    flex-direction: column;
    justify-content: center;
    min-width: 0;
}

.tw-name-row {
    display: flex;
    align-items: center;
    gap: 4px;
    line-height: 19px;
}

.tw-name {
    font-weight: 800;
    font-size: 15px;
    color: #0f1419;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}


.tw-badge { width: 16px; height: 16px; flex-shrink: 0; }

.tw-username {
    color: #6b7280;
    font-size: 13px;
    margin-top: 1px;
}


/* ── secção "Marcados" (canto superior direito) ── */

.tw-tagged {
    margin-left: auto;
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    flex-shrink: 0;
    padding-left: 12px;
}

.tw-tagged-label {
    font-size: 10.5px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: .4px;
    color: #9aa0a6;
    margin-bottom: 6px;
}


.tw-tagged-list {
    display: flex;
    align-items: center;
}

.tw-tag {
    display: flex;
    align-items: center;
    margin-left: 6px;
}

.tw-tag-pill {
    background: #0f1419;
    color: #ffffff;
    font-size: 11.5px;
    font-weight: 600;
    padding: 5px 10px;
    border-radius: 12px 0 0 12px;
    white-space: nowrap;
    line-height: 14px;
}


.tw-tag-avatar {
    width: 24px;
    height: 24px;
    border-radius: 50%;
    object-fit: cover;
    border: 2px solid #ffffff;
    margin-left: -8px;
    background: #ccc;
}


/* ── corpo do texto ── */

.tw-text {
    font-size: 16px;
    line-height: 1.45;
    margin-top: 14px;
    margin-bottom: 14px;
    white-space: pre-wrap;
    word-wrap: break-word;
}

.tw-mention, .tw-hashtag, .tw-link {
    color: #1d9bf0;
    text-decoration: none;
}

/* ── media (opcional) ── */

.tw-media {
    display: grid;
    gap: 2px;
    border-radius: 16px;
    overflow: hidden;
    margin-bottom: 14px;
    border: 1px solid #eff3f4;
}


.tw-media img, .tw-media .tw-media-item { width: 100%; height: 100%; object-fit: cover; display: block; }

.tw-media.n1 { grid-template-columns: 1fr; max-height: 380px; }
.tw-media.n2 { grid-template-columns: 1fr 1fr; height: 260px; }
.tw-media.n3 { grid-template-columns: 1fr 1fr; height: 260px; }
.tw-media.n3 .m0 { grid-row: span 2; }
.tw-media.n4 { grid-template-columns: 1fr 1fr; height: 260px; }

.tw-video-wrap { position: relative; }
.tw-play { position: absolute; top: 50%; left: 50%; width: 56px; height: 56px; transform: translate(-50%, -50%); }

/* ── divisor + footer ── */

.tw-divider {
    border: none;
    border-top: 1px solid #eceff1;
    margin: 2px 0 12px 0;
}


.tw-footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
}

.tw-footer-left {
    display: flex;
    align-items: center;
    gap: 10px;
}

.tw-reply-count {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 13px;
    color: #6b7280;
}


.tw-icon-comment { width: 18px; height: 18px; }

.tw-reply-btn {
    width: 30px;
    height: 26px;
    border-radius: 8px;
    background: #f0f2f4;
    display: flex;
    align-items: center;
    justify-content: center;
    color: #536471;
}


.tw-icon-reply-btn { width: 15px; height: 15px; }

.tw-time {
    font-size: 13px;
    color: #9aa0a6;
}

"""


# ─────────────────────────────────────────────────────────────────────────────
# TEMPLATE HTML
# ─────────────────────────────────────────────────────────────────────────────

def _build_media_html(image_uris: list[str], video_thumb_uri: Optional[str]) -> str:
    if video_thumb_uri:
        return (
            '<div class="tw-media n1"><div class="tw-video-wrap">'
            f'<img class="tw-media-item" src="{video_thumb_uri}">{_ICON_PLAY}'
            "</div></div>"
        )
    n = len(image_uris)
    if n == 0:
        return ""
    cls = f"n{min(n, 4)}"
    items = "".join(
        f'<img class="tw-media-item m{i}" src="{uri}">' for i, uri in enumerate(image_uris)
    )
    return f'<div class="tw-media {cls}">{items}</div>'


def _build_tagged_html(tagged: list[TaggedUser], tagged_avatar_uris: list[str]) -> str:
    if not tagged:
        return ""
    tags_html = ""
    for tag, avatar_uri in zip(tagged, tagged_avatar_uris):
        name = html_lib.escape(tag.name)
        tags_html += (
            '<div class="tw-tag">'
            f'<span class="tw-tag-pill">{name}</span>'
            f'<img class="tw-tag-avatar" src="{avatar_uri}">'
            "</div>"
        )
    return (
        '<div class="tw-tagged">'
        '<div class="tw-tagged-label">Marcados</div>'
        f'<div class="tw-tagged-list">{tags_html}</div>'
        "</div>"
    )


def _build_html(
    data: TwitterCardData,
    avatar_uri: str,
    image_uris: list[str],
    video_uri: Optional[str],
    tagged_avatar_uris: list[str],
) -> str:
    verified_badge = _ICON_VERIFIED if (data.verified and not data.anonymous) else ""
    text_html      = _format_text(data.text)
    media_html     = _build_media_html(image_uris, video_uri)
    tagged_html    = _build_tagged_html(data.tagged, tagged_avatar_uris)
    rel_time       = _relative_time(data.timestamp)
    abs_time       = data.timestamp.strftime("%H:%M · %d/%m/%Y")

    if data.anonymous:
        # Ficha anónima: esconde nome/username reais e usa o avatar genérico.
        display_name = "Anônimo"
        username_html = ""
    else:
        display_name = html_lib.escape(data.display_name)
        username_html = f'<span class="tw-username">{html_lib.escape(data.username)}</span>'

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>{_CSS}</style>
</head>
<body>
<div class="tw-card" id="card">
  <div class="tw-header">
    <img class="tw-avatar" src="{avatar_uri}">
    <div class="tw-header-info">
      <div class="tw-name-row">
        <span class="tw-name">{display_name}</span>
        {verified_badge}
      </div>
      {username_html}
    </div>
    {tagged_html}
  </div>
  <div class="tw-text">{text_html}</div>
  {media_html}
  <hr class="tw-divider">
  <div class="tw-footer">
    <div class="tw-footer-left">
      <span class="tw-reply-count">{_ICON_COMMENT}{_format_count(data.reply_count)}</span>
      <span class="tw-reply-btn">{_ICON_REPLY_BTN}</span>
    </div>
    <span class="tw-time" title="{abs_time}">{rel_time}</span>
  </div>
</div>
</body>
</html>"""


# ─────────────────────────────────────────────────────────────────────────────
# RENDERIZADOR — ciclo de vida do Playwright/Chromium
# ─────────────────────────────────────────────────────────────────────────────

class TwitterCardRenderer:
    """
    Mantém UM browser Chromium headless vivo entre chamadas (muito mais rápido
    do que abrir/fechar um browser a cada card). Chama `start()` uma vez no
    arranque do bot e `close()` no encerramento.
    """

    def __init__(self, *, scale: int = DEVICE_SCALE_FACTOR) -> None:
        self._scale       = scale
        self._playwright: Optional[Playwright] = None
        self._browser:    Optional[Browser] = None
        self._context:    Optional[BrowserContext] = None
        self._lock        = asyncio.Lock()

    async def start(self) -> None:
        async with self._lock:
            if self._context is not None:
                return
            try:
                self._playwright = await async_playwright().start()
                self._browser = await self._playwright.chromium.launch(
                    headless=True,
                    args=["--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage"],
                )
            except Exception as exc:
                log.exception(
                    "Falha ao iniciar o Chromium do Playwright. "
                    "Confirma que correste: playwright install chromium"
                )
                raise TwitterRenderError(
                    "Chromium do Playwright não encontrado. Executa "
                    "'playwright install chromium' e tenta novamente."
                ) from exc

            self._context = await self._browser.new_context(
                viewport={"width": VIEWPORT_WIDTH, "height": 900},
                device_scale_factor=self._scale,
            )
            log.info("twitter_renderer: Chromium iniciado (scale=%sx).", self._scale)

    async def close(self) -> None:
        async with self._lock:
            if self._context:
                await self._context.close()
                self._context = None
            if self._browser:
                await self._browser.close()
                self._browser = None
            if self._playwright:
                await self._playwright.stop()
                self._playwright = None
            await _cache.close()
            log.info("twitter_renderer: Chromium encerrado.")

    async def render(self, data: TwitterCardData) -> bytes:
        if self._context is None:
            await self.start()
        assert self._context is not None

        if data.anonymous:
            avatar_uri = _ANON_AVATAR_DATA_URI
        else:
            avatar_uri = await _cache.get_data_uri(data.avatar_url)
        image_uris = [await _cache.get_data_uri(u) for u in data.images[:MAX_IMAGES]]
        video_uri  = await _cache.get_data_uri(data.video_thumbnail) if data.video_thumbnail else None
        tagged_avatar_uris = [
            await _cache.get_data_uri(t.avatar_url) for t in data.tagged[:MAX_TAGGED]
        ]

        html_doc = _build_html(
            data,
            avatar_uri,
            image_uris,
            video_uri,
            tagged_avatar_uris,
        )

        page = await self._context.new_page()
        try:
            await page.set_content(html_doc, wait_until="load")
            card = await page.query_selector("#card")
            if card is None:
                raise TwitterRenderError("Elemento #card não encontrado no HTML gerado.")
            return await card.screenshot(type="png")
        except TwitterRenderError:
            raise
        except Exception as exc:
            log.exception("Falha ao renderizar card estilo Tellonym.")
            raise TwitterRenderError(str(exc)) from exc
        finally:
            await page.close()


# ─────────────────────────────────────────────────────────────────────────────
# API DE CONVENIÊNCIA (é isto que outros módulos, ex. tellonym.py, devem usar)
# ─────────────────────────────────────────────────────────────────────────────

_renderer = TwitterCardRenderer()


async def start_renderer() -> None:
    """Chamar uma vez no arranque do bot (ex.: dentro de on_ready)."""
    await _renderer.start()


async def close_renderer() -> None:
    """Chamar uma vez no encerramento do bot, para libertar o Chromium."""
    await _renderer.close()


async def render_tweet_card(data: TwitterCardData, *, filename: str = "tellonym.png") -> discord.File:
    """
    Gera o PNG e devolve já como discord.File, pronto para `channel.send(file=...)`.
    Lança TwitterRenderError em caso de falha (chromium ausente, timeout, etc.).
    """
    png_bytes = await _renderer.render(data)
    return discord.File(io.BytesIO(png_bytes), filename=filename)


def ensure_chromium_installed() -> None:
    """
    Utilitário opcional e SÍNCRONO para garantir que o Chromium do Playwright
    está instalado. Corre `playwright install chromium` via subprocess.
    Chamar isto manualmente uma vez (ex.: num script de setup), não a cada boot.
    """
    try:
        subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        raise TwitterRenderError(
            "Falha ao instalar o Chromium do Playwright automaticamente. "
            "Executa manualmente: playwright install chromium"
        ) from exc


# ─────────────────────────────────────────────────────────────────────────────
# SISTEMA DE COMENTÁRIOS
# ─────────────────────────────────────────────────────────────────────────────
#
# Tudo o que se segue é ADITIVO: não altera nenhuma função/classe acima, só
# acrescenta o necessário para o tellonym_interactions.py conseguir guardar
# comentários, guardar os dados originais de cada card (para poder voltar a
# renderizar a imagem) e manter a contagem de respostas sempre sincronizada.
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(slots=True)
class Comment:
    """Um comentário/resposta associado a um card do Tellonym."""
    author:    str
    text:      str
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    author_id: Optional[int] = None  # ID do Discord do autor, para poder mencionar corretamente

    def to_dict(self) -> dict:
        return {
            "author": self.author,
            "text": self.text,
            "timestamp": self.timestamp.isoformat(),
            "author_id": self.author_id,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "Comment":
        return cls(
            author=raw["author"],
            text=raw["text"],
            timestamp=datetime.fromisoformat(raw["timestamp"]),
            author_id=raw.get("author_id"),
        )


COMMENTS_DB_PATH  = Path.home() / ".cache" / "twitter_renderer" / "comments.json"
CARD_DATA_DB_PATH = Path.home() / ".cache" / "twitter_renderer" / "card_data.json"


class CommentStore:
    """
    Guarda os comentários de cada card (indexados pelo message_id do Discord)
    num ficheiro JSON em disco. Usa um asyncio.Lock para serializar o acesso
    e evitar corrupção de dados quando vários utilizadores comentam ao mesmo
    tempo.
    """

    def __init__(self, path: Path = COMMENTS_DB_PATH) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()

    def _read_all(self) -> dict[str, list[dict]]:
        if not self._path.exists():
            return {}
        try:
            with self._path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            log.exception("Falha ao ler o ficheiro de comentários: %s", self._path)
            return {}

    def _write_all(self, data: dict[str, list[dict]]) -> None:
        tmp_path = self._path.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        tmp_path.replace(self._path)

    async def add_comment(self, message_id: int, comment: Comment) -> int:
        """Guarda um novo comentário e devolve a contagem total atualizada."""
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            key = str(message_id)
            data.setdefault(key, []).append(comment.to_dict())
            await asyncio.to_thread(self._write_all, data)
            return len(data[key])

    async def get_comments(self, message_id: int) -> list[Comment]:
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            raw = data.get(str(message_id), [])
            return [Comment.from_dict(c) for c in raw]

    async def count(self, message_id: int) -> int:
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            return len(data.get(str(message_id), []))


comment_store = CommentStore()


def _card_data_to_dict(data: TwitterCardData) -> dict:
    return {
        "display_name":    data.display_name,
        "username":        data.username,
        "avatar_url":      data.avatar_url,
        "text":            data.text,
        "timestamp":       data.timestamp.isoformat(),
        "verified":        data.verified,
        "theme":           data.theme,
        "images":          data.images,
        "video_thumbnail": data.video_thumbnail,
        "mentioned":       data.mentioned,
        "tagged":          [{"name": t.name, "avatar_url": t.avatar_url} for t in data.tagged],
        "reply_count":     data.reply_count,
        "anonymous":       data.anonymous,
    }


def _card_data_from_dict(raw: dict) -> TwitterCardData:
    return TwitterCardData(
        display_name=raw["display_name"],
        username=raw["username"],
        avatar_url=raw["avatar_url"],
        text=raw["text"],
        timestamp=datetime.fromisoformat(raw["timestamp"]),
        verified=raw.get("verified", False),
        theme=raw.get("theme", "light"),
        images=raw.get("images", []),
        video_thumbnail=raw.get("video_thumbnail"),
        mentioned=raw.get("mentioned", []),
        tagged=[TaggedUser(name=t["name"], avatar_url=t["avatar_url"]) for t in raw.get("tagged", [])],
        reply_count=raw.get("reply_count", 0),
        anonymous=raw.get("anonymous", False),
    )


class CardDataStore:
    """
    Guarda os dados originais (TwitterCardData) de cada card publicado,
    indexados pelo message_id do Discord. Necessário para poder voltar a
    renderizar a imagem (por exemplo depois de um novo comentário) sem
    perder a informação original do card (autor, texto, marcados, etc.).
    """

    def __init__(self, path: Path = CARD_DATA_DB_PATH) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()

    def _read_all(self) -> dict[str, dict]:
        if not self._path.exists():
            return {}
        try:
            with self._path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            log.exception("Falha ao ler o ficheiro de dados de cards: %s", self._path)
            return {}

    def _write_all(self, data: dict[str, dict]) -> None:
        tmp_path = self._path.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        tmp_path.replace(self._path)

    async def save(self, message_id: int, data: TwitterCardData) -> None:
        async with self._lock:
            all_data = await asyncio.to_thread(self._read_all)
            all_data[str(message_id)] = _card_data_to_dict(data)
            await asyncio.to_thread(self._write_all, all_data)

    async def load(self, message_id: int) -> Optional[TwitterCardData]:
        async with self._lock:
            all_data = await asyncio.to_thread(self._read_all)
            raw = all_data.get(str(message_id))
            return _card_data_from_dict(raw) if raw is not None else None


card_data_store = CardDataStore()


async def render_tweet_card_with_comment_count(
    data: TwitterCardData,
    message_id: int,
    *,
    filename: str = "tellonym.png",
) -> discord.File:
    """
    Igual a render_tweet_card(), mas atualiza automaticamente data.reply_count
    com a contagem real guardada no CommentStore antes de gerar a imagem.
    Usa-se isto sempre que a imagem for regenerada depois de um novo
    comentário, para o número apresentado no card ficar sempre correto.
    """
    data.reply_count = await comment_store.count(message_id)
    return await render_tweet_card(data, filename=filename)


# ─────────────────────────────────────────────────────────────────────────────
# COG OPCIONAL — comando de teste standalone (não é obrigatório carregar isto)
# ─────────────────────────────────────────────────────────────────────────────

class TwitterRendererCog(commands.Cog):
    """
    Cog opcional só para testares a renderização isoladamente com /twittercard.
    Não é necessário carregar este Cog para usar render_tweet_card() a partir
    de outro módulo como o tellonym.py — a API de conveniência acima já chega.
    """

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        try:
            await start_renderer()
        except TwitterRenderError as exc:
            log.error("Não foi possível iniciar o twitter_renderer: %s", exc)

    @commands.hybrid_command(name="twittercard", description="Gera um card de teste estilo Tellonym.")
    async def twittercard(self, ctx: commands.Context, *, texto: str) -> None:
        await ctx.defer()
        data = TwitterCardData(
            display_name=ctx.author.display_name,
            username=ctx.author.name,
            avatar_url=str(ctx.author.display_avatar.url),
            text=texto,
            verified=False,
            theme="light",
            reply_count=0,
            tagged=[
                TaggedUser(name=ctx.author.name, avatar_url=str(ctx.author.display_avatar.url)),
            ],
        )
        try:
            file = await render_tweet_card(data)
        except TwitterRenderError as exc:
            embed = discord.Embed(
                title="Erro ao renderizar o card",
                description=str(exc),
                color=discord.Color.red(),
            )
            await ctx.send(embed=embed)
            return

        # Import feito aqui (e não no topo do módulo) para evitar import
        # circular: tellonym_interactions importa definições deste ficheiro.
        try:
            from .tellonym_interactions import CardView
        except (ImportError, ValueError):
            from tellonym_interactions import CardView

        message = await ctx.send(file=file, view=CardView())
        await card_data_store.save(message.id, data)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(TwitterRendererCog(bot))