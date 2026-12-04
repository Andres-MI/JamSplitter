"""BPM y primer pulso con librosa.

Método
------
1. Audio recortado a los primeros ``MAX_SECONDS`` (90 s), mono, 22050 Hz: rápido en CPU modestas.
2. Curva de fuerza de onsets (``librosa.onset.onset_strength``, salto de 256 muestras ≈ 11,6 ms).
3. Tempo y pulsos con ``librosa.beat.beat_track`` (programación dinámica sobre esa curva).
   Se prefiere a la estimación solo por autocorrelación porque devuelve además las posiciones
   de los pulsos, y el BPM se afina con la mediana de los intervalos entre pulsos (más preciso
   que el valor entero-ish de ``tempo``).
4. Corrección de octava (conservadora): si el BPM queda fuera de 70-180 se duplica o se divide
   entre 2 hasta entrar en el rango; dentro del rango no se toca nunca.
5. ``first_beat_seconds``: primer pulso de la rejilla (retrocediendo desde el primer pulso del
   seguidor mientras haya un onset claro un periodo antes) refinado al máximo local de la curva.
6. ``confidence`` (0..1): autocorrelación normalizada de la curva de onsets en el periodo del
   BPM elegido (regularidad del pulso).

Sin energía (silencio) o sin pulsos se lanza ``NoRhythmError``: no hay un BPM que ofrecer y es
más honesto que devolver un número inventado. Una música sin ritmo claro devuelve un resultado
con confianza baja.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SAMPLE_RATE = 22050
MAX_SECONDS = 90.0
HOP = 256
MIN_BPM, MAX_BPM = 70.0, 180.0
SILENCE_RMS = 1e-4  # ≈ -80 dBFS


class AnalysisError(Exception):
    """No se pudo analizar el audio."""


class NoRhythmError(AnalysisError):
    """El audio es silencio o no tiene pulso detectable."""


@dataclass(frozen=True)
class TempoResult:
    bpm: float
    first_beat_seconds: float
    confidence: float


def load_mono(path: str | Path, max_seconds: float = MAX_SECONDS) -> np.ndarray:
    """Lee hasta ``max_seconds`` de ``path`` y devuelve mono float32 a ``SAMPLE_RATE``."""
    import librosa
    import soundfile as sf

    try:
        with sf.SoundFile(str(path)) as f:
            frames = int(max_seconds * f.samplerate)
            data = f.read(frames, dtype="float32", always_2d=True)
            rate = f.samplerate
    except (RuntimeError, sf.LibsndfileError):
        # formato no admitido por libsndfile (p. ej. m4a): ffmpeg
        from backend.separation.engine import read_audio

        data = read_audio(Path(path), SAMPLE_RATE).T[: int(max_seconds * SAMPLE_RATE)]
        rate = SAMPLE_RATE
    mono = data.mean(axis=1)
    if rate != SAMPLE_RATE:
        mono = librosa.resample(mono, orig_sr=rate, target_sr=SAMPLE_RATE)
    return np.ascontiguousarray(mono, dtype=np.float32)


def fold_octave(bpm: float) -> float:
    """Lleva ``bpm`` a [70, 180] duplicando o dividiendo entre 2; dentro del rango no cambia."""
    while bpm < MIN_BPM:
        bpm *= 2
    while bpm > MAX_BPM:
        bpm /= 2
    return bpm


def _peak_time(env: np.ndarray, centre: int, period: float) -> float:
    """Posición (fotogramas, fraccionaria) del máximo de ``env`` cerca de ``centre``."""
    half = max(1, int(0.15 * period))
    lo, hi = max(0, centre - half), min(len(env), centre + half + 1)
    i = lo + int(np.argmax(env[lo:hi]))
    if 0 < i < len(env) - 1:
        a, b, c = env[i - 1], env[i], env[i + 1]
        denom = a - 2 * b + c
        if denom < 0:
            return i + 0.5 * (a - c) / denom
    return float(i)


def _check(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        from backend.separation.engine import SeparationCancelled

        raise SeparationCancelled("Análisis cancelado.")


def analyze_samples(
    y: np.ndarray, sr: int = SAMPLE_RATE, cancel_event: threading.Event | None = None
) -> TempoResult:
    import librosa

    y = np.asarray(y, dtype=np.float32)
    if y.size < sr or float(np.sqrt(np.mean(y**2))) < SILENCE_RMS:
        raise NoRhythmError("El audio está en silencio o es demasiado corto.")
    _check(cancel_event)
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=HOP)
    if not np.any(env > 0) or float(env.max()) <= 1e-6:
        raise NoRhythmError("No se detectó ningún pulso.")
    _check(cancel_event)
    tempo, beats = librosa.beat.beat_track(onset_envelope=env, sr=sr, hop_length=HOP, start_bpm=120)
    tempo = float(np.atleast_1d(tempo)[0])
    beats = np.asarray(beats, dtype=int)
    if len(beats) < 2 or tempo <= 0:
        raise NoRhythmError("No se detectó ningún pulso.")
    _check(cancel_event)
    frame_s = HOP / sr
    raw_interval = float(np.median(np.diff(beats))) * frame_s  # periodo que vio el seguidor
    if raw_interval <= 0 or abs(60.0 / raw_interval - tempo) / tempo > 0.08:
        raw_interval = 60.0 / tempo  # la mediana discrepa mucho del tempo global: se fía de éste
    raw_period = raw_interval / frame_s  # en fotogramas

    # Pulsos del seguidor refinados al pico (sub-fotograma) y ajuste lineal t_k = t0 + k·P:
    # da BPM y fase mucho más finos que los fotogramas enteros del seguidor.
    times = np.array([_peak_time(env, int(b), raw_period) for b in beats]) * frame_s
    k = np.concatenate([[0], np.cumsum(np.maximum(1, np.round(np.diff(times) / raw_interval)))])
    slope, intercept = np.polyfit(k, times, 1)
    if slope > 0 and abs(slope - raw_interval) / raw_interval < 0.05:
        raw_interval = float(slope)
    else:
        intercept = float(times[0])
    period_frames = raw_interval / frame_s

    # Primer pulso: retrocede por la rejilla mientras haya un onset claro un periodo antes.
    floor = 0.3 * float(np.percentile(env[env > 0], 90))
    back = 0
    while True:
        centre = (intercept - (back + 1) * raw_interval) / frame_s
        if centre < -0.1 * period_frames:
            break
        c = round(centre)
        half = max(1, int(0.1 * period_frames))
        lo, hi = max(0, c - half), min(len(env), c + half + 1)
        if hi <= lo or float(env[lo:hi].max()) < floor:
            break
        back += 1
    first_beat = max(0.0, intercept - back * raw_interval)
    bpm = fold_octave(60.0 / raw_interval)
    raw_period = period_frames

    centered = env - env.mean()
    ac = librosa.autocorrelate(centered)
    confidence = 0.0
    if ac[0] > 0:
        ac = ac / ac[0]
        lag = round(raw_period)
        lo, hi = max(1, int(lag * 0.95)), min(len(ac) - 1, int(lag * 1.05) + 1)
        if hi > lo:
            confidence = float(np.max(ac[lo:hi]))
    confidence = float(np.clip(confidence, 0.0, 1.0))
    return TempoResult(
        bpm=round(bpm, 1), first_beat_seconds=round(first_beat, 3), confidence=round(confidence, 3)
    )


def analyze_tempo(
    audio: str | Path | np.ndarray,
    sr: int = SAMPLE_RATE,
    cancel_event: threading.Event | None = None,
) -> TempoResult:
    """Analiza un archivo de audio (ruta) o un array mono ya cargado a ``sr`` Hz."""
    if isinstance(audio, np.ndarray):
        y = audio.mean(axis=0) if audio.ndim == 2 else audio
        if sr != SAMPLE_RATE:
            import librosa

            y = librosa.resample(y, orig_sr=sr, target_sr=SAMPLE_RATE)
        y = y[: int(MAX_SECONDS * SAMPLE_RATE)]
    else:
        y = load_mono(audio)
    return analyze_samples(y, SAMPLE_RATE, cancel_event)
