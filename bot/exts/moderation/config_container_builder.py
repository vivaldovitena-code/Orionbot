"""
config_container_builder.py - Construtor de Mensagens Components V2 (OrionBot)

Comando:
  !container  -> abre um construtor visual (ephemeral nos controles, publico
                 na mensagem de preview) que permite montar uma mensagem
                 usando Components V2 (Container/Section/Gallery/Separator/
                 Button) e depois enviar o resultado para qualquer canal de
                 texto do servidor.

Layout do construtor:
  Row 0: Select "Adicionar item"     -> Texto/Secao, Galeria, Botao, Separador, Resetar Tudo
  Row 1: Select "Editar item"        -> lista os blocos ja adicionados
  Row 2: [Cor] [Salvar] [Enviar]

- "Cor"     abre um modal para definir a cor da borda do container (accent_color).
- "Salvar"  guarda o container atual como "modelo" no config do servidor,
            para ser recarregado automaticamente na proxima vez que
            `!container` for usado.
- "Enviar"  abre um seletor de canal (ephemeral) e publica o container
            finalizado (sem os controles do construtor) no canal escolhido.

O construtor usa chamadas HTTP diretas (via bot.http) para poder enviar e
editar mensagens com a flag IS_COMPONENTS_V2 (1 << 15), que ainda nao tem
suporte de alto nivel em todas as versoes do discord.py.
"""
from __future__ import annotations

import asyncio
import copy
from typing import Any

import discord
from discord.ext import commands
from discord.http import Route

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

SECTION = "config_container_builder"

DEFAULTS: dict[str, Any] = {
    # Ultimo container guardado pelo botao "Salvar" — recarregado
    # automaticamente na proxima vez que !container for usado.
    "container_template": None,
}

_BLOCK_TYPE_LABELS = {
    "section":   "Seção",
    "gallery":   "Galeria",
    "separator": "Separador",
    "button":    "Botão",
}

_EMPTY_PREVIEW_DESC = (
    "*Nenhum bloco adicionado ainda. Usa o menu \"Adicionar item\" abaixo para começar.*"
)

_DEFAULT_COLOR = 0x2ECC71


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


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    if interaction.user.id == owner_id:
        return True
    perms = getattr(interaction.user, "guild_permissions", None)
    if perms and (perms.administrator or perms.manage_guild):
        return True
    return False


# ---------------------------------------------------------------------------
# HTTP cru (POST/PATCH de mensagens de canal) — necessario para Components V2
# ---------------------------------------------------------------------------

async def _http_post_message(client: Any, channel_id: int, payload: dict) -> dict:
    route = Route("POST", "/channels/{channel_id}/messages", channel_id=channel_id)
    return await client.http.request(route, json=payload)


async def _http_patch_message(client: Any, channel_id: int, message_id: int, payload: dict) -> dict:
    route = Route(
        "PATCH",
        "/channels/{channel_id}/messages/{message_id}",
        channel_id=channel_id,
        message_id=message_id,
    )
    return await client.http.request(route, json=payload)


# ===========================================================================
# Construcao dos componentes V2 a partir dos blocos guardados
# ===========================================================================

def _build_v2_components(cfg: dict) -> list[dict]:
    blocks = cfg.get("blocks", [])

    header_galerias: list[dict] = []
    footer_galerias: list[dict] = []
    meio: list[dict] = []

    for block in blocks:
        btype = block.get("type")

        if btype == "gallery":
            comp = {
                "type": 12,
                "items": [{"media": {"url": url}} for url in block.get("images", [])[:10]],
            }
            if block.get("position", "header") == "footer":
                footer_galerias.append(comp)
            else:
                header_galerias.append(comp)

        elif btype == "section":
            texto = block.get("text", "") or "\u200b"
            comp: dict = {
                "type": 9,
                "components": [{"type": 10, "content": texto[:2000]}],
            }
            button_label = (block.get("button_label") or "").strip()
            button_url = (block.get("button_url") or "").strip()
            image_url = (block.get("image_url") or "").strip()

            if button_label and button_url:
                comp["accessory"] = {
                    "type": 2, "style": 5,
                    "label": button_label[:80], "url": button_url,
                }
            elif image_url:
                comp["accessory"] = {"type": 11, "media": {"url": image_url}}

            meio.append(comp)

        elif btype == "separator":
            meio.append({
                "type": 14,
                "divider": bool(block.get("has_line", False)),
                "spacing": int(block.get("spacing", 1)),
            })

        elif btype == "button":
            label = (block.get("label") or "Link")[:80]
            url = block.get("url", "")
            meio.append({
                "type": 1,
                "components": [{"type": 2, "style": 5, "label": label, "url": url}],
            })

    return header_galerias + meio + footer_galerias


def _builder_payload(dm_cfg: dict, builder_view: discord.ui.View) -> dict:
    preview_inner = _build_v2_components(dm_cfg)
    color = dm_cfg.get("color")

    if preview_inner:
        container: dict = {"type": 17, "components": preview_inner}
    else:
        container = {
            "type": 17,
            "components": [
                {"type": 10, "content": "## Preview do Container"},
                {"type": 14, "divider": False, "spacing": 1},
                {"type": 10, "content": _EMPTY_PREVIEW_DESC},
            ],
        }

    if color is not None:
        container["accent_color"] = color

    outer: list = [container, {"type": 14, "divider": True, "spacing": 1}]
    outer.extend(builder_view.to_components())

    return {
        "components": outer,
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


# ===========================================================================
# Abertura e atualizacao do construtor
# ===========================================================================

async def _open_container_builder(ctx: commands.Context, builder: "ContainerBuilderView") -> None:
    builder.channel_id = ctx.channel.id
    payload = _builder_payload(builder.dm_cfg, builder)

    try:
        data = await _http_post_message(ctx.bot, ctx.channel.id, payload)
    except discord.HTTPException as e:
        await ctx.send(f"Não foi possível abrir o construtor de container. ({e})")
        return

    try:
        await ctx.message.delete()
    except discord.HTTPException:
        pass

    msg_id = int(data["id"])
    builder.message_id = msg_id
    ctx.bot._connection.store_view(builder, msg_id)


async def _patch_container_builder(interaction: discord.Interaction, builder: "ContainerBuilderView") -> None:
    builder.rebuild()
    payload = _builder_payload(builder.dm_cfg, builder)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    if builder.message_id and builder.channel_id:
        try:
            await _http_patch_message(interaction.client, builder.channel_id, builder.message_id, payload)
            interaction.client._connection.store_view(builder, builder.message_id)
        except discord.HTTPException:
            pass


# ===========================================================================
# SeparatorView — configurador ephemeral de separador
# ===========================================================================

class SepTipoSelect(discord.ui.Select):
    def __init__(self, sep_view: "SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(
                label="Com linha", value="com_linha",
                description="Adiciona uma linha divisoria visivel",
                default=sep_view._has_line is True,
            ),
            discord.SelectOption(
                label="Sem linha", value="sem_linha",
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
                label="Pequeno", value="1",
                description="Espacamento reduzido entre blocos",
                default=sep_view._spacing == 1,
            ),
            discord.SelectOption(
                label="Grande", value="2",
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

        block = {
            "type": "separator",
            "has_line": self._sv._has_line,
            "spacing": self._sv._spacing,
        }
        blocks = self._sv.builder.dm_cfg.setdefault("blocks", [])
        idx = self._sv.edit_index
        if idx is not None and 0 <= idx < len(blocks):
            blocks[idx] = block
        else:
            blocks.append(block)

        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

        await _patch_container_builder(interaction, self._sv.builder)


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
    def __init__(self, builder: "ContainerBuilderView", *, edit_index: int | None = None):
        super().__init__(timeout=120)
        self.builder = builder
        self.edit_index = edit_index
        self._sep_msg_id: int | None = None

        if edit_index is not None:
            block = builder.dm_cfg["blocks"][edit_index]
            self._has_line = block.get("has_line", False)
            self._spacing = block.get("spacing", 1)
        else:
            self._has_line = None
            self._spacing = 1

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
    builder: "ContainerBuilderView",
    edit_index: int | None = None,
) -> None:
    sep_view = SeparatorView(builder, edit_index=edit_index)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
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
# Modais (secao, galeria, botao, cor)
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

    def __init__(self, builder: "ContainerBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.dm_cfg["blocks"][edit_index]
            self.image_url.default = b.get("image_url", "")
            self.text.default = b.get("text", "")
            self.button_label.default = b.get("button_label", "")
            self.button_url.default = b.get("button_url", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        block = {
            "type": "section",
            "image_url": self.image_url.value.strip(),
            "text": self.text.value,
            "button_label": self.button_label.value.strip(),
            "button_url": self.button_url.value.strip(),
        }
        blocks = self.builder.dm_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_container_builder(interaction, self.builder)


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

    def __init__(self, builder: "ContainerBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.dm_cfg["blocks"][edit_index]
            imgs = block.get("images", [])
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
        block = {"type": "gallery", "images": urls, "position": position}
        blocks = self.builder.dm_cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_container_builder(interaction, self.builder)


class ButtonModal(discord.ui.Modal, title="Adicionar Botão"):
    button_label = discord.ui.TextInput(
        label="Nome do botao",
        style=discord.TextStyle.short,
        required=True,
        max_length=80,
        placeholder="Ex: Ver Regras",
    )
    button_url = discord.ui.TextInput(
        label="Link (URL) do botao",
        style=discord.TextStyle.short,
        required=True,
        max_length=512,
        placeholder="https://exemplo.com",
    )

    def __init__(self, builder: "ContainerBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.dm_cfg["blocks"][edit_index]
            self.button_label.default = b.get("label", "")
            self.button_url.default = b.get("url", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        url = self.button_url.value.strip()
        if not (url.startswith("http://") or url.startswith("https://")):
            try:
                await interaction.followup.send(
                    "Link invalido. O link precisa comecar com http:// ou https://",
                    ephemeral=True,
                )
            except Exception:
                pass
            return

        block = {"type": "button", "label": self.button_label.value.strip(), "url": url}
        blocks = self.builder.dm_cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_container_builder(interaction, self.builder)


class ColorModal(discord.ui.Modal, title="Definir Cor da Borda"):
    hex_color = discord.ui.TextInput(
        label="Cor em hexadecimal (sem #)",
        placeholder="Ex: 2ECC71",
        max_length=7,
        required=True,
    )

    def __init__(self, builder: "ContainerBuilderView"):
        super().__init__()
        self.builder = builder
        self.hex_color.default = hex(builder.dm_cfg.get("color", _DEFAULT_COLOR))[2:].upper()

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
        await _patch_container_builder(interaction, self.builder)


# ===========================================================================
# ContainerBuilderView
# Layout:
#   Row 0: Select "Adicionar item"
#   Row 1: Select "Editar item"
#   Row 2: Botao Cor | Botao Salvar | Botao Enviar
# ===========================================================================

class ContainerBuilderView(discord.ui.View):
    def __init__(self, bot: Any, guild_id: int, owner_id: int, dm_cfg: dict) -> None:
        super().__init__(timeout=900)
        self.bot = bot
        self.guild_id = guild_id
        self.owner_id = owner_id
        self.dm_cfg: dict = dm_cfg
        self.message_id: int | None = None
        self.channel_id: int | None = None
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

    def _check(self, i: discord.Interaction) -> bool:
        return _perm_check(i, self.owner_id)


# ===========================================================================
# Selects de controlo
# ===========================================================================

class AddItemSelect(discord.ui.Select):
    def __init__(self, builder: ContainerBuilderView):
        options = [
            discord.SelectOption(
                label="Texto / Secao", value="section",
                description="Texto a esquerda com botao de link opcional",
            ),
            discord.SelectOption(
                label="Galeria", value="gallery",
                description="Imagem grande acima ou abaixo do texto",
            ),
            discord.SelectOption(
                label="Botão", value="button",
                description="Botao com link, independente de qualquer secao",
            ),
            discord.SelectOption(
                label="Separador", value="separator",
                description="Linha ou espaco entre blocos",
            ),
            discord.SelectOption(
                label="Resetar Tudo", value="reset",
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
            await _patch_container_builder(interaction, self.builder)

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

        elif btype == "button":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(ButtonModal(self.builder)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class EditItemSelect(discord.ui.Select):
    def __init__(self, builder: ContainerBuilderView):
        blocks = builder.dm_cfg.get("blocks", [])
        options = []

        for i, block in enumerate(blocks):
            btype = block.get("type", "")
            label = _BLOCK_TYPE_LABELS.get(btype, btype)

            if btype == "section":
                has_img = "img " if block.get("image_url", "").strip() else ""
                txt = (block.get("text", "") or "-")[:35]
                preview = f"{has_img}{txt}".strip()
            elif btype == "gallery":
                n = len(block.get("images", []))
                pos = "topo" if block.get("position", "header") == "header" else "rodape"
                preview = f"{n} imagem(ns) - {pos}"
            elif btype == "separator":
                preview = "com linha" if block.get("has_line") else "sem linha"
            elif btype == "button":
                preview = f"{block.get('label', 'Botão')} -> {block.get('url', '')[:30]}"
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

        idx = int(self.values[0])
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
        elif btype == "button":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(ButtonModal(self.builder, edit_index=idx)),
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
# Botoes de controlo
# ===========================================================================

class ColorButton(discord.ui.Button):
    def __init__(self, builder: ContainerBuilderView):
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, emoji="\U0001f3a8", row=2)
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


class SaveButton(discord.ui.Button):
    def __init__(self, builder: ContainerBuilderView):
        super().__init__(label="Salvar", style=discord.ButtonStyle.success, emoji="\U0001f4be", row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        blocks = self.builder.dm_cfg.get("blocks", [])
        if not blocks:
            try:
                await interaction.followup.send(
                    "Adiciona pelo menos um bloco antes de salvar.", ephemeral=True
                )
            except Exception:
                pass
            return

        cfg = _cfg(self.builder.bot, self.builder.guild_id)
        cfg["container_template"] = copy.deepcopy(self.builder.dm_cfg)
        _save(self.builder.bot)

        try:
            await interaction.followup.send(
                "Container guardado com sucesso! Na proxima vez que usares `!container`, "
                "ele sera carregado automaticamente.",
                ephemeral=True,
            )
        except Exception:
            pass


class SendChannelSelectView(discord.ui.View):
    def __init__(self, builder: ContainerBuilderView):
        super().__init__(timeout=60)
        self.builder = builder

        select = discord.ui.ChannelSelect(
            placeholder="Escolha o canal de destino...",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1,
            row=0,
        )
        select.callback = self._on_select
        self.add_item(select)
        self._select = select

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        channel = self._select.values[0]
        blocks = self.builder.dm_cfg.get("blocks", [])
        if not blocks:
            await interaction.response.edit_message(
                content="Adiciona pelo menos um bloco antes de enviar.", view=None
            )
            return

        preview_inner = _build_v2_components(self.builder.dm_cfg)
        container: dict = {"type": 17, "components": preview_inner}
        color = self.builder.dm_cfg.get("color")
        if color is not None:
            container["accent_color"] = color

        payload = {
            "components": [container],
            "flags": 1 << 15,
            "embeds": [],
            "attachments": [],
            "content": "",
        }

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        try:
            await _http_post_message(interaction.client, channel.id, payload)
            await interaction.edit_original_response(
                content=f"Mensagem enviada em {channel.mention}!", view=None
            )
        except discord.HTTPException as e:
            await interaction.edit_original_response(
                content=f"Falha ao enviar a mensagem. ({e})", view=None
            )


class SendButton(discord.ui.Button):
    def __init__(self, builder: ContainerBuilderView):
        super().__init__(label="Enviar", style=discord.ButtonStyle.primary, emoji="\U0001f4e4", row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        view = SendChannelSelectView(self.builder)
        await interaction.response.send_message(
            "Escolhe o canal para onde a mensagem sera enviada:",
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Cog + comando !container
# ===========================================================================

class ContainerBuilderCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.command(
        name="container",
        aliases=("containerbuilder", "buildercontainer"),
        help="Abre o construtor de mensagens Components V2 (Container). Uso: !container",
    )
    @commands.guild_only()
    async def container_cmd(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Você não tem permissão para usar este comando.")
            return

        cfg = _cfg(self.bot, ctx.guild.id)
        template = cfg.get("container_template")
        dm_cfg = copy.deepcopy(template) if template else {"blocks": [], "color": _DEFAULT_COLOR}

        builder = ContainerBuilderView(self.bot, ctx.guild.id, ctx.author.id, dm_cfg)
        await _open_container_builder(ctx, builder)


async def setup(bot: Any) -> None:
    await bot.add_cog(ContainerBuilderCog(bot))
