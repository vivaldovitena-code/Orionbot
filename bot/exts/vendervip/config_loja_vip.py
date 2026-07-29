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

MENU_INFO = {"name": "Configurar Loja de VIP", "description": "Loja de cargos, VIPs e vendas via Pix com tickets"}

SECTION = "loja_vip"
TITLE = "Configure sua Loja"
DESCRIPTION = (
    "Configure e gerencie a loja de cargos e VIPs do servidor. As compras sao "
    "feitas via Pix manual: ao escolher um VIP no embed da loja, um ticket de "
    "atendimento e aberto para que a staff de suporte confirme o pagamento e "
    "entregue a compra."
)

# Secao onde o modulo de VIP (config_vip.py) guarda os cargos vinculados.
SECTION_VIP = "vip"

DEFAULTS: dict = {
    "vips_a_venda": {},        # role_id (str) -> preco em centavos (int)
    "cargos_a_venda": {},      # role_id (str) -> preco em centavos (int)
    "vip_emojis": {},          # role_id (str) -> emoji (str), usado no dropdown da loja
    "pix_key": "",
    "pix_message": "Envie print do comprovante após pagamento!",
    "support_role_ids": [],    # cargos que podem entregar/gerenciar os tickets de compra
    "log_channel_id": None,
    "shop_channel_id": None,
    "ticket_category_id": None,
    "ticket_seq": 0,
    "tickets": {},             # channel_id (str) -> dados do ticket de compra
    "shop_embed": {
        "blocks": [],
        "color": 0x2ECC71,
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


def _fmt_category(guild: discord.Guild, category_id: int | None) -> str:
    if not category_id:
        return "Nao foi definida."
    cat = guild.get_channel(category_id)
    return cat.name if cat else "Categoria removida"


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
    support_ids = cfg.get("support_role_ids", [])

    embed = discord.Embed(color=0x8B5CF6)
    embed.set_author(
        name=f"Configure sua Loja - {guild.name}",
        icon_url=bot.user.display_avatar.url if bot.user else discord.Embed.Empty,
    )
    embed.description = f"Vips a Venda: {len(vips)}\nCargos a Venda: {len(cargos)}"

    embed.add_field(
        name="Pix:",
        value=(
            f"Chave configurada: {'Sim' if cfg.get('pix_key') else 'Nao'}\n"
            f"Mensagem ao membro: {cfg.get('pix_message') or DEFAULTS['pix_message']}"
        ),
        inline=False,
    )

    support_txt = ", ".join(f"<@&{rid}>" for rid in support_ids) if support_ids else "Nenhum cargo definido."
    embed.add_field(name="Cargos Suporte (entrega/gestao de tickets):", value=support_txt, inline=False)

    embed.add_field(
        name="Canais:",
        value=(
            f"Canal de Logs: {_fmt_channel(guild, cfg.get('log_channel_id'))}\n"
            f"Embed Loja: {_fmt_channel(guild, cfg.get('shop_channel_id'))}\n"
            f"Categoria de Tickets: {_fmt_category(guild, cfg.get('ticket_category_id'))}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Observacoes:",
        value=(
            "Configure a chave Pix e a mensagem enviada ao membro em **Pix Manual**, "
            "os cargos responsaveis por entregar/gerir tickets em **Cargos Suporte**, "
            "e o canal + categoria em **Definir Canais**. Ao clicar em um VIP no "
            "dropdown da loja, um ticket de compra sera aberto."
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
# Pix Manual (substitui "Definir Conversoes")
# ---------------------------------------------------------------------------


class LojaPixModal(discord.ui.Modal, title="Configurar Pix Manual"):
    pix_key = discord.ui.TextInput(
        label="Chave Pix ou deixar em branco para resetar",
        style=discord.TextStyle.short,
        required=False,
        max_length=200,
        placeholder="Ex: stricker@test.com",
    )
    pix_message = discord.ui.TextInput(
        label="Mensagem enviada ao membro",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=200,
        placeholder="Ex: Envie print do comprovante após pagamento!",
    )

    def __init__(
        self,
        bot,
        owner_id: int,
        module_slug: str,
        panel_message: discord.Message | None,
        cfg: dict,
    ) -> None:
        super().__init__()
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._panel_message = panel_message
        self.pix_key.default = cfg.get("pix_key", "")
        self.pix_message.default = cfg.get("pix_message", DEFAULTS["pix_message"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        section_cfg = full_config.setdefault(SECTION, {})
        section_cfg["pix_key"] = self.pix_key.value.strip()
        section_cfg["pix_message"] = self.pix_message.value.strip() or DEFAULTS["pix_message"]
        await _save(self._bot, guild.id, full_config)

        await _refresh_panel(self._panel_message, self._bot, guild, self._owner_id, self._module_slug)

        await interaction.response.send_message(
            embed=_info_embed("Configuracao Pix atualizada com sucesso.", title="Pix Manual"),
            ephemeral=True,
        )


class _BtnPixManual(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Pix Manual", style=discord.ButtonStyle.secondary, row=0)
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
        full_config = self._bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
        panel_message = interaction.message

        await interaction.response.send_modal(
            LojaPixModal(self._bot, self._owner_id, self._module_slug, panel_message, cfg)
        )


# ---------------------------------------------------------------------------
# Cargos Suporte (podem entregar e gerir tickets de compra)
# ---------------------------------------------------------------------------


class _SupportRoleSelect(discord.ui.RoleSelect):
    def __init__(self) -> None:
        super().__init__(
            placeholder="Selecione os cargos de suporte...", min_values=0, max_values=25, row=0
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _SupportRolesView = self.view
        view.selected_ids = [r.id for r in self.values]
        if not interaction.response.is_done():
            await interaction.response.defer()


class _BtnConfirmarSuporte(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _SupportRolesView = self.view
        await view.confirm(interaction)


class _SupportRolesView(discord.ui.View):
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
        self.selected_ids: list[int] = list(cfg.get("support_role_ids", []))
        self.add_item(_SupportRoleSelect())
        self.add_item(_BtnConfirmarSuporte())

    async def confirm(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self._owner_id:
            await interaction.response.send_message(
                embed=_info_embed("Apenas o dono desta sessao pode interagir."), ephemeral=True
            )
            return

        guild = interaction.guild
        full_config = self._bot.get_guild_config(guild.id)
        section_cfg = full_config.setdefault(SECTION, {})
        section_cfg["support_role_ids"] = self.selected_ids
        await _save(self._bot, guild.id, full_config)

        await _refresh_panel(self._panel_message, self._bot, guild, self._owner_id, self._module_slug)

        await interaction.response.edit_message(
            embed=_info_embed("Cargos de suporte atualizados com sucesso.", title="Cargos Suporte"),
            view=None,
        )


class _BtnCargosSuporte(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(label="Cargos Suporte", style=discord.ButtonStyle.secondary, row=1)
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

        view = _SupportRolesView(self._bot, self._owner_id, self._module_slug, panel_message, cfg)
        embed = _info_embed(
            "Selecione os cargos que podem **entregar** compras e **gerir** "
            "(finalizar/cancelar) os tickets de venda:",
            title="Cargos Suporte",
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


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


class _TicketCategorySelect(discord.ui.ChannelSelect):
    def __init__(self) -> None:
        super().__init__(
            placeholder="Categoria dos Tickets...",
            channel_types=[discord.ChannelType.category],
            min_values=0,
            max_values=1,
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _CanaisView = self.view
        view.ticket_category_id = self.values[0].id if self.values else None
        if not interaction.response.is_done():
            await interaction.response.defer()


class _BtnConfirmarCanais(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Confirmar", style=discord.ButtonStyle.success, row=3)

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
        self.ticket_category_id: int | None = cfg.get("ticket_category_id")
        self.add_item(_LogChannelSelect())
        self.add_item(_ShopChannelSelect())
        self.add_item(_TicketCategorySelect())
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
        section_cfg["ticket_category_id"] = self.ticket_category_id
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
            "Selecione o canal de logs, o canal onde o embed da loja sera "
            "publicado e a categoria onde os tickets de compra serao criados:",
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
        if self._chave == "vips_a_venda":
            section_cfg.setdefault("vip_emojis", {}).pop(role_id_str, None)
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
            "Isto ira remover todos os VIPs, cargos, Pix, cargos de suporte e canais configurados.",
            title="Resetar Loja",
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ===========================================================================
# Configurar Embed — Builder Components V2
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
    """Envia mensagem via followup usando payload raw (Components V2)."""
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


def _select_option_to_dict(opt: discord.SelectOption) -> dict:
    d: dict = {"label": opt.label, "value": opt.value}
    if opt.description:
        d["description"] = opt.description
    if opt.emoji:
        emoji = opt.emoji
        if isinstance(emoji, str):
            d["emoji"] = {"name": emoji}
        else:
            d["emoji"] = {"name": emoji.name, "id": emoji.id, "animated": emoji.animated}
    return d


def _build_vip_select_options(guild: discord.Guild, full_config: dict) -> list[discord.SelectOption]:
    cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
    vips = cfg.get("vips_a_venda", {})
    emojis = cfg.get("vip_emojis", {})
    linked_roles = _linked_vip_roles(full_config)

    options: list[discord.SelectOption] = []
    for role_id, cents in vips.items():
        role = guild.get_role(int(role_id))
        name = role.name if role else f"Cargo removido ({role_id})"
        dur = linked_roles.get(role_id, {}).get("label", "")
        desc = _fmt_money(cents) + (f" \u2022 {dur}" if dur else "")
        kwargs: dict = {"label": name[:100], "value": role_id, "description": desc[:100]}
        emoji = emojis.get(role_id)
        if emoji:
            kwargs["emoji"] = emoji
        options.append(discord.SelectOption(**kwargs))
    return options[:25]


def _shop_vip_select_row(guild: discord.Guild, full_config: dict) -> dict:
    """Action row com o dropdown de VIPs a venda (substitui os botoes antigos)."""
    options = _build_vip_select_options(guild, full_config)
    if options:
        opt_dicts = [_select_option_to_dict(o) for o in options]
    else:
        opt_dicts = [{"label": "Nenhum VIP a venda", "value": "_none"}]
    return {
        "type": 1,
        "components": [{
            "type": 3,
            "custom_id": "loja_vip_select",
            "placeholder": "Selecione um VIP para comprar...",
            "min_values": 1,
            "max_values": 1,
            "options": opt_dicts,
        }],
    }


def _shop_builder_payload(
    guild: discord.Guild, full_config: dict, shop_cfg: dict, builder_view: discord.ui.View
) -> dict:
    """Payload ephemeral usado enquanto o staff esta editando o embed."""
    preview_inner = _build_v2_components(shop_cfg)
    color = shop_cfg.get("color")
    vip_row = _shop_vip_select_row(guild, full_config)

    if preview_inner:
        container_components = preview_inner + [vip_row]
    else:
        container_components = [
            {"type": 10, "content": "## Preview do Embed da Loja"},
            {"type": 14, "divider": False, "spacing": 1},
            {"type": 10, "content": _EMPTY_PREVIEW_DESC},
            vip_row,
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


def _shop_payload_final(guild: discord.Guild, full_config: dict, shop_cfg: dict) -> dict:
    """Payload da mensagem real publicada no canal 'Embed Loja', com o dropdown de VIPs."""
    inner = _build_v2_components(shop_cfg)
    color = shop_cfg.get("color")
    components_list = inner if inner else [{"type": 10, "content": _EMPTY_PREVIEW_DESC}]
    components_list = components_list + [_shop_vip_select_row(guild, full_config)]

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
    full_config = builder.bot.get_guild_config(interaction.guild.id)
    payload = _shop_builder_payload(interaction.guild, full_config, builder.shop_cfg, builder)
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
    full_config = builder.bot.get_guild_config(interaction.guild.id)
    payload = _shop_builder_payload(interaction.guild, full_config, builder.shop_cfg, builder)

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
# SeparatorView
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
# Modais do builder V2 (secao, galeria, cor, emoji dos VIPs)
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

    def __init__(self, builder: "LojaBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.shop_cfg["blocks"][edit_index]
            self.image_url.default = b.get("image_url", "")
            self.text.default = b.get("text", "")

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


class LojaVipEmojiModal(discord.ui.Modal, title="Emoji do VIP"):
    emoji = discord.ui.TextInput(
        label="Emoji (unicode ou <:nome:id>)",
        style=discord.TextStyle.short,
        required=False,
        max_length=100,
        placeholder="Ex: \u2b50 ou deixe vazio para remover",
    )

    def __init__(self, builder: "LojaBuilderView", role_id: str):
        super().__init__()
        self.builder = builder
        self.role_id = role_id
        self.emoji.default = builder.shop_cfg.get("vip_emojis", {}).get(role_id, "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass
        emojis = self.builder.shop_cfg.setdefault("vip_emojis", {})
        val = self.emoji.value.strip()
        if val:
            emojis[self.role_id] = val
        else:
            emojis.pop(self.role_id, None)
        await _patch_loja_builder(interaction, self.builder)


class _VipEmojiRoleSelect(discord.ui.Select):
    def __init__(self, builder: "LojaBuilderView", guild: discord.Guild):
        self.builder = builder
        full_config = builder.bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
        vips = cfg.get("vips_a_venda", {})
        options = []
        for role_id in vips:
            role = guild.get_role(int(role_id))
            name = role.name if role else f"Cargo removido ({role_id})"
            options.append(discord.SelectOption(label=name[:100], value=role_id))
        if not options:
            options = [discord.SelectOption(label="Nenhum VIP configurado", value="_none")]
        super().__init__(placeholder="Selecione o VIP para definir o emoji...", options=options[:25], row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.values[0] == "_none":
            await interaction.response.send_message(
                "Nenhum VIP configurado ainda. Use **Vender VIP** no painel principal primeiro.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(LojaVipEmojiModal(self.builder, self.values[0]))


class LojaVipEmojiSelectView(discord.ui.View):
    def __init__(self, builder: "LojaBuilderView", guild: discord.Guild):
        super().__init__(timeout=120)
        self.add_item(_VipEmojiRoleSelect(builder, guild))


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
                description="Texto com imagem opcional",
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
                label="Emojis dos VIPs",
                value="vip_emojis",
                description="Define o emoji de cada VIP no dropdown da loja",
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

        elif btype == "vip_emojis":
            if not interaction.response.is_done():
                view = LojaVipEmojiSelectView(self.builder, interaction.guild)
                await interaction.response.send_message(
                    "Selecione o VIP para configurar o emoji exibido no dropdown da loja:",
                    view=view,
                    ephemeral=True,
                )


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

        payload = _shop_payload_final(guild, full_config, self.builder.shop_cfg)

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
            store_view = LojaStorefrontView(self.builder.bot, guild, full_config)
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
        shop_cfg.setdefault("vip_emojis", cfg.get("vip_emojis", {}))

        builder = LojaBuilderView(self._bot, self._owner_id, self._module_slug, shop_cfg)

        if not interaction.response.is_done():
            try:
                await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
            except (asyncio.TimeoutError, discord.HTTPException):
                pass

        await _open_loja_builder(interaction, builder)


# ===========================================================================
# Tickets de compra — abertos ao escolher um VIP no dropdown da loja
# ===========================================================================


def _log_embed_novo_pedido(
    guild: discord.Guild, bot, buyer: discord.abc.User, role: discord.Role, cents: int
) -> discord.Embed:
    """Embed de log enviado ao canal de Logs quando um ticket e aberto."""
    embed = discord.Embed(color=0xE67E22)
    embed.title = "Novo Pedido de Compra"
    embed.description = (
        f"{buyer.mention} esta finalizando a compra!\n\n"
        f"\u25b8 **VIP/Cargo:** {role.mention}\n\n"
        f"\u25b8 **Valor:** {_fmt_money(cents)}\n"
        f"\u25b8 **ID da Compra:** {role.name}"
    )
    embed.set_footer(
        text=f"Powered by {guild.name}",
        icon_url=bot.user.display_avatar.url if bot.user else discord.Embed.Empty,
    )
    return embed


def _log_embed_compra_aprovada(
    guild: discord.Guild, bot, buyer: discord.abc.User, role: discord.Role, cents: int, forma_pagto: str = "Pix"
) -> discord.Embed:
    """Embed de log enviado ao canal de Logs quando o ticket e finalizado/aprovado."""
    embed = discord.Embed(color=0x2ECC71)
    embed.title = "Compra Aprovada!"
    embed.description = (
        "**Informacoes do Membro:**\n"
        f"Membro: **{buyer}** ID: `{buyer.id}`\n\n"
        "**Informacoes da venda:**\n"
        f"Valor: **{_fmt_money(cents)}**\n"
        f"VIP/Cargo: {role.mention}\n"
        f"Forma pagto: **{forma_pagto}**"
    )
    embed.set_footer(
        text=f"Powered by {guild.name}",
        icon_url=bot.user.display_avatar.url if bot.user else discord.Embed.Empty,
    )
    return embed


async def _send_log(bot, guild: discord.Guild, full_config: dict, embed: discord.Embed) -> None:
    cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
    log_channel_id = cfg.get("log_channel_id")
    if not log_channel_id:
        return
    channel = guild.get_channel(log_channel_id)
    if channel is None:
        return
    try:
        await channel.send(embed=embed)
    except discord.HTTPException:
        pass


async def _auto_delete_ticket_channel(bot, guild_id: int, channel: discord.TextChannel, delay: int = 10) -> None:
    await asyncio.sleep(delay)
    try:
        await channel.delete(reason="Ticket finalizado - limpeza automatica")
    except discord.HTTPException:
        pass
    try:
        full_config = bot.get_guild_config(guild_id)
        section_cfg = full_config.setdefault(SECTION, {})
        tickets = section_cfg.setdefault("tickets", {})
        tickets.pop(str(channel.id), None)
        await _save(bot, guild_id, full_config)
    except Exception:
        pass


async def _abrir_ticket_compra(interaction: discord.Interaction, role_id_str: str) -> None:
    guild = interaction.guild
    bot = interaction.client
    full_config = bot.get_guild_config(guild.id)
    cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
    vips = cfg.get("vips_a_venda", {})
    cents = vips.get(role_id_str)
    role = guild.get_role(int(role_id_str))

    if cents is None or role is None:
        await interaction.response.send_message(
            embed=_info_embed("Este VIP nao esta mais a venda."), ephemeral=True
        )
        return

    if role in interaction.user.roles:
        await interaction.response.send_message(
            embed=_info_embed(f"Voce ja possui o VIP {role.mention}."), ephemeral=True
        )
        return

    if not interaction.response.is_done():
        try:
            await asyncio.wait_for(interaction.response.defer(ephemeral=True), timeout=2.5)
        except (asyncio.TimeoutError, discord.HTTPException):
            pass

    category = None
    cat_id = cfg.get("ticket_category_id")
    if cat_id:
        cat_channel = guild.get_channel(cat_id)
        if isinstance(cat_channel, discord.CategoryChannel):
            category = cat_channel

    section_cfg = full_config.setdefault(SECTION, {})
    seq = section_cfg.get("ticket_seq", 0) + 1
    section_cfg["ticket_seq"] = seq

    support_ids = cfg.get("support_role_ids", [])

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        interaction.user: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True
        ),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, manage_channels=True, manage_messages=True
        ),
    }
    for rid in support_ids:
        r = guild.get_role(rid)
        if r:
            overwrites[r] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            )

    channel_name = f"venda-{seq:04d}"
    try:
        channel = await guild.create_text_channel(
            channel_name,
            category=category,
            overwrites=overwrites,
            reason=f"Ticket de compra de {interaction.user} ({role.name})",
        )
    except discord.HTTPException:
        try:
            await interaction.followup.send(
                embed=_info_embed(
                    "Nao foi possivel criar o canal do ticket. Verifique as permissoes do bot."
                ),
                ephemeral=True,
            )
        except Exception:
            pass
        return

    dur_label = _linked_vip_roles(full_config).get(role_id_str, {}).get("label", "")
    vip_txt = role.mention + (f" - {dur_label}" if dur_label else "")

    embed = discord.Embed(color=0x8B5CF6)
    embed.description = (
        f"{interaction.user.mention}, por favor, ao finalizar o pagamento, envie o "
        "**comprovante** neste canal para que uma staff possa lhe entregar sua compra!"
    )
    embed.add_field(name="Valor:", value=_fmt_money(cents), inline=True)
    embed.add_field(name="VIP:", value=vip_txt, inline=True)
    embed.add_field(name="\u200b", value="\u23f3 Apos a compra, aguarde a staff...", inline=False)
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text=f"{guild.name} \u2022 Ticket #{seq:04d}")

    view = TicketView(bot, channel.id)
    mention_txt = " ".join(f"<@&{rid}>" for rid in support_ids) if support_ids else None

    try:
        ticket_msg = await channel.send(content=mention_txt, embed=embed, view=view)
    except discord.HTTPException:
        ticket_msg = None

    tickets = section_cfg.setdefault("tickets", {})
    tickets[str(channel.id)] = {
        "buyer_id": interaction.user.id,
        "role_id": role_id_str,
        "tipo": "vip",
        "cents": cents,
        "status": "pendente",
        "message_id": ticket_msg.id if ticket_msg else None,
        "seq": seq,
    }
    await _save(bot, guild.id, full_config)

    if ticket_msg:
        try:
            bot.add_view(view, message_id=ticket_msg.id)
        except Exception:
            pass

    await _send_log(bot, guild, full_config, _log_embed_novo_pedido(guild, bot, interaction.user, role, cents))

    try:
        await interaction.followup.send(
            embed=_info_embed(f"Ticket criado: {channel.mention}", title="Loja"), ephemeral=True
        )
    except Exception:
        pass


def _is_support(guild: discord.Guild, member: discord.Member, cfg: dict) -> bool:
    if member.guild_permissions.administrator:
        return True
    support_ids = set(cfg.get("support_role_ids", []))
    return any(r.id in support_ids for r in getattr(member, "roles", []))


class _TicketChavePixButton(discord.ui.Button):
    def __init__(self, channel_id: int) -> None:
        super().__init__(
            label="Chave Pix", style=discord.ButtonStyle.primary, custom_id=f"loja_ticket_pix_{channel_id}"
        )
        self.channel_id = channel_id

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        bot = interaction.client
        full_config = bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}
        pix_key = cfg.get("pix_key") or "Nenhuma chave Pix configurada."
        pix_message = cfg.get("pix_message") or ""

        text = f"**Chave Pix:**\n`{pix_key}`"
        if pix_message:
            text += f"\n\n{pix_message}"

        await interaction.response.send_message(
            embed=_info_embed(text, title="Pagamento via Pix"), ephemeral=True
        )


class _TicketEntregarButton(discord.ui.Button):
    def __init__(self, channel_id: int) -> None:
        super().__init__(
            label="Entregar", style=discord.ButtonStyle.success, custom_id=f"loja_ticket_entregar_{channel_id}"
        )
        self.channel_id = channel_id

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        bot = interaction.client
        full_config = bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

        if not _is_support(guild, interaction.user, cfg):
            await interaction.response.send_message(
                embed=_info_embed("Apenas a staff de suporte pode entregar compras."), ephemeral=True
            )
            return

        ticket = cfg.get("tickets", {}).get(str(self.channel_id))
        if not ticket:
            await interaction.response.send_message(
                embed=_info_embed("Dados deste ticket nao foram encontrados."), ephemeral=True
            )
            return

        role = guild.get_role(int(ticket["role_id"]))
        buyer = guild.get_member(ticket["buyer_id"])
        if role is None or buyer is None:
            await interaction.response.send_message(
                embed=_info_embed("Cargo ou membro nao encontrado no servidor."), ephemeral=True
            )
            return

        if role not in buyer.roles:
            try:
                await buyer.add_roles(role, reason=f"Entrega de compra por {interaction.user}")
            except discord.HTTPException:
                await interaction.response.send_message(
                    embed=_info_embed(
                        "Nao foi possivel entregar o cargo (verifique permissoes/hierarquia do bot)."
                    ),
                    ephemeral=True,
                )
                return

        section_cfg = full_config.setdefault(SECTION, {})
        tickets = section_cfg.setdefault("tickets", {})
        if str(self.channel_id) in tickets:
            tickets[str(self.channel_id)]["status"] = "entregue"
        await _save(bot, guild.id, full_config)

        await interaction.response.send_message(
            embed=_info_embed(
                f"{role.mention} entregue a {buyer.mention} por {interaction.user.mention}.",
                title="Entrega",
            )
        )


class _TicketFinalizarButton(discord.ui.Button):
    def __init__(self, channel_id: int) -> None:
        super().__init__(
            label="Finalizar",
            style=discord.ButtonStyle.success,
            custom_id=f"loja_ticket_finalizar_{channel_id}",
        )
        self.channel_id = channel_id

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        bot = interaction.client
        full_config = bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

        if not _is_support(guild, interaction.user, cfg):
            await interaction.response.send_message(
                embed=_info_embed(
                    "Apenas a staff de suporte pode finalizar o atendimento."
                ),
                ephemeral=True,
            )
            return

        section_cfg = full_config.setdefault(SECTION, {})
        tickets = section_cfg.setdefault("tickets", {})
        ticket = tickets.get(str(self.channel_id))

        if ticket:
            ticket["status"] = "finalizado"
            await _save(bot, guild.id, full_config)

        channel = interaction.channel
        buyer_id = ticket.get("buyer_id") if ticket else None

        if buyer_id:
            buyer_member = guild.get_member(buyer_id)
            if buyer_member:
                try:
                    await channel.set_permissions(
                        buyer_member,
                        send_messages=False,
                        view_channel=True,
                    )
                except discord.HTTPException:
                    pass

        await interaction.response.send_message(
            embed=_info_embed(
                f"Atendimento finalizado por {interaction.user.mention}. "
                "Este canal será apagado automaticamente em 10 segundos.",
                title="Ticket Finalizado",
            )
        )

        await asyncio.sleep(10)

        try:
            await channel.delete(
                reason=f"Ticket finalizado por {interaction.user}"
            )
        except discord.HTTPException:
            pass
            
class _TicketCancelarButton(discord.ui.Button):
    def __init__(self, channel_id: int) -> None:
        super().__init__(
            label="Cancelar", style=discord.ButtonStyle.danger, custom_id=f"loja_ticket_cancelar_{channel_id}"
        )
        self.channel_id = channel_id

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        bot = interaction.client
        full_config = bot.get_guild_config(guild.id)
        cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

        if not _is_support(guild, interaction.user, cfg):
            await interaction.response.send_message(
                embed=_info_embed("Apenas a staff de suporte pode cancelar o pedido."), ephemeral=True
            )
            return

        section_cfg = full_config.setdefault(SECTION, {})
        tickets = section_cfg.setdefault("tickets", {})
        if str(self.channel_id) in tickets:
            tickets[str(self.channel_id)]["status"] = "cancelado"
        await _save(bot, guild.id, full_config)

        await interaction.response.send_message(
            embed=_info_embed(f"Pedido cancelado por {interaction.user.mention}.", title="Ticket Cancelado")
        )


class TicketView(discord.ui.View):
    """View persistente anexada a mensagem do ticket de compra (Chave Pix / Entregar / Finalizar / Cancelar)."""

    def __init__(self, bot, channel_id: int) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.channel_id = channel_id
        self.add_item(_TicketChavePixButton(channel_id))
        self.add_item(_TicketEntregarButton(channel_id))
        self.add_item(_TicketFinalizarButton(channel_id))
        self.add_item(_TicketCancelarButton(channel_id))


# ===========================================================================
# Storefront — view persistente anexada a mensagem publicada no canal
# 'Embed Loja', agora apenas com o dropdown de VIPs
# ===========================================================================


class _LojaVipSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]) -> None:
        if not options:
            options = [discord.SelectOption(label="Nenhum VIP a venda", value="_none")]
        super().__init__(
            placeholder="Selecione um VIP para comprar...",
            options=options[:25],
            custom_id="loja_vip_select",
            min_values=1,
            max_values=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.values[0] == "_none":
            await interaction.response.send_message(
                embed=_info_embed("Nenhum VIP a venda no momento."), ephemeral=True
            )
            return
        await _abrir_ticket_compra(interaction, self.values[0])


class LojaStorefrontView(discord.ui.View):
    """View persistente anexada a mensagem da loja publicada no canal 'Embed Loja'."""

    def __init__(self, bot, guild: discord.Guild | None = None, full_config: dict | None = None) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        options: list[discord.SelectOption] = []
        if guild is not None:
            fc = full_config if full_config is not None else bot.get_guild_config(guild.id)
            options = _build_vip_select_options(guild, fc)
        self.add_item(_LojaVipSelect(options))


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
        self.add_item(_BtnPixManual(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnDefinirCanais(self.bot, self.owner_id, module_slug))

        self.add_item(_BtnCargosSuporte(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnVerCargosVips(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnConfigurarEmbed(self.bot, self.owner_id, module_slug))
        self.add_item(_BtnResetar(self.bot, self.owner_id, module_slug))

        for item in to_keep:
            if type(item).__name__ == "HomeButton":
                self.add_item(item)


# ---------------------------------------------------------------------------
# Cog — reconecta as views persistentes (loja e tickets) apos reinicializacoes
# ---------------------------------------------------------------------------


class LojaVipCog(commands.Cog, name="VenderVipLojaVipCog"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        for guild in self.bot.guilds:
            full_config = self.bot.get_guild_config(guild.id)
            cfg = {**DEFAULTS, **full_config.get(SECTION, {})}

            shop_embed_cfg = cfg.get("shop_embed", {})
            message_id = shop_embed_cfg.get("message_id")
            if message_id:
                view = LojaStorefrontView(self.bot, guild, full_config)
                try:
                    self.bot.add_view(view, message_id=message_id)
                except Exception:
                    pass

            for channel_id_str, ticket in cfg.get("tickets", {}).items():
                if ticket.get("status") in ("finalizado", "cancelado"):
                    continue
                try:
                    channel_id = int(channel_id_str)
                except ValueError:
                    continue
                view = TicketView(self.bot, channel_id)
                msg_id = ticket.get("message_id")
                try:
                    if msg_id:
                        self.bot.add_view(view, message_id=msg_id)
                    else:
                        self.bot.add_view(view)
                except Exception:
                    pass


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LojaVipCog(bot))
