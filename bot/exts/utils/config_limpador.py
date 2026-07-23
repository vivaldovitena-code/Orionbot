from __future__ import annotations

import copy
import logging
import asyncio
import aiohttp
import time

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView, build_section_panel

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Metadados
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "Limpador de DM", "description": "Painel visual e automatizado do sistema de limpeza de DMs."}

SECTION     = "dmcleaner"
TITLE       = "Limpador de DM"
DESCRIPTION = "Configure o painel de limpeza de DMs do servidor."

_DROPDOWN_OPTIONS = [
    ("Configurar conta",   "Configure sua conta para usar o limpador",             "⚙️", "configurar_conta"),
    ("Limpar DM",          "Limpe uma DM com alguém específico",                    "🧹", "limpar_dm"),
    ("Limpar Tudo",        "Limpe e feche todas as DMs abertas e de amigos",        "🗑️", "limpar_tudo"),
    ("Excluir Amizades",   "Remove todos da sua lista de amigos",                   "❌", "excluir_amizades"),
    ("Limpar Servidores",  "Sai de todos os servidores",                            "🚪", "limpar_servidores"),
]

DEFAULTS: dict = {
    "enabled":          False,
    "staff_role_ids":   [],
    "panel_channel_id": None,
    "log_channel_id":   None,
    "user_tokens":      {},  
    "embed_cfg": {
        "title":          "Limpador de DM",
        "description":    "Limpe suas DMs, saia de servidores, exclua amizades...",
        "image_url":      "",
        "corner_image_url": "",
        "color":          0x9B59B6,
    },
}

# ---------------------------------------------------------------------------
# Helpers de config
# ---------------------------------------------------------------------------

def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    sec  = full.setdefault(SECTION, {})
    for k, v in DEFAULTS.items():
        sec.setdefault(k, copy.deepcopy(v))
    sec.setdefault("embed_cfg", {})
    for k, v in DEFAULTS["embed_cfg"].items():
        sec["embed_cfg"].setdefault(k, copy.deepcopy(v))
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


# ---------------------------------------------------------------------------
# Interface (Views e Modais) - Barra de Progresso
# ---------------------------------------------------------------------------

class StopCleaningView(discord.ui.View):
    def __init__(self, state: dict):
        super().__init__(timeout=None)
        self.state = state

    @discord.ui.button(label="Parar Limpeza", style=discord.ButtonStyle.danger, custom_id="stop_cleaning_btn")
    async def stop_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.state["cancelled"] = True
        button.disabled = True
        await interaction.response.edit_message(view=self)
        await interaction.followup.send("Limpeza cancelada. O bot parará no próximo lote.", ephemeral=True)


def generate_progress_embed(target_name: str, apagadas: int, falhas: int, total: int, start_time: float, state: dict) -> discord.Embed:
    is_cancelled = state.get("cancelled", False)
    is_finished = (apagadas + falhas >= total) and total > 0

    title = f"Limpando DM de {target_name}"

    percent = 0
    if total > 0:
        percent = int(((apagadas + falhas) / total) * 100)
        if percent > 100: percent = 100

    # Lógica de renderização da barra
    filled = int(percent / 10)
    empty = 10 - filled
    bar = "█" * filled + "░" * empty

    if is_cancelled:
        status_text = "Limpeza cancelada pelo usuário."
        header = "# Limpeza Cancelada"
        color = 0xFF0000
    elif is_finished:
        status_text = "Limpeza concluída."
        header = "# Limpeza Concluída"
        color = 0x00FF00
    else:
        status_text = "Limpando mensagens..."
        header = "# Limpeza em andamento"
        color = 0xFFFF00 # Amarelo padrão

    desc = (
        f"{header}\n"
        f"> [{bar}] {percent}%\n\n"
        f"**Status**\n"
        f"{status_text}"
    )

    embed = discord.Embed(title=title, description=desc, color=color)

    # Calculo de tempo decorrido
    elapsed = int(time.time() - start_time)
    h, rem = divmod(elapsed, 3600)
    m, s = divmod(rem, 60)
    time_str = f"{h:02d}:{m:02d}:{s:02d}"

    embed.add_field(name="Apagadas", value=f"{apagadas} de {total} msgs..", inline=True)
    embed.add_field(name="Falhas", value=f"{falhas} de {total} msgs..", inline=True)
    embed.add_field(name="Tempo decorrido", value=f"{time_str}", inline=False)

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
        await interaction.response.send_message("Token salvo com sucesso! Agora você pode usar as opções do menu.", ephemeral=True)


class _LimparDMModal(discord.ui.Modal, title="Limpar DM Específica"):
    channel_id = discord.ui.TextInput(
        label="ID do Canal da DM", 
        style=discord.TextStyle.short, 
        required=True, 
        placeholder="Insira o ID do canal privado/DM aqui"
    )

    def __init__(self, bot, token: str):
        super().__init__()
        self.bot = bot
        self.token = token

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        ch_id = self.channel_id.value.strip()
        
        asyncio.create_task(
            run_automation_task(
                self.bot, interaction.guild_id, interaction.user.id, 
                self.token, "limpar_dm", interaction.channel, target_id=ch_id
            )
        )
        await interaction.followup.send(f"Processo iniciado. Verifique suas DMs (Mensagens Diretas) com o bot para acompanhar o progresso em tempo real.", ephemeral=True)


# ---------------------------------------------------------------------------
# Engine de Automação
# ---------------------------------------------------------------------------

async def run_automation_task(bot, guild_id: int, user_id: int, token: str, action: str, channel: discord.TextChannel, target_id: str = None):
    headers = {
        "Authorization": token,
        "Content-Type": "application/json"
    }
    
    cfg = _cfg(bot, guild_id)
    log_ch_id = cfg.get("log_channel_id")
    status_channel = bot.get_channel(log_ch_id) if log_ch_id else channel

    # Tenta puxar o objeto user do bot para enviar DM com o tracker visual
    user_obj = bot.get_user(user_id)
    if not user_obj:
        try:
            user_obj = await bot.fetch_user(user_id)
        except:
            pass
    msg_channel = user_obj if user_obj else status_channel

    async with aiohttp.ClientSession() as session:
        async with session.get("https://discord.com/api/v9/users/@me", headers=headers) as resp:
            if resp.status != 200:
                await msg_channel.send(f"Falha ao iniciar ação: O token fornecido é inválido ou expirou.")
                return
            me_data = await resp.json()
            my_id = me_data.get("id")

        if action == "limpar_dm" and target_id:
            # Puxa informações do canal para ver o nome da pessoa na DM
            target_name = target_id
            async with session.get(f"https://discord.com/api/v9/channels/{target_id}", headers=headers) as ch_req:
                if ch_req.status == 200:
                    ch_data = await ch_req.json()
                    if ch_data.get("type") == 1 and ch_data.get("recipients"):
                        target_name = ch_data["recipients"][0].get("global_name") or ch_data["recipients"][0].get("username")
                    elif ch_data.get("name"):
                        target_name = ch_data.get("name")

            # Avisa que está escaneando e rastreando as mensagens primeiro
            scan_embed = discord.Embed(
                title=f"Limpando DM de {target_name}",
                description="> **Buscando histórico de mensagens...**\nIsso pode levar alguns segundos dependendo de quão antiga é a DM.",
                color=0xFFFF00
            )
            tracker_msg = await msg_channel.send(embed=scan_embed)

            messages_to_delete = []
            before_id = None
            
            # FASE 1: Coletar os IDs de todas as mensagens
            while True:
                url = f"https://discord.com/api/v9/channels/{target_id}/messages?limit=100"
                if before_id: url += f"&before={before_id}"
                    
                async with session.get(url, headers=headers) as m_resp:
                    if m_resp.status != 200: break
                    messages = await m_resp.json()
                    if not messages: break
                    
                    for msg in messages:
                        before_id = msg["id"]
                        if msg["author"]["id"] == my_id:
                            messages_to_delete.append(msg["id"])
                            
                    if len(messages) < 100: break
                    await asyncio.sleep(0.5)

            total_msgs = len(messages_to_delete)
            if total_msgs == 0:
                await tracker_msg.edit(embed=discord.Embed(title="Aviso", description="Não encontrei nenhuma mensagem sua nesta DM.", color=0xFF0000))
                return

            # FASE 2: Iniciar exclusão visual com embed
            state = {"cancelled": False}
            view = StopCleaningView(state)
            apagadas = 0
            falhas = 0
            start_time = time.time()
            last_update_time = time.time()

            # Envia a interface 0% atualizada
            init_embed = generate_progress_embed(target_name, apagadas, falhas, total_msgs, start_time, state)
            await tracker_msg.edit(embed=init_embed, view=view)

            for msg_id in messages_to_delete:
                if state["cancelled"]:
                    break
                    
                del_url = f"https://discord.com/api/v9/channels/{target_id}/messages/{msg_id}"
                async with session.delete(del_url, headers=headers) as del_resp:
                    if del_resp.status == 204: # 204 é No Content (Sucesso ao apagar)
                        apagadas += 1
                    elif del_resp.status == 429:
                        retry_after = (await del_resp.json()).get("retry_after", 2)
                        await asyncio.sleep(retry_after)
                        # Tentativa secundária
                        async with session.delete(del_url, headers=headers) as retry_resp:
                            if retry_resp.status == 204: apagadas += 1
                            else: falhas += 1
                    else:
                        falhas += 1

                # Delay anti-ban para a API do selfbot (o Discord derruba contas rápidas demais)
                await asyncio.sleep(1.0) 

                # Atualiza o Embed no Discord apenas a cada 4 segundos para evitar Rate Limit do próprio bot
                if (time.time() - last_update_time) > 4.0:
                    current_embed = generate_progress_embed(target_name, apagadas, falhas, total_msgs, start_time, state)
                    try:
                        await tracker_msg.edit(embed=current_embed, view=view)
                    except Exception: pass
                    last_update_time = time.time()

            # FASE 3: Finalização e ultima atualização
            view.stop_btn.disabled = True
            final_embed = generate_progress_embed(target_name, apagadas, falhas, total_msgs, start_time, state)
            try:
                await tracker_msg.edit(embed=final_embed, view=None if state["cancelled"] or (apagadas + falhas >= total_msgs) else view)
            except Exception: pass


        # Restante das funções de automação seguem sem alteração...
        elif action == "limpar_tudo":
            await status_channel.send(f"<@{user_id}> Varrendo sua lista de DMs abertas para fechar todas...")
            async with session.get("https://discord.com/api/v9/users/@me/channels", headers=headers) as ch_resp:
                if ch_resp.status == 200:
                    dms = await ch_resp.json()
                    closed = 0
                    for dm in dms:
                        dm_id = dm["id"]
                        del_url = f"https://discord.com/api/v9/channels/{dm_id}"
                        async with session.delete(del_url, headers=headers) as del_resp:
                            if del_resp.status == 429:
                                retry_after = (await del_resp.json()).get("retry_after", 2)
                                await asyncio.sleep(retry_after)
                                await session.delete(del_url, headers=headers)
                            closed += 1
                        await asyncio.sleep(1.2)
                    await status_channel.send(f"<@{user_id}> Faxina completa! Total de DMs fechadas/limpas: **{closed}**")
                else:
                    await status_channel.send(f"Erro ao coletar lista de DMs (Status: {ch_resp.status}).")

        elif action == "excluir_amizades":
            await status_channel.send(f"<@{user_id}> Localizando sua lista de amigos para remoção em massa...")
            async with session.get("https://discord.com/api/v9/users/@me/relationships", headers=headers) as rel_resp:
                if rel_resp.status == 200:
                    rels = await rel_resp.json()
                    removed = 0
                    for rel in rels:
                        if rel.get("type") == 1: 
                            f_id = rel["id"]
                            del_url = f"https://discord.com/api/v9/users/@me/relationships/{f_id}"
                            async with session.delete(del_url, headers=headers) as del_resp:
                                if del_resp.status == 429:
                                    retry_after = (await del_resp.json()).get("retry_after", 2)
                                    await asyncio.sleep(retry_after)
                                    await session.delete(del_url, headers=headers)
                                removed += 1
                            await asyncio.sleep(1.2)
                    await status_channel.send(f"<@{user_id}> Lista de amizades limpa! Total de amigos removidos: **{removed}**")
                else:
                    await status_channel.send(f"Erro ao coletar lista de amigos (Status: {rel_resp.status}).")

        elif action == "limpar_servidores":
            await status_channel.send(f"<@{user_id}> Listando todos os servidores em que sua conta está para sair...")
            async with session.get("https://discord.com/api/v9/users/@me/guilds", headers=headers) as g_resp:
                if g_resp.status == 200:
                    guilds = await g_resp.json()
                    left = 0
                    for g in guilds:
                        g_id = g["id"]
                        if int(g_id) == guild_id:
                            continue
                            
                        del_url = f"https://discord.com/api/v9/users/@me/guilds/{g_id}"
                        async with session.delete(del_url, headers=headers) as del_resp:
                            if del_resp.status == 429:
                                retry_after = (await del_resp.json()).get("retry_after", 2)
                                await asyncio.sleep(retry_after)
                                await session.delete(del_url, headers=headers)
                            left += 1
                        await asyncio.sleep(1.5)
                    await status_channel.send(f"<@{user_id}> Processo concluído! Você saiu de **{left}** servidores com sucesso.")
                else:
                    await status_channel.send(f"Erro ao buscar lista de servidores (Status: {g_resp.status}).")


# ---------------------------------------------------------------------------
# Lógica do Menu Dropdown
# ---------------------------------------------------------------------------

class _DMCleanerSelect(discord.ui.Select):
    def __init__(self) -> None:
        options = [
            discord.SelectOption(label=label, description=desc, emoji=emoji, value=value)
            for label, desc, emoji, value in _DROPDOWN_OPTIONS
        ]
        super().__init__(
            placeholder="Selecione uma ação",
            options=options,
            custom_id="dmcleaner:menu",
            min_values=1,
            max_values=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        action = self.values[0]
        
        if action == "configurar_conta":
            await interaction.response.send_modal(_ConfigurarContaModal(interaction.client))
            return

        cfg = _cfg(interaction.client, interaction.guild_id)
        user_token = cfg.get("user_tokens", {}).get(str(interaction.user.id))
        
        if not user_token:
            await interaction.response.send_message("Você ainda não configurou seu token. Selecione a opção 'Configurar conta' no menu primeiro.", ephemeral=True)
            return

        if action == "limpar_dm":
            await interaction.response.send_modal(_LimparDMModal(interaction.client, user_token))
            return

        await interaction.response.defer(ephemeral=True)
        asyncio.create_task(
            run_automation_task(
                interaction.client, interaction.guild_id, interaction.user.id, 
                user_token, action, interaction.channel
            )
        )
        await interaction.followup.send("Ação solicitada com sucesso! A automação iniciou em segundo plano.", ephemeral=True)


class DMCleanerMenuView(discord.ui.View):
    def __init__(self, bot) -> None:
        super().__init__(timeout=None)
        self._bot = bot
        self.add_item(_DMCleanerSelect())


# ---------------------------------------------------------------------------
# Painel principal
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = _cfg(bot, guild.id)

    embed = discord.Embed(title=f"Limpador de DM - {guild.name}", color=0x2B2D31)
    embed.add_field(
        name="Informações",
        value=(
            f"Cargos: {_fmt_roles(guild, cfg['staff_role_ids'])}\n"
            f"Canal Painel: {_fmt_ch(guild, cfg['panel_channel_id'])}\n"
            f"Canal Logs: {_fmt_ch(guild, cfg['log_channel_id'])}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Observações",
        value=(
            "Se você não definir um cargo, todos os usuários do seu servidor "
            "poderão usar o Limpador de DM."
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name} ©", icon_url=guild.icon.url if guild.icon else None)
    return embed


# ===========================================================================
# Modal de canais (Canal Painel + Canal Logs)
# ===========================================================================

class _CanaisModal(discord.ui.Modal, title="Definir Canais do Limpador de DM"):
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
# wait_for para definir cargos
# ===========================================================================

async def _wait_for_set_roles(
    interaction: discord.Interaction,
    bot,
    owner_id: int,
    module_slug: str,
) -> None:
    guild   = interaction.guild
    channel = interaction.channel

    prompt = discord.Embed(
        description=(
            "Mencione o(s) cargo(s) autorizado(s) a usar o Limpador de DM "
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

    embed = await build_panel(guild, bot, {})
    await interaction.edit_original_response(
        embed=embed, view=ConfigView(bot, owner_id, module_slug)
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
            title=cfg.get("title") or "Limpador de DM",
            description=cfg.get("description") or "",
            color=cfg.get("color", 0x9B59B6),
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
                "Defina o Canal Painel (em Setar Canais) antes de enviar.", ephemeral=True
            )
            return

        embed = self.builder.build_preview_embed(interaction.guild)
        view  = DMCleanerMenuView(self.builder.bot)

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
# ConfigView — painel de configuração principal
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
        full = self._bot.get_guild_config(interaction.guild_id)
        full[SECTION] = copy.deepcopy(DEFAULTS)
        _save(self._bot)
        embed = await build_panel(interaction.guild, self._bot, {})
        await interaction.edit_original_response(
            embed=embed, view=ConfigView(self._bot, self._owner_id, self._module_slug)
        )


class ConfigView(SectionConfigView):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=SECTION,
            title=TITLE,
            description=DESCRIPTION,
            defaults=DEFAULTS,
        )
        self._build_buttons()

    def _build_buttons(self) -> None:
        guild_id = getattr(self.bot, "_last_guild_id", None)
        cfg: dict = {}
        if guild_id:
            cfg = _cfg(self.bot, guild_id)

        self.add_item(_BtnSetarCanais(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnSetarCargos(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnConfigurarEmbed(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnResetarTudo(self.bot, self.owner_id, self.module_slug))


# ===========================================================================
# Cog — registra a view persistente do menu final
# ===========================================================================

class DMCleanerCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.add_view(DMCleanerMenuView(self.bot))


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(DMCleanerCog(bot))