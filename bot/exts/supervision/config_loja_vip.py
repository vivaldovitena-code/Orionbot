from __future__ import annotations

import asyncio
import copy
import re
from datetime import datetime, timezone

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView

# ---------------------------------------------------------------------------
# Metadados do modulo
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "Loja de VIP", "description": "Loja de cargos, VIPs e conversao de saldo"}

SECTION = "loja_vip"
TITLE = "Configure sua Loja"
DESCRIPTION = (
    "Configure e gerencie a loja de cargos e VIPs do servidor, defina as "
    "conversoes de atividade em beneficios e personalize o embed exibido "
    "aos membros."
)

# Secao onde o modulo de VIP (config_vip.py) guarda os cargos vinculados.
SECTION_VIP = "vip"

DEFAULTS: dict = {
    "vips_a_venda": {},      # role_id (str) -> preco em centavos (int)
    "cargos_a_venda": {},    # role_id (str) -> preco em centavos (int)
    "conv_call_horas": 0,    # quantidade de horas usada na ultima definicao
    "conv_call_cents": 0,    # valor total (centavos) correspondente a conv_call_horas
    "conv_msg_qtd": 0,       # quantidade de mensagens usada na ultima definicao
    "conv_msg_cents": 0,     # valor total (centavos) correspondente a conv_msg_qtd
    "log_channel_id": None,
    "shop_channel_id": None,
    "shop_embed": {
        "blocks": [],
        "color": 0x2ECC71,
        "btn_comprar_label": "Comprar",
        "btn_converter_label": "Conversão",
        "btn_saldo_label": "Meu Saldo",
        "message_id": None,
        "channel_id": None,
    },
}


# ---------------------------------------------------------------------------
# Helpers de dinheiro
# ---------------------------------------------------------------------------

_MONEY_RE = re.compile(r"^\d+([.,]\d{1,2})?$")


def _parse_money(raw: str) -> int | None:
    """Converte '10,00', '100,50' ou '0.5' em centavos (int). None se invalido."""
    raw = raw.strip().replace("R$", "").strip()
    raw = raw.replace(" ", "")
    if not raw or not _MONEY_RE.match(raw):
        return None
    raw = raw.replace(",", ".")
    try:
        valor = float(raw)
    except ValueError:
        return None
    cents = round(valor * 100)
    if cents <= 0:
        return None
    return int(cents)


def _fmt_money(cents: int) -> str:
    return f"R$ {max(cents, 0) / 100:.2f}"


# ---------------------------------------------------------------------------
# Helpers de conversao (call / mensagens)
# ---------------------------------------------------------------------------

_CALL_CONV_RE = re.compile(r"^(\d+)\s*h\s+(.+)$", re.IGNORECASE)
_MSG_CONV_RE = re.compile(r"^(\d+)\s*m\s+(.+)$", re.IGNORECASE)


def _parse_call_conversion(raw: str) -> tuple[int, int] | None:
    """'3h 5,00' -> (3, 500). None se invalido."""
    m = _CALL_CONV_RE.match(raw.strip())
    if not m:
        return None
    horas = int(m.group(1))
    if horas <= 0:
        return None
    cents = _parse_money(m.group(2))
    if cents is None:
        return None
    return horas, cents


def _parse_msg_conversion(raw: str) -> tuple[int, int] | None:
    """'1000m 5,00' -> (1000, 500). '0' -> (0, 0) (desativa). None se invalido."""
    raw = raw.strip()
    if raw == "0":
        return 0, 0
    m = _MSG_CONV_RE.match(raw)
    if not m:
        return None
    qtd = int(m.group(1))
    if qtd <= 0:
        return None
    cents = _parse_money(m.group(2))
    if cents is None:
        return None
    return qtd, cents


def _call_rate_cents_per_hour(cfg: dict) -> float:
    horas = cfg.get("conv_call_horas", 0)
    cents = cfg.get("conv_call_cents", 0)
    if not horas:
        return 0.0
    return cents / horas


def _msg_rate_cents_per_1000(cfg: dict) -> float:
    qtd = cfg.get("conv_msg_qtd", 0)
    cents = cfg.get("conv_msg_cents", 0)
    if not qtd:
        return 0.0
    return (cents / qtd) * 1000


def _msg_rate_cents_per_message(cfg: dict) -> float:
    qtd = cfg.get("conv_msg_qtd", 0)
    cents = cfg.get("conv_msg_cents", 0)
    if not qtd:
        return 0.0
    return cents / qtd


# ---------------------------------------------------------------------------
# Outros helpers
# ---------------------------------------------------------------------------


async def _save(bot, guild_id: int, full_config: dict) -> None:
    """Salva a config do guild de forma compativel com diferentes assinaturas."""
    try:
        result = bot.save_guild_config(guild_id, full_config)
        if hasattr(result, "__await__"):
            await result
    except TypeError:
        try:
            result = bot.save_guild_config(guild_id)
            if hasattr(result, "__await__"):
                await result
        except TypeError:
            result = bot.save_guild_config()
            if hasattr(result, "__await__"):
                await result


def _info_embed(text: str, *, title: str | None = None, color: int = 0x8B5CF6) -> discord.Embed:
    embed = discord.Embed(description=text, color=color)
    if title:
        embed.title = title
    return embed


def _linked_vip_roles(full_config: dict) -> dict:
    return full_config.get(SECTION_VIP, {}).get("linked_roles", {})


def _fmt_channel(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "Nao foi definido."
    ch = guild.get_channel(channel_id)
    return ch.mention if ch else "Canal removido"


def _fmt_duration(total_seconds: int) -> str:
    """Formata segundos como '48 minuto(s) 49 segundo(s)'."""
    total_seconds = max(int(total_seconds), 0)
    minutos, segundos = divmod(total_seconds, 60)
    return f"{minutos} minuto(s) {segundos} segundo(s)"


# ---------------------------------------------------------------------------
# Integracao com saldo/pontos do usuario
#
# Estas funcoes sao pontos de integracao com o sistema de economia/pontos ja
# existente no bot (bot.economy / bot.points). Caso os atributos nao existam,
# elas retornam 0 de forma segura para nao quebrar os embeds.
# ---------------------------------------------------------------------------


async def _get_saldo_cents(bot, guild_id: int, user_id: int) -> int:
    economy = getattr(bot, "economy", None)
    if economy is not None:
        try:
            result = economy.get_balance(guild_id, user_id)
            if hasattr(result, "__await__"):
                result = await result
            return int(result)
        except Exception:
            pass
    return 0


async def _get_call_seconds(bot, guild_id: int, user_id: int) -> int:
    points = getattr(bot, "points", None)
    if points is not None:
        try:
            result = points.get_call_seconds(guild_id, user_id)
            if hasattr(result, "__await__"):
                result = await result
            return int(result)
        except Exception:
            pass
    return 0


async def _get_message_count(bot, guild_id: int, user_id: int) -> int:
    points = getattr(bot, "points", None)
    if points is not None:
        try:
            result = points.get_message_count(guild_id, user_id)
            if hasattr(result, "__await__"):
                result = await result
            return int(result)
        except Exception:
            pass
    return 0


async def _credit_saldo(bot, guild_id: int, user_id: int, cents: int) -> None:
    economy = getattr(bot, "economy", None)
    if economy is not None:
        try:
            result = economy.add_balance(guild_id, user_id, cents)
            if hasattr(result, "__await__"):
                await result
        except Exception:
            pass


async def _debit_saldo(bot, guild_id: int, user_id: int, cents: int) -> bool:
    """Debita 'cents' do saldo do usuario. Retorna True se o debito foi
    efetuado com sucesso, False caso o sistema de economia recuse (ex: saldo
    insuficiente detectado no proprio backend) ou nao esteja disponivel.

    Tenta, nesta ordem, os metodos mais comuns de um sistema de economia:
    remove_balance / charge / subtract_balance. Caso nenhum exista, cai para
    add_balance com valor negativo. Ajuste esta funcao para o nome real do
    metodo usado pelo seu sistema de economia, se for diferente.
    """
    economy = getattr(bot, "economy", None)
    if economy is None:
        return False

    for method_name in ("remove_balance", "charge", "subtract_balance"):
        method = getattr(economy, method_name, None)
        if method is None:
            continue
        try:
            result = method(guild_id, user_id, cents)
            if hasattr(result, "__await__"):
                result = await result
            return True if result is None else bool(result)
        except Exception:
            return False

    try:
        result = economy.add_balance(guild_id, user_id, -cents)
        if hasattr(result, "__await__"):
            await result
        return True
    except Exception:
        return False


async def _deduct_call_seconds(bot, guild_id: int, user_id: int, seconds: int) -> None:
    points = getattr(bot, "points", None)
    if points is not None:
        try:
            result = points.deduct_call_seconds(guild_id, user_id, seconds)
            if hasattr(result, "__await__"):
                await result
        except Exception:
            pass


async def _deduct_messages(bot, guild_id: int, user_id: int, qtd: int) -> None:
    points = getattr(bot, "points", None)
    if points is not None:
        try:
            result = points.deduct_messages(guild_id, user_id, qtd)
            if hasattr(result, "__await__"):
                await result
        except Exception:
            pass


def _conversao_embed(guild: discord.Guild, bot, cfg: dict, saldo_cents: int, call_seconds: int, msg_count: int) -> discord.Embed:
    """Embed ephemeral mostrado ao clicar em 'Conversão' (identico ao print anexado)."""
    call_rate_hora = _call_rate_cents_per_hour(cfg)
    msg_rate_1000 = _msg_rate_cents_per_1000(cfg)

    embed = discord.Embed(color=0x8B5CF6)
    embed.set_author(
        name=f"Conversões - {guild.name}",
        icon_url=bot.user.display_avatar.url if bot.user else discord.Embed.Empty,
    )
    embed.description = "Escolha a conversão que você deseja realizar"
    embed.add_field(
        name="Conversão:",
        value=(
            f"1000 mensagens: {_fmt_money(round(msg_rate_1000))}\n"
            f"1 hora(call): {_fmt_money(round(call_rate_hora))}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Informações:",
        value=(
            f"Seu saldo: {_fmt_money(saldo_cents)}\n"
            f"Tempo em Call: {_fmt_duration(call_seconds)}\n"
            f"Mensagens enviadas: {msg_count}"
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(
        text=f"{guild.name} \u2022 Hoje as {datetime.now().strftime('%H:%M')}",
        icon_url=bot.user.display_avatar.url if bot.user else discord.Embed.Empty,
    )
    return embed


def _saldo_embed(guild: discord.Guild, bot, saldo_cents: int, call_seconds: int, msg_count: int) -> discord.Embed:
    """Embed ephemeral mostrado ao clicar em 'Meu Saldo' (identico ao print anexado)."""
    embed = discord.Embed(color=0x8B5CF6)
    embed.set_author(
        name=f"Loja - {guild.name}",
        icon_url=bot.user.display_avatar.url if bot.user else discord.Embed.Empty,
    )
    embed.description = "Informações:"
    embed.add_field(
        name="\u200b",
        value=(
            f"Seu saldo: {_fmt_money(saldo_cents)}\n"
            f"Tempo em Call: {_fmt_duration(call_seconds)}\n"
            f"Mensagens enviadas: {msg_count}"
        ),
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(
        text=f"{guild.name} \u2022 Hoje as {datetime.now().strftime('%H:%M')}",
        icon_url=bot.user.display_avatar.url if bot.user else discord.Embed.Empty,
    )
    return embed


async def _refresh_panel(
    panel_message: discord.Message | None,
    bot,
    guild: discord.Guild,
    owner_id: int,
    module_slug: str,
) -> None:
    if panel_message is None:
        return
    full_config = bot.get_guild_config(guild.id)
    embed = await build_panel(guild, bot, full_config)
    view = ConfigView(bot, owner_id, module_slug)
    try:
        await panel_message.edit(embed=embed, view=view)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# build_panel — painel de configuracao principal
# ---------------------------------------------------------------------------


async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = {**DEFAULTS, **config.get(SECTION, {})}
    vips = cfg.get("vips_a_venda", {})
    cargos = cfg.get("cargos_a_venda", {})

    call_rate_hora = _call_rate_cents_per_hour(cfg)
    msg_rate_1000 = _msg_rate_cents_per_1000(cfg)

    embed = discord.Embed(color=0x8B5CF6)
    embed.set_author(
        name=f"Configure sua Loja - {guild.name}",
        icon_url=bot.user.display_avatar.url if bot.user else discord.Embed.Empty,
    )
    embed.description = f"Vips a Venda: {len(vips)}\nCargos a Venda: {len(cargos)}"

    embed.add_field(
        name="Conversoes:",
        value=(
            f"1000 mensagens: {_fmt_money(round(msg_rate_1000))}\n"
            f"1 hora(call): {_fmt_money(round(call_rate_hora))}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Canais:",
        value=(
            f"Canal de Logs: {_fmt_channel(guild, cfg.get('log_channel_id'))}\n"
            f"Embed Loja: {_fmt_channel(guild, cfg.get('shop_channel_id'))}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Observacoes:",
        value=(
            "Defina o preco de conversao de mensagens e de tempo em call que "
            "o usuario recebera ao converter.\n"
            "Ex: Voce definiu 1 hora em call por R$ 0.50 entao, o usuario "
            "recebera R$ 0.50 e perdera 1 hora de seu tempo em call."
        ),
        inline=False,
    )

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(
        text=f"{guild.name} \u2022 Hoje as {datetime.now().strftime('%H:%M')}",
        icon_url=bot.user.display_avatar.url if bot.user else discord.Embed.Empty,
    )
    return embed


# ---------------------------------------------------------------------------
# Vender VIP
# ---------------------------------------------------------------------------


class _VipSaleSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild, linked_roles: dict) -> None:
        options = []
        for role_id, data in linked_roles.items():
            role = guild.get_role(int(role_id))
            label = role.name if role else f"Cargo removido ({role_id})"
            dur = data.get("label", "")
            options.append(discord.SelectOption(label=f"{label} \u2022 {dur}"[:100], value=role_id))
        super().__init__(placeholder="Selecione o VIP...", options=options[:25], row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _VipSaleSelectView = self.view
        await view.prompt_price(interaction, self.values[0])


class _VipSaleSelectView(discord.ui.View):
    def __init__(
        self,
        bot,
        owner_id: int,
        module_slug: str,
        guild: discord.Guild,
        linked_roles: dict,
        panel_message: discord.Message | None,
    ) -> None:
        super().__init__(timeout=180)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._panel_message = panel_message
        self.add_item(_VipSaleSelect(guild, linked_roles))

    async def prompt_price(self, interaction: discord.Interaction, role_id_str: str) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        role = guild.get_role(int(role_id_str))
        role_txt = role.mention if role else f"Cargo removido ({role_id_str})"

        prompt_embed = _info_embed(
            f"Informe o valor que deseja vender para o vip {role_txt}\n\n"
            "**Exemplo:** `10,00`  |  `100,50`\n\n"
            "Voce tem 60 segundos para responder.",
            title="Vender VIP",
        )
        await interaction.response.edit_message(embed=prompt_embed, view=None)

        channel = interaction.channel

        def check(m: discord.Message) -> bool:
            return m.author.id == self._owner_id and m.channel.id == channel.id

        try:
            msg = await interaction.client.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            await interaction.edit_original_response(
                embed=_info_embed("Tempo esgotado. Clique novamente em Vender VIP para tentar de novo."),
            )
            return

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        cents = _parse_money(msg.content)
        if cents is None:
            await interaction.edit_original_response(
                embed=_info_embed("Valor invalido. Utilize por exemplo: `10,00` ou `100,50`.")
            )
            return

        full_config = self._bot.get_guild_config(guild.id)
        section_cfg = full_config.setdefault(SECTION, {})
        vips = section_cfg.setdefault("vips_a_venda", {})
        vips[role_id_str] = cents
        await _save(self._bot, guild.id, full_config)

        await _refresh_panel(self._panel_message, self._bot, guild, self._owner_id, self._module_slug)

        await interaction.edit_original_response(
            embed=_info_embed(f"VIP {role_txt} colocado a venda por {_fmt_money(cents)}.", title="Vender VIP")
        )


class _BtnVenderVip(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Vender VIP", style=discord.ButtonStyle.primary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        panel_message = interaction.message
        full_config = self._bot.get_guild_config(guild.id)
        linked_roles = _linked_vip_roles(full_config)

        if not linked_roles:
            await interaction.response.send_message(
                embed=_info_embed(
                    "Nenhum VIP configurado. Vincule cargos VIP no modulo VIP antes de coloca-los a venda."
                ),
                ephemeral=True,
            )
            return

        view = _VipSaleSelectView(
            self._bot, self._owner_id, self._module_slug, guild, linked_roles, panel_message
        )
        embed = _info_embed("Selecione o VIP que deseja colocar a venda:", title="Vender VIP")
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# Vender Cargo
# ---------------------------------------------------------------------------


class _CargoRoleSelect(discord.ui.RoleSelect):
    def __init__(self) -> None:
        super().__init__(placeholder="Selecione o cargo...", min_values=1, max_values=1, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _CargoSaleSelectView = self.view
        await view.prompt_price(interaction, self.values[0])


class _CargoSaleSelectView(discord.ui.View):
    def __init__(
        self, bot, owner_id: int, module_slug: str, panel_message: discord.Message | None
    ) -> None:
        super().__init__(timeout=180)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._panel_message = panel_message
        self.add_item(_CargoRoleSelect())

    async def prompt_price(self, interaction: discord.Interaction, role: discord.Role) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        prompt_embed = _info_embed(
            f"Informe o valor que deseja vender para o cargo {role.mention}\n\n"
            "**Exemplo:** `10,00`  |  `100,50`\n\n"
            "Voce tem 60 segundos para responder.",
            title="Vender Cargo",
        )
        await interaction.response.edit_message(embed=prompt_embed, view=None)

        channel = interaction.channel

        def check(m: discord.Message) -> bool:
            return m.author.id == self._owner_id and m.channel.id == channel.id

        try:
            msg = await interaction.client.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            await interaction.edit_original_response(
                embed=_info_embed("Tempo esgotado. Clique novamente em Vender Cargo para tentar de novo.")
            )
            return

        try:
            await msg.delete()
        except discord.HTTPException:
            pass

        cents = _parse_money(msg.content)
        if cents is None:
            await interaction.edit_original_response(
                embed=_info_embed("Valor invalido. Utilize por exemplo: `10,00` ou `100,50`.")
            )
            return

        full_config = self._bot.get_guild_config(guild.id)
        section_cfg = full_config.setdefault(SECTION, {})
        cargos = section_cfg.setdefault("cargos_a_venda", {})
        cargos[str(role.id)] = cents
        await _save(self._bot, guild.id, full_config)

        await _refresh_panel(self._panel_message, self._bot, guild, self._owner_id, self._module_slug)

        await interaction.edit_original_response(
            embed=_info_embed(f"Cargo {role.mention} colocado a venda por {_fmt_money(cents)}.", title="Vender Cargo")
        )


class _BtnVenderCargo(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Vender Cargo", style=discord.ButtonStyle.primary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        panel_message = interaction.message
        view = _CargoSaleSelectView(self._bot, self._owner_id, self._module_slug, panel_message)
        embed = _info_embed("Selecione o cargo que deseja colocar a venda:", title="Vender Cargo")
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# Definir Conversoes
# ---------------------------------------------------------------------------


class _BtnDefinirConversoes(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Definir Conversoes", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        panel_message = interaction.message
        channel = interaction.channel

        prompt_call = _info_embed(
            f"{interaction.user.mention} informe o valor da conversao de 1 hora de tempo em "
            "call que o usuario recebera ao converter.\n\n"
            "**Exemplo:** `1h 0,10`  |  `1h 0,50` para centavos  e  `1h 1,50`  |  `3h 5,00` para reais.\n\n"
            "Voce tem 60 segundos para responder.",
            title="Definir Conversoes",
        )
        await interaction.response.send_message(embed=prompt_call, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == self._owner_id and m.channel.id == channel.id

        try:
            msg_call = await interaction.client.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=_info_embed("Tempo esgotado. Clique novamente em Definir Conversoes para tentar de novo."),
                ephemeral=True,
            )
            return

        try:
            await msg_call.delete()
        except discord.HTTPException:
            pass

        call_parsed = _parse_call_conversion(msg_call.content)
        if call_parsed is None:
            await interaction.followup.send(
                embed=_info_embed(
                    "Valor invalido. Utilize o formato `<horas>h <valor>`, "
                    "por exemplo: `1h 0,50` ou `3h 5,00`."
                ),
                ephemeral=True,
            )
            return
        call_horas, call_cents = call_parsed

        prompt_msg = _info_embed(
            f"{interaction.user.mention} informe o valor da conversao de 1000 mensagens, "
            "ou envie `0` para nao converter.\n\n"
            "**Exemplo:** `1000m 0,10`  |  `500m 0,50` para centavos  e  `3000m 1,50`  |  "
            "`1000m 5,00` para reais.\n\n"
            "Voce tem 60 segundos para responder.",
            title="Definir Conversoes",
        )
        await interaction.edit_original_response(embed=prompt_msg)

        try:
            msg_msgs = await interaction.client.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=_info_embed("Tempo esgotado. Clique novamente em Definir Conversoes para tentar de novo."),
                ephemeral=True,
            )
            return

        try:
            await msg_msgs.delete()
        except discord.HTTPException:
            pass

        msg_parsed = _parse_msg_conversion(msg_msgs.content)
        if msg_parsed is None:
            await interaction.followup.send(
                embed=_info_embed(
                    "Valor invalido. Utilize o formato `<quantidade>m <valor>`, "
                    "por exemplo: `1000m 5,00`, ou envie `0` para desativar."
                ),
                ephemeral=True,
            )
            return
        msg_qtd, msg_cents = msg_parsed

        full_config = self._bot.get_guild_config(guild.id)
        section_cfg = full_config.setdefault(SECTION, {})
        section_cfg["conv_call_horas"] = call_horas
        section_cfg["conv_call_cents"] = call_cents
        section_cfg["conv_msg_qtd"] = msg_qtd
        section_cfg["conv_msg_cents"] = msg_cents
        await _save(self._bot, guild.id, full_config)

        await _refresh_panel(panel_message, self._bot, guild, self._owner_id, self._module_slug)

        await interaction.edit_original_response(
            embed=_info_embed("Conversoes atualizadas com sucesso.", title="Definir Conversoes")
        )


# ---------------------------------------------------------------------------
# Definir Canais
# ---------------------------------------------------------------------------


class _LogChannelSelect(discord.ui.ChannelSelect):
    def __init__(self) -> None:
        super().__init__(
            placeholder="Canal de Logs...",
            channel_types=[discord.ChannelType.text],
            min_values=0,
            max_values=1,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _CanaisView = self.view
        view.log_channel_id = self.values[0].id if self.values else None
        if not interaction.response.is_done():
            await interaction.response.defer()


class _ShopChannelSelect(discord.ui.ChannelSelect):
    def __init__(self) -> None:
        super().__init__(
            placeholder="Embed Loja...",
            channel_types=[discord.ChannelType.text],
            min_values=0,
            max_values=1,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _CanaisView = self.view
        view.shop_channel_id = self.values[0].id if self.values else None
        if not interaction.response.is_done():
            await interaction.response.defer()


class _BtnConfirmarCanais(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _CanaisView = self.view
        await view.confirm(interaction)


class _CanaisView(discord.ui.View):
    def __init__(
        self,
        bot,
        owner_id: int,
        module_slug: str,
        panel_message: discord.Message | None,
        cfg: dict,
    ) -> None:
        super().__init__(timeout=180)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._panel_message = panel_message
        self.log_channel_id: int | None = cfg.get("log_channel_id")
        self.shop_channel_id: int | None = cfg.get("shop_channel_id")
        self.add_item(_LogChannelSelect())
        self.add_item(_ShopChannelSelect())
        self.add_item(_BtnConfirmarCanais())

    async def confirm(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        section_cfg = full_config.setdefault(SECTION, {})
        section_cfg["log_channel_id"] = self.log_channel_id
        section_cfg["shop_channel_id"] = self.shop_channel_id
        await _save(self._bot, guild.id, full_config)

        await _refresh_panel(self._panel_message, self._bot, guild, self._owner_id, self._module_slug)

        await interaction.response.edit_message(
            embed=_info_embed("Canais atualizados com sucesso.", title="Definir Canais"), view=None
        )


class _BtnDefinirCanais(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Definir Canais", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        panel_message = interaction.message
        full_config = self._bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

        view = _CanaisView(self._bot, self._owner_id, self._module_slug, panel_message, cfg)
        embed = _info_embed(
            "Selecione o canal de logs e o canal onde o embed da loja sera publicado:",
            title="Definir Canais",
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# Ver Cargos/Vips
# ---------------------------------------------------------------------------


def _build_listing_embed(guild: discord.Guild, cfg: dict) -> discord.Embed:
    vips = cfg.get("vips_a_venda", {})
    cargos = cfg.get("cargos_a_venda", {})

    lines_vip = []
    for role_id, cents in vips.items():
        role = guild.get_role(int(role_id))
        role_txt = role.mention if role else f"Cargo removido ({role_id})"
        lines_vip.append(f"{role_txt} - {_fmt_money(cents)}")

    lines_cargo = []
    for role_id, cents in cargos.items():
        role = guild.get_role(int(role_id))
        role_txt = role.mention if role else f"Cargo removido ({role_id})"
        lines_cargo.append(f"{role_txt} - {_fmt_money(cents)}")

    embed = discord.Embed(title="Cargos e VIPs a Venda", color=0x8B5CF6)
    embed.add_field(
        name="vips a venda",
        value="\n".join(lines_vip) if lines_vip else "Nenhum VIP a venda.",
        inline=False,
    )
    embed.add_field(
        name="cargos a venda",
        value="\n".join(lines_cargo) if lines_cargo else "Nenhum cargo a venda.",
        inline=False,
    )
    return embed


class _RemoverItemSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild, itens: dict) -> None:
        options = []
        for role_id, cents in itens.items():
            role = guild.get_role(int(role_id))
            label = role.name if role else f"Cargo removido ({role_id})"
            options.append(discord.SelectOption(label=f"{label} - {_fmt_money(cents)}"[:100], value=role_id))
        super().__init__(placeholder="Selecione o item...", options=options[:25], row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _RemoverItemSelectView = self.view
        await view.remover(interaction, self.values[0])


class _RemoverItemSelectView(discord.ui.View):
    def __init__(
        self,
        bot,
        owner_id: int,
        module_slug: str,
        guild: discord.Guild,
        chave: str,
        itens: dict,
        panel_message: discord.Message | None,
    ) -> None:
        super().__init__(timeout=180)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._chave = chave
        self._panel_message = panel_message
        self.add_item(_RemoverItemSelect(guild, itens))

    async def remover(self, interaction: discord.Interaction, role_id_str: str) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        section_cfg = full_config.setdefault(SECTION, {})
        itens = section_cfg.setdefault(self._chave, {})
        itens.pop(role_id_str, None)
        await _save(self._bot, guild.id, full_config)

        await _refresh_panel(self._panel_message, self._bot, guild, self._owner_id, self._module_slug)

        await interaction.response.edit_message(
            embed=_info_embed("Item removido da venda com sucesso."), view=None
        )


class _BtnRemoverVip(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Remover VIP", style=discord.ButtonStyle.danger, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ListagemView = self.view
        await view.remover_menu(interaction, "vips_a_venda", "Remover VIP")


class _BtnRemoverCargo(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Remover Cargo", style=discord.ButtonStyle.danger, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _ListagemView = self.view
        await view.remover_menu(interaction, "cargos_a_venda", "Remover Cargo")


class _ListagemView(discord.ui.View):
    def __init__(
        self, bot, owner_id: int, module_slug: str, panel_message: discord.Message | None
    ) -> None:
        super().__init__(timeout=180)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._panel_message = panel_message
        self.add_item(_BtnRemoverVip())
        self.add_item(_BtnRemoverCargo())

    async def remover_menu(self, interaction: discord.Interaction, chave: str, titulo: str) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
        itens = cfg.get(chave, {})

        if not itens:
            await interaction.response.send_message(
                embed=_info_embed("Nao ha itens para remover."), ephemeral=True
            )
            return

        view = _RemoverItemSelectView(
            self._bot, self._owner_id, self._module_slug, guild, chave, itens, self._panel_message
        )
        embed = _info_embed("Selecione o item que deseja remover da venda:", title=titulo)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class _BtnVerCargosVips(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Ver Cargos/Vips", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        panel_message = interaction.message
        full_config = self._bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

        embed = _build_listing_embed(guild, cfg)
        view = _ListagemView(self._bot, self._owner_id, self._module_slug, panel_message)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ---------------------------------------------------------------------------
# Resetar
# ---------------------------------------------------------------------------


class _ResetConfirmView(discord.ui.View):
    def __init__(
        self, bot, owner_id: int, module_slug: str, panel_message: discord.Message | None
    ) -> None:
        super().__init__(timeout=60)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._panel_message = panel_message

    @discord.ui.button(label="Confirmar Reset", style=discord.ButtonStyle.danger, row=0)
    async def confirmar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        full_config[SECTION] = copy.deepcopy(DEFAULTS)
        await _save(self._bot, guild.id, full_config)

        await _refresh_panel(self._panel_message, self._bot, guild, self._owner_id, self._module_slug)

        await interaction.response.edit_message(
            embed=_info_embed("Todas as configuracoes da loja foram restauradas para o padrao."),
            view=None,
        )

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary, row=0)
    async def cancelar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return
        await interaction.response.edit_message(embed=_info_embed("Reset cancelado."), view=None)


class _BtnResetar(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Resetar", style=discord.ButtonStyle.danger, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        panel_message = interaction.message
        view = _ResetConfirmView(self._bot, self._owner_id, self._module_slug, panel_message)
        embed = _info_embed(
            "Tem certeza que deseja resetar todas as configuracoes da loja? "
            "Isto ira remover todos os VIPs, cargos, conversoes e canais configurados.",
            title="Resetar Loja",
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ===========================================================================
# Configurar Embed — Builder Components V2 (identico em estrutura ao builder
# de DM anexado, adaptado para o embed da loja)
# ===========================================================================

_EMPTY_PREVIEW_DESC = (
    "Nenhum item adicionado ainda. Utilize o menu **Adicionar Item** abaixo "
    "para montar o embed da sua loja."
)

_BLOCK_TYPE_LABELS = {
    "section": "Texto/Secao",
    "gallery": "Galeria",
    "separator": "Separador",
}


async def _http_post_followup(interaction: discord.Interaction, payload: dict) -> dict | None:
    """Envia mensagem via followup usando payload raw (Components V2).

    Se ja existir um utilitario equivalente partilhado no bot, prefira
    importa-lo em vez desta implementacao local.
    """
    try:
        route = discord.http.Route(
            "POST",
            "/webhooks/{application_id}/{interaction_token}",
            application_id=interaction.client.application_id,
            interaction_token=interaction.token,
        )
        return await interaction.client.http.request(route, json=payload, params={"wait": "true"})
    except discord.HTTPException:
        return None


async def _http_patch_followup(
    interaction: discord.Interaction, message_id: int, payload: dict
) -> dict | None:
    try:
        route = discord.http.Route(
            "PATCH",
            "/webhooks/{application_id}/{interaction_token}/messages/{message_id}",
            application_id=interaction.client.application_id,
            interaction_token=interaction.token,
            message_id=message_id,
        )
        return await interaction.client.http.request(route, json=payload)
    except discord.HTTPException:
        return None


def _build_v2_components(shop_cfg: dict) -> list:
    """Converte os blocos configurados em componentes Components V2."""
    components: list = []
    for block in shop_cfg.get("blocks", []):
        btype = block.get("type")

        if btype == "section":
            text = block.get("text", "") or "-"
            image_url = (block.get("image_url") or "").strip()
            text_component = {"type": 10, "content": text}
            if image_url:
                components.append({
                    "type": 9,
                    "components": [text_component],
                    "accessory": {"type": 11, "media": {"url": image_url}},
                })
            else:
                components.append(text_component)

        elif btype == "gallery":
            images = block.get("images", [])
            if images:
                components.append({
                    "type": 12,
                    "items": [{"media": {"url": u}} for u in images[:10]],
                })

        elif btype == "separator":
            components.append({
                "type": 14,
                "divider": bool(block.get("has_line", False)),
                "spacing": block.get("spacing", 1),
            })

    return components


def _shop_action_row_component(shop_cfg: dict) -> dict:
    """Action Row com os 3 botoes predefinidos (Comprar / Conversao / Meu Saldo).

    Este componente e inserido DENTRO do container (type 17) do Components V2,
    para que os botoes fiquem visualmente dentro do embed.
    """
    comprar_label = (shop_cfg.get("btn_comprar_label") or "Comprar")[:80]
    converter_label = (shop_cfg.get("btn_converter_label") or "Conversão")[:80]
    saldo_label = (shop_cfg.get("btn_saldo_label") or "Meu Saldo")[:80]
    return {
        "type": 1,
        "components": [
            {"type": 2, "style": 3, "label": comprar_label, "custom_id": "loja_comprar"},
            {"type": 2, "style": 1, "label": converter_label, "custom_id": "loja_converter"},
            {"type": 2, "style": 2, "label": saldo_label, "custom_id": "loja_saldo"},
        ],
    }


def _shop_builder_payload(shop_cfg: dict, builder_view: discord.ui.View) -> dict:
    """Payload ephemeral usado enquanto o staff esta editando o embed."""
    preview_inner = _build_v2_components(shop_cfg)
    color = shop_cfg.get("color")

    if preview_inner:
        container_components = preview_inner + [_shop_action_row_component(shop_cfg)]
    else:
        container_components = [
            {"type": 10, "content": "## Preview do Embed da Loja"},
            {"type": 14, "divider": False, "spacing": 1},
            {"type": 10, "content": _EMPTY_PREVIEW_DESC},
            _shop_action_row_component(shop_cfg),
        ]

    container: dict = {"type": 17, "components": container_components}

    if color is not None:
        container["accent_color"] = color

    outer: list = [container, {"type": 14, "divider": True, "spacing": 1}]
    outer.extend(builder_view.to_components())

    return {
        "components": outer,
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


def _shop_payload_final(shop_cfg: dict) -> dict:
    """Payload da mensagem real publicada no canal 'Embed Loja'.

    Os 3 botoes (Comprar / Conversao / Meu Saldo) sao inseridos como uma
    Action Row DENTRO do container, para ficarem visualmente dentro do embed.
    """
    inner = _build_v2_components(shop_cfg)
    color = shop_cfg.get("color")
    components_list = inner if inner else [{"type": 10, "content": _EMPTY_PREVIEW_DESC}]
    components_list = components_list + [_shop_action_row_component(shop_cfg)]

    container: dict = {
        "type": 17,
        "components": components_list,
    }
    if color is not None:
        container["accent_color"] = color

    return {
        "components": [container],
        "flags": 1 << 15,
        "embeds": [],
        "attachments": [],
        "content": "",
    }


async def _open_loja_builder(interaction: discord.Interaction, builder: "LojaBuilderView") -> None:
    payload = _shop_builder_payload(builder.shop_cfg, builder)
    data = await _http_post_followup(interaction, payload)
    if data and data.get("id"):
        try:
            msg_id = int(data["id"])
            builder.message_id = msg_id
            interaction.client._connection.store_view(builder, msg_id)
        except (KeyError, ValueError):
            pass
    else:
        await interaction.followup.send(
            "Nao foi possivel abrir o builder. Verifique a ligacao e tente novamente.",
            ephemeral=True,
        )


async def _patch_loja_builder(interaction: discord.Interaction, builder: "LojaBuilderView") -> None:
    builder.rebuild()
    payload = _shop_builder_payload(builder.shop_cfg, builder)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    if builder.message_id:
        await _http_patch_followup(interaction, builder.message_id, payload)
        try:
            interaction.client._connection.store_view(builder, builder.message_id)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# SeparatorView — identica ao standalone
# ---------------------------------------------------------------------------


class SepTipoSelect(discord.ui.Select):
    def __init__(self, sep_view: "SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(
                label="Com linha",
                value="com_linha",
                description="Adiciona uma linha divisoria visivel",
                default=sep_view._has_line is True,
            ),
            discord.SelectOption(
                label="Sem linha",
                value="sem_linha",
                description="Apenas espacamento, sem linha visivel",
                default=sep_view._has_line is False,
            ),
        ]
        super().__init__(placeholder="Escolha o tipo do separador", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._has_line = (self.values[0] == "com_linha")
        await self._sv._refresh(interaction)


class SepEspacoSelect(discord.ui.Select):
    def __init__(self, sep_view: "SeparatorView"):
        self._sv = sep_view
        options = [
            discord.SelectOption(
                label="Pequeno",
                value="1",
                description="Espacamento reduzido entre blocos",
                default=sep_view._spacing == 1,
            ),
            discord.SelectOption(
                label="Grande",
                value="2",
                description="Espacamento amplo entre blocos",
                default=sep_view._spacing == 2,
            ),
        ]
        super().__init__(placeholder="Escolha o tamanho do espacamento", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        self._sv._spacing = int(self.values[0])
        await self._sv._refresh(interaction)


class SepConfirmButton(discord.ui.Button):
    def __init__(self, sep_view: "SeparatorView"):
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if self._sv._has_line is None:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Escolhe o **Tipo** antes de confirmar.", ephemeral=True
                )
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        block = {
            "type": "separator",
            "has_line": self._sv._has_line,
            "spacing": self._sv._spacing,
        }
        blocks = self._sv.builder.shop_cfg.setdefault("blocks", [])
        idx = self._sv.edit_index
        if idx is not None and 0 <= idx < len(blocks):
            blocks[idx] = block
        else:
            blocks.append(block)

        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

        await _patch_loja_builder(interaction, self._sv.builder)


class SepCancelButton(discord.ui.Button):
    def __init__(self, sep_view: "SeparatorView"):
        super().__init__(label="Cancelar", style=discord.ButtonStyle.secondary, row=2)
        self._sv = sep_view

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        try:
            await asyncio.wait_for(interaction.delete_original_response(), timeout=4.0)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


class SeparatorView(discord.ui.View):
    def __init__(self, builder: "LojaBuilderView", *, edit_index: int | None = None):
        super().__init__(timeout=120)
        self.builder = builder
        self.edit_index = edit_index
        self._sep_msg_id: int | None = None

        if edit_index is not None:
            block = builder.shop_cfg["blocks"][edit_index]
            self._has_line = block.get("has_line", False)
            self._spacing = block.get("spacing", 1)
        else:
            self._has_line = None
            self._spacing = 1

        self._build_items()

    def _build_items(self) -> None:
        self.clear_items()
        self.add_item(SepTipoSelect(self))
        self.add_item(SepEspacoSelect(self))
        self.add_item(SepConfirmButton(self))
        self.add_item(SepCancelButton(self))

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._build_items()
        try:
            await asyncio.wait_for(
                interaction.edit_original_response(
                    content=(
                        "### Configurar Separador\n"
                        "Escolha o tipo e o espacamento do separador."
                    ),
                    view=self,
                ),
                timeout=5.0,
            )
            if self._sep_msg_id:
                interaction.client._connection.store_view(self, self._sep_msg_id)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass


async def _open_separator_view(
    interaction: discord.Interaction,
    builder: "LojaBuilderView",
    edit_index: int | None = None,
) -> None:
    sep_view = SeparatorView(builder, edit_index=edit_index)

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    try:
        msg = await asyncio.wait_for(
            interaction.followup.send(
                content=(
                    "### Configurar Separador\n"
                    "Escolha o tipo e o espacamento do separador."
                ),
                view=sep_view,
                ephemeral=True,
                wait=True,
            ),
            timeout=6.0,
        )
        sep_view._sep_msg_id = msg.id
        interaction.client._connection.store_view(sep_view, msg.id)
    except (asyncio.TimeoutError, discord.HTTPException) as e:
        try:
            await interaction.followup.send(
                f"Nao foi possivel abrir o configurador do separador. ({e})",
                ephemeral=True,
            )
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Modais do builder V2 (secao, galeria, cor)
# ---------------------------------------------------------------------------


class LojaSectionModal(discord.ui.Modal, title="Adicionar Texto / Secao"):
    image_url = discord.ui.TextInput(
        label="URL da imagem (opcional)",
        style=discord.TextStyle.short,
        required=False,
        max_length=512,
        placeholder="https://exemplo.com/banner.png",
    )
    text = discord.ui.TextInput(
        label="Texto (suporta markdown do Discord)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
        placeholder="Descreva os VIPs e cargos disponiveis na loja",
    )
    btn_comprar = discord.ui.TextInput(
        label="Nome do botao Comprar",
        style=discord.TextStyle.short,
        required=False,
        max_length=80,
        placeholder="Ex: Comprar",
    )
    btn_converter = discord.ui.TextInput(
        label="Nome do botao Conversão",
        style=discord.TextStyle.short,
        required=False,
        max_length=80,
        placeholder="Ex: Conversão",
    )
    btn_saldo = discord.ui.TextInput(
        label="Nome do botao Meu Saldo",
        style=discord.TextStyle.short,
        required=False,
        max_length=80,
        placeholder="Ex: Meu Saldo",
    )

    def __init__(self, builder: "LojaBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.shop_cfg["blocks"][edit_index]
            self.image_url.default = b.get("image_url", "")
            self.text.default = b.get("text", "")
        self.btn_comprar.default = builder.shop_cfg.get("btn_comprar_label", "Comprar")
        self.btn_converter.default = builder.shop_cfg.get("btn_converter_label", "Conversão")
        self.btn_saldo.default = builder.shop_cfg.get("btn_saldo_label", "Meu Saldo")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        block = {
            "type": "section",
            "image_url": self.image_url.value.strip(),
            "text": self.text.value,
        }
        blocks = self.builder.shop_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)

        if self.btn_comprar.value.strip():
            self.builder.shop_cfg["btn_comprar_label"] = self.btn_comprar.value.strip()
        if self.btn_converter.value.strip():
            self.builder.shop_cfg["btn_converter_label"] = self.btn_converter.value.strip()
        if self.btn_saldo.value.strip():
            self.builder.shop_cfg["btn_saldo_label"] = self.btn_saldo.value.strip()

        await _patch_loja_builder(interaction, self.builder)


class LojaGalleryModal(discord.ui.Modal, title="Galeria de Imagens"):
    links = discord.ui.TextInput(
        label="Links de imagens (um por linha)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=4000,
        placeholder="https://exemplo.com/imagem1.png\nhttps://exemplo.com/imagem2.png",
    )
    posicao = discord.ui.TextInput(
        label="Posicao da galeria  [topo / rodape]",
        style=discord.TextStyle.short,
        required=True,
        max_length=10,
        placeholder="topo  ou  rodape",
        default="topo",
    )

    def __init__(self, builder: "LojaBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.shop_cfg["blocks"][edit_index]
            imgs = block.get("images", [])
            if imgs:
                self.links.default = "\n".join(imgs[:10])
            current_pos = block.get("position", "header")
            self.posicao.default = "topo" if current_pos == "header" else "rodape"

    @staticmethod
    def _parse_position(raw: str) -> str:
        val = raw.strip().lower()
        if val in ("topo", "header", "t", "h", "1", "top", "acima"):
            return "header"
        if val in ("rodape", "footer", "r", "f", "2", "baixo", "abaixo"):
            return "footer"
        return "header"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        raw_links = self.links.value or ""
        urls = [u.strip() for u in raw_links.strip().splitlines() if u.strip()][:10]
        if not urls:
            try:
                await interaction.followup.send(
                    "Nenhum link valido fornecido. Adiciona pelo menos um URL de imagem.",
                    ephemeral=True,
                )
            except Exception:
                pass
            return
        position = self._parse_position(self.posicao.value)
        block = {"type": "gallery", "images": urls, "position": position}
        blocks = self.builder.shop_cfg.setdefault("blocks", [])
        if self.edit_index is not None and 0 <= self.edit_index < len(blocks):
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_loja_builder(interaction, self.builder)


class LojaColorModal(discord.ui.Modal, title="Definir Cor da Borda"):
    hex_color = discord.ui.TextInput(
        label="Cor em hexadecimal (sem #)",
        placeholder="Ex: 2ECC71",
        max_length=7,
        required=True,
    )

    def __init__(self, builder: "LojaBuilderView"):
        super().__init__()
        self.builder = builder
        self.hex_color.default = hex(builder.shop_cfg.get("color", 0x2ECC71))[2:].upper()

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            try:
                await interaction.followup.send(
                    "Cor invalida. Use formato hexadecimal sem #, ex: `2ECC71`.",
                    ephemeral=True,
                )
            except Exception:
                pass
            return
        self.builder.shop_cfg["color"] = color
        await _patch_loja_builder(interaction, self.builder)


# ---------------------------------------------------------------------------
# LojaBuilderView
# Layout:
#   Row 0: Select "Adicionar item"
#   Row 1: Select "Editar item"
#   Row 2: Botao Cor | Botao Enviar | Botao Salvar
# ---------------------------------------------------------------------------


class LojaBuilderView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, shop_cfg: dict):
        super().__init__(timeout=600)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.shop_cfg: dict = shop_cfg
        self.message_id: int | None = None
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(LojaAddItemSelect(self))
        self.add_item(LojaEditItemSelect(self))
        self.add_item(LojaColorButton(self))
        self.add_item(EnviarEmbedButton(self))
        self.add_item(SalvarConfigButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()

    def _check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id


class LojaAddItemSelect(discord.ui.Select):
    def __init__(self, builder: LojaBuilderView):
        options = [
            discord.SelectOption(
                label="Texto / Secao",
                value="section",
                description="Texto com imagem opcional e botoes Comprar / Converter",
            ),
            discord.SelectOption(
                label="Galeria",
                value="gallery",
                description="Imagem grande acima ou abaixo do texto",
            ),
            discord.SelectOption(
                label="Separador",
                value="separator",
                description="Linha ou espaco entre blocos",
            ),
            discord.SelectOption(
                label="Resetar Tudo",
                value="reset",
                description="Remove todos os blocos configurados",
            ),
        ]
        super().__init__(placeholder="Adicionar item", options=options, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        btype = self.values[0]

        if btype == "reset":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            self.builder.shop_cfg["blocks"] = []
            await _patch_loja_builder(interaction, self.builder)

        elif btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(LojaSectionModal(self.builder)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass

        elif btype == "separator":
            await _open_separator_view(interaction, self.builder)

        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(LojaGalleryModal(self.builder)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class LojaEditItemSelect(discord.ui.Select):
    def __init__(self, builder: LojaBuilderView):
        blocks = builder.shop_cfg.get("blocks", [])
        options = []

        for i, block in enumerate(blocks):
            btype = block.get("type", "")
            label = _BLOCK_TYPE_LABELS.get(btype, btype)

            if btype == "section":
                has_img = "img " if block.get("image_url", "").strip() else ""
                txt = (block.get("text", "") or "-")[:35]
                preview = f"{has_img}{txt}".strip()
            elif btype == "gallery":
                n = len(block.get("images", []))
                pos = "topo" if block.get("position", "header") == "header" else "rodape"
                preview = f"{n} imagem(ns) - {pos}"
            elif btype == "separator":
                preview = "com linha" if block.get("has_line") else "sem linha"
            else:
                preview = ""

            options.append(discord.SelectOption(
                label=f"[{i + 1}] {label}",
                value=str(i),
                description=(preview[:50] if preview else "Clica para editar"),
            ))

        disabled = not options
        if disabled:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]

        super().__init__(placeholder="Editar item", options=options, disabled=disabled, row=1)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        if self.values[0] == "_none":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
            return

        idx = int(self.values[0])
        block = self.builder.shop_cfg["blocks"][idx]
        btype = block.get("type")

        if btype == "section":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(LojaSectionModal(self.builder, edit_index=idx)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        elif btype == "separator":
            await _open_separator_view(interaction, self.builder, edit_index=idx)
        elif btype == "gallery":
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(
                        interaction.response.send_modal(LojaGalleryModal(self.builder, edit_index=idx)),
                        timeout=2.5,
                    )
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass
        else:
            if not interaction.response.is_done():
                try:
                    await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
                except (asyncio.TimeoutError, discord.HTTPException):
                    pass


class LojaColorButton(discord.ui.Button):
    def __init__(self, builder: LojaBuilderView):
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(
                    interaction.response.send_modal(LojaColorModal(self.builder)),
                    timeout=2.5,
                )
            except (asyncio.TimeoutError, discord.HTTPException):
                pass


class EnviarEmbedButton(discord.ui.Button):
    def __init__(self, builder: LojaBuilderView):
        super().__init__(label="Enviar", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        blocks = self.builder.shop_cfg.get("blocks", [])
        if not blocks:
            try:
                await interaction.followup.send(
                    "Adiciona pelo menos um bloco antes de enviar.", ephemeral=True
                )
            except Exception:
                pass
            return

        guild = interaction.guild
        full_config = self.builder.bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
        shop_channel_id = cfg.get("shop_channel_id")
        channel = guild.get_channel(shop_channel_id) if shop_channel_id else None

        if channel is None:
            try:
                await interaction.followup.send(
                    "Defina o canal 'Embed Loja' em Definir Canais antes de enviar.", ephemeral=True
                )
            except Exception:
                pass
            return

        payload = _shop_payload_final(self.builder.shop_cfg)

        try:
            route = discord.http.Route(
                "POST", "/channels/{channel_id}/messages", channel_id=channel.id
            )
            data = await interaction.client.http.request(route, json=payload)
        except discord.HTTPException as e:
            try:
                await interaction.followup.send(f"Nao foi possivel enviar o embed. ({e})", ephemeral=True)
            except Exception:
                pass
            return

        message_id = int(data["id"]) if data and data.get("id") else None

        section_cfg = full_config.setdefault(SECTION, {})
        shop_embed_cfg = section_cfg.setdefault("shop_embed", {})
        shop_embed_cfg.update(copy.deepcopy(self.builder.shop_cfg))
        shop_embed_cfg["message_id"] = message_id
        shop_embed_cfg["channel_id"] = channel.id
        await _save(self.builder.bot, guild.id, full_config)

        if message_id:
            store_view = LojaStorefrontView(self.builder.bot, self.builder.shop_cfg)
            try:
                interaction.client.add_view(store_view, message_id=message_id)
            except Exception:
                pass

        try:
            await interaction.followup.send(
                f"Embed da loja enviado com sucesso em {channel.mention}.", ephemeral=True
            )
        except Exception:
            pass


class SalvarConfigButton(discord.ui.Button):
    def __init__(self, builder: LojaBuilderView):
        super().__init__(label="Salvar", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.builder._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        guild_id = interaction.guild_id
        full_config = self.builder.bot.get_guild_config(guild_id)
        section_cfg = full_config.setdefault(SECTION, {})
        shop_embed_cfg = section_cfg.setdefault("shop_embed", {})
        shop_embed_cfg.update(copy.deepcopy(self.builder.shop_cfg))
        await _save(self.builder.bot, guild_id, full_config)

        payload = {
            "components": [{
                "type": 10,
                "content": "**Configuracao da loja guardada com sucesso!**\nPodes fechar esta janela.",
            }],
            "flags": 1 << 15,
            "embeds": [],
            "attachments": [],
            "content": "",
        }
        if self.builder.message_id:
            await _http_patch_followup(interaction, self.builder.message_id, payload)
        else:
            try:
                await interaction.followup.send("Guardado com sucesso!", ephemeral=True)
            except Exception:
                pass


class _BtnConfigurarEmbed(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Configurar Embed", style=discord.ButtonStyle.secondary, row=1)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild_id = interaction.guild_id
        full_config = self._bot.get_guild_config(guild_id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
        shop_cfg = copy.deepcopy(cfg.get("shop_embed", {}))
        shop_cfg.setdefault("blocks", [])
        shop_cfg.setdefault("color", 0x2ECC71)
        shop_cfg.setdefault("btn_comprar_label", "Comprar")
        shop_cfg.setdefault("btn_converter_label", "Conversão")
        shop_cfg.setdefault("btn_saldo_label", "Meu Saldo")

        builder = LojaBuilderView(self._bot, self._owner_id, self._module_slug, shop_cfg)

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        await _open_loja_builder(interaction, builder)


# ===========================================================================
# Storefront — view persistente anexada a mensagem publicada no canal
# 'Embed Loja', com os botoes Comprar / Converter Saldo
# ===========================================================================


def _build_compra_embed(guild: discord.Guild, bot, cfg: dict) -> discord.Embed:
    """Embed mostrado ao clicar em 'Comprar', identico ao print anexado:
    lista os VIPs e Cargos a venda lado a lado, com seus precos."""
    vips = cfg.get("vips_a_venda", {})
    cargos = cfg.get("cargos_a_venda", {})

    lines_vip = []
    for role_id, cents in vips.items():
        role = guild.get_role(int(role_id))
        role_txt = role.mention if role else f"Cargo removido ({role_id})"
        lines_vip.append(f"{role_txt} - {_fmt_money(cents)}")

    lines_cargo = []
    for role_id, cents in cargos.items():
        role = guild.get_role(int(role_id))
        role_txt = role.mention if role else f"Cargo removido ({role_id})"
        lines_cargo.append(f"{role_txt} - {_fmt_money(cents)}")

    embed = discord.Embed(color=0x8B5CF6)
    embed.add_field(
        name="Vips a Venda:",
        value="\n".join(lines_vip) if lines_vip else "Nenhum VIP a venda.",
        inline=True,
    )
    embed.add_field(
        name="Cargos a Venda:",
        value="\n".join(lines_cargo) if lines_cargo else "Nenhum cargo a venda.",
        inline=True,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(
        text=f"Powered by {guild.name} \u2022 Hoje as {datetime.now().strftime('%H:%M')}",
        icon_url=bot.user.display_avatar.url if bot.user else discord.Embed.Empty,
    )
    return embed


class _CompraSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]) -> None:
        super().__init__(placeholder="Selecione um item...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        bot = interaction.client

        tipo, role_id_str = self.values[0].split(":", 1)
        role = guild.get_role(int(role_id_str))
        if role is None:
            await interaction.response.send_message(
                embed=_info_embed("Este cargo nao existe mais no servidor."), ephemeral=True
            )
            return
        role_txt = role.mention

        full_config = bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
        chave = "vips_a_venda" if tipo == "vip" else "cargos_a_venda"
        itens = cfg.get(chave, {})
        cents = itens.get(role_id_str)
        if cents is None:
            await interaction.response.send_message(
                embed=_info_embed("Este item nao esta mais a venda."), ephemeral=True
            )
            return

        if role in interaction.user.roles:
            await interaction.response.send_message(
                embed=_info_embed(f"Voce ja possui o cargo {role_txt}."), ephemeral=True
            )
            return

        # --- VERIFICACAO REAL DE SALDO ---
        # Antes desta melhoria, o cargo/VIP era concedido mesmo quando o
        # usuario nao tinha saldo suficiente. Agora o saldo e checado e
        # debitado ANTES de conceder o cargo; se faltar saldo, a compra e
        # bloqueada.
        saldo_cents = await _get_saldo_cents(bot, guild.id, interaction.user.id)
        if saldo_cents < cents:
            faltam = cents - saldo_cents
            await interaction.response.send_message(
                embed=_info_embed(
                    f"Saldo insuficiente para comprar {role_txt}.\n\n"
                    f"Preco: {_fmt_money(cents)}\n"
                    f"Seu saldo: {_fmt_money(saldo_cents)}\n"
                    f"Faltam: {_fmt_money(faltam)}",
                    title="Saldo Insuficiente",
                ),
                ephemeral=True,
            )
            return

        debitado = await _debit_saldo(bot, guild.id, interaction.user.id, cents)
        if not debitado:
            await interaction.response.send_message(
                embed=_info_embed(
                    "Nao foi possivel debitar seu saldo no momento. Tente novamente mais tarde.",
                    title="Erro na Compra",
                ),
                ephemeral=True,
            )
            return

        try:
            await interaction.user.add_roles(role, reason=f"Compra na loja ({_fmt_money(cents)})")
        except discord.HTTPException:
            # Falhou ao conceder o cargo (ex: falta de permissao/hierarquia).
            # Devolve o saldo debitado para nao prejudicar o usuario.
            await _credit_saldo(bot, guild.id, interaction.user.id, cents)
            await interaction.response.send_message(
                embed=_info_embed(
                    "Nao foi possivel conceder o cargo (verifique as permissoes do bot). "
                    "Seu saldo foi devolvido.",
                    title="Erro na Compra",
                ),
                ephemeral=True,
            )
            return

        tipo_label = "VIP" if tipo == "vip" else "cargo"
        await interaction.response.send_message(
            embed=_info_embed(
                f"Compra realizada com sucesso! Voce recebeu o {tipo_label} {role_txt} "
                f"por {_fmt_money(cents)}.",
                title="Loja",
            ),
            ephemeral=True,
        )


class _CompraSelectView(discord.ui.View):
    def __init__(self, options: list[discord.SelectOption]) -> None:
        super().__init__(timeout=180)
        self.add_item(_CompraSelect(options))


class _LojaComprarButton(discord.ui.Button):
    def __init__(self, label: str) -> None:
        super().__init__(label=label, style=discord.ButtonStyle.success, custom_id="loja_comprar")

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        bot = interaction.client
        full_config = bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
        vips = cfg.get("vips_a_venda", {})
        cargos = cfg.get("cargos_a_venda", {})

        if not vips and not cargos:
            await interaction.response.send_message(
                embed=_info_embed("Nao ha VIPs ou cargos a venda no momento."), ephemeral=True
            )
            return

        options = []
        for role_id, cents in vips.items():
            role = guild.get_role(int(role_id))
            label = role.name if role else f"Cargo removido ({role_id})"
            options.append(discord.SelectOption(
                label=f"[VIP] {label} - {_fmt_money(cents)}"[:100],
                value=f"vip:{role_id}",
            ))
        for role_id, cents in cargos.items():
            role = guild.get_role(int(role_id))
            label = role.name if role else f"Cargo removido ({role_id})"
            options.append(discord.SelectOption(
                label=f"[Cargo] {label} - {_fmt_money(cents)}"[:100],
                value=f"cargo:{role_id}",
            ))

        embed = _build_compra_embed(guild, bot, cfg)
        view = _CompraSelectView(options[:25])
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


async def _converter_mensagens(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    bot = interaction.client
    full_config = bot.get_guild_config(guild.id)
    cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

    qtd = await _get_message_count(bot, guild.id, interaction.user.id)
    if qtd <= 0:
        await interaction.response.send_message(
            embed=_info_embed("Voce nao tem mensagens suficientes para converter."), ephemeral=True
        )
        return

    rate = _msg_rate_cents_per_message(cfg)
    cents = round(rate * qtd)
    if rate <= 0 or cents <= 0:
        await interaction.response.send_message(
            embed=_info_embed("A conversao de mensagens nao esta configurada."), ephemeral=True
        )
        return

    # NOTA: ponto de integracao com o sistema de pontos/saldo existente:
    #   await _credit_saldo(bot, guild.id, interaction.user.id, cents)
    #   await _deduct_messages(bot, guild.id, interaction.user.id, qtd)
    await _credit_saldo(bot, guild.id, interaction.user.id, cents)
    await _deduct_messages(bot, guild.id, interaction.user.id, qtd)

    await interaction.response.send_message(
        embed=_info_embed(
            f"Voce converteu {qtd} mensagens e recebeu {_fmt_money(cents)}.",
            title="Converter Mensagens",
        ),
        ephemeral=True,
    )


async def _converter_tempo(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    bot = interaction.client
    full_config = bot.get_guild_config(guild.id)
    cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

    seconds = await _get_call_seconds(bot, guild.id, interaction.user.id)
    if seconds <= 0:
        await interaction.response.send_message(
            embed=_info_embed("Voce nao tem tempo em call suficiente para converter."), ephemeral=True
        )
        return

    rate_hora = _call_rate_cents_per_hour(cfg)
    cents = round(rate_hora * (seconds / 3600))
    if rate_hora <= 0 or cents <= 0:
        await interaction.response.send_message(
            embed=_info_embed("A conversao de tempo em call nao esta configurada."), ephemeral=True
        )
        return

    # NOTA: ponto de integracao com o sistema de pontos/saldo existente:
    #   await _credit_saldo(bot, guild.id, interaction.user.id, cents)
    #   await _deduct_call_seconds(bot, guild.id, interaction.user.id, seconds)
    await _credit_saldo(bot, guild.id, interaction.user.id, cents)
    await _deduct_call_seconds(bot, guild.id, interaction.user.id, seconds)

    await interaction.response.send_message(
        embed=_info_embed(
            f"Voce converteu {_fmt_duration(seconds)} de call e recebeu {_fmt_money(cents)}.",
            title="Converter Tempo",
        ),
        ephemeral=True,
    )


async def _converter_tudo(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    bot = interaction.client
    full_config = bot.get_guild_config(guild.id)
    cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

    qtd = await _get_message_count(bot, guild.id, interaction.user.id)
    seconds = await _get_call_seconds(bot, guild.id, interaction.user.id)

    cents_msgs = round(_msg_rate_cents_per_message(cfg) * qtd) if qtd > 0 else 0
    cents_call = round(_call_rate_cents_per_hour(cfg) * (seconds / 3600)) if seconds > 0 else 0
    total_cents = cents_msgs + cents_call

    if total_cents <= 0:
        await interaction.response.send_message(
            embed=_info_embed("Voce nao tem mensagens ou tempo em call suficientes para converter."),
            ephemeral=True,
        )
        return

    # NOTA: ponto de integracao com o sistema de pontos/saldo existente:
    #   await _credit_saldo(bot, guild.id, interaction.user.id, total_cents)
    #   await _deduct_messages(bot, guild.id, interaction.user.id, qtd)
    #   await _deduct_call_seconds(bot, guild.id, interaction.user.id, seconds)
    await _credit_saldo(bot, guild.id, interaction.user.id, total_cents)
    if qtd > 0:
        await _deduct_messages(bot, guild.id, interaction.user.id, qtd)
    if seconds > 0:
        await _deduct_call_seconds(bot, guild.id, interaction.user.id, seconds)

    resumo = []
    if cents_msgs > 0:
        resumo.append(f"{qtd} mensagens -> {_fmt_money(cents_msgs)}")
    if cents_call > 0:
        resumo.append(f"{_fmt_duration(seconds)} de call -> {_fmt_money(cents_call)}")

    await interaction.response.send_message(
        embed=_info_embed(
            "\n".join(resumo) + f"\n\nTotal recebido: {_fmt_money(total_cents)}",
            title="Converter Tudo",
        ),
        ephemeral=True,
    )


class _BtnConverterMensagens(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Converter Mensagens", style=discord.ButtonStyle.primary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        await _converter_mensagens(interaction)


class _BtnConverterTempo(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Converter Tempo", style=discord.ButtonStyle.primary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        await _converter_tempo(interaction)


class _BtnConverterTudo(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Converter Tudo", style=discord.ButtonStyle.success, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        await _converter_tudo(interaction)


class _ConversaoView(discord.ui.View):
    """View ephemeral com os 3 botoes de conversao (identico ao print anexado)."""

    def __init__(self) -> None:
        super().__init__(timeout=180)
        self.add_item(_BtnConverterMensagens())
        self.add_item(_BtnConverterTempo())
        self.add_item(_BtnConverterTudo())


class _LojaConverterButton(discord.ui.Button):
    def __init__(self, label: str) -> None:
        super().__init__(label=label, style=discord.ButtonStyle.secondary, custom_id="loja_converter")

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        bot = interaction.client
        full_config = bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

        saldo_cents = await _get_saldo_cents(bot, guild.id, interaction.user.id)
        call_seconds = await _get_call_seconds(bot, guild.id, interaction.user.id)
        msg_count = await _get_message_count(bot, guild.id, interaction.user.id)

        embed = _conversao_embed(guild, bot, cfg, saldo_cents, call_seconds, msg_count)
        view = _ConversaoView()
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class _LojaSaldoButton(discord.ui.Button):
    def __init__(self, label: str) -> None:
        super().__init__(label=label, style=discord.ButtonStyle.secondary, custom_id="loja_saldo")

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        bot = interaction.client

        saldo_cents = await _get_saldo_cents(bot, guild.id, interaction.user.id)
        call_seconds = await _get_call_seconds(bot, guild.id, interaction.user.id)
        msg_count = await _get_message_count(bot, guild.id, interaction.user.id)

        embed = _saldo_embed(guild, bot, saldo_cents, call_seconds, msg_count)
        await interaction.response.send_message(embed=embed, ephemeral=True)


class LojaStorefrontView(discord.ui.View):
    """View persistente anexada a mensagem da loja publicada no canal 'Embed Loja'."""

    def __init__(self, bot, shop_cfg: dict | None = None) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        shop_cfg = shop_cfg or {}
        comprar_label = shop_cfg.get("btn_comprar_label") or "Comprar"
        converter_label = shop_cfg.get("btn_converter_label") or "Conversão"
        saldo_label = shop_cfg.get("btn_saldo_label") or "Meu Saldo"
        self.add_item(_LojaComprarButton(comprar_label))
        self.add_item(_LojaConverterButton(converter_label))
        self.add_item(_LojaSaldoButton(saldo_label))


# ---------------------------------------------------------------------------
# ConfigView principal
# ---------------------------------------------------------------------------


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
        self._setup_items()

    def _setup_items(self) -> None:
        module_slug = self.module_slug

        to_keep = []
        for item in self.children:
            cls_name = type(item).__name__
            if cls_name in ("BackToModuleButton", "HomeButton"):
                to_keep.append(item)

        self.clear_items()

        for item in to_keep:
            if type(item).__name__ == "BackToModuleButton":
                self.add_item(item)

        self.add_item(_BtnVenderVip(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnVenderCargo(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnDefinirConversoes(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnDefinirCanais(self.bot, self.owner_id, module_slug))

        self.add_item(_BtnVerCargosVips(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnConfigurarEmbed(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnResetar(self.bot, self.owner_id, module_slug))

        for item in to_keep:
            if type(item).__name__ == "HomeButton":
                self.add_item(item)


# ---------------------------------------------------------------------------
# Cog — reconecta a view persistente da loja apos reinicializacoes do bot
# ---------------------------------------------------------------------------


class LojaVipCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        for guild in self.bot.guilds:
            full_config = self.bot.get_guild_config(guild.id)
            cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
            shop_embed_cfg = cfg.get("shop_embed", {})
            message_id = shop_embed_cfg.get("message_id")
            if not message_id:
                continue
            view = LojaStorefrontView(self.bot, shop_embed_cfg)
            try:
                self.bot.add_view(view, message_id=message_id)
            except Exception:
                pass


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LojaVipCog(bot))