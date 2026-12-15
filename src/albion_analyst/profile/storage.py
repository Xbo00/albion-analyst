"""Persistencia local de perfiles y gestión independiente de la credencial."""
import sqlite3
from codecs import BOM_UTF8
from pathlib import Path

from dotenv import dotenv_values, set_key, unset_key

from albion_analyst.config import ROOT
from albion_analyst.data.db import utc_now
from albion_analyst.profile.model import Profile

ENV_FILE = ROOT / ".env"
KEY_NAME = "ANTHROPIC_API_KEY"


def export_profile(profile: Profile) -> bytes:
    """Revalida incluso las colecciones que se hayan modificado en memoria."""
    valid = Profile.model_validate(profile.model_dump())
    return valid.model_dump_json(indent=2).encode("utf-8")


def import_profile(payload: bytes) -> Profile:
    """Valida el JSON sin escribir ni activar el perfil."""
    if len(payload) > 256 * 1024:
        raise ValueError("El perfil supera el límite de 256 KiB.")
    return Profile.model_validate_json(payload.decode("utf-8-sig"))


def list_profiles(conn: sqlite3.Connection) -> list[str]:
    """Nombres disponibles para el selector."""
    return [r[0] for r in conn.execute("SELECT name FROM user_profile ORDER BY name COLLATE NOCASE")]


def _read(row: sqlite3.Row) -> Profile:
    profile = Profile.model_validate_json(row["payload"])
    if profile.name != row["name"]:
        raise ValueError("El nombre guardado no coincide con el contenido del perfil.")
    return profile


def get_active(conn: sqlite3.Connection) -> Profile:
    """Crea un perfil inicial si la base está vacía y recuerda el último activo."""
    row = conn.execute("SELECT * FROM user_profile WHERE active=1").fetchone()
    if row:
        return _read(row)
    names = list_profiles(conn)
    if names:
        return activate_profile(conn, names[0])
    profile = Profile()
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO user_profile(name,payload,active,updated_at) VALUES (?,?,1,?)",
            (profile.name, profile.model_dump_json(), utc_now()),
        )
    return _read(conn.execute("SELECT * FROM user_profile WHERE active=1").fetchone())


def activate_profile(conn: sqlite3.Connection, name: str) -> Profile:
    """Cambia de cuenta sin modificar el contenido de los perfiles."""
    with conn:
        conn.execute("UPDATE user_profile SET active=0 WHERE active=1")
        row = conn.execute("SELECT * FROM user_profile WHERE name=?", (name,)).fetchone()
        if not row:
            raise ValueError("Ese perfil ya no existe.")
        profile = _read(row)
        conn.execute("UPDATE user_profile SET active=1 WHERE name=?", (name,))
    return profile


def save_profile(
    conn: sqlite3.Connection,
    profile: Profile,
    *,
    previous_name: str | None = None,
    create_only: bool = False,
) -> None:
    """Guarda y activa en una transacción. Un cambio de nombre nunca pisa otra cuenta."""
    profile = Profile.model_validate(profile.model_dump())
    payload = profile.model_dump_json()
    with conn:
        conn.execute("UPDATE user_profile SET active=0 WHERE active=1")
        renaming = previous_name is not None and previous_name != profile.name
        if (create_only or renaming) and profile.name in list_profiles(conn):
            raise ValueError("Ya existe un perfil con ese nombre.")
        if renaming:
            cursor = conn.execute(
                "UPDATE user_profile SET name=? WHERE name=?", (profile.name, previous_name)
            )
            if cursor.rowcount != 1:
                raise ValueError("No se encontró el perfil que intentas renombrar.")
        conn.execute(
            """INSERT INTO user_profile(name,payload,active,updated_at) VALUES (?,?,1,?)
               ON CONFLICT(name) DO UPDATE SET payload=excluded.payload,
               active=1, updated_at=excluded.updated_at""",
            (profile.name, payload, utc_now()),
        )


def has_api_key() -> bool:
    """La interfaz solo consulta si hay clave. No recibe su valor."""
    return bool(dotenv_values(ENV_FILE, encoding="utf-8-sig", interpolate=False).get(KEY_NAME))


def update_api_key(value: str | None) -> None:
    """Conserva las demás variables de .env. None elimina la clave local."""
    encoding = "utf-8"
    if ENV_FILE.exists():
        # Windows PowerShell 5 puede crear el archivo con una marca inicial.
        with ENV_FILE.open("rb") as stream:
            if stream.read(3) == BOM_UTF8:
                encoding = "utf-8-sig"
    if value is None:
        if ENV_FILE.exists() and has_api_key():
            unset_key(ENV_FILE, KEY_NAME, encoding=encoding)
        return
    if not value or not value.isascii() or not value.isprintable() or " " in value:
        raise ValueError("Introduce una clave sin espacios ni saltos de línea.")
    set_key(ENV_FILE, KEY_NAME, value, encoding=encoding)
