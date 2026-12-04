"""Post-proceso de análisis: BPM y primer pulso de una canción de la biblioteca.

Fuente del análisis: la pista ``drums`` si existe y tiene energía (RMS >= ``DRUMS_MIN_RMS``) y
produce un pulso; si no, la mezcla de todas las pistas; si la canción no tiene pistas, el
original. Guarda en ``meta.json``: ``bpm``, ``first_beat_seconds``, ``bpm_confidence`` y
``bpm_source`` (``"drums"`` | ``"mix"``).
"""

from __future__ import annotations

import logging
import threading

import numpy as np

from backend.library import Library

from . import tempo

logger = logging.getLogger(__name__)

DRUMS_MIN_RMS = 0.002  # ≈ -54 dBFS: por debajo, la «batería» separada es ruido residual
WARNING_PREFIX = "analyze_song:"


def _check(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        from backend.separation.engine import SeparationCancelled

        raise SeparationCancelled("Análisis cancelado.")


def _mix(paths, cancel_event) -> np.ndarray:
    mix = np.zeros(0, dtype=np.float32)
    for path in paths:
        _check(cancel_event)
        y = tempo.load_mono(path)
        if len(y) > len(mix):
            mix = np.pad(mix, (0, len(y) - len(mix)))
        mix[: len(y)] += y
    return mix


def analyze_song(library: Library, song_id: str, cancel_event: threading.Event | None = None):
    """Post-proceso por defecto (firma de ``JobManager(post_processes=...)``)."""
    song = library.get_song(song_id)
    result = None
    source = "mix"
    drums = library.stem_path(song, "drums")
    if drums is not None:
        _check(cancel_event)
        y = tempo.load_mono(drums)
        if y.size and float(np.sqrt(np.mean(y**2))) >= DRUMS_MIN_RMS:
            try:
                result, source = tempo.analyze_samples(y, cancel_event=cancel_event), "drums"
            except tempo.NoRhythmError:
                result = None
    if result is None:
        stems = [p for n in song.meta.get("stems", []) if (p := library.stem_path(song, n))]
        paths = stems or [library.original_path(song)]
        result = tempo.analyze_samples(_mix(paths, cancel_event), cancel_event=cancel_event)
        source = "mix"
    _check(cancel_event)
    warnings = [
        w for w in (library.get_song(song_id).meta.get("warnings") or [])
        if not str(w).startswith(WARNING_PREFIX)
    ]  # fmt: skip
    changes = {
        "bpm": result.bpm,
        "first_beat_seconds": result.first_beat_seconds,
        "bpm_confidence": result.confidence,
        "bpm_source": source,
    }
    if "warnings" in song.meta or warnings:
        changes["warnings"] = warnings
    library.update_meta(song_id, changes)


DEFAULT_POST_PROCESSES = [analyze_song]
