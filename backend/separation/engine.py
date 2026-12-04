"""Motor de separación: audio de entrada -> 6 pistas FLAC + meta.json en la biblioteca.

Progreso de la separación
-------------------------
``demucs.apply.apply_model(split=True, progress=True)`` recorre los segmentos con
``tqdm.tqdm(futures)`` (módulo ``tqdm`` importado en ``demucs.apply``) y calcula cada segmento
de forma perezosa al iterar (``DummyPoolExecutor``). Sustituimos temporalmente ese ``tqdm``
por un envoltorio propio que, en cada paso, comprueba la cancelación y emite el progreso.
Se prefiere a reimplementar el bucle de segmentos (duplicaría la lógica de solapes/pesos de
Demucs) o a inferirlo del tiempo (impreciso). Demucs está fijado en 4.0.1; si una versión
futura no tuviera ese ``tqdm``, se degrada a progreso solo por latido, sin romper.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
import types
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from backend import config

from .device import select_device
from .model import MODEL_NAME, load_model

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
SAMPLE_RATE = 44100
SHIFTS = 1
OVERLAP = 0.25
HEARTBEAT_SECONDS = 2.0

ProgressCallback = Callable[[str, float, str], None]


class SeparationCancelled(Exception):
    """La separación se canceló a petición del usuario."""


class AudioReadError(RuntimeError):
    """No se pudo leer o convertir el archivo de audio."""


@dataclass
class SongResult:
    id: str
    path: Path
    meta: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- lectura de audio


def read_audio(path: Path, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Convierte cualquier entrada a WAV float 44,1 kHz estéreo con ffmpeg y la lee.

    Devuelve un array float32 de forma (2, muestras).
    """
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory(prefix="jamsplitter_") as tmp:
        wav = Path(tmp) / "input.wav"
        cmd = [
            ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(path),
            "-vn", "-ac", "2", "-ar", str(sample_rate), "-c:a", "pcm_f32le", "-f", "wav",
            str(wav),
        ]  # fmt: skip
        try:
            proc = subprocess.run(
                cmd, check=False, capture_output=True, text=True, errors="replace"
            )
        except OSError as exc:
            raise AudioReadError(f"No se pudo ejecutar ffmpeg: {exc}") from exc
        if proc.returncode != 0 or not wav.is_file():
            detail = (proc.stderr or "").strip().splitlines()
            raise AudioReadError(
                f"No se pudo leer el audio de «{Path(path).name}»"
                + (f": {detail[-1]}" if detail else ".")
            )
        data, sr = sf.read(str(wav), dtype="float32", always_2d=True)
    if sr != sample_rate or data.shape[0] == 0:
        raise AudioReadError(f"El archivo «{Path(path).name}» no contiene audio utilizable.")
    return np.ascontiguousarray(data.T)


# --------------------------------------------------------------------------- progreso


class _Reporter:
    """Emite progreso, comprueba cancelación y re-emite el último valor (latido)."""

    def __init__(self, callback: ProgressCallback | None, cancel_event: threading.Event | None):
        self._callback = callback
        self._cancel = cancel_event
        self._lock = threading.Lock()
        self._last: tuple[str, float, str] = ("loading_model", 0.0, "")
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None

    def check_cancel(self) -> None:
        if self._cancel is not None and self._cancel.is_set():
            raise SeparationCancelled("Separación cancelada.")

    def emit(self, stage: str, fraction: float, message: str) -> None:
        self.check_cancel()
        fraction = min(1.0, max(0.0, float(fraction)))
        with self._lock:
            self._last = (stage, fraction, message)
            if self._callback:
                self._callback(stage, fraction, message)

    def _beat(self, stop: threading.Event) -> None:
        while not stop.wait(HEARTBEAT_SECONDS):
            with self._lock:
                if stop.is_set() or not self._callback:
                    return
                try:
                    self._callback(*self._last)
                except Exception:
                    logger.exception("Error en el callback de progreso (latido)")

    @contextlib.contextmanager
    def heartbeat(self) -> Iterator[None]:
        stop = threading.Event()
        thread = threading.Thread(target=self._beat, args=(stop,), name="heartbeat", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=5)


_patch_lock = threading.Lock()


@contextlib.contextmanager
def _demucs_progress(step: Callable[[float], None], passes: int) -> Iterator[None]:
    """Sustituye ``demucs.apply.tqdm`` por un envoltorio que llama a ``step(fracción)``."""
    import demucs.apply as demucs_apply

    if not hasattr(demucs_apply, "tqdm"):
        logger.warning("demucs.apply no usa tqdm; el progreso será solo por latido.")
        yield
        return

    counter = {"pass": 0}

    def wrapper(iterable, *args, **kwargs):
        items = list(iterable)
        total = max(len(items), 1)
        index = counter["pass"]
        counter["pass"] += 1
        for i, item in enumerate(items):
            step((index + i / total) / passes)  # comprueba cancelación antes de calcular
            yield item
        step((index + 1) / passes)

    with _patch_lock:
        original = demucs_apply.tqdm
        demucs_apply.tqdm = types.SimpleNamespace(tqdm=wrapper)
        try:
            yield
        finally:
            demucs_apply.tqdm = original


# --------------------------------------------------------------------------- separación


def _run_model(model, wav: np.ndarray, device: str, reporter: _Reporter) -> np.ndarray:
    """Normaliza, separa y des-normaliza. Devuelve (fuentes, canales, muestras) float32."""
    import torch
    from demucs.apply import apply_model

    ref = wav.mean(axis=0)
    mean = float(ref.mean())
    std = max(float(ref.std()), 1e-8)
    mix = torch.from_numpy(((wav - mean) / std).astype(np.float32))[None]

    def step(fraction: float) -> None:
        reporter.emit("separating", fraction, "Separando pistas")

    reporter.emit("separating", 0.0, "Separando pistas")
    with _demucs_progress(step, SHIFTS), torch.no_grad():
        out = apply_model(
            model, mix, shifts=SHIFTS, split=True, overlap=OVERLAP, progress=True, device=device
        )
    sources = out[0].detach().cpu().numpy().astype(np.float32)
    return sources * std + mean


def _release_gpu(model) -> None:
    with contextlib.suppress(Exception):
        model.to("cpu")
    with contextlib.suppress(Exception):
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()


def _write_meta(song_dir: Path, meta: dict[str, Any]) -> None:
    tmp = song_dir / "meta.json.tmp"
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, song_dir / "meta.json")


def separate(
    input_path: str | os.PathLike[str],
    *,
    device: str | None = None,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    library_dir: str | os.PathLike[str] | None = None,
) -> SongResult:
    """Separa ``input_path`` y guarda el resultado en ``library_dir/<id>/``.

    ``on_progress(stage, fraction, message)`` con stage en ``loading_model``, ``separating``,
    ``saving`` y ``done``; puede llamarse desde otro hilo (latido cada ~2 s al separar).
    Lanza ``SeparationCancelled`` si ``cancel_event`` se activa (y borra lo creado).
    """
    source = Path(input_path)
    if not source.is_file():
        raise FileNotFoundError(f"No existe el archivo: {source}")
    device = device or select_device()
    library = Path(library_dir) if library_dir is not None else config.library_dir()

    reporter = _Reporter(on_progress, cancel_event)
    started = time.monotonic()
    song_id = uuid.uuid4().hex
    song_dir = library / song_id
    stems_dir = song_dir / "stems"
    stems_dir.mkdir(parents=True)

    suffix = source.suffix.lower()
    meta: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id": song_id,
        "title": source.stem,
        "original_filename": source.name,
        "duration_seconds": None,
        "sample_rate": SAMPLE_RATE,
        "model": MODEL_NAME,
        "device": device,
        "fallback_from": None,
        "elapsed_seconds": None,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "stems": [],
        "clipped_stems": [],
        "status": "error",
    }

    try:
        reporter.emit("loading_model", 0.0, "Leyendo el audio")
        shutil.copy2(source, song_dir / f"original{suffix}")
        wav = read_audio(source)
        meta["duration_seconds"] = round(wav.shape[1] / SAMPLE_RATE, 3)
        reporter.emit("loading_model", 0.3, "Cargando el modelo")
        model = load_model()
        reporter.emit("loading_model", 1.0, "Modelo cargado")

        with reporter.heartbeat():
            try:
                sources = _run_model(model, wav, device, reporter)
            except SeparationCancelled:
                raise
            except Exception as exc:
                if device == "cpu":
                    raise
                logger.warning("Falló la separación en %s (%s); se reintenta en cpu.", device, exc)
                _release_gpu(model)
                meta["fallback_from"] = device
                meta["device"] = "cpu"
                reporter.emit("separating", 0.0, f"Fallo en {device}; reintentando en CPU")
                sources = _run_model(model, wav, "cpu", reporter)

        names = list(model.sources)
        for i, name in enumerate(names):
            reporter.emit("saving", i / len(names), f"Guardando {name}")
            data = sources[i].T  # (muestras, canales)
            if float(np.max(np.abs(data))) > 1.0:
                logger.warning("La pista %s superaba [-1, 1]; se recorta.", name)
                meta["clipped_stems"].append(name)
                data = np.clip(data, -1.0, 1.0)
            sf.write(str(stems_dir / f"{name}.flac"), data, SAMPLE_RATE, subtype="PCM_24")
            meta["stems"].append(name)

        meta["status"] = "ready"
        meta["elapsed_seconds"] = round(time.monotonic() - started, 2)
        reporter.emit("saving", 1.0, "Guardando metadatos")
        _write_meta(song_dir, meta)
        reporter.emit("done", 1.0, "Listo")
        return SongResult(id=song_id, path=song_dir, meta=meta)

    except SeparationCancelled:
        shutil.rmtree(song_dir, ignore_errors=True)
        raise
    except BaseException as exc:
        # Error real: se conserva la carpeta con status "error" para poder mostrarlo.
        shutil.rmtree(stems_dir, ignore_errors=True)
        meta["status"] = "error"
        meta["stems"] = []
        meta["error"] = str(exc) or exc.__class__.__name__
        meta["elapsed_seconds"] = round(time.monotonic() - started, 2)
        with contextlib.suppress(Exception):
            _write_meta(song_dir, meta)
        raise
