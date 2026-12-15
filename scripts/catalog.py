"""Carga las fichas y recetas públicas del juego."""
import argparse
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from albion_analyst.data.db import connect
from albion_analyst.game.catalog import load_catalog, resolve


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="Descargar de nuevo los datos.")
    args = parser.parse_args()
    try:
        with closing(connect()) as conn:
            count = load_catalog(conn, refresh=args.refresh)
            recipes = conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
            print(f"Catalogo local: {count} objetos, {recipes} recetas.")
            print("Prueba T4.3:", resolve(conn, "chaqueta de mercenario T4.3", limit=1))
        return 0
    except Exception as exc:
        print(f"No se pudo cargar el catalogo: {exc}".encode("ascii", "replace").decode(),
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
