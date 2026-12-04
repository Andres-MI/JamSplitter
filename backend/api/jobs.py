"""Cola de trabajos de separación: un hilo trabajador, FIFO, un trabajo a la vez.

Estados del trabajo: ``queued`` -> ``running`` -> ``done`` | ``error`` | ``cancelled``.
Cancelar un trabajo (en cola o en ejecución) borra la canción asociada.

Punto de enganche para análisis posteriores (p. ej. BPM, tarea 2.3): ``post_processes`` es una
lista de funciones ``f(library, song_id, cancel_event)`` que se ejecutan, en orden y en el hilo
trabajador, tras separar con éxito (etapa ``analyzing``). Un fallo en un post-proceso se registra
y se guarda en ``meta["warnings"]`` pero no invalida la separación.
"""

from __future__ import annotations

import collections
import contextlib
import logging
import math
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from backend.library import Library, LibraryError

logger = logging.getLogger(__name__)

# runner(song_id, on_progress, cancel_event): separa la canción (lanza SeparationCancelled, etc.)
Runner = Callable[[str, Callable[[str, float, str], None], threading.Event], None]
PostProcess = Callable[[Library, str, threading.Event], None]

ACTIVE = ("queued", "running")
HEARTBEAT_SECONDS = 2.0  # latido durante los post-procesos (el motor tiene el suyo al separar)


class JobCancelEvent(threading.Event):
    """``Event`` de cancelación. ``interrupted`` distingue el cierre de la app (la canción se
    conserva con error reintentable) de la cancelación del usuario (la canción se borra)."""

    def __init__(self) -> None:
        super().__init__()
        self.interrupted = False


MAX_FINISHED_KEPT = 100


@dataclass
class Job:
    id: str
    song_id: str
    kind: str = "separate"  # "separate" | "analyze" (solo post-procesos; la canción nunca se borra)
    status: str = "queued"
    stage: str = "queued"
    fraction: float = 0.0
    message: str = "En cola"
    error: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    started_at: str | None = None
    finished_at: str | None = None
    updated_at: str = field(default_factory=lambda: _now())
    cancel_event: JobCancelEvent = field(default_factory=JobCancelEvent, repr=False)
    finished: threading.Event = field(default_factory=threading.Event, repr=False)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def default_runner(library: Library) -> Runner:
    def run(song_id, on_progress, cancel_event):
        # imports perezosos (torch es lento de cargar)
        from backend.separation import model
        from backend.separation.engine import SeparationCancelled, separate_song

        if not model.is_model_ready():  # primer uso: se descarga el modelo (~55 MB)

            def on_download(done: int, total: int) -> None:
                if cancel_event.is_set():
                    raise SeparationCancelled("Separación cancelada.")
                on_progress(
                    "loading_model", done / total * 0.3 if total else 0.0, "Descargando el modelo"
                )

            model.ensure_model(on_download)
        separate_song(
            song_id, on_progress=on_progress, cancel_event=cancel_event, library_dir=library.root
        )

    return run


class JobManager:
    def __init__(
        self,
        library: Library,
        runner: Runner | None = None,
        post_processes: Sequence[PostProcess] = (),
    ):
        self.library = library
        self.runner = runner or default_runner(library)
        self.post_processes = list(post_processes)
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._jobs: dict[str, Job] = {}
        self._queue: collections.deque[str] = collections.deque()
        self._thread: threading.Thread | None = None
        self._stopping = False

    # -- ciclo de vida

    def _ensure_thread(self) -> None:  # con el lock tomado
        if self._thread is None or not self._thread.is_alive():
            self._stopping = False
            self._thread = threading.Thread(target=self._worker, name="jobs", daemon=True)
            self._thread.start()

    def shutdown(self, timeout: float = 10.0) -> None:
        """Cierre de la app: avisa al trabajo en ejecución (que NO es una cancelación del
        usuario: la canción queda en ``error`` «Interrumpida al cerrar la app», reintentable) y
        espera al hilo. Lo que seguía en cola se marca como interrumpido al arrancar."""
        with self._lock:
            self._stopping = True
            for job in self._jobs.values():
                if job.status in ACTIVE:
                    job.cancel_event.interrupted = job.status == "running"
                    job.cancel_event.set()
            self._wake.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(timeout)

    # -- API pública

    def submit(self, song_id: str, kind: str = "separate") -> Job:
        with self._lock:
            for job in self._jobs.values():
                if job.song_id == song_id and job.status in ACTIVE:
                    raise ValueError("La canción ya tiene un trabajo activo.")
            job = Job(id=uuid.uuid4().hex, song_id=song_id, kind=kind)
            self._jobs[job.id] = job
            self._queue.append(job.id)
            self._trim()
            self._ensure_thread()
            self._wake.notify()
            return job

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return self._to_dict(job) if job else None

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._to_dict(j) for j in self._jobs.values()]

    def active_for_song(self, song_id: str) -> dict[str, Any] | None:
        with self._lock:
            for job in self._jobs.values():
                if job.song_id == song_id and job.status in ACTIVE:
                    return self._to_dict(job)
        return None

    def queued_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.status in ACTIVE)

    def cancel(self, job_id: str, wait: float = 0.0) -> dict[str, Any] | None:
        """Cancela un trabajo. En cola: se marca y se borra la canción; en ejecución: se avisa
        al motor y el hilo trabajador lo termina (``wait`` segundos de espera opcional)."""
        queued_song: str | None = None
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.status == "queued":
                with contextlib.suppress(ValueError):
                    self._queue.remove(job.id)
                job.cancel_event.set()
                self._finish(job, "cancelled", "Cancelado")
                if job.kind == "separate":
                    queued_song = job.song_id
            elif job.status == "running":
                if not self._stopping:
                    job.cancel_event.interrupted = False
                job.cancel_event.set()
                job.message = "Cancelando"
        if queued_song:
            with contextlib.suppress(LibraryError):
                self.library.delete_song(queued_song)
        elif wait and job.status == "running":
            job.finished.wait(wait)
        return self.get(job_id)

    def cancel_song(self, song_id: str, wait: float = 15.0) -> bool:
        """Cancela el trabajo activo de una canción (si lo hay) y espera a que acabe."""
        with self._lock:
            ids = [j.id for j in self._jobs.values() if j.song_id == song_id and j.status in ACTIVE]
        for job_id in ids:
            self.cancel(job_id, wait=wait)
        return bool(ids)

    # -- interno

    def _to_dict(self, job: Job) -> dict[str, Any]:
        position = None
        if job.status == "queued":
            position = list(self._queue).index(job.id) + 1 if job.id in self._queue else None
        return {
            "id": job.id,
            "song_id": job.song_id,
            "kind": job.kind,
            "status": job.status,
            "stage": job.stage,
            "fraction": job.fraction,
            "message": job.message,
            "error": job.error,
            "queue_position": position,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "updated_at": job.updated_at,
        }

    def _trim(self) -> None:  # con el lock tomado
        finished = [j for j in self._jobs.values() if j.status not in ACTIVE]
        for job in finished[: max(0, len(finished) - MAX_FINISHED_KEPT)]:
            del self._jobs[job.id]

    def _finish(self, job: Job, status: str, message: str, error: str | None = None) -> None:
        """Con el lock tomado."""
        job.status = status
        job.message = message
        job.error = error
        job.finished_at = _now()
        if status == "done":
            job.stage, job.fraction = "done", 1.0
        job.finished.set()

    def _progress(self, job: Job, stage: str, fraction: float, message: str) -> None:
        # Se llama desde el hilo trabajador y desde el hilo del latido del motor.
        with self._lock:
            if job.status == "running":
                job.stage, job.fraction, job.message = stage, float(fraction), message
                job.updated_at = _now()

    def _worker(self) -> None:
        while True:
            with self._lock:
                while not self._queue and not self._stopping:
                    self._wake.wait()
                if self._stopping:
                    return
                job = self._jobs[self._queue.popleft()]
                job.status, job.started_at = "running", _now()
                job.stage, job.message = "loading_model", "Iniciando"
            self._run_safely(job)

    def _run_safely(self, job: Job) -> None:
        """Ejecuta un trabajo sin que nada pueda matar al hilo trabajador ni dejar el trabajo en
        ``running``: cualquier fallo (incluido el del propio manejo de errores) acaba en
        ``error`` y el bucle sigue con el siguiente."""
        try:
            if job.kind == "analyze":
                self._run_analysis(job)
            else:
                self._run(job)
        except BaseException as exc:
            logger.exception("Fallo inesperado en el trabajo %s", job.id)
            error = str(exc) or exc.__class__.__name__
            with self._lock:
                if job.status == "running":
                    self._finish(job, "error", "Error", error)
            with contextlib.suppress(Exception):
                self.library.set_status(job.song_id, "error", error=error)
        finally:
            with self._lock:
                if job.status == "running":  # por si el except tampoco llegó a terminarlo
                    self._finish(job, "error", "Error", "Fallo interno del trabajo")

    def _run(self, job: Job) -> None:
        from backend.separation.engine import INTERRUPTED_MESSAGE, SeparationCancelled

        outcome, message, error = "done", "Listo", None
        try:
            self.runner(job.song_id, lambda *a: self._progress(job, *a), job.cancel_event)
            if job.cancel_event.is_set():
                raise SeparationCancelled("Separación cancelada.")
            self._post_process(job)
            if job.cancel_event.is_set():
                raise SeparationCancelled("Separación cancelada.")
        except (SeparationCancelled, KeyboardInterrupt):
            if job.cancel_event.interrupted:  # cierre de la app: se conserva, reintentable
                outcome, message, error = "error", "Interrumpida", INTERRUPTED_MESSAGE
                with contextlib.suppress(LibraryError):
                    self.library.set_status(job.song_id, "error", error=error)
            else:
                outcome, message = "cancelled", "Cancelado"
                with contextlib.suppress(LibraryError):
                    self.library.delete_song(job.song_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Trabajo %s fallido: %s", job.id, exc)
            outcome, message = "error", "Error"
            error = str(exc) or exc.__class__.__name__
            with contextlib.suppress(LibraryError):
                self.library.set_status(job.song_id, "error", error=error)
        with self._lock:
            self._finish(job, outcome, message, error)

    def _run_analysis(self, job: Job) -> None:
        """Re-análisis de una canción lista: la canción se conserva ante cancelación o error;
        el fallo queda en el trabajo (no en ``warnings``)."""
        from backend.separation.engine import SeparationCancelled

        outcome, message, error = "done", "Listo", None
        try:
            with self._heartbeat(job):
                for step in self.post_processes:
                    step(self.library, job.song_id, job.cancel_event)
            if job.cancel_event.is_set():
                raise SeparationCancelled("Análisis cancelado.")
        except (SeparationCancelled, KeyboardInterrupt):
            outcome, message = "cancelled", "Cancelado"
        except Exception as exc:  # noqa: BLE001
            logger.warning("Análisis %s fallido: %s", job.id, exc)
            outcome, message, error = "error", "Error", str(exc) or exc.__class__.__name__
        with self._lock:
            self._finish(job, outcome, message, error)

    @contextlib.contextmanager
    def _heartbeat(self, job: Job, interval: float | None = None):
        """Etapa ``analyzing``: mensaje inmediato y latido (cambia ``updated_at`` y avanza la
        fracción de forma asintótica, sin llegar nunca a 1) mientras dura el análisis."""
        interval = HEARTBEAT_SECONDS if interval is None else interval
        stop = threading.Event()
        started = time.monotonic()

        def beat() -> None:
            elapsed = time.monotonic() - started
            fraction = 0.9 * (1 - math.exp(-elapsed / 15))
            self._progress(job, "analyzing", fraction, "Analizando el tempo…")

        def loop() -> None:
            while not stop.wait(interval):
                beat()

        beat()
        thread = threading.Thread(target=loop, name="jobs-heartbeat", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(1.0)

    def _post_process(self, job: Job) -> None:
        with self._heartbeat(job):
            self._post_process_steps(job)

    def _post_process_steps(self, job: Job) -> None:
        from backend.separation.engine import SeparationCancelled

        for step in self.post_processes:
            try:
                step(self.library, job.song_id, job.cancel_event)
            except (SeparationCancelled, KeyboardInterrupt):
                raise  # cancelar durante «analyzing» = cancelar la separación
            except Exception as exc:  # noqa: BLE001
                logger.warning("Post-proceso %s falló: %s", getattr(step, "__name__", step), exc)
                with contextlib.suppress(LibraryError):
                    warnings = list(self.library.get_song(job.song_id).meta.get("warnings") or [])
                    warnings.append(f"{getattr(step, '__name__', 'análisis')}: {exc}")
                    self.library.update_meta(job.song_id, {"warnings": warnings})
            if job.cancel_event.is_set():
                raise SeparationCancelled("Separación cancelada.")


def wait_until(predicate: Callable[[], bool], timeout: float = 10.0, step: float = 0.01) -> bool:
    """Utilidad de tests: espera a que ``predicate`` sea verdadero."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(step)
    return predicate()
