"""Comparación de lotes independientes, sin suponer ejecución garantizada."""
import json
import math
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from itertools import product
from typing import Literal

from albion_analyst.game.crafting_math import (
    RULES, Sale, efficiency, focus_cost, production_bonus, return_rate, sale, station_fee,
)
from albion_analyst.game.quotes import Book, Quote, read_book
from albion_analyst.profile.model import Profile

ASK = "sell_price_min"
BID = "buy_price_max"
FAMILIES = {
    "leather": {"leather", "hide"}, "cloth": {"cloth", "fiber"},
    "metalbar": {"metalbar", "ore"}, "planks": {"planks", "wood"},
    "stoneblock": {"stoneblock", "rock"},
}


@dataclass(frozen=True)
class Options:
    """Límites de una comparación. El presupuesto nunca amplía el del perfil."""
    budget: int | None = None
    max_units: int = 100
    family: str | None = None
    item_id: str | None = None
    process: str | None = None
    origin: str | None = None
    destination: str | None = None
    mode: Literal["all", "production", "transport"] = "all"
    listed: bool = False
    station_rates: dict[str, float] = field(default_factory=dict)
    work_minutes: float = RULES["work_minutes"]
    trip_minutes: float = RULES["trip_minutes"]
    focus_mode: Literal["both", "yes", "no"] = "both"

    def __post_init__(self) -> None:
        if self.family and self.family not in FAMILIES:
            raise ValueError("Material desconocido.")
        if self.budget is not None and self.budget < 0:
            raise ValueError("Presupuesto inválido.")
        if self.work_minutes <= 0 or self.trip_minutes <= 0 or self.max_units < 1:
            raise ValueError("Los tiempos y las unidades deben ser positivos.")
        if any(rate < 0 or not math.isfinite(rate) for rate in self.station_rates.values()):
            raise ValueError("Tarifa de estación inválida.")


@dataclass(frozen=True)
class Recipe:
    item: str
    kind: str
    category: str
    ingredients: dict[str, int]
    units: int
    base_focus: float


@dataclass(frozen=True)
class Plan:
    recipe: Recipe
    name: str
    origin: str
    factory: str | None
    destination: str
    batches: int
    inputs: dict[str, Quote]
    output: Quote
    listed: bool
    bonus: float
    returned: float
    focus: int
    efficiency: int
    materials: int
    item_value: float
    station_rate: float
    station: int
    revenue: Sale
    upfront: int
    net: float
    margin_pct: float
    kg: float
    peak_kg: float
    minutes: float
    per_hour: float
    per_focus: float | None
    per_kg: float | None
    liquidity: float | None
    age_hours: float
    danger: bool
    risk_reserve: float
    age_reserve: float
    adjusted: float
    down5: float
    down10: float
    issues: tuple[str, ...]

    @property
    def quantity(self) -> int:
        return self.batches * self.recipe.units

    @property
    def cash_change(self) -> int:
        """Variación de plata al vender el producto y conservar los materiales devueltos."""
        return self.revenue.net - self.materials - self.station


@dataclass
class Comparison:
    top: list[Plan]
    alternatives: list[Plan]
    excluded: dict[str, int]
    observations: dict[str, int]


def _catalog(conn: sqlite3.Connection, book: Book, options: Options) -> tuple[dict, list[Recipe]]:
    """Solo propone recetas con un producto observado. El transporte incluye materias primas."""
    items = {r["item_id"]: r for r in conn.execute("SELECT * FROM items")}
    available = {i for i, _, _ in book if i in items and (not options.item_id or i == options.item_id)}
    recipes = []
    ordinary = set()
    components: dict[str, set[str]] = {}
    for r in conn.execute("SELECT * FROM recipes ORDER BY product_id,kind"):
        ident = r["product_id"]
        ordinary.add(ident)
        if ident in available and r["kind"] == "craft":
            components[ident] = {items[i]["category"] for i in json.loads(r["ingredients"])}
        if ident not in available or options.mode == "transport":
            continue
        recipes.append(Recipe(ident, r["kind"], r["category"], json.loads(r["ingredients"]),
                              r["output_qty"], r["base_focus"] or 0))
    if options.mode != "production":
        materials = set().union(*FAMILIES.values())
        for ident in sorted(available):
            cat = items[ident]["category"]
            if ident in ordinary or cat in materials:
                recipes.append(Recipe(ident, "transport", cat, {ident: 1}, 1, 0))
    if options.family:
        wanted = FAMILIES[options.family]
        # Una mejora consume la pieza anterior. Para clasificarla por material
        # usamos su receta de fabricación, sin volver a cobrar los ingredientes.
        recipes = [r for r in recipes if r.category in wanted or (
            r.kind != "transport" and bool(components.get(r.item, set()) & wanted)
        ) or any(items[part]["category"] in wanted for part in r.ingredients)]
    if options.process:
        recipes = [r for r in recipes if r.kind.split(".")[0] == options.process]
    return items, recipes


def _route(origin: str, factory: str | None, destination: str) -> tuple[bool, bool, bool]:
    """Dos posibles trayectos. El mercado negro comparte ciudad con Caerleon."""
    end = "Caerleon" if destination == "Black Market" else destination
    middle = factory or origin
    inbound, outbound = origin != middle, middle != end
    danger = (inbound or outbound) and bool(
        {origin, middle, end}.intersection(RULES["risk"]["dangerous"])
    )
    return inbound, outbound, danger


def _plan(recipe: Recipe, items: dict, p: Profile, opt: Options, origin: str,
          factory: str | None, destination: str, inputs: dict[str, Quote],
          output: Quote, use_focus: bool) -> Plan | str:
    """Compara el máximo factible y los lotes cercanos al volumen diario."""
    item = items[recipe.item]
    kind = recipe.kind
    inbound, outbound, danger = _route(origin, factory, destination)
    if danger and not p.dangerous_routes:
        return "Ruta peligrosa excluida"
    if kind == "transport" and origin == destination:
        return "Sin cambio de mercado"
    if not item["weight"] or any(not items[i]["weight"] for i in inputs):
        return "Falta el peso"
    production = kind not in {"transport", "upgrade"}
    if production and item["item_value"] is None:
        return "Falta el valor para calcular la estación"
    value = item["item_value"] or 0
    size = recipe.units
    input_kg = sum(items[i]["weight"] * n for i, n in recipe.ingredients.items())
    output_kg = item["weight"] * size
    peak = max(input_kg, output_kg)
    transported = (input_kg if inbound else 0) + (output_kg if outbound else 0)
    cost = sum(q.price * recipe.ingredients[i] for i, q in inputs.items())
    rate = opt.station_rates.get(factory, RULES["station"]["default_rate"]) if production else 0
    budget = min(p.max_risk, p.capital, opt.budget if opt.budget is not None else p.capital)
    maximum = min(opt.max_units // size, math.floor(p.capacity_kg / peak + 1e-10), budget // cost)
    points = focus = 0
    if use_focus:
        skill = p.skills[recipe.category]
        points = efficiency(item["tier"], recipe.category, kind, skill.mastery,
                            skill.specialization, skill.extra_efficiency)
        focus = focus_cost(recipe.base_focus, points)
        if not focus:
            return "Sin coste de foco verificable"
        maximum = min(maximum, min(p.session_focus, p.daily_focus) // focus)
    if output.daily_volume is not None and p.min_liquidity > 0:
        maximum = min(maximum, math.floor(output.daily_volume / (p.min_liquidity * size)))

    def expenses(n: int) -> tuple[int, Sale, int]:
        fee = station_fee(item["tier"], value, rate, size * n) if production else 0
        income = sale(output.price, size * n, p.premium, opt.listed)
        return fee, income, cost * n + fee + income.listing

    # La comisión de publicación se paga al poner la orden. El impuesto se descuenta al vender.
    low, high = 0, maximum
    while low < high:
        mid = (low + high + 1) // 2
        if expenses(mid)[2] <= budget:
            low = mid
        else:
            high = mid - 1
    if not low:
        return "Lote inviable por capital, carga, liquidez o foco"
    bonus = production_bonus(factory or origin, recipe.category, kind, use_focus)
    volume = output.daily_volume
    age = max(q.age_hours for q in [*inputs.values(), output])
    risk = RULES["risk"]
    risk_rate = risk["reserve"][p.risk_tolerance] if danger else 0.0
    age_rate = risk["age_discount"] * age / p.max_age_hours

    def score(lots: int) -> tuple[bool, float, int]:
        fee, income, upfront = expenses(lots)
        used = cost * lots * (1 - return_rate(bonus)) + fee
        profit = income.net - used
        index = min(1.0, (volume or 0) / (lots * size))
        adjusted = profit - max(0.0, profit) * (1 - index) - upfront * (risk_rate + age_rate)
        enough = profit * 100 >= p.min_margin_pct * (used + income.listing)
        return enough, adjusted, lots

    sizes = {low}
    if volume and volume < low * size:
        # A partir del volumen diario aumenta el capital expuesto, pero no la liquidez.
        sizes.update({max(1, math.floor(volume / size)), math.ceil(volume / size)})
    n = max(sizes, key=score)
    fee, income, upfront = expenses(n)
    returned = cost * n * return_rate(bonus)
    consumed = cost * n - returned + fee
    net = income.net - consumed
    margin = 100 * net / (consumed + income.listing)
    liquidity = min(1.0, volume / (n * size)) if volume is not None else None
    reserve = upfront * risk_rate
    age_reserve = upfront * age_rate
    adjusted = net - max(0.0, net) * (1 - (liquidity or 0)) - reserve - age_reserve
    minutes = opt.work_minutes + (inbound + outbound) * opt.trip_minutes
    issues = []
    if liquidity is None:
        issues.append("Sin volumen diario suficiente y reciente")
    if any(q.median_price is None for q in inputs.values()):
        issues.append("Sin mediana reciente para contrastar materiales")
    if margin < p.min_margin_pct:
        issues.append("Margen inferior al mínimo")
    if adjusted <= 0:
        issues.append("Beneficio ajustado no positivo")

    def stress(pct: int) -> float:
        price = output.price * (100 - pct) // 100
        return sale(price, size * n, p.premium, opt.listed).net - consumed

    return Plan(
        recipe=recipe, name=item["name_es"], origin=origin, factory=factory,
        destination=destination, batches=n, inputs=inputs, output=output, listed=opt.listed,
        bonus=bonus, returned=returned, focus=n * focus, efficiency=points, materials=n * cost,
        item_value=value, station_rate=rate, station=fee, revenue=income, upfront=upfront,
        net=net, margin_pct=margin, kg=transported * n, peak_kg=peak * n, minutes=minutes,
        per_hour=net * 60 / minutes, per_focus=net / (n * focus) if focus else None,
        per_kg=net / (n * transported) if transported else None, liquidity=liquidity,
        age_hours=age, danger=danger, risk_reserve=reserve, age_reserve=age_reserve,
        adjusted=adjusted, down5=stress(5), down10=stress(10), issues=tuple(issues),
    )


def optimize(conn: sqlite3.Connection, profile: Profile, options: Options,
             book: Book | None = None) -> Comparison:
    """Ordena la mejor ruta de cada producto y proceso, conservando descartes explicables."""
    observations = {}
    if book is None:
        book, observations = read_book(conn, profile.max_age_hours)
    items, recipes = _catalog(conn, book, options)
    extra = ["Brecilien"] if profile.brecilien else []
    origins = profile.buy_cities + extra
    factories = profile.craft_cities + extra
    destinations = profile.sell_cities + extra
    if profile.black_market:
        destinations.append("Black Market")
    if options.origin:
        origins = [c for c in origins if c == options.origin]
    if options.destination:
        destinations = [c for c in destinations if c == options.destination]
    rejected = Counter()
    best: dict[tuple[str, str, bool], Plan] = {}
    for recipe in recipes:
        if recipe.kind != "transport" and recipe.category not in profile.skills:
            rejected["Categoría sin configurar"] += 1
            continue
        places = [None] if recipe.kind == "transport" else factories
        for origin, destination in product(origins, destinations):
            if destination == "Black Market" and (
                recipe.category in set().union(*FAMILIES.values()) or options.listed
            ):
                continue
            inputs = {i: book[i, origin, ASK] for i in recipe.ingredients if (i, origin, ASK) in book}
            output = book.get((recipe.item, destination, ASK if options.listed else BID))
            if len(inputs) != len(recipe.ingredients) or not output:
                rejected["Faltan precios utilizables en la ruta"] += 1
                continue
            modes = [False]
            if recipe.kind not in {"transport", "upgrade"}:
                modes = [value for value in (False, True) if options.focus_mode in (
                    "both", "yes" if value else "no"
                ) and (not value or min(profile.daily_focus, profile.session_focus) > 0)]
                if not modes:
                    rejected["Sin foco disponible en el perfil"] += 1
            for factory, use_focus in product(places, modes):
                plan = _plan(recipe, items, profile, options, origin, factory, destination,
                             inputs, output, use_focus)
                if isinstance(plan, str):
                    rejected[plan] += 1
                    continue
                key = recipe.item, recipe.kind, bool(plan.issues)
                old = best.get(key)
                if old is None or (plan.adjusted, -plan.minutes, -plan.focus) > (
                    old.adjusted, -old.minutes, -old.focus
                ):
                    best[key] = plan
    ranked = sorted(best.values(), key=lambda plan: plan.adjusted, reverse=True)
    return Comparison([p for p in ranked if not p.issues][:10],
                      [p for p in ranked if p.issues][:10], dict(rejected), observations)
