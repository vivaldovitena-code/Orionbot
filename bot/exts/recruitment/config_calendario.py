from __future__ import annotations

import asyncio
import copy
import re
from datetime import datetime, timezone, date, timedelta
from typing import Any

import discord
from discord.ext import commands, tasks

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------
MENU_INFO = {
    "name": "Calendario",
    "description": "Sistema de aniversarios com parabens automaticos e cargo temporario.",
}

SECTION     = "config_calendario"
TITLE       = "Calendario"
DESCRIPTION = "Sistema de aniversarios com parabens automaticos e cargo temporario."

DEFAULTS: dict[str, Any] = {
    "enabled":          False,
    "canal_calendario":  None,   # canal onde o embed de proximos aniversarios fica
    "canal_parabens":    None,   # canal onde o bot envia parabens no dia
    "cargo_aniversario": None,   # cargo temporario dado no dia
    "mensagem_parabens": None,   # mensagem customizada (suporta {membro})
    "embed_calendario_id": None, # ID da mensagem do embed de calendario (para editar)
    "aniversarios":      {},     # { "user_id": "DD/MM" }
    "parabens_hoje":     [],     # IDs ja parabenizados hoje (limpo diariamente)
    "ultimo_dia":        None,   # "DD/MM" do ultimo dia verificado
}

_FORMATO_RE = re.compile(r"^(\d{1,2})/(\d{1,2})$")

# ---------------------------------------------------------------------------
# Helpers de config
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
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


# ---------------------------------------------------------------------------
# Helpers de data
# ---------------------------------------------------------------------------

def _validar_data(texto: str) -> tuple[int, int] | None:
    """Valida DD/MM e retorna (dia, mes) ou None."""
    m = _FORMATO_RE.match(texto.strip())
    if not m:
        return None
    dia, mes = int(m.group(1)), int(m.group(2))
    if mes < 1 or mes > 12:
        return None
    dias_no_mes = [0, 31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    if dia < 1 or dia > dias_no_mes[mes]:
        return None
    return dia, mes


def _hoje() -> tuple[int, int]:
    now = datetime.now(timezone.utc)
    return now.day, now.month


def _dias_para_aniversario(dia: int, mes: int) -> int:
    """Quantos dias faltam para o proximo aniversario."""
    hoje = date.today()
    try:
        proximo = date(hoje.year, mes, dia)
    except ValueError:
        proximo = date(hoje.year, mes, 28)
    if proximo < hoje:
        try:
            proximo = date(hoje.year + 1, mes, dia)
        except ValueError:
            proximo = date(hoje.year + 1, mes, 28)
    return (proximo - hoje).days


# ---------------------------------------------------------------------------
# Helpers de UI
# ---------------------------------------------------------------------------

def _footer(embed: discord.Embed, guild: discord.Guild, bot: Any) -> None:
    icon = guild.icon.url if guild.icon else None
    embed.set_footer(text=guild.name, icon_url=icon or discord.Embed.Empty)
    if bot.user and bot.user.avatar:
        embed.set_thumbnail(url=bot.user.avatar.url)
    embed.timestamp = datetime.now(timezone.utc)


async def _update(i: discord.Interaction, embed: discord.Embed, view: discord.ui.View) -> None:
    try:
        if i.response.is_done():
            await i.message.edit(embed=embed, view=view)
        else:
            await i.response.edit_message(embed=embed, view=view)
    except Exception:
        try:
            await i.message.edit(embed=embed, view=view)
        except Exception:
            pass


def _ch_val(guild: discord.Guild, ch_id: int | None) -> str:
    if not ch_id:
        return "`Nao definido`"
    ch = guild.get_channel(ch_id)
    return ch.mention if ch else "`Nao definido`"


def _role_val(guild: discord.Guild, role_id: int | None) -> str:
    if not role_id:
        return "`Nao definido`"
    r = guild.get_role(role_id)
    return r.mention if r else "`Nao definido`"


def _msg_val(msg: str | None) -> str:
    return f"`Configurada`" if msg else "`Nao definida`"


# ---------------------------------------------------------------------------
# Embeds do painel
# ---------------------------------------------------------------------------

def _build_main_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    enabled    = cfg.get("enabled", False)
    status_ico = "🟢" if enabled else "🔴"
    status_txt = "(Ativado)" if enabled else "(Desativado)"
    color      = 0x248046 if enabled else 0xED4245

    embed = discord.Embed(
        title=f"Painel do Calendario — {guild.name}",
        color=color,
    )
    embed.add_field(
        name="ℹ️ Informacoes",
        value=(
            f"Status: {status_ico} `{status_txt}`\n"
            f"Canal do Calendario: {_ch_val(guild, cfg.get('canal_calendario'))}\n"
            f"Canal dos Parabens: {_ch_val(guild, cfg.get('canal_parabens'))}\n"
            f"Cargo Recebido: {_role_val(guild, cfg.get('cargo_aniversario'))}\n"
            f"Mensagem de Parabens: {_msg_val(cfg.get('mensagem_parabens'))}"
        ),
        inline=False,
    )
    embed.add_field(
        name="ℹ️ Observacoes",
        value=(
            "**Cargo Recebido:** Cargo que o usuario recebera no dia do aniversario\n"
            "**Canal dos Parabens:** Canal onde o bot enviara a mensagem de parabens"
        ),
        inline=False,
    )
    _footer(embed, guild, bot)
    return embed


def _build_aniversarios_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    anivs = cfg.get("aniversarios", {})
    hoje_d, hoje_m = _hoje()

    # Ordenar por proximidade
    entradas = []
    for uid, data_str in anivs.items():
        parsed = _validar_data(data_str)
        if not parsed:
            continue
        dia, mes = parsed
        membro = guild.get_member(int(uid))
        if not membro:
            continue
        faltam = _dias_para_aniversario(dia, mes)
        entradas.append((faltam, dia, mes, membro))

    entradas.sort(key=lambda x: x[0])

    embed = discord.Embed(
        title="Calendario de Aniversarios",
        color=0x5865F2,
        timestamp=datetime.now(timezone.utc),
    )

    if not entradas:
        embed.description = "Nenhum aniversario registado ainda."
    else:
        linhas = []
        for faltam, dia, mes, membro in entradas[:20]:
            if faltam == 0:
                linha = f"🎂 **HOJE** — {membro.mention} ({dia:02d}/{mes:02d})"
            elif faltam == 1:
                linha = f"🎉 Amanha — {membro.mention} ({dia:02d}/{mes:02d})"
            else:
                linha = f"📅 Em {faltam} dias — {membro.mention} ({dia:02d}/{mes:02d})"
            linhas.append(linha)
        embed.description = "\n".join(linhas)
        embed.set_footer(text=f"{guild.name} • Atualizado em")

    return embed


def _build_mensagem_embed(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> discord.Embed:
    msg = cfg.get("mensagem_parabens") or "Nao definida."
    embed = discord.Embed(
        title="Mensagem de Parabens",
        description=(
            "Esta e a mensagem enviada no canal dos Parabens no dia do aniversario.\n"
            "Use `{membro}` para mencionar o aniversariante.\n\n"
            f"**Mensagem atual:**\n```\n{msg}\n```"
        ),
        color=0xFFFFFF,
    )
    _footer(embed, guild, bot)
    return embed


# ---------------------------------------------------------------------------
# Builders (embed, view)
# ---------------------------------------------------------------------------

def _build_menu_principal(bot: Any, owner_id: int, guild: discord.Guild):
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id, guild)
    return embed, view


# ---------------------------------------------------------------------------
# Alias de compatibilidade com o OrionBot
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot: Any, config: Any, owner_id: int | None = None):
    cfg   = _cfg(bot, guild.id)
    embed = _build_main_embed(guild, bot, cfg)
    view  = MenuPrincipalView(bot, owner_id or 0, guild)
    return embed, view


class ConfigView:
    pass


# ---------------------------------------------------------------------------
# MODAL: Configurar Canais
# ---------------------------------------------------------------------------

class ModalConfigurarCanais(discord.ui.Modal, title="Configurar canais calendario"):
    canal_calendario = discord.ui.TextInput(
        label="Id do canal do Calendario",
        placeholder="Ex: 123456789012345678",
        required=True,
        max_length=20,
    )
    canal_parabens = discord.ui.TextInput(
        label="Id do canal do Aniversario",
        placeholder="Ex: 123456789012345678",
        required=True,
        max_length=20,
    )

    def __init__(self, bot: Any, owner_id: int):
        super().__init__()
        self.bot      = bot
        self.owner_id = owner_id

    async def on_submit(self, i: discord.Interaction) -> None:
        guild = i.guild
        cfg   = _cfg(self.bot, guild.id)

        # Validar canal calendario
        try:
            cal_id = int(self.canal_calendario.value.strip())
        except ValueError:
            await i.response.send_message(
                "ID do canal do Calendario invalido. Envie apenas o numero.",
                ephemeral=True,
            )
            return

        ch_cal = guild.get_channel(cal_id)
        if not isinstance(ch_cal, discord.TextChannel):
            await i.response.send_message(
                "Canal do Calendario nao encontrado ou nao e um canal de texto.",
                ephemeral=True,
            )
            return

        # Validar canal parabens
        try:
            par_id = int(self.canal_parabens.value.strip())
        except ValueError:
            await i.response.send_message(
                "ID do canal do Aniversario invalido. Envie apenas o numero.",
                ephemeral=True,
            )
            return

        ch_par = guild.get_channel(par_id)
        if not isinstance(ch_par, discord.TextChannel):
            await i.response.send_message(
                "Canal do Aniversario nao encontrado ou nao e um canal de texto.",
                ephemeral=True,
            )
            return

        cfg["canal_calendario"]    = ch_cal.id
        cfg["canal_parabens"]      = ch_par.id
        cfg["embed_calendario_id"] = None  # resetar embed ao mudar canal
        _save(self.bot)

        embed, view = _build_menu_principal(self.bot, self.owner_id, guild)
        await i.response.edit_message(embed=embed, view=view)


# ---------------------------------------------------------------------------
# MODAL: Configurar Mensagem de Parabens
# ---------------------------------------------------------------------------

class ModalConfigurarMensagem(discord.ui.Modal, title="Configurar mensagem de parabens"):
    mensagem = discord.ui.TextInput(
        label="Mensagem de Parabens",
        placeholder='Ex: Parabens {membro}! Que o seu dia seja incrivel! 🎉',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=500,
    )

    def __init__(self, bot: Any, owner_id: int):
        super().__init__()
        self.bot      = bot
        self.owner_id = owner_id

    async def on_submit(self, i: discord.Interaction) -> None:
        guild = i.guild
        cfg   = _cfg(self.bot, guild.id)
        cfg["mensagem_parabens"] = self.mensagem.value.strip()
        _save(self.bot)

        embed, view = _build_menu_principal(self.bot, self.owner_id, guild)
        await i.response.edit_message(embed=embed, view=view)


# ---------------------------------------------------------------------------
# MENU PRINCIPAL
# Linha 0: Voltar | Ativar/Desativar | Configurar Canais | Configurar Cargo | Configurar Mensagem
# Linha 1: Ver Aniversarios | Ver Mensagem
# ---------------------------------------------------------------------------

class MenuPrincipalView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild
        self._update_ativar_label()

    def _update_ativar_label(self) -> None:
        cfg     = _cfg(self.bot, self.guild.id)
        enabled = cfg.get("enabled", False)
        for item in self.children:
            if hasattr(item, "custom_id") and item.custom_id == "btn_toggle":
                item.label  = "Desativar" if enabled else "Ativar"
                item.style  = discord.ButtonStyle.danger if enabled else discord.ButtonStyle.success

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.primary, row=0)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        if hasattr(self.bot, "open_module_menu"):
            await self.bot.open_module_menu(i)
        else:
            await i.message.delete()
            self.stop()

    @discord.ui.button(label="Ativar", style=discord.ButtonStyle.success, row=0, custom_id="btn_toggle")
    async def btn_toggle(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(self.bot)
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Configurar Canais", style=discord.ButtonStyle.secondary, row=0)
    async def btn_canais(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.send_modal(ModalConfigurarCanais(self.bot, self.owner_id))

    @discord.ui.button(label="Configurar Cargo", style=discord.ButtonStyle.secondary, row=0)
    async def btn_cargo(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.defer(ephemeral=True, thinking=False)
        await _fluxo_configurar_cargo(self.bot, i, self.owner_id)

    @discord.ui.button(label="Configurar Mensagem", style=discord.ButtonStyle.secondary, row=0)
    async def btn_mensagem(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.send_modal(ModalConfigurarMensagem(self.bot, self.owner_id))

    @discord.ui.button(label="Ver Aniversarios", style=discord.ButtonStyle.primary, row=1)
    async def btn_ver_anivs(self, i: discord.Interaction, b: discord.ui.Button):
        cfg   = _cfg(self.bot, i.guild.id)
        embed = _build_aniversarios_embed(i.guild, self.bot, cfg)
        view  = VerAniversariosView(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Ver Mensagem", style=discord.ButtonStyle.secondary, row=1)
    async def btn_ver_msg(self, i: discord.Interaction, b: discord.ui.Button):
        cfg   = _cfg(self.bot, i.guild.id)
        embed = _build_mensagem_embed(i.guild, self.bot, cfg)
        view  = VerMensagemView(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)


# ---------------------------------------------------------------------------
# SUB-VIEW: Ver Aniversarios
# ---------------------------------------------------------------------------

class VerAniversariosView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    @discord.ui.button(label="Atualizar", style=discord.ButtonStyle.primary, row=0)
    async def btn_atualizar(self, i: discord.Interaction, b: discord.ui.Button):
        cfg   = _cfg(self.bot, i.guild.id)
        embed = _build_aniversarios_embed(i.guild, self.bot, cfg)
        await _update(i, embed, self)

    @discord.ui.button(label="Publicar no Canal", style=discord.ButtonStyle.success, row=0)
    async def btn_publicar(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        ch_id = cfg.get("canal_calendario")
        if not ch_id:
            await i.response.send_message(
                "Configure o canal do Calendario primeiro.",
                ephemeral=True,
            )
            return
        ch = i.guild.get_channel(ch_id)
        if not isinstance(ch, discord.TextChannel):
            await i.response.send_message("Canal do Calendario nao encontrado.", ephemeral=True)
            return

        await i.response.defer(ephemeral=True)
        embed = _build_aniversarios_embed(i.guild, self.bot, cfg)

        # Editar mensagem existente ou criar nova
        msg_id = cfg.get("embed_calendario_id")
        publicado = False
        if msg_id:
            try:
                msg_antiga = await ch.fetch_message(msg_id)
                await msg_antiga.edit(embed=embed)
                publicado = True
            except (discord.NotFound, discord.HTTPException):
                pass

        if not publicado:
            nova = await ch.send(embed=embed)
            cfg["embed_calendario_id"] = nova.id
            _save(self.bot)

        await i.followup.send(
            f"Calendario publicado/atualizado em {ch.mention}.",
            ephemeral=True,
        )

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)


# ---------------------------------------------------------------------------
# SUB-VIEW: Ver Mensagem
# ---------------------------------------------------------------------------

class VerMensagemView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    @discord.ui.button(label="Editar Mensagem", style=discord.ButtonStyle.primary, row=0)
    async def btn_editar(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.send_modal(ModalConfigurarMensagem(self.bot, self.owner_id))

    @discord.ui.button(label="Remover Mensagem", style=discord.ButtonStyle.danger, row=0)
    async def btn_remover(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        cfg["mensagem_parabens"] = None
        _save(self.bot)
        embed = _build_mensagem_embed(i.guild, self.bot, cfg)
        await _update(i, embed, self)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.owner_id, i.guild)
        await _update(i, embed, view)


# ---------------------------------------------------------------------------
# FLUXO: Configurar Cargo
# ---------------------------------------------------------------------------

async def _fluxo_configurar_cargo(bot: Any, i: discord.Interaction, owner_id: int) -> None:
    panel_msg = i.message
    guild     = i.guild

    await i.followup.send(
        "Mencione ou envie o ID do cargo que o membro recebera no dia do aniversario.\n"
        "Para remover o cargo, envie: `remover`\n"
        "*(60 segundos para responder)*",
        ephemeral=True,
    )

    def check(m: discord.Message):
        return m.author.id == i.user.id and m.channel.id == i.channel.id

    msg: discord.Message | None = None
    try:
        msg = await bot.wait_for("message", check=check, timeout=60)
    except asyncio.TimeoutError:
        await i.followup.send("Tempo esgotado. Nenhuma entrada recebida.", ephemeral=True)
        return
    finally:
        if msg:
            try:
                await msg.delete()
            except Exception:
                pass

    texto = msg.content.strip()
    cfg   = _cfg(bot, guild.id)

    if texto.lower() == "remover":
        cfg["cargo_aniversario"] = None
        _save(bot)
        embed, view = _build_menu_principal(bot, owner_id, guild)
        try:
            await panel_msg.edit(embed=embed, view=view)
        except Exception:
            pass
        await i.followup.send("Cargo de aniversario removido.", ephemeral=True)
        return

    raw = texto.lstrip("<@&").rstrip(">")
    role: discord.Role | None = None
    try:
        role = guild.get_role(int(raw))
    except ValueError:
        role = discord.utils.get(guild.roles, name=texto)

    if role is None:
        await i.followup.send(
            "Cargo nao encontrado. Mencione o cargo, envie o ID ou o nome exato.",
            ephemeral=True,
        )
        return

    cfg["cargo_aniversario"] = role.id
    _save(bot)

    embed, view = _build_menu_principal(bot, owner_id, guild)
    try:
        await panel_msg.edit(embed=embed, view=view)
    except Exception:
        pass
    await i.followup.send(
        f"Cargo de aniversario definido para {role.mention}.",
        ephemeral=True,
    )


# ---------------------------------------------------------------------------
# Logica de aniversarios
# ---------------------------------------------------------------------------

async def _enviar_parabens(
    guild: discord.Guild,
    bot: Any,
    cfg: dict[str, Any],
    member: discord.Member,
) -> None:
    """Envia mensagem de parabens e atribui cargo temporario."""
    # Cargo temporario
    cargo_id = cfg.get("cargo_aniversario")
    if cargo_id:
        cargo = guild.get_role(cargo_id)
        if cargo:
            try:
                await member.add_roles(cargo, reason="Aniversario!")
            except (discord.Forbidden, discord.HTTPException):
                pass

    # Mensagem de parabens
    ch_id = cfg.get("canal_parabens")
    if not ch_id:
        return
    ch = guild.get_channel(ch_id)
    if not isinstance(ch, discord.TextChannel):
        return

    template = cfg.get("mensagem_parabens") or "Parabens {membro}! 🎂🎉"
    texto    = template.replace("{membro}", member.mention)

    embed = discord.Embed(
        title="🎂 Feliz Aniversario!",
        description=texto,
        color=0xFEE75C,
        timestamp=datetime.now(timezone.utc),
    )
    if member.avatar:
        embed.set_thumbnail(url=member.avatar.url)
    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)

    try:
        await ch.send(embed=embed)
    except Exception:
        pass


async def _remover_cargo_aniversario(
    guild: discord.Guild,
    cfg: dict[str, Any],
    member: discord.Member,
) -> None:
    """Remove o cargo de aniversario (chamado no dia seguinte)."""
    cargo_id = cfg.get("cargo_aniversario")
    if not cargo_id:
        return
    cargo = guild.get_role(cargo_id)
    if cargo and cargo in member.roles:
        try:
            await member.remove_roles(cargo, reason="Aniversario encerrado.")
        except (discord.Forbidden, discord.HTTPException):
            pass


async def _atualizar_embed_calendario(guild: discord.Guild, bot: Any, cfg: dict[str, Any]) -> None:
    """Atualiza o embed do calendario no canal configurado."""
    ch_id  = cfg.get("canal_calendario")
    msg_id = cfg.get("embed_calendario_id")
    if not ch_id or not msg_id:
        return
    ch = guild.get_channel(ch_id)
    if not isinstance(ch, discord.TextChannel):
        return
    embed = _build_aniversarios_embed(guild, bot, cfg)
    try:
        msg = await ch.fetch_message(msg_id)
        await msg.edit(embed=embed)
    except (discord.NotFound, discord.HTTPException):
        # Mensagem foi deletada; criar nova
        try:
            nova = await ch.send(embed=embed)
            cfg["embed_calendario_id"] = nova.id
            _save(bot)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------

class CalendarioCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self._tarefa_diaria.start()

    def cog_unload(self) -> None:
        self._tarefa_diaria.cancel()

    # ── Tarefa diaria: verifica aniversarios e limpa cargos ───────
    @tasks.loop(minutes=10)
    async def _tarefa_diaria(self) -> None:
        hoje_d, hoje_m = _hoje()
        hoje_str = f"{hoje_d:02d}/{hoje_m:02d}"

        for guild in self.bot.guilds:
            try:
                cfg = _cfg(self.bot, guild.id)
                if not cfg.get("enabled", False):
                    continue

                # Limpar lista de parabenizados se virou o dia
                ultimo = cfg.get("ultimo_dia")
                if ultimo != hoje_str:
                    # Novo dia: remover cargos de aniversario dos parabenizados ontem
                    for uid in cfg.get("parabens_hoje", []):
                        membro = guild.get_member(int(uid))
                        if membro:
                            await _remover_cargo_aniversario(guild, cfg, membro)
                    cfg["parabens_hoje"] = []
                    cfg["ultimo_dia"]    = hoje_str
                    _save(self.bot)

                # Verificar aniversariantes de hoje
                anivs       = cfg.get("aniversarios", {})
                ja_feitos   = cfg.get("parabens_hoje", [])
                atualizou   = False

                for uid, data_str in anivs.items():
                    parsed = _validar_data(data_str)
                    if not parsed:
                        continue
                    dia, mes = parsed
                    if dia == hoje_d and mes == hoje_m:
                        if uid not in ja_feitos:
                            membro = guild.get_member(int(uid))
                            if membro:
                                await _enviar_parabens(guild, self.bot, cfg, membro)
                                ja_feitos.append(uid)
                                atualizou = True

                if atualizou:
                    cfg["parabens_hoje"] = ja_feitos
                    _save(self.bot)

                # Atualizar embed do calendario
                await _atualizar_embed_calendario(guild, self.bot, cfg)

            except Exception:
                pass

    @_tarefa_diaria.before_loop
    async def _before_tarefa(self) -> None:
        await self.bot.wait_until_ready()

    # ── /aniversario ──────────────────────────────────────────────
    @discord.app_commands.command(
        name="aniversario",
        description="Regista ou atualiza a sua data de aniversario.",
    )
    @discord.app_commands.describe(data="Data no formato DD/MM (exemplo: 25/12)")
    async def cmd_aniversario(
        self,
        interaction: discord.Interaction,
        data: str,
    ) -> None:
        guild = interaction.guild

        parsed = _validar_data(data)
        if not parsed:
            embed = discord.Embed(
                title="Formato Invalido",
                description=(
                    "Por favor, envie sua data de aniversario no formato **DD/MM** (exemplo: 25/12).\n\n"
                    "Esta mensagem sera excluida em 15 segundos"
                ),
                color=0xED4245,
                timestamp=datetime.now(timezone.utc),
            )
            if guild.icon:
                embed.set_footer(text=guild.name, icon_url=guild.icon.url)
            await interaction.response.send_message(embed=embed, ephemeral=False)
            # Auto-delete em 15 segundos
            msg = await interaction.original_response()
            await asyncio.sleep(15)
            try:
                await msg.delete()
            except Exception:
                pass
            return

        dia, mes  = parsed
        data_fmt  = f"{dia:02d}/{mes:02d}"
        cfg       = _cfg(self.bot, guild.id)
        uid       = str(interaction.user.id)
        ja_tinha  = uid in cfg.get("aniversarios", {})

        cfg.setdefault("aniversarios", {})[uid] = data_fmt
        _save(self.bot)

        # Atualizar embed do calendario
        await _atualizar_embed_calendario(guild, self.bot, cfg)

        embed = discord.Embed(
            title="Aniversario Registado!" if not ja_tinha else "Aniversario Atualizado!",
            description=(
                f"Sua data de aniversario foi {'registada' if not ja_tinha else 'atualizada'} "
                f"para **{data_fmt}**.\n"
                f"Faltam **{_dias_para_aniversario(dia, mes)}** dias para o seu aniversario!"
            ),
            color=0x248046,
            timestamp=datetime.now(timezone.utc),
        )
        if interaction.user.avatar:
            embed.set_thumbnail(url=interaction.user.avatar.url)
        if guild.icon:
            embed.set_footer(text=guild.name, icon_url=guild.icon.url)

        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ── /meu-aniversario ──────────────────────────────────────────
    @discord.app_commands.command(
        name="meu-aniversario",
        description="Veja ou remova a sua data de aniversario registada.",
    )
    async def cmd_meu_aniversario(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg   = _cfg(self.bot, guild.id)
        uid   = str(interaction.user.id)
        data  = cfg.get("aniversarios", {}).get(uid)

        if not data:
            embed = discord.Embed(
                title="Aniversario nao registado",
                description=(
                    "Voce ainda nao registou o seu aniversario.\n"
                    "Use `/aniversario DD/MM` para registar."
                ),
                color=0xED4245,
            )
        else:
            parsed = _validar_data(data)
            faltam = _dias_para_aniversario(*parsed) if parsed else "?"
            embed  = discord.Embed(
                title="Seu Aniversario",
                description=(
                    f"Data registada: **{data}**\n"
                    f"Faltam **{faltam}** dias!"
                ),
                color=0x5865F2,
            )
        if guild.icon:
            embed.set_footer(text=guild.name, icon_url=guild.icon.url)
        if interaction.user.avatar:
            embed.set_thumbnail(url=interaction.user.avatar.url)

        view = MeuAniversarioView(self.bot, interaction.user.id, guild) if data else None
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    # ── /calendario ───────────────────────────────────────────────
    @discord.app_commands.command(
        name="calendario",
        description="Veja os proximos aniversarios do servidor.",
    )
    async def cmd_calendario(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        cfg   = _cfg(self.bot, guild.id)
        embed = _build_aniversarios_embed(guild, self.bot, cfg)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ── /calendario-admin (painel) ────────────────────────────────
    @commands.hybrid_command(
        name="calendarioadmin",
        description="Abre o painel de configuracao do Calendario.",
    )
    async def cmd_admin(self, ctx: commands.Context) -> None:
        if not (
            ctx.author.guild_permissions.administrator
            or ctx.author.guild_permissions.manage_guild
        ):
            await ctx.send("Sem permissao para usar este comando.", ephemeral=True)
            return
        embed, view = _build_menu_principal(self.bot, ctx.author.id, ctx.guild)
        await ctx.send(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# SUB-VIEW: Meu Aniversario (remover data)
# ---------------------------------------------------------------------------

class MeuAniversarioView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=120)
        self.bot      = bot
        self.owner_id = owner_id
        self.guild    = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    @discord.ui.button(label="Remover meu aniversario", style=discord.ButtonStyle.danger, row=0)
    async def btn_remover(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        uid = str(i.user.id)
        cfg.get("aniversarios", {}).pop(uid, None)
        # Remover cargo se tiver
        cargo_id = cfg.get("cargo_aniversario")
        if cargo_id:
            cargo = i.guild.get_role(cargo_id)
            if cargo and cargo in i.user.roles:
                try:
                    await i.user.remove_roles(cargo, reason="Aniversario removido pelo membro.")
                except Exception:
                    pass
        _save(self.bot)
        await _atualizar_embed_calendario(i.guild, self.bot, cfg)

        embed = discord.Embed(
            title="Aniversario Removido",
            description="A sua data de aniversario foi removida com sucesso.",
            color=0x248046,
        )
        if i.guild.icon:
            embed.set_footer(text=i.guild.name, icon_url=i.guild.icon.url)
        await _update(i, embed, discord.ui.View())


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
async def setup(bot: Any) -> None:
    await bot.add_cog(CalendarioCog(bot))