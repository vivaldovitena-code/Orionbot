"""
twitter_renderer.py — Renderizador de Cards estilo Twitter/X (HTML + CSS + Playwright)
========================================================================================
Versão "Twitter completo": gera imagens PNG em alta resolução, tema escuro,
imitando um tweet real (avatar, nome, username, texto, e footer com contagem
de curtidas / retweets / comentários + data absoluta), renderizando HTML/CSS
num Chromium headless controlado via Playwright.

NÃO usa Pillow para desenhar manualmente — tudo é HTML + CSS convertido em PNG.

Este ficheiro é a base de dados/renderização. A camada de botões (Curtir,
Repostar, Comentar, Informações, Deletar) vive em twitter_interactions.py.

────────────────────────────────────────────────────────────────────────────
INSTALAÇÃO (uma vez só, fora do código):

    pip install playwright aiohttp
    playwright install chromium

────────────────────────────────────────────────────────────────────────────
USO A PARTIR DE OUTRO MÓDULO (ex.: tellonym.py):

    from X_renderer import render_tweet_card, TwitterCardData

    data = TwitterCardData(
        display_name=sender.display_name,
        username=sender.name,
        avatar_url=str(sender.display_avatar.url),
        text="Todo mundo namorando, e a cachorra veia aqui solta kkkkkkkkk",
        author_id=sender.id,
    )
    file = await render_tweet_card(data)      # -> discord.File pronto a enviar

Para os botões interativos (Curtir / Repostar / Comentar / Informações /
Deletar), usa o módulo twitter_interactions.py (send_tweet_card, CardView,
CommentModal), que constrói em cima das funções e classes deste ficheiro sem
alterar nada aqui.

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
HTTP_TIMEOUT        = aiohttp.ClientTimeout(total=15)

_FALLBACK_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)

# Avatar genérico (silhueta) usado quando a ficha é anónima — SVG embutido.
_ANON_AVATAR_DATA_URI = (
    "data:image/svg+xml;base64,"
    + base64.b64encode(
        (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">'
            '<circle cx="24" cy="24" r="24" fill="#3e4144"/>'
            '<circle cx="24" cy="19" r="8" fill="#71767b"/>'
            '<path d="M8 42c2-9 9-14 16-14s14 5 16 14" fill="#71767b"/>'
            "</svg>"
        ).encode()
    ).decode()
)


class TwitterRenderError(Exception):
    """Erro ao gerar o card estilo Twitter/X."""


# ─────────────────────────────────────────────────────────────────────────────
# DADOS DO CARD
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(slots=True)
class TwitterCardData:
    display_name:    str
    username:        str
    avatar_url:      str
    text:            str
    timestamp:       datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    verified:        bool = False
    images:          list[str] = field(default_factory=list)   # urls de imagens/gif anexadas
    video_thumbnail: Optional[str] = None
    like_count:      int = 0
    repost_count:    int = 0
    reply_count:     int = 0   # contagem de comentários
    anonymous:       bool = False  # True → esconde avatar/username reais, mostra "Anônimo"
    author_id:       Optional[int] = None  # ID real do Discord do autor (para permissões de delete)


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


def _absolute_time(ts: datetime) -> str:
    """Formato usado no footer do card: '06/05/2026 às 11:27'."""
    return ts.strftime("%d/%m/%Y às %H:%M")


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

_ICON_HEART = (
    '<svg viewBox="0 0 24 24" class="tw-icon" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" xmlns="http://www.w3.org/2000/svg">'
    '<path d="M12 21s-6.7-4.35-9.3-8.3C1.1 10.2 1.6 6.9 4.2 5.3c2.2-1.3 5-0.7 6.5 1.3l1.3 1.7 1.3-1.7'
    'c1.5-2 4.3-2.6 6.5-1.3 2.6 1.6 3.1 4.9 1.5 7.4C18.7 16.65 12 21 12 21z"/></svg>'
)

_ICON_RETWEET = (
    '<svg viewBox="0 0 24 24" class="tw-icon" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" xmlns="http://www.w3.org/2000/svg">'
    '<polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/>'
    '<polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>'
)

_ICON_COMMENT = (
    '<svg viewBox="0 0 24 24" class="tw-icon" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" xmlns="http://www.w3.org/2000/svg">'
    '<path d="M20 4H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h3v4l4.5-4H20a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2z"/></svg>'
)

_ICON_CHEVRON = (
    '<svg viewBox="0 0 24 24" class="tw-chevron-icon" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" xmlns="http://www.w3.org/2000/svg">'
    '<polyline points="6 9 12 15 18 9"/></svg>'
)

_ICON_PLAY = (
    '<svg viewBox="0 0 24 24" class="tw-play" xmlns="http://www.w3.org/2000/svg">'
    '<circle cx="12" cy="12" r="12" fill="rgba(0,0,0,.6)"/>'
    '<path fill="#fff" d="M9.5 7.5v9l7-4.5z"/></svg>'
)


# ─────────────────────────────────────────────────────────────────────────────
# CSS — tema escuro estilo Twitter/X
# ─────────────────────────────────────────────────────────────────────────────

_CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }

body {
    background: transparent;
    font-family: -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}

.tw-card {
    width: 600px;
    padding: 16px 18px;
    background: #000000;
    border: 1px solid #2f3336;
    border-radius: 16px;
    color: #e7e9ea;
}

.tw-header {
    display: flex;
    align-items: flex-start;
    gap: 12px;
}

.tw-avatar {
    width: 42px;
    height: 42px;
    border-radius: 50%;
    object-fit: cover;
    flex-shrink: 0;
    background: #333;
}

.tw-header-info {
    display: flex;
    flex-direction: column;
    justify-content: center;
    min-width: 0;
    flex-grow: 1;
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
    color: #e7e9ea;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

.tw-badge { width: 16px; height: 16px; flex-shrink: 0; }

.tw-username {
    color: #71767b;
    font-size: 13px;
    margin-top: 1px;
}

.tw-chevron {
    color: #71767b;
    flex-shrink: 0;
    margin-left: auto;
}

.tw-chevron-icon { width: 18px; height: 18px; }

/* ── corpo do texto ── */

.tw-text {
    font-size: 16px;
    line-height: 1.45;
    margin-top: 12px;
    margin-bottom: 14px;
    white-space: pre-wrap;
    word-wrap: break-word;
    color: #e7e9ea;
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
    border: 1px solid #2f3336;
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
    border-top: 1px solid #2f3336;
    margin: 4px 0 12px 0;
}

.tw-footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
}

.tw-stats {
    display: flex;
    align-items: center;
    gap: 18px;
}

.tw-stat {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 13px;
    color: #71767b;
}

.tw-icon { width: 18px; height: 18px; }

.tw-time {
    font-size: 13px;
    color: #71767b;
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


def _build_html(
    data: TwitterCardData,
    avatar_uri: str,
    image_uris: list[str],
    video_uri: Optional[str],
) -> str:
    verified_badge = _ICON_VERIFIED if (data.verified and not data.anonymous) else ""
    text_html      = _format_text(data.text)
    media_html     = _build_media_html(image_uris, video_uri)
    abs_time       = _absolute_time(data.timestamp)

    if data.anonymous:
        display_name = "Anônimo"
        username_html = ""
    else:
        display_name = html_lib.escape(data.display_name)
        username_html = f'<span class="tw-username">@{html_lib.escape(data.username)}</span>'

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
    <div class="tw-chevron">{_ICON_CHEVRON}</div>
  </div>
  <div class="tw-text">{text_html}</div>
  {media_html}
  <hr class="tw-divider">
  <div class="tw-footer">
    <div class="tw-stats">
      <span class="tw-stat">{_ICON_HEART}{_format_count(data.like_count)}</span>
      <span class="tw-stat">{_ICON_RETWEET}{_format_count(data.repost_count)}</span>
      <span class="tw-stat">{_ICON_COMMENT}{_format_count(data.reply_count)}</span>
    </div>
    <span class="tw-time">{abs_time}</span>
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

        html_doc = _build_html(data, avatar_uri, image_uris, video_uri)

        page = await self._context.new_page()
        try:
            await page.set_content(html_doc, wait_until="load")
            card = await page.query_selector("#card")
            if card is None:
                raise TwitterRenderError("Elemento #card não encontrado no HTML gerado.")
            return await card.screenshot(type="png", omit_background=True)
        except TwitterRenderError:
            raise
        except Exception as exc:
            log.exception("Falha ao renderizar card estilo Twitter/X.")
            raise TwitterRenderError(str(exc)) from exc
        finally:
            await page.close()


# ─────────────────────────────────────────────────────────────────────────────
# API DE CONVENIÊNCIA
# ─────────────────────────────────────────────────────────────────────────────

_renderer = TwitterCardRenderer()


async def start_renderer() -> None:
    """Chamar uma vez no arranque do bot (ex.: dentro de on_ready)."""
    await _renderer.start()


async def close_renderer() -> None:
    """Chamar uma vez no encerramento do bot, para libertar o Chromium."""
    await _renderer.close()


async def render_tweet_card(data: TwitterCardData, *, filename: str = "tweet.png") -> discord.File:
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
# STORES PERSISTENTES — comentários, dados do card, curtidas, retweets
# ─────────────────────────────────────────────────────────────────────────────
#
# Tudo o que se segue é ADITIVO: não altera nenhuma função/classe acima, só
# acrescenta o necessário para o twitter_interactions.py conseguir guardar
# comentários, curtidas, retweets e os dados originais de cada card (para
# poder voltar a renderizar a imagem sempre que algo mudar).
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(slots=True)
class Comment:
    """Um comentário associado a um tweet."""
    author:    str
    text:      str
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    author_id: Optional[int] = None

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
LIKES_DB_PATH     = Path.home() / ".cache" / "twitter_renderer" / "likes.json"
REPOSTS_DB_PATH   = Path.home() / ".cache" / "twitter_renderer" / "reposts.json"


class _JsonStore:
    """Base simples de leitura/escrita atómica em JSON, serializada por lock."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()

    def _read_all(self) -> dict:
        if not self._path.exists():
            return {}
        try:
            with self._path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            log.exception("Falha ao ler %s", self._path)
            return {}

    def _write_all(self, data: dict) -> None:
        tmp_path = self._path.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        tmp_path.replace(self._path)


class CommentStore(_JsonStore):
    """Guarda os comentários de cada tweet (indexados pelo message_id)."""

    def __init__(self, path: Path = COMMENTS_DB_PATH) -> None:
        super().__init__(path)

    async def add_comment(self, message_id: int, comment: Comment) -> int:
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

    async def delete_all(self, message_id: int) -> None:
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            data.pop(str(message_id), None)
            await asyncio.to_thread(self._write_all, data)


comment_store = CommentStore()


def _card_data_to_dict(data: TwitterCardData) -> dict:
    return {
        "display_name":    data.display_name,
        "username":        data.username,
        "avatar_url":      data.avatar_url,
        "text":            data.text,
        "timestamp":       data.timestamp.isoformat(),
        "verified":        data.verified,
        "images":          data.images,
        "video_thumbnail": data.video_thumbnail,
        "like_count":      data.like_count,
        "repost_count":    data.repost_count,
        "reply_count":     data.reply_count,
        "anonymous":       data.anonymous,
        "author_id":       data.author_id,
    }


def _card_data_from_dict(raw: dict) -> TwitterCardData:
    return TwitterCardData(
        display_name=raw["display_name"],
        username=raw["username"],
        avatar_url=raw["avatar_url"],
        text=raw["text"],
        timestamp=datetime.fromisoformat(raw["timestamp"]),
        verified=raw.get("verified", False),
        images=raw.get("images", []),
        video_thumbnail=raw.get("video_thumbnail"),
        like_count=raw.get("like_count", 0),
        repost_count=raw.get("repost_count", 0),
        reply_count=raw.get("reply_count", 0),
        anonymous=raw.get("anonymous", False),
        author_id=raw.get("author_id"),
    )


class CardDataStore(_JsonStore):
    """
    Guarda os dados originais (TwitterCardData) de cada tweet publicado,
    indexados pelo message_id do Discord. Necessário para poder voltar a
    renderizar a imagem (curtidas, retweets, comentários) sem perder a
    informação original do tweet.
    """

    def __init__(self, path: Path = CARD_DATA_DB_PATH) -> None:
        super().__init__(path)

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

    async def delete(self, message_id: int) -> None:
        async with self._lock:
            all_data = await asyncio.to_thread(self._read_all)
            all_data.pop(str(message_id), None)
            await asyncio.to_thread(self._write_all, all_data)


card_data_store = CardDataStore()


class LikeStore(_JsonStore):
    """Guarda quem curtiu cada tweet: {message_id: [user_id, ...]}."""

    def __init__(self, path: Path = LIKES_DB_PATH) -> None:
        super().__init__(path)

    async def toggle(self, message_id: int, user_id: int) -> tuple[bool, int]:
        """Alterna curtida. Devolve (curtiu_agora, contagem_total)."""
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            key = str(message_id)
            users: list = data.setdefault(key, [])
            if user_id in users:
                users.remove(user_id)
                liked_now = False
            else:
                users.append(user_id)
                liked_now = True
            await asyncio.to_thread(self._write_all, data)
            return liked_now, len(users)

    async def count(self, message_id: int) -> int:
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            return len(data.get(str(message_id), []))

    async def has_liked(self, message_id: int, user_id: int) -> bool:
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            return user_id in data.get(str(message_id), [])

    async def delete_all(self, message_id: int) -> None:
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            data.pop(str(message_id), None)
            await asyncio.to_thread(self._write_all, data)


like_store = LikeStore()


class RepostStore(_JsonStore):
    """
    Guarda quem repostou cada tweet e a mensagem de notificação criada, para
    poder desfazer o repost (apaga a mensagem de notificação e remove da
    contagem): {message_id: {user_id: {"channel_id": int, "message_id": int}}}
    """

    def __init__(self, path: Path = REPOSTS_DB_PATH) -> None:
        super().__init__(path)

    async def add(self, message_id: int, user_id: int, channel_id: int, notif_message_id: int) -> int:
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            key = str(message_id)
            entry = data.setdefault(key, {})
            entry[str(user_id)] = {"channel_id": channel_id, "message_id": notif_message_id}
            await asyncio.to_thread(self._write_all, data)
            return len(entry)

    async def remove(self, message_id: int, user_id: int) -> tuple[Optional[dict], int]:
        """Remove o repost do utilizador. Devolve (dados_da_notif_removida, contagem_total)."""
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            key = str(message_id)
            entry = data.get(key, {})
            removed = entry.pop(str(user_id), None)
            await asyncio.to_thread(self._write_all, data)
            return removed, len(entry)

    async def has_reposted(self, message_id: int, user_id: int) -> bool:
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            return str(user_id) in data.get(str(message_id), {})

    async def count(self, message_id: int) -> int:
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            return len(data.get(str(message_id), {}))

    async def delete_all(self, message_id: int) -> None:
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            data.pop(str(message_id), None)
            await asyncio.to_thread(self._write_all, data)
            
    async def get_all(self, message_id: int) -> list[dict]:
        """
        Devolve todos os reposts registados para este tweet, como lista de
        dicts {"user_id": int, "channel_id": int, "message_id": int}.
        Usado para apagar todas as notificações de repost quando o tweet
        original é deletado.
        """
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            entry = data.get(str(message_id), {})
            return [
                {"user_id": int(uid), "channel_id": v["channel_id"], "message_id": v["message_id"]}
                for uid, v in entry.items()
            ]

repost_store = RepostStore()


async def render_tweet_card_synced(
    data: TwitterCardData,
    message_id: int,
    *,
    filename: str = "tweet.png",
) -> discord.File:
    """
    Igual a render_tweet_card(), mas sincroniza automaticamente like_count,
    repost_count e reply_count com os stores persistentes antes de gerar a
    imagem. Usa-se isto sempre que a imagem for regenerada depois de uma
    curtida, um repost ou um novo comentário, para os números apresentados
    no card ficarem sempre corretos.
    """
    data.like_count   = await like_store.count(message_id)
    data.repost_count = await repost_store.count(message_id)
    data.reply_count  = await comment_store.count(message_id)
    return await render_tweet_card(data, filename=filename)


async def purge_tweet_data(message_id: int) -> None:
    """Remove todos os dados persistentes associados a um tweet apagado."""
    await comment_store.delete_all(message_id)
    await like_store.delete_all(message_id)
    await repost_store.delete_all(message_id)
    await card_data_store.delete(message_id)


# ─────────────────────────────────────────────────────────────────────────────
# COG OPCIONAL — comando de teste standalone (não é obrigatório carregar isto)
# ─────────────────────────────────────────────────────────────────────────────

class XTwitterRendererCog(commands.Cog):
    """
    Cog opcional só para testares a renderização isoladamente com /tweetcard.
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

    @commands.hybrid_command(name="tweetcard", description="Gera um tweet de teste.")
    async def tweetcard(self, ctx: commands.Context, *, texto: str) -> None:
        await ctx.defer()
        data = TwitterCardData(
            display_name=ctx.author.display_name,
            username=ctx.author.name,
            avatar_url=str(ctx.author.display_avatar.url),
            text=texto,
            author_id=ctx.author.id,
        )
        try:
            file = await render_tweet_card(data)
        except TwitterRenderError as exc:
            embed = discord.Embed(
                title="Erro ao renderizar o tweet",
                description=str(exc),
                color=discord.Color.red(),
            )
            await ctx.send(embed=embed)
            return

        try:
            from .X_interactions import CardView
        except (ImportError, ValueError):
            from X_interactions import CardView

        message = await ctx.send(file=file, view=CardView())
        await card_data_store.save(message.id, data)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(XTwitterRendererCog(bot))