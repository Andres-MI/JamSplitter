"""Rutas de datos de JamSplitter.

La carpeta de datos es la de usuario del sistema (``platformdirs``) y se puede cambiar con la
variable de entorno ``JAMSPLITTER_DATA_DIR``. Las funciones leen el entorno en cada llamada,
así que cambiarlo en tiempo de ejecución (por ejemplo en tests o en la CLI) surte efecto.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from pathlib import Path

import platformdirs

logger = logging.getLogger(__name__)

APP_NAME = "JamSplitter"
DATA_DIR_ENV = "JAMSPLITTER_DATA_DIR"
DEFAULT_PORT = 8765


def data_dir() -> Path:
    """Carpeta raíz de datos (no se crea)."""
    override = os.environ.get(DATA_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return Path(platformdirs.user_data_dir(APP_NAME, appauthor=False))


def settings_path() -> Path:
    return data_dir() / "settings.json"


@dataclass
class Settings:
    """Ajustes del usuario (``settings.json`` en la carpeta de datos).

    * ``port``: puerto del servidor (se aplica al reiniciar).
    * ``library_dir``: carpeta de la biblioteca; ``None`` = ``<datos>/biblioteca``.
    * ``allow_lan``: escuchar en toda la red local (``0.0.0.0``) en vez de solo en ``127.0.0.1``.
    """

    port: int = DEFAULT_PORT
    library_dir: str | None = None
    allow_lan: bool = False

    @property
    def host(self) -> str:
        return "0.0.0.0" if self.allow_lan else "127.0.0.1"

    def to_dict(self) -> dict:
        return asdict(self)


def load_settings() -> Settings:
    """Lee ``settings.json``; si falta o está dañado, usa los valores por defecto.

    Cada campo se valida por separado: un valor inválido no invalida los demás.
    """
    settings = Settings()
    try:
        raw = json.loads(settings_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return settings
    except (OSError, ValueError):
        logger.warning("settings.json ilegible; se usan los valores por defecto.")
        return settings
    if not isinstance(raw, dict):
        return settings
    port = raw.get("port")
    if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535:
        settings.port = port
    lib = raw.get("library_dir")
    if isinstance(lib, str) and lib.strip():
        settings.library_dir = lib.strip()
    if isinstance(raw.get("allow_lan"), bool):
        settings.allow_lan = raw["allow_lan"]
    return settings


def save_settings(settings: Settings) -> None:
    """Guarda ``settings.json`` de forma atómica."""
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(settings.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def library_dir(settings: Settings | None = None) -> Path:
    """Carpeta con una subcarpeta por canción (respeta ``library_dir`` de los ajustes)."""
    settings = load_settings() if settings is None else settings
    if settings.library_dir:
        return Path(settings.library_dir).expanduser()
    return data_dir() / "biblioteca"


def models_dir() -> Path:
    """Carpeta con los pesos de los modelos."""
    return data_dir() / "modelos"
