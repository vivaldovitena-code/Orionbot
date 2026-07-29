from __future__ import annotations

import asyncio
import copy
import json
import logging
import random
import struct
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Optional

import aiohttp
import discord
from discord.ext import commands, tasks

try:
    import websocket
except ModuleNotFoundError:  # pragma: no cover - depende do ambiente
    websocket = None

from bot.utils.panels import SectionConfigView, build_section_panel

log = logging.getLogger(__name__)


MENU_INFO = {"name": "Farm call", "description": "Painel visual do sistema de farm call."}

SECTION     = "FarmCall"
TITLE       = "Farm call"
DESCRIPTION = "Configure o painel de farm call (somente interface)."

DEFAULTS: dict = {
    "enabled":             False,
    "staff_role_ids":      [],
    "farmcall_channel_id": None,
    "log_channel_id":      None,
    "server_lock_enabled": False,
    "embed_cfg": {
        "title":            "Farm call",
        "description":      "Deixe contas em call 24/7 (interface de demonstração).",
        "image_url":        "",
        "corner_image_url": "",
        "color":            0xE6007A,
    },
    "accounts": {},
    "sessions": {},
}

_MENU_OPTIONS = [
    ("Configurar conta", "Adiciona sua conta que quer farmar",       "configurar_conta"),
    ("Iniciar FarmCall",  "Seleciona servidor e canal de voz",       "iniciar_farmcall"),
    ("Parar FarmCall",    "Encerra a sessão de farmcall atual",      "parar_farmcall"),
    ("Ver Status",        "Mostra o estado da sua sessão atual",     "ver_status"),
]

_STATUS_ICONS = {
    "Conectada":    "🟢",
    "Desconectada": "⚪",
    "Reconectando": "🟡",
    "Erro":         "🔴",
}


def _iter_auth_header_values(token: str) -> list[str]:
    """Gera valores possíveis de cabeçalho de autorização para tokens de usuário e bot."""
    token = (token or "").strip()
    if not token:
        return []
    if token.startswith("Bot "):
        return [token]
    return [token, f"Bot {token}"]


# ===========================================================================
# CACHE DE DADOS DO USUÁRIO
# ===========================================================================

_user_guilds_cache: dict[str, dict] = {}
_user_voice_channels_cache: dict[str, list] = {}
_token_cache: dict[str, str] = {}


# ===========================================================================
# SELF-BOT VIA WEBSOCKET PURO (SEM discord.py-self)
# ===========================================================================

# Controle de múltiplas contas — impede duplicatas
active_farms: dict[str, "FarmCallConnection"] = {}
active_farms_lock = asyncio.Lock()


class DiscordGatewayClient:
    """Cliente WebSocket puro para Gateway do Discord (self-bot).

    Usa websockets diretamente sem dependência de discord.py-self.
    Simula um navegador Chrome comum.
    """

    GATEWAY_URL = "wss://gateway.discord.gg/?v=9&encoding=json"
    API_BASE = "https://discord.com/api/v9"

    # User-Agent de Chrome Windows (aparência de navegador normal)
    HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept-Encoding": "gzip, deflate, br",
        "Referer": "https://discord.com/",
        "Origin": "https://discord.com",
        "Connection": "keep-alive",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "X-Discord-Locale": "pt-BR",
        "X-Discord-Timezone": "America/Sao_Paulo",
    }

    def __init__(self, token: str):
        self.token = token
        self.ws: Optional[Any] = None
        self.session: Optional[aiohttp.ClientSession] = None
        self._heartbeat_interval: float = 0.0
        self._heartbeat_thread: Optional[threading.Thread] = None
        self._receive_thread: Optional[threading.Thread] = None
        self._sequence: Optional[int] = None
        self._session_id: Optional[str] = None
        self._connected = False
        self._self_user_id: Optional[str] = None
        self._target_guild_id: Optional[str] = None
        self._target_channel_id: Optional[str] = None
        self._target_mute: bool = False
        self._target_deaf: bool = False
        self._rejoin_timer: Optional[threading.Timer] = None
        self._rejoin_pending = False
        self._error: Optional[str] = None
        self._guilds: list[dict] = []
        self._user = None
        self._ready_event = asyncio.Event()
        self._shutdown = False

    def _build_auth_payload(self) -> dict:
        """Monta o payload de autenticação (op: 2) simulando navegador Chrome."""
        return {
            "op": 2,
            "d": {
                "token": self.token,
                "capabilities": 30717,
                "properties": {
                    "os": "Windows",
                    "browser": "Chrome",
                    "device": "",
                    "system_locale": "pt-BR",
                    "browser_user_agent": self.HEADERS["User-Agent"],
                    "browser_version": "126.0.0.0",
                    "os_version": "10",
                    "referrer": "",
                    "referring_domain": "",
                    "referrer_current": "",
                    "referring_domain_current": "",
                    "release_channel": "stable",
                    "client_build_number": 999999,
                    "client_event_source": None,
                    "design_id": 0,
                },
                "presence": {
                    "status": "online",
                    "since": 0,
                    "activities": [],
                    "afk": False,
                },
                "compress": False,
                "client_state": {
                    "guild_versions": {},
                    "highest_last_message_id": "0",
                    "read_state_version": 0,
                    "user_guild_settings_version": -1,
                    "user_settings_version": -1,
                    "private_channels_version": "0",
                    "api_code_version": 0,
                },
            },
        }

    def _build_voice_payload(self, guild_id: str, channel_id: str, mute: bool, deaf: bool) -> dict:
        """Monta o payload para entrar em canal de voz (op: 4)."""
        return {
            "op": 4,
            "d": {
                "guild_id": str(guild_id) if guild_id else None,
                "channel_id": str(channel_id) if channel_id else None,
                "self_mute": mute,
                "self_deaf": deaf,
                "self_video": False,
                "flags": 2,
            },
        }

    def _build_heartbeat_payload(self) -> dict:
        """Monta o payload de heartbeat (op: 1)."""
        return {
            "op": 1,
            "d": self._sequence,
        }

    def _clear_rejoin_timer(self) -> None:
        """Cancela qualquer reentrada automática pendente."""
        if self._rejoin_timer is not None:
            self._rejoin_timer.cancel()
            self._rejoin_timer = None
        self._rejoin_pending = False

    def _schedule_rejoin(self, guild_id: str, channel_id: str, mute: bool, deaf: bool) -> None:
        """Agenda a volta automática para a call após 1 minuto, se ainda não houver parada explícita."""
        if self._shutdown or not self._connected or self._rejoin_pending or not self.ws:
            return
        self._rejoin_pending = True
        self._rejoin_timer = threading.Timer(
            60.0,
            self._rejoin_to_call,
            args=(guild_id, channel_id, mute, deaf),
        )
        self._rejoin_timer.daemon = True
        self._rejoin_timer.start()
        log.info("[FarmCall] Reentrada agendada em 60s para %s/%s", guild_id, channel_id)

    def _rejoin_to_call(self, guild_id: str, channel_id: str, mute: bool, deaf: bool) -> None:
        """Reenvia o payload de voz para voltar à call após remoção."""
        if self._shutdown or self.ws is None:
            self._rejoin_pending = False
            return
        self._rejoin_pending = False
        self._rejoin_timer = None
        self._send_json(self._build_voice_payload(guild_id, channel_id, mute, deaf))
        log.info("[FarmCall] Reentrei na call %s/%s após remoção", guild_id, channel_id)

    def _send_json(self, payload: dict) -> None:
        """Envia JSON pelo WebSocket."""
        if self.ws is None:
            return
        try:
            self.ws.send(json.dumps(payload))
        except Exception as e:
            self._error = str(e)
            log.warning("[FarmCall] Falha ao enviar payload: %s", e)

    def _heartbeat_loop(self) -> None:
        """Loop de heartbeat que mantém a conexão ativa."""
        if not self._heartbeat_interval:
            return

        jitter = random.random()
        time.sleep(self._heartbeat_interval * jitter / 1000.0)

        while not self._shutdown and self.ws is not None:
            try:
                self._send_json(self._build_heartbeat_payload())
                log.debug("[FarmCall] Heartbeat enviado (seq=%s)", self._sequence)
                time.sleep(self._heartbeat_interval / 1000.0)
            except Exception as e:
                log.error("[FarmCall] Erro no heartbeat: %s", e)
                break

    def _receive_loop(self) -> None:
        """Escuta mensagens do Gateway em background."""
        while not self._shutdown and self.ws is not None:
            try:
                payload = self.ws.recv()
                if payload is None:
                    break

                message = json.loads(payload)
                op = message.get("op")
                if op == 11:
                    continue

                if message.get("s") is not None:
                    self._sequence = message.get("s")

                if op == 0 and message.get("t") == "READY":
                    user_data = (message.get("d") or {}).get("user") or {}
                    if user_data.get("id") is not None:
                        self._self_user_id = str(user_data["id"])

                if op == 0 and message.get("t") == "VOICE_STATE_UPDATE":
                    data = message.get("d") or {}
                    if self._self_user_id and str(data.get("user_id")) == str(self._self_user_id):
                        target_channel_id = self._target_channel_id
                        if target_channel_id and self._connected and not self._shutdown:
                            channel_id = data.get("channel_id")
                            if channel_id is None or str(channel_id) != str(target_channel_id):
                                self._schedule_rejoin(
                                    self._target_guild_id or "",
                                    target_channel_id,
                                    self._target_mute,
                                    self._target_deaf,
                                )
            except Exception as exc:
                if not self._shutdown:
                    self._error = str(exc)
                    log.warning("[FarmCall] Falha no receiver do Gateway: %s", exc)
                break

    async def connect(self) -> bool:
        """Abre o WebSocket do Gateway, autentica a conta e prepara a sessão."""
        self._shutdown = False
        self._error = None

        try:
            self.session = aiohttp.ClientSession(
                headers={**self.HEADERS, "Authorization": self.token}
            )

            if websocket is None:
                self._error = "Dependência websocket-client não instalada"
                await self.disconnect()
                return False

            self.ws = websocket.WebSocket()
            self.ws.connect(
                self.GATEWAY_URL,
                header={
                    "Origin": "https://discord.com",
                    "User-Agent": self.HEADERS["User-Agent"],
                },
                timeout=10,
            )

            hello = json.loads(self.ws.recv())
            if hello.get("op") != 10:
                self._error = "Resposta inesperada do Gateway"
                await self.disconnect()
                return False

            self._heartbeat_interval = hello["d"]["heartbeat_interval"]
            self._heartbeat_thread = threading.Thread(
                target=self._heartbeat_loop,
                daemon=True,
                name="farmcall-heartbeat",
            )
            self._heartbeat_thread.start()

            self._receive_thread = threading.Thread(
                target=self._receive_loop,
                daemon=True,
                name="farmcall-receiver",
            )
            self._receive_thread.start()

            self._send_json(self._build_auth_payload())

            self._connected = True
            self._ready_event.set()
            self._guilds = []
            self._clear_rejoin_timer()

            log.info("[FarmCall] Gateway conectado e conta autenticada")
            return True

        except Exception as e:
            log.error("[FarmCall] Erro ao conectar: %s", e)
            self._error = str(e)
            await self.disconnect()
            return False

    async def join_voice_channel(self, guild_id: str, channel_id: str, mute: bool = False, deaf: bool = True) -> bool:
        """Envia o payload OP 4 do Gateway para a conta entrar em uma call."""
        if self.ws is None:
            self._error = "WebSocket não inicializado"
            return False

        try:
            self._target_guild_id = str(guild_id)
            self._target_channel_id = str(channel_id)
            self._target_mute = mute
            self._target_deaf = deaf
            self._clear_rejoin_timer()

            payload = self._build_voice_payload(guild_id, channel_id, mute, deaf)
            self._send_json(payload)
            if mute or True:
                await asyncio.sleep(0.35)
                self._send_json(payload)
            self._connected = True
            self._error = None
            log.info(
                "[FarmCall] Payload OP 4 enviado para %s/%s (mute=%s deaf=%s)",
                guild_id,
                channel_id,
                mute,
                deaf,
            )
            return True
        except Exception as e:
            self._error = f"Erro ao entrar no canal: {e}"
            log.error("[FarmCall] %s", self._error)
            return False

    async def leave_voice_channel(self, guild_id: str) -> bool:
        """Envia um payload OP 4 com channel_id nulo para remover a conta da call."""
        if self.ws is None:
            self._error = "WebSocket não inicializado"
            return False

        try:
            self._target_guild_id = None
            self._target_channel_id = None
            self._clear_rejoin_timer()
            self._send_json(self._build_voice_payload(guild_id, None, False, False))
            self._connected = False
            self._error = None
            log.info("[FarmCall] Payload OP 4 de saída enviado para %s", guild_id)
            return True
        except Exception as e:
            log.error("[FarmCall] Erro ao sair do canal: %s", e)
            return False

    async def disconnect(self) -> None:
        """Fecha a conexão WebSocket e limpa recursos."""
        self._shutdown = True
        self._connected = False
        self._clear_rejoin_timer()

        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass
            self.ws = None

        if self.session:
            try:
                await self.session.close()
            except Exception:
                pass
            self.session = None

        self._ready_event.clear()

    def is_connected(self) -> bool:
        return self._connected and self.ws is not None

    def get_error(self) -> Optional[str]:
        return self._error

    def get_guilds(self) -> list[dict]:
        return self._guilds

    async def fetch_voice_channels(self, guild_id: str) -> list[dict]:
        """Busca canais de voz de um servidor via API REST."""
        if not self.session:
            return []
        try:
            url = f"{self.API_BASE}/guilds/{guild_id}/channels"
            async with self.session.get(url) as resp:
                if resp.status != 200:
                    return []
                channels = await resp.json()
                voice_channels = []
                for ch in channels:
                    if ch.get("type") == 2:
                        voice_channels.append({
                            "id": ch["id"],
                            "name": ch["name"],
                        })
                return voice_channels
        except Exception as e:
            log.error("[FarmCall] Erro ao buscar canais: %s", e)
            return []


class FarmCallConnection:
    """Gerencia uma sessão de farm call completa via WebSocket puro."""

    def __init__(self, bot_guild_id: int, user_id: int, token: str,
                 target_guild_id: str, target_channel_id: str, muted: bool):
        self.bot_guild_id = bot_guild_id
        self.user_id = user_id
        self.token = token
        self.target_guild_id = target_guild_id
        self.target_channel_id = target_channel_id
        self.muted = muted

        self.client = DiscordGatewayClient(token)
        self.status = "Desconectada"
        self.connected_at: Optional[datetime] = None
        self.reconnect_attempts = 0
        self._reconnect_task: Optional[asyncio.Task] = None
        self._shutdown = False

    async def start(self) -> str:
        """Inicia a conexão e entra na call."""
        user_key = str(self.user_id)
        async with active_farms_lock:
            if user_key in active_farms and active_farms[user_key] is not self:
                existing = active_farms[user_key]
                if existing.status == "Conectada":
                    self.client._error = "Esta conta já está em um FarmCall ativo"
                    self.status = "Erro"
                    return "Erro"
                else:
                    del active_farms[user_key]
            active_farms[user_key] = self

        ready = await self.client.connect()
        if not ready:
            self.status = "Erro"
            async with active_farms_lock:
                if user_key in active_farms and active_farms[user_key] is self:
                    del active_farms[user_key]
            return "Erro"

        joined = await self.client.join_voice_channel(
            self.target_guild_id,
            self.target_channel_id,
            mute=self.muted,
            deaf=False,
        )

        if joined:
            self.connected_at = datetime.now(timezone.utc)
            self.reconnect_attempts = 0
            self.status = "Conectada"
            self._reconnect_task = asyncio.create_task(self._monitor())
        else:
            self.status = "Erro"
            self.client._error = self.client._error or "Não foi possível entrar no canal de voz"
            await self.client.disconnect()
            async with active_farms_lock:
                if user_key in active_farms and active_farms[user_key] is self:
                    del active_farms[user_key]

        return self.status

    async def _monitor(self):
        """Monitora a conexão e reconecta se necessário."""
        while not self._shutdown:
            try:
                await asyncio.sleep(30)

                if self._shutdown:
                    break

                if not self.client.is_connected():
                    if self.reconnect_attempts < 5:
                        self.status = "Reconectando"
                        self.reconnect_attempts += 1
                        log.info("[FarmCall] Tentando reconexão %d/5 para usuário %s",
                                 self.reconnect_attempts, self.user_id)

                        await self.client.disconnect()
                        await asyncio.sleep(min(2 ** self.reconnect_attempts, 60))

                        if not self._shutdown:
                            ready = await self.client.connect()
                            if ready:
                                joined = await self.client.join_voice_channel(
                                    self.target_guild_id,
                                    self.target_channel_id,
                                    mute=self.muted,
                                    deaf=False,
                                )
                                if joined:
                                    self.connected_at = datetime.now(timezone.utc)
                                    self.reconnect_attempts = 0
                                    self.status = "Conectada"
                                else:
                                    self.status = "Erro"
                            else:
                                self.status = "Erro"
                    else:
                        self.status = "Erro"
                        log.error("[FarmCall] Máximo de reconexões atingido para usuário %s", self.user_id)
                        break
            except asyncio.CancelledError:
                break
            except Exception as e:
                log.error("[FarmCall] Erro no monitoramento: %s", e)

    async def stop(self) -> str:
        """Para a conexão e remove do active_farms."""
        self._shutdown = True

        user_key = str(self.user_id)
        async with active_farms_lock:
            if user_key in active_farms and active_farms[user_key] is self:
                del active_farms[user_key]

        if self._reconnect_task and not self._reconnect_task.done():
            self._reconnect_task.cancel()
            try:
                await self._reconnect_task
            except asyncio.CancelledError:
                pass

        await self.client.leave_voice_channel(self.target_guild_id)
        await self.client.disconnect()
        self.status = "Desconectada"
        self.connected_at = None
        return "Desconectada"

    async def check(self) -> str:
        if self.status == "Erro":
            return "Erro"

        if self.client.is_connected():
            self.status = "Conectada"
            self.reconnect_attempts = 0
        elif not self._shutdown:
            self.status = "Reconectando"
        else:
            self.status = "Desconectada"

        return self.status

    def get_duration(self) -> Optional[str]:
        if not self.connected_at or self.status != "Conectada":
            return None
        duration = datetime.now(timezone.utc) - self.connected_at
        hours, remainder = divmod(int(duration.total_seconds()), 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours}h {minutes}m {seconds}s"

    def get_error(self) -> Optional[str]:
        return self.client.get_error()


class FarmCallManager:
    """Gerencia todas as conexões ativas."""

    def __init__(self):
        self._connections: dict[str, FarmCallConnection] = {}
        self._lock = asyncio.Lock()

    def _key(self, guild_id: int, user_id: int) -> str:
        return f"{guild_id}:{user_id}"

    async def start(self, guild_id: int, user_id: int, token: str,
                    guild_id_target: str, channel_id: str, muted: bool) -> str:
        async with self._lock:
            key = self._key(guild_id, user_id)

            if key in self._connections:
                await self._connections[key].stop()
                del self._connections[key]

            conn = FarmCallConnection(guild_id, user_id, token, guild_id_target, channel_id, muted)
            self._connections[key] = conn

            status = await conn.start()
            return status

    async def stop(self, guild_id: int, user_id: int) -> str:
        async with self._lock:
            key = self._key(guild_id, user_id)
            if key not in self._connections:
                return "Desconectada"

            status = await self._connections[key].stop()
            del self._connections[key]
            return status

    async def status(self, guild_id: int, user_id: int) -> str:
        key = self._key(guild_id, user_id)
        if key not in self._connections:
            return "Desconectada"
        return await self._connections[key].check()

    def get_connection(self, guild_id: int, user_id: int) -> Optional[FarmCallConnection]:
        return self._connections.get(self._key(guild_id, user_id))

    async def cleanup(self):
        async with self._lock:
            for conn in list(self._connections.values()):
                await conn.stop()
            self._connections.clear()


_farmcall_manager = FarmCallManager()


# ===========================================================================
# VALIDAÇÃO DE TOKEN (HTTP REST)
# ===========================================================================

async def _validate_token_async(token: str) -> tuple[bool, Optional[str]]:
    if len(token.strip()) < 8:
        return False, "Token muito curto"

    headers = {
        "Authorization": token,
        "User-Agent": DiscordGatewayClient.HEADERS["User-Agent"],
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get("https://discord.com/api/v9/users/@me", headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    username = data.get("username", "?")
                    discriminator = data.get("discriminator", "0")
                    log.info("[FarmCall] Token válido: %s#%s", username, discriminator)
                    return True, None
                elif resp.status == 401:
                    return False, "Token inválido ou expirado (401)"
                else:
                    return False, f"Erro HTTP {resp.status}"
    except aiohttp.ClientError as e:
        return False, f"Erro de conexão: {e}"
    except Exception as e:
        return False, str(e)


# ===========================================================================
# FETCH DE SERVIDORES E CANAIS
# ===========================================================================

async def _fetch_user_guilds(token: str) -> tuple[list[dict], Optional[str]]:
    client = DiscordGatewayClient(token)
    try:
        ready = await client.connect()
        if ready:
            guilds = client.get_guilds()
            if guilds:
                await client.disconnect()
                return guilds, None
    except Exception as e:
        log.warning("[FarmCall] Gateway falhou ao listar servidores: %s", e)

    headers = {
        "Authorization": token,
        "User-Agent": DiscordGatewayClient.HEADERS["User-Agent"],
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                "https://discord.com/api/v9/users/@me/guilds",
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    guilds = [
                        {"id": str(g.get("id", "")), "name": g.get("name", "Sem nome")}
                        for g in data
                        if g.get("id")
                    ]
                    if guilds:
                        return guilds, None
                    return [], "Nenhum servidor encontrado para este token"
                if resp.status == 401:
                    return [], "Token inválido ou expirado (401)"
                if resp.status == 403:
                    return [], "Token sem permissão para listar servidores (403)"
                return [], f"Erro HTTP {resp.status}"
    except Exception as e:
        return [], str(e)


async def _fetch_voice_channels(token: str, guild_id: str) -> tuple[list[dict], Optional[str]]:
    headers = {
        "Authorization": token,
        "User-Agent": DiscordGatewayClient.HEADERS["User-Agent"],
    }

    try:
        async with aiohttp.ClientSession() as session:
            url = f"https://discord.com/api/v9/guilds/{guild_id}/channels"
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return [], f"Erro HTTP {resp.status}"
                channels = await resp.json()
                voice_channels = []
                for ch in channels:
                    if ch.get("type") == 2:
                        voice_channels.append({
                            "id": ch["id"],
                            "name": ch["name"],
                        })
                return voice_channels, None
    except Exception as e:
        return [], str(e)


# ===========================================================================
# PONTOS DE EXTENSÃO
# ===========================================================================

async def hook_validar_conta(token: str, *, guild_id: int, user_id: int) -> bool:
    valido, _ = await _validate_token_async(token)
    return valido


async def hook_iniciar_farmcall(*, guild_id: int, user_id: int, guild_id_target: str,
                                 channel_id: str, mutado: bool) -> str:
    token = _token_cache.get(str(user_id))
    if not token:
        return "Erro: Token não configurado"

    return await _farmcall_manager.start(
        guild_id, user_id, token, guild_id_target, channel_id, mutado
    )


async def hook_parar_farmcall(*, guild_id: int, user_id: int) -> str:
    return await _farmcall_manager.stop(guild_id, user_id)


async def hook_checar_status(*, guild_id: int, user_id: int, status_atual: str) -> str:
    return await _farmcall_manager.status(guild_id, user_id)


# ===========================================================================
# LOGS
# ===========================================================================

async def _send_log(bot, guild_id: int, message: str, level: str = "info", user: discord.User | None = None):
    try:
        cfg = _cfg(bot, guild_id)
        ch_id = cfg.get("log_channel_id")
        if not ch_id:
            return

        channel = bot.get_channel(ch_id)
        if not channel:
            return

        colors = {
            "info": 0x3498db,
            "success": 0x2ecc71,
            "warning": 0xf39c12,
            "error": 0xe74c3c,
        }

        embed = discord.Embed(
            description=message,
            color=colors.get(level, 0x3498db),
            timestamp=datetime.now(timezone.utc)
        )
        if user is not None:
            avatar = getattr(user, "display_avatar", None)
            if avatar is not None:
                embed.set_thumbnail(url=avatar.url)
        embed.set_footer(text="FarmCall System")
        await channel.send(embed=embed)
    except Exception as e:
        log.error("[FarmCall] Erro ao enviar log: %s", e)


# ===========================================================================
# Helpers de config
# ===========================================================================
def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    sec  = full.setdefault(SECTION, {})
    for k, v in DEFAULTS.items():
        sec.setdefault(k, copy.deepcopy(v))
    sec.setdefault("embed_cfg", {})
    for k, v in DEFAULTS["embed_cfg"].items():
        sec["embed_cfg"].setdefault(k, copy.deepcopy(v))
    sec.setdefault("accounts", {})
    sec.setdefault("sessions", {})
    return sec


def _save(bot) -> None:
    bot.save_guild_config()


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


def _fmt_ch(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id:
        return "Não Definido"
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else "`Canal removido`"


def _fmt_roles(guild: discord.Guild, ids: list[int]) -> str:
    if not ids:
        return "Não Definido"
    parts = []
    for rid in ids:
        r = guild.get_role(rid)
        parts.append(r.mention if r else f"`{rid}`")
    return ", ".join(parts)


def _mask_token(raw: str) -> str:
    raw = raw.strip()
    if len(raw) <= 6:
        return "*" * len(raw)
    return f"{raw[:2]}{'*' * (len(raw) - 6)}{raw[-4:]}"


def _now_str() -> str:
    return datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M UTC")


# ===========================================================================
# Painel principal
# ===========================================================================
async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = _cfg(bot, guild.id)

    embed = discord.Embed(title=f"Farm Call - {guild.name}", color=0x2B2D31)
    embed.add_field(
        name="Informações",
        value=(
            f"Cargos: {_fmt_roles(guild, cfg['staff_role_ids'])}\n"
            f"Canal do painel: {_fmt_ch(guild, cfg['farmcall_channel_id'])}\n"
            f"Canal de logs: {_fmt_ch(guild, cfg['log_channel_id'])}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Uso",
        value=(
            f"Contas configuradas: {len(cfg['accounts'])}\n"
            f"Sessões ativas: {sum(1 for s in cfg['sessions'].values() if s.get('status') == 'Conectada')}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Trava de servidor",
        value=("Ativa" if cfg.get("server_lock_enabled", False) else "Desativada"),
        inline=False,
    )
    embed.add_field(
        name="Observações",
        value=(
            "Sistema FarmCall ativo. Cada usuário configura sua conta e "
            "inicia o FarmCall pelo menu. As conexões são gerenciadas "
            "automaticamente com reconexão em caso de queda."
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name} ©", icon_url=guild.icon.url if guild.icon else None)
    return embed


# ===========================================================================
# Modal de canais
# ===========================================================================
class _CanaisModal(discord.ui.Modal, title="Definir Canais do FarmCall"):
    painel_ch = discord.ui.TextInput(label="ID do Canal do Painel", required=False, max_length=25,
                                      placeholder="Canal onde o embed com o menu é enviado")
    log_ch    = discord.ui.TextInput(label="ID do Canal de Logs", required=False, max_length=25,
                                      placeholder="Canal onde ficam os registros de uso (opcional)")

    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__()
        self._bot         = bot
        self._owner_id    = owner_id
        self._module_slug = module_slug
        if cfg.get("farmcall_channel_id"):
            self.painel_ch.default = str(cfg["farmcall_channel_id"])
        if cfg.get("log_channel_id"):
            self.log_ch.default = str(cfg["log_channel_id"])

    @staticmethod
    def _parse_channel(guild: discord.Guild, raw: str) -> int | None:
        raw = raw.strip().lstrip("<#").rstrip(">")
        if not raw:
            return None
        try:
            ch = guild.get_channel(int(raw))
        except ValueError:
            return None
        return ch.id if isinstance(ch, discord.TextChannel) else None

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        guild = interaction.guild
        cfg   = _cfg(self._bot, guild.id)

        cfg["farmcall_channel_id"] = self._parse_channel(guild, self.painel_ch.value)
        cfg["log_channel_id"]      = self._parse_channel(guild, self.log_ch.value)
        _save(self._bot)
        log.info("[FarmCall] Canais atualizados por %s em guild %s", interaction.user.id, guild.id)

        embed = await build_panel(guild, self._bot, {})
        await interaction.edit_original_response(
            embed=embed, view=ConfigView(self._bot, self._owner_id, self._module_slug)
        )


# ===========================================================================
# wait_for para definir cargos
# ===========================================================================
async def _wait_for_set_roles(interaction: discord.Interaction, bot, owner_id: int, module_slug: str) -> None:
    guild   = interaction.guild
    channel = interaction.channel

    prompt = discord.Embed(
        description=(
            "Mencione o(s) cargo(s) autorizado(s) a usar o FarmCall "
            "(pode mencionar vários), ou `cancelar` para sair.\n"
            "-# Isso substitui a lista de cargos atual."
        ),
        color=0x2B2D31,
    )
    prompt_msg = await channel.send(embed=prompt)

    def check(m: discord.Message) -> bool:
        return m.author.id == owner_id and m.channel.id == channel.id

    try:
        msg: discord.Message = await bot.wait_for("message", check=check, timeout=60.0)
    except TimeoutError:
        await prompt_msg.delete()
        return
    except Exception:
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
        err = discord.Embed(description="Nenhum cargo mencionado.", color=0x2B2D31)
        await channel.send(embed=err, delete_after=5)
        return

    cfg = _cfg(bot, guild.id)
    cfg["staff_role_ids"] = mentioned
    _save(bot)
    log.info("[FarmCall] Cargos atualizados por %s em guild %s: %s", owner_id, guild.id, mentioned)

    embed = await build_panel(guild, bot, {})
    await interaction.edit_original_response(embed=embed, view=ConfigView(bot, owner_id, module_slug))


# ===========================================================================
# Editor de Embed
# ===========================================================================
class EmbedBuilderView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, embed_cfg: dict) -> None:
        super().__init__(timeout=600)
        self.bot         = bot
        self.owner_id    = owner_id
        self.module_slug = module_slug
        self.embed_cfg   = embed_cfg
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(_BtnDefinirTitulo(self))
        self.add_item(_BtnDefinirDescricao(self))
        self.add_item(_BtnDefinirImagem(self))
        self.add_item(_BtnDefinirImagemCanto(self))
        self.add_item(_BtnEnviarEmbed(self))
        self.add_item(_BtnVoltarBuilder(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()

    def build_preview_embed(self, guild: discord.Guild) -> discord.Embed:
        cfg = self.embed_cfg
        embed = discord.Embed(
            title=cfg.get("title") or "Farm call",
            description=cfg.get("description") or "",
            color=cfg.get("color", 0xE6007A),
        )
        if cfg.get("image_url"):
            embed.set_image(url=cfg["image_url"])
        if cfg.get("corner_image_url"):
            embed.set_thumbnail(url=cfg["corner_image_url"])
        embed.set_footer(text=f"{guild.name} ©", icon_url=guild.icon.url if guild.icon else None)
        return embed


async def _refresh_builder(interaction: discord.Interaction, builder: EmbedBuilderView) -> None:
    builder.rebuild()
    embed = builder.build_preview_embed(interaction.guild)
    if not interaction.response.is_done():
        await interaction.response.edit_message(embed=embed, view=builder)
    else:
        await interaction.edit_original_response(embed=embed, view=builder)


class _TituloModal(discord.ui.Modal, title="Definir Título"):
    titulo = discord.ui.TextInput(label="Título do embed", max_length=256, required=True)

    def __init__(self, builder: EmbedBuilderView) -> None:
        super().__init__()
        self.builder = builder
        self.titulo.default = builder.embed_cfg.get("title", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.builder.embed_cfg["title"] = self.titulo.value
        await _refresh_builder(interaction, self.builder)


class _DescricaoModal(discord.ui.Modal, title="Definir Descrição"):
    descricao = discord.ui.TextInput(
        label="Descrição do embed", style=discord.TextStyle.paragraph,
        max_length=2000, required=True,
    )

    def __init__(self, builder: EmbedBuilderView) -> None:
        super().__init__()
        self.builder = builder
        self.descricao.default = builder.embed_cfg.get("description", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.builder.embed_cfg["description"] = self.descricao.value
        await _refresh_builder(interaction, self.builder)


class _ImagemModal(discord.ui.Modal, title="Definir Imagem"):
    url = discord.ui.TextInput(
        label="URL da imagem principal (banner)", required=False, max_length=512,
        placeholder="https://exemplo.com/banner.png",
    )

    def __init__(self, builder: EmbedBuilderView) -> None:
        super().__init__()
        self.builder = builder
        self.url.default = builder.embed_cfg.get("image_url", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.builder.embed_cfg["image_url"] = self.url.value.strip()
        await _refresh_builder(interaction, self.builder)


class _ImagemCantoModal(discord.ui.Modal, title="Definir Imagem de Canto"):
    url = discord.ui.TextInput(
        label="URL da imagem de canto (thumbnail)", required=False, max_length=512,
        placeholder="https://exemplo.com/logo.png",
    )

    def __init__(self, builder: EmbedBuilderView) -> None:
        super().__init__()
        self.builder = builder
        self.url.default = builder.embed_cfg.get("corner_image_url", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.builder.embed_cfg["corner_image_url"] = self.url.value.strip()
        await _refresh_builder(interaction, self.builder)


class _BtnDefinirTitulo(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView) -> None:
        super().__init__(label="Definir Título", style=discord.ButtonStyle.primary, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.send_modal(_TituloModal(self.builder))


class _BtnDefinirDescricao(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView) -> None:
        super().__init__(label="Definir Descrição", style=discord.ButtonStyle.primary, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.send_modal(_DescricaoModal(self.builder))


class _BtnDefinirImagem(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView) -> None:
        super().__init__(label="Definir Imagem", style=discord.ButtonStyle.primary, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.send_modal(_ImagemModal(self.builder))


class _BtnDefinirImagemCanto(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView) -> None:
        super().__init__(label="Definir Imagem de Canto", style=discord.ButtonStyle.primary, row=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.send_modal(_ImagemCantoModal(self.builder))


class _BtnEnviarEmbed(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView) -> None:
        super().__init__(label="Enviar", style=discord.ButtonStyle.success, row=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=False)

        cfg = _cfg(self.builder.bot, interaction.guild_id)
        cfg["embed_cfg"] = copy.deepcopy(self.builder.embed_cfg)
        _save(self.builder.bot)

        ch_id   = cfg.get("farmcall_channel_id")
        channel = interaction.guild.get_channel(ch_id) if ch_id else None
        if not isinstance(channel, discord.TextChannel):
            await interaction.followup.send(
                "Defina o Canal do Painel (em Setar Canais) antes de enviar.", ephemeral=True
            )
            return

        embed = self.builder.build_preview_embed(interaction.guild)
        view  = FarmCallMenuView(self.builder.bot)

        try:
            async for old in channel.history(limit=20):
                if old.author == interaction.guild.me:
                    await old.delete()
                    break
        except discord.HTTPException:
            pass

        await channel.send(embed=embed, view=view)
        await interaction.followup.send(f"Embed enviado em {channel.mention}.", ephemeral=True)


class _BtnVoltarBuilder(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        embed = await build_panel(interaction.guild, self.builder.bot, {})
        view  = ConfigView(self.builder.bot, self.builder.owner_id, self.builder.module_slug)
        await interaction.response.edit_message(embed=embed, view=view)


# ===========================================================================
# FLUXO DE INICIAR FARMCALL — DROPDOWN DE SERVIDORES E CANAIS
# ===========================================================================

class _ContaModal(discord.ui.Modal, title="Configurar Conta"):
    token = discord.ui.TextInput(
        label="Token do Discord", required=True, max_length=200,
        placeholder="Cole seu token de usuário do Discord aqui",
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        token_val = self.token.value.strip()
        bot = interaction.client
        user_id = str(interaction.user.id)

        # Responder imediatamente para não expirar o interaction
        await interaction.response.defer(ephemeral=True, thinking=True)

        # Validar token via HTTP REST
        valido, erro = await _validate_token_async(token_val)
        if not valido:
            await interaction.edit_original_response(
                content=f"❌ Token inválido. {erro or 'Verifique se o token está correto.'}"
            )
            return

        # Salvar token no cache temporário (memória apenas, nunca em disco)
        _token_cache[user_id] = token_val

        cfg = _cfg(bot, interaction.guild_id)
        cfg["accounts"][user_id] = {
            "token_mask": _mask_token(token_val),
            "status": "Configurada",
        }
        _save(bot)
        log.info("[FarmCall] Conta configurada por %s", interaction.user.id)

        await _send_log(
            bot, interaction.guild_id,
            f"✅ **Conta Configurada**\nUsuário: {interaction.user.mention}",
            "success"
        )

        await interaction.edit_original_response(
            content="✅ Conta configurada com sucesso!\n"

                    "-# Seu token foi validado e está pronto para uso."
        )


# ===========================================================================
# VIEW DE SELEÇÃO DE SERVIDOR
# ===========================================================================

class _GuildSelect(discord.ui.Select):
    def __init__(self, guilds: list[dict]) -> None:
        options = []
        for g in guilds[:25]:  # Discord limita a 25 opções
            icon = "🖥️"
            options.append(discord.SelectOption(
                label=g["name"][:100],
                value=g["id"],
                description=f"ID: {g['id']}",
                emoji=icon,
            ))

        super().__init__(
            placeholder="Selecione um servidor...",
            options=options,
            custom_id="farmcall:guild_select",
            min_values=1,
            max_values=1,
        )
        self.guilds = guilds

    async def callback(self, interaction: discord.Interaction) -> None:
        guild_id = self.values[0]
        user_id = str(interaction.user.id)
        token = _token_cache.get(user_id)

        if not token:
            await interaction.response.send_message(
                "❌ Token não encontrado. Configure sua conta novamente.", ephemeral=True
            )
            return

        # Buscar nome do servidor selecionado
        guild_name = "Servidor"
        for g in self.guilds:
            if g["id"] == guild_id:
                guild_name = g["name"]
                break

        await interaction.response.defer(ephemeral=True, thinking=True)

        # Buscar canais de voz do servidor via API REST
        channels, erro = await _fetch_voice_channels(token, guild_id)

        if erro:
            await interaction.edit_original_response(
                content=f"❌ Erro ao buscar canais de voz: {erro}"
            )
            return

        if not channels:
            await interaction.edit_original_response(
                content="❌ Nenhum canal de voz encontrado neste servidor."
            )
            return

        # Salvar no cache
        _user_voice_channels_cache[f"{user_id}:{guild_id}"] = channels

        # Mostrar dropdown de canais de voz
        view = discord.ui.View(timeout=180)
        view.add_item(_VoiceChannelSelect(guild_id, guild_name, channels))

        embed = discord.Embed(
            title="📢 Selecione o Canal de Voz",
            description=f"Servidor: **{guild_name}**"

            "Escolha um canal de voz abaixo:",
            color=0x2B2D31,
        )
        embed.set_footer(text=_now_str())

        await interaction.edit_original_response(embed=embed, view=view, content=None)


class _GuildSelectView(discord.ui.View):
    def __init__(self, guilds: list[dict]) -> None:
        super().__init__(timeout=180)
        self.add_item(_GuildSelect(guilds))


# ===========================================================================
# VIEW DE SELEÇÃO DE CANAL DE VOZ
# ===========================================================================

class _VoiceChannelSelect(discord.ui.Select):
    def __init__(self, guild_id: str, guild_name: str, channels: list[dict]) -> None:
        options = []
        for ch in channels[:25]:
            options.append(discord.SelectOption(
                label=ch["name"][:100],
                value=ch["id"],
                description=f"ID: {ch['id']}",
                emoji="🔊",
            ))

        super().__init__(
            placeholder="Selecione um canal de voz...",
            options=options,
            custom_id="farmcall:voice_select",
            min_values=1,
            max_values=1,
        )
        self.guild_id = guild_id
        self.guild_name = guild_name

    async def callback(self, interaction: discord.Interaction) -> None:
        channel_id = self.values[0]
        user_id = str(interaction.user.id)

        # Buscar nome do canal
        channel_name = "Canal"
        cache_key = f"{user_id}:{self.guild_id}"
        for ch in _user_voice_channels_cache.get(cache_key, []):
            if ch["id"] == channel_id:
                channel_name = ch["name"]
                break

        # Mostrar opções de mute
        embed = discord.Embed(
            title="🔇 Configuração de Áudio",
            description=(
                f"Servidor: **{self.guild_name}**"

                f"Canal: **{channel_name}**"


                f"Deseja entrar na call mutado ou desmutado?"
            ),
            color=0x2B2D31,
        )
        embed.set_footer(text=_now_str())

        view = _MuteConfirmView(
            guild_id=self.guild_id,
            guild_name=self.guild_name,
            channel_id=channel_id,
            channel_name=channel_name,
        )

        await interaction.response.edit_message(embed=embed, view=view)


# ===========================================================================
# VIEW DE CONFIRMAÇÃO MUTADO/DESMUTADO
# ===========================================================================

class _MuteConfirmView(discord.ui.View):
    def __init__(self, guild_id: str, guild_name: str, channel_id: str, channel_name: str) -> None:
        super().__init__(timeout=180)
        self.guild_id = guild_id
        self.guild_name = guild_name
        self.channel_id = channel_id
        self.channel_name = channel_name

    async def _confirmar(self, interaction: discord.Interaction, mutado: bool) -> None:
        bot = interaction.client
        user_id = str(interaction.user.id)

        cfg = _cfg(bot, interaction.guild_id)
        if cfg.get("server_lock_enabled", False) and str(self.guild_id) != str(interaction.guild_id):
            await interaction.response.send_message(
                "🛑 A trava de servidor está ativa. Só é permitido farmar no servidor atual.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)

        status = await hook_iniciar_farmcall(
            guild_id=interaction.guild_id,
            user_id=interaction.user.id,
            guild_id_target=self.guild_id,
            channel_id=self.channel_id,
            mutado=mutado,
        )

        cfg = _cfg(bot, interaction.guild_id)
        cfg["sessions"][user_id] = {
            "server": self.guild_name,
            "server_id": self.guild_id,
            "channel": self.channel_name,
            "channel_id": self.channel_id,
            "muted": mutado,
            "status": status,
            "updated_at": _now_str(),
        }
        _save(bot)
        log.info(
            "[FarmCall] Sessão iniciada por %s: servidor=%s canal=%s mutado=%s status=%s",
            interaction.user.id, self.guild_name, self.channel_name, mutado, status,
        )

        log_level = "success" if status == "Conectada" else "warning"
        await _send_log(
            bot,
            interaction.guild_id,
            (
                f"{'🟢' if status == 'Conectada' else '🟡'} **Farm Call**\n"
                f"════════════════════════════\n\n"

                f"**Conectou ao canal:** `{self.channel_name}`\n"
                f"**Status:** **{status}**\n"
                f"**Estado:** {'Mutado' if mutado else 'Desmutado'}\n\n"

                f"**MEMBRO**\n"
                f"┌ Nome: {interaction.user.mention}\n"
                f"└ ID: `{interaction.user.id}`\n\n"

                f"**CONTA**\n"
                f"┌ Servidor: **{self.guild_name}**\n"
                f"└ Canal: **{self.channel_name}**\n\n"

                f"**DATA**\n"
                f"└ {_now_str()}"
            ),
            log_level,
            user=interaction.user,
        )

        icon = _STATUS_ICONS.get(status, "⚪")
        embed = discord.Embed(
            title="✅ FarmCall iniciado com sucesso" if status == "Conectada" else "⚠️ FarmCall — Atenção",
            description=(
                f"Servidor: **{self.guild_name}**"
                f"Canal: **{self.channel_name}**"
                f"Estado: **{'🔇 Mutada' if mutado else '🔊 Com microfone ligado'}**"
                f"Status: {icon} **{status}**"
            ),
            color=0x2B2D31,
        )
        if status == "Erro":
            conn = _farmcall_manager.get_connection(interaction.guild_id, interaction.user.id)
            if conn and conn.get_error():
                embed.add_field(name="❌ Erro", value=conn.get_error(), inline=False)

        embed.set_footer(text=_now_str())
        await interaction.edit_original_response(embed=embed, view=None, content=None)

    @discord.ui.button(label="🔇 Mutado", style=discord.ButtonStyle.success)
    async def mutado(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._confirmar(interaction, mutado=True)

    @discord.ui.button(label="🔊 Desmutado", style=discord.ButtonStyle.secondary)
    async def desmutado(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._confirmar(interaction, mutado=False)


# ===========================================================================
# VIEW PRINCIPAL DO MENU FARMCALL
# ===========================================================================

class _FarmCallSelect(discord.ui.Select):
    def __init__(self) -> None:
        options = [
            discord.SelectOption(label=label, description=desc, value=value)
            for label, desc, value in _MENU_OPTIONS
        ]
        super().__init__(
            placeholder="Selecione uma opção",
            options=options,
            custom_id="farmcall:menu",
            min_values=1,
            max_values=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        value = self.values[0]
        bot   = interaction.client
        cfg   = _cfg(bot, interaction.guild_id)
        user_id = str(interaction.user.id)

        if value == "configurar_conta":
            await interaction.response.send_modal(_ContaModal())
            return

        if value == "iniciar_farmcall":
            if user_id not in cfg["accounts"]:
                await interaction.response.send_message(
                    "Configure sua conta primeiro usando a opção **Configurar conta**.",
                    ephemeral=True,
                )
                return

            token = _token_cache.get(user_id)
            if not token:
                await interaction.response.send_message(
                    "❌ Token não encontrado no cache. Configure sua conta novamente.", ephemeral=True
                )
                return

            # Responder imediatamente e buscar servidores via Gateway
            await interaction.response.defer(ephemeral=True, thinking=True)

            guilds, erro = await _fetch_user_guilds(token)

            if erro:
                await interaction.edit_original_response(
                    content=f"❌ Erro ao buscar servidores: {erro}"
                )
                return

            if not guilds:
                await interaction.edit_original_response(
                    content="❌ Nenhum servidor encontrado. Verifique se o token está correto."
                )
                return

            # Salvar no cache
            _user_guilds_cache[user_id] = {
                "guilds": guilds,
                "fetched_at": datetime.now(timezone.utc),
            }

            allowed_guilds = guilds
            if cfg.get("server_lock_enabled", False):
                current_guild_id = str(interaction.guild_id)
                allowed_guilds = [g for g in guilds if str(g.get("id")) == current_guild_id]
                if not allowed_guilds:
                    await interaction.edit_original_response(
                        content="🛑 A trava de servidor está ativa e só é permitido usar o servidor atual.",
                        embed=None,
                        view=None,
                    )
                    return

            # Mostrar dropdown de servidores
            view = _GuildSelectView(allowed_guilds)
            embed = discord.Embed(
                title="🖥️ Selecione o Servidor",
                description=f"Encontrados **{len(guilds)}** servidores. Escolha um abaixo:",
                color=0x2B2D31,
            )
            embed.set_footer(text=_now_str())

            await interaction.edit_original_response(embed=embed, view=view, content=None)
            return

        if value == "parar_farmcall":
            session = cfg["sessions"].get(user_id)
            if not session or session.get("status") == "Desconectada":
                await interaction.response.send_message(
                    "Você não tem nenhuma sessão de FarmCall ativa.", ephemeral=True
                )
                return

            await interaction.response.defer(ephemeral=True)
            status = await hook_parar_farmcall(guild_id=interaction.guild_id, user_id=interaction.user.id)
            session["status"] = status
            session["updated_at"] = _now_str()
            _save(bot)
            log.info("[FarmCall] Sessão parada por %s (status=%s)", interaction.user.id, status)

            await _send_log(
                bot, interaction.guild_id,
                f"🔴 **FarmCall Parado**"
                f"Usuário: {interaction.user.mention}"
                f"Status: {status}",
                "warning"
            )

            icon = _STATUS_ICONS.get(status, "⚪")
            await interaction.edit_original_response(
                content=f"FarmCall parado. Status: {icon} {status}",
                embed=None, view=None
            )
            return

        if value == "ver_status":
            session = cfg["sessions"].get(user_id)
            if not session:
                await interaction.response.send_message(
                    "Você ainda não iniciou nenhum FarmCall.", ephemeral=True
                )
                return

            await interaction.response.defer(ephemeral=True)

            status_atualizado = await hook_checar_status(
                guild_id=interaction.guild_id,
                user_id=interaction.user.id,
                status_atual=session["status"],
            )
            if status_atualizado != session["status"]:
                session["status"] = status_atualizado
                session["updated_at"] = _now_str()
                _save(bot)

            icon = _STATUS_ICONS.get(session["status"], "⚪")
            embed = discord.Embed(title="📊 Status do seu FarmCall", color=0x2B2D31)
            embed.add_field(name="Servidor", value=session["server"], inline=True)
            embed.add_field(name="Canal", value=session["channel"], inline=True)
            embed.add_field(name="Mutado", value="Sim" if session["muted"] else "Não", inline=True)
            embed.add_field(name="Estado", value=f"{icon} {session['status']}", inline=True)

            # Adicionar tempo conectado
            conn = _farmcall_manager.get_connection(interaction.guild_id, interaction.user.id)
            if conn:
                duration = conn.get_duration()
                if duration:
                    embed.add_field(name="⏱️ Tempo Conectado", value=duration, inline=False)

            embed.set_footer(text=f"Atualizado em {session['updated_at']}")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return


class _BtnTravaServidorMenu(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Trava Servidor",
            style=discord.ButtonStyle.secondary,
            row=1,
            custom_id="farmcall:trava_servidor",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        guild_id = interaction.guild_id
        if not guild_id:
            await interaction.response.send_message("Essa opção só funciona em servidores.", ephemeral=True)
            return

        if not (interaction.user.id == interaction.guild.owner_id or interaction.user.guild_permissions.manage_guild):
            await interaction.response.send_message("Apenas um administrador pode alterar a trava de servidor.", ephemeral=True)
            return

        cfg = _cfg(bot, guild_id)
        cfg["server_lock_enabled"] = not bool(cfg.get("server_lock_enabled", False))
        _save(bot)

        estado = "ativada" if cfg["server_lock_enabled"] else "desativada"
        await interaction.response.send_message(
            f"✅ Trava de servidor {estado} para este servidor.",
            ephemeral=True,
        )


class FarmCallMenuView(discord.ui.View):
    """View persistente do embed final."""

    def __init__(self, bot) -> None:
        super().__init__(timeout=None)
        self._bot = bot
        self.add_item(_FarmCallSelect())
        self.add_item(_BtnTravaServidorMenu())


# ===========================================================================
# ConfigView
# ===========================================================================
class _BtnSetarCanais(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Setar Canais", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.send_modal(_CanaisModal(self._bot, self._owner_id, self._module_slug, self._cfg))


class _BtnSetarCargos(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Setar Cargos", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=False)
        await _wait_for_set_roles(interaction, self._bot, self._owner_id, self._module_slug)


class _BtnTravaServidor(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        enabled = bool(cfg.get("server_lock_enabled", False))
        super().__init__(
            label=f"Trava Servidor: {'Ativa' if enabled else 'Desativada'}",
            style=discord.ButtonStyle.success if enabled else discord.ButtonStyle.secondary,
            row=1,
        )
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        cfg = _cfg(self._bot, interaction.guild_id)
        cfg["server_lock_enabled"] = not bool(cfg.get("server_lock_enabled", False))
        _save(self._bot)
        await interaction.response.defer()
        embed = await build_panel(interaction.guild, self._bot, {})
        await interaction.edit_original_response(
            embed=embed,
            view=ConfigView(self._bot, self._owner_id, self._module_slug),
        )


class _BtnConfigurarEmbed(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__(label="Configurar Embed", style=discord.ButtonStyle.primary, row=1)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug; self._cfg = cfg

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        cfg       = _cfg(self._bot, interaction.guild_id)
        embed_cfg = copy.deepcopy(cfg.get("embed_cfg", {}))
        builder   = EmbedBuilderView(self._bot, self._owner_id, self._module_slug, embed_cfg)
        preview   = builder.build_preview_embed(interaction.guild)
        await interaction.response.edit_message(embed=preview, view=builder)


class _BtnResetarTudo(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)
        self._bot = bot; self._owner_id = owner_id; self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message("Apenas o dono desta sessão pode interagir.", ephemeral=True)
            return
        await interaction.response.defer()

        # Limpar conexões ativas desta guild
        for key in list(_farmcall_manager._connections.keys()):
            if key.startswith(f"{interaction.guild_id}:"):
                await _farmcall_manager._connections[key].stop()
                del _farmcall_manager._connections[key]

        full = self._bot.get_guild_config(interaction.guild_id)
        full[SECTION] = copy.deepcopy(DEFAULTS)
        _save(self._bot)
        log.info("[FarmCall] Configuração resetada por %s em guild %s", self._owner_id, interaction.guild_id)

        await _send_log(
            self._bot, interaction.guild_id,
            f"🗑️ **Configuração Resetada**Por: <@{self._owner_id}>",
            "warning"
        )

        embed = await build_panel(interaction.guild, self._bot, {})
        await interaction.edit_original_response(
            embed=embed, view=ConfigView(self._bot, self._owner_id, self._module_slug)
        )


class ConfigView(SectionConfigView):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot, owner_id, module_slug,
            section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS,
        )
        self._build_buttons()

    def _build_buttons(self) -> None:
        guild_id = getattr(self.bot, "_last_guild_id", None)
        cfg: dict = {}
        if guild_id:
            cfg = _cfg(self.bot, guild_id)

        self.add_item(_BtnSetarCanais(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnSetarCargos(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnTravaServidor(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnConfigurarEmbed(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnResetarTudo(self.bot, self.owner_id, self.module_slug))


# ===========================================================================
# Cog — Ciclo de vida completo
# ===========================================================================
class FarmCallCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.add_view(FarmCallMenuView(self.bot))
        self._monitor_loop.start()

    async def cog_unload(self) -> None:
        self._monitor_loop.cancel()
        await _farmcall_manager.cleanup()

    @tasks.loop(minutes=1)
    async def _monitor_loop(self):
        """Monitora todas as conexões ativas."""
        for key, conn in list(_farmcall_manager._connections.items()):
            try:
                await conn.check()
            except Exception as e:
                log.error("[FarmCall] Erro no monitoramento de %s: %s", key, e)

    @_monitor_loop.before_loop
    async def _before_monitor(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(FarmCallCog(bot))
