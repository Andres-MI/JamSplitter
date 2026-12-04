"""Picos precalculados para dibujar la forma de onda.

Formato de ``peaks.json`` (versión 1)::

    {
      "version": 1,
      "rate": 100,                    # cubos por segundo
      "duration_seconds": 215.3,
      "stems": {
        "bass": [min0, max0, min1, max1, ...],   # 2 valores por cubo, intercalados
        ...
      }
    }

* Señal mono = media de los canales; valores en [-1, 1] redondeados a 3 decimales.
* El cubo ``i`` cubre las muestras ``[i*sr/rate, (i+1)*sr/rate)`` (con ``sr = 44100`` son 441
  muestras); el último cubo puede ser más corto. Hay ``ceil(duración * rate)`` cubos por pista.
* ``min <= max`` en cada cubo; en silencio ambos valen 0.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

PEAKS_VERSION = 1
PEAKS_RATE = 100


def compute_peaks(samples: np.ndarray, sample_rate: int, rate: int = PEAKS_RATE) -> list[float]:
    """Picos min/max intercalados de ``samples`` (forma (muestras,) o (muestras, canales))."""
    mono = samples if samples.ndim == 1 else samples.mean(axis=1)
    mono = np.asarray(mono, dtype=np.float32)
    bucket = max(1, round(sample_rate / rate))
    n = mono.shape[0]
    if n == 0:
        return []
    full = (n // bucket) * bucket
    parts_min: list[np.ndarray] = []
    parts_max: list[np.ndarray] = []
    if full:
        blocks = mono[:full].reshape(-1, bucket)
        parts_min.append(blocks.min(axis=1))
        parts_max.append(blocks.max(axis=1))
    if full < n:
        tail = mono[full:]
        parts_min.append(np.array([tail.min()], dtype=np.float32))
        parts_max.append(np.array([tail.max()], dtype=np.float32))
    mins = np.concatenate(parts_min)
    maxs = np.concatenate(parts_max)
    out = np.empty(mins.size * 2, dtype=np.float32)
    out[0::2] = mins
    out[1::2] = maxs
    return [float(v) + 0.0 for v in np.round(out.astype(np.float64), 3)]  # +0.0 evita «-0.0»


def build_peaks_document(
    stems: dict[str, list[float]], duration_seconds: float, rate: int = PEAKS_RATE
) -> dict[str, Any]:
    return {
        "version": PEAKS_VERSION,
        "rate": rate,
        "duration_seconds": round(duration_seconds, 3),
        "stems": stems,
    }


def expected_buckets(duration_seconds: float, rate: int = PEAKS_RATE) -> int:
    return math.ceil(duration_seconds * rate)
