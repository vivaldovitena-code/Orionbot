"""
bot/utils/panela_db.py

Camada de persistência do sistema de Panela.

Segue o mesmo padrão usado no restante do OrionBot (configurações salvas em
JSON dentro de `data/`, ver `data/guild_config.json` no README do projeto).

Estrutura do arquivo data/panela_db.json:

{
    "<guild_id>": {
        "categories": {
            "<category_key>": {
                "button_name": "Lady" | null,
                "emoji": "🎀" | null,
                "role_id": 123456789 | null
            },
            ...
        },
        "limits": {
            "<category_key>": {
                "<owner_role_id>": <limit_amount:int>,
                ...
            },
            ...
        },
        "owners": {
            "<category_key>": {
                "<owner_id>": [<member_id>, <member_id>, ...],
                ...
            },
            ...
        }
    },
    ...
}

Todas as funções públicas recebem `guild_id` (int) como primeiro argumento e
fazem load/save do JSON a cada chamada. Para um bot deste porte isso é
suficiente; se precisar de mais performance no futuro, dá pra cachear em
memória e só persistir no final do callback.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Configuração de caminho / lock
# ---------------------------------------------------------------------------

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
DB_PATH = DATA_DIR / "panela_db.json"

_lock = threading.Lock()

DEFAULT_CATEGORIES = ["lady", "Antiban", "Opcional"]


# ---------------------------------------------------------------------------
# Dataclasses (somente leitura, retornadas pelas funções públicas)
# ---------------------------------------------------------------------------

@dataclass
class CategoryRecord:
    guild_id: int
    category_key: str
    button_name: Optional[str] = None
    emoji: Optional[str] = None
    role_id: Optional[int] = None


@dataclass
class LimitRecord:
    guild_id: int
    category_key: str
    owner_role_id: int
    limit_amount: int


@dataclass
class OwnerRecord:
    guild_id: int
    owner_id: int
    categories: list[str] = field(default_factory=list)
    total_members: int = 0


# ---------------------------------------------------------------------------
# Load / Save
# ---------------------------------------------------------------------------

def _load() -> dict:
    if not DB_PATH.exists():
        return {}
    try:
        with DB_PATH.open("r", encoding="utf-8") as fp:
            return json.load(fp)
    except (json.JSONDecodeError, OSError):
        return {}


def _save(data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = DB_PATH.with_suffix(".json.tmp")
    with tmp_path.open("w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, indent=2)
    tmp_path.replace(DB_PATH)


def _guild_bucket(data: dict, guild_id: int) -> dict:
    key = str(guild_id)
    if key not in data:
        data[key] = {"categories": {}, "limits": {}, "owners": {}}
    bucket = data[key]
    bucket.setdefault("categories", {})
    bucket.setdefault("limits", {})
    bucket.setdefault("owners", {})
    return bucket


# ---------------------------------------------------------------------------
# Categorias
# ---------------------------------------------------------------------------

def ensure_default_categories(guild_id: int) -> None:
    """Garante que as categorias padrão (lady, Antiban, Opcional) existam."""
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        changed = False
        for key in DEFAULT_CATEGORIES:
            if key not in bucket["categories"]:
                bucket["categories"][key] = {
                    "button_name": None,
                    "emoji": None,
                    "role_id": None,
                }
                changed = True
        if changed:
            _save(data)


def list_categories(guild_id: int) -> list[CategoryRecord]:
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        return [
            CategoryRecord(
                guild_id=guild_id,
                category_key=key,
                button_name=info.get("button_name"),
                emoji=info.get("emoji"),
                role_id=info.get("role_id"),
            )
            for key, info in bucket["categories"].items()
        ]


def get_category(guild_id: int, category_key: str) -> Optional[CategoryRecord]:
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        info = bucket["categories"].get(category_key)
        if info is None:
            return None
        return CategoryRecord(
            guild_id=guild_id,
            category_key=category_key,
            button_name=info.get("button_name"),
            emoji=info.get("emoji"),
            role_id=info.get("role_id"),
        )


def add_category(guild_id: int, category_key: str) -> CategoryRecord:
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        if category_key not in bucket["categories"]:
            bucket["categories"][category_key] = {
                "button_name": None,
                "emoji": None,
                "role_id": None,
            }
            _save(data)
        info = bucket["categories"][category_key]
        return CategoryRecord(
            guild_id=guild_id,
            category_key=category_key,
            button_name=info.get("button_name"),
            emoji=info.get("emoji"),
            role_id=info.get("role_id"),
        )


def update_category(
    guild_id: int,
    category_key: str,
    *,
    button_name: Optional[str] = None,
    emoji: Optional[str] = None,
    role_id: Optional[int] = None,
) -> CategoryRecord:
    """Atualiza apenas os campos explicitamente passados (não-None)."""
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        info = bucket["categories"].setdefault(
            category_key, {"button_name": None, "emoji": None, "role_id": None}
        )
        if button_name is not None:
            info["button_name"] = button_name
        if emoji is not None:
            info["emoji"] = emoji
        if role_id is not None:
            info["role_id"] = role_id
        _save(data)
        return CategoryRecord(
            guild_id=guild_id,
            category_key=category_key,
            button_name=info.get("button_name"),
            emoji=info.get("emoji"),
            role_id=info.get("role_id"),
        )


# ---------------------------------------------------------------------------
# Limites por cargo
# ---------------------------------------------------------------------------

def list_limits(guild_id: int, category_key: str) -> list[LimitRecord]:
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        limits = bucket["limits"].get(category_key, {})
        return [
            LimitRecord(
                guild_id=guild_id,
                category_key=category_key,
                owner_role_id=int(role_id),
                limit_amount=int(amount),
            )
            for role_id, amount in limits.items()
        ]


def get_limit(guild_id: int, category_key: str, owner_role_id: int) -> Optional[int]:
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        limits = bucket["limits"].get(category_key, {})
        value = limits.get(str(owner_role_id))
        return int(value) if value is not None else None


def set_limit(guild_id: int, category_key: str, owner_role_id: int, amount: int) -> None:
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        limits = bucket["limits"].setdefault(category_key, {})
        limits[str(owner_role_id)] = int(amount)
        _save(data)


def remove_limit(guild_id: int, category_key: str, owner_role_id: int) -> None:
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        limits = bucket["limits"].get(category_key, {})
        limits.pop(str(owner_role_id), None)
        _save(data)


# ---------------------------------------------------------------------------
# Owners (membros comuns que usam !panela para gerenciar suas vagas)
# ---------------------------------------------------------------------------

def list_owners(guild_id: int) -> list[OwnerRecord]:
    """Lista todos os owners (de qualquer categoria) com totais agregados."""
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        aggregated: dict[int, OwnerRecord] = {}

        for category_key, owners in bucket["owners"].items():
            for owner_id_str, members in owners.items():
                owner_id = int(owner_id_str)
                record = aggregated.setdefault(
                    owner_id,
                    OwnerRecord(guild_id=guild_id, owner_id=owner_id, categories=[], total_members=0),
                )
                record.categories.append(category_key)
                record.total_members += len(members)

        return sorted(aggregated.values(), key=lambda r: r.owner_id)


def get_owner_records(guild_id: int, owner_id: int) -> list[tuple[str, list[int]]]:
    """Retorna [(category_key, [member_id, ...]), ...] para um owner específico."""
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        result: list[tuple[str, list[int]]] = []
        owner_key = str(owner_id)
        for category_key, owners in bucket["owners"].items():
            members = owners.get(owner_key)
            if members:
                result.append((category_key, [int(m) for m in members]))
        return result


def add_member(guild_id: int, category_key: str, owner_id: int, member_id: int) -> bool:
    """Adiciona um membro à panela do owner, respeitando o limite do cargo.

    Retorna True se adicionado, False se não houver vagas (chamador deve
    checar o limite antes, usando get_limit, caso queira validar por cargo).
    """
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        owners = bucket["owners"].setdefault(category_key, {})
        members = owners.setdefault(str(owner_id), [])
        if member_id in members:
            return False
        members.append(member_id)
        _save(data)
        return True


def remove_member(guild_id: int, category_key: str, owner_id: int, member_id: int) -> bool:
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        owners = bucket["owners"].get(category_key, {})
        members = owners.get(str(owner_id))
        if not members or member_id not in members:
            return False
        members.remove(member_id)
        if not members:
            owners.pop(str(owner_id), None)
        _save(data)
        return True


def remove_owner_completely(guild_id: int, owner_id: int) -> None:
    """Remove um owner (e todos os membros vinculados a ele) de todas as categorias."""
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        owner_key = str(owner_id)
        for owners in bucket["owners"].values():
            owners.pop(owner_key, None)
        _save(data)


# ---------------------------------------------------------------------------
# Reset
# ---------------------------------------------------------------------------

def reset_all(guild_id: int) -> None:
    """Apaga TODAS as categorias, limites e owners do servidor."""
    with _lock:
        data = _load()
        data[str(guild_id)] = {"categories": {}, "limits": {}, "owners": {}}
        _save(data)


def reset_category(guild_id: int, category_key: str) -> None:
    """Apaga uma categoria específica (config, limites e owners dela)."""
    with _lock:
        data = _load()
        bucket = _guild_bucket(data, guild_id)
        bucket["categories"].pop(category_key, None)
        bucket["limits"].pop(category_key, None)
        bucket["owners"].pop(category_key, None)
        _save(data)
