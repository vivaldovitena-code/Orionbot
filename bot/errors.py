from __future__ import annotations


class OrionBotError(Exception):
    """Erro base do OrionBot."""


class LockedResource(OrionBotError):
    """Recurso em uso por outra operacao."""


class InvalidInfraction(OrionBotError):
    """Infracao invalida ou inconsistente."""


class ConfigurationError(OrionBotError):
    """Configuracao invalida."""
