"""
tellonym_interactions.py — Botões, Modal e Embeds para os cards do Tellonym
========================================================================================
Este módulo constrói a camada de interação do Discord por cima do
twitter_renderer.py, SEM alterar nada desse ficheiro:

    * CardView        → view persistente com 2 botões:
                           - "Comentar"     (abre o CommentModal)
                           - "Comentários"  (mostra os comentários num embed efémero)
    * CommentModal     → modal com título "Adicionar comentário", onde o
                          utilizador escreve o texto do comentário.
    * send_tellonym_card(...) → função de conveniência que envia o card (já
                          com os botões) e guarda os dados originais para
                          poderes voltar a renderizar a imagem mais tarde.
    * success_embed / error_embed / info_embed → helpers para garantir que
                          TODAS as respostas do bot (confirmações, erros,
                          avisos) são sempre enviadas como discord.Embed, e
                          nunca como texto simples.

REGRA DE EMOJIS: em todo o sistema não se usam emojis, exceto nos dois botões
do card (isto porque os botões do Discord só aceitam texto OU emoji — sem
suporte a ícones personalizados), onde são permitidos por pedido explícito.

────────────────────────────────────────────────────────────────────────────
INTEGRAÇÃO NO tellonym.py (ou noutro módulo que envie os cards):

    from tellonym_interactions import send_tellonym_card
    from twitter_renderer import TwitterCardData, TaggedUser

    data = TwitterCardData(
        display_name=sender.display_name,
        username=sender.name,
        avatar_url=str(sender.display_avatar.url),
        text="Te amo bb",
    )
    await send_tellonym_card(canal, data)

────────────────────────────────────────────────────────────────────────────
IMPORTANTE — REGISTO DA VIEW PERSISTENTE:

Os botões usam custom_id fixos (não dependem do message_id), por isso
continuam a funcionar mesmo depois do bot reiniciar — MAS só se a view for
registada no arranque. Adiciona isto ao on_ready do teu bot:

    from tellonym_interactions import CardView
    bot.add_view(CardView())

Sem este passo, os botões aparecem na mensagem mas deixam de responder
("Esta interação falhou") depois de o bot reiniciar, ou nem chegam a
aparecer se a mensagem foi enviada sem `view=CardView()` anexada.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import discord

try:
    from .twitter_renderer import (
        Comment,
        TwitterCardData,
        TwitterRenderError,
        card_data_store,
        comment_store,
        render_tweet_card,
        render_tweet_card_with_comment_count,
    )
except (ImportError, ValueError):
    from twitter_renderer import (
        Comment,
        TwitterCardData,
        TwitterRenderError,
        card_data_store,
        comment_store,
        render_tweet_card,
        render_tweet_card_with_comment_count,
    )

log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# EMBEDS PADRONIZADOS — nenhuma resposta do bot deve ser texto simples
# ─────────────────────────────────────────────────────────────────────────────

def success_embed(title: str, description: str = "") -> discord.Embed:
    return discord.Embed(title=title, description=description, color=discord.Color.from_rgb(255, 255, 255))


def error_embed(title: str, description: str = "") -> discord.Embed:
    return discord.Embed(title=title, description=description, color=discord.Color.from_rgb(255, 255, 255))


def info_embed(title: str, description: str = "") -> discord.Embed:
    return discord.Embed(title=title, description=description, color=discord.Color.from_rgb(255, 255, 255))


# ─────────────────────────────────────────────────────────────────────────────
# MODAL — "Adicionar comentário"
# ─────────────────────────────────────────────────────────────────────────────

class CommentModal(discord.ui.Modal, title="Adicionar comentário"):
    """
    Modal aberto ao clicar no botão "Comentar". Guarda o comentário,
    regenera a imagem do card com a contagem atualizada e edita a mensagem
    original, e por fim confirma ao utilizador com um embed efémero.
    """

    comentario = discord.ui.TextInput(
        label="O teu comentário",
        style=discord.TextStyle.paragraph,
        placeholder="Escreve aqui o teu comentário...",
        max_length=1000,
        required=True,
    )

    def __init__(self, message: discord.Message) -> None:
        super().__init__()
        self._message = message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        comment = Comment(
            author=str(interaction.user),
            text=str(self.comentario),
            author_id=interaction.user.id,
        )
        await comment_store.add_comment(self._message.id, comment)

        card_data = await card_data_store.load(self._message.id)
        if card_data is None:
            embed = error_embed(
                "<a:9897verified:1481022137858002984> | Seu comentário foi publicado!",
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        try:
            new_file = await render_tweet_card_with_comment_count(card_data, self._message.id)
            await self._message.edit(attachments=[new_file])
            await card_data_store.save(self._message.id, card_data)
        except TwitterRenderError as exc:
            log.exception("Falha ao regenerar o card depois do comentário.")
            embed = error_embed(
                "Comentário guardado, mas houve um erro ao atualizar a imagem",
                str(exc),
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        embed = success_embed(
            "Comentário adicionado",
            "O teu comentário foi registado com sucesso.",
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Erro no CommentModal.")
        embed = error_embed("Erro ao processar o comentário", str(error))
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)


# ─────────────────────────────────────────────────────────────────────────────
# VIEW — botões "Comentar" e "Comentários"
# ─────────────────────────────────────────────────────────────────────────────

class CardView(discord.ui.View):
    """
    View persistente (timeout=None, custom_id fixo) anexada a cada card do
    Tellonym enviado pelo bot. Tem de ser registada com bot.add_view(CardView())
    no on_ready para os botões continuarem a funcionar após reiniciar o bot.
    """

    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(
        emoji="<:comment:1523101011978223807>",
        style=discord.ButtonStyle.secondary,
        custom_id="tellonym_comment_btn",
    )
    async def comment_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.message is None:
            embed = error_embed("Erro", "Não foi possível identificar a mensagem original.")
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return
        await interaction.response.send_modal(CommentModal(interaction.message))

    @discord.ui.button(
        emoji="<:comment1:1523101058199453756>",
        style=discord.ButtonStyle.secondary,
        custom_id="tellonym_view_comments_btn",
    )
    async def view_comments_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.message is None:
            embed = error_embed("Erro", "Não foi possível identificar a mensagem original.")
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        comments = await comment_store.get_comments(interaction.message.id)

        if not comments:
            embed = info_embed("Comentários", "Ainda não há comentários nesta ficha.")
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        embed = info_embed(f"<:8msg:1516194359568240760> Comentários ({len(comments)})")
        for comment in comments[-25:]:
            if comment.author_id is not None:
                author_display = f"<@{comment.author_id}>"
            else:
                # Comentários antigos, guardados antes de existir author_id.
                author_display = comment.author
            unix_ts = int(comment.timestamp.timestamp())
            embed.add_field(
                name="\u200b",
                value=f"{author_display}: {comment.text[:900] or '-'} <t:{unix_ts}:R>",
                inline=False,
            )

        footer_text = interaction.guild.name if interaction.guild else None
        if footer_text and len(comments) > 25:
            footer_text += " • A mostrar os últimos 25 comentários"
        if footer_text:
            icon_url = (
                interaction.guild.icon.url
                if interaction.guild and interaction.guild.icon
                else None
            )
            embed.set_footer(text=footer_text, icon_url=icon_url)
        embed.timestamp = datetime.now(timezone.utc)

        await interaction.response.send_message(embed=embed, ephemeral=True)


# ─────────────────────────────────────────────────────────────────────────────
# FUNÇÃO DE CONVENIÊNCIA — enviar um card já com os botões configurados
# ─────────────────────────────────────────────────────────────────────────────

async def send_tellonym_card(
    channel: discord.abc.Messageable,
    data: TwitterCardData,
    *,
    content: str | None = None,
) -> discord.Message:
    """
    Renderiza e envia um novo card do Tellonym com a CardView (botões
    "Comentar" / "Comentários") já anexada, e guarda os dados originais do
    card no CardDataStore para permitir regenerar a imagem quando chegarem
    novos comentários.

    Usa esta função em vez de render_tweet_card(...) + channel.send(...)
    sempre que quiseres os botões interativos no card.
    """
    file = await render_tweet_card(data)
    view = CardView()
    message = await channel.send(content=content, file=file, view=view)
    await card_data_store.save(message.id, data)
    return message