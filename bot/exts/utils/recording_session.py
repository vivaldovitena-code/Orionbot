"""
Núcleo de gravação de voz - versão Pycord.

Diferente do discord.py "puro", o Pycord já implementa nativamente a
recepção de áudio (RTP, descriptografia - inclusive DAVE/E2EE na medida do
que a própria lib suporta - e decodificação Opus) através do sistema de
``Sinks`` (``VoiceClient.start_recording`` / ``stop_recording``). Por isso
este módulo NÃO reimplementa nada disso manualmente - só orquestra o ciclo
de vida da gravação por cima da API oficial, ficando muito mais simples e
confiável.

Uma diferença de modelo importante em relação à tentativa anterior: os
Sinks do Pycord gravam uma **faixa separada por usuário** (``sink.audio_data``
é um dict ``user_id -> AudioData``), não uma mixagem única. É o mesmo modelo
que o Craig usa internamente (faixas por pessoa; a mixagem, quando existe,
é feita depois, em pós-processamento).

``RecordingSession`` é o equivalente à classe ``Recording`` do Craig:
máquina de estados, reconexão automática, avisos de silêncio/latência/deafen.
Não há banco de dados, webapp de monitoramento ao vivo, upload pra Drive nem
sistema de "rewards"/tiers pagos - isso é infraestrutura específica do Craig,
deixada de fora conforme solicitado.
"""

from __future__ import annotations

import asyncio
import enum
import logging
import time
from typing import Any, Awaitable, Callable, Optional

import discord

log = logging.getLogger(__name__)


# ── Constantes de comportamento (equivalentes às do Craig) ─────────────────

MAX_LATENCY_WARNING_MS = 500
SILENCE_CHECK_INTERVAL_S = 60
SILENCE_WARNING_AFTER_MINUTES = 5
RECONNECT_ATTEMPTS = 3
RECONNECT_WAIT_S = 0.5
HEALTH_CHECK_INTERVAL_S = 3.0


class RecordingState(enum.Enum):
    IDLE = enum.auto()
    CONNECTING = enum.auto()
    RECONNECTING = enum.auto()
    RECORDING = enum.auto()
    ERROR = enum.auto()
    ENDED = enum.auto()


class WarningState(enum.Enum):
    DEAFENED = enum.auto()
    MOVED = enum.auto()
    SILENT = enum.auto()


class RecordingSession:
    """
    Orquestra o ciclo de vida de uma gravação feita com o sistema de Sinks
    nativo do Pycord: conecta, inicia a gravação, monitora a saúde da
    conexão (latência, silêncio, deafen), tenta reconectar automaticamente
    em caso de queda, e chama ``on_finished`` quando a gravação termina
    (seja por comando de stop, timeout, ou desconexão).

    Esta classe NÃO processa nem envia o arquivo de áudio final - quem faz
    isso é o callback ``on_finished`` fornecido pelo Cog, que tem acesso ao
    contexto (canal de destino, config do servidor, etc.).
    """

    def __init__(
        self,
        bot: Any,
        guild: discord.Guild,
        channel: discord.abc.Connectable,
        sink_factory: Callable[[], Any],
        *,
        target_user_id: int | None = None,
        activity_callback: Optional[Callable[[str], Awaitable[None]]] = None,
        on_finished: Optional[Callable[[Optional[BaseException]], Awaitable[None]]] = None,
    ) -> None:
        self.bot = bot
        self.guild = guild
        self.channel = channel
        self.sink_factory = sink_factory
        self.target_user_id = target_user_id

        self._activity_callback = activity_callback
        self._on_finished = on_finished

        self.state: RecordingState = RecordingState.IDLE
        self.warning_state: WarningState | None = None
        self.state_description: str | None = None

        self.vc: discord.VoiceClient | None = None
        self.sink: Any = None
        self.start_time: float = 0.0
        self.active = False
        self.activity_log: list[str] = []

        self._health_task: asyncio.Task | None = None
        self._usage_task: asyncio.Task | None = None
        self.timeout_task: asyncio.Task | None = None

        self._last_bytes_written = 0
        self.used_minutes = 0
        self.unused_minutes = 0
        self.silence_warned = False
        self.latency_warned = False

        self._finalized = False
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---- ciclo de vida ----

    async def start(self) -> bool:
        self._loop = asyncio.get_running_loop()
        self.state = RecordingState.CONNECTING
        try:
            await self.connect()
        except Exception:
            log.exception("Falha ao conectar para gravação em %s", getattr(self.channel, "id", "?"))
            self.state = RecordingState.ERROR
            self.state_description = "Falha ao conectar ao canal de voz. Tente novamente."
            await self.stop(internal=True)
            return False

        self.start_time = time.time()
        self.active = True
        self.state = RecordingState.RECORDING

        self._health_task = self.bot.loop.create_task(self._health_monitor())
        self._usage_task = self.bot.loop.create_task(self._usage_monitor())
        return True

    async def connect(self) -> None:
        existing = discord.utils.get(self.bot.voice_clients, guild=self.guild)

        if existing and getattr(existing, "recording", False):
            try:
                existing.stop_recording()
            except Exception:
                pass
            # Dá um instante pro callback de "finished" anterior (se houver)
            # rodar antes de começarmos uma nova gravação em cima do mesmo vc.
            await asyncio.sleep(0.2)

        if existing is None:
            vc = await self.channel.connect()
        else:
            vc = existing
            if vc.channel.id != self.channel.id:
                await vc.move_to(self.channel)

        self.vc = vc
        self.sink = self.sink_factory()

        self.vc.start_recording(self.sink, self._on_pycord_finished)

    async def retry_connect(self) -> None:
        self.state = RecordingState.RECONNECTING
        for attempt in range(1, RECONNECT_ATTEMPTS + 1):
            await self.push_activity(f"🔄 Tentando reconectar (tentativa {attempt}/{RECONNECT_ATTEMPTS})...")
            await asyncio.sleep(RECONNECT_WAIT_S)
            try:
                await self.connect()
                self.state = RecordingState.RECORDING
                await self.push_activity("✅ Reconectado.")
                return
            except Exception as e:
                log.warning("Gravador: tentativa de reconexão %d falhou: %s", attempt, e)

        await self.push_activity("❌ Não consegui reconectar após 3 tentativas.")
        self.state_description = (
            "⚠️ Não consegui reconectar ao canal de voz depois de 3 tentativas. "
            "Reinicie a gravação; se persistir, tente trocar a região de voz do canal."
        )
        await self.stop()

    async def stop(self, internal: bool = False) -> None:
        """Para a gravação. Isso aciona o callback de 'finished' do Pycord
        (``_on_pycord_finished`` -> ``on_finished``), que é quem de fato
        processa e envia o áudio - essa função só encerra o monitoramento
        e pede pro Pycord parar de gravar."""
        if not self.active and self.state not in (RecordingState.CONNECTING, RecordingState.RECONNECTING):
            return
        self.active = False

        if self._health_task:
            self._health_task.cancel()
        if self._usage_task:
            self._usage_task.cancel()

        if not internal:
            self.state = RecordingState.ENDED

        if self.vc and getattr(self.vc, "recording", False):
            try:
                self.vc.stop_recording()
            except Exception:
                log.exception("Gravador: erro ao parar a gravação do Pycord")

    async def disconnect_voice(self) -> None:
        """Desconecta de fato do canal de voz. Chamado pelo Cog depois de
        processar/enviar o áudio."""
        if self.vc:
            try:
                await self.vc.disconnect()
            except Exception:
                log.exception("Gravador: erro ao desconectar do canal de voz")

    # ---- callback do Pycord quando a gravação termina ----

    async def _on_pycord_finished(self, *args: Any) -> None:
        """
        Callback chamado pelo Pycord quando ``stop_recording()`` termina de
        processar. A assinatura mudou entre versões do Pycord (2.6:
        ``(sink, channel, *args)`` | 2.7+: só ``(exception,)``), então
        aceitamos qualquer coisa e só extraímos uma exceção se houver uma.
        """
        if self._finalized:
            return
        self._finalized = True

        exception: BaseException | None = None
        for a in args:
            if isinstance(a, BaseException):
                exception = a
                break

        if exception:
            log.warning("Gravador: sink terminou com uma exceção: %s", exception)

        if self._on_finished:
            try:
                await self._on_finished(exception)
            except Exception:
                log.exception("Gravador: erro ao processar o callback on_finished")

    # ---- monitoramento de saúde da conexão ----

    async def _health_monitor(self) -> None:
        try:
            was_connected = True
            while self.active:
                await asyncio.sleep(HEALTH_CHECK_INTERVAL_S)
                if not self.active or not self.vc:
                    continue

                is_connected = self.vc.is_connected()
                if was_connected and not is_connected and self.state == RecordingState.RECORDING:
                    await self.push_activity("⚠️ Conexão de voz caiu, tentando reconectar...")
                    await self.retry_connect()
                was_connected = is_connected

                try:
                    latency_s = self.vc.latency
                    if latency_s is not None and latency_s != float("inf"):
                        await self._check_latency(latency_s * 1000)
                except Exception:
                    pass
        except asyncio.CancelledError:
            pass

    async def _check_latency(self, latency_ms: float) -> None:
        if latency_ms > MAX_LATENCY_WARNING_MS and not self.latency_warned:
            self.latency_warned = True
            await self.push_activity(
                f"⚠️ Latência alta no servidor de voz: {latency_ms:.0f}ms — isso pode causar falhas na gravação."
            )

    # ---- monitoramento de silêncio / uso ----

    def _bytes_written_so_far(self) -> int:
        """Soma quantos bytes já foram escritos em todas as faixas por
        usuário do Sink atual - usado só pra detectar se algo novo está
        chegando (silêncio vs. atividade), não pro conteúdo em si."""
        if not self.sink or not getattr(self.sink, "audio_data", None):
            return 0
        total = 0
        for audio in self.sink.audio_data.values():
            try:
                total += audio.file.tell()
            except Exception:
                pass
        return total

    async def _usage_monitor(self) -> None:
        try:
            while self.active:
                await asyncio.sleep(SILENCE_CHECK_INTERVAL_S)
                if not self.active or not self.vc:
                    continue

                bytes_now = self._bytes_written_so_far()
                if bytes_now != self._last_bytes_written:
                    self._last_bytes_written = bytes_now
                    self.used_minutes += 1
                    self.unused_minutes = 0
                    continue

                self.unused_minutes += 1
                if self.used_minutes == 0:
                    self.state_description = "⚠️ Nenhum áudio foi recebido de ninguém até agora!"
                    await self.push_activity(
                        "⚠️ Não recebi nenhum áudio nessa gravação. Tente trocar a região de voz do "
                        "canal se esse problema persistir."
                    )
                    await self.stop()
                    return
                elif self.unused_minutes == SILENCE_WARNING_AFTER_MINUTES and not self.silence_warned:
                    self.silence_warned = True
                    self.warning_state = WarningState.SILENT
                    await self.push_activity(
                        "🔇 Não ouço nada há alguns minutos. Lembre de parar a gravação se já "
                        "terminou! Se estiver numa pausa, ignore este aviso."
                    )
        except asyncio.CancelledError:
            pass

    # ---- eventos externos (chamados pelo Cog) ----

    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        """Chamado pelo Cog (listener global de on_voice_state_update) quando
        o próprio bot muda de estado de voz - usado pra detectar deafen."""
        if member.id != self.bot.user.id:
            return

        if after.deaf and not before.deaf:
            self.warning_state = WarningState.DEAFENED
            self.state_description = "O bot foi ensurdecido! Tire o mudo/surdo dele para continuar gravando."
            await self.push_activity("🔇 Fui ensurdecido (self-deaf)! A gravação não vai captar áudio assim.")
        elif not after.deaf and before.deaf and self.warning_state == WarningState.DEAFENED:
            self.warning_state = None
            self.state_description = None
            await self.push_activity("🔊 Voltei a ouvir (undeafened).")

        if after.channel and before.channel and after.channel.id != before.channel.id:
            self.warning_state = WarningState.MOVED
            await self.push_activity(f"↔️ Fui movido para outro canal: {after.channel.mention}")

    # ---- atividade ----

    async def push_activity(self, text: str) -> None:
        elapsed = time.time() - self.start_time if self.start_time else 0
        minutes, seconds = divmod(int(elapsed), 60)
        entry = f"`{minutes:02d}:{seconds:02d}` {text}"
        self.activity_log.append(entry)
        log.info("Gravador [%s]: %s", getattr(self.channel, "id", "?"), text)
        if self._activity_callback:
            try:
                await self._activity_callback(text)
            except Exception:
                log.exception("Gravador: erro ao chamar activity_callback")
