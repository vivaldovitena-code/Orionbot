from __future__ import annotations

import copy
import logging

import discord
from discord.ext import commands
from discord.http import Route

from bot.utils.panels import SectionConfigView

log = logging.getLogger(__name__)

# ===========================================================================
# Metadados do modulo
# ===========================================================================

MENU_INFO = {"name": "Nick Color", "description": "Paineis (Components V2) com botoes que dao cores aos membros"}

SECTION = "nick_color"
TITLE = "Nick Color"
DESCRIPTION = "Use o comando `!color` para acessar o nick-color!"

DEFAULTS: dict = {
    "texto": "",          # texto (markdown) do painel
    "blocks": [],         # [{"type":"gallery","images":[...]}, {"type":"separator","has_line":bool,"spacing":int}]
    "cargos_botoes": {},  # nome -> {"role_id": int, "emoji": str|None, "style": int}
    "color": 0x5865F2,
    "paineis": {},        # message_id (str) -> channel_id (int)
}

_COR_PAINEL = 0x8B5CF6
_ESTILOS = {"azul": 1, "cinza": 2, "verde": 3, "vermelho": 4}
_ESTILOS_REVERSO = {v: k for k, v in _ESTILOS.items()}
_BLOCK_TYPE_LABELS = {"gallery": "Galeria", "separator": "Separador"}


# ===========================================================================
# Helpers gerais
# ===========================================================================

def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    section = full.setdefault(SECTION, {})
    merged = copy.deepcopy(DEFAULTS)
    merged.update(section)
    full[SECTION] = merged
    return merged


async def _save(bot, guild_id: int) -> None:
    full_config = bot.get_guild_config(guild_id)
    try:
        result = bot.save_guild_config(guild_id, full_config)
        if hasattr(result, "__await__"):
            await result
    except TypeError:
        try:
            result = bot.save_guild_config(guild_id)
            if hasattr(result, "__await__"):
                await result
        except TypeError:
            result = bot.save_guild_config()
            if hasattr(result, "__await__"):
                await result


def _info_embed(text: str, *, title: str | None = None, color: int = _COR_PAINEL) -> discord.Embed:
    embed = discord.Embed(description=text, color=color)
    if title:
        embed.title = title
    return embed


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


def _find_guild_id(bot, owner_id: int) -> int | None:
    """Encontra o servidor a partir do dono (owner_id), sem depender de
    nenhum atributo customizado no bot."""
    for guild in bot.guilds:
        if guild.get_member(owner_id) is not None:
            return guild.id
    return None


def _slugify(nome: str) -> str:
    return nome.strip().lower().replace(" ", "_")


# ===========================================================================
# build_panel — hint embed (mostrado quando o modulo e aberto a partir do menu)
# ===========================================================================

async def build_panel(guild: discord.Guild, bot, config: dict, *, member: discord.Member | None = None) -> discord.Embed:
    embed = discord.Embed(color=_COR_PAINEL)
    embed.set_author(
        name=f"{guild.name} \u2013 Nick Color",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    quem = member.mention if member is not None else ""
    prefixo = f"{quem} " if quem else ""
    embed.description = f"{prefixo}Use o comando `!color` para acessar o nick-color!"
    embed.set_footer(text=f"{guild.name} \u00a9", icon_url=guild.icon.url if guild.icon else discord.Embed.Empty)
    return embed


class ConfigView(SectionConfigView):
    """Este modulo nao tem nenhum botao — ao clicar em "Nick Color" no menu,
    o unico resultado deve ser a mensagem de dica (igual ao print), sem
    "Voltar" / "Inicio" nem qualquer outro componente."""

    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot, owner_id, module_slug,
            section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS,
        )
        # Remove mesmo os botoes "Voltar"/"Inicio" que o SectionConfigView
        # adiciona por padrao — este modulo nao deve mostrar nenhum botao.
        self.clear_items()


# ===========================================================================
# HTTP helpers — canal (cru) e followup ephemeral (cru, para o builder V2)
# ===========================================================================

# ---------------------------------------------------------------------
# ATENCAO: versao reescrita (v3) — se veres um traceback a apontar para
# "_http_patch_followup" ou para uma linha diferente destas, o bot ainda
# esta a correr um ficheiro/bytecode antigo (apaga __pycache__ e reinicia
# o processo por completo, nao so um "reload" da extensao).
# ---------------------------------------------------------------------

async def _enviar_mensagem_canal(bot, channel_id: int, payload: dict) -> dict:
    route = Route("POST", "/channels/{channel_id}/messages", channel_id=channel_id)
    return await bot.http.request(route, json=payload)


async def _editar_mensagem_canal(bot, channel_id: int, message_id: int, payload: dict) -> dict:
    route = Route(
        "PATCH", "/channels/{channel_id}/messages/{message_id}",
        channel_id=channel_id, message_id=message_id,
    )
    return await bot.http.request(route, json=payload)


# ===========================================================================
# Painel "Sistema de Nick Color (Components V2)" — mostrado com "!color"
# ===========================================================================

def _info_panel_v2_payload() -> dict:
    container = {
        "type": 17,
        "accent_color": _COR_PAINEL,
        "components": [
            {"type": 10, "content": "## Sistema de Nick Color (Components V2)"},
            {"type": 10, "content": "Configure paineis com botoes que dao cores aos membros."},
            {"type": 14, "divider": False, "spacing": 1},
            {"type": 10, "content": "\U0001f4a1 **Dica:** Voce pode usar o **ID da mensagem** do painel para editar/deletar!"},
            {"type": 10, "content": "**Criar novo painel**\n`!color #canal`"},
            {"type": 10, "content": "**Editar painel**\n`!color edit <ID>`"},
            {"type": 10, "content": "**Listar paineis**\n`!color list`"},
            {"type": 10, "content": "**Deletar painel**\n`!color delete <ID>`"},
        ],
    }
    return {"components": [container], "flags": 1 << 15, "embeds": [], "attachments": [], "content": ""}


# ===========================================================================
# Componentes V2 do painel de cores (preview em tempo real + mensagem final)
# ===========================================================================

def _parse_emoji_component(raw: str | None) -> dict | None:
    """Aceita emoji unicode (ex: 'lg') ou emoji customizado do Discord colado
    do seletor de emojis (ex: '<:nome:123456789012345678>' ou animado
    '<a:nome:123456789012345678>') e devolve o dict no formato que a API
    espera para o campo 'emoji' de um botao."""
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        pe = discord.PartialEmoji.from_str(raw)
    except Exception:
        return {"name": raw}
    if pe.id:
        comp = {"name": pe.name, "id": str(pe.id)}
        if pe.animated:
            comp["animated"] = True
        return comp
    return {"name": pe.name or raw}


def _botao_cargo_component(nome: str, dados: dict) -> dict:
    comp: dict = {
        "type": 2,
        "style": dados.get("style", 2),
        "label": nome.replace("_", " ").title(),
        "custom_id": f"nickcolor_pick:{nome}",
    }
    emoji_comp = _parse_emoji_component(dados.get("emoji"))
    if emoji_comp:
        comp["emoji"] = emoji_comp
    return comp


def _build_painel_v2_components(cfg: dict) -> list:
    comps: list = []

    texto = (cfg.get("texto") or "").strip()
    if texto:
        comps.append({"type": 10, "content": texto})

    for block in cfg.get("blocks", []):
        if block.get("type") == "gallery":
            images = block.get("images", [])
            if images:
                comps.append({"type": 12, "items": [{"media": {"url": u}} for u in images[:10]]})
        elif block.get("type") == "separator":
            comps.append({"type": 14, "divider": block.get("has_line", False), "spacing": block.get("spacing", 1)})

    cargos = list(cfg.get("cargos_botoes", {}).items())[:25]
    for i in range(0, len(cargos), 5):
        linha = cargos[i:i + 5]
        comps.append({"type": 1, "components": [_botao_cargo_component(nome, dados) for nome, dados in linha]})

    return comps


def _painel_payload(cfg: dict, builder_view: discord.ui.View | None = None) -> dict:
    inner = _build_painel_v2_components(cfg)
    if not inner:
        inner = [{"type": 10, "content": "*Adicione texto, galeria, separador ou botoes de cargo para comecar.*"}]

    container = {"type": 17, "accent_color": cfg.get("color", 0x5865F2), "components": inner}
    outer: list = [container]
    if builder_view is not None:
        outer.append({"type": 14, "divider": True, "spacing": 1})
        outer.extend(_view_to_components(builder_view))

    return {"components": outer, "flags": 1 << 15, "embeds": [], "attachments": [], "content": ""}


def _view_to_components(view: discord.ui.View) -> list:
    """Converte os itens de uma discord.ui.View (Select/Button) para Action Rows
    crus, para poderem ser incluidos numa mensagem Components V2 enviada via
    HTTP direto (fora do fluxo normal view=... do discord.py)."""
    rows: dict[int, list] = {}
    for item in view.children:
        row = item.row if item.row is not None else 0
        rows.setdefault(row, []).append(item)

    action_rows = []
    for row_idx in sorted(rows.keys()):
        row_components = []
        for item in rows[row_idx]:
            if isinstance(item, discord.ui.Button):
                comp: dict = {"type": 2, "style": int(item.style.value), "label": item.label, "disabled": item.disabled}
                if item.style == discord.ButtonStyle.link:
                    comp["url"] = item.url
                else:
                    comp["custom_id"] = item.custom_id
                if item.emoji:
                    comp["emoji"] = {"name": str(item.emoji)}
                row_components.append(comp)
            elif isinstance(item, discord.ui.Select):
                comp = {
                    "type": 3,
                    "custom_id": item.custom_id,
                    "placeholder": item.placeholder,
                    "min_values": item.min_values,
                    "max_values": item.max_values,
                    "disabled": item.disabled,
                    "options": [
                        {"label": opt.label, "value": opt.value, "description": opt.description, "default": opt.default}
                        for opt in item.options
                    ],
                }
                row_components.append(comp)
        if row_components:
            action_rows.append({"type": 1, "components": row_components})
    return action_rows


def _build_lista_paineis_embed(guild: discord.Guild, cfg: dict) -> discord.Embed:
    paineis = cfg.get("paineis", {})
    embed = discord.Embed(title="Paineis de Nick Color", color=_COR_PAINEL)
    if not paineis:
        embed.description = "Nenhum painel criado ainda."
        return embed
    linhas = []
    for message_id, channel_id in paineis.items():
        canal = guild.get_channel(channel_id)
        canal_txt = canal.mention if canal else "Canal removido"
        linhas.append(f"`{message_id}` \u2014 {canal_txt}")
    embed.description = "\n".join(linhas)
    return embed


# ===========================================================================
# PainelBuilderView — construtor ao vivo (ephemeral), aberto por "!color #canal"
# ===========================================================================

class PainelBuilderView(discord.ui.View):
    def __init__(self, bot, guild: discord.Guild, channel: discord.TextChannel, owner_id: int):
        super().__init__(timeout=900)
        self.bot = bot
        self.guild = guild
        self.channel = channel
        self.owner_id = owner_id
        cfg = _cfg(bot, guild.id)
        self.cfg: dict = {
            "texto": cfg.get("texto", ""),
            "blocks": copy.deepcopy(cfg.get("blocks", [])),
            "cargos_botoes": copy.deepcopy(cfg.get("cargos_botoes", {})),
            "color": cfg.get("color", 0x5865F2),
        }
        self.message_id: int | None = None
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(_AcaoSelect(self))
        self.add_item(_EnviarPainelButton(self))
        self.add_item(_CancelarButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()

    def _check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id


async def _sync_builder_message(interaction: discord.Interaction, builder: PainelBuilderView) -> None:
    """Atualiza a mensagem V2 do construtor com o estado atual de builder.cfg.

    Usa sempre a rota normal de mensagens do canal (/channels/{id}/messages/{id}),
    nunca a rota de webhook de uma interacao — o construtor e aberto por um
    comando de prefixo, entao a sua mensagem nunca pertence a nenhum webhook
    de interacao.

    Se o PATCH falhar com "Unknown Message" (ex: alguem apagou a mensagem
    manualmente), recria a mensagem do zero em vez de simplesmente desistir.
    """
    builder.rebuild()
    payload = _painel_payload(builder.cfg, builder)

    if not interaction.response.is_done():
        try:
            await interaction.response.defer()
        except discord.HTTPException:
            pass

    if not builder.message_id:
        return

    try:
        await _editar_mensagem_canal(builder.bot, builder.channel.id, builder.message_id, payload)
    except discord.NotFound:
        # A mensagem original ja nao existe (ex: apagada manualmente) —
        # recria-a e atualiza o ID guardado para os proximos cliques.
        try:
            data = await _enviar_mensagem_canal(builder.bot, builder.channel.id, payload)
        except discord.HTTPException:
            return
        if data and data.get("id"):
            builder.message_id = int(data["id"])
    except discord.HTTPException:
        return

    try:
        interaction.client._connection.store_view(builder, builder.message_id)
    except Exception:
        pass


# ===========================================================================
# Select principal — "Selecione uma acao" (igual aos prints 1 e 2)
# ===========================================================================

class _AcaoSelect(discord.ui.Select):
    def __init__(self, builder: PainelBuilderView):
        options = [
            discord.SelectOption(label="Editar texto do painel", value="texto_editar", description="Conteudo em markdown"),
            discord.SelectOption(label="Remover texto do painel", value="texto_remover", description="Remove o conteudo atual"),
            discord.SelectOption(label="Adicionar galeria", value="galeria_add", description="Envie ate 10 imagens"),
            discord.SelectOption(label="Adicionar separador", value="separador_add", description="Linha ou espacamento"),
            discord.SelectOption(label="Editar itens (texto/galeria/separador)", value="itens_editar", description="Mover, editar ou apagar blocos"),
            discord.SelectOption(label="Gerenciar botoes de cargo", value="botoes_gerenciar", description="Adicionar, editar ou remover botoes"),
            discord.SelectOption(label="Definir cor do painel", value="cor_definir", description=f"Hex: #{builder.cfg.get('color', 0x5865F2):06X}"),
        ]
        super().__init__(placeholder="Selecione uma acao", options=options, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        valor = self.values[0]

        if valor == "texto_editar":
            await interaction.response.send_modal(_TextoModal(self.builder))
        elif valor == "texto_remover":
            self.builder.cfg["texto"] = ""
            await _sync_builder_message(interaction, self.builder)
        elif valor == "galeria_add":
            await interaction.response.send_modal(_GaleriaModal(self.builder))
        elif valor == "separador_add":
            await _abrir_separador_view(interaction, self.builder)
        elif valor == "itens_editar":
            await _abrir_itens_view(interaction, self.builder)
        elif valor == "botoes_gerenciar":
            await _abrir_botoes_view(interaction, self.builder)
        elif valor == "cor_definir":
            await interaction.response.send_modal(_CorModal(self.builder))


# ===========================================================================
# Editar / Remover texto do painel
# ===========================================================================

class _TextoModal(discord.ui.Modal, title="Editar texto do painel"):
    texto = discord.ui.TextInput(
        label="Conteudo em markdown", style=discord.TextStyle.paragraph,
        required=False, max_length=2000, placeholder="Ex: mude a cor do seu nick",
    )

    def __init__(self, builder: PainelBuilderView):
        super().__init__()
        self.builder = builder
        self.texto.default = builder.cfg.get("texto", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.builder.cfg["texto"] = self.texto.value
        await _sync_builder_message(interaction, self.builder)


# ===========================================================================
# Adicionar galeria
# ===========================================================================

class _GaleriaModal(discord.ui.Modal, title="Adicionar Galeria"):
    links = discord.ui.TextInput(
        label="Links de imagens (um por linha, max 10)", style=discord.TextStyle.paragraph,
        required=True, max_length=4000,
        placeholder="https://exemplo.com/imagem1.png\nhttps://exemplo.com/imagem2.png",
    )

    def __init__(self, builder: PainelBuilderView, *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.cfg["blocks"][edit_index]
            self.links.default = "\n".join(block.get("images", [])[:10])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        urls = [u.strip() for u in (self.links.value or "").splitlines() if u.strip()][:10]
        if not urls:
            await interaction.response.send_message(embed=_info_embed("Nenhum link valido fornecido."), ephemeral=True)
            return
        block = {"type": "gallery", "images": urls}
        blocks = self.builder.cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _sync_builder_message(interaction, self.builder)


# ===========================================================================
# Adicionar / editar separador
# ===========================================================================

class _SepTipoSelect(discord.ui.Select):
    def __init__(self, sep_view: "_SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(label="Com linha", value="com_linha", default=sep_view._has_line is True),
            discord.SelectOption(label="Sem linha", value="sem_linha", default=sep_view._has_line is False),
        ]
        super().__init__(placeholder="Escolha o tipo do separador", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        self._sv._has_line = (self.values[0] == "com_linha")
        await self._sv._atualizar_view_separador(interaction)


class _SepEspacoSelect(discord.ui.Select):
    def __init__(self, sep_view: "_SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(label="Pequeno", value="1", default=sep_view._spacing == 1),
            discord.SelectOption(label="Grande", value="2", default=sep_view._spacing == 2),
        ]
        super().__init__(placeholder="Escolha o espacamento", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        self._sv._spacing = int(self.values[0])
        await self._sv._atualizar_view_separador(interaction)


class _SepConfirmButton(discord.ui.Button):
    def __init__(self, sep_view: "_SeparatorView"):
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if self._sv._has_line is None:
            await interaction.response.send_message(embed=_info_embed("Escolhe o tipo antes de confirmar."), ephemeral=True)
            return
        block = {"type": "separator", "has_line": self._sv._has_line, "spacing": self._sv._spacing}
        blocks = self._sv.builder.cfg.setdefault("blocks", [])
        idx = self._sv.edit_index
        if idx is not None and 0 <= idx < len(blocks):
            blocks[idx] = block
        else:
            blocks.append(block)
        await interaction.response.defer()
        try:
            await interaction.delete_original_response()
        except discord.HTTPException:
            pass
        await _sync_builder_message(interaction, self._sv.builder)


class _SepCancelButton(discord.ui.Button):
    def __init__(self, sep_view: "_SeparatorView"):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            await interaction.delete_original_response()
        except discord.HTTPException:
            pass


class _SeparatorView(discord.ui.View):
    def __init__(self, builder: PainelBuilderView, *, edit_index: int | None = None):
        super().__init__(timeout=120)
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.cfg["blocks"][edit_index]
            self._has_line = block.get("has_line", False)
            self._spacing = block.get("spacing", 1)
        else:
            self._has_line = None
            self._spacing = 1
        self._build_items()

    def _build_items(self) -> None:
        self.clear_items()
        self.add_item(_SepTipoSelect(self))
        self.add_item(_SepEspacoSelect(self))
        self.add_item(_SepConfirmButton(self))
        self.add_item(_SepCancelButton(self))

    async def _atualizar_view_separador(self, interaction: discord.Interaction) -> None:
        self._build_items()
        await interaction.response.edit_message(content="### Configurar Separador\nEscolha o tipo e o espacamento.", view=self)


async def _abrir_separador_view(interaction: discord.Interaction, builder: PainelBuilderView, edit_index: int | None = None) -> None:
    sep_view = _SeparatorView(builder, edit_index=edit_index)
    await interaction.response.send_message(
        content="### Configurar Separador\nEscolha o tipo e o espacamento.", view=sep_view, ephemeral=True
    )


# ===========================================================================
# Editar itens (texto/galeria/separador) — mover, editar, apagar
# ===========================================================================

class _ItemSelect(discord.ui.Select):
    def __init__(self, builder: PainelBuilderView):
        self.builder = builder
        blocks = builder.cfg.get("blocks", [])
        options = []
        for i, block in enumerate(blocks):
            btype = block.get("type")
            label = _BLOCK_TYPE_LABELS.get(btype, btype)
            if btype == "gallery":
                desc = f"{len(block.get('images', []))} imagem(ns)"
            else:
                desc = "com linha" if block.get("has_line") else "sem linha"
            options.append(discord.SelectOption(label=f"[{i + 1}] {label}", value=str(i), description=desc[:50]))
        if not options:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]
        super().__init__(placeholder="Escolha um item para gerenciar", options=options, disabled=(not blocks), row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.values[0] == "_none":
            await interaction.response.defer()
            return
        idx = int(self.values[0])
        view = _ItemAcoesView(self.builder, idx)
        block = self.builder.cfg["blocks"][idx]
        label = _BLOCK_TYPE_LABELS.get(block.get("type"), block.get("type"))
        await interaction.response.edit_message(content=f"Item selecionado: **[{idx + 1}] {label}**", view=view)


class _ItemEditarButton(discord.ui.Button):
    def __init__(self, builder: PainelBuilderView, idx: int):
        super().__init__(label="Editar", style=discord.ButtonStyle.primary, row=0)
        self.builder = builder
        self.idx = idx

    async def callback(self, interaction: discord.Interaction) -> None:
        block = self.builder.cfg["blocks"][self.idx]
        if block.get("type") == "gallery":
            await interaction.response.send_modal(_GaleriaModal(self.builder, edit_index=self.idx))
        else:
            await _abrir_separador_view(interaction, self.builder, edit_index=self.idx)


class _ItemSubirButton(discord.ui.Button):
    def __init__(self, builder: PainelBuilderView, idx: int):
        super().__init__(label="Mover para Cima", style=discord.ButtonStyle.secondary, row=1)
        self.builder = builder
        self.idx = idx

    async def callback(self, interaction: discord.Interaction) -> None:
        blocks = self.builder.cfg["blocks"]
        if self.idx > 0:
            blocks[self.idx - 1], blocks[self.idx] = blocks[self.idx], blocks[self.idx - 1]
        await interaction.response.edit_message(content="Item movido.", view=None)
        await _sync_builder_message(interaction, self.builder)


class _ItemDescerButton(discord.ui.Button):
    def __init__(self, builder: PainelBuilderView, idx: int):
        super().__init__(label="Mover para Baixo", style=discord.ButtonStyle.secondary, row=1)
        self.builder = builder
        self.idx = idx

    async def callback(self, interaction: discord.Interaction) -> None:
        blocks = self.builder.cfg["blocks"]
        if self.idx < len(blocks) - 1:
            blocks[self.idx + 1], blocks[self.idx] = blocks[self.idx], blocks[self.idx + 1]
        await interaction.response.edit_message(content="Item movido.", view=None)
        await _sync_builder_message(interaction, self.builder)


class _ItemApagarButton(discord.ui.Button):
    def __init__(self, builder: PainelBuilderView, idx: int):
        super().__init__(label="Apagar", style=discord.ButtonStyle.danger, row=2)
        self.builder = builder
        self.idx = idx

    async def callback(self, interaction: discord.Interaction) -> None:
        blocks = self.builder.cfg["blocks"]
        if 0 <= self.idx < len(blocks):
            blocks.pop(self.idx)
        await interaction.response.edit_message(content="Item apagado.", view=None)
        await _sync_builder_message(interaction, self.builder)


class _ItemAcoesView(discord.ui.View):
    def __init__(self, builder: PainelBuilderView, idx: int):
        super().__init__(timeout=120)
        self.add_item(_ItemEditarButton(builder, idx))
        self.add_item(_ItemSubirButton(builder, idx))
        self.add_item(_ItemDescerButton(builder, idx))
        self.add_item(_ItemApagarButton(builder, idx))


class _ItensEditarView(discord.ui.View):
    def __init__(self, builder: PainelBuilderView):
        super().__init__(timeout=180)
        self.add_item(_ItemSelect(builder))


async def _abrir_itens_view(interaction: discord.Interaction, builder: PainelBuilderView) -> None:
    view = _ItensEditarView(builder)
    await interaction.response.send_message(
        content="Escolha o item (texto nao entra aqui — usa 'Editar/Remover texto do painel'):",
        view=view, ephemeral=True,
    )


# ===========================================================================
# Gerenciar botoes de cargo — adicionar, editar, remover
# ===========================================================================

class _BotaoModal(discord.ui.Modal, title="Botao de Cargo"):
    nome = discord.ui.TextInput(label="Nome do botao (ex: cor laranja)", max_length=80, required=True)
    emoji = discord.ui.TextInput(
        label="Emoji (opcional, unicode ou custom)", max_length=60, required=False,
        placeholder="Ex: \U0001f947  ou  <:nome:123456789012345678>",
    )
    estilo = discord.ui.TextInput(
        label="Estilo: azul / cinza / verde / vermelho", max_length=10, required=False, default="cinza",
    )

    def __init__(self, builder: PainelBuilderView, role: discord.Role, *, nome_antigo: str | None = None):
        super().__init__()
        self.builder = builder
        self.role = role
        self.nome_antigo = nome_antigo
        if nome_antigo is not None:
            dados = builder.cfg["cargos_botoes"][nome_antigo]
            self.nome.default = nome_antigo.replace("_", " ")
            self.emoji.default = dados.get("emoji") or ""
            self.estilo.default = _ESTILOS_REVERSO.get(dados.get("style", 2), "cinza")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        chave = _slugify(self.nome.value)
        estilo_txt = (self.estilo.value or "cinza").strip().lower()
        style = _ESTILOS.get(estilo_txt, 2)

        if self.nome_antigo is not None and self.nome_antigo != chave:
            self.builder.cfg["cargos_botoes"].pop(self.nome_antigo, None)

        self.builder.cfg.setdefault("cargos_botoes", {})[chave] = {
            "role_id": self.role.id,
            "emoji": self.emoji.value.strip() or None,
            "style": style,
        }
        await _sync_builder_message(interaction, self.builder)


class _BotaoAdicionarRoleSelect(discord.ui.RoleSelect):
    def __init__(self, builder: PainelBuilderView):
        super().__init__(placeholder="Escolha o cargo para o novo botao...", row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_BotaoModal(self.builder, self.values[0]))


class _BotaoEditarSelect(discord.ui.Select):
    def __init__(self, builder: PainelBuilderView):
        self.builder = builder
        cargos = builder.cfg.get("cargos_botoes", {})
        options = [
            discord.SelectOption(label=nome.replace("_", " ").title(), value=nome, description=f"role_id: {dados['role_id']}")
            for nome, dados in cargos.items()
        ]
        if not options:
            options = [discord.SelectOption(label="Nenhum botao configurado", value="_none")]
        super().__init__(placeholder="Editar botao existente...", options=options, disabled=(not cargos), row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.values[0] == "_none":
            await interaction.response.defer()
            return
        nome = self.values[0]
        dados = self.builder.cfg["cargos_botoes"][nome]
        guild = self.builder.guild
        role = guild.get_role(dados["role_id"])
        if role is None:
            await interaction.response.send_message(embed=_info_embed("O cargo desse botao ja nao existe."), ephemeral=True)
            return
        await interaction.response.send_modal(_BotaoModal(self.builder, role, nome_antigo=nome))


class _BotaoRemoverSelect(discord.ui.Select):
    def __init__(self, builder: PainelBuilderView):
        self.builder = builder
        cargos = builder.cfg.get("cargos_botoes", {})
        options = [
            discord.SelectOption(label=nome.replace("_", " ").title(), value=nome)
            for nome in cargos.keys()
        ]
        if not options:
            options = [discord.SelectOption(label="Nenhum botao configurado", value="_none")]
        super().__init__(placeholder="Remover botao...", options=options, disabled=(not cargos), row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.values[0] == "_none":
            await interaction.response.defer()
            return
        self.builder.cfg["cargos_botoes"].pop(self.values[0], None)
        await interaction.response.edit_message(content="Botao removido.", view=None)
        await _sync_builder_message(interaction, self.builder)


class _BotoesGerenciarView(discord.ui.View):
    def __init__(self, builder: PainelBuilderView):
        super().__init__(timeout=180)
        self.add_item(_BotaoAdicionarRoleSelect(builder))
        self.add_item(_BotaoEditarSelect(builder))
        self.add_item(_BotaoRemoverSelect(builder))


async def _abrir_botoes_view(interaction: discord.Interaction, builder: PainelBuilderView) -> None:
    view = _BotoesGerenciarView(builder)
    await interaction.response.send_message(
        embed=_info_embed(
            "Escolhe um cargo para adicionar um novo botao, ou usa os selects abaixo "
            "para editar/remover um botao ja existente.",
            title="Gerenciar botoes de cargo",
        ),
        view=view,
        ephemeral=True,
    )


# ===========================================================================
# Definir cor do painel
# ===========================================================================

class _CorModal(discord.ui.Modal, title="Definir cor do painel"):
    hex_color = discord.ui.TextInput(label="Cor em hexadecimal (sem #)", placeholder="Ex: 5865F2", max_length=7, required=True)

    def __init__(self, builder: PainelBuilderView):
        super().__init__()
        self.builder = builder
        self.hex_color.default = f"{builder.cfg.get('color', 0x5865F2):06X}"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            await interaction.response.send_message(embed=_info_embed("Cor invalida."), ephemeral=True)
            return
        self.builder.cfg["color"] = color
        await _sync_builder_message(interaction, self.builder)


# ===========================================================================
# Enviar Painel / Cancelar
# ===========================================================================

class _EnviarPainelButton(discord.ui.Button):
    def __init__(self, builder: PainelBuilderView):
        super().__init__(label="Enviar Painel", style=discord.ButtonStyle.success, row=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        guild = self.builder.guild
        cfg = _cfg(self.builder.bot, guild.id)
        cfg["texto"] = self.builder.cfg["texto"]
        cfg["blocks"] = self.builder.cfg["blocks"]
        cfg["cargos_botoes"] = self.builder.cfg["cargos_botoes"]
        cfg["color"] = self.builder.cfg["color"]
        await _save(self.builder.bot, guild.id)

        payload = _painel_payload(cfg)
        try:
            data = await _enviar_mensagem_canal(self.builder.bot, self.builder.channel.id, payload)
        except discord.HTTPException:
            await interaction.followup.send(embed=_info_embed("Nao foi possivel enviar o painel."), ephemeral=True)
            return

        if data and data.get("id"):
            cfg.setdefault("paineis", {})[str(data["id"])] = self.builder.channel.id
            await _save(self.builder.bot, guild.id)

        await interaction.followup.send(
            embed=_info_embed(f"Painel enviado em {self.builder.channel.mention}!"), ephemeral=True
        )


class _CancelarButton(discord.ui.Button):
    def __init__(self, builder: PainelBuilderView):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.danger, row=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        if self.builder.message_id:
            try:
                msg = await self.builder.channel.fetch_message(self.builder.message_id)
                await msg.delete()
            except discord.HTTPException:
                pass


# ===========================================================================
# Cog — !color (info / criar / editar / listar / deletar paineis)
# ===========================================================================

class NickColorCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # -----------------------------------------------------------------
    # !color                       -> painel de ajuda (V2)
    # !color #canal                -> abre o construtor ao vivo (ephemeral)
    # !color edit <ID>              -> re-sincroniza um painel ja publicado
    # !color list                   -> lista os paineis criados
    # !color delete <ID>            -> apaga um painel
    # -----------------------------------------------------------------
    @commands.command(name="color")
    @commands.guild_only()
    async def color(self, ctx: commands.Context, arg: str | None = None, arg2: str | None = None) -> None:
        guild = ctx.guild

        if arg is None:
            payload = _info_panel_v2_payload()
            await _enviar_mensagem_canal(self.bot, ctx.channel.id, payload)
            return

        acao = arg.lower()

        if acao == "list":
            cfg = _cfg(self.bot, guild.id)
            await ctx.reply(embed=_build_lista_paineis_embed(guild, cfg))
            return

        if acao == "edit":
            if not ctx.author.guild_permissions.manage_roles:
                await ctx.reply(embed=_info_embed("Precisas de permissao `Gerenciar Cargos` para editar paineis."))
                return
            if arg2 is None or not arg2.isdigit():
                await ctx.reply(embed=_info_embed("Usa: `!color edit <ID>`"))
                return
            await self._editar_painel(ctx, arg2)
            return

        if acao == "delete":
            if not ctx.author.guild_permissions.manage_roles:
                await ctx.reply(embed=_info_embed("Precisas de permissao `Gerenciar Cargos` para deletar paineis."))
                return
            if arg2 is None or not arg2.isdigit():
                await ctx.reply(embed=_info_embed("Usa: `!color delete <ID>`"))
                return
            await self._deletar_painel(ctx, arg2)
            return

        # Se chegou aqui, o argumento deveria ser um canal (#canal ou ID)
        if not ctx.author.guild_permissions.manage_roles:
            await ctx.reply(embed=_info_embed("Precisas de permissao `Gerenciar Cargos` para criar paineis."))
            return

        try:
            canal = await commands.TextChannelConverter().convert(ctx, arg)
        except commands.BadArgument:
            await ctx.reply(
                embed=_info_embed(
                    "Argumento invalido. Usa `!color #canal` para criar um painel, "
                    "`!color edit <ID>`, `!color list` ou `!color delete <ID>`."
                )
            )
            return

        await self._abrir_construtor(ctx, canal)

    async def _abrir_construtor(self, ctx: commands.Context, canal: discord.TextChannel) -> None:
        builder = PainelBuilderView(self.bot, ctx.guild, canal, ctx.author.id)

        # Comandos de prefixo nao suportam mensagens ephemeral nativas — a
        # mensagem do construtor e enviada normalmente no canal onde o
        # comando foi usado, e so quem invocou o comando pode interagir com
        # os seus componentes (ver PainelBuilderView._check).
        payload = _painel_payload(builder.cfg, builder)
        data = await _enviar_mensagem_canal(self.bot, ctx.channel.id, payload)
        if data and data.get("id"):
            builder.message_id = int(data["id"])
            try:
                self.bot._connection.store_view(builder, builder.message_id)
            except Exception:
                pass

    async def _editar_painel(self, ctx: commands.Context, message_id: str) -> None:
        guild = ctx.guild
        cfg = _cfg(self.bot, guild.id)
        channel_id = cfg.get("paineis", {}).get(message_id)
        if channel_id is None:
            await ctx.reply(embed=_info_embed("Painel nao encontrado. Confere o ID com `!color list`."))
            return

        canal = guild.get_channel(channel_id)
        if canal is None:
            await ctx.reply(embed=_info_embed("O canal desse painel ja nao existe."))
            return

        payload = _painel_payload(cfg)
        try:
            route = Route(
                "PATCH", "/channels/{channel_id}/messages/{message_id}",
                channel_id=canal.id, message_id=int(message_id),
            )
            await self.bot.http.request(route, json=payload)
        except discord.HTTPException:
            await ctx.reply(embed=_info_embed("Nao foi possivel atualizar a mensagem do painel."))
            return

        await ctx.reply(embed=_info_embed(f"Painel `{message_id}` atualizado com o conteudo atual."))

    async def _deletar_painel(self, ctx: commands.Context, message_id: str) -> None:
        guild = ctx.guild
        cfg = _cfg(self.bot, guild.id)
        channel_id = cfg.get("paineis", {}).pop(message_id, None)
        if channel_id is None:
            await ctx.reply(embed=_info_embed("Painel nao encontrado. Confere o ID com `!color list`."))
            return
        await _save(self.bot, guild.id)

        canal = guild.get_channel(channel_id)
        if canal is not None:
            try:
                msg = await canal.fetch_message(int(message_id))
                await msg.delete()
            except discord.HTTPException:
                pass

        await ctx.reply(embed=_info_embed(f"Painel `{message_id}` deletado."))

    # -----------------------------------------------------------------
    # Clique nos botoes de cargo de um painel ja publicado
    # -----------------------------------------------------------------
    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = interaction.data.get("custom_id", "") if interaction.data else ""
        if not custom_id.startswith("nickcolor_pick:"):
            return

        guild = interaction.guild
        member = interaction.user
        nome = custom_id.split(":", 1)[1]

        cfg = _cfg(self.bot, guild.id)
        dados = cfg.get("cargos_botoes", {}).get(nome)
        if dados is None:
            await interaction.response.send_message(embed=_info_embed("Esse botao ja nao existe."), ephemeral=True)
            return

        role = guild.get_role(dados["role_id"])
        if role is None:
            await interaction.response.send_message(embed=_info_embed("Esse cargo de cor ja nao existe."), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        if role in member.roles:
            try:
                await member.remove_roles(role, reason="Nick Color - removido via painel")
            except discord.HTTPException:
                await interaction.followup.send(embed=_info_embed("Nao foi possivel remover a cor."), ephemeral=True)
                return
            await interaction.followup.send(embed=_info_embed(f"Cor **{nome}** removida."), ephemeral=True)
            return

        cores_role_ids = {d["role_id"] for d in cfg.get("cargos_botoes", {}).values()}
        outras_cores = [r for r in member.roles if r.id in cores_role_ids and r.id != role.id]

        try:
            if outras_cores:
                await member.remove_roles(*outras_cores, reason="Nick Color - trocar cor")
            await member.add_roles(role, reason="Nick Color - definir cor via painel")
        except discord.HTTPException:
            await interaction.followup.send(embed=_info_embed("Nao foi possivel atribuir a cor."), ephemeral=True)
            return

        await interaction.followup.send(embed=_info_embed(f"A tua cor de nick agora e **{nome}**!"), ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(NickColorCog(bot))
    log.info(
        "config_nick_color (v3 - sync via _editar_mensagem_canal, sem webhook followup) carregado com sucesso."
    )