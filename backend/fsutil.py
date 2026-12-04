"""Utilidades de sistema de archivos portables."""

from __future__ import annotations

import os
import shutil
import stat
import time
from pathlib import Path


def _on_error(func, path, exc_info) -> None:
    """Quita el atributo de solo lectura (Windows) y reintenta; si no se puede, ignora."""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def remove_tree(path: str | os.PathLike[str], *, retries: int = 5, delay: float = 0.2) -> bool:
    """``rmtree`` tolerante: vence los archivos de solo lectura y reintenta unas veces con una
    pequeña espera (en Windows un archivo puede seguir abierto un instante: antivirus,
    indexador, lector de audio...).

    Devuelve ``True`` si la ruta ya no existe y ``False`` si queda algo tras los reintentos
    (nunca lanza por eso: quien llama decide qué hacer con los restos).

    Compatible con Python 3.11 (``onerror``; ``onexc`` solo existe desde 3.12).
    """
    target = Path(path)
    for attempt in range(max(1, retries) + 1):
        try:
            shutil.rmtree(target, onerror=_on_error)
        except OSError:
            pass
        if not os.path.lexists(target):
            return True
        if attempt < retries:
            time.sleep(delay)
    return False
