"""
match.py — Sistema de Match com Components V2
======================================================
Fluxo:
  1. Admin configura o embed de convite via "Embed" (builder V2 ephemeral)
  2. Builder: Adicionar/Editar blocos, definir cor, Enviar (channel select), Salvar
  3. Embed publicado no canal escolhido, com o botão fixo "Enviar Match"
  4. Utilizador clica no botão → Modal com os dados do perfil de match
  5. Bot monta o card de match (embed clássico, estilo "perfil") e publica-o no
     Canal de Match configurado no painel principal

Canais:
  • Canal do embed de convite → escolhido ao clicar em "Enviar" dentro do builder
    (pode ser qualquer canal de texto do servidor, tal como no builder original)
  • Canal de Match            → configurado através do botão "Canal" no painel
                                 principal; é para onde os cards de match
                                 preenchidos pelos utilizadores são publicados
"""

from __future__ import annotations

import asyncio
import copy
import logging
import re
from datetime import datetime, timezone

import discord
from discord.ext import commands

log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# METADADOS
# ─────────────────────────────────────────────────────────────────────────────

MENU_INFO   = {"name": "Match", "description": "Sistema de Match"}
SECTION     = "match"
TITLE       = "Sistema de Match"
DESCRIPTION = "Configure o sistema de perfis de match no servidor."

DEFAULTS: dict = {
    "enabled":       False,
    "channel_match": None,
    "embed_cfg":     {},
    "posts":         {},
}

_BLOCK_LABELS = {
    "section":   "Texto / Seção",
    "gallery":   "Galeria",
    "separator": "Separador",
}

# Botão de "Enviar Match" — é SEMPRE adicionado ao embed de convite (não é
# mais opcional por secção). O admin pode personalizar o nome exibido e usar
# emojis do Discord (padrão ou personalizado do servidor) através do botão
# "Botão" dentro do builder V2 (painel "Embed").
_MATCH_BUTTON_LABEL     = "Enviar Match"
_MATCH_BUTTON_CUSTOM_ID = "match_send_btn"

_CUSTOM_EMOJI_RE = re.compile(r"<(a?):([a-zA-Z0-9_]+):(\d+)>")


def _parse_button_display(raw: str) -> tuple[str, dict | None]:
    """
    Analisa o texto configurado pelo admin para o botão de match e devolve
    (label, emoji_dict). Suporta:
      • Texto simples                         -> label = texto
      • Emoji unicode dentro do texto          -> label = texto (renderiza normalmente)
      • Emoji personalizado <:nome:id> / <a:nome:id> -> extraído para o campo
        "emoji" do componente, removido do texto do label
    Se o texto ficar vazio, usa o nome padrão "Enviar Match".
    """
    raw = (raw or "").strip()
    if not raw:
        return _MATCH_BUTTON_LABEL, None

    m = _CUSTOM_EMOJI_RE.search(raw)
    if not m:
        return raw, None

    animated, name, emoji_id = m.groups()
    label = (raw[:m.start()] + raw[m.end():]).strip()
    emoji = {"name": name, "id": emoji_id, "animated": bool(animated)}
    return (label or _MATCH_BUTTON_LABEL), emoji


def _partial_emoji(emoji_dict: dict | None) -> discord.PartialEmoji | None:
    """Converte o dict de emoji (payload raw) para discord.PartialEmoji (objetos discord.ui)."""
    if not emoji_dict:
        return None
    return discord.PartialEmoji(
        name=emoji_dict["name"],
        id=int(emoji_dict["id"]),
        animated=emoji_dict.get("animated", False),
    )


def _match_button_component(button_name: str) -> dict:
    """Componente V2/raw (Action Row + Button) do botão fixo 'Enviar Match'."""
    label, emoji = _parse_button_display(button_name)
    btn: dict = {
        "type":      2,
        "style":     1,
        "label":     label,
        "custom_id": _MATCH_BUTTON_CUSTOM_ID,
    }
    if emoji:
        btn["emoji"] = emoji
    return {"type": 1, "components": [btn]}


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


# Lock para evitar condições de corrida ao alterar curtidas/notificações de
# um post de match concorrentemente (vários cliques quase simultâneos).
_POSTS_LOCK = asyncio.Lock()


def _post_data(bot, guild_id: int, message_id: int) -> dict | None:
    """Devolve os dados persistidos (owner_id, likes, notify) de um post de match, ou None."""
    cfg   = _cfg(bot, guild_id)
    posts = cfg.setdefault("posts", {})
    return posts.get(str(message_id))


def _new_post_data(bot, guild_id: int, message_id: int, owner_id: int) -> dict:
    """Cria e persiste a entrada de um novo post de match."""
    cfg   = _cfg(bot, guild_id)
    posts = cfg.setdefault("posts", {})
    data  = {"owner_id": owner_id, "likes": [], "notify": True}
    posts[str(message_id)] = data
    return data


def _ch_fmt(guild: discord.Guild, cid) -> str:
    if not cid:
        return "Não definido"
    c = guild.get_channel(int(cid))
    return c.mention if c else "Canal removido"


def _status_fmt(v: bool) -> str:
    return "Ativo" if v else "Inativo"


def _error_embed(description: str) -> discord.Embed:
    """Embed padronizado para mensagens de erro (nunca texto simples)."""
    return discord.Embed(description=description, color=0xFFFFFF)


def _success_embed(description: str) -> discord.Embed:
    """Embed padronizado para mensagens de sucesso/confirmação."""
    return discord.Embed(description=description, color=0xFFFFFF)


def _info_embed(description: str) -> discord.Embed:
    """Embed padronizado para mensagens informativas neutras."""
    return discord.Embed(description=description, color=0xFFFFFF)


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
    Envia uma mensagem com Components V2 directamente via HTTP raw (o
    discord.py não expõe um caminho de alto nível para payloads V2 puros).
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
    """Media Gallery V2 (type 12) — mostra várias imagens "soltas"."""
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
    """Payload V2 final enviado no canal escolhido em 'Enviar'."""
    blocks      = embed_cfg.get("blocks", [])
    color       = embed_cfg.get("color", 0x5865F2)
    button_name = embed_cfg.get("button_name", "")

    inner = _blocks_to_inner(blocks)

    if not inner:
        inner = [
            {"type": 10, "content": "## Enviar Match"},
            {"type": 14, "divider": False, "spacing": 1},
            {
                "type":    10,
                "content": "Clique no botão abaixo para enviar o seu perfil de match.",
            },
        ]

    # O botão "Enviar Match" é obrigatório — é sempre adicionado uma vez,
    # com o nome/emoji personalizado configurado no painel (ou o padrão).
    inner.append(_match_button_component(button_name))

    return {
        "content":     "",
        "embeds":      [],
        "attachments": [],
        "flags":       1 << 15,
        "components":  [{"type": 17, "accent_color": color, "components": inner}],
    }


def _builder_payload(embed_cfg: dict, builder_view: discord.ui.View) -> dict:
    """Payload V2 do painel builder (preview + controles)."""
    blocks      = embed_cfg.get("blocks", [])
    color       = embed_cfg.get("color")
    button_name = embed_cfg.get("button_name", "")

    inner = _blocks_to_inner(blocks)
    # O botão "Enviar Match" é obrigatório — aparece sempre no preview,
    # já com o nome/emoji personalizado configurado em "Botão".
    inner.append(_match_button_component(button_name))

    container: dict = {"type": 17, "components": inner}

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


async def _open_builder(i: discord.Interaction, builder: "MatchBuilderView") -> None:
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


async def _patch_builder(i: discord.Interaction, builder: "MatchBuilderView") -> None:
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

    def __init__(self, builder: "MatchBuilderView", *, edit_index: int | None = None) -> None:
        super().__init__()
        self.builder    = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.embed_cfg["blocks"][edit_index]
            self.image_url.default = b.get("image_url", "")
            self.text.default      = b.get("text", "")

    async def on_submit(self, i: discord.Interaction) -> None:
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        block = {
            "type":      "section",
            "image_url": self.image_url.value.strip(),
            "text":      self.text.value,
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

    def __init__(self, builder: "MatchBuilderView", *, edit_index: int | None = None) -> None:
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

    def __init__(self, builder: "MatchBuilderView") -> None:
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


class _BotaoModal(discord.ui.Modal, title="Configurar Botão"):
    nome_botao = discord.ui.TextInput(
        label="Nome do botão Match (opcional)",
        style=discord.TextStyle.short,
        required=False, max_length=80,
        placeholder="Ex: Enviar Match",
    )

    def __init__(self, builder: "MatchBuilderView") -> None:
        super().__init__()
        self.builder = builder
        if builder.embed_cfg.get("button_name"):
            self.nome_botao.default = builder.embed_cfg["button_name"]

    async def on_submit(self, i: discord.Interaction) -> None:
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self.builder.embed_cfg["button_name"] = self.nome_botao.value.strip()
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
    def __init__(self, builder: "MatchBuilderView", *, edit_index: int | None = None) -> None:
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
    builder: "MatchBuilderView",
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
    def __init__(self, builder: "MatchBuilderView") -> None:
        super().__init__(
            placeholder="Adicionar item",
            options=[
                discord.SelectOption(label="Texto / Seção",  value="section",
                    description="Texto com imagem opcional"),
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
    def __init__(self, builder: "MatchBuilderView") -> None:
        blocks  = builder.embed_cfg.get("blocks", [])
        options = []
        for idx, b in enumerate(blocks):
            t     = b.get("type", "")
            label = _BLOCK_LABELS.get(t, t)
            if t == "section":
                has_img = "img " if b.get("image_url", "").strip() else ""
                txt     = (b.get("text", "") or "-")[:30]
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
    def __init__(self, builder: "MatchBuilderView") -> None:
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


class _BotaoBtn(discord.ui.Button):
    """Abre o modal para personalizar o nome/emoji do botão obrigatório 'Enviar Match'."""

    def __init__(self, builder: "MatchBuilderView") -> None:
        super().__init__(label="Botão", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, i: discord.Interaction) -> None:
        if not self.builder._check(i):
            await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
            return
        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.send_modal(_BotaoModal(self.builder)), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass


class _BuilderEnviarBtn(discord.ui.Button):
    """Abre o canal select para enviar o embed de convite no servidor."""

    def __init__(self, builder: "MatchBuilderView") -> None:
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
    def __init__(self, builder: "MatchBuilderView") -> None:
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

        # Salvar no config
        bot = i.client
        cfg = _cfg(bot, i.guild_id)
        cfg["embed_cfg"] = copy.deepcopy(self.builder.embed_cfg)
        await _persist(bot, i.guild_id)

        ok_payload = {
            "components": [{
                "type": 17,
                "components": [
                    {"type": 10, "content": "## Embed guardado com sucesso!"},
                    {"type": 10, "content": "Usa **Enviar** para publicar o convite de match."},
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

        embed_cfg   = self._p.builder.embed_cfg
        button_name = embed_cfg.get("button_name", "")

        payload = _submission_payload(embed_cfg)
        msg     = await _send_v2(ch, payload)

        if msg:
            i.client.add_view(MatchChannelView(button_name))
            await i.response.edit_message(
                content=None, embed=_success_embed(f"Embed enviado para {ch.mention}!"), view=None
            )
        else:
            # Fallback embed normal + botão, caso o Components V2 falhe
            em_fb = discord.Embed(
                title="Enviar Match",
                description="Clique no botão abaixo para enviar o seu perfil de match.",
                color=0xFFFFFF,
            )
            match_view = MatchChannelView(button_name)
            try:
                await ch.send(embed=em_fb, view=match_view)
                i.client.add_view(match_view)
                await i.response.edit_message(
                    content=None, embed=_success_embed(f"Enviado para {ch.mention} (fallback)."), view=None
                )
            except discord.HTTPException as e:
                await i.response.edit_message(content=None, embed=_error_embed(f"Erro: {e}"), view=None)


class _ChannelSendView(discord.ui.View):
    def __init__(self, builder: "MatchBuilderView") -> None:
        super().__init__(timeout=60)
        self.builder = builder
        self.add_item(_ChannelSendSelect(self))


# ─────────────────────────────────────────────────────────────────────────────
# BUILDER — VIEW PRINCIPAL
# ─────────────────────────────────────────────────────────────────────────────

class MatchBuilderView(discord.ui.View):
    """
    View do builder V2 (ephemeral).
    Layout:
      Row 0: Select "Adicionar item"
      Row 1: Select "Editar item"
      Row 2: [Cor] [Enviar] [Botão] [Salvar]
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
        self.add_item(_BotaoBtn(self))
        self.add_item(_BuilderSaveBtn(self))

    def rebuild(self) -> None:
        self._build()

    def _check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.config_view._oid


# ─────────────────────────────────────────────────────────────────────────────
# CARD DE MATCH — embed clássico enviado no Canal de Match
# ─────────────────────────────────────────────────────────────────────────────

# Cor do card final de match — branco, igual aos restantes embeds do bot
# (painel, confirmações, erros).
_MATCH_CARD_COLOR = 0xFFFFFF


def _build_match_embed(
    guild: discord.Guild,
    author: discord.Member | discord.User,
    sobre_mim: str,
    procura: str,
    idade: str,
    estado: str,
    genero: str,
    link_perfil: str,
) -> discord.Embed:
    em = discord.Embed(color=_MATCH_CARD_COLOR)

    icon_url = guild.icon.url if guild.icon else None
    em.set_author(name=guild.name, icon_url=icon_url)
    em.set_footer(text=guild.name, icon_url=icon_url)
    em.timestamp = datetime.now(timezone.utc)

    em.set_thumbnail(url=author.display_avatar.url)

    em.add_field(name="Nome",     value=author.display_name, inline=False)
    em.add_field(name="Sobre Mim", value=sobre_mim[:1000], inline=False)
    em.add_field(name="Procura",  value=f"› {procura}",     inline=False)
    em.add_field(name="Idade",    value=f"› {idade}",       inline=True)
    em.add_field(name="Estado",   value=f"› {estado}",      inline=True)
    em.add_field(name="Qual gênero se identifica", value=f"› {genero}", inline=False)
    em.add_field(
        name=f"Clique abaixo para ser redirecionado ao perfil do(a) {author.display_name}",
        value=f"[Clique Aqui]({link_perfil})",
        inline=False,
    )

    return em


# ─────────────────────────────────────────────────────────────────────────────
# CARD DE MATCH — BOTÕES DE INTERAÇÃO (curtir / menu / sininho / deletar)
# ─────────────────────────────────────────────────────────────────────────────

_LIKE_CUSTOM_ID = "match_post_like"
_MENU_CUSTOM_ID = "match_post_menu"
_BELL_CUSTOM_ID = "match_post_bell"
_DEL_CUSTOM_ID  = "match_post_del"

_LIKE_EMOJI     = discord.PartialEmoji(name="872194facebookheart", id=1523329228928585958)
_BELL_ON_EMOJI  = discord.PartialEmoji(name="bell",                id=1523329152739049474)
_BELL_OFF_EMOJI = discord.PartialEmoji(name="notification",        id=1523329179125416068)
_DEL_EMOJI      = discord.PartialEmoji(name="bin",                 id=1523330231694524516)


async def _notify_like(bot, owner_id: int, liker: discord.abc.User) -> None:
    """Envia DM ao dono do post avisando da curtida, se as notificações estiverem ativas."""
    try:
        owner = bot.get_user(owner_id) or await bot.fetch_user(owner_id)
    except discord.HTTPException:
        return
    if not owner:
        return
    em = discord.Embed(description=f"{liker.mention} curtiu o seu Match", color=0xFFFFFF)
    try:
        await owner.send(embed=em)
    except discord.HTTPException:
        pass


class _LikeBtn(discord.ui.Button):
    def __init__(self, count: int = 0) -> None:
        super().__init__(
            label=str(count),
            emoji=_LIKE_EMOJI,
            style=discord.ButtonStyle.secondary,
            custom_id=_LIKE_CUSTOM_ID,
        )

    async def callback(self, i: discord.Interaction) -> None:
        async with _POSTS_LOCK:
            data = _post_data(i.client, i.guild_id, i.message.id)
            if data is None:
                await i.response.send_message(embed=_error_embed("Este post já não existe."), ephemeral=True)
                return

            liked = i.user.id in data["likes"]
            if liked:
                data["likes"].remove(i.user.id)
            else:
                data["likes"].append(i.user.id)
            await _persist(i.client, i.guild_id)

        view = MatchPostView(len(data["likes"]), data.get("notify", True))
        await i.response.edit_message(view=view)

        if not liked and data.get("notify", True) and i.user.id != data["owner_id"]:
            await _notify_like(i.client, data["owner_id"], i.user)


class _MenuBtn(discord.ui.Button):
    """Mostra a lista de quem curtiu o post — visível apenas para o dono."""

    def __init__(self) -> None:
        super().__init__(
            emoji="<:others:1523329206015230003>",
            style=discord.ButtonStyle.secondary,
            custom_id=_MENU_CUSTOM_ID,
        )

    async def callback(self, i: discord.Interaction) -> None:
        data = _post_data(i.client, i.guild_id, i.message.id)
        if data is None:
            await i.response.send_message(embed=_error_embed("Este post já não existe."), ephemeral=True)
            return
        if i.user.id != data["owner_id"]:
            await i.response.send_message(
                embed=_error_embed("Apenas o dono da publicação pode ver isso."), ephemeral=True
            )
            return

        likes = data.get("likes", [])
        value = "\n".join(f"› <@{uid}>" for uid in likes) if likes else "Ninguém curtiu ainda."
        em = discord.Embed(color=0xFFFFFF)
        em.add_field(name="Curtidas", value=value, inline=False)
        await i.response.send_message(embed=em, ephemeral=True)


class _BellBtn(discord.ui.Button):
    """Ativa/desativa a notificação por DM ao dono do post quando alguém curte."""

    def __init__(self, notify: bool = True) -> None:
        super().__init__(
            emoji=_BELL_ON_EMOJI if notify else _BELL_OFF_EMOJI,
            style=discord.ButtonStyle.secondary,
            custom_id=_BELL_CUSTOM_ID,
        )

    async def callback(self, i: discord.Interaction) -> None:
        async with _POSTS_LOCK:
            data = _post_data(i.client, i.guild_id, i.message.id)
            if data is None:
                await i.response.send_message(embed=_error_embed("Este post já não existe."), ephemeral=True)
                return
            if i.user.id != data["owner_id"]:
                await i.response.send_message(
                    embed=_error_embed("Apenas o dono da publicação pode alterar isso."), ephemeral=True
                )
                return

            data["notify"] = not data.get("notify", True)
            await _persist(i.client, i.guild_id)

        view = MatchPostView(len(data["likes"]), data["notify"])
        await i.response.edit_message(view=view)


class _DelBtn(discord.ui.Button):
    """Apaga o post — apenas o dono da publicação ou administradores."""

    def __init__(self) -> None:
        super().__init__(
            emoji=_DEL_EMOJI,
            style=discord.ButtonStyle.danger,
            custom_id=_DEL_CUSTOM_ID,
        )

    async def callback(self, i: discord.Interaction) -> None:
        data      = _post_data(i.client, i.guild_id, i.message.id)
        is_owner  = data is not None and i.user.id == data["owner_id"]
        is_admin  = isinstance(i.user, discord.Member) and i.user.guild_permissions.administrator

        if not (is_owner or is_admin):
            await i.response.send_message(
                embed=_error_embed("Apenas o dono do post ou administradores podem apagar."), ephemeral=True
            )
            return

        async with _POSTS_LOCK:
            cfg = _cfg(i.client, i.guild_id)
            cfg.get("posts", {}).pop(str(i.message.id), None)
            await _persist(i.client, i.guild_id)

        try:
            await i.message.delete()
        except discord.HTTPException:
            pass
        if not i.response.is_done():
            await i.response.defer()


class MatchPostView(discord.ui.View):
    """View persistente com os botões de interação do card de match (curtir/menu/sino/apagar)."""

    def __init__(self, likes_count: int = 0, notify: bool = True) -> None:
        super().__init__(timeout=None)
        self.add_item(_LikeBtn(likes_count))
        self.add_item(_MenuBtn())
        self.add_item(_BellBtn(notify))
        self.add_item(_DelBtn())


# ─────────────────────────────────────────────────────────────────────────────
# MODAL — Perfil de Match (aberto ao clicar em "Enviar Match")
# ─────────────────────────────────────────────────────────────────────────────
#
# NOTA: modais do Discord aceitam no máximo 5 campos de texto. Para caber
# todos os dados do print (Nome, Sobre Mim, Procura, Idade, Estado, Gênero,
# Link do perfil) dentro desse limite:
#   • "Nome" não é perguntado — é preenchido automaticamente com o nome de
#     exibição do próprio utilizador que clicou no botão.
#   • "Idade" e "Estado" são pedidos juntos num único campo, separados por
#     vírgula (ex.: "17, São Paulo"), e depois divididos em dois campos no
#     embed final, tal como no print.
# ─────────────────────────────────────────────────────────────────────────────

class _MatchModal(discord.ui.Modal, title="Enviar Match"):
    sobre_mim = discord.ui.TextInput(
        label="Sobre Mim",
        style=discord.TextStyle.paragraph,
        required=True, max_length=500,
        placeholder="Fale um pouco sobre você...",
    )
    procura = discord.ui.TextInput(
        label="Procura",
        style=discord.TextStyle.short,
        required=True, max_length=100,
        placeholder="Ex: Namorada e amizades",
    )
    idade_estado = discord.ui.TextInput(
        label="Idade e Estado (separados por vírgula)",
        style=discord.TextStyle.short,
        required=True, max_length=60,
        placeholder="Ex: 17, São Paulo",
    )
    genero = discord.ui.TextInput(
        label="Qual gênero se identifica",
        style=discord.TextStyle.short,
        required=True, max_length=50,
        placeholder="Ex: Homem",
    )
    link_perfil = discord.ui.TextInput(
        label="Link do seu perfil (rede social, etc.)",
        style=discord.TextStyle.short,
        required=True, max_length=300,
        placeholder="https://...",
    )

    async def on_submit(self, i: discord.Interaction) -> None:
        await i.response.defer(ephemeral=True, thinking=True)

        cfg = _cfg(i.client, i.guild_id)
        if not cfg.get("enabled"):
            await i.followup.send(embed=_error_embed("Sistema desativado."), ephemeral=True)
            return

        channel_id = cfg.get("channel_match")
        channel    = i.guild.get_channel(int(channel_id)) if channel_id else None
        if not channel:
            await i.followup.send(
                embed=_error_embed("Canal de Match não configurado. Fale com um administrador."),
                ephemeral=True,
            )
            return

        partes = [p.strip() for p in self.idade_estado.value.split(",", 1)]
        idade  = partes[0] if partes else self.idade_estado.value.strip()
        estado = partes[1] if len(partes) > 1 else "Não informado"

        link = self.link_perfil.value.strip()
        if not link.lower().startswith(("http://", "https://")):
            link = f"https://{link}"

        embed = _build_match_embed(
            i.guild,
            i.user,
            self.sobre_mim.value.strip(),
            self.procura.value.strip(),
            idade,
            estado,
            self.genero.value.strip(),
            link,
        )

        try:
            msg = await channel.send(embed=embed, view=MatchPostView())
        except discord.HTTPException as e:
            await i.followup.send(embed=_error_embed(f"Erro ao publicar o match: {e}"), ephemeral=True)
            return

        _new_post_data(i.client, i.guild_id, msg.id, i.user.id)
        await _persist(i.client, i.guild_id)

        await i.followup.send(
            embed=_success_embed(f"O teu perfil de match foi publicado em {channel.mention}!"),
            ephemeral=True,
        )

    async def on_error(self, i: discord.Interaction, error: Exception) -> None:
        log.exception("Erro no _MatchModal.")
        embed = _error_embed(str(error))
        if i.response.is_done():
            await i.followup.send(embed=embed, ephemeral=True)
        else:
            await i.response.send_message(embed=embed, ephemeral=True)


# ─────────────────────────────────────────────────────────────────────────────
# BOTÃO PERSISTENTE NO CANAL DO CONVITE
# ─────────────────────────────────────────────────────────────────────────────

class _SendMatchBtn(discord.ui.Button):
    def __init__(self, button_name: str = "") -> None:
        label, emoji_dict = _parse_button_display(button_name)
        super().__init__(
            label=label,
            emoji=_partial_emoji(emoji_dict),
            style=discord.ButtonStyle.primary,
            custom_id=_MATCH_BUTTON_CUSTOM_ID,
        )

    async def callback(self, i: discord.Interaction) -> None:
        cfg = _cfg(i.client, i.guild_id)
        if not cfg.get("enabled"):
            await i.response.send_message(embed=_error_embed("Sistema desativado."), ephemeral=True)
            return
        await i.response.send_modal(_MatchModal())


class MatchChannelView(discord.ui.View):
    """View persistente com o botão fixo 'Enviar Match' — publicada no canal do convite."""

    def __init__(self, button_name: str = "") -> None:
        super().__init__(timeout=None)
        self.add_item(_SendMatchBtn(button_name))


# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURAÇÃO — MODAL DO CANAL DE MATCH
# ─────────────────────────────────────────────────────────────────────────────

class _CanalModal(discord.ui.Modal, title="Configurar Canal"):
    canal_match = discord.ui.TextInput(
        label="Canal de Match",
        style=discord.TextStyle.short,
        required=False, max_length=30,
        placeholder="ID ou #canal — onde os perfis de match serão enviados",
    )

    def __init__(self, bot, owner_id: int, module_slug: str, guild: discord.Guild) -> None:
        super().__init__()
        self._bot = bot
        self._oid = owner_id
        self._slug = module_slug
        self._gid = guild.id
        cfg = _cfg(bot, guild.id)
        if cfg.get("channel_match"):
            self.canal_match.default = str(cfg["channel_match"])

    async def on_submit(self, i: discord.Interaction) -> None:
        await i.response.defer()
        g   = i.guild
        cfg = _cfg(self._bot, self._gid)
        cfg["channel_match"] = _resolve_channel(g, self.canal_match.value)
        await _persist(self._bot, self._gid)
        em   = await build_panel(g, self._bot, self._bot.get_guild_config(self._gid))
        view = ConfigView(self._bot, self._oid, self._slug)
        await i.edit_original_response(embed=em, view=view)


# ─────────────────────────────────────────────────────────────────────────────
# PAINEL DE CONFIGURAÇÃO
# ─────────────────────────────────────────────────────────────────────────────

async def build_panel(guild: discord.Guild, bot, full_cfg: dict) -> discord.Embed:
    cfg = {**DEFAULTS, **full_cfg.get(SECTION, {})}

    button_name = cfg.get("embed_cfg", {}).get("button_name") or _MATCH_BUTTON_LABEL

    em = discord.Embed(title=f"Sistema de Match — {guild.name}", color=0xFFFFFF)
    em.add_field(
        name="Informações",
        value=(
            f"**Status:** {_status_fmt(cfg.get('enabled', False))}\n"
            f"**Canal de Match:** {_ch_fmt(guild, cfg.get('channel_match'))}\n"
            f"**Nome do Botão:** {button_name}"
        ),
        inline=False,
    )
    em.add_field(
        name="Observações",
        value=(
            "• **Canal de Match** → para onde os perfis preenchidos pelos utilizadores são enviados.\n"
            "• Use **Embed** para personalizar e publicar o convite com o botão de Enviar Match.\n"
            "• O botão **Enviar Match** é obrigatório e é sempre adicionado ao embed de convite.\n"
            "• Dentro do **Embed**, use **Botão** para personalizar o nome, com suporte a emojis do Discord."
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
    Painel principal de configuração do módulo Match.

    Layout:
    ┌─────────────────────────────────────────────────────────────────┐
    │ ROW 0: Ativar Sistema │ Canal │ Embed                            │
    └─────────────────────────────────────────────────────────────────┘

    A personalização do botão "Enviar Match" (nome + emoji) é feita dentro
    do builder V2, aberto através de "Embed" (botão "Botão" no toolbar).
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
        self.add_item(B("Ativar Sistema", S.primary,   self._toggle,       row=0))
        self.add_item(B("Canal",          S.secondary, self._canal,        row=0))
        self.add_item(B("Embed",          S.success,   self._embed,        row=0))

    def _check(self, i: discord.Interaction) -> bool:
        return i.user.id == self._oid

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

    async def _canal(self, i: discord.Interaction) -> None:
        if not self._check(i):
            return await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)
        await i.response.send_modal(_CanalModal(self._bot, self._oid, self._slug, i.guild))

    async def _embed(self, i: discord.Interaction) -> None:
        """Abre o builder V2 ephemeral para configurar o embed de convite de match."""
        if not self._check(i):
            return await i.response.send_message(embed=_error_embed("Sem permissão."), ephemeral=True)

        if not i.response.is_done():
            try:
                await asyncio.wait_for(i.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        cfg       = _cfg(self._bot, i.guild_id)
        embed_cfg = copy.deepcopy(cfg.get("embed_cfg", {}))
        builder   = MatchBuilderView(self, embed_cfg)
        await _open_builder(i, builder)


# ─────────────────────────────────────────────────────────────────────────────
# COG PRINCIPAL
# ─────────────────────────────────────────────────────────────────────────────

class MatchCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        # Regista a view persistente do botão fixo "Enviar Match", para
        # continuar a funcionar mesmo depois do bot reiniciar (custom_id
        # fixo, sem depender do message_id).
        self.bot.add_view(MatchChannelView())
        # Regista a view persistente dos botões de interação dos cards de
        # match (curtir / menu / sino / apagar) — mesmo motivo acima.
        self.bot.add_view(MatchPostView())


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(MatchCog(bot))