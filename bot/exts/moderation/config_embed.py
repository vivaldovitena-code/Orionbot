"""
config_embed_builder.py - Criador de Embeds (OrionBot)

Funciona apenas via comando (sem menu principal no painel geral):
  !embed <#canal>              -> inicia a criacao de uma embed nova
  !embed editar <id_mensagem>  -> edita uma embed ja enviada pelo bot

O comando "editar" so procura a mensagem no MESMO canal onde o comando foi
executado (limitacao intencional para evitar varrer o servidor inteiro).

O painel mostra a propria embed sendo construida como preview ao vivo — a
mensagem e atualizada automaticamente sempre que titulo, descricao, cor,
imagens, extras ou botoes sao alterados.

--------------------------------------------------------------------------
CORRECAO (resposta dos botoes):
Os componentes de botao do Discord (discord.ui.Button) so guardam label,
estilo, emoji e custom_id — NAO guardam o texto/URL de resposta configurado
pelo usuario. Por isso, antes, o listener `on_interaction` reconstruia os
botoes a partir da propria mensagem do Discord e nunca tinha acesso a
resposta real, caindo sempre no texto generico "Voce clicou em ...".

A correcao adiciona um pequeno armazenamento em JSON (arquivo
`embed_buttons_data.json`, ao lado deste script) que guarda, por ID de
mensagem, a lista completa de ButtonData (label, tipo, cor, emoji e
resposta). Esse armazenamento e:
  - salvo sempre que uma embed com botoes e enviada ou atualizada;
  - lido pelo listener `on_interaction` para responder com o conteudo
    exato configurado (texto ou embed);
  - lido por `!embed editar` para recuperar os botoes com a resposta
    original, em vez de tentar adivinhar a partir da mensagem do Discord.
--------------------------------------------------------------------------
"""
from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

import discord
from discord.components import Button as _RawButton
from discord.ext import commands

from bot.utils.bot_permissions import can_use_action

# ---------------------------------------------------------------------------
# Registro no menu (nao usado como painel de configuracao, apenas metadados)
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Criador de Embeds",
    "description": "Cria e edita embeds personalizadas via comando, com preview ao vivo.",
}

_COR_PADRAO = 0x2F3136

_NAMED_COLORS = {
    "vermelho": 0xED4245, "red": 0xED4245,
    "verde": 0x57F287, "green": 0x57F287,
    "azul": 0x5865F2, "blue": 0x5865F2,
    "amarelo": 0xFEE75C, "yellow": 0xFEE75C,
    "roxo": 0xEB459E, "purple": 0xEB459E,
    "branco": 0xFFFFFF, "white": 0xFFFFFF,
    "preto": 0x23272A, "black": 0x23272A,
    "laranja": 0xE67E22, "orange": 0xE67E22,
    "cinza": 0x99AAB5, "gray": 0x99AAB5, "grey": 0x99AAB5,
}


# ---------------------------------------------------------------------------
# Enums e Dataclasses para Botões
# ---------------------------------------------------------------------------

class ButtonType(Enum):
    TEXT = "texto"
    EMBED = "embed"
    LINK = "link"


class ButtonColor(Enum):
    PRIMARY = ("Primario", discord.ButtonStyle.primary)
    SECONDARY = ("Secundario", discord.ButtonStyle.secondary)
    SUCCESS = ("Sucesso", discord.ButtonStyle.success)
    DANGER = ("Perigo", discord.ButtonStyle.danger)
    LINK = ("Link", discord.ButtonStyle.link)

    def __init__(self, label, style):
        self.label = label
        self.style = style


@dataclass
class ButtonData:
    label: str = ""
    type: ButtonType = ButtonType.TEXT
    color: ButtonColor = ButtonColor.PRIMARY
    emoji: Optional[str] = None
    response: Optional[str] = None


# ---------------------------------------------------------------------------
# Persistencia dos dados dos botoes (por ID de mensagem)
# ---------------------------------------------------------------------------
# Isto e o que faltava: sem isso, a resposta configurada pelo usuario se
# perdia assim que o painel de criacao era fechado, pois o Discord nao
# devolve esse dado nos componentes da mensagem.

_BUTTON_DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "embed_buttons_data.json")


def _load_all_button_data() -> dict[str, list[dict[str, Any]]]:
    if not os.path.exists(_BUTTON_DATA_FILE):
        return {}
    try:
        with open(_BUTTON_DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _save_all_button_data(data: dict[str, list[dict[str, Any]]]) -> None:
    try:
        with open(_BUTTON_DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _save_message_buttons(message_id: int, buttons: list[ButtonData]) -> None:
    data = _load_all_button_data()
    data[str(message_id)] = [
        {
            "label": b.label,
            "type": b.type.value,
            "color": b.color.name,
            "emoji": b.emoji,
            "response": b.response,
        }
        for b in buttons
    ]
    _save_all_button_data(data)


def _load_message_buttons(message_id: int) -> list[ButtonData]:
    data = _load_all_button_data()
    raw = data.get(str(message_id), [])
    result: list[ButtonData] = []
    for item in raw:
        try:
            btn_type = ButtonType(item["type"])
            btn_color = ButtonColor[item["color"]]
        except (KeyError, ValueError):
            continue
        result.append(ButtonData(
            label=item.get("label", ""),
            type=btn_type,
            color=btn_color,
            emoji=item.get("emoji"),
            response=item.get("response"),
        ))
    return result


def _delete_message_buttons(message_id: int) -> None:
    data = _load_all_button_data()
    if str(message_id) in data:
        del data[str(message_id)]
        _save_all_button_data(data)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_channel(guild: discord.Guild, text: str) -> Optional[discord.TextChannel]:
    text = text.strip().lstrip("<#").rstrip(">")
    try:
        ch = guild.get_channel(int(text))
        return ch if isinstance(ch, discord.TextChannel) else None
    except (ValueError, AttributeError):
        return None


def _parse_color(text: str) -> int | None:
    t = text.strip().lower().lstrip("#")
    if t in _NAMED_COLORS:
        return _NAMED_COLORS[t]
    try:
        if len(t) == 3:
            t = "".join(ch * 2 for ch in t)
        if len(t) == 6:
            return int(t, 16)
    except ValueError:
        pass
    return None


async def _wait_for_text(bot: Any, interaction: discord.Interaction, timeout: int = 60) -> Optional[str]:
    """Espera uma mensagem de texto do autor da interacao no mesmo canal.
    Apaga a mensagem apos ler. Devolve None em caso de timeout (ja avisado)."""

    def check(m: discord.Message) -> bool:
        return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

    try:
        msg = await bot.wait_for("message", check=check, timeout=timeout)
    except asyncio.TimeoutError:
        try:
            await interaction.followup.send("Tempo esgotado. Nenhuma alteracao foi feita.", ephemeral=True)
        except discord.HTTPException:
            pass
        return None

    try:
        await msg.delete()
    except discord.HTTPException:
        pass

    return msg.content.strip()


# ---------------------------------------------------------------------------
# Estado da embed sendo construida
# ---------------------------------------------------------------------------

class EmbedSession:
    def __init__(self, channel: discord.TextChannel, owner_id: int, editing_message_id: int | None = None) -> None:
        self.channel = channel
        self.owner_id = owner_id
        self.editing_message_id = editing_message_id

        self.title: str | None = None
        self.description: str | None = None
        self.color: int | None = None

        self.thumbnail_url: str | None = None
        self.image_url: str | None = None

        self.footer_text: str | None = None
        self.footer_icon: str | None = None
        self.author_name: str | None = None
        self.author_icon: str | None = None

        self.buttons: list[ButtonData] = []


def _build_final_embed(session: EmbedSession) -> discord.Embed:
    embed = discord.Embed(
        title=session.title,
        description=session.description,
        color=session.color if session.color is not None else _COR_PADRAO,
    )
    if session.thumbnail_url:
        embed.set_thumbnail(url=session.thumbnail_url)
    if session.image_url:
        embed.set_image(url=session.image_url)
    if session.footer_text:
        embed.set_footer(text=session.footer_text, icon_url=session.footer_icon)
    if session.author_name:
        embed.set_author(name=session.author_name, icon_url=session.author_icon)
    return embed


def _build_preview_embed(session: EmbedSession) -> discord.Embed:
    embed = _build_final_embed(session)
    if not (session.title or session.description or session.image_url or session.thumbnail_url):
        embed.description = "*Nenhum conteudo definido ainda. Use o menu abaixo para configurar.*"
    return embed


def _build_button_view(session: EmbedSession, message_id: int | None = None) -> discord.ui.View | None:
    if not session.buttons:
        return None
    view = discord.ui.View(timeout=None)
    for i, btn in enumerate(session.buttons):
        if btn.type == ButtonType.LINK:
            view.add_item(
                discord.ui.Button(
                    label=btn.label,
                    url=btn.response,
                    style=discord.ButtonStyle.link,
                    emoji=btn.emoji,
                )
            )
        else:
            custom_id = f"embedbtn:{message_id or 0}:{i}"
            view.add_item(
                discord.ui.Button(
                    label=btn.label,
                    style=btn.color.style,
                    emoji=btn.emoji,
                    custom_id=custom_id,
                )
            )
    return view


def _embed_tem_conteudo(session: EmbedSession) -> bool:
    return bool(session.title or session.description or session.image_url or session.thumbnail_url)


def _parse_embed_response(texto: str) -> discord.Embed:
    """Converte o formato 'Titulo | Descricao | Cor(opcional)' configurado
    para um botao do tipo EMBED na embed que sera exibida ao clicar."""
    partes = (texto or "").split("|")
    titulo = partes[0].strip() if len(partes) > 0 else ""
    descricao = partes[1].strip() if len(partes) > 1 else ""
    cor_texto = partes[2].strip() if len(partes) > 2 else ""

    cor = _parse_color(cor_texto) if cor_texto else None

    return discord.Embed(
        title=titulo or None,
        description=descricao or None,
        color=cor if cor is not None else _COR_PADRAO,
    )


# ---------------------------------------------------------------------------
# Base que corrige o timeout "silencioso" das views
# ---------------------------------------------------------------------------
# Quando uma discord.ui.View expira, ela simplesmente para de escutar
# interacoes — os botoes continuam visiveis e "clicaveis" na mensagem, mas
# qualquer clique gera o aviso 'View interaction referencing unknown
# view ... Discarding' nos logs e falha silenciosamente para o usuario
# (Discord mostra "Esta interacao falhou"). Esta base desativa os botoes
# na mensagem do painel assim que a view expira, dando feedback claro.

class _SessionView(discord.ui.View):
    def __init__(self, main_view: Any, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.main_view = main_view

    def activate(self) -> None:
        """Marca esta instancia como a view atualmente exibida no painel.
        Chamar sempre que esta view for passada para
        interaction.response.edit_message (ou seja, sempre que ela passa
        a ser o que esta visivel na mensagem do painel)."""
        self.main_view.active_view = self

    async def on_timeout(self) -> None:
        # Se o usuario ja navegou para outro menu, esta instancia nao esta
        # mais visivel na mensagem — nao ha nada para desativar aqui.
        if getattr(self.main_view, "active_view", None) is not self:
            return

        for item in self.children:
            item.disabled = True

        panel = getattr(self.main_view, "panel_message", None)
        if panel is None:
            return
        try:
            await panel.edit(
                content="⏰ Este painel expirou por inatividade. Use o comando novamente.",
                view=self,
            )
        except discord.HTTPException:
            pass


# ---------------------------------------------------------------------------
# View principal do painel (select + Enviar/Visualizar/Cancelar)
# ---------------------------------------------------------------------------

class EmbedMainView(_SessionView):
    def __init__(self, bot: Any, session: EmbedSession) -> None:
        super().__init__(main_view=self, timeout=600)
        self.bot = bot
        self.session = session
        self.panel_message: discord.Message | None = None
        self.active_view: discord.ui.View = self
        self._montar_menu_principal()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.session.owner_id:
            await interaction.response.send_message(
                "Voce nao pode interagir com este painel.", ephemeral=True
            )
            return False
        return True

    def _montar_menu_principal(self) -> None:
        self.clear_items()
        select = discord.ui.Select(
            placeholder="Selecione o que deseja configurar",
            options=[
                discord.SelectOption(label="Configurar Embed", value="embed", description="Titulo, descricao, cor, etc."),
                discord.SelectOption(label="Configurar Imagens", value="imagens", description="Thumbnail e imagem principal"),
                discord.SelectOption(label="Configurar Extras", value="extras", description="Footer, author, etc."),
                discord.SelectOption(label="Gerenciar Botoes", value="botoes", description="Adicionar, editar ou remover botoes"),
                discord.SelectOption(label="Enviar Embed", value="enviar", description="Finalizar e enviar a embed"),
            ],
            row=0,
        )
        select.callback = self._on_main_select
        self.add_item(select)
        self._add_action_buttons()

    def _voltar_ao_menu_principal(self) -> None:
        self._montar_menu_principal()

    def _add_action_buttons(self) -> None:
        enviar_btn = discord.ui.Button(label="Enviar Embed", style=discord.ButtonStyle.success, row=1)
        enviar_btn.callback = self._on_enviar_click
        self.add_item(enviar_btn)

        visualizar_btn = discord.ui.Button(label="Visualizar", style=discord.ButtonStyle.secondary, row=1)
        visualizar_btn.callback = self._on_visualizar_click
        self.add_item(visualizar_btn)

        cancelar_btn = discord.ui.Button(label="Cancelar", style=discord.ButtonStyle.danger, row=1)
        cancelar_btn.callback = self._on_cancelar_click
        self.add_item(cancelar_btn)

    async def _on_main_select(self, interaction: discord.Interaction) -> None:
        value = interaction.data["values"][0]  # type: ignore[index]
        if value == "enviar":
            await self._finalizar(interaction)
            return

        submenu_map = {
            "embed": _EmbedConteudoSelect,
            "imagens": _EmbedImagensSelect,
            "extras": _EmbedExtrasSelect,
            "botoes": _EmbedBotoesManager,
        }
        self.clear_items()
        self.add_item(submenu_map[value](self))
        self._add_action_buttons()
        await interaction.response.edit_message(view=self)

    async def _on_enviar_click(self, interaction: discord.Interaction) -> None:
        await self._finalizar(interaction)

    async def _on_visualizar_click(self, interaction: discord.Interaction) -> None:
        preview = _build_preview_embed(self.session)
        view = _build_button_view(self.session)
        await interaction.response.send_message(embed=preview, view=view, ephemeral=True)

    async def _on_cancelar_click(self, interaction: discord.Interaction) -> None:
        for item in self.children:
            item.disabled = True
        try:
            await interaction.response.edit_message(
                content="❌ Criacao de embed cancelada.", embed=None, view=self
            )
        except discord.HTTPException:
            pass
        self.stop()

    async def _refresh_preview(self) -> None:
        embed = _build_preview_embed(self.session)
        if self.panel_message:
            try:
                await self.panel_message.edit(embed=embed, view=self)
            except discord.HTTPException:
                pass

    async def _finalizar(self, interaction: discord.Interaction) -> None:
        session = self.session

        if not _embed_tem_conteudo(session):
            await interaction.response.send_message(
                "A embed precisa ter pelo menos titulo, descricao ou uma imagem definida antes de enviar.",
                ephemeral=True,
            )
            return

        final_embed = _build_final_embed(session)

        await interaction.response.defer()

        try:
            if session.editing_message_id:
                target_msg = await session.channel.fetch_message(session.editing_message_id)
                final_view = _build_button_view(session, target_msg.id)
                await target_msg.edit(embed=final_embed, view=final_view)
                acao_txt = "atualizada"
                final_message_id = target_msg.id
            else:
                final_view = _build_button_view(session)
                sent_msg = await session.channel.send(embed=final_embed, view=final_view)
                if session.buttons:
                    updated_view = _build_button_view(session, sent_msg.id)
                    await sent_msg.edit(view=updated_view)
                acao_txt = "enviada"
                final_message_id = sent_msg.id
        except discord.HTTPException as exc:
            await interaction.followup.send(f"Nao foi possivel enviar a embed: {exc}", ephemeral=True)
            return

        # CORRECAO: persiste os dados completos dos botoes (com a resposta
        # configurada) associados ao ID final da mensagem, para que o
        # listener on_interaction consiga recupera-los depois.
        if session.buttons:
            _save_message_buttons(final_message_id, session.buttons)
        else:
            _delete_message_buttons(final_message_id)

        for item in self.children:
            item.disabled = True
        if self.panel_message:
            try:
                await self.panel_message.edit(
                    content=f"✅ Embed {acao_txt} com sucesso em {session.channel.mention}.",
                    embed=None,
                    view=self,
                )
            except discord.HTTPException:
                pass
        self.stop()


# ---------------------------------------------------------------------------
# Submenus existentes (Embed, Imagens, Extras)
# ---------------------------------------------------------------------------

class _EmbedConteudoSelect(discord.ui.Select):
    def __init__(self, parent: EmbedMainView) -> None:
        self.parent_view = parent
        super().__init__(
            placeholder="Configurar conteudo da embed",
            options=[
                discord.SelectOption(label="Definir Titulo", value="titulo"),
                discord.SelectOption(label="Definir Descricao", value="descricao"),
                discord.SelectOption(label="Definir Cor", value="cor"),
                discord.SelectOption(label="Voltar", value="voltar", emoji="◀️"),
            ],
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        value = self.values[0]
        if value == "voltar":
            self.parent_view._voltar_ao_menu_principal()
            await interaction.response.edit_message(view=self.parent_view)
            return

        prompts = {
            "titulo": "Envie no chat o **titulo** da embed (max. 256 caracteres). Envie `cancelar` para abortar.",
            "descricao": "Envie no chat a **descricao** da embed (max. 4000 caracteres). Envie `cancelar` para abortar.",
            "cor": (
                "Envie no chat a **cor** da embed. Pode ser um HEX (`#5865F2` ou `5865F2`) ou um "
                "nome conhecido (`azul`, `vermelho`, `verde`, `amarelo`, `roxo`, `branco`, `preto`, "
                "`laranja`, `cinza`). Envie `cancelar` para abortar."
            ),
        }
        await interaction.response.send_message(prompts[value], ephemeral=True)

        texto = await _wait_for_text(self.parent_view.bot, interaction)
        if texto is None:
            return
        if texto.lower() == "cancelar":
            await interaction.followup.send("Operacao cancelada.", ephemeral=True)
            return

        session = self.parent_view.session
        if value == "titulo":
            session.title = texto[:256]
        elif value == "descricao":
            session.description = texto[:4000]
        elif value == "cor":
            cor = _parse_color(texto)
            if cor is None:
                await interaction.followup.send(
                    "Cor invalida. Use um HEX (#RRGGBB) ou um nome de cor conhecido.", ephemeral=True
                )
                return
            session.color = cor

        await interaction.followup.send("Atualizado com sucesso!", ephemeral=True)
        await self.parent_view._refresh_preview()


class _EmbedImagensSelect(discord.ui.Select):
    def __init__(self, parent: EmbedMainView) -> None:
        self.parent_view = parent
        super().__init__(
            placeholder="Configurar imagens",
            options=[
                discord.SelectOption(label="Definir Thumbnail", value="thumb"),
                discord.SelectOption(label="Definir Imagem Principal", value="imagem"),
                discord.SelectOption(label="Remover Thumbnail", value="rem_thumb"),
                discord.SelectOption(label="Remover Imagem", value="rem_imagem"),
                discord.SelectOption(label="Voltar", value="voltar", emoji="◀️"),
            ],
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        value = self.values[0]
        session = self.parent_view.session

        if value == "voltar":
            self.parent_view._voltar_ao_menu_principal()
            await interaction.response.edit_message(view=self.parent_view)
            return

        if value == "rem_thumb":
            session.thumbnail_url = None
            await interaction.response.send_message("Thumbnail removida.", ephemeral=True)
            await self.parent_view._refresh_preview()
            return

        if value == "rem_imagem":
            session.image_url = None
            await interaction.response.send_message("Imagem principal removida.", ephemeral=True)
            await self.parent_view._refresh_preview()
            return

        campo = "thumbnail" if value == "thumb" else "imagem principal"
        await interaction.response.send_message(
            f"Envie no chat o **link direto** da {campo} (precisa comecar com http:// ou https://). "
            "Envie `cancelar` para abortar.",
            ephemeral=True,
        )
        texto = await _wait_for_text(self.parent_view.bot, interaction)
        if texto is None:
            return
        if texto.lower() == "cancelar":
            await interaction.followup.send("Operacao cancelada.", ephemeral=True)
            return
        if not texto.startswith(("http://", "https://")):
            await interaction.followup.send("Link invalido. Precisa comecar com http:// ou https://.", ephemeral=True)
            return

        if value == "thumb":
            session.thumbnail_url = texto
        else:
            session.image_url = texto

        await interaction.followup.send("Atualizado com sucesso!", ephemeral=True)
        await self.parent_view._refresh_preview()


class _EmbedExtrasSelect(discord.ui.Select):
    def __init__(self, parent: EmbedMainView) -> None:
        self.parent_view = parent
        super().__init__(
            placeholder="Configurar extras da embed",
            options=[
                discord.SelectOption(label="Definir Footer", value="footer"),
                discord.SelectOption(label="Definir Author", value="author"),
                discord.SelectOption(label="Remover Footer", value="rem_footer"),
                discord.SelectOption(label="Remover Author", value="rem_author"),
                discord.SelectOption(label="Voltar", value="voltar", emoji="◀️"),
            ],
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        value = self.values[0]
        session = self.parent_view.session

        if value == "voltar":
            self.parent_view._voltar_ao_menu_principal()
            await interaction.response.edit_message(view=self.parent_view)
            return

        if value == "rem_footer":
            session.footer_text = None
            session.footer_icon = None
            await interaction.response.send_message("Footer removido.", ephemeral=True)
            await self.parent_view._refresh_preview()
            return

        if value == "rem_author":
            session.author_name = None
            session.author_icon = None
            await interaction.response.send_message("Author removido.", ephemeral=True)
            await self.parent_view._refresh_preview()
            return

        campo = "footer" if value == "footer" else "author"
        await interaction.response.send_message(
            f"Envie no chat o texto do **{campo}**. Se quiser adicionar um icone, coloque o link "
            f"logo apos um `|` (ex: `Meu Texto | https://exemplo.com/icone.png`). "
            "Envie `cancelar` para abortar.",
            ephemeral=True,
        )
        texto = await _wait_for_text(self.parent_view.bot, interaction)
        if texto is None:
            return
        if texto.lower() == "cancelar":
            await interaction.followup.send("Operacao cancelada.", ephemeral=True)
            return

        if "|" in texto:
            nome, icone = texto.split("|", 1)
            nome = nome.strip()
            icone = icone.strip()
            if not icone.startswith(("http://", "https://")):
                icone = None
        else:
            nome = texto.strip()
            icone = None

        if value == "footer":
            session.footer_text = nome[:2048]
            session.footer_icon = icone
        else:
            session.author_name = nome[:256]
            session.author_icon = icone

        await interaction.followup.send("Atualizado com sucesso!", ephemeral=True)
        await self.parent_view._refresh_preview()


# =============================================================================
# GERENCIAMENTO DE BOTÕES — Reescrito para evitar warnings e seguir os prints
# =============================================================================

class _EmbedBotoesManager(discord.ui.Select):
    """Select que leva ao painel de gerenciamento de botões."""
    def __init__(self, parent: EmbedMainView) -> None:
        self.parent_view = parent
        super().__init__(
            placeholder="Gerenciar botoes",
            options=[
                discord.SelectOption(label="Abrir Gerenciador de Botoes", value="abrir", description="Adicionar, editar ou remover botoes"),
                discord.SelectOption(label="Voltar", value="voltar", emoji="◀️"),
            ],
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        value = self.values[0]
        if value == "voltar":
            self.parent_view._voltar_ao_menu_principal()
            self.parent_view.activate()
            await interaction.response.edit_message(view=self.parent_view)
            return

        view = _BotoesManageView(self.parent_view.bot, self.parent_view.session, self.parent_view)
        view.activate()
        embed = view._build_manage_embed()
        await interaction.response.edit_message(embed=embed, view=view)


class _BotoesManageView(_SessionView):
    """
    Painel "Gerenciar Botões da Embed"
    """
    def __init__(self, bot: Any, session: EmbedSession, main_view: EmbedMainView) -> None:
        super().__init__(main_view=main_view, timeout=600)
        self.bot = bot
        self.session = session
        self._build_items()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.session.owner_id:
            await interaction.response.send_message("Voce nao pode interagir com este painel.", ephemeral=True)
            return False
        return True

    def _build_manage_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="Gerenciar Botoes da Embed",
            color=_COR_PADRAO,
        )
        embed.add_field(
            name=f"Botoes atuais: {len(self.session.buttons)}/15",
            value="Use os botoes abaixo para gerenciar.",
            inline=False,
        )
        if self.session.buttons:
            lista = "\n".join(
                f"{i+1}. {b.emoji or ''} **{b.label}** `[{b.color.label} | {b.type.value.upper()}]`"
                for i, b in enumerate(self.session.buttons)
            )
            embed.add_field(name="Lista de botoes:", value=lista, inline=False)
        else:
            embed.add_field(name="Lista de botoes:", value="*Nenhum botao adicionado ainda.*", inline=False)

        embed.add_field(
            name="Como funciona:",
            value=(
                "• Clique em **Adicionar Botao** para criar novos\n"
                "• Maximo de 15 botoes permitidos\n"
                "• Os botoes sao organizados em fileiras de 5\n\n"
                "Os botoes aparecerao na embed final exatamente como estao organizados aqui!"
            ),
            inline=False,
        )
        return embed

    def _build_items(self) -> None:
        self.clear_items()

        # Preview dos botões atuais (máx 5 por row)
        for i, btn in enumerate(self.session.buttons):
            row_idx = 0 if i < 5 else 1 if i < 10 else 2
            if btn.type == ButtonType.LINK:
                b = discord.ui.Button(
                    label=btn.label,
                    url=btn.response,
                    style=discord.ButtonStyle.link,
                    emoji=btn.emoji,
                    row=row_idx,
                )
            else:
                b = discord.ui.Button(
                    label=btn.label,
                    style=btn.color.style,
                    emoji=btn.emoji,
                    disabled=True,
                    row=row_idx,
                )
            self.add_item(b)

        add_btn = discord.ui.Button(label="Adicionar Botao", style=discord.ButtonStyle.success, row=3)
        add_btn.callback = self._on_add
        self.add_item(add_btn)

        back_btn = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.secondary, row=3)
        back_btn.callback = self._on_back
        self.add_item(back_btn)

    async def _on_add(self, interaction: discord.Interaction) -> None:
        if len(self.session.buttons) >= 15:
            await interaction.response.send_message("Limite de 15 botoes atingido.", ephemeral=True)
            return
        view = _CriarBotaoView(self.bot, self.session, self.main_view, self)
        view.activate()
        embed = view._build_config_embed()
        await interaction.response.edit_message(embed=embed, view=view)

    async def _on_back(self, interaction: discord.Interaction) -> None:
        self.main_view._voltar_ao_menu_principal()
        self.main_view.activate()
        preview = _build_preview_embed(self.session)
        await interaction.response.edit_message(embed=preview, view=self.main_view)


class _CriarBotaoView(_SessionView):
    """
    Painel "Criar/Editar Botão"
    """
    def __init__(self, bot: Any, session: EmbedSession, main_view: EmbedMainView,
                 manage_view: _BotoesManageView, editing_index: int = -1) -> None:
        super().__init__(main_view=main_view, timeout=600)
        self.bot = bot
        self.session = session
        self.manage_view = manage_view
        self.editing_index = editing_index

        if editing_index >= 0:
            btn = session.buttons[editing_index]
            self.temp = ButtonData(
                label=btn.label,
                type=btn.type,
                color=btn.color,
                emoji=btn.emoji,
                response=btn.response,
            )
        else:
            self.temp = ButtonData()

        self._build_items()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.session.owner_id:
            await interaction.response.send_message("Voce nao pode interagir com este painel.", ephemeral=True)
            return False
        return True

    def _build_config_embed(self) -> discord.Embed:
        title = "Editar Botao" if self.editing_index >= 0 else "Criar Novo Botao"
        embed = discord.Embed(title=title, color=_COR_PADRAO)

        label = self.temp.label or "Nao definido"
        tipo = self.temp.type.value.capitalize() if self.temp.type else "Nao definido"
        cor = self.temp.color.label if self.temp.color else "Nao definido"
        emoji = self.temp.emoji or "Nao definido"
        response = self.temp.response or "Nao definido"

        embed.add_field(name="Texto do Botao", value=label, inline=True)
        embed.add_field(name="Tipo", value=tipo, inline=True)
        embed.add_field(name="Cor", value=cor, inline=True)
        embed.add_field(name="Emoji", value=emoji, inline=True)
        embed.add_field(name="Resposta/URL", value=response, inline=True)
        embed.set_footer(text="Configure cada opcao e finalize")
        return embed

    def _build_items(self) -> None:
        self.clear_items()

        btn_texto = discord.ui.Button(label="Texto do Botao", style=discord.ButtonStyle.secondary, row=0)
        btn_texto.callback = self._on_texto
        self.add_item(btn_texto)

        btn_tipo = discord.ui.Button(label="Tipo", style=discord.ButtonStyle.secondary, row=0)
        btn_tipo.callback = self._on_tipo
        self.add_item(btn_tipo)

        btn_cor = discord.ui.Button(label="Cor", style=discord.ButtonStyle.secondary, row=0)
        btn_cor.callback = self._on_cor
        self.add_item(btn_cor)

        btn_emoji = discord.ui.Button(label="Emoji", style=discord.ButtonStyle.secondary, row=0)
        btn_emoji.callback = self._on_emoji
        self.add_item(btn_emoji)

        btn_resp = discord.ui.Button(label="Resposta", style=discord.ButtonStyle.secondary, row=1)
        btn_resp.callback = self._on_resposta
        self.add_item(btn_resp)

        btn_vis = discord.ui.Button(label="Visualizar", style=discord.ButtonStyle.primary, row=1)
        btn_vis.callback = self._on_visualizar
        self.add_item(btn_vis)

        can_finalize = bool(self.temp.label and self.temp.response)
        btn_fin = discord.ui.Button(
            label="Finalizar Botao",
            style=discord.ButtonStyle.success,
            row=2,
            disabled=not can_finalize,
        )
        btn_fin.callback = self._on_finalizar
        self.add_item(btn_fin)

        btn_cancel = discord.ui.Button(label="Cancelar", style=discord.ButtonStyle.danger, row=2)
        btn_cancel.callback = self._on_cancelar
        self.add_item(btn_cancel)

    # ------------------------------------------------------------------
    # Todas as funções que usam _wait_for_text editam a mensagem via
    # interaction.message.edit() e NÃO via response.edit (ja respondida)
    # ------------------------------------------------------------------
    async def _safe_edit_panel(self, interaction: discord.Interaction) -> None:
        """Edita a mensagem do painel sem usar interaction.response (ja respondida)."""
        embed = self._build_config_embed()
        self._build_items()
        try:
            await interaction.message.edit(embed=embed, view=self)
        except discord.HTTPException:
            pass

    async def _on_texto(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            "Envie no chat o **texto do botao** (max. 80 caracteres). Envie `cancelar` para abortar.",
            ephemeral=True,
        )
        texto = await _wait_for_text(self.bot, interaction)
        if texto is None:
            return
        if texto.lower() == "cancelar":
            await interaction.followup.send("Operacao cancelada.", ephemeral=True)
            return
        if len(texto) > 80:
            await interaction.followup.send("Texto muito longo. Maximo 80 caracteres.", ephemeral=True)
            return
        self.temp.label = texto
        await self._safe_edit_panel(interaction)

    async def _on_tipo(self, interaction: discord.Interaction) -> None:
        view = _SelecionarTipoView(self)
        view.activate()
        embed = discord.Embed(
            title="Tipo do Botao",
            description="Selecione o tipo de botao que deseja criar:",
            color=_COR_PADRAO,
        )
        await interaction.response.edit_message(embed=embed, view=view)

    async def _on_cor(self, interaction: discord.Interaction) -> None:
        view = _SelecionarCorView(self)
        view.activate()
        embed = discord.Embed(
            title="Cor do Botao",
            description="Selecione a cor do botao:",
            color=_COR_PADRAO,
        )
        await interaction.response.edit_message(embed=embed, view=view)

    async def _on_emoji(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            "Envie no chat o **emoji** do botao (deixe vazio para remover). Envie `cancelar` para abortar.",
            ephemeral=True,
        )
        texto = await _wait_for_text(self.bot, interaction)
        if texto is None:
            return
        if texto.lower() == "cancelar":
            await interaction.followup.send("Operacao cancelada.", ephemeral=True)
            return
        self.temp.emoji = texto if texto else None
        await self._safe_edit_panel(interaction)

    async def _on_resposta(self, interaction: discord.Interaction) -> None:
        if self.temp.type == ButtonType.LINK:
            prompt = (
                "Envie no chat o **link** do botao (precisa comecar com http:// ou https://). "
                "Envie `cancelar` para abortar."
            )
        elif self.temp.type == ButtonType.TEXT:
            prompt = (
                "Envie no chat o **texto de resposta** que sera enviado quando alguem clicar no botao. "
                "Envie `cancelar` para abortar."
            )
        else:
            prompt = (
                "Envie no chat o **conteudo da embed** que sera exibido. "
                "Formato: `Titulo | Descricao | Cor(opcional)`. "
                "Envie `cancelar` para abortar."
            )

        await interaction.response.send_message(prompt, ephemeral=True)
        texto = await _wait_for_text(self.bot, interaction)
        if texto is None:
            return
        if texto.lower() == "cancelar":
            await interaction.followup.send("Operacao cancelada.", ephemeral=True)
            return

        if self.temp.type == ButtonType.LINK and not texto.startswith(("http://", "https://")):
            await interaction.followup.send("Link invalido. Precisa comecar com http:// ou https://.", ephemeral=True)
            return

        self.temp.response = texto
        await self._safe_edit_panel(interaction)

    async def _on_visualizar(self, interaction: discord.Interaction) -> None:
        """Leva para a tela de visualização do botão (conforme print image(5).png)."""
        if not self.temp.label:
            await interaction.response.send_message("Defina o texto do botao primeiro.", ephemeral=True)
            return

        view = _VisualizarBotaoView(self)
        view.activate()
        embed = view._build_visualizar_embed()
        await interaction.response.edit_message(embed=embed, view=view)

    async def _on_finalizar(self, interaction: discord.Interaction) -> None:
        if self.editing_index >= 0:
            self.session.buttons[self.editing_index] = self.temp
        else:
            self.session.buttons.append(self.temp)

        self.manage_view._build_items()
        self.manage_view.activate()
        embed = self.manage_view._build_manage_embed()
        await interaction.response.edit_message(embed=embed, view=self.manage_view)
        await self.main_view._refresh_preview()

    async def _on_cancelar(self, interaction: discord.Interaction) -> None:
        self.manage_view._build_items()
        self.manage_view.activate()
        embed = self.manage_view._build_manage_embed()
        await interaction.response.edit_message(embed=embed, view=self.manage_view)


class _VisualizarBotaoView(_SessionView):
    """
    Tela "Visualização do Botão" conforme image(5).png
    Mostra resumo das configs + preview real do botão
    """
    def __init__(self, create_view: _CriarBotaoView) -> None:
        super().__init__(main_view=create_view.main_view, timeout=300)
        self.create_view = create_view
        self._build_items()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.create_view.session.owner_id:
            await interaction.response.send_message("Voce nao pode interagir com este painel.", ephemeral=True)
            return False
        return True

    def _build_visualizar_embed(self) -> discord.Embed:
        temp = self.create_view.temp
        embed = discord.Embed(
            title="Visualizacao do Botao",
            color=_COR_PADRAO,
        )
        embed.add_field(
            name="Como ficara:",
            value=(
                f"• **Texto:** {temp.label or 'Nao definido'}\n"
                f"• **Tipo:** {temp.type.value if temp.type else 'Nao definido'}\n"
                f"• **Cor:** {temp.color.label if temp.color else 'Nao definido'}\n"
                f"• **Emoji:** {temp.emoji or 'Nenhum'}\n"
                f"• **Resposta:** {temp.response or 'Nao definido'}"
            ),
            inline=False,
        )
        return embed

    def _build_items(self) -> None:
        self.clear_items()
        temp = self.create_view.temp

        # Preview do botão real
        if temp.label:
            if temp.type == ButtonType.LINK:
                preview = discord.ui.Button(
                    label=temp.label,
                    url=temp.response or "https://discord.com",
                    style=discord.ButtonStyle.link,
                    emoji=temp.emoji,
                    row=0,
                )
            else:
                preview = discord.ui.Button(
                    label=temp.label,
                    style=temp.color.style if temp.color else discord.ButtonStyle.secondary,
                    emoji=temp.emoji,
                    disabled=True,
                    row=0,
                )
            self.add_item(preview)

        # Botão Voltar
        back = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
        back.callback = self._on_voltar
        self.add_item(back)

    async def _on_voltar(self, interaction: discord.Interaction) -> None:
        embed = self.create_view._build_config_embed()
        self.create_view._build_items()
        self.create_view.activate()
        await interaction.response.edit_message(embed=embed, view=self.create_view)


class _SelecionarTipoView(_SessionView):
    def __init__(self, create_view: _CriarBotaoView) -> None:
        super().__init__(main_view=create_view.main_view, timeout=300)
        self.create_view = create_view

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.create_view.session.owner_id:
            await interaction.response.send_message("Voce nao pode interagir com este painel.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Texto", style=discord.ButtonStyle.secondary, row=0)
    async def btn_texto(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.create_view.temp.type = ButtonType.TEXT
        if self.create_view.temp.color == ButtonColor.LINK:
            self.create_view.temp.color = ButtonColor.PRIMARY
        await self._go_back(interaction)

    @discord.ui.button(label="Embed", style=discord.ButtonStyle.secondary, row=0)
    async def btn_embed(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.create_view.temp.type = ButtonType.EMBED
        if self.create_view.temp.color == ButtonColor.LINK:
            self.create_view.temp.color = ButtonColor.PRIMARY
        await self._go_back(interaction)

    @discord.ui.button(label="Link", style=discord.ButtonStyle.secondary, row=0)
    async def btn_link(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.create_view.temp.type = ButtonType.LINK
        self.create_view.temp.color = ButtonColor.LINK
        await self._go_back(interaction)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._go_back(interaction)

    async def _go_back(self, interaction: discord.Interaction) -> None:
        embed = self.create_view._build_config_embed()
        self.create_view._build_items()
        self.create_view.activate()
        await interaction.response.edit_message(embed=embed, view=self.create_view)


class _SelecionarCorView(_SessionView):
    def __init__(self, create_view: _CriarBotaoView) -> None:
        super().__init__(main_view=create_view.main_view, timeout=300)
        self.create_view = create_view

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.create_view.session.owner_id:
            await interaction.response.send_message("Voce nao pode interagir com este painel.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Primario", style=discord.ButtonStyle.primary, row=0)
    async def btn_primario(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.create_view.temp.color = ButtonColor.PRIMARY
        await self._go_back(interaction)

    @discord.ui.button(label="Secundario", style=discord.ButtonStyle.secondary, row=0)
    async def btn_secundario(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.create_view.temp.color = ButtonColor.SECONDARY
        await self._go_back(interaction)

    @discord.ui.button(label="Sucesso", style=discord.ButtonStyle.success, row=0)
    async def btn_sucesso(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.create_view.temp.color = ButtonColor.SUCCESS
        await self._go_back(interaction)

    @discord.ui.button(label="Perigo", style=discord.ButtonStyle.danger, row=1)
    async def btn_perigo(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.create_view.temp.color = ButtonColor.DANGER
        await self._go_back(interaction)

    @discord.ui.button(label="Link", style=discord.ButtonStyle.secondary, row=1, disabled=True)
    async def btn_link(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        pass

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=2)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._go_back(interaction)

    async def _go_back(self, interaction: discord.Interaction) -> None:
        embed = self.create_view._build_config_embed()
        self.create_view._build_items()
        self.create_view.activate()
        await interaction.response.edit_message(embed=embed, view=self.create_view)


# ---------------------------------------------------------------------------
# Cog — comando de entrada
# ---------------------------------------------------------------------------

class EmbedBuilderCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    async def _usage(self, ctx: commands.Context) -> None:
        prefix = ctx.prefix or "!"
        texto = (
            f"{ctx.author.mention}, por favor execute o comando da maneira correta\n\n"
            f"`{prefix}embed <#canal>` - Criar nova embed\n"
            f"`{prefix}embed editar <id_da_mensagem>` - Editar embed existente"
        )
        await ctx.send(texto)

    def _tem_permissao(self, member: discord.Member) -> bool:
        return can_use_action(
            self.bot,
            member.guild.id,
            member,
            "criar_embed",
            default_permissions=("manage_messages",),
        )

    @commands.command(name="embed")
    async def embed_cmd(
        self,
        ctx: commands.Context,
        acao: str | None = None,
        alvo: str | None = None,
    ) -> None:
        if ctx.guild is None:
            await ctx.send("Este comando so pode ser usado num servidor.")
            return

        if not self._tem_permissao(ctx.author):
            await ctx.send(f"{ctx.author.mention}, voce nao tem permissao para usar este comando.")
            return

        if acao is None:
            await self._usage(ctx)
            return

        if acao.lower() == "editar":
            if alvo is None or not alvo.isdigit():
                await self._usage(ctx)
                return
            await self._iniciar_edicao(ctx, int(alvo))
            return

        channel = _parse_channel(ctx.guild, acao)
        if channel is None:
            await self._usage(ctx)
            return

        session = EmbedSession(channel, ctx.author.id)
        await self._abrir_painel(ctx, session)

    async def _iniciar_edicao(self, ctx: commands.Context, message_id: int) -> None:
        try:
            message = await ctx.channel.fetch_message(message_id)
        except discord.NotFound:
            await ctx.send(f"{ctx.author.mention}, mensagem nao encontrada neste canal.")
            return
        except discord.HTTPException:
            await ctx.send(f"{ctx.author.mention}, nao foi possivel buscar essa mensagem.")
            return

        if message.author.id != self.bot.user.id or not message.embeds:
            await ctx.send(f"{ctx.author.mention}, essa mensagem nao e uma embed criada por mim.")
            return

        original = message.embeds[0]
        session = EmbedSession(message.channel, ctx.author.id, editing_message_id=message.id)
        session.title = original.title
        session.description = original.description
        session.color = original.colour.value if original.colour else None
        session.thumbnail_url = original.thumbnail.url if original.thumbnail else None
        session.image_url = original.image.url if original.image else None
        if original.footer:
            session.footer_text = original.footer.text
            session.footer_icon = original.footer.icon_url
        if original.author:
            session.author_name = original.author.name
            session.author_icon = original.author.icon_url

        # CORRECAO: tenta primeiro recuperar os botoes do armazenamento
        # persistente (que tem a resposta/URL real configurada). So cai
        # para a reconstrucao a partir dos componentes brutos (sem
        # resposta) se nao houver dado salvo — por exemplo, embeds
        # criadas antes desta correcao existir.
        stored_buttons = _load_message_buttons(message.id)
        if stored_buttons:
            session.buttons = stored_buttons
        elif message.components:
            for row in message.components:
                for comp in getattr(row, "children", []):
                    if isinstance(comp, _RawButton):
                        if comp.url:
                            session.buttons.append(ButtonData(
                                label=comp.label or "Link",
                                type=ButtonType.LINK,
                                color=ButtonColor.LINK,
                                emoji=str(comp.emoji) if comp.emoji else None,
                                response=comp.url,
                            ))
                        else:
                            style_map = {
                                discord.ButtonStyle.primary: ButtonColor.PRIMARY,
                                discord.ButtonStyle.secondary: ButtonColor.SECONDARY,
                                discord.ButtonStyle.success: ButtonColor.SUCCESS,
                                discord.ButtonStyle.danger: ButtonColor.DANGER,
                            }
                            session.buttons.append(ButtonData(
                                label=comp.label or "Botao",
                                type=ButtonType.TEXT,
                                color=style_map.get(comp.style, ButtonColor.PRIMARY),
                                emoji=str(comp.emoji) if comp.emoji else None,
                                response=None,  # nao temos como recuperar a resposta original aqui
                            ))

        await self._abrir_painel(ctx, session)

    async def _abrir_painel(self, ctx: commands.Context, session: EmbedSession) -> None:
        embed = _build_preview_embed(session)
        view = EmbedMainView(self.bot, session)

        if session.editing_message_id:
            header = f"**Editando embed em: {session.channel.mention}** (ID: `{session.editing_message_id}`)"
        else:
            header = f"**Criando embed para: {session.channel.mention}**"

        msg = await ctx.send(content=header, embed=embed, view=view)
        view.panel_message = msg

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        if not interaction.data or not interaction.data.get("custom_id", "").startswith("embedbtn:"):
            return

        custom_id = interaction.data["custom_id"]
        parts = custom_id.split(":")
        if len(parts) != 3:
            return

        try:
            message_id = int(parts[1])
            btn_index = int(parts[2])
        except ValueError:
            return

        # CORRECAO PRINCIPAL: em vez de reconstruir o botao a partir dos
        # componentes da mensagem (que nao guardam a resposta configurada),
        # carrega os dados completos do armazenamento persistente.
        buttons = _load_message_buttons(message_id)
        if btn_index < 0 or btn_index >= len(buttons):
            await interaction.response.send_message(
                "Nao foi possivel encontrar a configuracao deste botao "
                "(pode ter sido criado antes desta atualizacao).",
                ephemeral=True,
            )
            return

        btn = buttons[btn_index]

        if btn.type == ButtonType.EMBED:
            resp_embed = _parse_embed_response(btn.response or "")
            await interaction.response.send_message(embed=resp_embed, ephemeral=True)
        else:
            # ButtonType.TEXT (botoes LINK nao disparam on_interaction,
            # o Discord abre a URL diretamente)
            texto = btn.response or "*(nenhuma resposta configurada para este botao)*"
            await interaction.response.send_message(texto, ephemeral=True)


async def setup(bot: Any) -> None:
    await bot.add_cog(EmbedBuilderCog(bot))
