from __future__ import annotations
import copy
import json
import logging
import asyncio
import aiohttp
import uuid
import socket
import struct
from datetime import datetime
import discord
from discord.ext import commands
from bot.utils.panels import SectionConfigView, build_section_panel

log = logging.getLogger(__name__)

# Tenta importar PyNaCl para criptografia de voz do Discord
try:
    import nacl.secret
    HAS_NACD = True
except ImportError:
    HAS_NACD = False

# ---------------------------------------------------------------------------
# Metadados & Configuração Padrão
# ---------------------------------------------------------------------------
MENU_INFO = {"name": "Farm Call", "description": "Sistema de farm call 24/7 multiusuário."}
SECTION = "Farm"
TITLE = "Farm Call 24/7"
DESCRIPTION = "Configure o painel onde os usuários poderão conectar suas contas em canais de voz."

DEFAULTS: dict = {
    "enabled": False,
    "staff_role_ids": [],
    "clone_channel_id": None,
    "log_channel_id": None,
    "embed_cfg": {
        "title": "Farm Call 24/7",
        "description": "Mantenha suas contas conectadas em canais de voz 24/7.\n\nSelecione uma opção abaixo para gerenciar suas sessões.",
        "image_url": "",
        "corner_image_url": "",
        "color": 0xE6007A,
    },
    "sessions": {},
}

_DROPDOWN_OPTIONS = [
    ("Adicionar Nova Conta", "Cadastre uma nova conta para usar no FarmCall", "➕", "add_session"),
    ("Minhas Contas", "Gerencie, inicie ou pare suas contas configuradas", "👤", "my_sessions"),
    ("Painel Admin", "Apenas Staff. Gerencie todas as contas do servidor", "🛡️", "admin_panel"),
]

# ---------------------------------------------------------------------------
# Workers e Lógica Completa de Voz (Gateway Principal + Voice Gateway + UDP RTP)
# ---------------------------------------------------------------------------
class FarmWorker:
    """Gerencia a conexão completa (Gateway + Voice WS + UDP Socket Keep-Alive 24/7)."""

    def __init__(self, bot, guild_id, session_id, session_data):
        self.bot = bot
        self.cfg_guild_id = guild_id
        self.session_id = str(session_id)
        self.owner_id = str(session_data.get("owner_id"))
        self.token = session_data.get("token")
        self.target_guild = str(session_data.get("target_guild")) if session_data.get("target_guild") else None
        self.target_channel = str(session_data.get("target_channel")) if session_data.get("target_channel") else None
        self.mute = session_data.get("mute", True)
        self.session_name = session_data.get("name", "Desconhecida")
        
        self.status = "Iniciando..."
        self.task = None
        self._stop = False
        self.user_id = None
        
        # Dados de Voz
        self.voice_endpoint = None
        self.voice_token = None
        self.voice_session_id = None

    def _update_db_status(self, text: str):
        cfg = _cfg(self.bot, self.cfg_guild_id)
        if self.session_id in cfg["sessions"]:
            now = datetime.utcnow().strftime("%d/%m/%Y %H:%M:%S")
            cfg["sessions"][self.session_id]["status"] = text
            cfg["sessions"][self.session_id]["last_updated"] = now
            
            history = cfg["sessions"][self.session_id].setdefault("history", [])
            history.append(f"[{now}] {text}")
            if len(history) > 10:
                history.pop(0)
                
            _save(self.bot)

    async def _send_log(self, text: str):
        self._update_db_status(text)
        cfg = _cfg(self.bot, self.cfg_guild_id)
        log_ch_id = cfg.get("log_channel_id")
        if not log_ch_id: return
        
        guild = self.bot.get_guild(self.cfg_guild_id)
        if guild:
            ch = guild.get_channel(log_ch_id)
            if ch and isinstance(ch, discord.TextChannel):
                embed = discord.Embed(title=f"Log de FarmCall - {self.session_name}", description=text, color=0x2B2D31)
                embed.set_footer(text=f"Dono: {self.owner_id} | Sessão: {self.session_id}")
                try: await ch.send(embed=embed)
                except: pass

    async def run(self):
        """Loop principal mantendo a sessão ativa 24/7."""
        await self._send_log(f"🟢 **Iniciando Worker**\nCanal Alvo: `{self.target_channel}`")
        
        while not self._stop:
            voice_task = None
            try:
                self.status = "Conectando ao Gateway principal..."
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect("wss://gateway.discord.gg/?v=10&encoding=json") as ws:
                        
                        hello_msg = await ws.receive_json()
                        interval = hello_msg['d']['heartbeat_interval'] / 1000.0
                        
                        identify = {
                            "op": 2,
                            "d": {
                                "token": self.token,
                                "capabilities": 16381,
                                "properties": {
                                    "os": "Windows",
                                    "browser": "Chrome",
                                    "device": ""
                                }
                            }
                        }
                        await ws.send_json(identify)
                        
                        async def heartbeater():
                            while not ws.closed and not self._stop:
                                await asyncio.sleep(interval)
                                try: await ws.send_json({"op": 1, "d": None})
                                except: break

                        hb_task = asyncio.create_task(heartbeater())
                        
                        # Sub-rotina para gerenciar o Voice WebSocket + UDP Socket Keep-Alive
                        async def manage_voice_connection():
                            while not self._stop:
                                if self.voice_endpoint and self.voice_token and self.voice_session_id and self.user_id:
                                    sock = None
                                    try:
                                        clean_endpoint = self.voice_endpoint.replace("wss://", "").split(":")[0]
                                        v_url = f"wss://{clean_endpoint}/?v=8"
                                        
                                        self.status = "Conectando ao Voice Gateway..."
                                        async with aiohttp.ClientSession() as v_session:
                                            async with v_session.ws_connect(v_url) as v_ws:
                                                v_hello = await v_ws.receive_json()
                                                v_interval = v_hello['d']['heartbeat_interval'] / 1000.0
                                                
                                                # Voice Identify
                                                await v_ws.send_json({
                                                    "op": 0,
                                                    "d": {
                                                        "server_id": self.target_guild,
                                                        "user_id": self.user_id,
                                                        "session_id": self.voice_session_id,
                                                        "token": self.voice_token
                                                    }
                                                })
                                                
                                                async def v_heartbeater():
                                                    while not v_ws.closed and not self._stop:
                                                        await asyncio.sleep(v_interval)
                                                        try:
                                                            await v_ws.send_json({"op": 3, "d": int(asyncio.get_event_loop().time() * 1000)})
                                                        except:
                                                            break
                                                            
                                                v_hb_task = asyncio.create_task(v_heartbeater())
                                                
                                                server_ip = None
                                                server_port = None
                                                ssrc = None
                                                secret_key = None
                                                encryption_mode = "xsalsa20_poly1305"
                                                
                                                # Leitura do Voice WS
                                                async for v_msg in v_ws:
                                                    if self._stop: break
                                                    if v_msg.type == aiohttp.WSMsgType.TEXT:
                                                        v_data = json.loads(v_msg.data)
                                                        v_op = v_data.get("op")
                                                        v_d = v_data.get("d", {})
                                                        
                                                        if v_op == 2: # Ready
                                                            server_ip = v_d.get("ip")
                                                            server_port = v_d.get("port")
                                                            ssrc = v_d.get("ssrc")
                                                            modes = v_d.get("modes", [])
                                                            
                                                            if "aead_aes256_gcm_rtpsize" in modes:
                                                                encryption_mode = "aead_aes256_gcm_rtpsize"
                                                            elif "xsalsa20_poly1305" in modes:
                                                                encryption_mode = "xsalsa20_poly1305"
                                                            else:
                                                                encryption_mode = modes[0] if modes else "xsalsa20_poly1305"

                                                            # IP Discovery via UDP para abrir a porta na call
                                                            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                                                            sock.settimeout(3.0)
                                                            
                                                            packet = bytearray(70)
                                                            struct.pack_into("!H", packet, 0, 1)
                                                            struct.pack_into("!H", packet, 2, 70)
                                                            struct.pack_into("!I", packet, 4, ssrc)
                                                            
                                                            sock.sendto(packet, (server_ip, server_port))
                                                            try:
                                                                resp, _ = sock.recvfrom(2047)
                                                                ip_end = resp.find(b'\x00', 8)
                                                                if ip_end == -1: ip_end = 72
                                                                ext_ip = resp[8:ip_end].decode('utf-8', errors='ignore')
                                                                ext_port = struct.unpack_from("!H", resp, 72)[0]
                                                            except Exception:
                                                                ext_ip = server_ip
                                                                ext_port = server_port

                                                            # Select Protocol (Opcode 1)
                                                            await v_ws.send_json({
                                                                "op": 1,
                                                                "d": {
                                                                    "protocol": "udp",
                                                                    "data": {
                                                                        "address": ext_ip,
                                                                        "port": ext_port,
                                                                        "mode": encryption_mode
                                                                    }
                                                                }
                                                            })
                                                            
                                                        elif v_op == 4: # Session Description (Chave de criptografia recebida)
                                                            secret_key = v_d.get("secret_key")
                                                            self.status = "🟢 Conectado na Call (24/7 Ativo)"
                                                            await self._send_log("✅ Conexão estabelecida e confirmada na call de voz!")
                                                            
                                                            # Inicia loop de pacotes UDP/RTP para manter a conta viva na call
                                                            async def rtp_loop():
                                                                seq = 0
                                                                timestamp = 0
                                                                box = nacl.secret.SecretBox(bytes(secret_key)) if (HAS_NACD and secret_key) else None
                                                                while not self._stop and sock:
                                                                    try:
                                                                        # Monta cabeçalho RTP (12 bytes)
                                                                        header = bytearray(12)
                                                                        header[0] = 0x80
                                                                        header[1] = 0x78 # Payload Opus
                                                                        struct.pack_into("!H", header, 2, seq & 0xFFFF)
                                                                        struct.pack_into("!I", header, 4, timestamp)
                                                                        struct.pack_into("!I", header, 8, ssrc)
                                                                        
                                                                        payload = b'\xF8\xFF\FE' # Frame de silêncio Opus
                                                                        
                                                                        if box:
                                                                            # Criptografia compatível com o modo do Discord
                                                                            nonce = bytearray(24)
                                                                            nonce[:12] = header
                                                                            encrypted = box.encrypt(bytes(payload), bytes(nonce))
                                                                            packet = header + encrypted.ciphertext
                                                                        else:
                                                                            packet = header + payload
                                                                            
                                                                        sock.sendto(packet, (server_ip, server_port))
                                                                        
                                                                        seq += 1
                                                                        timestamp += 960
                                                                        if timestamp >= 4294967296: timestamp = 0
                                                                    except Exception:
                                                                        pass
                                                                    await asyncio.sleep(0.02) # Envia a cada 20ms
                                                                    
                                                            asyncio.create_task(rtp_loop())

                                                    elif v_msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                                                        break
                                                v_hb_task.cancel()
                                    except Exception as ex:
                                        log.error(f"Erro no Voice Gateway [Sessão {self.session_id}]: {ex}")
                                    finally:
                                        if sock:
                                            try: sock.close()
                                            except: pass
                                await asyncio.sleep(5)

                        # Leitura de mensagens do Gateway Principal
                        async for msg in ws:
                            if self._stop: break
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                data = json.loads(msg.data)
                                op = data.get("op")
                                t = data.get("t")
                                d = data.get("d", {})
                                
                                if op == 9: # Invalid Session
                                    self.status = "Erro: Token Inválido ou Sessão Expirada"
                                    self._stop = True
                                    await self._send_log("🔴 **Erro Grave** - Token Inválido ou expirado. Sessão paralisada.")
                                    break
                                    
                                if op == 0 and t == "READY":
                                    self.user_id = d.get("user", {}).get("id")
                                    self.status = "Autenticado. Entrando na call..."
                                    if self.target_guild and self.target_channel:
                                        await ws.send_json({
                                            "op": 4,
                                            "d": {
                                                "guild_id": self.target_guild,
                                                "channel_id": self.target_channel,
                                                "self_mute": self.mute,
                                                "self_deaf": self.mute
                                            }
                                        })
                                        
                                if op == 0 and t == "VOICE_STATE_UPDATE":
                                    if str(d.get("user_id")) == str(self.user_id):
                                        self.voice_session_id = d.get("session_id")
                                        if not d.get("channel_id"):
                                            self.voice_endpoint = None
                                            self.voice_token = None
                                            self.voice_session_id = None
                                            self.status = "Desconectado do canal de voz"
                                            
                                if op == 0 and t == "VOICE_SERVER_UPDATE":
                                    if str(d.get("guild_id")) == str(self.target_guild):
                                        self.voice_endpoint = d.get("endpoint")
                                        self.voice_token = d.get("token")
                                        if voice_task is None or voice_task.done():
                                            voice_task = asyncio.create_task(manage_voice_connection())

                            elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                                break
                                
                        hb_task.cancel()
                        if voice_task: voice_task.cancel()
            except Exception as e:
                self.status = "Erro de conexão (Tentando reconectar...)"
                log.error(f"Erro FarmCall [Sessão {self.session_id}]: {e}")
            
            if not self._stop:
                self.status = "Reconectando em 10s..."
                await asyncio.sleep(10)

    def start(self):
        self._stop = False
        self.task = asyncio.create_task(self.run())

    async def stop(self):
        self._stop = True
        self.status = "Desconectado"
        if self.task:
            self.task.cancel()
        await self._send_log("🔴 **FarmCall Parado**.")

ACTIVE_WORKERS: dict[str, FarmWorker] = {}

# ---------------------------------------------------------------------------
# Helpers & Utilidades
# ---------------------------------------------------------------------------
def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    sec = full.setdefault(SECTION, {})
    for k, v in DEFAULTS.items():
        sec.setdefault(k, copy.deepcopy(v))
    sec.setdefault("embed_cfg", {})
    for k, v in DEFAULTS["embed_cfg"].items():
        sec["embed_cfg"].setdefault(k, copy.deepcopy(v))
    sec.setdefault("sessions", {})
    return sec

def _save(bot) -> None:
    bot.save_guild_config()

def _check_admin(interaction: discord.Interaction, bot) -> bool:
    if interaction.user.guild_permissions.administrator: return True
    cfg = _cfg(bot, interaction.guild_id)
    roles = cfg.get("staff_role_ids", [])
    if not roles: return False
    user_roles = [r.id for r in interaction.user.roles]
    return any(r in user_roles for r in roles)

async def _api_get(url: str, token: str) -> tuple[bool, dict | list | str]:
    headers = {"Authorization": token}
    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers) as resp:
            if resp.status == 200:
                return True, await resp.json()
            return False, await resp.text()

# ---------------------------------------------------------------------------
# Interfaces UI (Usuário e Sessões)
# ---------------------------------------------------------------------------
class CreateSessionModal(discord.ui.Modal, title="Adicionar Nova Conta"):
    name_input = discord.ui.TextInput(label="Nome da Conta (Apelido)", style=discord.TextStyle.short, required=True, placeholder="Ex: Conta Secundária")
    token_input = discord.ui.TextInput(label="Token da Conta", style=discord.TextStyle.short, required=True, placeholder="Cole o token aqui")

    def __init__(self, bot):
        super().__init__()
        self.bot = bot

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        token = self.token_input.value.strip().replace('"', '')
        name = self.name_input.value.strip()
        
        success, data = await _api_get("https://discord.com/api/v10/users/@me", token)
        if not success:
            await interaction.followup.send("❌ **Token Inválido!** Verifique e tente novamente.", ephemeral=True)
            return
            
        cfg = _cfg(self.bot, interaction.guild_id)
        session_id = uuid.uuid4().hex[:8]
        now = datetime.utcnow().isoformat()
        
        cfg["sessions"][session_id] = {
            "id": session_id,
            "owner_id": str(interaction.user.id),
            "name": f"{name} ({data.get('username')})",
            "token": token,
            "target_guild": None,
            "target_channel": None,
            "mute": True,
            "active": False,
            "created_at": now,
            "last_updated": now,
            "history": [f"[{now}] Conta cadastrada no sistema."],
            "status": "Configuração Pendente"
        }
        _save(self.bot)
        
        await interaction.followup.send(f"✅ Conta **{name}** adicionada com sucesso!\nAbra **Minhas Contas** no menu para configurar o canal e iniciá-la.", ephemeral=True)

class SessionManageView(discord.ui.View):
    def __init__(self, bot, session_id: str, guild_id: int):
        super().__init__(timeout=120)
        self.bot = bot
        self.session_id = session_id
        self.guild_id = guild_id
        
    async def _get_session(self):
        return _cfg(self.bot, self.guild_id)["sessions"].get(self.session_id)

    @discord.ui.button(label="Iniciar/Parar", style=discord.ButtonStyle.primary, emoji="🚀", row=0)
    async def btn_toggle(self, interaction: discord.Interaction, button: discord.ui.Button):
        session = await self._get_session()
        if not session: return await interaction.response.send_message("Sessão não encontrada.", ephemeral=True)
        
        if not session.get("target_channel"):
            return await interaction.response.send_message("❌ Você precisa configurar o canal de voz primeiro (Botão ⚙️)!", ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        cfg = _cfg(self.bot, self.guild_id)
        
        if session.get("active"):
            if self.session_id in ACTIVE_WORKERS:
                await ACTIVE_WORKERS[self.session_id].stop()
                del ACTIVE_WORKERS[self.session_id]
            cfg["sessions"][self.session_id]["active"] = False
            msg = "✅ Sessão **parada** com sucesso."
        else:
            if self.session_id in ACTIVE_WORKERS:
                await ACTIVE_WORKERS[self.session_id].stop()
            worker = FarmWorker(self.bot, self.guild_id, self.session_id, session)
            ACTIVE_WORKERS[self.session_id] = worker
            worker.start()
            cfg["sessions"][self.session_id]["active"] = True
            msg = "✅ Sessão **iniciada**. Ela se conectará na call em instantes."
            
        _save(self.bot)
        await interaction.edit_original_response(content=msg, embed=None, view=None)

    @discord.ui.button(label="Configurar Canal", style=discord.ButtonStyle.secondary, emoji="⚙️", row=0)
    async def btn_config(self, interaction: discord.Interaction, button: discord.ui.Button):
        session = await self._get_session()
        token = session["token"]
        await interaction.response.defer(ephemeral=True)
        success, guilds = await _api_get("https://discord.com/api/v10/users/@me/guilds", token)
        if not success:
            return await interaction.edit_original_response(content="❌ Token inválido. Remova e adicione a conta novamente.")
            
        view = discord.ui.View()
        view.add_item(ConfigGuildSelect(self.bot, token, self.session_id, guilds))
        await interaction.edit_original_response(content="**Passo 1:** Selecione o servidor onde a conta entrará.", embed=None, view=view)

    @discord.ui.button(label="Ver Logs", style=discord.ButtonStyle.secondary, emoji="📄", row=1)
    async def btn_logs(self, interaction: discord.Interaction, button: discord.ui.Button):
        session = await self._get_session()
        hist = session.get("history", [])
        txt = "\n".join(hist) if hist else "Nenhum log registrado."
        await interaction.response.send_message(f"**Histórico da Sessão:**\n```\n{txt[-1900:]}\n```", ephemeral=True)

    @discord.ui.button(label="Remover Conta", style=discord.ButtonStyle.danger, emoji="🗑️", row=1)
    async def btn_delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.session_id in ACTIVE_WORKERS:
            await ACTIVE_WORKERS[self.session_id].stop()
            del ACTIVE_WORKERS[self.session_id]
            
        cfg = _cfg(self.bot, self.guild_id)
        if self.session_id in cfg["sessions"]:
            del cfg["sessions"][self.session_id]
            _save(self.bot)
            
        await interaction.response.edit_message(content="✅ Conta removida permanentemente.", embed=None, view=None)

class UserSessionsSelect(discord.ui.Select):
    def __init__(self, bot, sessions: list[dict]):
        self.bot = bot
        options = []
        for s in sessions[:25]:
            status_emoji = "🟢" if s.get("active") else "🔴"
            options.append(discord.SelectOption(
                label=s["name"][:100], 
                value=s["id"], 
                description=f"Status: {s.get('status', 'Pendente')}"[:100], 
                emoji=status_emoji
            ))
            
        if not options:
            options.append(discord.SelectOption(label="Nenhuma conta encontrada", value="none"))
            
        super().__init__(placeholder="Selecione uma conta para gerenciar...", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            return await interaction.response.send_message("Nenhuma conta para gerenciar.", ephemeral=True)
            
        session_id = self.values[0]
        cfg = _cfg(self.bot, interaction.guild_id)
        session = cfg["sessions"].get(session_id)
        
        embed = discord.Embed(title=f"Conta: {session['name']}", color=0x2B2D31)
        embed.add_field(name="ID da Sessão", value=f"`{session_id}`")
        embed.add_field(name="Proprietário", value=f"<@{session['owner_id']}>")
        embed.add_field(name="Criada em", value=session.get("created_at", "Desconhecido")[:10])
        embed.add_field(name="Canal Alvo", value=f"`{session.get('target_channel', 'Não definido')}`")
        embed.add_field(name="Mute", value="Ligado" if session.get("mute") else "Desligado")
        embed.add_field(name="Status Atual", value=f"**{session.get('status', 'Desconhecido')}**")
        
        view = SessionManageView(self.bot, session_id, interaction.guild_id)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

# --- Fluxo de Configuração de Canal ---
class ConfigMuteView(discord.ui.View):
    def __init__(self, bot, session_id: str, guild_id: str, channel_id: str):
        super().__init__()
        self.bot = bot
        self.session_id = session_id
        self.guild_id = guild_id
        self.channel_id = channel_id

    async def _save_and_finish(self, interaction: discord.Interaction, mute: bool):
        cfg = _cfg(self.bot, interaction.guild_id)
        if self.session_id in cfg["sessions"]:
            cfg["sessions"][self.session_id].update({
                "target_guild": self.guild_id,
                "target_channel": self.channel_id,
                "mute": mute,
                "status": "Configurado, pronto para iniciar."
            })
            _save(self.bot)
            await interaction.response.edit_message(content="✅ **Canal configurado com sucesso!**\nVocê já pode iniciar a conexão no menu de gerenciamento.", view=None)

    @discord.ui.button(label="Entrar Mutado e Ensurdecido", style=discord.ButtonStyle.secondary, emoji="🔇")
    async def btn_mute(self, interaction: discord.Interaction, btn: discord.ui.Button):
        await self._save_and_finish(interaction, True)

    @discord.ui.button(label="Entrar com Microfone", style=discord.ButtonStyle.success, emoji="🔊")
    async def btn_unmute(self, interaction: discord.Interaction, btn: discord.ui.Button):
        await self._save_and_finish(interaction, False)

class ConfigChannelSelect(discord.ui.Select):
    def __init__(self, bot, session_id: str, guild_id: str, channels: list):
        self.bot = bot
        self.session_id = session_id
        self.target_guild = guild_id
        options = []
        vcs = [c for c in channels if c.get("type") in (2, 13)][:25]
        for ch in vcs:
            options.append(discord.SelectOption(label=ch["name"][:100], value=str(ch["id"]), emoji="🔊"))
        if not options:
            options.append(discord.SelectOption(label="Nenhum canal", value="none"))
        super().__init__(placeholder="Selecione o Canal de Voz...", options=options)

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none": return await interaction.response.defer()
        target_channel = self.values[0]
        view = ConfigMuteView(self.bot, self.session_id, self.target_guild, target_channel)
        await interaction.response.edit_message(content="**Passo 3:** Como a conta deve entrar na call?", view=view)

class ConfigGuildSelect(discord.ui.Select):
    def __init__(self, bot, token: str, session_id: str, guilds: list):
        self.bot = bot
        self.token = token
        self.session_id = session_id
        options = []
        for g in guilds[:25]:
            options.append(discord.SelectOption(label=g["name"][:100], value=str(g["id"])))
        super().__init__(placeholder="Selecione o Servidor...", options=options)

    async def callback(self, interaction: discord.Interaction):
        target_guild = self.values[0]
        await interaction.response.defer(ephemeral=True)
        success, channels = await _api_get(f"https://discord.com/api/v10/guilds/{target_guild}/channels", self.token)
        if not success:
            return await interaction.edit_original_response(content="❌ Erro ao buscar canais.", view=None)
        view = discord.ui.View()
        view.add_item(ConfigChannelSelect(self.bot, self.session_id, target_guild, channels))
        await interaction.edit_original_response(content="**Passo 2:** Selecione o Canal de Voz.", view=view)

# --- Menu Principal ---
class FarmMenuView(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot
        options = [discord.SelectOption(label=l, description=d, emoji=e, value=v) for l, d, e, v in _DROPDOWN_OPTIONS]
        select = discord.ui.Select(custom_id="farmcall:main_menu", placeholder="Selecione uma opção...", options=options)
        select.callback = self.select_callback
        self.add_item(select)

    async def select_callback(self, interaction: discord.Interaction):
        val = interaction.data["values"][0]
        user_id = str(interaction.user.id)
        cfg = _cfg(self.bot, interaction.guild_id)
        all_sessions = cfg.get("sessions", {})

        if val == "add_session":
            await interaction.response.send_modal(CreateSessionModal(self.bot))
            
        elif val == "my_sessions":
            my_sessions = [s for s in all_sessions.values() if s.get("owner_id") == user_id]
            if not my_sessions:
                return await interaction.response.send_message("❌ Você não tem nenhuma conta configurada. Use 'Adicionar Nova Conta'.", ephemeral=True)
            
            view = discord.ui.View()
            view.add_item(UserSessionsSelect(self.bot, my_sessions))
            await interaction.response.send_message("Selecione qual conta você deseja gerenciar:", view=view, ephemeral=True)
            
        elif val == "admin_panel":
            if not _check_admin(interaction, self.bot):
                return await interaction.response.send_message("❌ Você não tem permissão para visualizar todas as sessões.", ephemeral=True)
            
            sess_list = list(all_sessions.values())
            if not sess_list:
                return await interaction.response.send_message("Nenhuma sessão cadastrada no servidor.", ephemeral=True)
                
            view = discord.ui.View()
            view.add_item(UserSessionsSelect(self.bot, sess_list))
            await interaction.response.send_message("🛡️ **Painel Admin:** Selecione qualquer conta para gerenciar:", view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# Painel Administrativo de Configuração
# ---------------------------------------------------------------------------
def _fmt_ch(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id: return "Não Definido"
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else "`Canal removido`"

def _fmt_roles(guild: discord.Guild, ids: list[int]) -> str:
    if not ids: return "Não Definido"
    parts = [r.mention if (r := guild.get_role(rid)) else f"`{rid}`" for rid in ids]
    return ", ".join(parts)

async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = _cfg(bot, guild.id)
    embed = discord.Embed(title=f"Painel Farm Call - {guild.name}", color=0x2B2D31)
    embed.add_field(name="ℹ️ Informações", value=(
        f"Cargos Admin: {_fmt_roles(guild, cfg['staff_role_ids'])}\n"
        f"Canal do Menu: {_fmt_ch(guild, cfg['clone_channel_id'])}\n"
        f"Canal de Logs: {_fmt_ch(guild, cfg['log_channel_id'])}"
    ), inline=False)
    if guild.icon: embed.set_thumbnail(url=guild.icon.url)
    return embed

class _CanaisModal(discord.ui.Modal, title="Definir Canais"):
    clone_ch = discord.ui.TextInput(label="ID do Canal do Menu", required=False, max_length=25)
    log_ch = discord.ui.TextInput(label="ID do Canal de Logs", required=False, max_length=25)

    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict):
        super().__init__()
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        if cfg.get("clone_channel_id"): self.clone_ch.default = str(cfg["clone_channel_id"])
        if cfg.get("log_channel_id"): self.log_ch.default = str(cfg["log_channel_id"])

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        def parse(raw: str):
            raw = raw.strip().lstrip("<#").rstrip(">")
            return int(raw) if raw.isdigit() else None
        cfg["clone_channel_id"] = parse(self.clone_ch.value)
        cfg["log_channel_id"] = parse(self.log_ch.value)
        _save(self._bot)
        embed = await build_panel(guild, self._bot, {})
        await interaction.edit_original_response(embed=embed, view=ConfigView(self._bot, self._owner_id, self._module_slug))

async def _wait_for_set_roles(interaction: discord.Interaction, bot, owner_id: int, module_slug: str):
    guild = interaction.guild
    prompt = await interaction.channel.send(embed=discord.Embed(description="Mencione os cargos autorizados a administrar o FarmCall, ou digite `cancelar`.", color=0x2B2D31))
    try:
        msg = await bot.wait_for("message", check=lambda m: m.author.id == owner_id and m.channel.id == interaction.channel.id, timeout=60.0)
    except TimeoutError:
        return await prompt.delete()
    
    await prompt.delete()
    try: await msg.delete()
    except: pass
    
    if msg.content.strip().lower() == "cancelar": return
    mentioned = [r.id for r in msg.role_mentions]
    cfg = _cfg(bot, guild.id)
    cfg["staff_role_ids"] = mentioned
    _save(bot)
    embed = await build_panel(guild, bot, {})
    await interaction.edit_original_response(embed=embed, view=ConfigView(bot, owner_id, module_slug))

class _BtnEnviarMenu(discord.ui.Button):
    def __init__(self, bot, owner_id: int):
        super().__init__(label="Enviar Menu no Canal", style=discord.ButtonStyle.success, row=2)
        self.bot = bot
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id: return
        cfg = _cfg(self.bot, interaction.guild_id)
        ch_id = cfg.get("clone_channel_id")
        channel = interaction.guild.get_channel(ch_id) if ch_id else None
        
        if not channel:
            return await interaction.response.send_message("❌ Defina o Canal primeiro em 'Setar Canais'.", ephemeral=True)
            
        embed_cfg = cfg.get("embed_cfg", {})
        embed = discord.Embed(
            title=embed_cfg.get("title", "Farm Call 24/7"),
            description=embed_cfg.get("description", "Mantenha suas contas conectadas 24/7."),
            color=embed_cfg.get("color", 0xE6007A)
        )
        if embed_cfg.get("image_url"): embed.set_image(url=embed_cfg["image_url"])
        if embed_cfg.get("corner_image_url"): embed.set_thumbnail(url=embed_cfg["corner_image_url"])
        
        await channel.send(embed=embed, view=FarmMenuView(self.bot))
        await interaction.response.send_message(f"✅ Menu enviado com sucesso no canal {channel.mention}!", ephemeral=True)

class ConfigView(SectionConfigView):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(bot, owner_id, module_slug, section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS)
        self._build_buttons()

    def _build_buttons(self):
        guild_id = getattr(self.bot, "_last_guild_id", None)
        cfg = _cfg(self.bot, guild_id) if guild_id else {}
        btn_canais = discord.ui.Button(label="Setar Canais", style=discord.ButtonStyle.secondary, row=1)
        btn_canais.callback = lambda i: i.response.send_modal(_CanaisModal(self.bot, self.owner_id, self.module_slug, cfg))
        btn_cargos = discord.ui.Button(label="Setar Cargos (Admin)", style=discord.ButtonStyle.secondary, row=1)
        btn_cargos.callback = lambda i: asyncio.create_task(self._wrap_roles(i))
        self.add_item(btn_canais)
        self.add_item(btn_cargos)
        self.add_item(_BtnEnviarMenu(self.bot, self.owner_id))

    async def _wrap_roles(self, i):
        if i.user.id != self.owner_id: return
        await i.response.defer()
        await _wait_for_set_roles(i, self.bot, self.owner_id, self.module_slug)

# ===========================================================================
# Cog — Registra a view e faz o reconnect automático
# ===========================================================================
class FarmCallCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_view(FarmMenuView(self.bot))
        
        try:
            for guild in self.bot.guilds:
                cfg = _cfg(self.bot, guild.id)
                sessions = cfg.get("sessions", {})
                
                for session_id, data in sessions.items():
                    if data.get("active") and data.get("token"):
                        worker = FarmWorker(self.bot, guild.id, session_id, data)
                        ACTIVE_WORKERS[str(session_id)] = worker
                        worker.start()
                        log.info(f"[FarmCall] Reconectando Sessão {session_id} automaticamente.")
        except Exception as e:
            log.error(f"Erro ao auto-reconectar FarmCalls: {e}")

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(FarmCallCog(bot))