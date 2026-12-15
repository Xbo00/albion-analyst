"""Muestras reducidas con las dos formas reales de las listas XML de ao-bin-dumps."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

from albion_analyst.data.db import connect
from albion_analyst.game import catalog

CHAQUETA = "T4_ARMOR_LEATHER_SET1"
CUERO = "T4_LEATHER_LEVEL3@3"


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    """Simula el servidor de archivos sin compartir caché con una instalación real."""
    names = {
        "T3_LEATHER": "Cuero grueso",
        "T4_HIDE_LEVEL3@3": "Piel media excepcional",
        CUERO: "Cuero trabajado excepcional",
        "T4_LEATHER": "Cuero trabajado",
        "T4_RELIC": "Reliquia",
        CHAQUETA: "Chaqueta de mercenario del iniciado",
        CHAQUETA + "@2": "Chaqueta de mercenario del iniciado",
        CHAQUETA + "@3": "Chaqueta de mercenario del iniciado",
        "T4_ARMOR_LEATHER_MORGANA": "Chaqueta de acechador del iniciado",
    }
    labels = [{"UniqueName": key, "LocalizedNames": {"ES-ES": name}} for key, name in names.items()]
    source = {"items": {
        "@xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
        "simpleitem": [
            {"@uniquename": "T3_LEATHER", "@tier": "3"},
            {"@uniquename": "T4_HIDE_LEVEL3", "@enchantmentlevel": "3", "@tier": "4"},
            {"@uniquename": "T4_LEATHER", "@tier": "4", "@itemvalue": "16"},
            {"@uniquename": "T4_RELIC", "@tier": "4"},
            {
                "@uniquename": "T4_LEATHER_LEVEL3", "@tier": "4", "@enchantmentlevel": "3",
                "@weight": "0.51", "@itemvalue": "128",
                "craftingrequirements": [
                    {"@craftingfocus": "287", "craftresource": [
                        {"@uniquename": "T4_HIDE_LEVEL3", "@enchantmentlevel": "3", "@count": "2"},
                        {"@uniquename": "T3_LEATHER", "@count": "1"},
                    ]},
                    {"@craftingfocus": "287", "craftresource": [
                        {"@uniquename": "T1_FACTION_STEPPE_TOKEN_1", "@count": "1"},
                    ]},
                ],
            },
        ],
        "equipmentitem": [
            {
                "@uniquename": CHAQUETA, "@tier": "4", "@weight": "3.4",
                "@craftingcategory": "leather_armor",
                "craftingrequirements": {"@craftingfocus": "858", "craftresource": {
                    "@uniquename": "T4_LEATHER", "@count": "16",
                }},
                "enchantments": {"enchantment": [
                    {"@enchantmentlevel": "2"},
                    {
                        "@enchantmentlevel": "3",
                        "craftingrequirements": {"@craftingfocus": "4596", "craftresource": {
                            "@uniquename": "T4_LEATHER_LEVEL3", "@count": "16", "@enchantmentlevel": "3",
                        }},
                        "upgraderequirements": {"upgraderesource": {
                            "@uniquename": "T4_RELIC", "@count": "192",
                        }},
                    },
                ]},
            },
            {
                "@uniquename": "T4_ARMOR_LEATHER_MORGANA", "@tier": "4",
                "@craftingcategory": "leather_armor",
                "craftingrequirements": {"@craftingfocus": "858", "craftresource": [
                    {"@uniquename": "T4_LEATHER", "@count": "16"},
                    {"@uniquename": "T4_ARTEFACT_ARMOR_LEATHER_MORGANA", "@count": "1"},
                ]},
            },
        ],
    }}
    monkeypatch.setattr(catalog, "DATA", tmp_path)
    monkeypatch.setitem(catalog.SETTINGS["catalog"], "overrides", {})
    mocked = Mock(side_effect=[
        Mock(content=json.dumps(body).encode("utf-8")) for body in (labels, source)
    ])
    monkeypatch.setattr(requests.Session, "get", mocked)
    with closing(connect(tmp_path / "catalog.sqlite3")) as conn:
        assert catalog.load_catalog(conn) == len(names)
        assert catalog.load_catalog(conn) == len(names)
        assert mocked.call_count == 2
        yield conn


def test_recetas_de_fabricacion_y_mejora(db: sqlite3.Connection) -> None:
    rows = db.execute("SELECT * FROM recipes").fetchall()
    assert len(rows) == 4  # Sin artefactos, duplicados ni alternativas con fichas.
    ingredients = {(r["product_id"], r["kind"]): json.loads(r["ingredients"]) for r in rows}
    assert ingredients[CUERO, "refine"] == {"T4_HIDE_LEVEL3@3": 2, "T3_LEATHER": 1}
    assert ingredients[CHAQUETA + "@3", "craft"] == {CUERO: 16}
    assert ingredients[CHAQUETA + "@3", "upgrade"] == {CHAQUETA + "@2": 1, "T4_RELIC": 192}
    item = db.execute("SELECT * FROM items WHERE item_id=?", (CHAQUETA + "@3",)).fetchone()
    assert item["weight"] == 3.4
    assert item["item_value"] == 2048


def test_nombres_ambiguos_y_errores(db: sqlite3.Connection) -> None:
    assert catalog.resolve(db, "CHAQUETA de mercenario T4.3") == [CHAQUETA + "@3"]
    assert catalog.resolve(db, "T4.3 chaqeta mercenario")[0] == CHAQUETA + "@3"
    assert catalog.resolve(db, "T4.0 chaqueta de mercenario") == [CHAQUETA]
    assert catalog.resolve(db, "Cuero refinado T4.3") == [CUERO]
    assert catalog.resolve(db, CUERO.lower()) == [CUERO]
    assert len(catalog.resolve(db, "chaqueta de mercenario")) == 3
    assert len(catalog.resolve(db, "chaqueta T4", limit=1)) == 1
    assert catalog.resolve(db, "Cuero T4.5") == []
    assert catalog.resolve(db, "Cuero T4.3 T3") == []
    assert catalog.resolve(db, "") == []


def test_parche_y_validacion_previa(db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    patch = {"weight": 4.0, "recipes": {"craft": {"ingredients": {"T4_LEATHER": 15}}}}
    monkeypatch.setitem(catalog.SETTINGS["catalog"], "overrides", {CHAQUETA: patch})
    catalog.load_catalog(db)
    patch["weight"] = -1
    with pytest.raises(ValueError):
        catalog.load_catalog(db)
    item = db.execute("SELECT * FROM items WHERE item_id=?", (CHAQUETA,)).fetchone()
    assert item["weight"] == 4.0
    assert item["item_value"] == 240


def test_fallo_de_actualizacion_no_pierde_cache(
    db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(requests.Session, "get", Mock(side_effect=requests.Timeout()))
    with pytest.raises(requests.Timeout):
        catalog.load_catalog(db, refresh=True)
    assert catalog.resolve(db, "Cuero refinado T4.3") == [CUERO]
    assert catalog.load_catalog(db) == 9


def test_roca_encantada_produce_varios_bloques() -> None:
    variant = {"craftingrequirements": {
        "@craftingfocus": "54", "@amountcrafted": "8",
        "craftresource": [
            {"@uniquename": "T4_ROCK_LEVEL3", "@enchantmentlevel": "3", "@count": "2"},
            {"@uniquename": "T3_STONEBLOCK", "@count": "8"},
        ],
    }}
    recipe = catalog._recipes("T4_STONEBLOCK", 0, variant, refining=True)["refine.3"]
    assert recipe.output_qty == 8
    assert recipe.ingredients == {"T4_ROCK_LEVEL3@3": 2, "T3_STONEBLOCK": 8}
