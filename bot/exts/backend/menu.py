from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from bot import constants
from bot.bot import OrionBot

log = logging.getLogger(__name__)

# ╔══════════════════════════════════════════════════════════════╗
# ║                     CONSTANTES DO EMBED                      ║
# ╚══════════════════════════════════════════════════════════════╝
WHITE_COLOR  = 0xFFFFFF
SUPPORT_URL  = "https://discord.gg/SEU_LINK"
SITE_URL     = "https://seusite.com"
BANNER_URL   = "https://i.imgur.com/ToHCJfE.webp"

# ╔══════════════════════════════════════════════════════════════╗
# ║              NOMES DE EXIBIÇÃO DOS MÓDULOS                   ║
# ╚══════════════════════════════════════════════════════════════╝
MODULE_DISPLAY_NAMES: dict[str, str] = {
    "aparencia":     "Aparencia",
    "backend":       "Backend",
    "filtering":     "Segurança",
    "fun":           "Tickets",
    "help_channels": "Servidor",
    "help-channels": "Canais de Ajuda",
    "info":          "Comunidade",
    "moderation":    "Moderacao",
    "recruitment":   "Entretenimento",
    "supervision":   "Conversões Vip/cargo",
    "utils":         "Ferramentas",
    "vd":            "Primeira dama",
    "vendervip":     "Vender Vip/cargo",
    "leveling":      "Niveis",
    "vip":           "Vip familia",
    "tickets":       "Tickets",
    "Ranking Mov Chat":      "Autorole",
    "logging":       "Registos",
    "vdd":           "Dama de ouro",
    "starboard":     "Destaques",
    "security":      "Seguranca",
    "vipp":          "Vip",
    "mwelcome":      "Área de gifs",
}

MODULE_EMOJIS: dict[str, str] = {
    "help_channels": "<:14551staff:1513659639277944985>",
}

MODULE_DESCRIPTIONS: dict[str, str] = {
    "aparencia":     "Avatar, nome, banner, prefixo e cor do bot",
    "backend":       "Base de dados, cache, tokens e integracoes internas",
    "filtering":     "Proteção completa para o seu servidor",
    "fun":           "sistema completo e personnalizável de tickets",
    "help_channels": "Sistemas Diversos para o seu servidor",
    "help-channels": "Sistemas Diversos para o seu servidor",
    "info":          "Verificação; whitelist; registros etc ",
    "moderation":    "Punicoes, logs, automod e regras do servidor",
    "recruitment":   "Comandos divertidos para relaxar e interagir com membros",
    "supervision":   "Monitorizacao, alertas e auditoria do servidor",
    "utils":         "Utilitarios gerais, lembretes e ferramentas extras",
    "vd":            "Permite usuarios concederem cargos de primeira dama",
    "vendervip":     "Moeda, loja, inventario e sistema de economia",
    "leveling":      "XP, niveis, ranking e recompensas por activity",
    "vip":           "Crie e gerencie familias no seu servidor",
    "tickets":       "Sistema de tickets, categorias e atendimento",
    "Ranking Mov Chat": "Cargos automaticos ao entrar, reacoes e boosters",
    "logging":       "Logs de acoes, canais de auditoria e registros",
    "vdd":         "Permite a gestão de damas de ouro no seu servidor ",
    "starboard":     "Canal de destaques e configuracao de estrelas",
    "security":      "Protecao completa e antivirus para o servidor",
    "vipp":          "Permite criar cargos de vip",
    "mwelcome":      "Permite usar o sistema de conversões",
}

MODULE_EMBED_CONTENT: dict[str, tuple[str, str]] = {
    "aparencia":    ("Painel de Gestao e Identidade Visual", ""),
    "filtering":    ("Painel de Filtragem e Moderacao de Conteudo", ""),
    "moderation":   ("Painel de Moderacao e Disciplina", ""),
    "mwelcome":      ("Painel de Boas-Vindas e Saida de Membros", ""),
    "Ranking Mov Chat":     ("Painel de Cargos Automaticos", ""),
    "leveling":     ("Painel de Niveis e Progressao", ""),
    "economy":      ("Painel de Economia e Loja", ""),
    "music":        ("Painel de Musica e Audio", ""),
    "tickets":      ("Painel de Tickets e Atendimento", ""),
    "logging":      ("Painel de Registos e Auditoria", ""),
    "info":         ("Painel de Informacoes e Estatisticas", ""),
    "vdd":         ("Painel de damas de ouro no seu servidor", ""),
    "starboard":    ("Painel de Destaques e Starboard", ""),
    "recruitment":  ("Painel de Comandos divertidos para relaxar e interagir.", ""),
    "supervision":  ("Painel de Monitoramento e Supervision", ""),
    "utils":        ("Painel de Utilitarios e Ferramentas", ""),
    "security":     ("Painel de Seguranca e Protecao", ""),
    "backend":      ("Painel de Backend e Integracoes", ""),
    "fun":          ("Painel de Entretenimento e Diversao", ""),
    "help_channels":("Painel de diversos para o servidor", ""),
    "help-channels":("Painel de Configuração de Sistemas Diversos", ""),
    "vipp":         ("Painel para criação de Vips no seu servidor", ""),

}

# ╔══════════════════════════════════════════════════════════════╗
# ║                     FUNÇÕES AUXILIARES                       ║
# ╚══════════════════════════════════════════════════════════════╝

_SUBMODULE_SEPARATOR = "|"


@dataclass(slots=True)
class ModuleInfo:
    slug: str
    name: str
    path: Path
    config_count: int
    emoji: str | None = None


@dataclass(slots=True)
class ConfigInfo:
    module_slug: str
    file_stem: str
    import_path: str
    name: str
    emoji: str | None
    description: str


def humanize(value: str) -> str:
    return value.replace("_", " ").replace("-", " ").title()


def is_visible_dir(path: Path) -> bool:
    return (
        path.is_dir()
        and path.name not in constants.IGNORED_MENU_NAMES
        and not path.name.startswith(("_", "."))
    )


def discover_modules() -> list[ModuleInfo]:
    modules: list[ModuleInfo] = []
    for path in sorted(constants.EXTENSIONS_PATH.iterdir()):
        if not is_visible_dir(path):
            continue
        config_count = len(list(path.glob("config_*.py")))
        if config_count == 0:
            continue
        display_name = MODULE_DISPLAY_NAMES.get(path.name.lower()) or humanize(path.name)
        emoji_str = MODULE_EMOJIS.get(path.name.lower())
        modules.append(ModuleInfo(path.name, display_name, path, config_count, emoji_str))
    return modules


def discover_config_panels(module_slug: str) -> list[ConfigInfo]:
    module_path = constants.EXTENSIONS_PATH / module_slug
    panels: list[ConfigInfo] = []
    if not is_visible_dir(module_path):
        return panels

    for file in sorted(module_path.glob("config_*.py")):
        if file.name.startswith(("_", ".")):
            continue
        import_path = f"bot.exts.{module_slug}.{file.stem}"
        try:
            mod = importlib.import_module(import_path)
        except Exception:
            log.exception("Falha ao importar %s", import_path)
            continue

        info = getattr(mod, "MENU_INFO", {})

        if isinstance(info, list):
            for item in info:
                name = str(item.get("name") or humanize(file.stem.removeprefix("config_")))
                emoji = item.get("emoji") or None
                description = str(item.get("description") or f"Configurar {name}")
                submodule_slug = item.get("slug", "")
                encoded_value = (
                    f"{import_path}{_SUBMODULE_SEPARATOR}{submodule_slug}"
                    if submodule_slug
                    else import_path
                )
                panels.append(
                    ConfigInfo(
                        module_slug=module_slug,
                        file_stem=file.stem,
                        import_path=encoded_value,
                        name=name,
                        emoji=str(emoji) if emoji else None,
                        description=description[:100],
                    )
                )
        else:
            name = str(info.get("name") or humanize(file.stem.removeprefix("config_")))
            emoji = info.get("emoji") or None
            description = str(info.get("description") or f"Configurar {name}")
            panels.append(
                ConfigInfo(
                    module_slug=module_slug,
                    file_stem=file.stem,
                    import_path=import_path,
                    name=name,
                    emoji=str(emoji) if emoji else None,
                    description=description[:100],
                )
            )
    return panels


def get_module_description(module: ModuleInfo) -> str:
    desc = MODULE_DESCRIPTIONS.get(module.slug.lower())
    if desc:
        return desc[:100]
    return f"Configurar {module.name} ({module.config_count} painel(is))"[:100]


# ╔══════════════════════════════════════════════════════════════╗
# ║      HANDLER CENTRAL DE DEFER E DE ERROS DE INTERAÇÃO         ║
# ╚══════════════════════════════════════════════════════════════╝

async def _safe_defer(interaction: discord.Interaction, *, ephemeral: bool = False) -> bool:
    """Confirma (defer) a interação da forma mais segura possível.

    Resolve, num único lugar, os 3 problemas clássicos de interações do
    Discord:
      1. Timeout de 3s (erro 10062 / Unknown interaction) — se a interação
         já expirou quando chegamos aqui, `defer()` lança `discord.NotFound`;
         nós capturamos e simplesmente ignoramos o clique (não há mais
         nada que possamos responder).
      2. Dupla resposta — se a interação já foi respondida/adiada antes
         (`interaction.response.is_done()`), nem tentamos chamar `defer()`
         de novo.
      3. `discord.InteractionResponded` — corrida rara onde a interação foi
         respondida entre a checagem `is_done()` e a chamada `defer()`;
         tratamos como sucesso, já que a resposta já existe.

    Retorna True se a interação está pronta para uso (já respondida ou
    deferida com sucesso), ou False se o clique deve ser silenciosamente
    descartado (interação expirada).

    IMPORTANTE: esta função deve ser chamada como a PRIMEIRA linha de
    qualquer callback de botão/select, antes de qualquer import, consulta
    de config ou I/O — é isso que evita o erro 10062 na prática.
    """
    if interaction.response.is_done():
        return True
    try:
        await interaction.response.defer(ephemeral=ephemeral)
        return True
    except discord.NotFound:
        log.warning(
            "Interação expirou antes do defer() (10062) — clique de %s ignorado.",
            getattr(interaction.user, "id", "desconhecido"),
        )
        return False
    except discord.InteractionResponded:
        return True
    except Exception:
        log.exception("Erro inesperado ao dar defer() na interação.")
        return False


async def _safe_edit(
    interaction: discord.Interaction,
    *,
    embed: discord.Embed,
    view: discord.ui.View,
) -> None:
    """
    Edita a mensagem original de forma segura.
    Lida com InteractionResponded e NotFound sem deixar o menu travar.
    """
    try:
        if not interaction.response.is_done():
            await interaction.response.defer()
        await interaction.edit_original_response(embed=embed, view=view)
    except discord.NotFound:
        # Mensagem foi deletada — tenta enviar nova no canal
        try:
            if interaction.channel:
                await interaction.channel.send(embed=embed, view=view)
        except Exception:
            log.exception("Não foi possível reenviar o painel após NotFound")
    except discord.InteractionResponded:
        try:
            await interaction.edit_original_response(embed=embed, view=view)
        except Exception:
            log.exception("Falha ao editar após InteractionResponded")
    except Exception:
        log.exception("Erro inesperado ao editar interação")
        try:
            await interaction.followup.send(
                "Ocorreu um erro ao carregar o painel. Tente usar `/menu` novamente.",
                ephemeral=True,
            )
        except Exception:
            pass


# ╔══════════════════════════════════════════════════════════════╗
# ║                        VIEWS E BOTÕES                        ║
# ╚══════════════════════════════════════════════════════════════╝

class OwnerBoundView(discord.ui.View):
    """
    View base com timeout longo e verificação de dono.
    timeout=None = sem expiração automática (Discord invalida após 15 min de qualquer forma,
    mas pelo menos o bot não desconecta a view antes disso).
    """

    def __init__(self, bot: OrionBot, owner_id: int, *, timeout: float | None = None) -> None:
        super().__init__(timeout=timeout)
        self.bot = bot
        self.owner_id = owner_id

    async def on_timeout(self) -> None:
        # Silenciosamente ignora — Discord já desativa os componentes
        pass

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ) -> None:
        log.exception("Erro em %s (item=%s): %s", self.__class__.__name__, item, error)
        try:
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True)
            await interaction.followup.send(
                "Ocorreu um erro inesperado. Por favor, use `/menu` para reabrir o painel.",
                ephemeral=True,
            )
        except Exception:
            pass

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message(
            "Este painel pertence a outro administrador.", ephemeral=True
        )
        return False


class HomeButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Inicio", style=discord.ButtonStyle.secondary)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await _safe_defer(interaction):
            return
        view = MainMenuView(self.view.bot, self.view.owner_id)
        embed = build_home_embed(self.view.bot, interaction.guild, interaction.user)
        await _safe_edit(interaction, embed=embed, view=view)


class BackToModulesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await _safe_defer(interaction):
            return
        view = MainMenuView(self.view.bot, self.view.owner_id)
        embed = build_home_embed(self.view.bot, interaction.guild, interaction.user)
        await _safe_edit(interaction, embed=embed, view=view)


class BackToModuleButton(discord.ui.Button):
    def __init__(self, module_slug: str) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.secondary)
        self.module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await _safe_defer(interaction):
            return
        view = ModuleMenuView(self.view.bot, self.view.owner_id, self.module_slug)
        embed = build_module_embed(self.view.bot, interaction.guild, self.module_slug, interaction.user)
        await _safe_edit(interaction, embed=embed, view=view)


# ╔══════════════════════════════════════════════════════════════╗
# ║                             SELECTS                          ║
# ╚══════════════════════════════════════════════════════════════╝

class ModuleSelect(discord.ui.Select):
    def __init__(self) -> None:
        modules = discover_modules()
        options = [
            discord.SelectOption(
                label=module.name,
                value=module.slug,
                description=get_module_description(module),
                emoji=module.emoji,
            )
            for module in modules
        ]
        if not options:
            options = [
                discord.SelectOption(
                    label="Nenhum modulo configuravel",
                    value="__none__",
                    description="Crie arquivos config_*.py dentro de bot/exts.",
                )
            ]
        super().__init__(
            placeholder="Escolha um modulo",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        # defer() é a PRIMEIRA coisa que acontece, antes de qualquer I/O —
        # é isso que evita o erro 10062 (Unknown interaction).
        if not await _safe_defer(interaction):
            return

        module_slug = self.values[0]
        if module_slug == "__none__":
            return

        view = ModuleMenuView(self.view.bot, self.view.owner_id, module_slug)
        embed = build_module_embed(self.view.bot, interaction.guild, module_slug, interaction.user)
        await _safe_edit(interaction, embed=embed, view=view)


class ConfigSelect(discord.ui.Select):
    def __init__(self, module_slug: str) -> None:
        self.module_slug = module_slug
        panels = discover_config_panels(module_slug)
        options = [
            discord.SelectOption(
                label=panel.name,
                value=panel.import_path,
                description=panel.description,
                emoji=panel.emoji,
            )
            for panel in panels
        ]
        if not options:
            options = [
                discord.SelectOption(
                    label="Nenhum painel",
                    value="__none__",
                    description="Este modulo ainda nao possui config_*.py.",
                )
            ]
        super().__init__(
            placeholder="Escolha um painel de configuracao",
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        # PASSO 1 — defer() é a primeiríssima coisa executada, antes de
        # qualquer import, leitura de config ou I/O.
        if not await _safe_defer(interaction):
            return

        raw_value = self.values[0]
        if raw_value == "__none__":
            return

        if interaction.guild is None:
            await interaction.followup.send(
                "Este painel so funciona em servidores.", ephemeral=True
            )
            return

        if _SUBMODULE_SEPARATOR in raw_value:
            parent_import_path, submodule_slug = raw_value.split(_SUBMODULE_SEPARATOR, 1)
        else:
            parent_import_path = raw_value
            submodule_slug = None

        config = self.view.bot.get_guild_config(interaction.guild.id)
        import_path = (
            f"bot.exts.{self.module_slug}.{submodule_slug}" if submodule_slug else parent_import_path
        )

        try:
            mod = importlib.import_module(import_path)
            panel_result = await mod.build_panel(interaction.guild, self.view.bot, config)

            if isinstance(panel_result, tuple):
                embed, view = panel_result
                view.owner_id = interaction.user.id
            else:
                embed = panel_result
                config_view_cls = getattr(mod, "ConfigView", None)
                if config_view_cls is None:
                    # Este é o erro que você viu antes (AttributeError). Agora
                    # ele nunca mais estoura como exceção crua: fica claro,
                    # nos logs e para quem clicou, exatamente qual arquivo
                    # precisa de correção.
                    log.error(
                        "Painel '%s' (import_path=%s) não define uma classe "
                        "ConfigView. build_panel() deve retornar (embed, view) "
                        "OU o módulo precisa expor ConfigView(bot, owner_id, "
                        "module_slug).",
                        raw_value, import_path,
                    )
                    await interaction.followup.send(
                        f"Este painel está mal configurado (falta a classe "
                        f"`ConfigView` em `{mod.__name__}`). Avise o "
                        f"desenvolvedor do bot.",
                        ephemeral=True,
                    )
                    return
                view = config_view_cls(self.view.bot, self.view.owner_id, self.module_slug)
        except Exception:
            log.exception("Erro ao carregar painel '%s'", raw_value)
            await interaction.followup.send(
                "Ocorreu um erro ao carregar este painel. Tente novamente ou use `/menu`.",
                ephemeral=True,
            )
            return

        from bot.utils.panels import SectionConfigView as _SCV

        if not isinstance(view, _SCV):
            if not any(isinstance(child, BackToModuleButton) for child in view.children):
                view.add_item(BackToModuleButton(self.module_slug))
            if not any(isinstance(child, HomeButton) for child in view.children):
                view.add_item(HomeButton())

        await _safe_edit(interaction, embed=embed, view=view)


# ╔══════════════════════════════════════════════════════════════╗
# ║                      VIEWS COMPOSTAS                         ║
# ╚══════════════════════════════════════════════════════════════╝

class MainMenuView(OwnerBoundView):
    def __init__(self, bot: OrionBot, owner_id: int) -> None:
        super().__init__(bot, owner_id)
        self.add_item(ModuleSelect())


class ModuleMenuView(OwnerBoundView):
    def __init__(self, bot: OrionBot, owner_id: int, module_slug: str) -> None:
        super().__init__(bot, owner_id)
        self.module_slug = module_slug
        self.add_item(ConfigSelect(module_slug))
        self.add_item(BackToModulesButton())
        self.add_item(HomeButton())


class ConfigPanelView(OwnerBoundView):
    def __init__(self, bot: OrionBot, owner_id: int, module_slug: str) -> None:
        super().__init__(bot, owner_id)
        self.module_slug = module_slug


# ╔══════════════════════════════════════════════════════════════╗
# ║                   CONSTRUTORES DE EMBED                      ║
# ╚══════════════════════════════════════════════════════════════╝

def _get_avatar_url(bot: OrionBot, guild: discord.Guild | None) -> str | None:
    if guild is not None:
        appearance = bot.get_config_section(guild.id, "appearance")
        if appearance:
            avatar_url = appearance.get("avatar_url")
            if avatar_url:
                return avatar_url
    if bot.user and bot.user.display_avatar:
        return bot.user.display_avatar.url
    return None


def build_home_embed(
    bot: OrionBot,
    guild: discord.Guild | None,
    member: discord.Member | discord.User | None = None,
) -> discord.Embed:
    icon = guild.icon.url if guild and guild.icon else None
    display = member.display_name if member else "Administrador"

    e = discord.Embed(
        title=f"Central de Configuracoes — {display}",
        description=(
            f"Ola, **{display}**. "
            "Seja bem-vindo a central de configuracoes do bot.\n\n"
            f"[Meu Site]({SITE_URL})  •  [Suporte]({SUPPORT_URL})"
        ),
        color=WHITE_COLOR,
        timestamp=discord.utils.utcnow(),
    )

    avatar_url = _get_avatar_url(bot, guild)
    if avatar_url:
        e.set_thumbnail(url=avatar_url)

    e.set_image(url=BANNER_URL)
    e.set_footer(text=guild.name if guild else "Bot", icon_url=icon)
    return e


def build_module_embed(
    bot: OrionBot,
    guild: discord.Guild | None,
    module_slug: str,
    member: discord.Member | discord.User | None = None,
) -> discord.Embed:
    icon = guild.icon.url if guild and guild.icon else None
    display = member.display_name if member else "Administrador"

    content = MODULE_EMBED_CONTENT.get(module_slug.lower())
    if content:
        titulo, descricao = content
    else:
        titulo = f"Painel de {humanize(module_slug)}"
        descricao = ""

    embed = discord.Embed(
        title=f"Ola, {display} — {titulo}",
        description=descricao,
        color=WHITE_COLOR,
        timestamp=discord.utils.utcnow(),
    )

    avatar_url = _get_avatar_url(bot, guild)
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)

    if BANNER_URL:
        embed.set_image(url=BANNER_URL)

    embed.set_footer(text=guild.name if guild else "Servidor", icon_url=icon)
    return embed


# ╔══════════════════════════════════════════════════════════════╗
# ║                              COG                             ║
# ╚══════════════════════════════════════════════════════════════╝

class CentralMenu(commands.Cog):
    def __init__(self, bot: OrionBot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="menu", description="Abre o painel central de configuracoes.")
    @app_commands.default_permissions(manage_guild=True)
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def menu(self, ctx: commands.Context[OrionBot]) -> None:
        embed = build_home_embed(self.bot, ctx.guild, ctx.author)
        view = MainMenuView(self.bot, ctx.author.id)
        await ctx.send(embed=embed, view=view)


async def setup(bot: OrionBot) -> None:
    await bot.add_cog(CentralMenu(bot))