from __future__ import annotations

import discord
from bot.utils.panels import SectionConfigView, build_section_panel

# ---------------------------------------------------------------------------
# Submódulos registados.
# Cada entrada e um filtro independente com a sua propria logica,
# configuracoes, punicoes, excecoes e sistema de ativacao/desativacao.
# Para adicionar um novo filtro: inserir novo item nesta lista.
# ---------------------------------------------------------------------------

SUBMODULES: list[dict] = [
    {
        "slug": "config_filtering_words",
        "title": "Filtro de Palavras",
        "description": (
            "Bloqueia palavras proibidas configuradas pela staff, incluindo deteccao"
            " de tentativas de burla usando simbolos, numeros, espacos ou caracteres alternativos."
        ),
        "defaults": {
            "enabled": False,
            "blocked_words": [],
            "bypass_detection": True,
            "exempt_roles": [],
            "exempt_channels": [],
            "log_channel_id": None,
            "punishment": "delete",
            "punishment_duration": 0,
        },
    },
    {
        "slug": "config_filtering_links",
        "title": "Ant Links",
        "description": (
            "Controla URLs permitidas ou proibidas, podendo bloquear links suspeitos,"
            " encurtadores, dominios especificos, convites externos e trabalhar com whitelist e blacklist."
        ),
        "defaults": {
            "enabled": False,
            "block_all_links": False,
            "block_shorteners": True,
            "block_invites": True,
            "whitelist_domains": [],
            "blacklist_domains": [],
            "exempt_roles": [],
            "exempt_channels": [],
            "log_channel_id": None,
            "punishment": "delete",
            "punishment_duration": 0,
        },
    },
    {
        "slug": "config_filtering_spam",
        "title": "Ant Spam",
        "description": (
            "Sistema automatico de deteccao de flood, repeticao de mensagens,"
            " excesso de caracteres, CAPS LOCK, envio excessivo em pouco tempo e comportamento de spam."
        ),
        "defaults": {
            "enabled": False,
            "max_messages_per_interval": 5,
            "interval_seconds": 5,
            "max_repeated_chars": 10,
            "block_caps": True,
            "caps_threshold": 70,
            "block_repeated_messages": True,
            "exempt_roles": [],
            "exempt_channels": [],
            "log_channel_id": None,
            "punishment": "mute",
            "punishment_duration": 300,
        },
    },
    {
        "slug": "config_filtering_offensive",
        "title": "Ant fake",
        "description": (
            "Sistema de segurança automatizado focado em detectar e barrar contas falsas"
            " podendo aplicar punicoes graduais por severidade."
        ),
        "defaults": {
            "enabled": False,
            "severity_levels": True,
            "blocked_patterns": [],
            "auto_escalate": True,
            "exempt_roles": [],
            "exempt_channels": [],
            "log_channel_id": None,
            "punishment_low": "warn",
            "punishment_medium": "mute",
            "punishment_high": "ban",
            "punishment_duration": 3600,
        },
    },
    {
        "slug": "config_filtering_invites",
        "title": "Ant bot",
        "description": (
            "Impede a entrada de bots nao autorizados no servidor."
        ),
        "defaults": {
            "enabled": False,
            "allowed_bots": [],
            "exempt_roles": [],
            "action": "remove",
            "log_channel_id": None,
        },
    },
    {
        "slug": "config_filtering_bans",
        "title": "Limite de Banimentos",
        "description": (
            "Gerencie o sistema de limite de banimentos para cargos específicos."
        ),
        "defaults": {
            "enabled": False,
            "roles_config": {},
            "reset_window": 3600,
            "log_channel_id": None,
        },
    },
    {
        "slug": "config_filtering_backup",
        "title": "Backup",
        "description": (
            "Sistema de backup automatico e restauracao contra nukers."
        ),
        "defaults": {
            "enabled": False,
            "exempt_roles": [],
            "reset_window": 3600,
            "log_channel_id": None,
            "last_backup_time": None,
            "backup_data": {},
        },
    },
]

# ---------------------------------------------------------------------------
# MENU_INFO como lista.
# O sistema de menu do bot itera este valor e adiciona uma entrada por item.
# Cada submódulo aparece diretamente no dropdown principal do embed,
# sem passar por nenhuma camada intermediaria chamada "Filtering".
# ---------------------------------------------------------------------------

MENU_INFO = [
    {
        "name": sub["title"],
        "emoji": "",
        "description": sub["description"][:50].rstrip() + "...",
        "slug": sub["slug"],
    }
    for sub in SUBMODULES
]

# Mantido para compatibilidade com partes do bot que possam referenciar
# o módulo pai pelo nome ou secao.
SECTION = "filtering"
TITLE = "Painel de Filtragem"
DESCRIPTION = "Escolha um sistema para configurar:"
DEFAULTS: dict = {}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def get_submodule(slug: str) -> dict | None:
    """Retorna o submódulo pelo slug, ou None se nao encontrado."""
    for sub in SUBMODULES:
        if sub["slug"] == slug:
            return sub
    return None


def get_all_slugs() -> list[str]:
    """Retorna os slugs de todos os submódulos registados."""
    return [sub["slug"] for sub in SUBMODULES]


async def _fetch_config(bot, guild_id: int):
    """
    Busca a configuracao do servidor.
    Adapte conforme o sistema de base de dados do seu bot.
    Exemplos comuns:
        await bot.db.get_config(guild_id)
        await bot.get_guild_config(guild_id)
    """
    return await bot.db.get_config(guild_id)


# ---------------------------------------------------------------------------
# Builders de painel
# ---------------------------------------------------------------------------

async def build_panel(guild, bot, config):
    """
    Compatibilidade: constrói o painel raiz de Filtering.
    Na pratica, o utilizador nunca chega aqui — cada submódulo
    aparece diretamente no dropdown principal do embed.
    """
    return await build_section_panel(
        guild, bot, config, section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS
    )


async def build_submodule_panel(guild, bot, config, slug: str):
    """Constrói o embed do painel de configuracao de um submódulo pelo slug."""
    sub = get_submodule(slug)
    if sub is None:
        return None
    return await build_section_panel(
        guild,
        bot,
        config,
        section=sub["slug"],
        title=sub["title"],
        description=sub["description"],
        defaults=sub["defaults"],
    )


# ---------------------------------------------------------------------------
# Componente: Botao de retorno ao menu principal do embed
# ---------------------------------------------------------------------------

class BackToMainMenuButton(discord.ui.Button):
    """
    Botao presente em cada SubmoduleConfigView.
    Retorna ao dropdown principal do embed (nao a um hub intermediario).
    O comportamento exato depende de como o bot implementa o retorno ao menu.
    """

    def __init__(self) -> None:
        super().__init__(
            label="Voltar ao Menu Principal",
            style=discord.ButtonStyle.secondary,
            row=4,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SubmoduleConfigView = self.view  # type: ignore[assignment]

        if interaction.user.id != view.owner_id:
            await interaction.response.send_message(
                "Voce nao tem permissao para interagir com este painel.",
                ephemeral=True,
            )
            return

        # Chama o handler de retorno ao menu principal registado no bot,
        # se disponivel, para reabrir o embed com o dropdown original.
        if hasattr(view.bot, "open_main_panel"):
            await view.bot.open_main_panel(interaction, view.owner_id)
        else:
            await interaction.response.defer()


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------

class ConfigView(SectionConfigView):
    """
    View de compatibilidade para o módulo Filtering.
    Como cada submódulo aparece diretamente no dropdown principal do embed,
    esta view nao adiciona configuracoes proprias — apenas garante que
    o sistema de módulos do bot encontre uma ConfigView valida neste ficheiro.
    """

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
        self.clear_items()


class SubmoduleConfigView(SectionConfigView):
    """
    View de configuracao de um filtro individual.
    Herda os botoes do SectionConfigView (toggle, save, etc.) intactos,
    pois aqui o utilizador esta a configurar um sistema real.
    Acrescenta o botao de retorno ao menu principal do embed.
    """

    def __init__(self, bot, owner_id: int, module_slug: str, submodule_slug: str) -> None:
        sub = get_submodule(submodule_slug)
        if sub is None:
            raise ValueError(f"Filtro '{submodule_slug}' nao encontrado no registro de filtragem.")

        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=sub["slug"],
            title=sub["title"],
            description=sub["description"],
            defaults=sub["defaults"],
        )
        self.submodule_slug = submodule_slug
        self.add_item(BackToMainMenuButton())