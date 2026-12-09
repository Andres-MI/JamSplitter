"""Gestión del modelo ``htdemucs_6s``: descarga, verificación y carga sin red.

Cómo localiza Demucs 4.0.1 los pesos: ``demucs.pretrained.get_model`` lee
``demucs/remote/files.txt`` (``5c90dfd2-34c22ccb.th`` bajo ``hybrid_transformer/``) y los baja
con ``torch.hub`` a la caché de torch; el nombre del archivo lleva, tras el guion, los primeros
8 hex de su SHA-256 (``check_checksum`` de ``demucs.repo``).

Aquí lo hacemos por nuestra cuenta, para controlar carpeta, progreso y reintentos:

* ``ensure_model`` descarga el ``.th`` a ``models_dir()`` (archivo temporal + renombrado),
  comprueba el prefijo SHA-256 que usa Demucs y además el SHA-256 completo fijado aquí.
* ``load_model`` NO usa ``get_model``/repos: lee el paquete con ``torch.load`` desde disco y lo
  construye con ``demucs.states.load_model(paquete)``, que acepta un dict ya cargado. Así no
  hay ninguna petición de red posible y tampoco hace falta un yaml ni dependemos de la caché
  de torch.hub. ``weights_only=False`` es necesario porque el paquete guarda la clase del
  modelo (las versiones recientes de torch usan ``weights_only=True`` por defecto y fallarían);
  es aceptable porque antes se verifica el SHA-256 completo del archivo.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import time
import urllib.error
import urllib.request
import warnings
from collections.abc import Callable
from pathlib import Path

from backend import config

logger = logging.getLogger(__name__)

MODEL_NAME = "htdemucs_6s"
MODEL_SIGNATURE = "5c90dfd2"
CHECKPOINT_NAME = "5c90dfd2-34c22ccb.th"
MODEL_URL = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/" + CHECKPOINT_NAME
# Prefijo que comprueba Demucs (lo que hay tras el guion del nombre del archivo).
MODEL_CHECKSUM_PREFIX = "34c22ccb"
# SHA-256 completo, calculado al fijar la versión (más estricto que el prefijo de Demucs).
MODEL_SHA256 = "34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd"

DOWNLOAD_RETRIES = 3
RETRY_DELAY_SECONDS = 2.0
_CHUNK = 1 << 20
_TIMEOUT = 30

ProgressCb = Callable[[int, int], None]  # (bytes_descargados, bytes_totales o 0 si se ignora)


class ModelNotAvailableError(RuntimeError):
    """El modelo no está en disco y no se ha podido descargar."""


def checkpoint_path() -> Path:
    return config.models_dir() / CHECKPOINT_NAME


def is_model_ready() -> bool:
    return checkpoint_path().is_file()


def _sha256(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(_CHUNK):
            sha.update(chunk)
    return sha.hexdigest()


def _verify(path: Path) -> None:
    digest = _sha256(path)
    if digest != MODEL_SHA256 or not digest.startswith(MODEL_CHECKSUM_PREFIX):
        raise ModelNotAvailableError(
            f"El archivo del modelo está dañado (suma de comprobación incorrecta): {path}"
        )


def _download_once(tmp: Path, progress_cb: ProgressCb | None) -> None:
    request = urllib.request.Request(MODEL_URL, headers={"User-Agent": "JamSplitter"})
    with urllib.request.urlopen(request, timeout=_TIMEOUT) as response, open(tmp, "wb") as out:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        if progress_cb:
            progress_cb(0, total)
        while chunk := response.read(_CHUNK):
            out.write(chunk)
            done += len(chunk)
            if progress_cb:
                progress_cb(done, total)
        if total and done != total:
            raise OSError(f"Descarga incompleta ({done} de {total} bytes).")


def ensure_model(progress_cb: ProgressCb | None = None) -> Path:
    """Garantiza que el modelo está en ``models_dir()``; lo descarga si falta.

    ``progress_cb(bytes_hechos, bytes_totales)`` se llama durante la descarga.
    Devuelve la ruta del checkpoint. Lanza ``ModelNotAvailableError`` si no se logra.
    """
    final = checkpoint_path()
    if final.is_file():
        return final
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = final.with_name(final.name + ".part")

    last_error: Exception | None = None
    for attempt in range(1, DOWNLOAD_RETRIES + 1):
        try:
            _download_once(tmp, progress_cb)
            _verify(tmp)
            tmp.replace(final)
            return final
        except (OSError, urllib.error.URLError, ModelNotAvailableError) as exc:
            last_error = exc
            logger.warning("Descarga del modelo, intento %d/%d: %s", attempt, DOWNLOAD_RETRIES, exc)
            if attempt < DOWNLOAD_RETRIES:
                time.sleep(RETRY_DELAY_SECONDS * attempt)
        finally:
            tmp.unlink(missing_ok=True)
    raise ModelNotAvailableError(
        "No se pudo descargar el modelo de separación (se necesita conexión a internet "
        "solo la primera vez). Comprueba tu conexión y vuelve a intentarlo. "
        f"Detalle: {last_error}"
    )


def install_from(source: Path) -> Path:
    """Copia un checkpoint ya disponible (p. ej. el incluido en el paquete) a ``models_dir()``.

    No hace nada si el modelo ya está en su sitio. La copia se verifica con el SHA-256 completo
    antes de renombrarla, así que nunca queda un archivo a medias o dañado."""
    final = checkpoint_path()
    if final.is_file():
        return final
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = final.with_name(final.name + ".copy")
    try:
        shutil.copyfile(source, tmp)
        _verify(tmp)
        tmp.replace(final)
    finally:
        tmp.unlink(missing_ok=True)
    logger.info("Modelo instalado desde el paquete en %s", final)
    return final


def load_model():
    """Carga ``htdemucs_6s`` desde ``models_dir()`` sin acceso a la red (en CPU, modo eval)."""
    path = checkpoint_path()
    if not path.is_file():
        raise ModelNotAvailableError(
            "El modelo de separación no está descargado. Descárgalo con conexión a internet "
            "(se hace automáticamente la primera vez que separas una canción)."
        )
    _verify(path)

    import torch
    from demucs.states import load_model as demucs_load_model

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        package = torch.load(path, map_location="cpu", weights_only=False)
    model = demucs_load_model(package)
    model.eval()
    return model
