"""Configuración común. Las rutas no dependen del directorio de trabajo."""
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
SETTINGS: dict[str, Any] = yaml.safe_load(
    (ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")
)
