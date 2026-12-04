"""Rutas de datos de JamSplitter.

La carpeta de datos es la de usuario del sistema (``platformdirs``) y se puede cambiar con la
variable de entorno ``JAMSPLITTER_DATA_DIR``. Las funciones leen el entorno en cada llamada,
así que cambiarlo en tiempo de ejecución (por ejemplo en tests o en la CLI) surte efecto.
"""

from __future__ import annotations

import os
from pathlib import Path

import platformdirs

APP_NAME = "JamSplitter"
DATA_DIR_ENV = "JAMSPLITTER_DATA_DIR"


def data_dir() -> Path:
    """Carpeta raíz de datos (no se crea)."""
    override = os.environ.get(DATA_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return Path(platformdirs.user_data_dir(APP_NAME, appauthor=False))


def library_dir() -> Path:
    """Carpeta con una subcarpeta por canción."""
    return data_dir() / "biblioteca"


def models_dir() -> Path:
    """Carpeta con los pesos de los modelos."""
    return data_dir() / "modelos"
