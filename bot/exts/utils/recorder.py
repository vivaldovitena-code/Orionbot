from __future__ import annotations

import asyncio
import logging
import time

import discord
from discord.ext import commands

from bot.bot import OrionBot
from .recording_session import RecordingSession, RecordingState, WarningState

log = logging.getLogger(__name__)


# ── Botão Interativo "Ver Membros" ─────────────────────────

class MembersButton(discord.ui.Button):
    def __init__(self, member_ids: set[int]) -> None:
        super().__init__(label="Ver Membros", style=discord.ButtonStyle.secondary)
        self.member_ids = list(member_ids)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.member_ids:
            await interaction.response.send_message("Nenhum membro falou durante a gravação.", ephemeral=True)
            return

        mentions = [f"<@{uid}>" for uid in self.member_ids]
        await interaction.response.send_message(
            f"🎙️ **Membros que falaram na gravação:**\n" + "\n".join(mentions),
            ephemeral=True
        )


# ── Cog de Gravação ────────────────────────────────────────

class Recorder(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot
        # Uma RecordingSession ativa por servidor (guild_id -> RecordingSession)
        self.sessions: dict[int, RecordingSession] = {}

    # ---- permissões ----

    def has_recorder_permission(self, ctx: commands.Context[OrionBot]) -> bool:
        """Verifica se o autor do comando é Admin ou tem algum cargo permitido."""
        if ctx.author.guild_permissions.administrator:
            return True
        config = self.bot.get_config_section(ctx.guild.id, "call_recorder")  # type: ignore[union-attr]
        allowed_roles = config.get("allowed_roles") or []
        if not allowed_roles:
            return False  # Se não houver cargos, apenas Admin pode
        member_role_ids = [role.id for role in ctx.author.roles]  # type: ignore[union-attr]
        return any(rid in allowed_roles for rid in member_role_ids)

    # ---- listener global: detecta deafen/move do próprio bot ----

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        session = self.sessions.get(member.guild.id)
        if session:
            await session.on_voice_state_update(member, before, after)

    # ---- comando: iniciar gravação ----

    @commands.hybrid_command(
        name="gravar",
        description="Grava o áudio do canal de voz (uma faixa por pessoa) ou de um usuário específico."
    )
    async def gravar(self, ctx: commands.Context[OrionBot], usuario: discord.Member | None = None) -> None:
        if ctx.guild is None:
            await ctx.send("Este comando só pode ser usado em servidores.")
            return

        if not self.has_recorder_permission(ctx):
            await ctx.send("Você não tem permissão para usar este comando.", ephemeral=True)
            return

        if not ctx.author.voice or not ctx.author.voice.channel:  # type: ignore[union-attr]
            await ctx.send("Você precisa estar em um canal de voz para usar este comando!")
            return

        channel = ctx.author.voice.channel  # type: ignore[union-attr]

        if ctx.guild.id in self.sessions and self.sessions[ctx.guild.id].active:
            await ctx.send("Já existe uma gravação em andamento neste servidor!")
            return

        target_str = f"do usuário {usuario.mention}" if usuario else "de toda a chamada (uma faixa por pessoa)"

        embed = discord.Embed(
            title=f"{self.bot.user.name} - Gravador",  # type: ignore[union-attr]
            color=0x5865F2,
            timestamp=discord.utils.utcnow()
        )
        embed.description = (
            "🔴 **Gravando Áudio...**\n"
            f"> Canal: {channel.mention}\n"
            f"> Modo: Gravação {target_str}\n"
            f"> Iniciado por: {ctx.author.mention}"
        )
        appearance = self.bot.get_config_section(ctx.guild.id, "appearance")
        avatar_url = appearance.get("avatar_url") or (self.bot.user.display_avatar.url if self.bot.user else None)  # type: ignore[union-attr]
        if avatar_url:
            embed.set_thumbnail(url=avatar_url)

        await ctx.send(embed=embed)

        async def on_activity(text: str) -> None:
            # Cada evento relevante da sessão (reconexão, aviso de silêncio,
            # deafen, latência, etc.) vira uma nova mensagem de status, pra
            # não perder o histórico do que aconteceu durante a gravação.
            try:
                await ctx.send(f"ℹ️ {text}")
            except Exception:
                pass

        def sink_factory():
            # discord.sinks.MP3Sink exige ffmpeg instalado no sistema.
            filters = {}
            if usuario:
                filters["users"] = [usuario.id]
            return discord.sinks.MP3Sink(filters=filters or None)

        session = RecordingSession(
            self.bot,
            ctx.guild,
            channel,
            sink_factory,
            target_user_id=usuario.id if usuario else None,
            activity_callback=on_activity,
            on_finished=lambda exception: self._on_recording_finished(ctx, exception),
        )
        self.sessions[ctx.guild.id] = session

        ok = await session.start()
        if not ok:
            await ctx.send(f"❌ {session.state_description or 'Não foi possível iniciar a gravação.'}")
            del self.sessions[ctx.guild.id]
            return

        # Configura tempo limite automático (lido da config do servidor)
        config = self.bot.get_config_section(ctx.guild.id, "call_recorder")
        max_time = config.get("max_time", 600)

        async def timeout_recording() -> None:
            await asyncio.sleep(max_time)
            if session.active:
                await ctx.send("⏱️ Tempo máximo de gravação atingido!")
                await session.stop()

        session.timeout_task = self.bot.loop.create_task(timeout_recording())

    # ---- comando: parar gravação ----

    @commands.hybrid_command(
        name="stop",
        description="Para a gravação atual e envia o áudio processado."
    )
    async def stop(self, ctx: commands.Context[OrionBot]) -> None:
        if ctx.guild is None:
            return

        if not self.has_recorder_permission(ctx):
            await ctx.send("Você não tem permissão para usar este comando.", ephemeral=True)
            return

        session = self.sessions.get(ctx.guild.id)
        if not session or not session.active:
            await ctx.send("Não há nenhuma gravação em andamento neste servidor!")
            return

        # A finalização (processar e enviar os arquivos) acontece no
        # callback on_finished, disparado pelo próprio Pycord quando
        # stop_recording() termina de processar os dados.
        await session.stop()

    # ---- finalização: chamado pelo callback on_finished da RecordingSession ----

    async def _on_recording_finished(self, ctx: commands.Context[OrionBot], exception) -> None:
        guild_id = ctx.guild.id  # type: ignore[union-attr]
        session = self.sessions.get(guild_id)
        if session is None:
            return

        if getattr(session, "timeout_task", None):
            session.timeout_task.cancel()

        sink = session.sink
        duration = int(time.time() - session.start_time) if session.start_time else 0
        minutes, seconds = divmod(duration, 60)
        duration_str = f"{minutes}:{seconds:02d}"

        audio_data = getattr(sink, "audio_data", {}) if sink else {}

        if exception or not audio_data:
            msg = "⚠️ Nenhum áudio foi detectado durante a gravação. O bot não gravou nada."
            if exception:
                msg = f"⚠️ A gravação terminou com um erro: {exception}"
            await ctx.send(msg)
            await session.disconnect_voice()
            self.sessions.pop(guild_id, None)
            return

        status_msg = await ctx.send("⚙️ Processando gravação de áudio... Aguarde.")

        encoding = getattr(sink, "encoding", "mp3")
        recorded_user_ids = set(audio_data.keys())

        def build_files() -> list[discord.File]:
            files = []
            for user_id, audio in audio_data.items():
                try:
                    audio.file.seek(0)
                except Exception:
                    pass
                files.append(discord.File(audio.file, filename=f"{user_id}.{encoding}"))
            return files

        try:
            files = build_files()
        except Exception:
            log.exception("Erro ao montar os arquivos de áudio gravados")
            await status_msg.edit(content="❌ Ocorreu um erro ao preparar os arquivos de áudio gravados.")
            await session.disconnect_voice()
            self.sessions.pop(guild_id, None)
            return

        config = self.bot.get_config_section(guild_id, "call_recorder")  # type: ignore[union-attr]
        channel_id = config.get("channel_id")
        target_channel = ctx.guild.get_channel(channel_id) if channel_id else None  # type: ignore[union-attr]
        if not target_channel:
            target_channel = ctx.channel  # type: ignore[assignment]

        embed = discord.Embed(
            title=f"{self.bot.user.name} - Gravador",  # type: ignore[union-attr]
            color=0x5865F2,
            timestamp=discord.utils.utcnow()
        )
        embed.add_field(name="Status:", value="Gravação Finalizada", inline=False)
        embed.add_field(name="Membros:", value=f"{len(recorded_user_ids)} membros", inline=True)
        embed.add_field(name="Faixas:", value=f"🔊 {len(files)} arquivo(s) .{encoding}", inline=True)
        embed.add_field(name="Tempo Total:", value=duration_str, inline=False)

        if session.warning_state or session.state == RecordingState.ERROR:
            avisos = []
            if session.silence_warned:
                avisos.append("⚠️ Períodos de silêncio detectados")
            if session.latency_warned:
                avisos.append("⚠️ Latência alta detectada")
            if avisos:
                embed.add_field(name="Avisos:", value="\n".join(avisos), inline=False)

        appearance = self.bot.get_config_section(guild_id, "appearance")  # type: ignore[union-attr]
        avatar_url = appearance.get("avatar_url") or (self.bot.user.display_avatar.url if self.bot.user else None)  # type: ignore[union-attr]
        if avatar_url:
            embed.set_thumbnail(url=avatar_url)

        view = discord.ui.View()
        view.add_item(MembersButton(recorded_user_ids))

        try:
            try:
                await self.bot.guild_send(target_channel, embed=embed, files=files, view=view)  # type: ignore[arg-type]
            except TypeError as e:
                if "Cannot mix embed and embeds" in str(e):
                    # Bug conhecido no bot.guild_send() (bot.py): ele sempre
                    # passa embed= E embeds= juntos pro channel.send(), o
                    # que o discord.py/Pycord não permite. Cai pro envio
                    # direto no canal como rede de segurança.
                    log.warning(
                        "Gravador: bot.guild_send() falhou por causa do bug embed/embeds - "
                        "usando envio direto no canal como fallback."
                    )
                    fallback_files = build_files()
                    await target_channel.send(embed=embed, files=fallback_files, view=view)
                else:
                    raise
            await status_msg.delete()
            if target_channel.id != ctx.channel.id:
                await ctx.send(f"✅ Gravação concluída e enviada para {target_channel.mention}!")
        except Exception:
            log.exception("Erro ao enviar embed final")
            await status_msg.edit(content="❌ Falha ao enviar os arquivos gravados para o canal de destino.")
        finally:
            await session.disconnect_voice()
            self.sessions.pop(guild_id, None)


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(Recorder(bot))
