"""Entrenamiento y simulación reproducibles desde la consola de Windows."""
import argparse
import json
import sqlite3
import sys
import unicodedata
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from albion_analyst.analytics.gold_features import read_gold
from albion_analyst.analytics.gold_model import analyze
from albion_analyst.config import DATA, SETTINGS
from albion_analyst.data.db import connect
from albion_analyst.profile.storage import get_active


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Reentrena y simula el oro de Europa con el perfil activo y los datos locales.",
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="help", help="Mostrar esta ayuda.")
    parser.add_argument("--horizon", type=int, metavar="DIAS", help="De 1 a 365. Por defecto, el perfil.")
    parser.add_argument("--target-pct", type=float, metavar="PORCENTAJE",
                        help="Subida objetivo en porcentaje (ejemplo 2.5). Por defecto, settings.yaml.")
    args = parser.parse_args(argv)
    if args.horizon is not None and not 1 <= args.horizon <= 365:
        parser.error("--horizon debe estar entre 1 y 365 dias.")
    if args.target_pct is not None and not 0 < args.target_pct <= 100:
        parser.error("--target-pct debe ser positivo y como maximo 100.")
    return args


def _save(report: dict, path: Path) -> None:
    """Reemplaza el informe solo tras cerrarlo y escribir JSON válido en el mismo disco."""
    handle = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temp = Path(handle.name)
    try:
        with handle:
            json.dump(report, handle, ensure_ascii=False, allow_nan=False, indent=2)
            handle.write("\n")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _interval(values: list[float | None]) -> str:
    lower, upper = values
    if lower is None or upper is None:
        return "sin datos suficientes"
    return f"[{lower:+.2%}, {upper:+.2%}]"


def _summary(report: dict, backtest: bool) -> str:
    quality = report["quality"]
    label = "fiable" if quality["reliable"] else "limitada"
    lines = [
        f"Oro Europa | {report['as_of']} UTC | {report['price']:g} plata por unidad",
        f"Calidad {label}. Antiguedad {quality['age']:.1f} h. Cobertura {quality['coverage']:.1%}.",
        f"Horizonte {report['horizon']} dias. Objetivo de subida superior al {report['target']:.2%}.",
    ]
    validation = report["validation"]
    simulation = report["simulation"]
    if validation:
        verdict = "supera las referencias" if validation["wins"] else "sin ventaja demostrada"
        lines.append(f"Candidato {validation['candidate']} | {verdict}.")
        if not backtest:
            lines.append("Perdidas fuera de muestra (menor es mejor)")
            for stage, metrics in validation["metrics"].items():
                lines.append(stage.capitalize())
                for name, result in metrics.items():
                    lines.append(f"  {name} | Brier {result['brier']:.6f} | Pinball {result['pinball']:.6f}")
    if backtest and simulation:
        lines.append(f"Simulacion tras costes en {simulation['periods']} periodos completos")
        for key, name in (("strategy", "Estrategia"), ("hold", "Mantener oro"), ("cash", "No operar")):
            result = simulation[key]
            lines.append(f"  {name} | retorno {result['return']:+.2%} | caida maxima {result['drawdown']:.2%}"
                         f" | operaciones {result['trades']} | IC 95 % {_interval(result['ci'])}")
        lines.append(f"Diferencia frente a mantener oro (IC 95 %) {_interval(simulation['excess_hold_ci'])}")
    lines.append(f"Decision del analista | {report['action']}")
    lines.extend(f"- {reason}" for reason in report["reasons"])
    lines.append(f"Informe local actualizado en {Path(DATA.name) / 'gold_report.json'}")
    return unicodedata.normalize("NFKD", "\n".join(lines)).encode("ascii", "ignore").decode("ascii")


def cli(*, backtest: bool, argv: list[str] | None = None) -> int:
    """Ambos comandos regeneran el mismo informe. Solo cambia el resumen de consola."""
    args = _arguments(argv)
    target = None if args.target_pct is None else args.target_pct / 100
    now = datetime.now(UTC)
    try:
        with closing(connect()) as conn:
            profile = get_active(conn)
            raw = read_gold(conn, now)
    except (OSError, sqlite3.Error, RuntimeError, ValueError):
        # Los errores de validación pueden incluir campos privados del perfil.
        print("No se pudieron leer la base local y el perfil activo. Revisa Mi perfil.", file=sys.stderr)
        return 1
    if raw.empty:
        script = Path("scripts") / "backfill.py"
        days = SETTINGS["gold"]["download_days"]
        print(f"Falta historial de oro. Ejecuta python {script} --gold-only --days {days}", file=sys.stderr)
        return 1
    try:
        report = analyze(raw, profile, horizon=args.horizon, target=target, now=now)
        report["generated_at"] = now.isoformat()
        _save(report, DATA / "gold_report.json")
    except (ValueError, ArithmeticError, TypeError):
        print("Analisis incompleto. Revisa los precios de oro y los parametros de settings.yaml.", file=sys.stderr)
        return 1
    except OSError:
        print("No se pudo guardar gold_report.json. Revisa los permisos de la carpeta data.", file=sys.stderr)
        return 1
    print(_summary(report, backtest))
    return 0
