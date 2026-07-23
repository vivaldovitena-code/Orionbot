from __future__ import annotations

# ===========================================================================
# config_maker.py — Sistema de Seja Maker
# ===========================================================================
# Fluxo:
#   1. Canal maker tem um embed com botão "Preencher Formulário" (Components V2)
#   2. Membro clica → Modal com 4 perguntas
#   3. Bot cria um CANAL PRIVADO (dentro de uma categoria configurável) e posta
#      a ficha com botões Aprovar / Recusar
#   4. Staff aprova (dá cargo aprovado + anuncia + tranca o canal) ou recusa
#      (notifica por DM + tranca o canal)
# ===========================================================================

from __future__ import annotations

import asyncio
import copy
import logging
import re
from typing import Any

import aiohttp
import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView, build_section_panel

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Metadados
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "Maker", "description": "Sistema de Seja Maker"}

SECTION     = "Seja maker"
TITLE       = "Sistema de Seja Maker"
DESCRIPTION = "Gerencie o sistema de candidatura de makers do servidor."

DEFAULTS: dict = {
    "enabled":            False,
    "maker_channel_id":   None,   # canal onde fica o embed de entrada
    "category_id":        None,   # categoria onde os canais de ficha (privados) são criados
    "log_channel_id":     None,   # canal onde ficam registradas as aprovações/recusas
    "staff_role_ids":     [],     # cargos que podem aprovar / recusar
    "approved_role_ids":  [],     # cargos entregues ao aprovado
    "embed_cfg":          {},     # configuração do embed V2 de entrada (builder)
}

FORM_BUTTON_CUSTOM_ID = "maker:open_form"
FORM_BUTTON_LABEL      = "Preencher Formulário"

# ---------------------------------------------------------------------------
# Sessão HTTP reutilizável
# ---------------------------------------------------------------------------
# Abrir um aiohttp.ClientSession() novo a cada chamada refaz o handshake TLS
# e a resolução DNS toda vez, o que deixa as interações visivelmente lentas.
# Mantemos uma única sessão viva (com connection pooling/keep-alive) e a
# reutilizamos em todas as requisições HTTP deste módulo.
_http_session: aiohttp.ClientSession | None = None


async def _get_session() -> aiohttp.ClientSession:
    global _http_session
    if _http_session is None or _http_session.closed:
        _http_session = aiohttp.ClientSession()
    return _http_session


async def _close_session() -> None:
    global _http_session
    if _http_session is not None and not _http_session.closed:
        await _http_session.close()
    _http_session = None

# ---------------------------------------------------------------------------
# Helpers de config
# ---------------------------------------------------------------------------

def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    sec  = full.setdefault(SECTION, {})
    for k, v in DEFAULTS.items():
        sec.setdefault(k, copy.deepcopy(v))
    return sec


def _save(bot) -> None:
    bot.save_guild_config()


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


def _slugify_channel_name(name: str) -> str:
    """Normaliza um nome para um formato válido de nome de canal do Discord."""
    name = (name or "membro").lower().strip()
    name = re.sub(r"[^a-z0-9\-_ ]", "", name)
    name = re.sub(r"\s+", "-", name)
    name = re.sub(r"-{2,}", "-", name).strip("-")
    return name[:80] or "membro"


# ---------------------------------------------------------------------------
# Painel principal
# ---------------------------------------------------------------------------

def _fmt_ch(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id:
        return "Nenhum"
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else "`Canal removido`"


def _fmt_category(guild: discord.Guild, cat_id: int | None) -> str:
    if not cat_id:
        return "Nenhuma"
    cat = guild.get_channel(cat_id)
    return f"`{cat.name}`" if isinstance(cat, discord.CategoryChannel) else "`Categoria removida`"


def _fmt_roles(guild: discord.Guild, ids: list[int]) -> str:
    if not ids:
        return "Nenhum"
    parts = []
    for rid in ids:
        r = guild.get_role(rid)
        parts.append(r.mention if r else f"`{rid}`")
    return ", ".join(parts)


async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg     = _cfg(bot, guild.id)
    enabled = cfg["enabled"]

    embed = discord.Embed(title=TITLE, description=DESCRIPTION, color=0xFFFFFF)
    embed.add_field(
        name="Informações",
        value=(
            f"Status: {'🟢 (Ativado)' if enabled else '🔴 (Desativado)'}\n"
            f"Canal Maker: {_fmt_ch(guild, cfg['maker_channel_id'])}\n"
            f"Categoria de Fichas: {_fmt_category(guild, cfg['category_id'])}\n"
            f"Canal de Logs: {_fmt_ch(guild, cfg['log_channel_id'])}\n"
            f"Cargos Responsáveis: {_fmt_roles(guild, cfg['staff_role_ids'])}\n"
            f"Cargos Aprovados: {_fmt_roles(guild, cfg['approved_role_ids'])}"
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name} ©", icon_url=guild.icon.url if guild.icon else None)
    return embed


# ===========================================================================
# Builder V2 — embed de entrada do canal maker
# ===========================================================================

_BLOCK_TYPE_LABELS = {"section": "Texto/Seção", "separator": "Separador", "gallery": "Galeria"}
_EMPTY_PREVIEW_DESC = "*Nenhum bloco adicionado ainda.*"


def _build_v2_components(embed_cfg: dict) -> list[dict]:
    """Converte a configuração salva em blocos Components V2."""
    blocks  = embed_cfg.get("blocks", [])
    result  = []

    for block in blocks:
        btype = block.get("type")

        if btype == "section":
            text      = block.get("text", "")
            image_url = block.get("image_url", "").strip()
            btn_label = block.get("button_label", "").strip()
            btn_url   = block.get("button_url", "").strip()

            comp: dict = {"type": 9, "components": [{"type": 10, "content": text}]}

            form_button_obj = {
                "type": 2, "style": 1,
                "label": FORM_BUTTON_LABEL,
                "custom_id": FORM_BUTTON_CUSTOM_ID,
            }

            # O Discord EXIGE que todo componente Section (type 9) tenha um
            # "accessory" (thumbnail OU botão) — nunca pode ficar vazio.
            row_buttons: list[dict] = []
            if btn_label and btn_url:
                row_buttons.append({"type": 2, "style": 5, "label": btn_label, "url": btn_url})

            if image_url:
                # Imagem ocupa o accessory; o botão de formulário (obrigatório)
                # vai numa Action Row logo abaixo da seção.
                comp["accessory"] = {"type": 11, "media": {"url": image_url}}
                row_buttons.append(form_button_obj)
            else:
                # Sem imagem: o próprio botão "Preencher Formulário" vira o
                # accessory da seção (satisfaz a exigência do Discord).
                comp["accessory"] = form_button_obj

            result.append(comp)
            if row_buttons:
                result.append({"type": 1, "components": row_buttons})

        elif btype == "separator":
            result.append({
                "type":    14,
                "divider": block.get("has_line", False),
                "spacing": block.get("spacing", 1),
            })

        elif btype == "gallery":
            imgs     = block.get("images", [])
            position = block.get("position", "header")
            items    = [{"type": 11, "media": {"url": u}} for u in imgs[:10]]
            if items:
                gallery = {"type": 12, "items": items}
                if position == "header":
                    result.insert(0, gallery)
                else:
                    result.append(gallery)

    return result


def _has_form_button(components: list[dict]) -> bool:
    for comp in components:
        if comp.get("type") == 1:
            for sub in comp.get("components", []):
                if sub.get("custom_id") == FORM_BUTTON_CUSTOM_ID:
                    return True
        if comp.get("type") == 9:
            accessory = comp.get("accessory") or {}
            if accessory.get("custom_id") == FORM_BUTTON_CUSTOM_ID:
                return True
    return False


async def _http_post_followup(interaction: discord.Interaction, payload: dict) -> dict | None:
    url = f"https://discord.com/api/v10/webhooks/{interaction.application_id}/{interaction.token}"
    try:
        session = await _get_session()
        async with session.post(url, json=payload) as r:
            return await r.json() if r.content_type == "application/json" else None
    except Exception as exc:
        log.error("_http_post_followup: %s", exc)
        return None


async def _http_patch_message(
    application_id: int,
    token: str,
    message_id: int,
    payload: dict,
) -> None:
    """Edita uma mensagem de followup (inclusive ephemeral) usando o token da
    interação que a CRIOU originalmente.

    IMPORTANTE: uma mensagem ephemeral/followup só pode ser editada com o
    token da interação sob a qual ela foi criada. Um token de interação
    permanece válido por ~15 minutos, mesmo que outras interações (cliques em
    select/botão, submits de modal) já tenham acontecido nesse meio tempo.
    Usar o token da interação MAIS RECENTE para editar uma mensagem criada
    por uma interação ANTERIOR falha silenciosamente — esse era o motivo do
    preview do embed não atualizar.
    """
    url = f"https://discord.com/api/v10/webhooks/{application_id}/{token}/messages/{message_id}"
    try:
        session = await _get_session()
        async with session.patch(url, json=payload) as r:
            if r.status >= 400:
                body = await r.text()
                log.error("_http_patch_message falhou (%s): %s", r.status, body)
    except Exception as exc:
        log.error("_http_patch_message: %s", exc)


def _builder_payload(embed_cfg: dict, builder_view: discord.ui.View) -> dict:
    inner = _build_v2_components(embed_cfg)
    color = embed_cfg.get("color")

    if inner:
        container: dict = {"type": 17, "components": inner}
    else:
        # Mesmo sem nenhum bloco adicionado, o botão obrigatório "Preencher
        # Formulário" já aparece no preview.
        container = {
            "type": 17,
            "components": [
                {"type": 10, "content": "## Preview do Embed de Entrada (V2)"},
                {"type": 14, "divider": False, "spacing": 1},
                {"type": 10, "content": _EMPTY_PREVIEW_DESC},
                {
                    "type": 1,
                    "components": [{
                        "type": 2, "style": 1,
                        "label": FORM_BUTTON_LABEL,
                        "custom_id": FORM_BUTTON_CUSTOM_ID,
                    }],
                },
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


async def _open_builder(interaction: discord.Interaction, builder: "EmbedBuilderView") -> None:
    payload = _builder_payload(builder.embed_cfg, builder)
    data    = await _http_post_followup(interaction, payload)
    if data and data.get("id"):
        try:
            mid             = int(data["id"])
            builder.msg_id  = mid
            # Guarda o token desta interação ORIGINAL — todas as edições
            # futuras do preview (vindas de outras interações) vão reutilizar
            # este mesmo token.
            builder.token   = interaction.token
            interaction.client._connection.store_view(builder, mid)
        except (KeyError, ValueError):
            pass


async def _patch_builder(interaction: discord.Interaction, builder: "EmbedBuilderView") -> None:
    builder.rebuild()
    payload = _builder_payload(builder.embed_cfg, builder)
    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass
    if builder.msg_id and builder.token:
        # Usa SEMPRE o token da interação ORIGINAL que criou a mensagem do
        # builder (guardado em builder.token), nunca o token da interação
        # atual — é isso que garante que o preview realmente se atualiza.
        await _http_patch_message(interaction.application_id, builder.token, builder.msg_id, payload)
        try:
            interaction.client._connection.store_view(builder, builder.msg_id)
        except Exception:
            pass
    else:
        log.warning("EmbedBuilderView sem msg_id/token — não foi possível atualizar o preview.")


# --- Modais do builder ---

class SectionModal(discord.ui.Modal, title="Adicionar Texto / Seção"):
    image_url    = discord.ui.TextInput(label="URL da imagem (opcional)", required=False, max_length=512,
                                        placeholder="https://exemplo.com/banner.png")
    text         = discord.ui.TextInput(label="Texto (markdown Discord)", style=discord.TextStyle.paragraph,
                                        required=True, max_length=2000,
                                        placeholder="Bem-vindo ao sistema de makers!")
    button_label = discord.ui.TextInput(label="Texto do botão extra (opcional)", required=False, max_length=80,
                                        placeholder="Ex: Ver Regras")
    button_url   = discord.ui.TextInput(label="URL do botão extra (opcional)", required=False, max_length=512,
                                        placeholder="https://exemplo.com")

    def __init__(self, builder: "EmbedBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder    = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.embed_cfg["blocks"][edit_index]
            self.image_url.default    = b.get("image_url", "")
            self.text.default         = b.get("text", "")
            self.button_label.default = b.get("button_label", "")
            self.button_url.default   = b.get("button_url", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        # O botão "Preencher Formulário" é sempre incluído automaticamente
        # (obrigatório) — ver _build_v2_components.
        block = {
            "type":         "section",
            "image_url":    self.image_url.value.strip(),
            "text":         self.text.value,
            "button_label": self.button_label.value.strip(),
            "button_url":   self.button_url.value.strip(),
        }
        blocks = self.builder.embed_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_builder(interaction, self.builder)


class GalleryModal(discord.ui.Modal, title="Galeria de Imagens"):
    links  = discord.ui.TextInput(label="Links (um por linha)", style=discord.TextStyle.paragraph,
                                   required=True, max_length=4000,
                                   placeholder="https://exemplo.com/img1.png\nhttps://exemplo.com/img2.png")
    posicao = discord.ui.TextInput(label="Posição [topo / rodape]", required=True, max_length=10,
                                   placeholder="topo  ou  rodape", default="topo")

    def __init__(self, builder: "EmbedBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder    = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.embed_cfg["blocks"][edit_index]
            imgs  = block.get("images", [])
            if imgs:
                self.links.default = "\n".join(imgs[:10])
            self.posicao.default = "topo" if block.get("position", "header") == "header" else "rodape"

    @staticmethod
    def _parse_pos(raw: str) -> str:
        v = raw.strip().lower()
        return "footer" if v in ("rodape", "footer", "r", "f", "2", "baixo") else "header"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        urls = [u.strip() for u in (self.links.value or "").splitlines() if u.strip()][:10]
        if not urls:
            await interaction.followup.send("Nenhum link válido fornecido.", ephemeral=True)
            return
        block  = {"type": "gallery", "images": urls, "position": self._parse_pos(self.posicao.value)}
        blocks = self.builder.embed_cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_builder(interaction, self.builder)


class ColorModal(discord.ui.Modal, title="Definir Cor da Borda"):
    hex_color = discord.ui.TextInput(label="Cor em hexadecimal (sem #)", placeholder="Ex: 2ECC71",
                                     max_length=7, required=True)

    def __init__(self, builder: "EmbedBuilderView"):
        super().__init__()
        self.builder           = builder
        self.hex_color.default = hex(builder.embed_cfg.get("color", 0x2ECC71))[2:].upper()

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            self.builder.embed_cfg["color"] = int(raw, 16)
        except ValueError:
            await interaction.followup.send("Cor inválida. Use hexadecimal sem #, ex: `2ECC71`.", ephemeral=True)
            return
        await _patch_builder(interaction, self.builder)


# --- Separator view ---

class SepTipoSelect(discord.ui.Select):
    def __init__(self, sv: "SepView"):
        self._sv = sv
        opts = [
            discord.SelectOption(label="Com linha",  value="com_linha",  default=sv._has_line is True),
            discord.SelectOption(label="Sem linha",  value="sem_linha",  default=sv._has_line is False),
        ]
        super().__init__(placeholder="Tipo do separador", options=opts, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._has_line = (self.values[0] == "com_linha")
        await self._sv._refresh(interaction)


class SepEspacoSelect(discord.ui.Select):
    def __init__(self, sv: "SepView"):
        self._sv = sv
        opts = [
            discord.SelectOption(label="Pequeno", value="1", default=sv._spacing == 1),
            discord.SelectOption(label="Grande",  value="2", default=sv._spacing == 2),
        ]
        super().__init__(placeholder="Espaçamento", options=opts, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._spacing = int(self.values[0])
        await self._sv._refresh(interaction)


class SepConfirm(discord.ui.Button):
    def __init__(self, sv: "SepView"):
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self._sv = sv

    async def callback(self, interaction: discord.Interaction) -> None:
        if self._sv._has_line is None:
            await interaction.response.send_message("Escolhe o Tipo antes de confirmar.", ephemeral=True)
            return
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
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
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except Exception:
            pass
        await _patch_builder(interaction, self._sv.builder)


class SepCancel(discord.ui.Button):
    def __init__(self, sv: "SepView"):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=2)
        self._sv = sv

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except Exception:
            pass


class SepView(discord.ui.View):
    def __init__(self, builder: "EmbedBuilderView", *, edit_index: int | None = None):
        super().__init__(timeout=120)
        self.builder    = builder
        self.edit_index = edit_index
        self._sep_id: int | None = None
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
        self.add_item(SepTipoSelect(self))
        self.add_item(SepEspacoSelect(self))
        self.add_item(SepConfirm(self))
        self.add_item(SepCancel(self))

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._build()
        try:
            await asyncio.wait_for(
                interaction.edit_original_response(
                    content="### Configurar Separador\nEscolha o tipo e o espaçamento.",
                    view=self,
                ),
                timeout=5.0,
            )
            if self._sep_id:
                interaction.client._connection.store_view(self, self._sep_id)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


async def _open_sep_view(
    interaction: discord.Interaction,
    builder: "EmbedBuilderView",
    edit_index: int | None = None,
) -> None:
    sv = SepView(builder, edit_index=edit_index)
    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass
    try:
        msg = await asyncio.wait_for(
            interaction.followup.send(
                content="### Configurar Separador\nEscolha o tipo e o espaçamento.",
                view=sv, ephemeral=True, wait=True,
            ),
            timeout=6.0,
        )
        sv._sep_id = msg.id
        interaction.client._connection.store_view(sv, msg.id)
    except Exception as exc:
        log.error("_open_sep_view: %s", exc)


# --- Selects do builder ---

class AddItemSelect(discord.ui.Select):
    def __init__(self, builder: "EmbedBuilderView"):
        opts = [
            discord.SelectOption(label="Texto / Seção",  value="section",   description="Texto + botão 'Preencher Formulário' (obrigatório)"),
            discord.SelectOption(label="Galeria",        value="gallery",   description="Imagens no topo ou rodapé"),
            discord.SelectOption(label="Separador",      value="separator", description="Linha ou espaço entre blocos"),
            discord.SelectOption(label="Resetar Tudo",   value="reset",     description="Remove todos os blocos"),
        ]
        super().__init__(placeholder="Adicionar Item", options=opts, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        btype = self.values[0]
        if btype == "reset":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            self.builder.embed_cfg["blocks"] = []
            await _patch_builder(interaction, self.builder)
        elif btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.send_modal(SectionModal(self.builder)), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        elif btype == "separator":
            await _open_sep_view(interaction, self.builder)
        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.send_modal(GalleryModal(self.builder)), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class EditItemSelect(discord.ui.Select):
    def __init__(self, builder: "EmbedBuilderView"):
        blocks  = builder.embed_cfg.get("blocks", [])
        options = []
        for i, b in enumerate(blocks):
            btype   = b.get("type", "")
            label   = _BLOCK_TYPE_LABELS.get(btype, btype)
            preview = ""
            if btype == "section":
                preview = (b.get("text", "") or "-")[:34] + " 📋"
            elif btype == "gallery":
                n       = len(b.get("images", []))
                pos     = "topo" if b.get("position", "header") == "header" else "rodapé"
                preview = f"{n} imagem(ns) — {pos}"
            elif btype == "separator":
                preview = "com linha" if b.get("has_line") else "sem linha"
            options.append(discord.SelectOption(
                label=f"[{i+1}] {label}",
                value=str(i),
                description=(preview[:50] if preview else "Clique para editar"),
            ))
        disabled = not options
        if disabled:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]
        super().__init__(placeholder="Editar Item", options=options, disabled=disabled, row=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        if self.values[0] == "_none":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            return
        idx   = int(self.values[0])
        block = self.builder.embed_cfg["blocks"][idx]
        btype = block.get("type")
        if btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(SectionModal(self.builder, edit_index=idx)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        elif btype == "separator":
            await _open_sep_view(interaction, self.builder, edit_index=idx)
        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(GalleryModal(self.builder, edit_index=idx)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        else:
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


# --- Botões cor / salvar / enviar ---

class ColorButton(discord.ui.Button):
    def __init__(self, builder: "EmbedBuilderView"):
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.send_modal(ColorModal(self.builder)), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass


class SaveButton(discord.ui.Button):
    def __init__(self, builder: "EmbedBuilderView"):
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        if not self.builder.embed_cfg.get("blocks"):
            await interaction.followup.send("Adicione pelo menos um bloco antes de salvar.", ephemeral=True)
            return
        cfg = _cfg(interaction.client, interaction.guild_id)
        cfg["embed_cfg"] = copy.deepcopy(self.builder.embed_cfg)
        _save(interaction.client)
        confirm = {
            "components": [{"type": 10, "content": "**Embed salvo com sucesso!** Pode fechar esta janela."}],
            "flags": 1 << 15, "embeds": [], "attachments": [], "content": "",
        }
        if self.builder.msg_id and self.builder.token:
            await _http_patch_message(interaction.application_id, self.builder.token, self.builder.msg_id, confirm)
        else:
            await interaction.followup.send("Salvo com sucesso!", ephemeral=True)


class SendButton(discord.ui.Button):
    def __init__(self, builder: "EmbedBuilderView"):
        super().__init__(label="Enviar no Canal", style=discord.ButtonStyle.primary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        cfg    = _cfg(interaction.client, interaction.guild_id)
        ch_id  = cfg.get("maker_channel_id")
        if not ch_id:
            await interaction.followup.send("Defina o Canal Maker antes de enviar.", ephemeral=True)
            return

        guild  = interaction.guild
        ch     = guild.get_channel(ch_id)
        if not isinstance(ch, discord.TextChannel):
            await interaction.followup.send("Canal Maker inválido.", ephemeral=True)
            return

        # Salva embed_cfg primeiro
        cfg["embed_cfg"] = copy.deepcopy(self.builder.embed_cfg)
        _save(interaction.client)

        await _post_entry_embed(guild, ch, self.builder.embed_cfg)
        await interaction.followup.send(f"Embed enviado em {ch.mention}.", ephemeral=True)


# --- EmbedBuilderView ---

class EmbedBuilderView(discord.ui.View):
    def __init__(self, owner_id: int, embed_cfg: dict):
        super().__init__(timeout=600)
        self.owner_id  = owner_id
        self.embed_cfg = embed_cfg
        self.msg_id: int | None = None
        self.token: str | None = None  # token da interação que criou a mensagem do builder
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(AddItemSelect(self))
        self.add_item(EditItemSelect(self))
        self.add_item(ColorButton(self))
        self.add_item(SaveButton(self))
        self.add_item(SendButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()


# ===========================================================================
# Embed de entrada no canal maker — inclui botão "Preencher Formulário"
# ===========================================================================

async def _post_entry_embed(
    guild: discord.Guild,
    channel: discord.TextChannel,
    embed_cfg: dict,
) -> None:
    """Envia (ou atualiza) o embed de entrada V2 com botão de formulário.

    O botão "Preencher Formulário" é obrigatório e já vem embutido em todo
    bloco de Texto/Seção (ver _build_v2_components). Esta checagem final é
    apenas uma rede de segurança para o caso de o embed não ter nenhum
    bloco de seção — o canal maker nunca fica sem forma de se candidatar.
    """
    inner  = _build_v2_components(embed_cfg)
    color  = embed_cfg.get("color", 0x2ECC71)

    if not inner:
        inner = [{"type": 10, "content": "## Seja um Maker!\nClique no botão abaixo para se candidatar."}]

    if not _has_form_button(inner):
        inner.append({
            "type": 1,
            "components": [{
                "type": 2, "style": 1,
                "label": FORM_BUTTON_LABEL,
                "custom_id": FORM_BUTTON_CUSTOM_ID,
            }],
        })

    container: dict = {
        "type":        17,
        "components":  inner,
        "accent_color": color,
    }

    # Limpa mensagens antigas do bot no canal antes de enviar
    try:
        async for msg in channel.history(limit=20):
            if msg.author == guild.me:
                await msg.delete()
                break
    except discord.HTTPException:
        pass

    payload = {
        "components":  [container],
        "flags":       1 << 15,
        "embeds":      [],
        "attachments": [],
        "content":     "",
    }

    # Envia via webhook HTTP para suportar Components V2
    url   = f"https://discord.com/api/v10/channels/{channel.id}/messages"
    headers = {
        "Authorization": f"Bot {channel._state.http.token}",
        "Content-Type":  "application/json",
    }
    try:
        session = await _get_session()
        async with session.post(url, json=payload, headers=headers) as r:
            if r.status >= 400:
                body = await r.text()
                log.error("_post_entry_embed falhou (%s): %s", r.status, body)
    except Exception as exc:
        log.error("_post_entry_embed: %s", exc)


# ===========================================================================
# Modal de candidatura
# ===========================================================================

class MakerFormModal(discord.ui.Modal, title="Formulário de Candidatura — Maker"):
    nome  = discord.ui.TextInput(label="Qual seu nome?",  max_length=80,  required=True)
    idade = discord.ui.TextInput(label="Qual sua Idade?", max_length=10,  required=True)
    maker = discord.ui.TextInput(
        label="Já foi maker de outros servidores?",
        style=discord.TextStyle.short, max_length=200, required=True,
        placeholder="Sim / Não (pode detalhar)",
    )
    postar = discord.ui.TextInput(
        label="Pretende postar ou só atender pedidos?",
        style=discord.TextStyle.short, max_length=200, required=True,
        placeholder="Postar / Atender pedidos / Ambos",
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=False)

        bot   = interaction.client
        guild = interaction.guild
        cfg   = _cfg(bot, guild.id)

        category_id = cfg.get("category_id")
        category    = guild.get_channel(category_id) if category_id else None
        if not isinstance(category, discord.CategoryChannel):
            await interaction.followup.send(
                "O sistema de Maker ainda não está configurado corretamente "
                "(categoria de fichas ausente). Contacte a staff.",
                ephemeral=True,
            )
            return

        member = interaction.user

        # Evita candidaturas duplicadas: procura um canal já aberto para este membro
        existing = discord.utils.get(category.channels, topic=str(member.id))
        if isinstance(existing, discord.TextChannel):
            await interaction.followup.send(
                f"Você já possui uma candidatura em análise em {existing.mention}.",
                ephemeral=True,
            )
            return

        staff_role_ids = cfg.get("staff_role_ids", [])
        staff_roles    = [r for rid in staff_role_ids if (r := guild.get_role(rid))]

        overwrites: dict[Any, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
            ),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True,
            ),
        }
        for role in staff_roles:
            overwrites[role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
            )

        channel_name = f"ficha-{_slugify_channel_name(member.display_name)}"

        try:
            ficha_channel = await guild.create_text_channel(
                name=channel_name,
                category=category,
                overwrites=overwrites,
                topic=str(member.id),
                reason=f"Candidatura de Maker de {member} ({member.id})",
            )
        except discord.HTTPException as exc:
            log.error("Erro ao criar canal de ficha: %s", exc)
            await interaction.followup.send(
                "Não foi possível criar seu canal de candidatura. Contacte a staff.",
                ephemeral=True,
            )
            return

        # Embed da ficha — igual ao print anexado
        embed = discord.Embed(
            title=f"{guild.name} — Ficha",
            color=0xFFFFFF,
        )
        if guild.icon:
            embed.set_author(name=guild.name, icon_url=guild.icon.url)
            embed.set_thumbnail(url=guild.icon.url)

        embed.add_field(
            name="Membro:",
            value=f"{member.mention} (`{member.id}`)",
            inline=False,
        )
        embed.add_field(
            name="Informações",
            value=(
                f"Qual seu nome? `{self.nome.value}`\n"
                f"Qual sua Idade? `{self.idade.value}`\n"
                f"Já foi maker de outros servidores? `{self.maker.value}`\n"
                f"Pretende postar ou apenas atender pedidos? `{self.postar.value}`"
            ),
            inline=False,
        )

        view = _FichaView(
            bot=bot,
            member_id=member.id,
            guild_id=guild.id,
            nome=self.nome.value,
            channel_id=ficha_channel.id,
        )

        mention_staff = " ".join(r.mention for r in staff_roles) if staff_roles else None
        await ficha_channel.send(
            content=mention_staff,
            embed=embed,
            view=view,
            allowed_mentions=discord.AllowedMentions(roles=True),
        )

        await interaction.followup.send(
            f"Sua candidatura foi enviada! Acompanhe em {ficha_channel.mention}.",
            ephemeral=True,
        )


# ===========================================================================
# View de aprovação / recusa (enviada no canal privado da ficha)
# ===========================================================================

class _FichaView(discord.ui.View):
    def __init__(
        self,
        bot,
        member_id: int,
        guild_id: int,
        nome: str,
        channel_id: int | None = None,
    ) -> None:
        super().__init__(timeout=None)   # persistente até ser respondida
        self._bot        = bot
        self._member_id  = member_id
        self._guild_id   = guild_id
        self._nome       = nome
        self._channel_id = channel_id

    def _is_staff(self, interaction: discord.Interaction) -> bool:
        cfg          = _cfg(self._bot, self._guild_id)
        staff_ids    = set(cfg.get("staff_role_ids", []))
        member_roles = {r.id for r in interaction.user.roles}
        return bool(staff_ids & member_roles) or interaction.user.guild_permissions.administrator

    async def _finalize_channel(
        self,
        guild: discord.Guild,
        interaction: discord.Interaction,
        prefix: str,
    ) -> None:
        """Tranca (remove permissão de enviar mensagem do candidato) e renomeia
        o canal privado da ficha, mantendo-o como histórico."""
        channel = guild.get_channel(self._channel_id) if self._channel_id else interaction.channel
        if not isinstance(channel, discord.TextChannel):
            return
        try:
            await channel.set_permissions(discord.Object(id=self._member_id), send_messages=False)
        except discord.HTTPException:
            pass
        try:
            base = channel.name.split("-", 1)[-1] if "-" in channel.name else channel.name
            await channel.edit(name=f"{prefix}-{base}"[:100])
        except discord.HTTPException:
            pass

    async def _log_decision(
        self,
        guild: discord.Guild,
        interaction: discord.Interaction,
        *,
        approved: bool,
        member: discord.Member | None,
    ) -> None:
        cfg       = _cfg(self._bot, self._guild_id)
        log_ch_id = cfg.get("log_channel_id")
        log_ch    = guild.get_channel(log_ch_id) if log_ch_id else None
        if not isinstance(log_ch, discord.TextChannel):
            return

        alvo = member.mention if member else f"`{self._member_id}`"
        log_embed = discord.Embed(
            description=(
                f"{alvo} foi **{'aprovado' if approved else 'recusado'}** como Maker "
                f"por {interaction.user.mention}."
            ),
            color=discord.Color.green() if approved else discord.Color.red(),
        )
        log_embed.set_footer(text=discord.utils.utcnow().strftime("%d/%m/%Y %H:%M"))
        try:
            await log_ch.send(embed=log_embed)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Aprovar", style=discord.ButtonStyle.success, custom_id="maker:aprovar")
    async def aprovar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message("Você não tem permissão para isto.", ephemeral=True)
            return

        await interaction.response.defer()

        guild  = interaction.guild
        cfg    = _cfg(self._bot, self._guild_id)
        member = guild.get_member(self._member_id)

        if not member:
            await interaction.followup.send("Membro não encontrado no servidor.", ephemeral=True)
            return

        # Entrega cargos aprovados
        approved_ids = cfg.get("approved_role_ids", [])
        roles        = [r for rid in approved_ids if (r := guild.get_role(rid))]
        if roles:
            try:
                await member.add_roles(*roles, reason=f"Maker aprovado por {interaction.user}")
            except discord.HTTPException as exc:
                log.warning("Erro ao dar cargos ao maker %s: %s", member, exc)

        # Notifica por DM
        try:
            dm_embed = discord.Embed(
                description=f"Parabéns! Sua candidatura de **Maker** em **{guild.name}** foi **aprovada**.",
                color=0x57F287,
            )
            await member.send(embed=dm_embed)
        except discord.HTTPException:
            pass

        # Edita a ficha para indicar aprovação
        original_embed = interaction.message.embeds[0] if interaction.message.embeds else None
        if original_embed:
            original_embed = original_embed.copy()
            original_embed.color = discord.Color.green()
            original_embed.set_footer(
                text=f"Aprovado por {interaction.user} • {discord.utils.utcnow().strftime('%d/%m/%Y %H:%M')}"
            )
            await interaction.message.edit(embed=original_embed, view=None)
        else:
            await interaction.message.edit(view=None)

        await self._finalize_channel(guild, interaction, prefix="aprovado")
        await self._log_decision(guild, interaction, approved=True, member=member)
        await interaction.followup.send(f"{member.mention} foi aprovado como Maker.", ephemeral=True)

    @discord.ui.button(label="Recusar", style=discord.ButtonStyle.danger, custom_id="maker:recusar")
    async def recusar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message("Você não tem permissão para isto.", ephemeral=True)
            return

        await interaction.response.defer()

        guild  = interaction.guild
        member = guild.get_member(self._member_id)

        # Notifica por DM
        if member:
            try:
                dm_embed = discord.Embed(
                    description=f"Infelizmente sua candidatura de **Maker** em **{guild.name}** foi **recusada**.",
                    color=0xED4245,
                )
                await member.send(embed=dm_embed)
            except discord.HTTPException:
                pass

        # Edita a ficha para indicar recusa
        original_embed = interaction.message.embeds[0] if interaction.message.embeds else None
        if original_embed:
            original_embed = original_embed.copy()
            original_embed.color = discord.Color.red()
            original_embed.set_footer(
                text=f"Recusado por {interaction.user} • {discord.utils.utcnow().strftime('%d/%m/%Y %H:%M')}"
            )
            await interaction.message.edit(embed=original_embed, view=None)
        else:
            await interaction.message.edit(view=None)

        await self._finalize_channel(guild, interaction, prefix="recusado")
        await self._log_decision(guild, interaction, approved=False, member=member)

        name = member.display_name if member else f"ID {self._member_id}"
        await interaction.followup.send(f"{name} foi recusado.", ephemeral=True)


# ===========================================================================
# ConfigView — painel de configuração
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
        self._build_buttons()

    def _build_buttons(self) -> None:
        guild_id = getattr(self.bot, "_last_guild_id", None)
        cfg: dict = {}
        if guild_id:
            cfg = _cfg(self.bot, guild_id)

        # Row 1 — toggle + canais + cargos responsáveis
        self.add_item(_BtnToggle(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnDefinirCanais(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnAdicionarCargos(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnRemoverCargos(self.bot, self.owner_id, self.module_slug, cfg))

        # Row 2 — cargo aprovado + embed + resetar
        self.add_item(_BtnDefinirCargoAprovado(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnRemoverCargoAprovado(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnConfigurarEmbed(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnResetar(self.bot, self.owner_id, self.module_slug))


# ===========================================================================
# Botões da ConfigView
# ===========================================================================

class _BtnToggle(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        enabled = cfg.get("enabled", False)
        super().__init__(
            label="Desativar" if enabled else "Ativar",
            style=discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success,
            row=1,
        )
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(self._bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(self._bot)
        embed = await build_panel(interaction.guild, self._bot, {})
        await interaction.edit_original_response(embed=embed, view=ConfigView(self._bot, self._owner_id, self._module_slug))


class _BtnDefinirCanais(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Definir Canais", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.send_modal(_CanaisModal(self._bot, self._owner_id, self._module_slug, self._cfg))


class _BtnAdicionarCargos(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Adicionar Cargos", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=False)
        await _wait_for_role(interaction, self._bot, self._owner_id, self._module_slug, "staff_role_ids", add=True)


class _BtnRemoverCargos(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Remover Cargos", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=False)
        await _wait_for_role(interaction, self._bot, self._owner_id, self._module_slug, "staff_role_ids", add=False)


class _BtnDefinirCargoAprovado(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Definir Cargo Aprovado", style=discord.ButtonStyle.secondary, row=2)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=False)
        await _wait_for_role(interaction, self._bot, self._owner_id, self._module_slug, "approved_role_ids", add=True)


class _BtnRemoverCargoAprovado(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Remover Cargo Aprovado", style=discord.ButtonStyle.secondary, row=2)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=False)
        await _wait_for_role(interaction, self._bot, self._owner_id, self._module_slug, "approved_role_ids", add=False)


class _BtnConfigurarEmbed(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Configurar Embed", style=discord.ButtonStyle.primary, row=2)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True, thinking=False), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        cfg        = _cfg(self._bot, interaction.guild_id)
        embed_cfg  = copy.deepcopy(cfg.get("embed_cfg", {}))
        builder    = EmbedBuilderView(self._owner_id, embed_cfg)
        await _open_builder(interaction, builder)


class _BtnResetar(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=2)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.defer()
        full = self._bot.get_guild_config(interaction.guild_id)
        full[SECTION] = copy.deepcopy(DEFAULTS)
        _save(self._bot)
        embed = await build_panel(interaction.guild, self._bot, {})
        await interaction.edit_original_response(embed=embed, view=ConfigView(self._bot, self._owner_id, self._module_slug))


# ===========================================================================
# Modal de canais
# ===========================================================================

class _CanaisModal(discord.ui.Modal, title="Definir Canais do Sistema Maker"):
    maker_ch     = discord.ui.TextInput(label="ID do Canal Maker", required=False, max_length=25,
                                        placeholder="Canal onde fica o embed de entrada")
    categoria_id = discord.ui.TextInput(label="ID da Categoria de Fichas", required=False, max_length=25,
                                        placeholder="Categoria onde os canais privados são criados")
    log_ch       = discord.ui.TextInput(label="ID do Canal de Logs", required=False, max_length=25,
                                        placeholder="Canal onde ficam os registros de aprovação/recusa")

    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__()
        self._bot         = bot
        self._owner_id    = owner_id
        self._module_slug = module_slug
        if cfg.get("maker_channel_id"):
            self.maker_ch.default = str(cfg["maker_channel_id"])
        if cfg.get("category_id"):
            self.categoria_id.default = str(cfg["category_id"])
        if cfg.get("log_channel_id"):
            self.log_ch.default = str(cfg["log_channel_id"])

    @staticmethod
    def _parse_channel(guild: discord.Guild, raw: str, expected_type) -> int | None:
        raw = raw.strip().lstrip("<#").rstrip(">")
        if not raw:
            return None
        try:
            ch = guild.get_channel(int(raw))
        except ValueError:
            return None
        return ch.id if isinstance(ch, expected_type) else None

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        guild = interaction.guild
        cfg   = _cfg(self._bot, guild.id)

        cfg["maker_channel_id"] = self._parse_channel(guild, self.maker_ch.value, discord.TextChannel)
        cfg["category_id"]      = self._parse_channel(guild, self.categoria_id.value, discord.CategoryChannel)
        cfg["log_channel_id"]   = self._parse_channel(guild, self.log_ch.value, discord.TextChannel)

        _save(self._bot)
        embed = await build_panel(guild, self._bot, {})
        await interaction.edit_original_response(
            embed=embed,
            view=ConfigView(self._bot, self._owner_id, self._module_slug),
        )


# ===========================================================================
# Helper wait_for para cargos
# ===========================================================================

async def _wait_for_role(
    interaction: discord.Interaction,
    bot,
    owner_id: int,
    module_slug: str,
    cfg_key: str,
    *,
    add: bool,
) -> None:
    guild   = interaction.guild
    channel = interaction.channel
    action  = "adicionar" if add else "remover"

    prompt = discord.Embed(
        description=(
            f"Mencione o cargo que deseja **{action}** ou `cancelar` para sair."
        ),
        color=0xFFFFFF,
    )
    prompt_msg = await channel.send(embed=prompt)

    def check(m: discord.Message) -> bool:
        return m.author.id == owner_id and m.channel.id == channel.id

    try:
        msg: discord.Message = await bot.wait_for("message", check=check, timeout=60.0)
    except asyncio.TimeoutError:
        await prompt_msg.delete()
        return

    await prompt_msg.delete()
    try:
        await msg.delete()
    except discord.HTTPException:
        pass

    if msg.content.strip().lower() == "cancelar":
        return

    mentioned = [r.id for r in msg.role_mentions]
    if not mentioned:
        err = discord.Embed(description="Nenhum cargo mencionado.", color=0xFFFFFF)
        await channel.send(embed=err, delete_after=5)
        return

    cfg      = _cfg(bot, guild.id)
    role_ids = list(cfg.get(cfg_key, []))

    for rid in mentioned:
        if add and rid not in role_ids:
            role_ids.append(rid)
        elif not add and rid in role_ids:
            role_ids.remove(rid)

    cfg[cfg_key] = role_ids
    _save(bot)

    embed = await build_panel(guild, bot, {})
    await interaction.edit_original_response(
        embed=embed,
        view=ConfigView(bot, owner_id, module_slug),
    )


# ===========================================================================
# Cog — intercepta o botão "maker:open_form" do embed de entrada
# ===========================================================================

class MakerCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_unload(self) -> None:
        await _close_session()

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = interaction.data.get("custom_id", "")
        if custom_id != FORM_BUTTON_CUSTOM_ID:
            return

        cfg = _cfg(self.bot, interaction.guild_id)
        if not cfg.get("enabled"):
            await interaction.response.send_message(
                "O sistema de Maker está desativado no momento.", ephemeral=True
            )
            return

        await interaction.response.send_modal(MakerFormModal())


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(MakerCog(bot))