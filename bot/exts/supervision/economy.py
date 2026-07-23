from __future__ import annotations

from discord.ext import commands

# ---------------------------------------------------------------------------
# Modulo de saldo (economia) do servidor.
#
# Este cog cria o `bot.economy`, consumido pela Loja de VIP (config_vip.py)
# atraves de:
#   - economy.get_balance(guild_id, user_id)
#   - economy.add_balance(guild_id, user_id, cents)      (credito)
#   - economy.remove_balance(guild_id, user_id, cents)   (debito, usado nas compras)
#
# Antes deste modulo, `bot.economy` nao existia. Como as funcoes auxiliares
# em config_vip.py (`_credit_saldo` / `_debit_saldo`) engolem excecoes com
# `except Exception: pass`, a conversao "funcionava" (mostrava mensagem de
# sucesso) mas nao guardava nada, e a compra em seguida sempre lia saldo 0.
# ---------------------------------------------------------------------------

SECTION = "economy_data"


def _get_user_entry(section_cfg: dict, user_id: int) -> dict:
    users = section_cfg.setdefault("users", {})
    return users.setdefault(str(user_id), {"balance_cents": 0})


async def _save(bot, guild_id: int, full_config: dict) -> None:
    """Mesmo padrao de salvamento usado em points.py / config_vip.py, para
    ser compativel com diferentes assinaturas de bot.save_guild_config."""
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


class EconomyManager:
    """API acessada via `bot.economy`."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def get_balance(self, guild_id: int, user_id: int) -> int:
        """Retorna o saldo do usuario, em centavos."""
        full_config = self.bot.get_guild_config(guild_id)
        section_cfg = full_config.get(SECTION, {})
        entry = section_cfg.get("users", {}).get(str(user_id), {})
        return entry.get("balance_cents", 0)

    async def add_balance(self, guild_id: int, user_id: int, cents: int) -> int:
        """Credita (ou debita, se cents for negativo) e retorna o novo saldo."""
        full_config = self.bot.get_guild_config(guild_id)
        section_cfg = full_config.setdefault(SECTION, {})
        entry = _get_user_entry(section_cfg, user_id)
        novo_saldo = max(entry.get("balance_cents", 0) + cents, 0)
        entry["balance_cents"] = novo_saldo
        await _save(self.bot, guild_id, full_config)
        return novo_saldo

    async def remove_balance(self, guild_id: int, user_id: int, cents: int) -> bool:
        """Debita 'cents' do saldo. Retorna False se o saldo for insuficiente
        (nao debita nada nesse caso), True se debitou com sucesso.

        Este e o metodo que `_debit_saldo` (config_vip.py) procura primeiro
        ao processar uma compra na loja."""
        full_config = self.bot.get_guild_config(guild_id)
        section_cfg = full_config.setdefault(SECTION, {})
        entry = _get_user_entry(section_cfg, user_id)
        saldo_atual = entry.get("balance_cents", 0)
        if saldo_atual < cents:
            return False
        entry["balance_cents"] = saldo_atual - cents
        await _save(self.bot, guild_id, full_config)
        return True


class EconomyCog(commands.Cog):
    """Apenas registra o `bot.economy`; nao possui listeners proprios."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        if not hasattr(bot, "economy"):
            bot.economy = EconomyManager(bot)
        self.economy: EconomyManager = bot.economy


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(EconomyCog(bot))
