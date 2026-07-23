from __future__ import annotations

import copy
import json
import os
import time
from typing import Optional

import discord
from discord import ui
from discord.ext import commands

# ---------------------------------------------------------------------------
# Constantes / Metadados do modulo
# ---------------------------------------------------------------------------

MENU_INFO = {"name": "Registro", "description": "Sistema de registro de membros"}
SECTION = "registro"
TITLE = "Registro"
DESCRIPTION = "Configure o sistema de registro de membros no servidor."
DEFAULTS = {
    "enabled": False,
    "log_channel_id": None,
    "registrador_role_id": None,
    "lider_role_id": None,
    "paginas": {
        "1": [],
        "2": [],
        "3": [],
        "4": [],
        "5": [],
        "nao_registrado": [],
        "registrado": [],
    },
}

DATA_DIR = "data"
REGISTRO_FILE_TEMPLATE = os.path.join(DATA_DIR, "registros_{guild_id}.json")


# ---------------------------------------------------------------------------
# Persistencia dos registros (arquivo separado da config do servidor)
# ---------------------------------------------------------------------------

def _get_path(guild_id: int) -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    return REGISTRO_FILE_TEMPLATE.format(guild_id=guild_id)


def _load(guild_id: int) -> dict:
    path = _get_path(guild_id)
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _save(guild_id: int, data: dict) -> None:
    path = _get_path(guild_id)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _add_registro(
    guild_id: int,
    registrador_id: int,
    membro_id: int,
    cargos_adicionados: list[int],
    cargos_removidos: list[int],
) -> None:
    data = _load(guild_id)
    key = str(registrador_id)
    if key not in data:
        data[key] = {"registros": [], "total": 0}
    data[key]["registros"].append(
        {
            "membro_id": membro_id,
            "cargos_adicionados": cargos_adicionados,
            "cargos_removidos": cargos_removidos,
            "timestamp": int(time.time()),
        }
    )
    data[key]["total"] += 1
    _save(guild_id, data)


def _simple_embed(text: str, *, color: int = 0xFFFFFF) -> discord.Embed:
    """Embed minimo usado para qualquer mensagem curta enviada pelo bot
    (avisos, confirmacoes, erros), garantindo que nenhuma mensagem do
    modulo seja enviada como texto puro."""
    return discord.Embed(description=text, color=color)


# ---------------------------------------------------------------------------
# build_panel
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    sec = config.get(SECTION, {})
    for k, v in DEFAULTS.items():
        sec.setdefault(k, v)

    status = "Ativado" if sec.get("enabled") else "Desativado"

    log_ch = guild.get_channel(sec.get("log_channel_id") or 0)
    log_str = log_ch.mention if log_ch else "Nao configurado"

    reg_role = guild.get_role(sec.get("registrador_role_id") or 0)
    reg_str = reg_role.mention if reg_role else "Nao configurado"

    lider_role = guild.get_role(sec.get("lider_role_id") or 0)
    lider_str = lider_role.mention if lider_role else "Nao configurado"

    prefixes = ["re", "registrar"]
    cmd_str = "  ".join(f"`!{p}`" for p in prefixes)

    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(name=f"Central de Configuracoes - {guild.name}")
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    embed.add_field(
        name="Informacoes",
        value=(
            f"**Status:** {status}\n"
            f"**Canal de Logs:** {log_str}\n"
            f"**Cargo de Registradores:** {reg_str}\n"
            f"**Cargo Lider Registro:** {lider_str}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Modo de Usar",
        value=f"**Comando do Registrador:** {cmd_str}",
        inline=False,
    )
    embed.set_footer(text=f"{guild.name} - Hoje")
    return embed


# ---------------------------------------------------------------------------
# Painel de Configuracao de Paginas (embed visual das paginas)
# ---------------------------------------------------------------------------

async def build_pages_panel(guild: discord.Guild, bot, config: dict) -> discord.Embed:
    sec = config.get(SECTION, {})
    paginas = sec.get("paginas", DEFAULTS["paginas"])

    embed = discord.Embed(color=0xFFFFFF)
    embed.set_author(name=f"Central de Configuracoes - {guild.name}")
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    page_labels = {
        "1": "Pagina 1",
        "2": "Pagina 2",
        "3": "Pagina 3",
        "4": "Pagina 4",
        "5": "Pagina 5",
        "nao_registrado": "Pagina Nao Registrado",
        "registrado": "Pagina Registrado",
    }

    for key, label in page_labels.items():
        roles = paginas.get(key, [])
        lines = []
        for rid in roles:
            role = guild.get_role(rid)
            lines.append(role.mention if role else f"ID {rid}")
        # Preenche os slots vazios com "Nenhum" ate completar 4 linhas, para
        # manter a altura visual do campo consistente mesmo sem cargos.
        while len(lines) < 4:
            lines.append("Nenhum")
        value = "\n".join(lines)
        embed.add_field(name=label, value=value, inline=True)

    embed.set_footer(text=f"{guild.name} - Hoje")
    return embed


# ---------------------------------------------------------------------------
# Modals (painel de configuracao)
# ---------------------------------------------------------------------------

class LogChannelModal(ui.Modal, title="Definir Canal de Logs"):
    channel_id = ui.TextInput(
        label="ID do Canal de Logs",
        placeholder="Cole o ID do canal aqui",
        required=True,
        max_length=30,
    )

    def __init__(self, bot, owner_id: int):
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_simple_embed("Apenas o dono do painel pode interagir."), ephemeral=True)
            return
        try:
            ch_id = int(self.channel_id.value.strip())
        except ValueError:
            await interaction.response.send_message(embed=_simple_embed("ID invalido."), ephemeral=True)
            return
        self.bot.update_config_section(interaction.guild_id, SECTION, {"log_channel_id": ch_id})
        await interaction.response.send_message(embed=_simple_embed("Canal de logs definido."), ephemeral=True)


class AddRoleModal(ui.Modal, title="Adicionar Cargo - Registrador"):
    role_id = ui.TextInput(
        label="ID do Cargo de Registrador",
        placeholder="Cole o ID do cargo aqui",
        required=True,
        max_length=30,
    )

    def __init__(self, bot, owner_id: int):
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_simple_embed("Apenas o dono do painel pode interagir."), ephemeral=True)
            return
        try:
            r_id = int(self.role_id.value.strip())
        except ValueError:
            await interaction.response.send_message(embed=_simple_embed("ID invalido."), ephemeral=True)
            return
        self.bot.update_config_section(interaction.guild_id, SECTION, {"registrador_role_id": r_id})
        await interaction.response.send_message(embed=_simple_embed("Cargo de registrador definido."), ephemeral=True)


class RemoveRoleModal(ui.Modal, title="Remover Cargo - Registrador"):
    confirm = ui.TextInput(
        label="Digite CONFIRMAR para remover o cargo",
        placeholder="CONFIRMAR",
        required=True,
        max_length=20,
    )

    def __init__(self, bot, owner_id: int):
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_simple_embed("Apenas o dono do painel pode interagir."), ephemeral=True)
            return
        if self.confirm.value.strip().upper() != "CONFIRMAR":
            await interaction.response.send_message(embed=_simple_embed("Operacao cancelada."), ephemeral=True)
            return
        self.bot.update_config_section(interaction.guild_id, SECTION, {"registrador_role_id": None})
        await interaction.response.send_message(embed=_simple_embed("Cargo de registrador removido."), ephemeral=True)


class LiderRoleModal(ui.Modal, title="Definir Cargo Lider"):
    role_id = ui.TextInput(
        label="ID do Cargo Lider de Registro",
        placeholder="Cole o ID do cargo aqui",
        required=True,
        max_length=30,
    )

    def __init__(self, bot, owner_id: int):
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_simple_embed("Apenas o dono do painel pode interagir."), ephemeral=True)
            return
        try:
            r_id = int(self.role_id.value.strip())
        except ValueError:
            await interaction.response.send_message(embed=_simple_embed("ID invalido."), ephemeral=True)
            return
        self.bot.update_config_section(interaction.guild_id, SECTION, {"lider_role_id": r_id})
        await interaction.response.send_message(embed=_simple_embed("Cargo lider definido."), ephemeral=True)


PAGE_LABELS = {
    "1": "Pagina 1",
    "2": "Pagina 2",
    "3": "Pagina 3",
    "4": "Pagina 4",
    "5": "Pagina 5",
    "nao_registrado": "Pagina Nao Registrado",
    "registrado": "Pagina Registrado",
}


class PageRolesModal(ui.Modal):
    """Modal com 4 campos individuais (Cargo 1-4) para uma pagina especifica
    (a pagina ja vem fixada pelo botao que abriu o modal)."""

    cargo_1 = ui.TextInput(
        label="Cargo 1",
        placeholder="Id do cargo",
        required=False,
        max_length=30,
    )
    cargo_2 = ui.TextInput(
        label="Cargo 2",
        placeholder="Id do cargo",
        required=False,
        max_length=30,
    )
    cargo_3 = ui.TextInput(
        label="Cargo 3",
        placeholder="Id do cargo",
        required=False,
        max_length=30,
    )
    cargo_4 = ui.TextInput(
        label="Cargo 4",
        placeholder="Id do cargo",
        required=False,
        max_length=30,
    )

    def __init__(self, bot, owner_id: int, page: str, on_saved=None, current_ids: list[int] | None = None):
        super().__init__(title=PAGE_LABELS.get(page, page))
        self.bot = bot
        self.owner_id = owner_id
        self.page = page
        self.on_saved = on_saved  # callback async opcional: (interaction) -> None

        # Pre-preenche os campos com os cargos ja configurados, se houver
        current_ids = current_ids or []
        fields = [self.cargo_1, self.cargo_2, self.cargo_3, self.cargo_4]
        for field, rid in zip(fields, current_ids[:4]):
            field.default = str(rid)

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_simple_embed("Apenas o dono do painel pode interagir."), ephemeral=True)
            return

        ids_parsed = []
        for field in (self.cargo_1, self.cargo_2, self.cargo_3, self.cargo_4):
            raw = (field.value or "").strip()
            if not raw:
                continue
            try:
                ids_parsed.append(int(raw))
            except ValueError:
                pass

        sec = self.bot.get_config_section(interaction.guild_id, SECTION)
        paginas = sec.get("paginas")
        if not isinstance(paginas, dict):
            paginas = copy.deepcopy(DEFAULTS["paginas"])
        paginas[self.page] = ids_parsed
        self.bot.update_config_section(interaction.guild_id, SECTION, {"paginas": paginas})

        if self.on_saved is not None:
            # callback cuida de responder a interacao (geralmente editando o painel)
            await self.on_saved(interaction)
        else:
            await interaction.response.send_message(
                embed=_simple_embed(
                    f"'{PAGE_LABELS.get(self.page, self.page)}' configurada com {len(ids_parsed)} cargo(s)."
                ),
                ephemeral=True,
            )


# ---------------------------------------------------------------------------
# PageSelectView (painel visual de configuracao de paginas, com botoes)
# ---------------------------------------------------------------------------

class PageSelectView(ui.View):
    """Painel ephemeral com um botao por pagina + Finalizar.

    Cada botao de pagina abre um modal so com o campo de IDs (a pagina ja
    esta fixada pelo botao). Ao salvar, o embed e atualizado ao vivo na
    mesma mensagem ephemeral. 'Finalizar' desabilita os botoes.
    """

    PAGE_ORDER = ["1", "2", "3", "4", "5", "nao_registrado", "registrado"]
    BUTTON_LABELS = {
        "1": "Pagina 1",
        "2": "Pagina 2",
        "3": "Pagina 3",
        "4": "Pagina 4",
        "5": "Pagina 5",
        "nao_registrado": "Nao Registrado",
        "registrado": "Registrado",
    }

    def __init__(self, bot, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.guild = guild
        self._build_buttons()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_simple_embed("Apenas o dono do painel pode interagir."), ephemeral=True)
            return False
        return True

    def _build_buttons(self):
        self.clear_items()
        # Linha 0: Pagina 1-4 | Linha 1: Pagina 5, Nao Registrado, Registrado, Finalizar
        row_map = {
            "1": 0, "2": 0, "3": 0, "4": 0,
            "5": 1, "nao_registrado": 1, "registrado": 1,
        }
        for page in self.PAGE_ORDER:
            btn = discord.ui.Button(
                label=self.BUTTON_LABELS[page],
                style=discord.ButtonStyle.secondary,
                row=row_map[page],
                custom_id=f"pagecfg_{page}",
            )
            btn.callback = self._make_page_callback(page)
            self.add_item(btn)

        btn_finalizar = discord.ui.Button(
            label="Finalizar",
            style=discord.ButtonStyle.success,
            row=1,
            custom_id="pagecfg_finalizar",
        )
        btn_finalizar.callback = self._finalizar_callback
        self.add_item(btn_finalizar)

    def _make_page_callback(self, page: str):
        async def callback(interaction: discord.Interaction):
            async def on_saved(modal_interaction: discord.Interaction):
                # Atualiza o embed ao vivo na mesma mensagem ephemeral
                config = self.bot.get_guild_config(self.guild.id)
                embed = await build_pages_panel(self.guild, self.bot, config)
                await modal_interaction.response.edit_message(embed=embed, view=self)

            sec = self.bot.get_config_section(self.guild.id, SECTION)
            paginas = sec.get("paginas") or {}
            current_ids = paginas.get(page, [])

            await interaction.response.send_modal(
                PageRolesModal(self.bot, self.owner_id, page, on_saved=on_saved, current_ids=current_ids)
            )
        return callback

    async def _finalizar_callback(self, interaction: discord.Interaction):
        for item in self.children:
            item.disabled = True
        config = self.bot.get_guild_config(self.guild.id)
        embed = await build_pages_panel(self.guild, self.bot, config)
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()


# ---------------------------------------------------------------------------
# ConfigView (painel de configuracao)
# ---------------------------------------------------------------------------

class ConfigView(ui.View):
    """Painel principal de configuracao do modulo Registro.

    Layout fixo de botoes (deste arquivo):
      Row 0: Ativar/Desativar | Definir Canal de Logs | Adicionar Cargo (Registrador) | Remover Cargo (Registrador)
      Row 1: Definir Cargo Lider | Configurar Registro | Resetar Configuracoes | Resetar Registros

    O botao 'Voltar' NAO e adicionado aqui de proposito: a navegacao
    (Voltar / Inicio) e injetada por outro arquivo, fora deste modulo.
    Se 'Voltar' aparecer duplicado ou 'Inicio' sobrando no painel, o ajuste
    e nesse outro arquivo que monta o menu central — nao aqui.
    """

    def __init__(self, bot, owner_id: int, module_slug: str) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(embed=_simple_embed("Apenas o dono do painel pode interagir."), ephemeral=True)
            return False
        return True

    # Row 0
    @ui.button(label="Ativar / Desativar", style=discord.ButtonStyle.success, row=0)
    async def btn_toggle_enabled(self, interaction: discord.Interaction, button: ui.Button):
        sec = self.bot.get_config_section(interaction.guild_id, SECTION)
        new_state = not sec.get("enabled", False)
        self.bot.update_config_section(interaction.guild_id, SECTION, {"enabled": new_state})

        config = self.bot.get_guild_config(interaction.guild_id)
        embed = await build_panel(interaction.guild, self.bot, config)
        await interaction.response.edit_message(embed=embed, view=self)

    @ui.button(label="Definir Canal de Logs", style=discord.ButtonStyle.secondary, row=0)
    async def btn_log_channel(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_modal(LogChannelModal(self.bot, self.owner_id))

    @ui.button(label="Adicionar Cargo (Registrador)", style=discord.ButtonStyle.secondary, row=0)
    async def btn_add_role(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_modal(AddRoleModal(self.bot, self.owner_id))

    @ui.button(label="Remover Cargo (Registrador)", style=discord.ButtonStyle.secondary, row=0)
    async def btn_remove_role(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_modal(RemoveRoleModal(self.bot, self.owner_id))

    # Row 1
    @ui.button(label="Definir Cargo Lider", style=discord.ButtonStyle.secondary, row=1)
    async def btn_lider_role(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_modal(LiderRoleModal(self.bot, self.owner_id))

    @ui.button(label="Configurar Registro", style=discord.ButtonStyle.primary, row=1)
    async def btn_config_pages(self, interaction: discord.Interaction, button: ui.Button):
        config = self.bot.get_guild_config(interaction.guild_id)
        embed = await build_pages_panel(interaction.guild, self.bot, config)
        view = PageSelectView(self.bot, self.owner_id, interaction.guild)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @ui.button(label="Resetar Configuracoes", style=discord.ButtonStyle.danger, row=1)
    async def btn_reset_config(self, interaction: discord.Interaction, button: ui.Button):
        self.bot.update_config_section(interaction.guild_id, SECTION, copy.deepcopy(DEFAULTS))
        await interaction.response.send_message(embed=_simple_embed("Configuracoes resetadas."), ephemeral=True)

    @ui.button(label="Resetar Registros", style=discord.ButtonStyle.danger, row=1)
    async def btn_reset_registros(self, interaction: discord.Interaction, button: ui.Button):
        path = _get_path(interaction.guild_id)
        if os.path.exists(path):
            os.remove(path)
        await interaction.response.send_message(embed=_simple_embed("Todos os registros foram apagados."), ephemeral=True)


# ---------------------------------------------------------------------------
# Registration panel View (usado no fluxo do !registrar)
# ---------------------------------------------------------------------------

class RegistroView(ui.View):
    """Painel interativo mostrado durante o fluxo !registrar."""

    def __init__(self, bot, registrador: discord.Member, membro: discord.Member, paginas: dict, config: dict):
        super().__init__(timeout=180)
        self.bot = bot
        self.registrador = registrador
        self.membro = membro
        self.paginas = paginas          # {"1": [role_id,...], ...}
        self.config = config            # secao completa de config do servidor
        self.current_page = 1
        self.max_pages = 5
        self.selections: dict[int, list[int]] = {}   # pagina -> lista de role_ids selecionados

        # current_page precisa comecar em uma pagina valida (com cargos)
        allowed = self._allowed_pages()
        self.current_page = allowed[0]

        self._rebuild_buttons()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _allowed_pages(self) -> list[int]:
        """Retorna paginas 1-5 que tem pelo menos um cargo configurado."""
        pages = []
        for i in range(1, 6):
            if self.paginas.get(str(i)):
                pages.append(i)
        return pages or [1]

    def _get_page_roles(self, page: int) -> list[int]:
        return self.paginas.get(str(page), [])[:4]

    def _rebuild_buttons(self):
        self.clear_items()
        guild = self.registrador.guild
        page_roles = self._get_page_roles(self.current_page)
        selected_on_page = self.selections.get(self.current_page, [])

        # Botoes de cargo: todos na linha 0 (ate 4 cabem numa linha do Discord)
        for i, role_id in enumerate(page_roles):
            role = guild.get_role(role_id)
            label = role.name if role else f"Cargo {role_id}"
            is_selected = role_id in selected_on_page
            style = discord.ButtonStyle.success if is_selected else discord.ButtonStyle.secondary
            btn = discord.ui.Button(
                label=label,
                style=style,
                row=0,
                custom_id=f"cargo_{role_id}",
            )
            btn.callback = self._make_cargo_callback(role_id)
            self.add_item(btn)

        # Navegacao linha 1
        allowed = self._allowed_pages()
        has_prev = self.current_page > min(allowed)
        has_next = self.current_page < max(allowed)

        btn_prev = discord.ui.Button(
            label="Anterior",
            style=discord.ButtonStyle.secondary,
            disabled=not has_prev,
            row=1,
            custom_id="nav_prev",
        )
        btn_prev.callback = self._prev_callback
        self.add_item(btn_prev)

        btn_confirm = discord.ui.Button(
            label="Concluir",
            style=discord.ButtonStyle.success,
            row=1,
            custom_id="nav_confirm",
        )
        btn_confirm.callback = self._confirm_callback
        self.add_item(btn_confirm)

        btn_cancel = discord.ui.Button(
            label="Cancelar",
            style=discord.ButtonStyle.danger,
            row=1,
            custom_id="nav_cancel",
        )
        btn_cancel.callback = self._cancel_callback
        self.add_item(btn_cancel)

        btn_next = discord.ui.Button(
            label="Proxima",
            style=discord.ButtonStyle.primary,
            disabled=not has_next,
            row=1,
            custom_id="nav_next",
        )
        btn_next.callback = self._next_callback
        self.add_item(btn_next)

    def _make_cargo_callback(self, role_id: int):
        async def callback(interaction: discord.Interaction):
            if not self._is_allowed(interaction):
                await interaction.response.send_message(
                    embed=_simple_embed("Voce nao tem permissao para interagir com este painel."),
                    ephemeral=True,
                )
                return
            await interaction.response.defer()
            page_sel = self.selections.setdefault(self.current_page, [])
            if role_id in page_sel:
                page_sel.remove(role_id)
            else:
                # maximo 3 por pagina
                if len(page_sel) >= 3:
                    page_sel.pop(0)
                page_sel.append(role_id)
            self._rebuild_buttons()
            await interaction.message.edit(embed=self._build_embed(), view=self)
        return callback

    async def _prev_callback(self, interaction: discord.Interaction):
        if not self._is_allowed(interaction):
            await interaction.response.send_message(
                embed=_simple_embed("Voce nao tem permissao para interagir com este painel."),
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        allowed = self._allowed_pages()
        idx = allowed.index(self.current_page) if self.current_page in allowed else 0
        if idx > 0:
            self.current_page = allowed[idx - 1]
        self._rebuild_buttons()
        await interaction.message.edit(embed=self._build_embed(), view=self)

    async def _next_callback(self, interaction: discord.Interaction):
        if not self._is_allowed(interaction):
            await interaction.response.send_message(
                embed=_simple_embed("Voce nao tem permissao para interagir com este painel."),
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        allowed = self._allowed_pages()
        idx = allowed.index(self.current_page) if self.current_page in allowed else 0
        if idx < len(allowed) - 1:
            self.current_page = allowed[idx + 1]
        self._rebuild_buttons()
        await interaction.message.edit(embed=self._build_embed(), view=self)

    async def _confirm_callback(self, interaction: discord.Interaction):
        if not self._is_allowed(interaction):
            await interaction.response.send_message(
                embed=_simple_embed("Voce nao tem permissao para interagir com este painel."),
                ephemeral=True,
            )
            return
        await interaction.response.defer()

        guild = interaction.guild
        membro = self.membro

        # Confirma que o membro ainda esta no servidor (pode ter saido entre
        # o inicio do registro e a confirmacao) antes de mexer em cargos.
        membro_atual = guild.get_member(membro.id)
        if membro_atual is None:
            for item in self.children:
                item.disabled = True
            erro_embed = _simple_embed(
                f"Nao foi possivel concluir: {membro.mention} nao esta mais no servidor.",
                color=0xFF5555,
            )
            await interaction.message.edit(embed=erro_embed, view=self)
            self.stop()
            return
        membro = membro_atual

        # Junta todos os role_ids selecionados em todas as paginas
        selected_ids: list[int] = []
        for page_ids in self.selections.values():
            selected_ids.extend(page_ids)

        # Cargos a adicionar (selecionados + pagina_registrado)
        registrado_ids = self.paginas.get("registrado", [])
        to_add_ids = list(set(selected_ids + registrado_ids))

        # Cargos a remover (pagina_nao_registrado)
        nao_registrado_ids = self.paginas.get("nao_registrado", [])

        added_roles = []
        removed_roles = []

        for rid in to_add_ids:
            role = guild.get_role(rid)
            # Cargo invalido/deletado ou ja presente no membro: pula silenciosamente.
            if not role or role in membro.roles:
                continue
            try:
                await membro.add_roles(role, reason=f"Registro por {self.registrador}")
                added_roles.append(role)
            except discord.HTTPException:
                # Sem permissao, hierarquia de cargos, ou erro temporario da API:
                # pula este cargo e continua o registro normalmente.
                continue

        for rid in nao_registrado_ids:
            role = guild.get_role(rid)
            # Cargo invalido/deletado ou ja ausente no membro: pula silenciosamente.
            if not role or role not in membro.roles:
                continue
            try:
                await membro.remove_roles(role, reason=f"Registro por {self.registrador}")
                removed_roles.append(role)
            except discord.HTTPException:
                continue

        # Persiste o registro
        _add_registro(
            guild.id,
            self.registrador.id,
            membro.id,
            [r.id for r in added_roles],
            [r.id for r in removed_roles],
        )

        # Dispara um evento generico do discord.py avisando que um registro
        # foi concluido. Este modulo nao sabe (nem precisa saber) quem esta
        # ouvindo este evento - outros modulos (ex.: Pontuacao) podem se
        # inscrever nele via @commands.Cog.listener() sem que este arquivo
        # precise importar ou conhecer nada sobre eles.
        self.bot.dispatch("staff_registro_concluido", guild, self.registrador, membro)

        # Canal de logs
        log_ch_id = self.config.get("log_channel_id")
        if log_ch_id:
            log_ch = guild.get_channel(log_ch_id)
            if log_ch:
                added_str = ", ".join(r.mention for r in added_roles) or "Nenhum"
                removed_str = ", ".join(r.mention for r in removed_roles) or "Nenhum"
                log_embed = discord.Embed(color=0xFFFFFF)
                log_embed.set_author(name=f"Registro realizado - {guild.name}")
                if guild.icon:
                    log_embed.set_thumbnail(url=guild.icon.url)
                log_embed.add_field(name="Membro registrado", value=membro.mention, inline=True)
                log_embed.add_field(name="Registrador", value=self.registrador.mention, inline=True)
                log_embed.add_field(name="Cargos adicionados", value=added_str, inline=False)
                log_embed.add_field(name="Cargos removidos", value=removed_str, inline=False)
                log_embed.set_footer(text=f"{guild.name} - Hoje")
                await log_ch.send(embed=log_embed)

        # Desabilita o painel
        for item in self.children:
            item.disabled = True

        done_embed = discord.Embed(
            description=f"Registro de {membro.mention} concluido com sucesso.",
            color=0xFFFFFF,
        )
        done_embed.set_author(name=f"Sistema de Registro - {guild.name}")
        if guild.icon:
            done_embed.set_thumbnail(url=guild.icon.url)
        await interaction.message.edit(embed=done_embed, view=self)
        self.stop()

    async def _cancel_callback(self, interaction: discord.Interaction):
        if not self._is_allowed(interaction):
            await interaction.response.send_message(
                embed=_simple_embed("Voce nao tem permissao para interagir com este painel."),
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        for item in self.children:
            item.disabled = True
        cancel_embed = discord.Embed(description="Registro cancelado.", color=0xFFFFFF)
        await interaction.message.edit(embed=cancel_embed, view=self)
        self.stop()

    # ------------------------------------------------------------------

    def _is_allowed(self, interaction: discord.Interaction) -> bool:
        """Apenas o registrador ou administradores podem interagir."""
        if interaction.user.id == self.registrador.id:
            return True
        if interaction.user.guild_permissions.administrator:
            return True
        return False

    def _build_embed(self) -> discord.Embed:
        guild = self.registrador.guild
        allowed = self._allowed_pages()
        total = len(allowed)
        current_idx = allowed.index(self.current_page) + 1 if self.current_page in allowed else 1

        embed = discord.Embed(color=0xFFFFFF)
        embed.set_author(name=f"Sistema de Registro - {guild.name}")
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)

        embed.description = "Selecione os cargos apropriados para o membro\nUse os botoes abaixo para navegar e selecionar"

        embed.add_field(
            name="Informacoes do Registro",
            value=(
                f"**Registrador(a):** {self.registrador.mention}\n"
                f"**Membro:** {self.membro.mention}"
            ),
            inline=False,
        )

        # Campo dinamico: lista todos os cargos selecionados ate agora (em
        # todas as paginas), usando mencao (@cargo). So aparece quando ha
        # pelo menos uma selecao.
        all_selected_ids: list[int] = []
        for page_ids in self.selections.values():
            for rid in page_ids:
                if rid not in all_selected_ids:
                    all_selected_ids.append(rid)

        if all_selected_ids:
            mention_lines = []
            for rid in all_selected_ids:
                role = guild.get_role(rid)
                mention_lines.append(role.mention if role else f"`{rid}`")
            embed.add_field(
                name="Cargos selecionados",
                value="\n".join(mention_lines),
                inline=False,
            )

        embed.set_footer(text=f"Pagina {current_idx}/{total}")
        return embed


# ---------------------------------------------------------------------------
# Cog com comandos (!registrar, !registros, !registrador) + listener cog
# ---------------------------------------------------------------------------

class RegistroCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    def _get_section(self, guild_id: int) -> dict:
        return self.bot.get_config_section(guild_id, SECTION)

    def _has_registrador(self, member: discord.Member, config: dict) -> bool:
        """Verifica se o membro tem o cargo de registrador ou permissao de admin."""
        if member.guild_permissions.administrator:
            return True
        role_id = config.get("registrador_role_id")
        if role_id and any(r.id == role_id for r in member.roles):
            return True
        return False

    def _has_lider(self, member: discord.Member, config: dict) -> bool:
        if member.guild_permissions.administrator:
            return True
        role_id = config.get("lider_role_id")
        if role_id and any(r.id == role_id for r in member.roles):
            return True
        return False

    # ------------------------------------------------------------------
    # !registrar / !re
    # ------------------------------------------------------------------

    @commands.command(name="registrar", aliases=["re"])
    @commands.guild_only()
    async def cmd_registrar(self, ctx: commands.Context, membro: discord.Member):
        config = self._get_section(ctx.guild.id)

        if not config.get("enabled", False):
            await ctx.send(embed=_simple_embed("O sistema de registro esta desativado."), delete_after=10)
            return

        if not self._has_registrador(ctx.author, config):
            await ctx.send(embed=_simple_embed("Voce nao tem permissao para registrar membros."), delete_after=10)
            return

        if membro.bot:
            await ctx.send(embed=_simple_embed("Nao e possivel registrar bots."), delete_after=10)
            return

        paginas = config.get("paginas", {})

        # Verifica se ao menos uma pagina tem cargos
        has_roles = any(paginas.get(str(i)) for i in range(1, 6))
        if not has_roles:
            await ctx.send(embed=_simple_embed("Nenhuma pagina de cargos configurada. Configure o sistema primeiro."), delete_after=15)
            return

        view = RegistroView(self.bot, ctx.author, membro, paginas, config)
        embed = view._build_embed()
        await ctx.send(embed=embed, view=view)

    # ------------------------------------------------------------------
    # !registros
    # ------------------------------------------------------------------

    @commands.command(name="registros")
    @commands.guild_only()
    async def cmd_registros(self, ctx: commands.Context, pagina: int = 1):
        config = self._get_section(ctx.guild.id)

        if not self._has_lider(ctx.author, config) and not self._has_registrador(ctx.author, config):
            await ctx.send(embed=_simple_embed("Voce nao tem permissao para visualizar os registros."), delete_after=10)
            return

        data = _load(ctx.guild.id)
        if not data:
            embed = discord.Embed(
                description="Nenhum registro encontrado.",
                color=0xFFFFFF,
            )
            embed.set_author(name=f"Listagem de Registros - {ctx.guild.name}")
            await ctx.send(embed=embed)
            return

        # Ordena por total decrescente
        sorted_entries = sorted(data.items(), key=lambda x: x[1].get("total", 0), reverse=True)

        per_page = 10
        total_pages = max(1, (len(sorted_entries) + per_page - 1) // per_page)
        pagina = max(1, min(pagina, total_pages))
        start = (pagina - 1) * per_page
        page_entries = sorted_entries[start:start + per_page]

        lines = []
        for i, (uid, udata) in enumerate(page_entries, start=start + 1):
            member = ctx.guild.get_member(int(uid))
            name = member.display_name if member else f"ID {uid}"
            total = udata.get("total", 0)
            lines.append(f"{i}. {name} - {total} registro{'s' if total != 1 else ''}")

        embed = discord.Embed(
            description="\n".join(lines),
            color=0xFFFFFF,
        )
        embed.set_author(name=f"Listagem de Registros - {ctx.guild.name}")
        if ctx.guild.icon:
            embed.set_thumbnail(url=ctx.guild.icon.url)
        embed.set_footer(text=f"Pagina {pagina}/{total_pages} - {ctx.guild.name} - Registros - Hoje")
        await ctx.send(embed=embed)

    # ------------------------------------------------------------------
    # !registrador (@membro)
    # ------------------------------------------------------------------

    @commands.command(name="registrador")
    @commands.guild_only()
    async def cmd_registrador(self, ctx: commands.Context, membro: Optional[discord.Member] = None):
        config = self._get_section(ctx.guild.id)

        if not self._has_lider(ctx.author, config) and not self._has_registrador(ctx.author, config):
            await ctx.send(embed=_simple_embed("Voce nao tem permissao para consultar registradores."), delete_after=10)
            return

        target = membro or ctx.author
        data = _load(ctx.guild.id)
        key = str(target.id)
        udata = data.get(key)

        embed = discord.Embed(color=0xFFFFFF)
        embed.set_author(name=f"Registros de {target.display_name}")
        if target.display_avatar:
            embed.set_thumbnail(url=target.display_avatar.url)
        elif ctx.guild.icon:
            embed.set_thumbnail(url=ctx.guild.icon.url)

        if not udata or not udata.get("registros"):
            embed.description = f"{target.mention} nao realizou nenhum registro."
        else:
            total = udata.get("total", 0)
            embed.add_field(
                name="Registrador(a):",
                value=target.mention,
                inline=False,
            )
            embed.add_field(
                name="Registros:",
                value=str(total),
                inline=False,
            )

        embed.set_footer(text=f"Comando solicitado por {ctx.author.display_name} - Hoje")
        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(RegistroCog(bot))