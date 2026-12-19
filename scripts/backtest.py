"""Reentrena y resume la simulación de oro fuera de muestra."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from albion_analyst.analytics.gold_cli import cli

if __name__ == "__main__":
    raise SystemExit(cli(backtest=True))
