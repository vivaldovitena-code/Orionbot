from __future__ import annotations

import copy
from datetime import datetime

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView

# ===========================================================================
# Metadados do modulo
# ===========================================================================

MENU_INFO = {"name": "Permissao Dama de Ouro", "description": "Cargos com permissao para usar !pdo e seus limites"}

SECTION = "permissao_dama_de_ouro"
TITLE = "Painel de Configuracoes"
DESCRIPTION = (
    "Aqui voce pode configurar os cargos que possuem permissao para o sistema.\n"
    "Selecione abaixo para configurar."
)

DEFAULTS: dict = {
    "cargos_permissao": {},   # role_id (str) -> limite (int)
}

_COR_PAINEL = 0x8B5CF6


# ===========================================================================
# Helpers
# ===========================================================================

def _cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    section = full.setdefault(SECTION, {})
    merged = copy.deepcopy(DEFAULTS)
    merged.update(section)
    full[SECTION] = merged
    return merged


async def _save(bot, guild_id: int) -> None:
    full_config = bot.get_guild_config(guild_id)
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


def _info_embed(text: str, *, title: str | None = None, color: int = _COR_PAINEL) -> discord.Embed:
    embed = discord.Embed(description=text, color=color)
    if title:
        embed.title = title
    return embed


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


def _find_guild_id(bot, owner_id: int) -> int | None:
    """Encontra o servidor do painel a partir do dono (owner_id), sem depender
    de nenhum atributo customizado no bot."""
    for guild in bot.guilds:
        if guild.get_member(owner_id) is not None:
            return guild.id
    return None


def _fmt_cargos_permissao(guild: discord.Guild, cargos: dict) -> str:
    if not cargos:
        return "Nenhum cargo configurado."
    linhas = []
    for role_id, limite in cargos.items():
        role = guild.get_role(int(role_id))
        role_txt = role.mention if role else f"Cargo removido ({role_id})"
        linhas.append(f"{role_txt} **Limite:** {limite}")
    return "\n".join(linhas)


# ===========================================================================
# build_panel — embed principal (igual ao print anexado)
# ===========================================================================

async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    cfg = _cfg(bot, guild.id)
    cargos_permissao = cfg.get("cargos_permissao", {})

    embed = discord.Embed(color=_COR_PAINEL)
    embed.set_author(
        name=f"Painel de Configuracoes - {guild.name}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.description = DESCRIPTION
    embed.add_field(name="Cargos com Permissao", value=_fmt_cargos_permissao(guild, cargos_permissao), inline=False)

    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    embed.set_footer(
        text=f"{guild.name} \u00a9 \u2022 Hoje as {datetime.now().strftime('%H:%M')}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ===========================================================================
# ConfigView principal
# ===========================================================================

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
        to_keep = []
        for item in self.children:
            cls_name = type(item).__name__
            if cls_name in ("BackToModuleButton", "HomeButton"):
                to_keep.append(item)

        self.clear_items()

        guild_id = _find_guild_id(self.bot, self.owner_id)
        cfg = dict(DEFAULTS)
        if guild_id:
            cfg = _cfg(self.bot, guild_id)

        for item in to_keep:
            if type(item).__name__ == "BackToModuleButton":
                self.add_item(item)

        self.add_item(_BtnAdicionarCargo(self.bot, self.owner_id, self.module_slug))
        self.add_item(_BtnGerenciarLimite(self.bot, self.owner_id, self.module_slug, cfg))
        self.add_item(_BtnRemoverCargo(self.bot, self.owner_id, self.module_slug, cfg))

        for item in to_keep:
            if type(item).__name__ == "HomeButton":
                self.add_item(item)


async def _refresh_panel_message(interaction: discord.Interaction, bot, owner_id: int, module_slug: str) -> None:
    try:
        guild = interaction.guild
        full_config = bot.get_guild_config(guild.id)
        embed = await build_panel(guild, bot, full_config)
        view = ConfigView(bot, owner_id, module_slug)
        original = interaction.message
        if original is not None and original.author.id == bot.user.id:
            await original.edit(embed=embed, view=view)
    except Exception:
        pass


# ===========================================================================
# Botao: Adicionar Cargo (seleciona o cargo + define o limite inicial)
# ===========================================================================

class _AdicionarCargoSelect(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(placeholder="Selecione o cargo...", min_values=1, max_values=1, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _AdicionarCargoView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        role = self.values[0]
        await interaction.response.send_modal(_LimiteModal(view.bot, view.owner_id, view.module_slug, role, modo="adicionar"))


class _AdicionarCargoView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_AdicionarCargoSelect())


class _BtnAdicionarCargo(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str):
        super().__init__(label="Adicionar Cargo", style=discord.ButtonStyle.secondary, row=0)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        view = _AdicionarCargoView(self._bot, self._owner_id, self._module_slug)
        await interaction.response.send_message(
            embed=_info_embed("Selecione o cargo que tera permissao para usar `!pdo`:", title="Adicionar Cargo"),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Modal — define/atualiza o limite de um cargo
# ===========================================================================

class _LimiteModal(discord.ui.Modal, title="Definir Limite"):
    limite = discord.ui.TextInput(
        label="Limite de usos do comando !pdo",
        placeholder="Ex: 2",
        max_length=5,
        required=True,
    )

    def __init__(self, bot, owner_id: int, module_slug: str, role: discord.Role, *, modo: str):
        super().__init__()
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._role = role
        self._modo = modo
        self.title = f"Definir Limite - {role.name}"[:45]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.limite.value.strip()
        if not raw.isdigit():
            await interaction.response.send_message(
                embed=_info_embed("Valor invalido. Informe apenas um numero inteiro."), ephemeral=True
            )
            return

        limite = int(raw)
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        cfg.setdefault("cargos_permissao", {})[str(self._role.id)] = limite
        await _save(self._bot, guild.id)

        acao_txt = "adicionado com" if self._modo == "adicionar" else "atualizado para"
        await interaction.response.send_message(
            embed=_info_embed(f"Cargo {self._role.mention} {acao_txt} limite **{limite}**.", title="Definir Limite"),
            ephemeral=True,
        )
        await _refresh_panel_message(interaction, self._bot, self._owner_id, self._module_slug)


# ===========================================================================
# Botao: Gerenciar Limite
# ===========================================================================

class _GerenciarLimiteSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild, cargos: dict):
        options = []
        for role_id, limite in cargos.items():
            role = guild.get_role(int(role_id))
            label = f"{role.name} (atual: {limite})" if role else f"Cargo removido ({role_id})"
            options.append(discord.SelectOption(label=label[:100], value=str(role_id)))
        super().__init__(placeholder="Escolha o cargo para alterar o limite...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _GerenciarLimiteView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        role = interaction.guild.get_role(int(self.values[0]))
        if role is None:
            await interaction.response.send_message(embed=_info_embed("Cargo nao encontrado."), ephemeral=True)
            return
        await interaction.response.send_modal(
            _LimiteModal(view.bot, view.owner_id, view.module_slug, role, modo="gerenciar")
        )


class _GerenciarLimiteView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, guild: discord.Guild, cargos: dict):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_GerenciarLimiteSelect(guild, cargos))


class _BtnGerenciarLimite(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict):
        super().__init__(
            label="Gerenciar Limite",
            style=discord.ButtonStyle.secondary,
            row=0,
            disabled=not cfg.get("cargos_permissao"),
        )
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        cargos = cfg.get("cargos_permissao", {})
        if not cargos:
            await interaction.response.send_message(embed=_info_embed("Nenhum cargo configurado ainda."), ephemeral=True)
            return
        view = _GerenciarLimiteView(self._bot, self._owner_id, self._module_slug, guild, cargos)
        await interaction.response.send_message(
            embed=_info_embed("Selecione o cargo que deseja alterar o limite:", title="Gerenciar Limite"),
            view=view,
            ephemeral=True,
        )


# ===========================================================================
# Botao: Remover Cargo
# ===========================================================================

class _RemoverCargoSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild, cargos: dict):
        options = []
        for role_id in cargos.keys():
            role = guild.get_role(int(role_id))
            label = role.name if role else f"Cargo removido ({role_id})"
            options.append(discord.SelectOption(label=label[:100], value=str(role_id)))
        super().__init__(placeholder="Remover cargo com permissao...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: _RemoverCargoView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        cfg = _cfg(view.bot, guild.id)
        cfg.get("cargos_permissao", {}).pop(self.values[0], None)
        await _save(view.bot, guild.id)

        await interaction.response.edit_message(
            embed=_info_embed("Cargo removido da lista de permissoes.", title="Remover Cargo"), view=None
        )
        await _refresh_panel_message(interaction, view.bot, view.owner_id, view.module_slug)


class _RemoverCargoView(discord.ui.View):
    def __init__(self, bot, owner_id: int, module_slug: str, guild: discord.Guild, cargos: dict):
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.add_item(_RemoverCargoSelect(guild, cargos))


class _BtnRemoverCargo(discord.ui.Button):
    def __init__(self, bot, owner_id: int, module_slug: str, cfg: dict):
        super().__init__(
            label="Remover Cargo",
            style=discord.ButtonStyle.danger,
            row=0,
            disabled=not cfg.get("cargos_permissao"),
        )
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return
        guild = interaction.guild
        cfg = _cfg(self._bot, guild.id)
        cargos = cfg.get("cargos_permissao", {})
        if not cargos:
            await interaction.response.send_message(embed=_info_embed("Nenhum cargo configurado ainda."), ephemeral=True)
            return
        view = _RemoverCargoView(self._bot, self._owner_id, self._module_slug, guild, cargos)
        await interaction.response.send_message(
            embed=_info_embed("Selecione o cargo que deseja remover da lista de permissoes:", title="Remover Cargo"),
            view=view,
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    # Modulo puramente de configuracao — a logica de uso (!pdo / !listapdo) fica
    # no cog do modulo dama_de_ouro.py, que le esta secao diretamente.
    pass
