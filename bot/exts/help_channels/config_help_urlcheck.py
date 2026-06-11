from __future__ import annotations

import asyncio
import copy
import random
import base64
import json
from dataclasses import dataclass, field
from typing import Any

import aiohttp
import discord
from discord.ext import commands, tasks

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Bio Checker",
    "description": "Verifica perfis via painel (dando cargo) ou automaticamente (removendo cargo de fraudes).",
}

SECTION     = "config_help_biochecker"
TITLE       = "Bio Checker"
DESCRIPTION = "Exige que membros mantenham um texto alvo em suas biografias/status."

DEFAULTS: dict[str, Any] = {
    "enabled":         False,
    "target_text":     "",
    "user_token":      "",
    "monitored_roles": [],
    "reward_role_id":  None,
    "log_channel_id":  None,
}

# ---------------------------------------------------------------------------
# Wizard — estado da sessao de criacao de painel
# ---------------------------------------------------------------------------

_WIZARD_STEPS = ["canal", "cargo", "titulo", "descricao", "banner"]

_WIZARD_PROMPTS = {
    "canal":     (
        "**Passo 1 de 5 — Canal de destino**\n"
        "Mencione ou envie o ID do canal onde o painel sera publicado.\n"
        "*Ex: `#verificacao` ou `123456789`*"
    ),
    "cargo":     (
        "**Passo 2 de 5 — Cargo de recompensa**\n"
        "Mencione ou envie o ID do cargo que sera entregue apos a verificacao.\n"
        "Digite `pular` para nao definir cargo.\n"
        "*Ex: `@Verificado` ou `123456789`*"
    ),
    "titulo":    (
        "**Passo 3 de 5 — Titulo do embed (opcional)**\n"
        "Envie o titulo que aparecera no painel.\n"
        "Digite `pular` para nao definir titulo.\n"
        "*Ex: `Verificacao de Bio`*"
    ),
    "descricao": (
        "**Passo 4 de 5 — Descricao do embed**\n"
        "Envie o texto principal do painel.\n"
        "*Ex: `Clique no botao abaixo para verificar se o link esta na sua bio.`*"
    ),
    "banner":    (
        "**Passo 5 de 5 — Banner (opcional)**\n"
        "Envie a imagem do banner: pode colar um link direto ou fazer upload.\n"
        "Se nao quiser banner, envie `pular`."
    ),
}


@dataclass
class PanelWizard:
    guild_id:          int
    user_id:           int
    origin_channel_id: int
    origin_message_id: int
    config_view_owner: int
    bot:               Any

    step:             str = "canal"
    target_channel:   discord.TextChannel | None = None
    reward_role:      discord.Role        | None = None
    titulo:           str = ""
    descricao:        str = ""
    banner_url:       str = ""
    wizard_msg_id:    int | None = None

    def next_step(self) -> str | None:
        idx = _WIZARD_STEPS.index(self.step)
        if idx + 1 < len(_WIZARD_STEPS):
            self.step = _WIZARD_STEPS[idx + 1]
            return self.step
        return None

    def build_preview_embed(self) -> discord.Embed:
        prompt = _WIZARD_PROMPTS[self.step]
        ch_val   = self.target_channel.mention if self.target_channel else "*aguardando...*"
        role_val = self.reward_role.mention    if self.reward_role    else "*aguardando...*"
        title_v  = f"`{self.titulo}`"          if self.titulo         else "*pular / aguardando...*"
        desc_v   = (
            f"`{self.descricao[:60]}...`" if len(self.descricao) > 60
            else (f"`{self.descricao}`" if self.descricao else "*aguardando...*")
        )
        ban_v = "Definido" if self.banner_url else "*aguardando...*"

        embed = discord.Embed(
            title="Criando Painel de Verificacao",
            description=prompt,
            color=0x5865F2,
        )
        embed.add_field(name="Canal",     value=ch_val,   inline=True)
        embed.add_field(name="Cargo",     value=role_val, inline=True)
        embed.add_field(name="Titulo",    value=title_v,  inline=True)
        embed.add_field(name="Descricao", value=desc_v,   inline=True)
        embed.add_field(name="Banner",    value=ban_v,    inline=True)
        embed.add_field(name="\u200b",    value="\u200b", inline=True)
        embed.set_footer(text="Preview do painel abaixo")
        return embed

    def build_final_panel_embed(self) -> discord.Embed:
        embed = discord.Embed(
            description=self.descricao,
            color=0x2B2D31,
        )
        if self.titulo:
            embed.title = self.titulo
        if self.banner_url:
            embed.set_image(url=self.banner_url)
        return embed

    def is_complete(self) -> bool:
        # titulo agora e opcional — apenas canal e descricao sao obrigatorios
        return bool(self.target_channel and self.descricao)


_wizard_sessions: dict[tuple[int, int], PanelWizard] = {}


def _get_wizard(guild_id: int, user_id: int) -> PanelWizard | None:
    return _wizard_sessions.get((guild_id, user_id))


def _set_wizard(wizard: PanelWizard) -> None:
    _wizard_sessions[(wizard.guild_id, wizard.user_id)] = wizard


def _clear_wizard(guild_id: int, user_id: int) -> None:
    _wizard_sessions.pop((guild_id, user_id), None)


# ---------------------------------------------------------------------------
# Sessao de adicionar cargos via chat
# ---------------------------------------------------------------------------

_cargo_sessions: dict[tuple[int, int], "_CargoSession"] = {}


@dataclass
class _CargoSession:
    guild_id:          int
    user_id:           int
    origin_channel_id: int
    config_view:       "ConfigView"
    bot_msg_id:        int | None = None


def _get_cargo_session(guild_id: int, user_id: int) -> "_CargoSession | None":
    return _cargo_sessions.get((guild_id, user_id))


def _set_cargo_session(session: "_CargoSession") -> None:
    _cargo_sessions[(session.guild_id, session.user_id)] = session


def _clear_cargo_session(guild_id: int, user_id: int) -> None:
    _cargo_sessions.pop((guild_id, user_id), None)


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------

def _hook_bot_close(bot: Any) -> None:
    if hasattr(bot, "_biochecker_shutdown_hooked"):
        return
    bot._biochecker_shutdown_hooked = True
    original_close = bot.close

    async def custom_close(*args, **kwargs):
        await close_http_session()
        await original_close(*args, **kwargs)

    bot.close = custom_close


def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    _hook_bot_close(bot)
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = copy.deepcopy(value)
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


def _status_label(val: bool) -> str:
    return "Ativo" if val else "Inativo"


async def _safe_defer(interaction: discord.Interaction) -> None:
    if not interaction.response.is_done():
        await interaction.response.defer()


def _contains_target(bio: str, status: str, target: str) -> tuple[bool, str]:
    t = target.lower()
    if status and t in status.lower():
        return True, f"Status Customizado:\n`{status}`"
    if bio and t in bio.lower():
        return True, f"Bio Geral:\n`{bio}`"
    return False, ""


async def _log(guild: discord.Guild, bot: Any, channel_id: int, description: str, title: str, color: int):
    ch = guild.get_channel(channel_id)
    if ch and isinstance(ch, discord.TextChannel):
        embed = discord.Embed(title=title, description=description, color=color)
        try:
            await ch.send(embed=embed)
        except discord.HTTPException:
            pass


def _monitored_summary(cfg: dict, guild: discord.Guild) -> str:
    role_ids = cfg.get("monitored_roles", [])
    if not role_ids:
        return "Nenhum"
    parts = []
    for rid in role_ids:
        role = guild.get_role(rid)
        if not role:
            continue
        count = len([m for m in role.members if not m.bot])
        parts.append(f"<@&{rid}> ({count} membros)")
    return "\n".join(parts) if parts else "Nenhum"


def _build_checklist(cfg: dict, guild: discord.Guild) -> str:
    items = [
        ("Texto alvo definido",              bool(cfg.get("target_text", ""))),
        ("Token salvo",                      bool(cfg.get("user_token", ""))),
        ("Canal de logs configurado",        bool(cfg.get("log_channel_id"))),
        ("Cargo de recompensa definido",     bool(cfg.get("reward_role_id"))),
        ("Cargos monitorados selecionados",  bool(cfg.get("monitored_roles", []))),
        ("Modulo ativo",                     cfg.get("enabled", False)),
    ]
    lines = []
    for label, ok in items:
        mark = "+" if ok else "-"
        lines.append(f"`{mark}` {label}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# HTTP — conta de usuario
# ---------------------------------------------------------------------------

_http_session: aiohttp.ClientSession | None = None

_super_properties = {
    "os": "Windows", "browser": "Chrome", "device": "",
    "system_locale": "en-US",
    "browser_user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "browser_version": "124.0.0.0", "os_version": "10",
    "referrer": "", "referring_domain": "",
    "referrer_current": "", "referring_domain_current": "",
    "release_channel": "stable", "client_build_number": 285000,
    "client_event_source": None,
}
_encoded_properties = base64.b64encode(json.dumps(_super_properties).encode()).decode()

_USER_AGENT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "X-Super-Properties": _encoded_properties,
    "X-Discord-Locale": "en-US",
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Sec-Ch-Ua": '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
}


def _get_http_session() -> aiohttp.ClientSession:
    global _http_session
    if _http_session is None or _http_session.closed:
        timeout = aiohttp.ClientTimeout(total=15)
        _http_session = aiohttp.ClientSession(headers=_USER_AGENT_HEADERS, timeout=timeout)
    return _http_session


async def close_http_session() -> None:
    global _http_session
    if _http_session and not _http_session.closed:
        await _http_session.close()
        _http_session = None


async def _fetch_bio_via_user_account(
    user_id: int,
    token: str,
    *,
    max_retries: int = 3,
) -> tuple[str, str]:
    if not token:
        return "", "Nenhum token fornecido."
    session = _get_http_session()
    url     = f"https://discord.com/api/v10/users/{user_id}/profile"
    headers = {"Authorization": token}

    for attempt in range(1, max_retries + 1):
        try:
            async with session.get(url, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    bio  = data.get("user_profile", {}).get("bio", "") or ""
                    return bio, ""
                elif resp.status == 401:
                    return "", "Token invalido ou expirado (Erro 401)."
                elif resp.status == 403:
                    return "", "Perfil bloqueado para a conta leitora (Erro 403)."
                elif resp.status == 429:
                    try:
                        body        = await resp.json()
                        retry_after = float(body.get("retry_after", 5.0))
                        is_global   = body.get("global", False)
                    except Exception:
                        retry_after = 5.0
                        is_global   = False
                    jitter = random.uniform(0.5, 2.0)
                    wait   = (retry_after + 2.0 + jitter) if is_global else (retry_after + jitter)
                    await asyncio.sleep(wait)
                    if attempt == max_retries:
                        scope = "global (IP)" if is_global else "local"
                        return "", f"Rate limit {scope} persistente."
                    continue
                else:
                    return "", f"Falha na requisicao (Status: {resp.status})."
        except asyncio.TimeoutError:
            return "", "Timeout na requisicao."
        except aiohttp.ClientConnectionError as e:
            return "", f"Erro de conexao: {e}"
        except Exception as e:
            return "", f"Erro interno: {e}"

    return "", "Numero maximo de tentativas atingido."


# ---------------------------------------------------------------------------
# Verificacao direta de um membro
# ---------------------------------------------------------------------------

async def _verify_profile_local(
    member: discord.Member,
    target_text: str,
    user_token: str,
) -> tuple[bool, str]:
    if not target_text:
        return True, "Nenhum texto alvo configurado. Verificacao ignorada."

    status_text = ""
    for activity in member.activities:
        if isinstance(activity, discord.CustomActivity):
            status_text = activity.state or ""
            break

    aprovado, fonte = _contains_target("", status_text, target_text)
    if aprovado:
        return True, f"Texto encontrado no {fonte}"

    if user_token:
        bio_text, erro_bio = await _fetch_bio_via_user_account(member.id, user_token)
        aprovado, fonte = _contains_target(bio_text, "", target_text)
        if aprovado:
            return True, f"Texto encontrado na {fonte}"
        if erro_bio:
            return False, f"Texto nao encontrado. (Erro na leitura: {erro_bio})"

    reason = "Texto alvo nao encontrado no Status ou na Bio."
    if not user_token:
        reason += " (Sem token configurado, a Bio nao pode ser lida)."
    return False, reason


# ---------------------------------------------------------------------------
# Loop de varredura automatica a cada 5 segundos
# ---------------------------------------------------------------------------

class _AutoScanTask:
    """
    Gerencia a tarefa de varredura automatica por guild.
    Para cada guild com modulo ativo e cargos monitorados,
    verifica os membros com esses cargos a cada 5 segundos.
    """

    def __init__(self, bot: Any) -> None:
        self.bot  = bot
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()

    async def _loop(self) -> None:
        while True:
            try:
                await self._run_once()
            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"[BioChecker] Erro no loop de varredura: {e}")
            await asyncio.sleep(5)

    async def _run_once(self) -> None:
        for guild in self.bot.guilds:
            cfg = _cfg(self.bot, guild.id)
            if not cfg.get("enabled", False):
                continue

            target_text   = cfg.get("target_text", "")
            monitored_ids = cfg.get("monitored_roles", [])
            user_token    = cfg.get("user_token", "")
            log_ch        = cfg.get("log_channel_id")

            if not target_text or not monitored_ids:
                continue

            for role_id in monitored_ids:
                role = guild.get_role(role_id)
                if not role:
                    continue

                for member in list(role.members):
                    if member.bot:
                        continue
                    await self._check_member(member, guild, cfg, target_text, user_token, role, log_ch)
                    # Pequeno delay entre membros para nao sobrecarregar a API
                    await asyncio.sleep(0.1)

    async def _check_member(
        self,
        member: discord.Member,
        guild: discord.Guild,
        cfg: dict,
        target_text: str,
        user_token: str,
        role: discord.Role,
        log_ch: int | None,
    ) -> None:
        aprovado, reason = await _verify_profile_local(member, target_text, user_token)
        if not aprovado:
            try:
                await member.remove_roles(role, reason="Bio Checker: Texto removido/ausente do perfil.")
                if log_ch:
                    await _log(
                        guild, self.bot, log_ch,
                        f"Cargo **{role.name}** removido de {member.mention}.\n"
                        f"Motivo: O texto `{target_text}` nao foi encontrado no perfil.",
                        title="Cargo Monitorado Removido (Bio Checker)",
                        color=0xE74C3C,
                    )
            except discord.HTTPException:
                pass


# Instancia global da tarefa — criada no setup()
_auto_scan: _AutoScanTask | None = None


# ---------------------------------------------------------------------------
# build_panel — embed de configuracao
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)

    enabled         = cfg.get("enabled", False)
    target_text     = cfg.get("target_text", "")
    user_token      = cfg.get("user_token", "")
    monitored_roles = cfg.get("monitored_roles", [])
    reward_role_id  = cfg.get("reward_role_id")
    log_channel_id  = cfg.get("log_channel_id")

    text_display      = f"`{target_text}`"      if target_text    else "<a:81101loading:1513668187659567294>"
    token_display     = "Salvo e pronto"         if user_token     else "<a:81101loading:1513668187659567294>"
    log_display       = f"<#{log_channel_id}>"   if log_channel_id else "<a:81101loading:1513668187659567294>"
    reward_display    = f"<@&{reward_role_id}>"  if reward_role_id else "<a:81101loading:1513668187659567294>"
    monitored_display = _monitored_summary(cfg, guild)
    checklist         = _build_checklist(cfg, guild)

    # Cor baseada apenas no estado ativo/inativo
    color = 0x2ECC71 if enabled else 0xE74C3C

    embed = discord.Embed(
        title=f"Bio Checker — {_status_label(enabled)}",
        color=color,
    )
    embed.add_field(
        name="<:info:1513674628629794889> Como funciona",
        value=(
            "Painel publico: membros clicam em Verificar e recebem o cargo de recompensa se o texto alvo "
            "estiver na bio ou no status.\n"
            "Varredura automatica: roda a cada 5 segundos e remove os cargos monitorados de quem apagar o texto."
        ),
        inline=False,
    )
    embed.add_field(name="Texto Alvo",          value=text_display,   inline=True)
    embed.add_field(name="Token",               value=token_display,  inline=True)
    embed.add_field(name="Canal de Logs",       value=log_display,    inline=True)
    embed.add_field(name="Cargo de Recompensa", value=reward_display, inline=True)
    embed.add_field(name="\u200b",              value="\u200b",       inline=True)
    embed.add_field(name="\u200b",              value="\u200b",       inline=True)
    embed.add_field(
        name=f"Cargos Monitorados ({len(monitored_roles)} selecionados)",
        value=monitored_display,
        inline=False,
    )
    embed.add_field(name="<:info:1513674628629794889> Status de Configuracao", value=checklist, inline=False)

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text=f"{guild.name}  •  Use os botoes abaixo para configurar",
        icon_url=guild.icon.url if guild.icon else None,
    )

    view = ConfigView(bot, owner_id or 0, guild_id=guild.id)
    return embed, view


async def _respond_and_refresh(interaction: discord.Interaction, view: "ConfigView") -> None:
    embed, new_view = await build_panel(
        interaction.guild,
        view.bot,
        view.bot.get_guild_config(interaction.guild_id),
        owner_id=view.owner_id,
    )
    new_view._channel_id = view._channel_id
    new_view._message_id = view._message_id

    is_modal = interaction.type == discord.InteractionType.modal_submit
    if not is_modal and interaction.message:
        new_view._channel_id = interaction.message.channel.id
        new_view._message_id = interaction.message.id
        await interaction.response.edit_message(embed=embed, view=new_view)
        return

    await _safe_defer(interaction)
    if new_view._channel_id and new_view._message_id:
        try:
            channel = interaction.guild.get_channel(new_view._channel_id)
            if channel:
                msg = await channel.fetch_message(new_view._message_id)
                await msg.edit(embed=embed, view=new_view)
        except (discord.NotFound, discord.HTTPException):
            pass


# ---------------------------------------------------------------------------
# ConfigView — layout igual ao print:
#   Row 0: [Ativar/Desativar] [Setar Mensagem] [Canal Logs] [Setar Cargos] [Ver Mensagem]
#   Row 1: [Criar Painel]     [Resetar Tudo]
# ---------------------------------------------------------------------------

class ConfigView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, *, guild_id: int | None = None):
        super().__init__(timeout=300)
        self.bot         = bot
        self.owner_id    = owner_id
        self.guild_id    = guild_id
        self._channel_id: int | None = None
        self._message_id: int | None = None

        cfg     = _cfg(bot, guild_id) if guild_id else copy.deepcopy(DEFAULTS)
        enabled = cfg.get("enabled", False)

        # Row 0 — 5 botoes lado a lado
        self.add_item(_ToggleButton(enabled))       # Ativar / Desativar
        self.add_item(_SetTargetTextButton())        # Setar Mensagem (texto alvo + token)
        self.add_item(_SetLogChannelButton())        # Canal Logs
        self.add_item(_SetCargosButton())            # Setar Cargos (via chat)
        self.add_item(_VerMensagemButton())          # Ver Mensagem (criar painel publico)

        # Row 1 — 2 botoes
        self.add_item(_CreateVerifyPanelButton())    # Enviar Mensagem (publica o painel)
        self.add_item(_ResetButton())                # Resetar Tudo

    def _check(self, interaction: discord.Interaction) -> bool:
        return _perm_check(interaction, self.owner_id)

    def _store(self, interaction: discord.Interaction) -> None:
        if interaction.message:
            self._channel_id = interaction.message.channel.id
            self._message_id = interaction.message.id


# ---------------------------------------------------------------------------
# Row 0 — Botoes
# ---------------------------------------------------------------------------

class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool):
        super().__init__(
            label="Desativar Modulo" if active else "Ativar Modulo",
            style=discord.ButtonStyle.secondary,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        cfg            = _cfg(v.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(v.bot)

        # Inicia ou para a varredura conforme o estado
        if _auto_scan:
            if cfg["enabled"]:
                _auto_scan.start()
            # Nao paramos o loop ao desativar pois outras guilds podem estar ativas

        await _respond_and_refresh(interaction, v)


class _SetTargetTextButton(discord.ui.Button):
    """Abre modal para definir texto alvo e token (os dois campos essenciais)."""

    def __init__(self):
        super().__init__(
            label="Setar Texto",
            style=discord.ButtonStyle.secondary,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        await interaction.response.send_modal(_TargetAndTokenModal(v))


class _SetLogChannelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Canal Logs",
            style=discord.ButtonStyle.secondary,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        await interaction.response.send_modal(_LogChannelModal(v))


class _SetCargosButton(discord.ui.Button):
    """
    Inicia o fluxo de adicionar/remover cargos monitorados via chat.
    O bot envia um embed com instrucoes e o admin responde com @cargo ou
    'remover @cargo'. Digitar 'cancelar' encerra o fluxo.
    """

    def __init__(self):
        super().__init__(
            label="Setar Cargos",
            style=discord.ButtonStyle.secondary,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)

        # Cancela sessao anterior se existir
        existing = _get_cargo_session(interaction.guild_id, interaction.user.id)
        if existing and existing.bot_msg_id:
            try:
                ch = interaction.guild.get_channel(existing.origin_channel_id)
                if ch:
                    old = await ch.fetch_message(existing.bot_msg_id)
                    await old.delete()
            except Exception:
                pass
        _clear_cargo_session(interaction.guild_id, interaction.user.id)

        cfg      = _cfg(v.bot, interaction.guild_id)
        role_ids = cfg.get("monitored_roles", [])

        # Lista cargos atuais
        if role_ids:
            current_lines = []
            for rid in role_ids:
                role = interaction.guild.get_role(rid)
                if role:
                    current_lines.append(f"<@&{rid}>")
            current_text = "Cargos atuais: " + ", ".join(current_lines) if current_lines else "Nenhum cargo monitorado ainda."
        else:
            current_text = "Nenhum cargo monitorado ainda."

        embed = discord.Embed(
            title="Gerenciar Cargos Monitorados",
            color=0x5865F2,
        )
        embed.description = (
            f"Envie no chat o (@cargo/id) do cargo desejado! **Envie apenas 1 por vez!**\n\n"
            f"Ou digite `remover` e mencione o cargo na frente para remover o cargo da lista!\n\n"
            f"Para cancelar a operacao digite: `cancelar`"
        )
        embed.set_footer(text="So voce pode ver esta mensagem")

        await interaction.response.send_message(embed=embed, ephemeral=True)

        # Armazena sessao (a msg e ephemeral entao nao temos o ID disponivel de forma fiavel)
        session = _CargoSession(
            guild_id          = interaction.guild_id,
            user_id           = interaction.user.id,
            origin_channel_id = interaction.message.channel.id,
            config_view       = v,
        )
        _set_cargo_session(session)


class _VerMensagemButton(discord.ui.Button):
    """Abre o wizard de criacao do painel publico."""

    def __init__(self):
        super().__init__(
            label="Ver Mensagem",
            style=discord.ButtonStyle.primary,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)

        # Mostra preview do painel atual ou avisa que nao ha painel configurado
        cfg = _cfg(v.bot, interaction.guild_id)
        target_text = cfg.get("target_text", "")
        if not target_text:
            await interaction.response.send_message(
                "Configure o Texto Alvo antes de visualizar o painel.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="Preview do Painel de Verificacao",
            description=(
                f"Texto alvo: `{target_text}`\n"
                f"Cargo de recompensa: {'<@&' + str(cfg['reward_role_id']) + '>' if cfg.get('reward_role_id') else 'Nao definido'}\n\n"
                "Use **Criar Painel de Verificacao** para publicar o painel em um canal."
            ),
            color=0x2B2D31,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


# ---------------------------------------------------------------------------
# Row 1 — Botoes
# ---------------------------------------------------------------------------

class _CreateVerifyPanelButton(discord.ui.Button):
    """Inicia o wizard de criacao do painel publico."""

    def __init__(self):
        super().__init__(
            label="Criar Painel de Verificacao",
            style=discord.ButtonStyle.success,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)

        # Cancela wizard anterior se existir
        existing = _get_wizard(interaction.guild_id, interaction.user.id)
        if existing and existing.wizard_msg_id:
            try:
                ch = interaction.guild.get_channel(existing.origin_channel_id)
                if ch:
                    old_msg = await ch.fetch_message(existing.wizard_msg_id)
                    await old_msg.delete()
            except Exception:
                pass
        _clear_wizard(interaction.guild_id, interaction.user.id)

        wizard = PanelWizard(
            guild_id          = interaction.guild_id,
            user_id           = interaction.user.id,
            origin_channel_id = interaction.message.channel.id,
            origin_message_id = interaction.message.id,
            config_view_owner = v.owner_id,
            bot               = v.bot,
        )
        _set_wizard(wizard)

        preview_embed = wizard.build_preview_embed()
        wizard_view   = _WizardView(wizard)

        await interaction.response.send_message(
            embed=preview_embed,
            view=wizard_view,
        )
        sent = await interaction.original_response()
        wizard.wizard_msg_id = sent.id


class _ResetButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Resetar Tudo",
            style=discord.ButtonStyle.danger,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            return
        v._store(interaction)
        cfg = _cfg(v.bot, interaction.guild_id)
        cfg.update({
            "target_text":     "",
            "user_token":      "",
            "monitored_roles": [],
            "reward_role_id":  None,
            "log_channel_id":  None,
        })
        _save(v.bot)
        await _respond_and_refresh(interaction, v)


# ---------------------------------------------------------------------------
# Wizard — View
# ---------------------------------------------------------------------------

class _WizardView(discord.ui.View):
    def __init__(self, wizard: PanelWizard):
        super().__init__(timeout=300)
        self.wizard = wizard
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        self.clear_items()
        w = self.wizard
        if w.is_complete():
            self.add_item(_WizardConfirmButton())
        self.add_item(_WizardCancelButton())
        if w.target_channel:
            self.add_item(_WizardEditButton("canal",     "Alterar Canal",     row=1))
        if w.reward_role:
            self.add_item(_WizardEditButton("cargo",     "Alterar Cargo",     row=1))
        if w.titulo:
            self.add_item(_WizardEditButton("titulo",    "Alterar Titulo",    row=1))
        if w.descricao:
            self.add_item(_WizardEditButton("descricao", "Alterar Descricao", row=1))
        if w.banner_url:
            self.add_item(_WizardEditButton("banner",    "Alterar Banner",    row=1))


class _WizardConfirmButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Confirmar e Publicar", style=discord.ButtonStyle.success, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: _WizardView = self.view
        w = v.wizard
        if interaction.user.id != w.user_id:
            await interaction.response.send_message("Apenas quem iniciou o wizard pode confirmar.", ephemeral=True)
            return
        if not w.is_complete():
            await interaction.response.send_message("Preencha canal e descricao antes de confirmar.", ephemeral=True)
            return

        await interaction.response.defer()

        cfg = _cfg(w.bot, w.guild_id)
        if w.reward_role:
            cfg["reward_role_id"] = w.reward_role.id
            _save(w.bot)

        panel_embed = w.build_final_panel_embed()
        panel_view  = VerifyPanelView(w.bot)
        await w.target_channel.send(embed=panel_embed, view=panel_view)

        try:
            ch  = interaction.guild.get_channel(w.origin_channel_id)
            msg = await ch.fetch_message(w.wizard_msg_id)
            await msg.delete()
        except Exception:
            pass

        _clear_wizard(w.guild_id, w.user_id)

        try:
            origin_ch  = interaction.guild.get_channel(w.origin_channel_id)
            origin_msg = await origin_ch.fetch_message(w.origin_message_id)
            new_embed, new_view = await build_panel(
                interaction.guild, w.bot, cfg, owner_id=w.config_view_owner
            )
            new_view._channel_id = w.origin_channel_id
            new_view._message_id = w.origin_message_id
            await origin_msg.edit(embed=new_embed, view=new_view)
        except Exception:
            pass

        await interaction.followup.send(f"Painel publicado em {w.target_channel.mention}.", ephemeral=True)


class _WizardCancelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.danger, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: _WizardView = self.view
        w = v.wizard
        if interaction.user.id != w.user_id:
            await interaction.response.send_message("Apenas quem iniciou o wizard pode cancelar.", ephemeral=True)
            return
        _clear_wizard(w.guild_id, w.user_id)
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="Wizard Cancelado",
                description="A criacao do painel foi cancelada.",
                color=0xE74C3C,
            ),
            view=None,
        )


class _WizardEditButton(discord.ui.Button):
    def __init__(self, step: str, label: str, row: int):
        super().__init__(label=label, style=discord.ButtonStyle.secondary, row=row)
        self._target_step = step

    async def callback(self, interaction: discord.Interaction) -> None:
        v: _WizardView = self.view
        w = v.wizard
        if interaction.user.id != w.user_id:
            await interaction.response.send_message("Apenas quem iniciou o wizard pode editar.", ephemeral=True)
            return
        w.step = self._target_step
        preview_embed = w.build_preview_embed()
        v._refresh_buttons()
        await interaction.response.edit_message(embed=preview_embed, view=v)


# ---------------------------------------------------------------------------
# Hook on_message — wizard E cargos via chat
# ---------------------------------------------------------------------------

async def handle_wizard_message(message: discord.Message, bot: Any) -> bool:
    """
    Deve ser chamado no evento on_message do bot.
    Retorna True se a mensagem foi consumida.
    """
    if not message.guild or message.author.bot:
        return False

    # --- Fluxo de cargos ---
    cargo_session = _get_cargo_session(message.guild.id, message.author.id)
    if cargo_session and message.channel.id == cargo_session.origin_channel_id:
        await _process_cargo_message(message, cargo_session, bot)
        return True

    # --- Wizard ---
    wizard = _get_wizard(message.guild.id, message.author.id)
    if not wizard:
        return False
    if message.channel.id != wizard.origin_channel_id:
        return False

    try:
        await message.delete()
    except discord.HTTPException:
        pass

    step    = wizard.step
    content = message.content.strip()
    error   = ""

    if step == "canal":
        ch_resolved = None
        if message.channel_mentions:
            ch_resolved = message.channel_mentions[0]
        elif content.isdigit():
            ch_resolved = message.guild.get_channel(int(content))
        if ch_resolved is not None and not isinstance(ch_resolved, discord.CategoryChannel):
            wizard.target_channel = ch_resolved
            wizard.next_step()
        else:
            error = "Canal invalido. Mencione um canal de texto ou envie o ID correto."

    elif step == "cargo":
        if content.lower() == "pular":
            wizard.reward_role = None
            wizard.next_step()
        else:
            role_resolved = None
            if message.role_mentions:
                role_resolved = message.role_mentions[0]
            elif content.isdigit():
                role_resolved = message.guild.get_role(int(content))
            if role_resolved is not None:
                wizard.reward_role = role_resolved
                wizard.next_step()
            else:
                error = "Cargo invalido. Mencione um cargo, envie o ID ou `pular`."

    elif step == "titulo":
        if content.lower() == "pular":
            wizard.titulo = ""
            wizard.next_step()
        elif content:
            wizard.titulo = content[:256]
            wizard.next_step()
        else:
            error = "Envie o titulo ou `pular` para ignorar."

    elif step == "descricao":
        if content:
            wizard.descricao = content[:4096]
            wizard.next_step()
        else:
            error = "A descricao nao pode estar vazia."

    elif step == "banner":
        if content.lower() == "pular":
            wizard.banner_url = ""
            wizard.next_step()
        elif content.startswith("http"):
            wizard.banner_url = content
            wizard.next_step()
        elif message.attachments:
            attachment = message.attachments[0]
            if attachment.content_type and attachment.content_type.startswith("image/"):
                wizard.banner_url = attachment.url
                wizard.next_step()
            else:
                error = "O arquivo enviado nao e uma imagem valida."
        else:
            error = "Envie um link de imagem, faca upload ou envie `pular`."

    if not wizard.wizard_msg_id:
        return True

    try:
        wizard_ch  = message.guild.get_channel(wizard.origin_channel_id)
        wizard_msg = await wizard_ch.fetch_message(wizard.wizard_msg_id)
        if error:
            error_embed = discord.Embed(title="Entrada Invalida", description=error, color=0xE74C3C)
            await wizard_msg.edit(embed=error_embed, view=None)
            await asyncio.sleep(3)
        preview_embed = wizard.build_preview_embed()
        new_view      = _WizardView(wizard)
        await wizard_msg.edit(embed=preview_embed, view=new_view)
    except (discord.NotFound, discord.HTTPException):
        pass

    return True


async def _process_cargo_message(
    message: discord.Message,
    session: "_CargoSession",
    bot: Any,
) -> None:
    """Processa mensagem do admin dentro do fluxo de setar cargos."""
    content = message.content.strip()
    guild   = message.guild
    v       = session.config_view

    # Cancela
    if content.lower() == "cancelar":
        _clear_cargo_session(guild.id, message.author.id)
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        await message.channel.send(
            f"{message.author.mention} Operacao cancelada.",
            delete_after=5,
        )
        return

    cfg      = _cfg(bot, guild.id)
    role_ids = list(cfg.get("monitored_roles", []))

    # Remover cargo
    if content.lower().startswith("remover"):
        role_to_remove = None
        if message.role_mentions:
            role_to_remove = message.role_mentions[0]
        else:
            parts = content.split()
            if len(parts) >= 2:
                id_part = parts[1].strip("<@&>")
                if id_part.isdigit():
                    role_to_remove = guild.get_role(int(id_part))

        try:
            await message.delete()
        except discord.HTTPException:
            pass

        if role_to_remove is None:
            await message.channel.send(
                f"{message.author.mention} Cargo nao encontrado. Use `remover @cargo` ou `remover ID`.",
                delete_after=5,
            )
            return

        if role_to_remove.id not in role_ids:
            await message.channel.send(
                f"{message.author.mention} O cargo {role_to_remove.mention} nao esta na lista de monitorados.",
                delete_after=5,
            )
            return

        role_ids.remove(role_to_remove.id)
        cfg["monitored_roles"] = role_ids
        _save(bot)

        await message.channel.send(
            f"{message.author.mention} Cargo {role_to_remove.mention} removido dos monitorados.",
            delete_after=6,
        )

        await _refresh_config_panel(guild, bot, v)
        return

    # Adicionar cargo
    role_to_add = None
    if message.role_mentions:
        role_to_add = message.role_mentions[0]
    else:
        id_part = content.strip("<@&>")
        if id_part.isdigit():
            role_to_add = guild.get_role(int(id_part))

    try:
        await message.delete()
    except discord.HTTPException:
        pass

    if role_to_add is None:
        await message.channel.send(
            f"{message.author.mention} Cargo invalido. Mencione o cargo ou envie o ID.",
            delete_after=5,
        )
        return

    if role_to_add.id in role_ids:
        await message.channel.send(
            f"{message.author.mention} O cargo {role_to_add.mention} ja esta na lista de monitorados.",
            delete_after=5,
        )
        return

    role_ids.append(role_to_add.id)
    cfg["monitored_roles"] = role_ids
    _save(bot)

    await message.channel.send(
        f"{message.author.mention} Cargo {role_to_add.mention} adicionado aos monitorados com sucesso.",
        delete_after=6,
    )

    await _refresh_config_panel(guild, bot, v)


async def _refresh_config_panel(guild: discord.Guild, bot: Any, v: "ConfigView") -> None:
    """Reedita o painel de configuracao principal apos alteracao de cargos."""
    if not (v._channel_id and v._message_id):
        return
    try:
        ch  = guild.get_channel(v._channel_id)
        if not ch:
            return
        msg = await ch.fetch_message(v._message_id)
        new_embed, new_view = await build_panel(
            guild, bot,
            bot.get_guild_config(guild.id),
            owner_id=v.owner_id,
        )
        new_view._channel_id = v._channel_id
        new_view._message_id = v._message_id
        await msg.edit(embed=new_embed, view=new_view)
    except (discord.NotFound, discord.HTTPException):
        pass


# ---------------------------------------------------------------------------
# Painel publico de verificacao
# ---------------------------------------------------------------------------

class VerifyPanelView(discord.ui.View):
    def __init__(self, bot: Any):
        super().__init__(timeout=None)
        self.bot = bot
        self.add_item(_VerifyMemberButton())


class _VerifyMemberButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Verificar",
            style=discord.ButtonStyle.primary,
            custom_id="bio_checker_verify_btn",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        bot         = self.view.bot
        cfg         = _cfg(bot, interaction.guild_id)
        target_text = cfg.get("target_text", "")
        user_token  = cfg.get("user_token", "")
        log_ch      = cfg.get("log_channel_id")
        reward_role = cfg.get("reward_role_id")

        if not target_text:
            await interaction.response.send_message(
                "O texto alvo ainda nao foi configurado neste servidor.", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)

        aprovado, reason = await _verify_profile_local(interaction.user, target_text, user_token)

        added_role_msg = ""
        if aprovado and reward_role:
            role_obj = interaction.guild.get_role(reward_role)
            if role_obj:
                try:
                    await interaction.user.add_roles(role_obj, reason="Bio Checker: Verificacao concluida.")
                    added_role_msg = f"\n\nCargo Recebido: {role_obj.mention}"
                except discord.HTTPException:
                    added_role_msg = "\n\n(Aviso: Falha ao entregar o cargo. Verifique a hierarquia do bot.)"

        embed = discord.Embed(
            title="Resultado da Verificacao",
            description=(
                f"Status: {'Aprovado' if aprovado else 'Reprovado'}\n\n"
                f"Detalhes: {reason}{added_role_msg}"
            ),
            color=0x2ECC71 if aprovado else 0xE74C3C,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

        if log_ch:
            await _log(
                interaction.guild, bot, log_ch,
                f"Usuario: {interaction.user.mention}\nStatus: {'Aprovado' if aprovado else 'Reprovado'}\nDetalhe: {reason}{added_role_msg}",
                title="Verificacao de Painel (Manual)",
                color=0x2ECC71 if aprovado else 0xE74C3C,
            )


# ---------------------------------------------------------------------------
# Modais
# ---------------------------------------------------------------------------

class _TargetAndTokenModal(discord.ui.Modal, title="Setar Mensagem e Token"):
    text_input = discord.ui.TextInput(
        label="Texto obrigatorio na Bio ou Status",
        style=discord.TextStyle.short,
        placeholder="Ex: discord.gg/meuservidor",
        required=True,
        max_length=100,
    )
    token_input = discord.ui.TextInput(
        label="Token da conta (deixe em branco para manter)",
        style=discord.TextStyle.short,
        placeholder="Cole aqui o token da conta de usuario",
        required=False,
    )

    def __init__(self, view: ConfigView):
        super().__init__()
        self._view = view
        current_text  = _cfg(view.bot, view.guild_id).get("target_text", "")
        if current_text:
            self.text_input.default = str(current_text)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self._view.bot, interaction.guild_id)
        cfg["target_text"] = self.text_input.value.strip()
        token_val = self.token_input.value.strip()
        if token_val:
            cfg["user_token"] = token_val
        _save(self._view.bot)
        await _respond_and_refresh(interaction, self._view)


class _LogChannelModal(discord.ui.Modal, title="Canal de Logs"):
    channel_input = discord.ui.TextInput(
        label="ID do Canal de Logs",
        style=discord.TextStyle.short,
        placeholder="Ex: 123456789012345678",
        required=False,
    )

    def __init__(self, view: ConfigView):
        super().__init__()
        self._view = view
        current = _cfg(view.bot, view.guild_id).get("log_channel_id")
        if current:
            self.channel_input.default = str(current)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        val = self.channel_input.value.strip()
        cfg = _cfg(self._view.bot, interaction.guild_id)
        cfg["log_channel_id"] = int(val) if val.isdigit() else None
        _save(self._view.bot)
        await _respond_and_refresh(interaction, self._view)


# ---------------------------------------------------------------------------
# setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    global _auto_scan

    _auto_scan = _AutoScanTask(bot)
    _auto_scan.start()

    if not hasattr(bot, "_biochecker_listener_added"):
        bot._biochecker_listener_added = True

        @bot.listen("on_message")
        async def _biochecker_on_message(message: discord.Message):
            await handle_wizard_message(message, bot)