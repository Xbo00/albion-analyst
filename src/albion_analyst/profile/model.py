"""Modelo del perfil que usan la interfaz y los cálculos de mercado."""
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from albion_analyst.config import SETTINGS

CATEGORIES: dict[str, str] = SETTINGS["categories"]
CITIES = [c for c in SETTINGS["cities"] if c not in {"Black Market", "Brecilien"}]
DEFAULT_CITIES = [c for c in CITIES if c != "Caerleon"]
MAX_SILVER = 10**13


class Skill(BaseModel):
    """Niveles de la rama y eficiencia adicional aportada por otras ramas."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    mastery: int = Field(default=0, ge=0, le=100)
    specialization: int = Field(default=0, ge=0, le=100)
    extra_efficiency: int = Field(default=0, ge=0, le=40_000)


class Profile(BaseModel):
    """Datos exportables del jugador. La credencial de Anthropic queda fuera."""

    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, allow_inf_nan=False,
        validate_default=True, hide_input_in_errors=True,
    )
    name: str = Field(default="Principal", min_length=1, max_length=60)
    premium: bool = False
    skills: dict[str, Skill] = Field(default_factory=dict)
    daily_focus: int = Field(default=0, ge=0, le=10_000)
    session_focus: int = Field(default=0, ge=0, le=30_000)
    capital: int = Field(default=100_000, ge=0, le=MAX_SILVER)
    max_risk: int = Field(
        default_factory=lambda data: min(50_000, data["capital"]), ge=0, le=MAX_SILVER
    )
    buy_cities: list[str] = Field(default_factory=DEFAULT_CITIES.copy, min_length=1)
    craft_cities: list[str] = Field(default_factory=DEFAULT_CITIES.copy, min_length=1)
    sell_cities: list[str] = Field(default_factory=DEFAULT_CITIES.copy, min_length=1)
    black_market: bool = False
    brecilien: bool = False
    mount: str = Field(default="", max_length=80)
    capacity_kg: float = Field(default=500.0, ge=0.01, le=1_000_000)
    dangerous_routes: bool = False
    risk_tolerance: Literal["bajo", "medio", "alto"] = "bajo"
    horizon_days: int = Field(default=7, ge=1, le=365)
    min_margin_pct: float = Field(default=5.0, ge=0, le=10_000)
    min_liquidity: float = Field(default=0.25, ge=0, le=1)
    max_age_hours: float = Field(default=24.0, ge=0.01, le=8760)
    model: str = Field(default="", max_length=128, pattern=r"^[a-zA-Z0-9._:/-]*$")

    @field_validator("name", "mount", "model")
    @classmethod
    def safe_text(cls, value: str) -> str:
        if not value.isprintable() or "sk-ant-" in value.lower():
            raise ValueError("Evita caracteres de control y claves en el perfil.")
        return value

    @field_validator("skills")
    @classmethod
    def complete_skills(cls, skills: dict[str, Skill]) -> dict[str, Skill]:
        """También completa categorías añadidas después de exportar un perfil."""
        if skills.keys() - CATEGORIES.keys():
            raise ValueError("Hay categorías que no figuran en la configuración.")
        return {key: skills.get(key, Skill()) for key in CATEGORIES}

    @field_validator("buy_cities", "craft_cities", "sell_cities")
    @classmethod
    def valid_cities(cls, cities: list[str]) -> list[str]:
        if len(set(cities)) != len(cities) or set(cities).difference(CITIES):
            raise ValueError("Elige ciudades válidas sin repetirlas. Activa los mercados especiales aparte.")
        return cities

    @model_validator(mode="after")
    def check_capital(self) -> Self:
        if self.max_risk > self.capital:
            raise ValueError("El riesgo por operación no puede superar el capital disponible.")
        return self
