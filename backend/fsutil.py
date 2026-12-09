"""Utilidades de sistema de archivos portables."""

from __future__ import annotations

import os
import shutil
import stat
import time
from pathlib import Path

_DIR_MODE = stat.S_IRWXU
_FILE_MODE = stat.S_IREAD | stat.S_IWRITE


def _chmod_quiet(path: str | os.PathLike[str], mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _make_writable(root: Path) -> None:
    """Da permisos de lectura/escritura (y de paso en carpetas) a todo el árbol.

    Hace falta en carpetas sin escritura (no se puede borrar lo que contienen) y en archivos
    de solo lectura (Windows no deja borrarlos). Se cambia el permiso de cada carpeta antes
    de entrar en ella, para poder listarla.
    """
    if root.is_symlink() or not root.is_dir():
        _chmod_quiet(root, _FILE_MODE)
        return
    _chmod_quiet(root, _DIR_MODE)
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames:
            child = os.path.join(dirpath, name)
            if not os.path.islink(child):
                _chmod_quiet(child, _DIR_MODE)
        for name in filenames:
            _chmod_quiet(os.path.join(dirpath, name), _FILE_MODE)


def _on_error(func, path, exc_info) -> None:
    """Desbloquea la entrada y su carpeta y reintenta el borrado; si no se puede, ignora.

    Solo se reintentan las operaciones de borrado: ``rmtree`` también informa de fallos de
    ``os.open``/``os.scandir``/``os.lstat``, que necesitan otros argumentos; esos casos los
    resuelve el siguiente intento de ``remove_tree`` tras ``_make_writable``.
    """
    _chmod_quiet(os.path.dirname(os.fspath(path)) or ".", _DIR_MODE)
    _chmod_quiet(path, _DIR_MODE if os.path.isdir(path) else _FILE_MODE)
    if func in (os.unlink, os.remove, os.rmdir):
        try:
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
            if attempt > 0 or not os.access(target, os.W_OK):
                _make_writable(target)
            shutil.rmtree(target, onerror=_on_error)
        except OSError:
            pass
        if not os.path.lexists(target):
            return True
        if attempt < retries:
            time.sleep(delay)
    return False
