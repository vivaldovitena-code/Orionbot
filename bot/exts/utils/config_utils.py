from __future__ import annotations

import copy
import logging
import asyncio
import aiohttp
import time
import base64

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView, build_section_panel

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Metadados
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "Clonador de Servidor", "description": "Painel visual e automatizado do sistema de clonagem de servidores."}

SECTION     = "servercloner"
TITLE       = "Clonador de Servidor"
DESCRIPTION = "Configure o painel de clonagem de servidores do bot."

_DROPDOWN_OPTIONS = [
    ("Configurar conta",   "Configure sua conta para usar o clonador",             "⚙️", "configurar_conta"),
    ("Servidor de Origem",  "ID do servidor de origem",                             "📥", "servidor_origem"),
    ("Servidor de Destino", "ID do servidor aonde ira a clonagem",                  "📤", "servidor_destino"),
    ("Começar Clonagem",    "Comece a clonagem do servidor",                        "🚀", "comecar_clonagem"),
]

DEFAULTS: dict = {
    "enabled":           False,
    "staff_role_ids":    [],
    "panel_channel_id": None,
    "log_channel_id":   None,
    "user_tokens":       {},
    "user_origins":      {},
    "user_destinations": {},
    "embed_cfg": {
        "title":         "Clonador de Servidor",
        "description":   "⚠️ Copie canais, cargos e categorias entre servidores com facilidade...",
        "image_url":     "",
        "corner_image_url": "",
        "color":         0x3498DB,
    },
}

# ---------------------------------------------------------------------------
# Helpers de config
# ---------------------------------------------------------------------------

def _cfg(bot, guild_id: int) -> dict:
    full = {}
    if hasattr(bot, "get_guild_config"):
        try:
            full = bot.get_guild_config(guild_id)
        except Exception:
            pass
    
    if not full and hasattr(bot, "get_config_section"):
        try:
            full = bot.get_config_section(guild_id, SECTION)
        except Exception:
            pass

    if not isinstance(full, dict):
        full = {}

    sec = full.setdefault(SECTION, {})
    for k, v in DEFAULTS.items():
        sec.setdefault(k, copy.deepcopy(v))
    sec.setdefault("embed_cfg", {})
    for k, v in DEFAULTS["embed_cfg"].items():
        sec["embed_cfg"].setdefault(k, copy.deepcopy(v))
    return sec


def _save(bot) -> None:
    if hasattr(bot, "save_guild_config"):
        try:
            bot.save_guild_config()
        except Exception:
            pass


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


# ---------------------------------------------------------------------------
# Interface (Views e Modais) - Barra de Progresso
# ---------------------------------------------------------------------------

class StopCloningView(discord.ui.View):
    def __init__(self, state: dict):
        super().__init__(timeout=None)
        self.state = state

    @discord.ui.button(label="Parar Clonagem", style=discord.ButtonStyle.danger, custom_id="stop_cloning_btn")
    async def stop_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.state["cancelled"] = True
        button.disabled = True
        await interaction.response.edit_message(view=self)
        await interaction.followup.send("🛑 Clonagem cancelada. O processo parará em instantes.", ephemeral=True)


def generate_progress_embed(step_name: str, executados: int, total: int, start_time: float, state: dict) -> discord.Embed:
    is_cancelled = state.get("cancelled", False)
    is_finished = (executados >= total) and total > 0

    title = f"Clonando: {step_name}"

    percent = 0
    if total > 0:
        percent = int((executados / total) * 100)
        if percent > 100: percent = 100

    filled = int(percent / 10)
    empty = 10 - filled
    bar = "🟩" * filled + "➖" * empty

    if is_cancelled:
        status_text = "Clonagem cancelada pelo usuário."
        header = "# Clonagem Cancelada"
        color = 0xFF0000
    elif is_finished:
        status_text = "Etapa concluída com sucesso."
        header = "# Etapa Concluída"
        color = 0x00FF00
    else:
        status_text = "Processando..."
        header = "# Em andamento"
        color = 0x3498DB

    desc = (
        f"{header}\n"
        f"> [{bar}] {percent}%\n\n"
        f"**Status**\n"
        f"{status_text}"
    )

    embed = discord.Embed(title=title, description=desc, color=color)

    elapsed = int(time.time() - start_time)
    h, rem = divmod(elapsed, 3600)
    m, s = divmod(rem, 60)
    time_str = f"{h:02d}:{m:02d}:{s:02d}"

    embed.add_field(name="Progresso", value=f"{executados} de {total}", inline=True)
    embed.add_field(name="Tempo decorrido", value=f"{time_str}", inline=True)

    return embed


class _ConfigurarContaModal(discord.ui.Modal, title="Configurar Token"):
    token = discord.ui.TextInput(label="Cole seu Token de Usuário aqui", style=discord.TextStyle.short, required=True)

    def __init__(self, bot):
        super().__init__()
        self.bot = bot

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.bot, interaction.guild_id)
        cfg["user_tokens"][str(interaction.user.id)] = self.token.value.strip()
        _save(self.bot)
        await interaction.response.send_message("✅ Token salvo com sucesso! Agora você pode definir as origens e destinos.", ephemeral=True)


class _ServidorOrigemModal(discord.ui.Modal, title="Definir Servidor de Origem"):
    server_id = discord.ui.TextInput(
        label="ID do Servidor de Origem", 
        style=discord.TextStyle.short, 
        required=True, 
        placeholder="Insira o ID do servidor que será clonado"
    )

    def __init__(self, bot):
        super().__init__()
        self.bot = bot

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.bot, interaction.guild_id)
        s_id = self.server_id.value.strip()
        cfg["user_origins"][str(interaction.user.id)] = s_id
        _save(self.bot)
        await interaction.response.send_message(f"📥 Servidor de origem definido para: `{s_id}`", ephemeral=True)


class _ServidorDestinoModal(discord.ui.Modal, title="Definir Servidor de Destino"):
    server_id = discord.ui.TextInput(
        label="ID do Servidor de Destino", 
        style=discord.TextStyle.short, 
        required=True, 
        placeholder="Insira o ID do servidor onde ira a clonagem"
    )

    def __init__(self, bot):
        super().__init__()
        self.bot = bot

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self.bot, interaction.guild_id)
        s_id = self.server_id.value.strip()
        cfg["user_destinations"][str(interaction.user.id)] = s_id
        _save(self.bot)
        await interaction.response.send_message(f"📤 Servidor de destino definido para: `{s_id}`", ephemeral=True)


# ---------------------------------------------------------------------------
# Engine de Automação de Clonagem
# ---------------------------------------------------------------------------

async def run_cloning_task(bot, guild_id: int, user_id: int, token: str, origem_id: str, destino_id: str, channel: discord.TextChannel):
    headers = {
        "Authorization": token,
        "Content-Type": "application/json"
    }
    
    cfg = _cfg(bot, guild_id)
    log_ch_id = cfg.get("log_channel_id")
    status_channel = bot.get_channel(log_ch_id) if log_ch_id else channel

    user_obj = bot.get_user(user_id)
    if not user_obj:
        try:
            user_obj = await bot.fetch_user(user_id)
        except Exception:
            pass
    msg_channel = user_obj if user_obj else status_channel

    async with aiohttp.ClientSession() as session:
        
        async def fetch_api(method, endpoint, **kwargs):
            url = f"https://discord.com/api/v9{endpoint}"
            while True:
                async with session.request(method, url, headers=headers, **kwargs) as resp:
                    if resp.status == 429:
                        try:
                            data = await resp.json()
                            retry_after = data.get("retry_after", 2)
                        except Exception:
                            retry_after = 2
                        await asyncio.sleep(retry_after)
                        continue
                    try:
                        return resp.status, await resp.json()
                    except Exception:
                        return resp.status, None

        # Validar token
        status, user_data = await fetch_api("GET", "/users/@me")
        if status != 200 or not isinstance(user_data, dict):
            await msg_channel.send("❌ Falha ao iniciar clonagem: O token fornecido é inválido ou expirou.")
            return

        tracker_msg = await msg_channel.send(embed=discord.Embed(
            title="Iniciando Processo de Clonagem",
            description="> 🔎 **Lendo estruturas do servidor de origem e destino...**",
            color=0x3498DB
        ))

        state = {"cancelled": False}
        view = StopCloningView(state)
        start_time = time.time()

        # Coletando Dados
        status_og, orig_guild = await fetch_api("GET", f"/guilds/{origem_id}")
        status_or, orig_roles = await fetch_api("GET", f"/guilds/{origem_id}/roles")
        status_oc, orig_channels = await fetch_api("GET", f"/guilds/{origem_id}/channels")
        status_dr, dest_roles = await fetch_api("GET", f"/guilds/{destino_id}/roles")
        status_dc, dest_channels = await fetch_api("GET", f"/guilds/{destino_id}/channels")

        # Validação de integridade do retorno
        if not (isinstance(orig_roles, list) and isinstance(orig_channels, list) and isinstance(dest_roles, list) and isinstance(dest_channels, list)):
            await tracker_msg.edit(embed=discord.Embed(
                title="Erro de Leitura",
                description="❌ Falha ao carregar canais e cargos. Verifique se os IDs dos servidores estão corretos e se a conta do token possui permissões administrativas em ambos.",
                color=0xFF0000
            ), view=None)
            return

        # ---- FASE 1: Apagar Canais Antigos ----
        total_apagar = len(dest_channels)
        apagados = 0
        for ch in dest_channels:
            if state["cancelled"]: break
            if isinstance(ch, dict) and "id" in ch:
                await fetch_api("DELETE", f"/channels/{ch['id']}")
                apagados += 1
                if apagados % 5 == 0 or apagados == total_apagar:
                    await tracker_msg.edit(embed=generate_progress_embed("Limpando Canais", apagados, total_apagar, start_time, state), view=view)

        # ---- FASE 2: Apagar Cargos Antigos ----
        roles_to_delete = [r for r in dest_roles if isinstance(r, dict) and r.get('name') != '@everyone' and not r.get('managed')]
        total_roles_apagar = len(roles_to_delete)
        roles_apagados = 0
        for r in roles_to_delete:
            if state["cancelled"]: break
            await fetch_api("DELETE", f"/guilds/{destino_id}/roles/{r['id']}")
            roles_apagados += 1
            if roles_apagados % 5 == 0 or roles_apagados == total_roles_apagar:
                await tracker_msg.edit(embed=generate_progress_embed("Limpando Cargos", roles_apagados, total_roles_apagar, start_time, state), view=view)

        # ---- FASE 3: Copiar Nome e Ícone ----
        if not state["cancelled"] and isinstance(orig_guild, dict):
            await tracker_msg.edit(embed=generate_progress_embed("Copiando Identidade (Nome/Ícone)", 0, 1, start_time, state), view=view)
            payload_guild = {}
            if "name" in orig_guild:
                payload_guild["name"] = orig_guild["name"]
            if orig_guild.get("icon"):
                try:
                    async with session.get(f"https://cdn.discordapp.com/icons/{origem_id}/{orig_guild['icon']}.png") as img_resp:
                        if img_resp.status == 200:
                            b64 = base64.b64encode(await img_resp.read()).decode('utf-8')
                            payload_guild["icon"] = f"data:image/png;base64,{b64}"
                except Exception:
                    pass
            if payload_guild:
                await fetch_api("PATCH", f"/guilds/{destino_id}", json=payload_guild)
            await tracker_msg.edit(embed=generate_progress_embed("Copiando Identidade (Nome/Ícone)", 1, 1, start_time, state), view=view)

        # ---- FASE 4: Criar Cargos ----
        role_map = {}
        role_map[origem_id] = destino_id  # Mapeia @everyone

        # IMPORTANTE: Ordenar da MAIOR posição para a MENOR posição (reverse=True)
        # O Discord insere novos cargos no fundo (pos 1), empurrando os anteriores para cima.
        orig_roles_sorted = sorted(
            [r for r in orig_roles if isinstance(r, dict)], 
            key=lambda x: x.get("position", 0), 
            reverse=True
        )
        
        total_roles_criar = len([r for r in orig_roles_sorted if r.get('name') != '@everyone' and not r.get('managed')])
        roles_criados = 0

        for r in orig_roles_sorted:
            if state["cancelled"]: break
            
            # Ajustar permissões do @everyone
            if r.get('name') == '@everyone':
                await fetch_api("PATCH", f"/guilds/{destino_id}/roles/{destino_id}", json={"permissions": str(r.get('permissions', 0))})
                continue
                
            if r.get('managed'):
                continue
            
            payload_role = {
                "name": r.get("name", "novo-cargo"),
                "permissions": str(r.get("permissions", 0)),  # Formatado como string bitfield
                "color": r.get("color", 0),
                "hoist": r.get("hoist", False),
                "mentionable": r.get("mentionable", False)
            }
            status, new_role = await fetch_api("POST", f"/guilds/{destino_id}/roles", json=payload_role)
            if status in (200, 201) and isinstance(new_role, dict) and "id" in new_role:
                role_map[r["id"]] = new_role["id"]
                roles_criados += 1
                if roles_criados % 3 == 0 or roles_criados == total_roles_criar:
                    await tracker_msg.edit(embed=generate_progress_embed("Criando Cargos", roles_criados, total_roles_criar, start_time, state), view=view)
        
        await tracker_msg.edit(embed=generate_progress_embed("Criando Cargos", roles_criados, total_roles_criar, start_time, state), view=view)

        # ---- FASE 5: Criar Categorias ----
        cat_map = {}
        orig_categories = sorted([c for c in orig_channels if isinstance(c, dict) and c.get("type") == 4], key=lambda x: x.get("position", 0))
        
        total_cats = len(orig_categories)
        cats_criadas = 0

        def build_channel_payload(ch, cat_id=None):
            payload = {
                "name": ch["name"],
                "type": ch["type"]
            }
            if ch.get("topic"): payload["topic"] = ch["topic"]
            if "bitrate" in ch: payload["bitrate"] = ch["bitrate"]
            if "user_limit" in ch: payload["user_limit"] = ch["user_limit"]
            if "nsfw" in ch: payload["nsfw"] = ch["nsfw"]
            if "rate_limit_per_user" in ch: payload["rate_limit_per_user"] = ch["rate_limit_per_user"]
            if cat_id: payload["parent_id"] = cat_id

            # Traduzindo Permissões do Canal/Categoria
            overwrites = []
            for ov in ch.get("permission_overwrites", []):
                # type 0 é cargo (role), type 1 é membro
                if str(ov.get("type")) == "0":
                    novo_id = role_map.get(ov["id"])
                    if novo_id:
                        overwrites.append({
                            "id": novo_id,
                            "type": 0,
                            "allow": str(ov.get("allow", 0)),
                            "deny": str(ov.get("deny", 0))
                        })
            if overwrites:
                payload["permission_overwrites"] = overwrites
            return payload

        for cat in orig_categories:
            if state["cancelled"]: break
            payload = build_channel_payload(cat)
            status, new_cat = await fetch_api("POST", f"/guilds/{destino_id}/channels", json=payload)
            if status in (200, 201) and isinstance(new_cat, dict) and "id" in new_cat:
                cat_map[cat["id"]] = new_cat["id"]
                cats_criadas += 1
                await tracker_msg.edit(embed=generate_progress_embed("Criando Categorias", cats_criadas, total_cats, start_time, state), view=view)

        # ---- FASE 6: Criar Canais ----
        orig_other_channels = sorted([c for c in orig_channels if isinstance(c, dict) and c.get("type") != 4], key=lambda x: x.get("position", 0))
        total_channels = len(orig_other_channels)
        ch_criados = 0

        for ch in orig_other_channels:
            if state["cancelled"]: break
            parent_id = cat_map.get(ch.get("parent_id"))
            payload = build_channel_payload(ch, parent_id)
            
            status, new_ch = await fetch_api("POST", f"/guilds/{destino_id}/channels", json=payload)
            if status in (200, 201):
                ch_criados += 1
                if ch_criados % 3 == 0 or ch_criados == total_channels:
                    await tracker_msg.edit(embed=generate_progress_embed("Criando Canais", ch_criados, total_channels, start_time, state), view=view)

        view.stop_btn.disabled = True
        final_embed = generate_progress_embed("Clonagem de Servidor Concluída", ch_criados, total_channels, start_time, state)
        if not state["cancelled"]:
            final_embed.description = "# 🚀 Clonagem Concluída com Sucesso!\nTodos os cargos, permissões, categorias e canais foram copiados na ordem exata."
            final_embed.color = 0x00FF00
            
        try:
            await tracker_msg.edit(embed=final_embed, view=None)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Lógica do Menu Dropdown do Clonador
# ---------------------------------------------------------------------------

class _ServerClonerSelect(discord.ui.Select):
    def __init__(self) -> None:
        options = [
            discord.SelectOption(label=label, description=desc, emoji=emoji, value=value)
            for label, desc, emoji, value in _DROPDOWN_OPTIONS
        ]
        super().__init__(
            placeholder="Selecione uma ação de clonagem",
            options=options,
            custom_id="servercloner:menu",
            min_values=1,
            max_values=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        action = self.values[0]
        
        if action == "configurar_conta":
            await interaction.response.send_modal(_ConfigurarContaModal(interaction.client))
            return

        cfg = _cfg(interaction.client, interaction.guild_id)
        user_id_str = str(interaction.user.id)
        user_token = cfg.get("user_tokens", {}).get(user_id_str)
        
        if not user_token:
            await interaction.response.send_message("❌ Você ainda não configurou seu token. Selecione a opção 'Configurar conta' no menu primeiro.", ephemeral=True)
            return

        if action == "servidor_origem":
            await interaction.response.send_modal(_ServidorOrigemModal(interaction.client))
            return
            
        if action == "servidor_destino":
            await interaction.response.send_modal(_ServidorDestinoModal(interaction.client))
            return

        if action == "comecar_clonagem":
            origem_id = cfg.get("user_origins", {}).get(user_id_str)
            destino_id = cfg.get("user_destinations", {}).get(user_id_str)

            if not origem_id or not destino_id:
                await interaction.response.send_message("❌ Você precisa definir tanto o **Servidor de Origem** quanto o **Servidor de Destino** antes de começar.", ephemeral=True)
                return

            await interaction.response.defer(ephemeral=True)
            asyncio.create_task(
                run_cloning_task(
                    interaction.client, interaction.guild_id, interaction.user.id, 
                    user_token, origem_id, destino_id, interaction.channel
                )
            )
            await interaction.followup.send("🚀 Processo de clonagem avançado iniciado! Acompanhe as mensagens privadas ou o canal atual.", ephemeral=True)


class ServerClonerMenuView(discord.ui.View):
    def __init__(self, bot) -> None:
        super().__init__(timeout=None)
        self._bot = bot
        self.add_item(_ServerClonerSelect())


# ---------------------------------------------------------------------------
# Painel principal
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = _cfg(bot, guild.id)

    embed = discord.Embed(title=f"Clonador de Servidor - {guild.name}", color=0x3498DB)
    embed.add_field(
        name="ℹ️ Informações",
        value=(
            f"Cargos Autorizados: {_fmt_roles(guild, cfg['staff_role_ids'])}\n"
            f"Canal Painel: {_fmt_ch(guild, cfg['panel_channel_id'])}\n"
            f"Canal Logs: {_fmt_ch(guild, cfg['log_channel_id'])}"
        ),
        inline=False,
    )
    embed.add_field(
        name="📝 Observações",
        value=(
            "Certifique-se de configurar os IDs de origem e destino corretamente "
            "através do menu interativo."
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name} ©", icon_url=guild.icon.url if guild.icon else None)
    return embed


# ===========================================================================
# View de Configuração Principal (Classe Requerida pelo menu.py)
# ===========================================================================

class ConfigView(SectionConfigView):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot, 
            owner_id, 
            module_slug, 
            section=SECTION, 
            title=TITLE, 
            description=DESCRIPTION
        )

    @discord.ui.button(label="Configurar Canais", style=discord.ButtonStyle.primary, row=1)
    async def config_canais_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _perm_check(interaction, self.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        cfg = _cfg(self.bot, interaction.guild_id)
        await interaction.response.send_modal(_CanaisModal(self.bot, self.owner_id, self.module_slug, cfg))

    @discord.ui.button(label="Personalizar Embed", style=discord.ButtonStyle.secondary, row=1)
    async def customize_embed_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _perm_check(interaction, self.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        cfg = _cfg(self.bot, interaction.guild_id)
        builder = EmbedBuilderView(self.bot, self.owner_id, self.module_slug, copy.deepcopy(cfg["embed_cfg"]))
        embed = builder.build_preview_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=builder)


# ===========================================================================
# Modal de canais (Canal Painel + Canal Logs)
# ===========================================================================

class _CanaisModal(discord.ui.Modal, title="Definir Canais do Clonador"):
    painel_ch = discord.ui.TextInput(label="ID do Canal Painel", required=False, max_length=25,
                                       placeholder="Canal onde o embed com o menu é enviado")
    log_ch    = discord.ui.TextInput(label="ID do Canal de Logs", required=False, max_length=25,
                                       placeholder="Canal onde ficam os registros de uso (opcional)")

    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict) -> None:
        super().__init__()
        self._bot         = bot
        self._owner_id    = owner_id
        self._module_slug = module_slug
        if cfg.get("panel_channel_id"):
            self.painel_ch.default = str(cfg["panel_channel_id"])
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

        cfg["panel_channel_id"] = self._parse_channel(guild, self.painel_ch.value)
        cfg["log_channel_id"]   = self._parse_channel(guild, self.log_ch.value)
        _save(self._bot)

        embed = await build_panel(guild, self._bot, {})
        await interaction.edit_original_response(
            embed=embed, view=ConfigView(self._bot, self._owner_id, self._module_slug)
        )


# ===========================================================================
# Editor de Embed (preview ao vivo)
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
            title=cfg.get("title") or "Clonador de Servidor",
            description=cfg.get("description") or "",
            color=cfg.get("color", 0x3498DB),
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

        ch_id   = cfg.get("panel_channel_id")
        channel = interaction.guild.get_channel(ch_id) if ch_id else None
        if not isinstance(channel, discord.TextChannel):
            await interaction.followup.send(
                "Defina o Canal Painel antes de enviar.", ephemeral=True
            )
            return

        embed = self.builder.build_preview_embed(interaction.guild)
        view  = ServerClonerMenuView(self.builder.bot)

        try:
            async for old in channel.history(limit=20):
                if old.author == interaction.guild.me:
                    await old.delete()
                    break
        except discord.HTTPException:
            pass

        await channel.send(embed=embed, view=view)
        await interaction.followup.send(f"Embed do clonador enviado em {channel.mention} com sucesso!", ephemeral=True)


class _BtnVoltarBuilder(discord.ui.Button):
    def __init__(self, builder: EmbedBuilderView) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self.builder.owner_id):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        guild = interaction.guild
        embed = await build_panel(guild, self.builder.bot, {})
        view = ConfigView(self.builder.bot, self.builder.owner_id, self.builder.module_slug)
        await interaction.response.edit_message(embed=embed, view=view)