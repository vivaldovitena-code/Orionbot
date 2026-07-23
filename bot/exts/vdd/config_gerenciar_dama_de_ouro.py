from __future__ import annotations

import copy
from datetime import datetime

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView

# ===========================================================================
# Metadados do modulo
# ===========================================================================

MENU_INFO = {"name": "Gerenciar Damas de Ouro", "description": "Ver e remover as Damas de Ouro de um usuario"}

# Este modulo nao guarda config propria: ele le/escreve diretamente na secao
# do modulo dama_de_ouro.py, que e quem possui os dados de "damas".
SECTION = "gerenciar_dama_de_ouro"
TITLE = "Painel de Configuracoes"
DESCRIPTION = "Aqui voce pode gerenciar as Damas.\nSelecione um usuario para ver as damas dele e remover caso queira."

DEFAULTS: dict = {}

PD_SECTION = "dama_de_ouro"
PD_DEFAULTS = {"cargos_dama": [], "damas": {}, "usos": {}}

_COR_PAINEL = 0x8B5CF6


# ===========================================================================
# Helpers
# ===========================================================================

def _pd_cfg(bot, guild_id: int) -> dict:
    full = bot.get_guild_config(guild_id)
    section = full.get(PD_SECTION, {})
    merged = copy.deepcopy(PD_DEFAULTS)
    merged.update(section)
    full[PD_SECTION] = merged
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


def _damas_de(pd_cfg: dict, author_id: int) -> list[str]:
    """Retorna os target_id (str) das damas adicionadas por author_id."""
    return [
        target_id
        for target_id, dados in pd_cfg.get("damas", {}).items()
        if dados.get("added_by") == author_id
    ]


def _e_dama_de(pd_cfg: dict, user_id: int) -> int | None:
    """Se user_id e uma dama de alguem, retorna o author_id de quem o adicionou."""
    dados = pd_cfg.get("damas", {}).get(str(user_id))
    return dados.get("added_by") if dados else None


# ===========================================================================
# build_panel — dois estados: sem usuario selecionado / com usuario selecionado
# ===========================================================================

async def build_panel(
    guild: discord.Guild,
    bot,
    config: dict,
    *,
    selected: discord.Member | None = None,
) -> discord.Embed:
    embed = discord.Embed(color=_COR_PAINEL)

    if selected is None:
        embed.set_author(
            name=f"Painel de Configuracoes - {guild.name}",
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
        embed.description = DESCRIPTION
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
    else:
        pd_cfg = _pd_cfg(bot, guild.id)
        embed.set_author(
            name=f"Gerenciar Damas de Ouro - {guild.name}",
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
        embed.add_field(name="Usuario selecionado", value=selected.mention, inline=False)

        damas_ids = _damas_de(pd_cfg, selected.id)
        damas_txt = "\n".join(f"<@{tid}>" for tid in damas_ids) if damas_ids else "Nenhuma."
        embed.add_field(name="Damas de Ouro dele", value=damas_txt, inline=False)

        dono_id = _e_dama_de(pd_cfg, selected.id)
        e_dama_txt = f"<@{dono_id}>" if dono_id else "Ninguem"
        embed.add_field(name="E dama de", value=e_dama_txt, inline=False)

        embed.set_thumbnail(url=selected.display_avatar.url)

    embed.set_footer(
        text=f"{guild.name} \u00a9 \u2022 Hoje as {datetime.now().strftime('%H:%M')}",
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed


# ===========================================================================
# ConfigView principal
# ===========================================================================

class ConfigView(SectionConfigView):
    def __init__(self, bot, owner_id: int, module_slug: str, *, selected: discord.Member | None = None) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=SECTION,
            title=TITLE,
            description=DESCRIPTION,
            defaults=DEFAULTS,
        )
        self.selected = selected
        self._setup_items()

    def _setup_items(self) -> None:
        to_keep = []
        for item in self.children:
            cls_name = type(item).__name__
            if cls_name in ("BackToModuleButton", "HomeButton"):
                to_keep.append(item)

        self.clear_items()

        for item in to_keep:
            if type(item).__name__ == "BackToModuleButton":
                self.add_item(item)

        if self.selected is None:
            self.add_item(_SelecionarUsuarioSelect(self.bot, self.owner_id, self.module_slug, row=1))
        else:
            pd_cfg = _pd_cfg(self.bot, self.selected.guild.id)
            damas_ids = _damas_de(pd_cfg, self.selected.id)
            if damas_ids:
                self.add_item(
                    _RemoverDamasSelect(
                        self.bot, self.owner_id, self.module_slug, self.selected, damas_ids, row=1
                    )
                )

        for item in to_keep:
            if type(item).__name__ == "HomeButton":
                self.add_item(item)


# ===========================================================================
# Select: Selecione um usuario
# ===========================================================================

class _SelecionarUsuarioSelect(discord.ui.UserSelect):
    def __init__(self, bot, owner_id: int, module_slug: str, row: int):
        super().__init__(placeholder="Selecione um usuario", min_values=1, max_values=1, row=row)
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        guild = interaction.guild
        selecionado = self.values[0]
        if not isinstance(selecionado, discord.Member):
            selecionado = guild.get_member(selecionado.id)
        if selecionado is None:
            await interaction.response.send_message(embed=_info_embed("Usuario nao encontrado no servidor."), ephemeral=True)
            return

        full_config = self._bot.get_guild_config(guild.id)
        embed = await build_panel(guild, self._bot, full_config, selected=selecionado)
        view = ConfigView(self._bot, self._owner_id, self._module_slug, selected=selecionado)
        await interaction.response.edit_message(embed=embed, view=view)


# ===========================================================================
# Select: Selecione as damas para remover
# ===========================================================================

class _RemoverDamasSelect(discord.ui.Select):
    def __init__(self, bot, owner_id: int, module_slug: str, selected: discord.Member, damas_ids: list[str], row: int):
        self._bot = bot
        self._owner_id = owner_id
        self._module_slug = module_slug
        self._selected = selected

        guild = selected.guild
        options = []
        for target_id in damas_ids[:25]:
            member = guild.get_member(int(target_id))
            label = member.display_name if member else f"Usuario removido"
            options.append(discord.SelectOption(label=label[:100], value=target_id, description=f"ID: {target_id}"))

        super().__init__(
            placeholder="Selecione a dama para remover",
            options=options,
            min_values=1,
            max_values=1,
            row=row,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._owner_id):
            await interaction.response.send_message(embed=_info_embed("Sem permissao."), ephemeral=True)
            return

        await interaction.response.defer()
        guild = interaction.guild
        pd_cfg = _pd_cfg(self._bot, guild.id)
        cargos_dama = pd_cfg.get("cargos_dama", [])

        removidos = 0
        for target_id in self.values:
            dados = pd_cfg.get("damas", {}).get(target_id)
            if dados is None:
                continue

            membro = guild.get_member(int(target_id))
            if membro:
                for role_id in cargos_dama:
                    role = guild.get_role(role_id)
                    if role and role in membro.roles:
                        try:
                            await membro.remove_roles(role, reason=f"Removido via painel por {interaction.user}")
                        except discord.HTTPException:
                            pass

            pd_cfg.get("damas", {}).pop(target_id, None)
            removidos += 1

        await _save(self._bot, guild.id)

        full_config = self._bot.get_guild_config(guild.id)
        embed = await build_panel(guild, self._bot, full_config, selected=self._selected)
        view = ConfigView(self._bot, self._owner_id, self._module_slug, selected=self._selected)
        await interaction.edit_original_response(embed=embed, view=view)


async def setup(bot: commands.Bot) -> None:
    # Modulo puramente administrativo — nao possui logica de background,
    # apenas le/edita os dados guardados pelo modulo dama_de_ouro.py.
    pass
