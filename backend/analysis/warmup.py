"""Precalentamiento del análisis: la primera llamada a librosa compila con numba (varios
segundos); se hace una vez al arrancar, en un hilo de fondo de baja prioridad, para que el
primer análisis real sea rápido."""

from __future__ import annotations

import contextlib
import logging
import os
import sys
import threading
import time

import numpy as np

from . import tempo

logger = logging.getLogger(__name__)

_state = {"thread": None}


def _lower_thread_priority() -> None:
    """Mejor esfuerzo: que el precalentamiento no compita con la separación."""
    with contextlib.suppress(Exception):
        if sys.platform == "win32":
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            kernel32.SetThreadPriority(kernel32.GetCurrentThread(), -2)  # LOWEST
        elif sys.platform.startswith("linux"):
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)  # solo este hilo
        # macOS: no hay API simple por hilo; se deja la prioridad normal (es solo ~1-2 s de CPU).


def synthetic_clicks(seconds: float = 4.0, bpm: float = 120.0, sr: int = tempo.SAMPLE_RATE):
    """Tren de clics con algo de ruido: audio mínimo con pulso claro para recorrer todo el
    camino del análisis (onsets, seguimiento de pulso, autocorrelación)."""
    n = int(seconds * sr)
    y = np.random.default_rng(0).normal(0, 0.01, n).astype(np.float32)
    click = (np.hanning(400) * np.sin(2 * np.pi * 1500 * np.arange(400) / sr)).astype(np.float32)
    for start in range(0, n - 400, int(sr * 60 / bpm)):
        y[start : start + 400] += click
    return y


def warm_up() -> float:
    """Ejecuta el análisis sobre audio sintético. Devuelve los segundos que tardó."""
    started = time.monotonic()
    _lower_thread_priority()
    try:
        tempo.analyze_samples(synthetic_clicks())
    except tempo.NoRhythmError:
        pass  # basta con haber recorrido las funciones
    elapsed = time.monotonic() - started
    logger.info("Análisis precalentado en %.1f s", elapsed)
    return elapsed


def start_warm_up() -> threading.Thread:
    """Lanza ``warm_up`` en un hilo daemon (no bloquea el arranque ni la cola de trabajos)."""

    def run() -> None:
        try:
            warm_up()
        except Exception:
            logger.warning("No se pudo precalentar el análisis.", exc_info=True)

    thread = threading.Thread(target=run, name="analysis-warmup", daemon=True)
    thread.start()
    _state["thread"] = thread
    return thread
