"""
twitter_interactions.py — Botões, Modal e Embeds para os tweets renderizados
========================================================================================
Este módulo constrói a camada de interação do Discord por cima do
twitter_renderer.py, SEM alterar nada desse ficheiro:

    * CardView          → view persistente com 5 botões:
                            - Curtir        (❤️  curte / descurte, atualiza a imagem)
                            - Repostar      (🔁 reposta / desfaz repost, cria notificação)
                            - Comentar      (💬 abre o CommentModal)
                            - Informações   (📊 mostra curtidas / retweets / comentários)
                            - Deletar       (🗑️ apaga o tweet, com confirmação — só o
                                              autor original ou quem tem permissão de
                                              gerir mensagens)
    * CommentModal      → modal onde o utilizador escreve o comentário.
    * ConfirmDeleteView → confirmação ephemeral antes de apagar o tweet.
    * send_tweet_card(...) → função de conveniência que envia o tweet (já com
                            os botões) e guarda os dados originais para poderes
                            voltar a renderizar a imagem mais tarde.
    * success_embed / error_embed / info_embed → helpers para garantir que
                            TODAS as respostas do bot são sempre discord.Embed.

────────────────────────────────────────────────────────────────────────────
INTEGRAÇÃO NO tellonym.py (ou noutro módulo que envie os tweets):

    from X_interactions import send_tweet_card
    from X_renderer import TwitterCardData

    data = TwitterCardData(
        display_name=sender.display_name,
        username=sender.name,
        avatar_url=str(sender.display_avatar.url),
        text="Te amo bb",
        author_id=sender.id,
    )
    await send_tweet_card(canal, data)

────────────────────────────────────────────────────────────────────────────
IMPORTANTE — REGISTO DA VIEW PERSISTENTE:

Os botões usam custom_id fixos (não dependem do message_id), por isso
continuam a funcionar mesmo depois do bot reiniciar — MAS só se a view for
registada no arranque. Adiciona isto ao on_ready do teu bot:

    from X_interactions import CardView
    bot.add_view(CardView())

Sem este passo, os botões aparecem na mensagem mas deixam de responder
("Esta interação falhou") depois de o bot reiniciar.

────────────────────────────────────────────────────────────────────────────
NOTA SOBRE OS EMOJIS DOS BOTÕES:

Os 5 botões usam emojis unicode padrão (❤️ 🔁 💬 📊 🗑️) para não depender de
emojis personalizados que só existem no teu servidor. Se tiveres emojis
personalizados (ex.: <:like:123...>), basta substituir o parâmetro `emoji=`
de cada botão abaixo.

────────────────────────────────────────────────────────────────────────────
NOTA SOBRE O LIMITE DE RETWEETS (adicionado):

  • Um utilizador só pode ter 1 repost ATIVO por tweet — isto já era
    garantido pelo mecanismo de toggle (repost_store.has_reposted): ao
    clicar de novo, ele simplesmente DESFAZ o repost em vez de duplicar.
  • Além disso, agora existe um limite de velocidade (rate limit): no
    máximo 3 ações de repost (dar OU desfazer repost) por utilizador a
    cada 60 segundos, para evitar spam no botão. Isto é controlado por
    _check_repost_rate_limit(), guardado em memória (reinicia com o bot).
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

import discord

try:
    from .X_renderer import (
        Comment,
        TwitterCardData,
        TwitterRenderError,
        card_data_store,
        comment_store,
        like_store,
        purge_tweet_data,
        render_tweet_card,
        render_tweet_card_synced,
        repost_store,
    )
except (ImportError, ValueError):
    from X_renderer import (
        Comment,
        TwitterCardData,
        TwitterRenderError,
        card_data_store,
        comment_store,
        like_store,
        purge_tweet_data,
        render_tweet_card,
        render_tweet_card_synced,
        repost_store,
    )

log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# EMBEDS PADRONIZADOS — nenhuma resposta do bot deve ser texto simples
# ─────────────────────────────────────────────────────────────────────────────

def success_embed(title: str, description: str = "") -> discord.Embed:
    return discord.Embed(title=title, description=description, color=discord.Color.from_rgb(29, 155, 240))


def error_embed(title: str, description: str = "") -> discord.Embed:
    return discord.Embed(title=title, description=description, color=discord.Color.from_rgb(224, 36, 94))


def info_embed(title: str, description: str = "") -> discord.Embed:
    return discord.Embed(title=title, description=description, color=discord.Color.from_rgb(29, 155, 240))


# ─────────────────────────────────────────────────────────────────────────────
# RATE LIMIT DE RETWEETS — máx. 3 ações (dar/desfazer repost) por 60 segundos
# ─────────────────────────────────────────────────────────────────────────────
# Guardado em memória por utilizador. Não é persistido em disco propositadamente
# — é apenas uma proteção anti-spam do botão, não um registo de auditoria.

REPOST_RATE_LIMIT_MAX_ACTIONS = 3
REPOST_RATE_LIMIT_WINDOW_SECONDS = 60

_repost_action_timestamps: dict[int, deque] = defaultdict(deque)


def _check_repost_rate_limit(user_id: int) -> bool:
    """
    Verifica e regista uma nova ação de repost/undo-repost para o utilizador.

    Devolve True se a ação pode prosseguir (e já regista o timestamp desta
    tentativa), ou False se o utilizador já ultrapassou o limite de
    REPOST_RATE_LIMIT_MAX_ACTIONS ações dentro da janela de
    REPOST_RATE_LIMIT_WINDOW_SECONDS segundos — nesse caso a ação NÃO é
    registada e deve ser bloqueada.
    """
    now = time.monotonic()
    timestamps = _repost_action_timestamps[user_id]

    # Remove entradas fora da janela de tempo.
    while timestamps and (now - timestamps[0]) > REPOST_RATE_LIMIT_WINDOW_SECONDS:
        timestamps.popleft()

    if len(timestamps) >= REPOST_RATE_LIMIT_MAX_ACTIONS:
        return False

    timestamps.append(now)
    return True


# ─────────────────────────────────────────────────────────────────────────────
# MODAL — "Adicionar comentário"
# ─────────────────────────────────────────────────────────────────────────────

class CommentModal(discord.ui.Modal, title="Adicionar comentário"):
    """
    Modal aberto ao clicar em "Comentar". Guarda o comentário, regenera a
    imagem do tweet com a contagem atualizada e edita a mensagem original.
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
            embed = success_embed("Comentário adicionado", "O teu comentário foi registado com sucesso.")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        try:
            new_file = await render_tweet_card_synced(card_data, self._message.id)
            await self._message.edit(attachments=[new_file])
            await card_data_store.save(self._message.id, card_data)
        except TwitterRenderError as exc:
            log.exception("Falha ao regenerar o tweet depois do comentário.")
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
# CONFIRMAÇÃO DE DELETE
# ─────────────────────────────────────────────────────────────────────────────

class ConfirmDeleteView(discord.ui.View):
    """View ephemeral de confirmação antes de apagar um tweet definitivamente."""

    def __init__(self, message: discord.Message, requester_id: int) -> None:
        super().__init__(timeout=30)
        self._message = message
        self._requester_id = requester_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self._requester_id:
            await interaction.response.send_message(
                embed=error_embed("Ação não permitida", "Só quem pediu para apagar pode confirmar."),
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Apagar definitivamente", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)

        # Apaga primeiro todas as mensagens de notificação de repost criadas
        # a partir deste tweet, antes de apagar o tweet original.
        reposts = await repost_store.get_all(self._message.id)
        for r in reposts:
            try:
                channel = (
                    interaction.client.get_channel(r["channel_id"])
                    or await interaction.client.fetch_channel(r["channel_id"])
                )
                notif_msg = await channel.fetch_message(r["message_id"])
                await notif_msg.delete()
            except (discord.HTTPException, discord.NotFound):
                pass

        try:
            await self._message.delete()
        except discord.HTTPException as exc:
            embed = error_embed("Erro ao apagar o tweet", str(exc))
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        await purge_tweet_data(self._message.id)

        embed = success_embed(
            "Tweet apagado",
            "O tweet, os reposts e todos os dados associados (curtidas, retweets, comentários) foram removidos.",
        )
        await interaction.followup.send(embed=embed, ephemeral=True)
        self.stop()

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed = info_embed("Cancelado", "O tweet não foi apagado.")
        await interaction.response.edit_message(embed=embed, view=None)
        self.stop()


# ─────────────────────────────────────────────────────────────────────────────
# VIEW — botões Curtir / Repostar / Comentar / Informações / Deletar
# ─────────────────────────────────────────────────────────────────────────────

def _can_delete(interaction: discord.Interaction, card_data: TwitterCardData | None) -> bool:
    member = interaction.user
    if isinstance(member, discord.Member) and member.guild_permissions.manage_messages:
        return True
    if card_data is not None and card_data.author_id is not None and member.id == card_data.author_id:
        return True
    return False


class CardView(discord.ui.View):
    """
    View persistente (timeout=None, custom_id fixo) anexada a cada tweet
    enviado pelo bot. Tem de ser registada com bot.add_view(CardView()) no
    on_ready para os botões continuarem a funcionar após reiniciar o bot.
    """

    def __init__(self) -> None:
        super().__init__(timeout=None)

    # ── Curtir ──────────────────────────────────────────────────────────
    @discord.ui.button(emoji="<:heart:1523436106404728872>", style=discord.ButtonStyle.secondary, custom_id="tweet_like_btn")
    async def like_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.message is None:
            await interaction.response.send_message(embed=error_embed("Erro", "Mensagem original não encontrada."), ephemeral=True)
            return
        await interaction.response.defer()

        message_id = interaction.message.id
        liked_now, _count = await like_store.toggle(message_id, interaction.user.id)

        card_data = await card_data_store.load(message_id)
        if card_data is not None:
            try:
                new_file = await render_tweet_card_synced(card_data, message_id)
                await interaction.message.edit(attachments=[new_file])
                await card_data_store.save(message_id, card_data)
            except TwitterRenderError as exc:
                log.exception("Falha ao regenerar o tweet depois da curtida.")
                await interaction.followup.send(embed=error_embed("Erro ao atualizar a imagem", str(exc)), ephemeral=True)
                return

        # Sem mensagem de confirmação — só a imagem/contagem de curtidas é atualizada.

    # ── Repostar ────────────────────────────────────────────────────────
    @discord.ui.button(emoji="<:retweet:1523436204849234000>", style=discord.ButtonStyle.secondary, custom_id="tweet_repost_btn")
    async def repost_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.message is None:
            await interaction.response.send_message(embed=error_embed("Erro", "Mensagem original não encontrada."), ephemeral=True)
            return

        # ── Rate limit: máx. 3 ações de repost (dar/desfazer) por minuto ──
        # Nota: dar 2x repost no MESMO tweet nunca duplica a contagem — o
        # segundo clique desfaz o repost anterior (ver repost_store.has_reposted
        # mais abaixo). Isto aqui é só uma proteção extra contra spam no botão.
        if not _check_repost_rate_limit(interaction.user.id):
            await interaction.response.send_message(
                embed=error_embed(
                    "Calma lá!",
                    f"Só podes repostar (ou desfazer repost) no máximo "
                    f"{REPOST_RATE_LIMIT_MAX_ACTIONS} vezes por minuto. "
                    "Tenta novamente daqui a instantes.",
                ),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        message = interaction.message
        message_id = message.id

        already = await repost_store.has_reposted(message_id, interaction.user.id)

        if already:
            removed, _count = await repost_store.remove(message_id, interaction.user.id)
            if removed:
                try:
                    channel = interaction.client.get_channel(removed["channel_id"]) or await interaction.client.fetch_channel(removed["channel_id"])
                    notif_msg = await channel.fetch_message(removed["message_id"])
                    await notif_msg.delete()
                except discord.HTTPException:
                    pass

            card_data = await card_data_store.load(message_id)
            if card_data is not None:
                try:
                    new_file = await render_tweet_card_synced(card_data, message_id)
                    await message.edit(attachments=[new_file])
                    await card_data_store.save(message_id, card_data)
                except TwitterRenderError:
                    log.exception("Falha ao regenerar o tweet depois de desfazer o repost.")

            await interaction.followup.send(embed=success_embed("Repost removido", "O teu repost foi desfeito."), ephemeral=True)
            return

        card_data = await card_data_store.load(message_id)
        if card_data is None:
            await interaction.followup.send(embed=error_embed("Erro", "Não foi possível encontrar os dados deste tweet."), ephemeral=True)
            return

        author_display = "Anônimo" if card_data.anonymous else card_data.display_name

        content = f"> {interaction.user.mention} deu Retweet no Tweet de {author_display}."

        jump_view = discord.ui.View()
        jump_view.add_item(discord.ui.Button(label="Confira o Tweet", style=discord.ButtonStyle.link, url=message.jump_url))

        # Reaproveita a imagem original do tweet (mesma renderização, com
        # curtidas/retweets/comentários já embutidos na própria imagem),
        # em vez de montar um embed genérico com campos de texto.
        repost_file: discord.File | None = None
        if message.attachments:
            try:
                repost_file = await message.attachments[0].to_file()
            except discord.HTTPException:
                log.exception("Falha ao copiar a imagem do tweet original para o repost.")

        try:
            if repost_file is not None:
                notif_msg = await message.channel.send(content=content, file=repost_file, view=jump_view)
            else:
                # Fallback: sem anexo original disponível, mostra pelo menos o texto.
                fallback_embed = discord.Embed(
                    description=card_data.text,
                    color=discord.Color.from_rgb(29, 155, 240),
                )
                fallback_embed.set_author(
                    name=card_data.display_name if not card_data.anonymous else "Anônimo",
                    icon_url=None if card_data.anonymous else card_data.avatar_url,
                )
                notif_msg = await message.channel.send(content=content, embed=fallback_embed, view=jump_view)
        except discord.HTTPException as exc:
            await interaction.followup.send(embed=error_embed("Erro ao repostar", str(exc)), ephemeral=True)
            return

        await repost_store.add(message_id, interaction.user.id, message.channel.id, notif_msg.id)

        try:
            new_file = await render_tweet_card_synced(card_data, message_id)
            await message.edit(attachments=[new_file])
            await card_data_store.save(message_id, card_data)
        except TwitterRenderError:
            log.exception("Falha ao regenerar o tweet depois do repost.")

        await interaction.followup.send(embed=success_embed("Repostado", "O tweet foi repostado com sucesso."), ephemeral=True)

    # ── Comentar ────────────────────────────────────────────────────────
    @discord.ui.button(emoji="<:chatbox:1523436167230525470>", style=discord.ButtonStyle.secondary, custom_id="tweet_comment_btn")
    async def comment_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.message is None:
            await interaction.response.send_message(embed=error_embed("Erro", "Mensagem original não encontrada."), ephemeral=True)
            return
        await interaction.response.send_modal(CommentModal(interaction.message))

    # ── Informações (curtidas / retweets / comentários) ─────────────────
    @discord.ui.button(emoji="<:ellipsis:1523442009296343130>", style=discord.ButtonStyle.secondary, custom_id="tweet_info_btn")
    async def info_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.message is None:
            await interaction.response.send_message(embed=error_embed("Erro", "Mensagem original não encontrada."), ephemeral=True)
            return

        message_id = interaction.message.id
        likes = await like_store.count(message_id)
        reposts = await repost_store.count(message_id)
        comments = await comment_store.get_comments(message_id)

        embed = info_embed("Informações do Tweet")
        embed.add_field(name="Curtidas", value=str(likes), inline=True)
        embed.add_field(name="Retweet's", value=str(reposts), inline=True)
        embed.add_field(name="\u200b", value="\u200b", inline=True)

        if not comments:
            embed.add_field(name="Comentários", value="Ainda não há comentários neste tweet.", inline=False)
        else:
            lines = []
            for comment in comments[-25:]:
                if comment.author_id is not None:
                    author_display = f"<@{comment.author_id}>"
                else:
                    author_display = comment.author
                unix_ts = int(comment.timestamp.timestamp())
                lines.append(f"> {author_display}: {comment.text[:300] or '-'} <t:{unix_ts}:R>")
            value = "\n".join(lines)[:1024]
            embed.add_field(name=f"Comentários ({len(comments)})", value=value, inline=False)
            if len(comments) > 25:
                embed.set_footer(text="A mostrar os últimos 25 comentários")

        embed.timestamp = datetime.now(timezone.utc)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ── Deletar ─────────────────────────────────────────────────────────
    @discord.ui.button(emoji="<:trash:1523436585423601725>", style=discord.ButtonStyle.danger, custom_id="tweet_delete_btn")
    async def delete_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.message is None:
            await interaction.response.send_message(embed=error_embed("Erro", "Mensagem original não encontrada."), ephemeral=True)
            return

        card_data = await card_data_store.load(interaction.message.id)
        if not _can_delete(interaction, card_data):
            await interaction.response.send_message(
                embed=error_embed("Sem permissão", "Só o autor original do tweet ou um moderador pode apagá-lo."),
                ephemeral=True,
            )
            return

        embed = info_embed("Apagar tweet?", "Esta ação é permanente e remove também curtidas, retweets e comentários. Tens a certeza?")
        view = ConfirmDeleteView(interaction.message, interaction.user.id)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ─────────────────────────────────────────────────────────────────────────────
# FUNÇÃO DE CONVENIÊNCIA — enviar um tweet já com os botões configurados
# ─────────────────────────────────────────────────────────────────────────────

async def send_tweet_card(
    channel: discord.abc.Messageable,
    data: TwitterCardData,
    *,
    content: str | None = None,
) -> discord.Message:
    """
    Renderiza e envia um novo tweet com a CardView (botões Curtir / Repostar /
    Comentar / Informações / Deletar) já anexada, e guarda os dados originais
    do tweet no CardDataStore para permitir regenerar a imagem quando algo
    mudar (curtida, repost, comentário).

    Usa esta função em vez de render_tweet_card(...) + channel.send(...)
    sempre que quiseres os botões interativos no tweet.
    """
    file = await render_tweet_card(data)
    view = CardView()
    message = await channel.send(content=content, file=file, view=view)
    await card_data_store.save(message.id, data)
    return message