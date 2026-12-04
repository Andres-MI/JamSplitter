"""Biblioteca en disco: una carpeta por canción con ``meta.json`` como fuente de verdad.

Estructura de ``<biblioteca>/<id>/``::

    original.<ext>   archivo subido, tal cual
    meta.json        metadatos (ver ``new_meta``); escritura atómica
    stems/           <nombre>.flac por pista
    peaks.json       picos para la forma de onda (ver ``peaks.py``)

Estados (``meta["status"]``): ``pending`` (creada, sin separar), ``processing`` (separando),
``ready`` (con pistas) y ``error`` (``meta["error"]`` explica por qué).

Concurrencia: cada canción tiene un lock en memoria; toda lectura-modificación-escritura de
``meta.json`` pasa por él, así que escrituras concurrentes (API, hilo de la cola, motor) no se
pisan. El lock vale dentro de un proceso; la app corre con un solo worker.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any, BinaryIO

from backend import config
from backend.fsutil import remove_tree

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
STATUSES = ("pending", "processing", "ready", "error")
ID_RE = re.compile(r"^[0-9a-f]{32}$")
TRASH_PREFIX = ".trash-"
_COPY_CHUNK = 1 << 20
_EXT_RE = re.compile(r"^\.[a-z0-9]{1,8}$")
_STEM_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_UNSET: Any = object()


class LibraryError(Exception):
    """Error genérico de la biblioteca."""


class SongNotFound(LibraryError):
    """La canción no existe."""


class InvalidSongId(SongNotFound):
    """El id no tiene el formato esperado (32 caracteres hexadecimales)."""


class CorruptSong(LibraryError):
    """``meta.json`` falta o no se puede interpretar."""


@dataclass
class Song:
    id: str
    path: Path
    meta: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- esquema


def new_meta(song_id: str, title: str, original_filename: str, original: str) -> dict[str, Any]:
    """Metadatos de una canción recién creada (esquema actual)."""
    return {
        "schema_version": SCHEMA_VERSION,
        "id": song_id,
        "title": title,
        "original_filename": original_filename,
        "original": original,
        "status": "pending",
        "error": None,
        "favorite": False,
        "mixer_state": None,
        "bpm": None,
        "first_beat_seconds": None,
        "bpm_confidence": None,
        "bpm_source": None,  # "drums" | "mix" | "manual"
        "duration_seconds": None,
        "sample_rate": None,
        "model": None,
        "device": None,
        "fallback_from": None,
        "elapsed_seconds": None,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "stems": [],
        "clipped_stems": [],
    }


# MIGRATIONS[v] convierte un meta de la versión v en uno de la v+1 (y fija schema_version).
# Hoy solo existe la 1; al subir SCHEMA_VERSION se añade aquí la función de la versión anterior.
MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def migrate_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """Lleva ``meta`` a la versión actual del esquema (no escribe en disco)."""
    version = meta.get("schema_version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise CorruptSong("Versión de esquema no válida en meta.json.")
    if version > SCHEMA_VERSION:
        raise CorruptSong(
            f"La canción se creó con una versión más nueva de la app (esquema {version})."
        )
    while version < SCHEMA_VERSION:
        step = MIGRATIONS.get(version)
        if step is None:
            raise CorruptSong(f"No hay migración del esquema {version}.")
        meta = step(dict(meta))
        version += 1
        meta["schema_version"] = version
    meta.setdefault("schema_version", version)
    return meta


# --------------------------------------------------------------------------- utilidades

_locks: dict[tuple[str, str], threading.Lock] = {}
_locks_guard = threading.Lock()


def _song_lock(root: Path, song_id: str) -> threading.Lock:
    key = (str(root), song_id)
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = _locks[key] = threading.Lock()
        return lock


def write_json_atomic(path: Path, data: Any, *, indent: int | None = 2) -> None:
    """Escribe JSON en un temporal único y lo renombra sobre ``path``."""
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=indent), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _safe_basename(filename: str) -> str:
    # PureWindowsPath entiende «/» y «\», así que vale para nombres de cualquier SO.
    return PureWindowsPath(filename or "").name


def validate_id(song_id: str) -> str:
    if not isinstance(song_id, str) or not ID_RE.fullmatch(song_id):
        raise InvalidSongId("Identificador de canción no válido.")
    return song_id


# --------------------------------------------------------------------------- biblioteca


class Library:
    """Acceso a una carpeta de biblioteca. Es barata de crear: no guarda estado propio."""

    def __init__(self, root: str | os.PathLike[str] | None = None):
        self.root = Path(root) if root is not None else config.library_dir()

    # -- rutas

    def song_dir(self, song_id: str) -> Path:
        return self.root / validate_id(song_id)

    def stems_dir(self, song_id: str) -> Path:
        return self.song_dir(song_id) / "stems"

    def peaks_path(self, song_id: str) -> Path:
        return self.song_dir(song_id) / "peaks.json"

    def original_path(self, song: Song) -> Path:
        return song.path / str(song.meta.get("original") or "original")

    def stem_path(self, song: Song, name: str) -> Path | None:
        """Ruta de una pista, solo si ``name`` figura en los metadatos (anti path traversal)."""
        if not _STEM_RE.fullmatch(name) or name not in song.meta.get("stems", []):
            return None
        path = song.path / "stems" / f"{name}.flac"
        return path if path.is_file() else None

    def lock(self, song_id: str) -> threading.Lock:
        return _song_lock(self.root, validate_id(song_id))

    # -- lectura

    def _read(self, song_id: str) -> Song:
        song_dir = self.song_dir(song_id)
        try:
            raw = json.loads((song_dir / "meta.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            if song_dir.is_dir():
                raise CorruptSong("Falta meta.json.") from None
            raise SongNotFound("La canción no existe.") from None
        except (OSError, ValueError) as exc:
            raise CorruptSong(f"meta.json ilegible: {exc}") from exc
        if not isinstance(raw, dict) or raw.get("id") != song_id:
            raise CorruptSong("meta.json no corresponde a esta carpeta.")
        return Song(id=song_id, path=song_dir, meta=migrate_meta(raw))

    def get_song(self, song_id: str) -> Song:
        validate_id(song_id)
        with self.lock(song_id):
            return self._read(song_id)

    def list_songs(self) -> list[Song]:
        """Canciones válidas, de la más reciente a la más antigua. Ignora carpetas inválidas."""
        songs: list[Song] = []
        try:
            entries = sorted(self.root.iterdir())
        except FileNotFoundError:
            return songs
        for entry in entries:
            if not entry.is_dir() or not ID_RE.fullmatch(entry.name):
                continue
            if not (entry / "meta.json").exists():
                # Carpeta a medio crear o a medio borrar: no es una canción.
                logger.debug("Carpeta sin meta.json, no se lista: %s", entry.name)
                continue
            try:
                songs.append(self.get_song(entry.name))
            except LibraryError as exc:
                logger.warning("Se ignora la carpeta %s: %s", entry.name, exc)
        songs.sort(key=lambda s: (str(s.meta.get("created_at") or ""), s.id), reverse=True)
        return songs

    # -- escritura

    def create_song(
        self, source: str | os.PathLike[str] | BinaryIO, filename: str | None = None
    ) -> Song:
        """Crea la canción copiando el original (ruta o flujo binario) por bloques.

        ``filename`` es el nombre original (de él salen el título y la extensión); si se pasa
        una ruta, es opcional.
        """
        if isinstance(source, str | os.PathLike):
            filename = filename or Path(source).name
        name = _safe_basename(filename or "")
        stem = Path(name).stem.strip() if name else ""
        title = (stem or "Sin título")[:200]
        suffix = Path(name).suffix.lower()
        suffix = suffix if _EXT_RE.fullmatch(suffix) else ""
        song_id = uuid.uuid4().hex
        song_dir = self.root / song_id
        original = f"original{suffix}"
        song_dir.mkdir(parents=True)
        try:
            dest = song_dir / original
            if isinstance(source, str | os.PathLike):
                shutil.copyfile(source, dest)
            else:
                with open(dest, "wb") as out:
                    shutil.copyfileobj(source, out, _COPY_CHUNK)
            meta = new_meta(song_id, title, name or original, original)
            write_json_atomic(song_dir / "meta.json", meta)
        except BaseException:
            remove_tree(song_dir)
            raise
        return Song(id=song_id, path=song_dir, meta=meta)

    def _modify(self, song_id: str, change: Callable[[dict[str, Any]], None]) -> Song:
        validate_id(song_id)
        with self.lock(song_id):
            song = self._read(song_id)
            change(song.meta)
            write_json_atomic(song.path / "meta.json", song.meta)
            return song

    def update_meta(self, song_id: str, fields: dict[str, Any]) -> Song:
        """Fusiona ``fields`` en los metadatos (uso interno del motor y los post-procesos)."""
        return self._modify(song_id, lambda meta: meta.update(fields))

    def update_song(
        self,
        song_id: str,
        *,
        title: str | None = None,
        favorite: bool | None = None,
        mixer_state: dict[str, Any] | None = _UNSET,
        bpm: float | None = None,
        first_beat_seconds: float | None = None,
    ) -> Song:
        """Cambia los campos editables por el usuario. ``mixer_state=None`` lo borra."""
        changes: dict[str, Any] = {}
        if title is not None:
            if not isinstance(title, str) or not title.strip():
                raise ValueError("El título no puede estar vacío.")
            changes["title"] = title.strip()[:200]
        if favorite is not None:
            if not isinstance(favorite, bool):
                raise ValueError("«favorite» debe ser verdadero o falso.")
            changes["favorite"] = favorite
        if mixer_state is not _UNSET:
            if mixer_state is not None and not isinstance(mixer_state, dict):
                raise ValueError("«mixer_state» debe ser un objeto.")
            changes["mixer_state"] = mixer_state
        if bpm is not None:
            if isinstance(bpm, bool) or not isinstance(bpm, int | float) or not 20 <= bpm <= 300:
                raise ValueError("«bpm» debe estar entre 20 y 300.")
            changes["bpm"] = round(float(bpm), 2)
            changes["bpm_source"] = "manual"
        if first_beat_seconds is not None:
            if isinstance(first_beat_seconds, bool) or not isinstance(
                first_beat_seconds, int | float
            ):
                raise ValueError("«first_beat_seconds» debe ser un número.")
            duration = self.get_song(song_id).meta.get("duration_seconds")
            if first_beat_seconds < 0 or (duration and first_beat_seconds >= duration):
                raise ValueError("«first_beat_seconds» debe estar entre 0 y la duración.")
            changes["first_beat_seconds"] = round(float(first_beat_seconds), 3)
        return self.update_meta(song_id, changes)

    def set_status(
        self, song_id: str, status: str, error: str | None = None, **fields: Any
    ) -> Song:
        """Cambia el estado. ``error`` solo tiene sentido con ``status == "error"``."""
        if status not in STATUSES:
            raise ValueError(f"Estado desconocido: {status}")
        changes = {**fields, "status": status, "error": error if status == "error" else None}
        return self.update_meta(song_id, changes)

    def delete_song(self, song_id: str) -> None:
        """Borra la canción. Si algo no se puede borrar (archivo abierto en Windows), la carpeta
        se renombra a ``.trash-<id>-<marca>`` para que desaparezca ya de la biblioteca; se vacía
        al arrancar (``purge_trash``). Lanza ``LibraryError`` si ni eso es posible."""
        validate_id(song_id)
        with self.lock(song_id):
            song_dir = self.root / song_id
            if not song_dir.exists():
                raise SongNotFound("La canción no existe.")
            if remove_tree(song_dir):
                return
            trash = self.root / f"{TRASH_PREFIX}{song_id}-{time.time_ns()}"
            try:
                os.replace(song_dir, trash)
            except OSError as exc:
                raise LibraryError(f"No se pudo borrar la canción: {exc}") from exc
            logger.warning("No se pudo borrar %s del todo; queda en la papelera.", song_id)

    def purge_trash(self) -> int:
        """Intenta vaciar la papelera (``.trash-*``). Devuelve cuántas carpetas quedan."""
        try:
            entries = [e for e in self.root.iterdir() if e.name.startswith(TRASH_PREFIX)]
        except OSError:
            return 0
        return sum(0 if remove_tree(e, retries=1, delay=0.1) else 1 for e in entries)

    def write_peaks(self, song_id: str, peaks: dict[str, Any]) -> None:
        with self.lock(song_id):
            if not self.song_dir(song_id).is_dir():
                raise SongNotFound("La canción no existe.")
            write_json_atomic(self.peaks_path(song_id), peaks, indent=None)

    def reset_outputs(self, song_id: str) -> None:
        """Borra pistas y picos (antes de volver a separar)."""
        with self.lock(song_id):
            if not remove_tree(self.stems_dir(song_id)):
                logger.warning("No se pudieron borrar las pistas antiguas de %s.", song_id)
            self.peaks_path(song_id).unlink(missing_ok=True)


# --------------------------------------------------------------------------- atajos
# Funciones de módulo sobre la biblioteca configurada (respeta ``library_dir`` de los ajustes).


def create_song(source, filename: str | None = None, *, root=None) -> Song:
    return Library(root).create_song(source, filename)


def list_songs(*, root=None) -> list[Song]:
    return Library(root).list_songs()


def get_song(song_id: str, *, root=None) -> Song:
    return Library(root).get_song(song_id)


def update_song(song_id: str, *, root=None, **kwargs) -> Song:
    return Library(root).update_song(song_id, **kwargs)


def delete_song(song_id: str, *, root=None) -> None:
    Library(root).delete_song(song_id)


def set_status(song_id: str, status: str, error: str | None = None, *, root=None, **fields) -> Song:
    return Library(root).set_status(song_id, status, error, **fields)
