"""Catálogo de ao-bin-dumps, recetas ordinarias y búsqueda de objetos en español."""

from __future__ import annotations

import gzip
import json
import logging
import math
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from albion_analyst.config import DATA, SETTINGS

LOG = logging.getLogger(__name__)
Record = dict[str, Any]
REFINED = {"LEATHER", "CLOTH", "PLANKS", "METALBAR", "STONEBLOCK"}
RAW = {"HIDE", "FIBER", "WOOD", "ORE", "ROCK"}
MATERIAL = re.compile(r"T[2-8]_([A-Z]+)(?:_LEVEL[1-4])?")
TIER = re.compile(r"\b(?:t(?:ier)?\s*)?(\d+)(?:[.,](\d+))?\b", re.I)
ALIASES = {
    "leather": ("cuero", "cuero refinado"),
    "cloth": ("tela", "tela refinada"),
    "metalbar": ("metal", "lingote", "barra de metal"),
    "planks": ("tablas", "tablones", "madera refinada"),
    "stoneblock": ("bloque de piedra", "bloques", "piedra refinada"),
    "hide": ("piel", "pieles", "cuero en bruto"),
    "fiber": ("fibra", "fibras"),
    "wood": ("troncos", "madera"),
    "ore": ("mineral", "mena"),
    "rock": ("piedra", "roca"),
}


@dataclass
class _Item:
    name: str
    tier: int | None
    enchant: int
    category: str | None
    weight: float | None
    value: float | None


@dataclass
class _Recipe:
    ingredients: dict[str, int]
    output_qty: int
    base_focus: float


def _many(value: Any) -> list[Record]:
    """En las conversiones de XML, un único elemento no suele venir en lista."""
    if isinstance(value, dict):
        return [value]
    return value if isinstance(value, list) else []


def _fetch(path: str, refresh: bool) -> Any:
    """Guarda el original comprimido. Una descarga fallida conserva la copia anterior."""
    cache = DATA / "catalog" / (path.replace("/", "_") + ".gz")
    if not refresh and cache.is_file():
        try:
            with gzip.open(cache, "rt", encoding="utf-8-sig") as file:
                return json.load(file)
        except (OSError, EOFError, ValueError):
            LOG.warning("Cache ilegible, se volvera a descargar %s", path)
    url = SETTINGS["catalog"]["base_url"].rstrip("/") + "/" + path
    retry = Retry(total=3, backoff_factor=1, status_forcelist=(429, 500, 502, 503, 504))
    with requests.Session() as session:
        session.mount("https://", HTTPAdapter(max_retries=retry))
        response = session.get(url, timeout=(10, 90), headers={
            "User-Agent": SETTINGS["api"]["user_agent"],
            "Accept-Encoding": "gzip",
        })
        response.raise_for_status()
        data = json.loads(response.content.decode("utf-8-sig"))
    if path.startswith("formatted/"):
        valid = isinstance(data, list) and bool(data) and "UniqueName" in data[0]
    else:
        valid = isinstance(data, dict) and "simpleitem" in data.get("items", {})
    if not valid:
        raise ValueError(f"Formato inesperado del catalogo en {path}")
    cache.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=cache.parent, delete=False) as file:
        temp = Path(file.name)
    try:
        with gzip.open(temp, "wb", compresslevel=2) as file:
            file.write(response.content)
        temp.replace(cache)
    finally:
        temp.unlink(missing_ok=True)
    return data


def _identifier(name: str, level: int) -> str:
    """Los recursos ya incluyen _LEVELn, pero la API añade también @n."""
    return f"{name}@{level}" if level else name


def _number(value: Any) -> float | None:
    if value is None:
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError("Peso, valor y foco deben ser numeros no negativos")
    return number


def _family(name: str) -> str | None:
    match = MATERIAL.fullmatch(name)
    if match and match[1] in REFINED | RAW:
        return match[1]
    return None


def _recipes(base: str, level: int, variant: Record, refining: bool) -> dict[str, _Recipe]:
    """Solo acepta fabricación con materiales comunes, sin transmutación ni fichas."""
    recipes: dict[str, _Recipe] = {}
    allowed = REFINED | RAW if refining else REFINED
    for requirement in _many(variant.get("craftingrequirements")):
        parts = _many(requirement.get("craftresource"))
        if not parts or any(_family(p["@uniquename"]) not in allowed for p in parts):
            continue
        if int(requirement.get("@silver", 0)) or "@craftingfocus" not in requirement:
            continue
        ingredients = {
            _identifier(p["@uniquename"], int(p.get("@enchantmentlevel", 0))): int(p["@count"])
            for p in parts
        }
        kind = "refine" if refining else "craft"
        # La roca encantada aumenta la cantidad de bloques, no su encantamiento.
        if base.endswith("_STONEBLOCK"):
            rock = max(int(p.get("@enchantmentlevel", 0)) for p in parts)
            if rock:
                kind = f"refine.{rock}"
        recipes[kind] = _Recipe(
            ingredients, int(requirement.get("@amountcrafted", 1)),
            float(requirement["@craftingfocus"]),
        )
    upgrades = variant.get("upgraderequirements", {})
    parts = _many(upgrades.get("upgraderesource"))
    if "craft" in recipes and level and parts and not int(upgrades.get("@silver", 0)):
        if all(re.fullmatch(r"T[4-8]_(RUNE|SOUL|RELIC)", p["@uniquename"]) for p in parts):
            inputs = {_identifier(base, level - 1): 1}
            inputs.update({p["@uniquename"]: int(p["@count"]) for p in parts})
            recipes["upgrade"] = _Recipe(inputs, 1, 0)
    return recipes


def _parse(names: list[Record], source: Record) -> tuple[
    dict[str, _Item], dict[tuple[str, str], _Recipe]
]:
    """Une las variantes del volcado técnico con los identificadores públicos."""
    labels = {}
    for record in names:
        localized = record.get("LocalizedNames") or {}
        key = record["UniqueName"]
        if localized.get("ES-ES") and "_PROTOTYPE" not in key:
            labels[key] = localized["ES-ES"]
    items: dict[str, _Item] = {}
    recipes: dict[tuple[str, str], _Recipe] = {}
    for group, records in source.items():
        for raw in _many(records):
            base = raw.get("@uniquename")
            excluded = any(raw.get(field) == "false" for field in ("@tradable", "@showinmarketplace"))
            if not base or excluded:
                continue
            tier = int(raw["@tier"]) if raw.get("@tier") else None
            family = _family(base)
            category = family.lower() if family else raw.get("@craftingcategory")
            variants = _many((raw.get("enchantments") or {}).get("enchantment"))
            for variant in [raw, *variants]:
                level = int(variant.get("@enchantmentlevel", 0))
                key = _identifier(base, level)
                if key not in labels:
                    continue
                items[key] = _Item(
                    labels[key], tier, level, category,
                    _number(variant.get("@weight", raw.get("@weight"))),
                    _number(variant.get("@itemvalue")),
                )
                if not category or not tier or tier < 3 or tier > 8 or level > 3:
                    continue
                ordinary = group in ("equipmentitem", "weapon") and category not in (
                    "tools", "gatherergear",
                )
                if family in REFINED or ordinary:
                    for kind, recipe in _recipes(base, level, variant, family in REFINED).items():
                        recipes[key, kind] = recipe
    return items, recipes


def _prepare(items: dict[str, _Item], recipes: dict[tuple[str, str], _Recipe]) -> None:
    """Aplica correcciones de parche y deriva el valor de equipo de sus materiales."""
    for key, patch in (SETTINGS["catalog"].get("overrides") or {}).items():
        if key not in items:
            raise ValueError(f"No se reconoce el objeto configurado {key}")
        item = items[key]
        item.weight = _number(patch.get("weight", item.weight))
        item.value = _number(patch.get("item_value", item.value))
        for kind, changes in patch.get("recipes", {}).items():
            if (key, kind) not in recipes:
                raise ValueError(f"No se reconoce la receta {key} {kind}")
            recipe = recipes[key, kind]
            recipe.ingredients = changes.get("ingredients", recipe.ingredients)
            recipe.output_qty = changes.get("output_qty", recipe.output_qty)
            recipe.base_focus = float(changes.get("base_focus", recipe.base_focus))
    for (key, kind), recipe in recipes.items():
        if not isinstance(recipe.ingredients, dict) or not recipe.ingredients:
            raise ValueError(f"Se necesita una lista de ingredientes con cantidades en {key} {kind}")
        if not recipe.ingredients.keys() <= items.keys():
            raise ValueError(f"Ingredientes ausentes o desconocidos en {key} {kind}")
        if any(type(n) is not int or n <= 0 for n in [recipe.output_qty, *recipe.ingredients.values()]):
            raise ValueError(f"Cantidad invalida en {key} {kind}")
        _number(recipe.base_focus)
        if kind == "craft" and items[key].value is None:
            total = 0.0
            for part, n in recipe.ingredients.items():
                cost = items[part].value
                if cost is None:
                    break
                total += cost * n
            else:
                items[key].value = total / recipe.output_qty


def load_catalog(conn: sqlite3.Connection, refresh: bool = False) -> int:
    """Actualiza el catálogo de forma atómica. Devuelve el número de fichas leídas."""
    names = _fetch("formatted/items.json", refresh)
    source = _fetch("items.json", refresh)["items"]
    items, recipes = _parse(names, source)
    if not items or not recipes:
        raise ValueError("Catalogo o recetas vacios. Comprueba la version de ao-bin-dumps")
    _prepare(items, recipes)
    with conn:
        conn.executemany(
            """INSERT INTO items (item_id,name_es,tier,enchant,category,weight,item_value)
               VALUES (?,?,?,?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET
               name_es=excluded.name_es, tier=excluded.tier, enchant=excluded.enchant,
               category=excluded.category, weight=excluded.weight, item_value=excluded.item_value""",
            ((key, i.name, i.tier, i.enchant, i.category, i.weight, i.value)
             for key, i in items.items()),
        )
        # Las fichas históricas se conservan. Una receta retirada no debe seguir activa.
        conn.execute("DELETE FROM recipes")
        conn.executemany(
            """INSERT INTO recipes (product_id,kind,category,ingredients,output_qty,base_focus)
               VALUES (?,?,?,?,?,?)""",
            ((key, kind, items[key].category, json.dumps(r.ingredients), r.output_qty, r.base_focus)
             for (key, kind), r in recipes.items()),
        )
    LOG.info("Catalogo actualizado con %d fichas y %d recetas", len(items), len(recipes))
    return len(items)


def _clean(text: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return " ".join(re.findall("[a-z0-9]+", ascii_name.lower()))


def resolve(conn: sqlite3.Connection, text: str, limit: int = 10) -> list[str]:
    """Devuelve candidatos para confirmar. Sin tier, no elige un nivel por el usuario."""
    text = text.strip()
    if not text or limit < 1:
        return []
    direct = conn.execute("SELECT item_id FROM items WHERE item_id=?", (text.upper(),)).fetchone()
    if direct:
        return [direct[0]]
    query = "SELECT item_id,name_es,category FROM items"
    params: tuple[int, ...] = ()
    tiers = TIER.findall(text)
    if len(tiers) > 1:
        return []
    if tiers:
        tier, level = tiers[0]
        if not re.fullmatch("[1-8]", tier) or not re.fullmatch("[0-4]?", level):
            return []
        query += " WHERE tier=? AND enchant=?"
        params = (int(tier), int(level or 0))
        text = TIER.sub(" ", text)
    needle = _clean(text)
    if not needle:
        return []
    ranked = []
    for item_id, name, category in conn.execute(query, params):
        title = _clean(name)
        short = re.sub(r" del (novato|obrero|iniciado|experto|maestro|gran maestro|anciano)$", "", title)
        if needle in (title, short) or needle in ALIASES.get(category, ()):
            score = 1.0
        elif needle in title:
            score = 0.85 + 0.1 * len(needle) / len(title)
        else:
            score = 0.9 * SequenceMatcher(None, needle, short).ratio()
        if score >= 0.64:
            ranked.append((-score, item_id))
    ranked.sort()
    if ranked and ranked[0][0] == -1.0:
        ranked = [pair for pair in ranked if pair[0] == -1.0]
    return [item_id for _, item_id in ranked[:limit]]
