"""Utilidades de sistema de archivos portables."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path


def _on_error(func, path, exc_info) -> None:
    """Quita el atributo de solo lectura (Windows) y reintenta; si no se puede, ignora."""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def remove_tree(path: str | os.PathLike[str]) -> None:
    """``rmtree`` tolerante: ignora errores y vence los archivos de solo lectura.

    Compatible con Python 3.11 (``onerror``; ``onexc`` solo existe desde 3.12).
    """
    shutil.rmtree(Path(path), onerror=_on_error)
