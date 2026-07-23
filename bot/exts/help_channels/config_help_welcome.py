from __future__ import annotations
from typing import Any
import asyncio
import copy
import functools
import logging

import discord
from discord.ext import commands
from discord.http import Route

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Metadados do modulo
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Mensagem de Boas-Vindas",
    "description": "Configura mensagens enviadas ao entrar, apos registro e por DM.",
}

SECTION     = "config_help_welcomemsg"
TITLE       = "Mensagem de Boas-Vindas"
DESCRIPTION = "Configura mensagens enviadas ao entrar, apos registro e por DM."

# dm_embed guarda: color (int) + blocks (list)
# block "section":   {type, text, image_url, button_label, button_url}
# block "gallery":   {type, images: [...], position: "header"|"footer"}
# block "separator": {type, has_line: bool, spacing: 1|2}
DEFAULTS: dict[str, Any] = {
    "entry_message_enabled": False,
    "dm_message_enabled":    False,
    "channels":              {},
    "delete_delay":          0,
    "mode":                  "Normal",
    "entry_embed_color":     3066993,
    "dm_embed": {
        "color":  3066993,
        "blocks": [],
    },
}

EMBED_COLOR = 0xFFFFFF

_EMPTY_PREVIEW_DESC = (
    "Ainda nao ha nenhum bloco.\n"
    "Use os **menus de selecao** para montar a sua mensagem DM."
)

_BLOCK_TYPE_LABELS = {
    "section":   "Texto / Secao",
    "gallery":   "Galeria",
    "separator": "Separador",
}


# ===========================================================================
# Defer decorator (usado nos paineis de embed normais)
# ===========================================================================

def _auto_defer(ephemeral: bool = False):
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(self, interaction: discord.Interaction, *args, **kwargs):
            _name = f"{self.__class__.__name__}.{func.__name__}"
            if not interaction.response.is_done():
                try:
                    await interaction.response.defer(ephemeral=ephemeral)
                except discord.HTTPException as e:
                    log.warning("[defer FALHOU] %s: %s", _name, e)
            try:
                return await func(self, interaction, *args, **kwargs)
            except Exception as exc:
                log.error("[ERRO] %s: %s", _name, exc, exc_info=True)
                raise
        return wrapper
    return decorator


# ===========================================================================
# Config helpers
# ===========================================================================

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = copy.deepcopy(value)
            changed = True
    if isinstance(section.get("channels"), list):
        section["channels"] = {str(ch): "" for ch in section["channels"]}
        changed = True
    # Garante campos minimos no dm_embed e migra formato antigo
    dm = section.setdefault("dm_embed", {})
    if "color" not in dm:
        dm["color"] = DEFAULTS["dm_embed"]["color"]
        changed = True
    if "blocks" not in dm:
        dm["blocks"] = []
        changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


def _status(val: bool) -> str:
    return "Ativo" if val else "Desativado"


# ===========================================================================
# HTTP helpers — Components V2 (mesmos do builder standalone)
# ===========================================================================

async def _http_request_with_retry(
    interaction: discord.Interaction,
    route: Route,
    payload: dict,
    *,
    max_retries: int = 3,
    timeout: float = 8.0,
) -> dict | None:
    for attempt in range(max_retries):
        try:
            result = await asyncio.wait_for(
                interaction.client.http.request(route, json=payload),
                timeout=timeout,
            )
            return result
        except asyncio.TimeoutError:
            if attempt < max_retries - 1:
                await asyncio.sleep(0.5 * (2 ** attempt))
        except discord.HTTPException as e:
            if e.status == 429:
                retry_after = getattr(e, "retry_after", 1.0)
                await asyncio.sleep(retry_after)
            elif attempt < max_retries - 1:
                await asyncio.sleep(0.5 * (2 ** attempt))
            else:
                raise
        except OSError:
            if attempt < max_retries - 1:
                await asyncio.sleep(1.0 * (2 ** attempt))
    return None


async def _http_post_followup(
    interaction: discord.Interaction,
    payload: dict,
) -> dict | None:
    route = Route(
        "POST",
        "/webhooks/{application_id}/{token}",
        application_id=interaction.application_id,
        token=interaction.token,
    )
    return await _http_request_with_retry(interaction, route, payload)


async def _http_patch_followup(
    interaction: discord.Interaction,
    message_id: int,
    payload: dict,
) -> None:
    route = Route(
        "PATCH",
        "/webhooks/{application_id}/{token}/messages/{message_id}",
        application_id=interaction.application_id,
        token=interaction.token,
        message_id=message_id,
    )
    await _http_request_with_retry(interaction, route, payload)


# ===========================================================================
# Edicao do painel principal via bot token (embed normal)
# ===========================================================================

async def _edit_panel(
    bot: Any,
    channel_id: int | None,
    message_id: int | None,
    embed: discord.Embed,
    view: discord.ui.View,
) -> bool:
    if not channel_id or not message_id:
        log.warning("[_edit_panel] ids invalidos channel=%s msg=%s", channel_id, message_id)
        return False
    try:
        channel = bot.get_channel(channel_id)
        if channel is None:
            channel = await bot.fetch_channel(channel_id)
        msg = await channel.fetch_message(message_id)
        await msg.edit(embed=embed, view=view)
        return True
    except (discord.NotFound, discord.Forbidden, discord.HTTPException) as e:
        log.warning("[_edit_panel] falhou channel=%s msg=%s: %s", channel_id, message_id, e)
        return False


# ===========================================================================
# Build Components V2 a partir dos blocks
# ===========================================================================

def _build_v2_components(dm_cfg: dict) -> list:
    blocks = dm_cfg.get("blocks", [])
    header_galleries = [b for b in blocks if b.get("type") == "gallery" and b.get("position", "header") == "header"]
    footer_galleries = [b for b in blocks if b.get("type") == "gallery" and b.get("position") == "footer"]
    middle_blocks    = [b for b in blocks if b.get("type") != "gallery"]

    comps: list = []

    for block in header_galleries:
        images = block.get("images", [])
        if images:
            comps.append({
                "type":  12,
                "items": [{"media": {"url": u}} for u in images[:10]],
            })

    for block in middle_blocks:
        btype = block.get("type")
        if btype == "section":
            text      = block.get("text", "")
            btn_label = block.get("button_label", "").strip()
            btn_url   = block.get("button_url", "").strip()
            image_url = block.get("image_url", "").strip()
            if image_url:
                comps.append({
                    "type":  12,
                    "items": [{"media": {"url": image_url}}],
                })
            if btn_label and btn_url:
                comps.append({
                    "type": 9,
                    "components": [{"type": 10, "content": text}],
                    "accessory": {
                        "type":  2,
                        "style": 5,
                        "label": btn_label,
                        "url":   btn_url,
                    },
                })
            else:
                comps.append({"type": 10, "content": text})
        elif btype == "separator":
            comps.append({
                "type":    14,
                "divider": block.get("has_line", False),
                "spacing": block.get("spacing", 1),
            })

    for block in footer_galleries:
        images = block.get("images", [])
        if images:
            comps.append({
                "type":  12,
                "items": [{"media": {"url": u}} for u in images[:10]],
            })

    return comps


# ===========================================================================
# Preview textual para o painel de config do DM (embed normal)
# ===========================================================================

def _dm_preview_lines(dm_cfg: dict) -> str:
    blocks = dm_cfg.get("blocks", [])
    if not blocks:
        return "Nenhum conteudo configurado."
    lines = []
    for i, b in enumerate(blocks):
        btype = b.get("type", "?")
        if btype == "section":
            txt = (b.get("text", "") or "")[:50]
            lines.append(f"[{i+1}] Texto: {txt or '(vazio)'}")
        elif btype == "gallery":
            n   = len(b.get("images", []))
            pos = "topo" if b.get("position", "header") == "header" else "rodape"
            lines.append(f"[{i+1}] Galeria ({n} img, {pos})")
        elif btype == "separator":
            linha = "com linha" if b.get("has_line") else "sem linha"
            lines.append(f"[{i+1}] Separador ({linha})")
    color = dm_cfg.get("color", 3066993)
    lines.append(f"Cor: #{color:06X}")
    return "\n".join(lines)


# ===========================================================================
# Builder payload (Components V2 — igual ao standalone)
# ===========================================================================

def _builder_payload(dm_cfg: dict, builder_view: discord.ui.View) -> dict:
    preview_inner = _build_v2_components(dm_cfg)
    color         = dm_cfg.get("color")

    if preview_inner:
        container: dict = {"type": 17, "components": preview_inner}
    else:
        container = {
            "type": 17,
            "components": [
                {"type": 10, "content": "## Preview da Mensagem DM (V2)"},
                {"type": 14, "divider": False, "spacing": 1},
                {"type": 10, "content": _EMPTY_PREVIEW_DESC},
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


# ===========================================================================
# Abertura e actualizacao do builder (ephemeral followup)
# ===========================================================================

async def _open_dm_builder(
    interaction: discord.Interaction,
    builder: "DMBuilderView",
) -> None:
    payload = _builder_payload(builder.dm_cfg, builder)
    data    = await _http_post_followup(interaction, payload)
    if data and data.get("id"):
        try:
            msg_id             = int(data["id"])
            builder.message_id = msg_id
            interaction.client._connection.store_view(builder, msg_id)
        except (KeyError, ValueError):
            pass
    else:
        await interaction.followup.send(
            "Nao foi possivel abrir o builder. Verifique a ligacao e tente novamente.",
            ephemeral=True,
        )


async def _patch_dm_builder(
    interaction: discord.Interaction,
    builder: "DMBuilderView",
) -> None:
    builder.rebuild()
    payload = _builder_payload(builder.dm_cfg, builder)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    if builder.message_id:
        await _http_patch_followup(interaction, builder.message_id, payload)
        try:
            interaction.client._connection.store_view(builder, builder.message_id)
        except Exception:
            pass


# ===========================================================================
# SeparatorView — ephemeral, identica ao standalone
# ===========================================================================

class SepTipoSelect(discord.ui.Select):
    def __init__(self, sep_view: "SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(
                label="Com linha",
                value="com_linha",
                description="Adiciona uma linha divisoria visivel",
                default=sep_view._has_line is True,
            ),
            discord.SelectOption(
                label="Sem linha",
                value="sem_linha",
                description="Apenas espacamento, sem linha visivel",
                default=sep_view._has_line is False,
            ),
        ]
        super().__init__(placeholder="Escolha o tipo do separador", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._has_line = (self.values[0] == "com_linha")
        await self._sv._refresh(interaction)


class SepEspacoSelect(discord.ui.Select):
    def __init__(self, sep_view: "SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(
                label="Pequeno",
                value="1",
                description="Espacamento reduzido entre blocos",
                default=sep_view._spacing == 1,
            ),
            discord.SelectOption(
                label="Grande",
                value="2",
                description="Espacamento amplo entre blocos",
                default=sep_view._spacing == 2,
            ),
        ]
        super().__init__(placeholder="Escolha o tamanho do espacamento", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._spacing = int(self.values[0])
        await self._sv._refresh(interaction)


class SepConfirmButton(discord.ui.Button):
    def __init__(self, sep_view: "SeparatorView"):
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if self._sv._has_line is None:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Escolhe o **Tipo** antes de confirmar.", ephemeral=True
                )
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        block  = {
            "type":     "separator",
            "has_line": self._sv._has_line,
            "spacing":  self._sv._spacing,
        }
        blocks = self._sv.builder.dm_cfg.setdefault("blocks", [])
        idx    = self._sv.edit_index
        if idx is not None and 0 <= idx < len(blocks):
            blocks[idx] = block
        else:
            blocks.append(block)

        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

        await _patch_dm_builder(interaction, self._sv.builder)


class SepCancelButton(discord.ui.Button):
    def __init__(self, sep_view: "SeparatorView"):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


class SeparatorView(discord.ui.View):
    def __init__(self, builder: "DMBuilderView", *, edit_index: int | None = None):
        super().__init__(timeout=120)
        self.builder         = builder
        self.edit_index      = edit_index
        self._sep_msg_id: int | None = None

        if edit_index is not None:
            block          = builder.dm_cfg["blocks"][edit_index]
            self._has_line = block.get("has_line", False)
            self._spacing  = block.get("spacing", 1)
        else:
            self._has_line = None
            self._spacing  = 1

        self._build_items()

    def _build_items(self) -> None:
        self.clear_items()
        self.add_item(SepTipoSelect(self))
        self.add_item(SepEspacoSelect(self))
        self.add_item(SepConfirmButton(self))
        self.add_item(SepCancelButton(self))

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._build_items()
        try:
            await asyncio.wait_for(
                interaction.edit_original_response(
                    content=(
                        "### Configurar Separador\n"
                        "Escolha o tipo e o espacamento do separador."
                    ),
                    view=self,
                ),
                timeout=5.0,
            )
            if self._sep_msg_id:
                interaction.client._connection.store_view(self, self._sep_msg_id)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


async def _open_separator_view(
    interaction: discord.Interaction,
    builder: "DMBuilderView",
    edit_index: int | None = None,
) -> None:
    sep_view = SeparatorView(builder, edit_index=edit_index)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(
                interaction.response.defer(ephemeral=True),
                timeout=2.5,
            )
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    try:
        msg = await asyncio.wait_for(
            interaction.followup.send(
                content=(
                    "### Configurar Separador\n"
                    "Escolha o tipo e o espacamento do separador."
                ),
                view=sep_view,
                ephemeral=True,
                wait=True,
            ),
            timeout=6.0,
        )
        sep_view._sep_msg_id = msg.id
        interaction.client._connection.store_view(sep_view, msg.id)
    except (asyncio.TimeoutError, discord.HTTPException) as e:
        try:
            await interaction.followup.send(
                f"Nao foi possivel abrir o configurador do separador. ({e})",
                ephemeral=True,
            )
        except Exception:
            pass


# ===========================================================================
# Modais do builder V2 (section, gallery, color)
# ===========================================================================

class SectionModal(discord.ui.Modal, title="Adicionar Texto / Secao"):
    image_url = discord.ui.TextInput(
        label="URL da imagem (opcional)",
        style=discord.TextStyle.short,
        required=False,
        max_length=512,
        placeholder="https://exemplo.com/banner.png",
    )
    text = discord.ui.TextInput(
        label="Texto (suporta markdown do Discord)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
        placeholder="Use {member}, {username}, {servername}",
    )
    button_label = discord.ui.TextInput(
        label="Texto do botao (opcional)",
        style=discord.TextStyle.short,
        required=False,
        max_length=80,
        placeholder="Ex: Ver Regras",
    )
    button_url = discord.ui.TextInput(
        label="URL do botao (opcional)",
        style=discord.TextStyle.short,
        required=False,
        max_length=512,
        placeholder="https://exemplo.com",
    )

    def __init__(self, builder: "DMBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder    = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.dm_cfg["blocks"][edit_index]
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
        block = {
            "type":         "section",
            "image_url":    self.image_url.value.strip(),
            "text":         self.text.value,
            "button_label": self.button_label.value.strip(),
            "button_url":   self.button_url.value.strip(),
        }
        blocks = self.builder.dm_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_dm_builder(interaction, self.builder)


class GalleryModal(discord.ui.Modal, title="Galeria de Imagens"):
    links = discord.ui.TextInput(
        label="Links de imagens (um por linha)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=4000,
        placeholder="https://exemplo.com/imagem1.png\nhttps://exemplo.com/imagem2.png",
    )
    posicao = discord.ui.TextInput(
        label="Posicao da galeria  [topo / rodape]",
        style=discord.TextStyle.short,
        required=True,
        max_length=10,
        placeholder="topo  ou  rodape",
        default="topo",
    )

    def __init__(self, builder: "DMBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder    = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.dm_cfg["blocks"][edit_index]
            imgs  = block.get("images", [])
            if imgs:
                self.links.default = "\n".join(imgs[:10])
            current_pos = block.get("position", "header")
            self.posicao.default = "topo" if current_pos == "header" else "rodape"

    @staticmethod
    def _parse_position(raw: str) -> str:
        val = raw.strip().lower()
        if val in ("topo", "header", "t", "h", "1", "top", "acima"):
            return "header"
        if val in ("rodape", "footer", "r", "f", "2", "baixo", "abaixo"):
            return "footer"
        return "header"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        raw_links = self.links.value or ""
        urls = [u.strip() for u in raw_links.strip().splitlines() if u.strip()][:10]
        if not urls:
            try:
                await interaction.followup.send(
                    "Nenhum link valido fornecido. Adiciona pelo menos um URL de imagem.",
                    ephemeral=True,
                )
            except Exception:
                pass
            return
        position = self._parse_position(self.posicao.value)
        block    = {"type": "gallery", "images": urls, "position": position}
        blocks   = self.builder.dm_cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_dm_builder(interaction, self.builder)


class ColorModal(discord.ui.Modal, title="Definir Cor da Borda"):
    hex_color = discord.ui.TextInput(
        label="Cor em hexadecimal (sem #)",
        placeholder="Ex: 2ECC71",
        max_length=7,
        required=True,
    )

    def __init__(self, builder: DMBuilderView):
        super().__init__()
        self.builder           = builder
        self.hex_color.default = hex(builder.dm_cfg.get("color", 0x2ECC71))[2:].upper()

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            try:
                await interaction.followup.send(
                    "Cor invalida. Use formato hexadecimal sem #, ex: `2ECC71`.",
                    ephemeral=True,
                )
            except Exception:
                pass
            return
        self.builder.dm_cfg["color"] = color
        await _patch_dm_builder(interaction, self.builder)


# ===========================================================================
# Modal de cor para o embed de entrada
# ===========================================================================

class _EntryEmbedColorModal(discord.ui.Modal, title="Cor do Embed de Entrada"):
    hex_color = discord.ui.TextInput(
        label="Cor em hexadecimal (sem #)",
        placeholder="Ex: 2ECC71",
        max_length=7,
        required=True,
    )

    def __init__(self, view: "_EntryView"):
        super().__init__()
        self._view = view
        current = 3066993
        if view.parent.guild_id:
            cfg = _cfg(view.parent.bot, view.parent.guild_id)
            current = cfg.get("entry_embed_color", 3066993)
        self.hex_color.default = hex(current)[2:].upper()

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            await interaction.followup.send(
                "Cor invalida. Use formato hexadecimal sem #, ex: `2ECC71`.",
                ephemeral=True,
            )
            return
        cfg = _cfg(self._view.parent.bot, interaction.guild_id)
        cfg["entry_embed_color"] = color
        _save(self._view.parent.bot)
        await self._view._update_panel(self._view.parent.bot, interaction.guild)


# ===========================================================================
# DMBuilderView — identica ao EmbedBuilderView do standalone
# Layout:
#   Row 0: Select "Adicionar item"
#   Row 1: Select "Editar item"
#   Row 2: Botao Cor | Botao Salvar
# ===========================================================================

class DMBuilderView(discord.ui.View):
    def __init__(self, parent_dm: "_DMView", dm_cfg: dict):
        super().__init__(timeout=600)
        self.parent_dm             = parent_dm
        self.dm_cfg: dict          = dm_cfg
        self.message_id: int | None = None
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(AddItemSelect(self))
        self.add_item(EditItemSelect(self))
        self.add_item(ColorButton(self))
        self.add_item(SaveEmbedButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()

    def _check(self, i: discord.Interaction) -> bool:
        return _perm_check(i, self.parent_dm.owner_id)


# ===========================================================================
# Selects de controlo — identicos ao standalone
# ===========================================================================

class AddItemSelect(discord.ui.Select):
    def __init__(self, builder: DMBuilderView):
        options = [
            discord.SelectOption(
                label="Texto / Secao",
                value="section",
                description="Texto a esquerda com botao de link opcional",
            ),
            discord.SelectOption(
                label="Galeria",
                value="gallery",
                description="Imagem grande acima ou abaixo do texto",
            ),
            discord.SelectOption(
                label="Separador",
                value="separator",
                description="Linha ou espaco entre blocos",
            ),
            discord.SelectOption(
                label="Resetar Tudo",
                value="reset",
                description="Remove todos os blocos configurados",
            ),
        ]
        super().__init__(placeholder="Adicionar item", options=options, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        btype = self.values[0]

        if btype == "reset":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            self.builder.dm_cfg["blocks"] = []
            await _patch_dm_builder(interaction, self.builder)

        elif btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(SectionModal(self.builder)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass

        elif btype == "separator":
            await _open_separator_view(interaction, self.builder)

        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(GalleryModal(self.builder)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class EditItemSelect(discord.ui.Select):
    def __init__(self, builder: DMBuilderView):
        blocks  = builder.dm_cfg.get("blocks", [])
        options = []

        for i, block in enumerate(blocks):
            btype = block.get("type", "")
            label = _BLOCK_TYPE_LABELS.get(btype, btype)

            if btype == "section":
                has_img = "img " if block.get("image_url", "").strip() else ""
                txt     = (block.get("text", "") or "-")[:35]
                preview = f"{has_img}{txt}".strip()
            elif btype == "gallery":
                n   = len(block.get("images", []))
                pos = "topo" if block.get("position", "header") == "header" else "rodape"
                preview = f"{n} imagem(ns) - {pos}"
            elif btype == "separator":
                preview = "com linha" if block.get("has_line") else "sem linha"
            else:
                preview = ""

            options.append(discord.SelectOption(
                label=f"[{i + 1}] {label}",
                value=str(i),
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

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        if self.values[0] == "_none":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            return

        idx   = int(self.values[0])
        block = self.builder.dm_cfg["blocks"][idx]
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
            await _open_separator_view(interaction, self.builder, edit_index=idx)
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


# ===========================================================================
# Botoes de controlo — identicos ao standalone
# ===========================================================================

class ColorButton(discord.ui.Button):
    def __init__(self, builder: DMBuilderView):
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(
                    interaction.response.send_modal(ColorModal(self.builder)),
                    timeout=2.5,
                )
            except (asyncio.TimeoutError, discord.HTTPException):
                pass


class SaveEmbedButton(discord.ui.Button):
    def __init__(self, builder: DMBuilderView):
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        blocks = self.builder.dm_cfg.get("blocks", [])
        if not blocks:
            msg_payload = {
                "components": [{"type": 10, "content": "Adiciona pelo menos um bloco antes de salvar."}],
                "flags":       1 << 15,
                "embeds":      [],
                "attachments": [],
                "content":     "",
            }
            if self.builder.message_id:
                await _http_patch_followup(interaction, self.builder.message_id, msg_payload)
            else:
                try:
                    await interaction.followup.send(
                        "Adiciona pelo menos um bloco antes de salvar.", ephemeral=True
                    )
                except Exception:
                    pass
            return

        # Salva no config do servidor
        bot = self.builder.parent_dm.parent.bot
        cfg = _cfg(bot, interaction.guild_id)
        cfg["dm_embed"] = copy.deepcopy(self.builder.dm_cfg)
        _save(bot)

        confirm_payload = {
            "components": [{"type": 10, "content": "**Mensagem DM guardada com sucesso!**\nPodes fechar esta janela."}],
            "flags":       1 << 15,
            "embeds":      [],
            "attachments": [],
            "content":     "",
        }
        if self.builder.message_id:
            await _http_patch_followup(interaction, self.builder.message_id, confirm_payload)
        else:
            try:
                await interaction.followup.send("Guardado com sucesso!", ephemeral=True)
            except Exception:
                pass


# ===========================================================================
# Painel Principal
# ===========================================================================

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "MainView"]:
    cfg   = _cfg(bot, guild.id)
    embed = discord.Embed(
        title="Mensagem de Boas-Vindas",
        description=(
            "Configura mensagens enviadas automaticamente quando um membro entra no servidor "
            "ou por mensagem privada (DM). Defina canais, textos com variaveis dinamicas e "
            "um painel personalizado para DM."
        ),
        color=EMBED_COLOR,
    )
    embed.add_field(name="Ao Entrar", value=_status(cfg.get("entry_message_enabled", False)), inline=True)
    embed.add_field(name="DM",        value=_status(cfg.get("dm_message_enabled", False)),    inline=True)
    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    view = MainView(bot, owner_id or 0, guild_id=guild.id)
    return embed, view


class MainView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, *, guild_id: int | None = None):
        super().__init__(timeout=300)
        self.bot          = bot
        self.owner_id     = owner_id
        self.guild_id     = guild_id
        self._channel_id: int | None = None
        self._message_id: int | None = None
        self.add_item(_BackButton())
        self.add_item(_OpenEntryButton())
        self.add_item(_OpenDMButton())

    def _check(self, i: discord.Interaction) -> bool:
        return _perm_check(i, self.owner_id)

    def _store(self, i: discord.Interaction) -> None:
        if i.message:
            self._channel_id = i.message.channel.id
            self._message_id = i.message.id


class _BackButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        from bot.exts.backend.menu import ModuleMenuView, build_module_embed
        v: MainView = self.view
        v._store(interaction)
        view  = ModuleMenuView(v.bot, v.owner_id, "help_channels")
        embed = build_module_embed(v.bot, interaction.guild, "help_channels", interaction.user)
        await _edit_panel(v.bot, v._channel_id, v._message_id, embed, view)


class _OpenEntryButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Mensagem ao Entrar", style=discord.ButtonStyle.secondary, row=0)

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        v: MainView = self.view
        if not v._check(interaction):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        embed, sub = _build_entry_panel(interaction.guild, v)
        sub._channel_id = v._channel_id
        sub._message_id = v._message_id
        await _edit_panel(v.bot, v._channel_id, v._message_id, embed, sub)


class _OpenDMButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Mensagem DM", style=discord.ButtonStyle.secondary, row=0)

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        v: MainView = self.view
        if not v._check(interaction):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        embed, sub = _build_dm_panel(interaction.guild, v)
        sub._channel_id = v._channel_id
        sub._message_id = v._message_id
        await _edit_panel(v.bot, v._channel_id, v._message_id, embed, sub)


# ===========================================================================
# Sub-painel: Mensagem ao Entrar
# ===========================================================================

def _build_entry_panel(guild: discord.Guild, parent: MainView) -> tuple[discord.Embed, "_EntryView"]:
    cfg      = _cfg(parent.bot, guild.id)
    channels = cfg.get("channels", {})
    lines    = [
        f"<#{ch}> -> `{(msg[:50] + '...') if len(msg) > 50 else msg or 'sem mensagem'}`"
        for ch, msg in channels.items()
    ] or ["Nenhum canal configurado."]

    embed = discord.Embed(title="Mensagem ao Entrar", color=EMBED_COLOR)
    embed.add_field(name="Estado",            value=_status(cfg.get("entry_message_enabled", False)), inline=True)
    embed.add_field(name="Modo",              value=cfg.get("mode", "Normal"),                        inline=True)
    embed.add_field(name="Tempo de exclusao", value=f"{cfg.get('delete_delay', 0)}s",                 inline=True)

    # Mostra a cor somente quando o modo for Embed
    if cfg.get("mode") == "Embed":
        color_val = cfg.get("entry_embed_color", DEFAULTS["entry_embed_color"])
        embed.add_field(name="Cor do Embed", value=f"#{color_val:06X}", inline=True)

    embed.add_field(name="Canais e mensagens", value="\n".join(lines), inline=False)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else discord.Embed.Empty)
    return embed, _EntryView(parent)


class _EntryView(discord.ui.View):
    """
    Layout dos botoes:
        row=0  ->  Voltar | Ativar/Desativar          (injectado pelo router + toggle)
        row=1  ->  Adicionar Mensagem | Selecionar Canal | Modo: X | Configurar Tempo   (4 botoes)
        row=2  ->  Ver Mensagens | Cor do Embed (so aparece quando modo=Embed)           (1-2 botoes)
    """

    def __init__(self, parent: MainView):
        super().__init__(timeout=300)
        self.parent      = parent
        self.owner_id    = parent.owner_id
        self._channel_id = parent._channel_id
        self._message_id = parent._message_id
        cfg = _cfg(parent.bot, parent.guild_id) if parent.guild_id else dict(DEFAULTS)

        # row=0: Voltar + Ativar/Desativar
        self.add_item(_EntryBackButton())
        self.add_item(_EntryToggleButton(cfg))

        # row=1: 4 botoes de acao principais
        self.add_item(_EntryAddMsgButton())
        self.add_item(_EntrySelectChannelButton())
        self.add_item(_EntryModeButton(cfg))
        self.add_item(_EntryTimeButton())

        # row=2: Ver Mensagens + (Cor do Embed so quando modo=Embed)
        self.add_item(_EntryListButton())
        if cfg.get("mode") == "Embed":
            self.add_item(_EntryEmbedColorButton())

    def _check(self, i: discord.Interaction) -> bool:
        return _perm_check(i, self.owner_id)

    def _store(self, i: discord.Interaction) -> None:
        if i.message:
            self._channel_id = i.message.channel.id
            self._message_id = i.message.id

    async def _update_panel(self, bot: Any, guild: discord.Guild) -> None:
        embed, nv = _build_entry_panel(guild, self.parent)
        nv._channel_id = self._channel_id
        nv._message_id = self._message_id
        await _edit_panel(bot, self._channel_id, self._message_id, embed, nv)


class _EntryBackButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        v: _EntryView = self.view
        if not v._check(interaction):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        embed, nv = await build_panel(
            interaction.guild, v.parent.bot,
            v.parent.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        nv._channel_id = v._channel_id
        nv._message_id = v._message_id
        await _edit_panel(v.parent.bot, v._channel_id, v._message_id, embed, nv)


class _EntryToggleButton(discord.ui.Button):
    def __init__(self, cfg: dict):
        active = cfg.get("entry_message_enabled", False)
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        v: _EntryView = self.view
        if not v._check(interaction):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        cfg = _cfg(v.parent.bot, interaction.guild_id)
        cfg["entry_message_enabled"] = not cfg.get("entry_message_enabled", False)
        _save(v.parent.bot)
        await v._update_panel(v.parent.bot, interaction.guild)


class _EntryAddMsgButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Adicionar Mensagem", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: _EntryView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        await interaction.response.send_modal(_AddMessageModal(v))


class _EntrySelectChannelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Selecionar Canal", style=discord.ButtonStyle.secondary, row=1)

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        v: _EntryView = self.view
        if not v._check(interaction):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        embed, sub = _build_channel_select_panel(interaction.guild, v)
        sub._channel_id = v._channel_id
        sub._message_id = v._message_id
        await _edit_panel(v.parent.bot, v._channel_id, v._message_id, embed, sub)


class _EntryModeButton(discord.ui.Button):
    def __init__(self, cfg: dict):
        mode = cfg.get("mode", "Normal")
        super().__init__(label=f"Modo: {mode}", style=discord.ButtonStyle.secondary, row=1)

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        v: _EntryView = self.view
        if not v._check(interaction):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        cfg = _cfg(v.parent.bot, interaction.guild_id)
        cfg["mode"] = "Embed" if cfg.get("mode") == "Normal" else "Normal"
        _save(v.parent.bot)
        await v._update_panel(v.parent.bot, interaction.guild)


class _EntryTimeButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Configurar Tempo", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: _EntryView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        await interaction.response.send_modal(_TimeModal(v))


class _EntryListButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Ver Mensagens", style=discord.ButtonStyle.secondary, row=2)

    @_auto_defer(ephemeral=True)
    async def callback(self, interaction: discord.Interaction) -> None:
        v: _EntryView = self.view
        if not v._check(interaction):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        cfg      = _cfg(v.parent.bot, interaction.guild_id)
        channels = cfg.get("channels", {})
        if not channels:
            await interaction.followup.send("Nenhuma mensagem configurada.", ephemeral=True)
            return
        lines = [f"**Canal:** <#{ch}>\n**Mensagem:** {msg or '(vazia)'}\n" for ch, msg in channels.items()]
        await interaction.followup.send("\n".join(lines), ephemeral=True)


class _EntryEmbedColorButton(discord.ui.Button):
    """Aparece apenas quando o modo e Embed. Abre modal para escolher a cor da borda."""

    def __init__(self):
        super().__init__(label="Cor do Embed", style=discord.ButtonStyle.secondary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: _EntryView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        await interaction.response.send_modal(_EntryEmbedColorModal(v))


# ---------------------------------------------------------------------------
# Modais do sub-painel Ao Entrar
# ---------------------------------------------------------------------------

class _AddMessageModal(discord.ui.Modal, title="Configurar Mensagem por Canal"):
    channel_input = discord.ui.TextInput(
        label="Canal (mencao ou ID, ex: #geral)",
        placeholder="#geral ou 1234567890",
        required=True,
        max_length=30,
    )
    message_input = discord.ui.TextInput(
        label="Mensagem (vazio = remover canal)",
        placeholder="Use {member}, {username}, {servername}",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=2000,
    )

    def __init__(self, view: _EntryView):
        super().__init__()
        self._view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        raw = self.channel_input.value.strip().strip("<#>").strip("@")
        try:
            ch_id = int(raw)
        except ValueError:
            found = discord.utils.get(interaction.guild.text_channels, name=raw.lstrip("#"))
            if found:
                ch_id = found.id
            else:
                await interaction.followup.send(
                    "Canal nao encontrado. Usa #canal ou o ID numerico.", ephemeral=True
                )
                return
        cfg      = _cfg(self._view.parent.bot, interaction.guild_id)
        channels = cfg.setdefault("channels", {})
        msg      = self.message_input.value.strip()
        if msg:
            channels[str(ch_id)] = msg
        elif str(ch_id) in channels:
            del channels[str(ch_id)]
        _save(self._view.parent.bot)
        await self._view._update_panel(self._view.parent.bot, interaction.guild)


class _TimeModal(discord.ui.Modal, title="Configurar Tempo de Exclusao"):
    delay = discord.ui.TextInput(
        label="Tempo em segundos (0 = nao apagar)",
        placeholder="Ex: 30",
        required=True,
        max_length=5,
    )

    def __init__(self, view: _EntryView):
        super().__init__()
        self._view = view
        if view.parent.guild_id:
            self.delay.default = str(_cfg(view.parent.bot, view.parent.guild_id).get("delete_delay", 0))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            value = int(self.delay.value.strip())
            if value < 0:
                raise ValueError
        except ValueError:
            await interaction.followup.send(
                "Valor invalido. Use um numero inteiro positivo (ex: 30).", ephemeral=True
            )
            return
        cfg = _cfg(self._view.parent.bot, interaction.guild_id)
        cfg["delete_delay"] = value
        _save(self._view.parent.bot)
        await self._view._update_panel(self._view.parent.bot, interaction.guild)


# ===========================================================================
# Sub-sub-painel: Selecionar Canal
# ===========================================================================

def _build_channel_select_panel(
    guild: discord.Guild,
    parent_entry: _EntryView,
) -> tuple[discord.Embed, "_ChannelSelectView"]:
    cfg      = _cfg(parent_entry.parent.bot, guild.id)
    channels = cfg.get("channels", {})
    lines    = [f"<#{ch}>" for ch in channels] or ["Nenhum canal configurado."]
    embed = discord.Embed(title="Selecionar Canal", color=EMBED_COLOR)
    embed.add_field(name="Canais configurados", value="\n".join(lines), inline=False)
    embed.add_field(
        name="Como remover",
        value="Clica em 'Remover Canal' e digita o canal a remover.",
        inline=False,
    )
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else discord.Embed.Empty)
    return embed, _ChannelSelectView(parent_entry)


class _ChannelSelectView(discord.ui.View):
    def __init__(self, parent_entry: _EntryView):
        super().__init__(timeout=300)
        self.parent_entry = parent_entry
        self.owner_id     = parent_entry.owner_id
        self._channel_id  = parent_entry._channel_id
        self._message_id  = parent_entry._message_id
        self.add_item(_ChannelSelectUI(parent_entry))
        self.add_item(_RemoveChannelButton(parent_entry))
        self.add_item(_ChannelSelectBackButton(parent_entry))

    def _check(self, i: discord.Interaction) -> bool:
        return _perm_check(i, self.owner_id)

    async def _update_panel(self, bot: Any, guild: discord.Guild) -> None:
        embed, nv = _build_channel_select_panel(guild, self.parent_entry)
        nv._channel_id = self._channel_id
        nv._message_id = self._message_id
        await _edit_panel(bot, self._channel_id, self._message_id, embed, nv)


class _ChannelSelectUI(discord.ui.ChannelSelect):
    def __init__(self, parent_entry: _EntryView):
        super().__init__(
            placeholder="Seleciona um ou mais canais de texto",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=10,
            row=0,
        )
        self._pe = parent_entry

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._pe.owner_id):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        cfg      = _cfg(self._pe.parent.bot, interaction.guild_id)
        channels = cfg.setdefault("channels", {})
        for ch in self.values:
            if str(ch.id) not in channels:
                channels[str(ch.id)] = ""
        _save(self._pe.parent.bot)
        sv: _ChannelSelectView = self.view
        await sv._update_panel(self._pe.parent.bot, interaction.guild)


class _RemoveChannelButton(discord.ui.Button):
    def __init__(self, parent_entry: _EntryView):
        super().__init__(label="Remover Canal", style=discord.ButtonStyle.danger, row=1)
        self._pe = parent_entry

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._pe.owner_id):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_modal(_RemoveChannelModal(self._pe, self.view))


class _RemoveChannelModal(discord.ui.Modal, title="Remover Canal"):
    channel_input = discord.ui.TextInput(
        label="Canal a remover (ex: #geral ou ID)",
        placeholder="#geral",
        required=True,
        max_length=30,
    )

    def __init__(self, parent_entry: _EntryView, select_view: _ChannelSelectView):
        super().__init__()
        self._pe = parent_entry
        self._sv = select_view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        raw = self.channel_input.value.strip().strip("<#>").strip("@")
        try:
            ch_id = int(raw)
        except ValueError:
            found = discord.utils.get(interaction.guild.text_channels, name=raw.lstrip("#"))
            if found:
                ch_id = found.id
            else:
                await interaction.followup.send("Canal nao encontrado.", ephemeral=True)
                return
        cfg      = _cfg(self._pe.parent.bot, interaction.guild_id)
        channels = cfg.get("channels", {})
        if str(ch_id) in channels:
            del channels[str(ch_id)]
            _save(self._pe.parent.bot)
        await self._sv._update_panel(self._pe.parent.bot, interaction.guild)


class _ChannelSelectBackButton(discord.ui.Button):
    def __init__(self, parent_entry: _EntryView):
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=1)
        self._pe = parent_entry

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._pe.owner_id):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        sv: _ChannelSelectView = self.view
        embed, nv = _build_entry_panel(interaction.guild, self._pe.parent)
        nv._channel_id = sv._channel_id or self._pe._channel_id
        nv._message_id = sv._message_id or self._pe._message_id
        await _edit_panel(self._pe.parent.bot, nv._channel_id, nv._message_id, embed, nv)


# ===========================================================================
# Sub-painel: Mensagem DM
# ===========================================================================

def _build_dm_panel(guild: discord.Guild, parent: MainView) -> tuple[discord.Embed, "_DMView"]:
    cfg    = _cfg(parent.bot, guild.id)
    dm_cfg = cfg.get("dm_embed") or {}
    embed  = discord.Embed(title="Mensagem DM", color=EMBED_COLOR)
    embed.add_field(name="Estado",   value=_status(cfg.get("dm_message_enabled", False)), inline=True)
    embed.add_field(name="Conteudo", value=_dm_preview_lines(dm_cfg),                     inline=False)
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else discord.Embed.Empty)
    return embed, _DMView(parent)


class _DMView(discord.ui.View):
    def __init__(self, parent: MainView):
        super().__init__(timeout=300)
        self.parent      = parent
        self.owner_id    = parent.owner_id
        self._channel_id = parent._channel_id
        self._message_id = parent._message_id
        cfg = _cfg(parent.bot, parent.guild_id) if parent.guild_id else dict(DEFAULTS)
        self.add_item(_DMBackButton())
        self.add_item(_DMToggleButton(cfg))
        self.add_item(_DMEditButton())
        self.add_item(_DMResetButton())

    def _check(self, i: discord.Interaction) -> bool:
        return _perm_check(i, self.owner_id)

    def _store(self, i: discord.Interaction) -> None:
        if i.message:
            self._channel_id = i.message.channel.id
            self._message_id = i.message.id

    async def _update_panel(self, bot: Any, guild: discord.Guild) -> None:
        embed, nv = _build_dm_panel(guild, self.parent)
        nv._channel_id = self._channel_id
        nv._message_id = self._message_id
        await _edit_panel(bot, self._channel_id, self._message_id, embed, nv)


class _DMBackButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        v: _DMView = self.view
        if not v._check(interaction):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        embed, nv = await build_panel(
            interaction.guild, v.parent.bot,
            v.parent.bot.get_guild_config(interaction.guild_id),
            owner_id=v.owner_id,
        )
        nv._channel_id = v._channel_id
        nv._message_id = v._message_id
        await _edit_panel(v.parent.bot, v._channel_id, v._message_id, embed, nv)


class _DMToggleButton(discord.ui.Button):
    def __init__(self, cfg: dict):
        active = cfg.get("dm_message_enabled", False)
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        v: _DMView = self.view
        if not v._check(interaction):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        cfg = _cfg(v.parent.bot, interaction.guild_id)
        cfg["dm_message_enabled"] = not cfg.get("dm_message_enabled", False)
        _save(v.parent.bot)
        await v._update_panel(v.parent.bot, interaction.guild)


class _DMEditButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Editar Mensagem DM", style=discord.ButtonStyle.secondary, row=0)

    @_auto_defer(ephemeral=True)
    async def callback(self, interaction: discord.Interaction) -> None:
        v: _DMView = self.view
        if not v._check(interaction):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        cfg     = _cfg(v.parent.bot, interaction.guild_id)
        dm_cfg  = copy.deepcopy(cfg.get("dm_embed") or copy.deepcopy(DEFAULTS["dm_embed"]))
        builder = DMBuilderView(v, dm_cfg)
        await _open_dm_builder(interaction, builder)


class _DMResetButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Resetar", style=discord.ButtonStyle.danger, row=0)

    @_auto_defer()
    async def callback(self, interaction: discord.Interaction) -> None:
        v: _DMView = self.view
        if not v._check(interaction):
            await interaction.followup.send("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        cfg = _cfg(v.parent.bot, interaction.guild_id)
        cfg["dm_embed"] = copy.deepcopy(DEFAULTS["dm_embed"])
        _save(v.parent.bot)
        await v._update_panel(v.parent.bot, interaction.guild)


# ===========================================================================
# Listener Cog — envia mensagem ao entrar e DM via Components V2
# ===========================================================================

class WelcomeMsgListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        cfg = _cfg(self.bot, member.guild.id)

        # --- Mensagem nos canais do servidor ---
        if cfg.get("entry_message_enabled", False):
            channels     = cfg.get("channels", {})
            delete_delay = cfg.get("delete_delay", 0) or None
            mode         = cfg.get("mode", "Normal")
            embed_color  = cfg.get("entry_embed_color", DEFAULTS["entry_embed_color"])

            if isinstance(channels, list):
                channels = {str(ch): "" for ch in channels}
                cfg["channels"] = channels
                _save(self.bot)

            for ch_id, template in channels.items():
                if not template:
                    continue
                try:
                    channel = member.guild.get_channel(int(ch_id))
                except (ValueError, TypeError):
                    continue
                if not isinstance(channel, discord.TextChannel):
                    continue
                message = (
                    template
                    .replace("{member}",     member.mention)
                    .replace("{username}",   member.name)
                    .replace("{servername}", member.guild.name)
                )
                try:
                    if mode == "Embed":
                        sent = await channel.send(
                            embed=discord.Embed(description=message, color=embed_color)
                        )
                    else:
                        sent = await channel.send(message)
                    if delete_delay:
                        await sent.delete(delay=float(delete_delay))
                except discord.HTTPException:
                    pass

        # --- Mensagem por DM via Components V2 ---
        if cfg.get("dm_message_enabled", False):
            dm_cfg = cfg.get("dm_embed") or {}
            blocks = dm_cfg.get("blocks", [])
            if not blocks:
                return

            def _replace(text: str) -> str:
                return (
                    text
                    .replace("{member}",     member.mention)
                    .replace("{username}",   member.name)
                    .replace("{servername}", member.guild.name)
                )

            # Substitui variaveis nos blocos antes de enviar
            processed_blocks = []
            for block in blocks:
                b = copy.deepcopy(block)
                if b.get("type") == "section":
                    b["text"]         = _replace(b.get("text", ""))
                    b["button_label"] = _replace(b.get("button_label", ""))
                processed_blocks.append(b)

            processed_cfg           = copy.deepcopy(dm_cfg)
            processed_cfg["blocks"] = processed_blocks
            comps = _build_v2_components(processed_cfg)
            if not comps:
                return

            color     = dm_cfg.get("color")
            container: dict = {"type": 17, "components": comps}
            if color is not None:
                container["accent_color"] = color

            payload = {
                "components":  [container],
                "flags":       1 << 15,
                "embeds":      [],
                "attachments": [],
                "content":     "",
            }

            try:
                dm_channel = await member.create_dm()
                route = Route(
                    "POST",
                    "/channels/{channel_id}/messages",
                    channel_id=dm_channel.id,
                )
                await self.bot.http.request(route, json=payload)
            except discord.HTTPException as e:
                log.warning("Falha ao enviar DM V2 para %s: %s", member, e)


# ===========================================================================
# Setup
# ===========================================================================

async def setup(bot: Any) -> None:
    await bot.add_cog(WelcomeMsgListener(bot))