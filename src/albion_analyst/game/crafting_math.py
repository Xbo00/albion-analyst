"""Operaciones económicas puras. Los importes de mercado se liquidan por lote."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from math import ceil

from albion_analyst.config import SETTINGS

RULES = SETTINGS["economy"]


def money_up(amount: int, rate: float) -> int:
    """Redondeo conservador del tributo de una sola operación."""
    return int((Decimal(amount) * Decimal(str(rate))).to_integral_value(rounding=ROUND_CEILING))


@dataclass(frozen=True)
class Sale:
    gross: int
    tax: int
    listing: int

    @property
    def net(self) -> int:
        return self.gross - self.tax - self.listing


def sale(price: int, quantity: int, premium: bool, listed: bool) -> Sale:
    """Venta instantánea o publicación al precio indicado."""
    if price < 0 or quantity <= 0:
        raise ValueError("Precio o cantidad no válidos.")
    rates = RULES["taxes"]
    gross = price * quantity
    return Sale(gross, money_up(gross, rates["premium" if premium else "normal"]),
                money_up(gross, rates["listing"]) if listed else 0)


def production_bonus(city: str, category: str, kind: str, focus: bool) -> float:
    """Suma los bonos aplicables antes de convertirlos en una tasa de retorno."""
    if kind in {"upgrade", "transport"}:
        return 0.0
    rules = RULES["production"]
    local = 0.0
    if category in rules["specialty"].get(city, []):
        local = rules["local_refine" if kind.startswith("refine") else "local_craft"]
    return rules["base"] + local + (rules["focus"] if focus else 0)


def return_rate(bonus: float) -> float:
    """Fracción esperada, no equivale a materiales ya recibidos."""
    if bonus < 0:
        raise ValueError("El bono de producción debe ser no negativo.")
    return 1 - 1 / (1 + bonus)


def efficiency(tier: int, category: str, kind: str, mastery: int,
               specialization: int, extra: int) -> int:
    """Aproximación por categoría. El extra recoge nodos cruzados del jugador."""
    rules = RULES["focus"]
    if tier < rules["min_tier"] or kind in {"transport", "upgrade"}:
        return 0
    per_level = rules["special"].get(category, rules["specialization"])
    common = 0 if kind.startswith("refine") else rules["mastery"] * mastery
    return per_level * specialization + common + extra


def focus_cost(base: float, points: int) -> int:
    """Redondeo superior por ejecución para no comprometer foco de más."""
    return ceil(base * 2 ** (-points / RULES["focus"]["half_cost"]))


def station_fee(tier: int, value: float, rate: float, units: int) -> int:
    """Tarifa por 100 de nutrición sobre el lote completo, sin descontar retornos."""
    rule = RULES["station"]
    if tier <= rule["exempt_through"]:
        return 0
    if min(value, rate, units) < 0:
        raise ValueError("Parámetros de estación negativos.")
    total = Decimal(str(value)) * units * Decimal(str(rule["nutrition"])) * Decimal(str(rate)) / 100
    return int(total.to_integral_value(rounding=ROUND_HALF_UP))
