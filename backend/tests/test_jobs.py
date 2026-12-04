import io
import threading
import time

import pytest

from backend.api.jobs import JobManager, wait_until
from backend.library import Library
from backend.separation.engine import SeparationCancelled


@pytest.fixture
def lib(tmp_path):
    return Library(tmp_path / "lib")


def make_song(lib, name="a.wav"):
    return lib.create_song(io.BytesIO(b"x"), name)


class Recorder:
    """Runner falso: registra el orden y la concurrencia."""

    def __init__(self, lib, hold=None):
        self.lib = lib
        self.order = []
        self.current = 0
        self.max_concurrent = 0
        self.hold = hold  # evento que bloquea el trabajo hasta que se active
        self.started = threading.Event()
        self._lock = threading.Lock()

    def __call__(self, song_id, on_progress, cancel_event):
        with self._lock:
            self.current += 1
            self.max_concurrent = max(self.max_concurrent, self.current)
            self.order.append(song_id)
        self.started.set()
        try:
            self.lib.set_status(song_id, "processing")
            on_progress("separating", 0.5, "mitad")
            if self.hold is not None:
                while not self.hold.wait(0.01):
                    if cancel_event.is_set():
                        self.lib.delete_song(song_id)
                        raise SeparationCancelled("cancelada")
            self.lib.set_status(song_id, "ready")
        finally:
            with self._lock:
                self.current -= 1


def test_fifo_one_at_a_time(lib):
    runner = Recorder(lib)
    manager = JobManager(lib, runner)
    songs = [make_song(lib) for _ in range(5)]
    jobs = [manager.submit(s.id) for s in songs]
    assert wait_until(lambda: all(manager.get(j.id)["status"] == "done" for j in jobs))
    assert runner.order == [s.id for s in songs]
    assert runner.max_concurrent == 1
    assert all(manager.get(j.id)["fraction"] == 1.0 for j in jobs)
    manager.shutdown()


def test_states_and_queue_position(lib):
    gate = threading.Event()
    runner = Recorder(lib, hold=gate)
    manager = JobManager(lib, runner)
    a, b = make_song(lib), make_song(lib)
    ja, jb = manager.submit(a.id), manager.submit(b.id)
    assert runner.started.wait(5)
    assert manager.get(ja.id)["status"] == "running"
    assert manager.get(jb.id)["status"] == "queued" and manager.get(jb.id)["queue_position"] == 1
    assert manager.queued_count() == 2
    assert manager.active_for_song(a.id)["id"] == ja.id
    with pytest.raises(ValueError):
        manager.submit(a.id)  # ya tiene trabajo activo
    gate.set()
    assert wait_until(lambda: manager.queued_count() == 0)
    assert manager.get(jb.id)["status"] == "done" and manager.active_for_song(a.id) is None
    assert manager.get("noexiste") is None and manager.cancel("noexiste") is None
    manager.shutdown()


def test_cancel_queued_deletes_song(lib):
    gate = threading.Event()
    runner = Recorder(lib, hold=gate)
    manager = JobManager(lib, runner)
    a, b, c = make_song(lib), make_song(lib), make_song(lib)
    manager.submit(a.id)
    jb, jc = manager.submit(b.id), manager.submit(c.id)
    assert runner.started.wait(5)
    result = manager.cancel(jb.id)
    assert result["status"] == "cancelled"
    assert not lib.song_dir(b.id).exists()
    gate.set()
    assert wait_until(lambda: manager.get(jc.id)["status"] == "done")
    assert b.id not in runner.order and runner.order == [a.id, c.id]
    manager.shutdown()


def test_cancel_running(lib):
    runner = Recorder(lib, hold=threading.Event())
    manager = JobManager(lib, runner)
    song = make_song(lib)
    job = manager.submit(song.id)
    assert runner.started.wait(5)
    manager.cancel(job.id, wait=5)
    assert wait_until(lambda: manager.get(job.id)["status"] == "cancelled")
    assert not lib.song_dir(song.id).exists()
    manager.shutdown()


def test_cancel_song_waits_for_job(lib):
    runner = Recorder(lib, hold=threading.Event())
    manager = JobManager(lib, runner)
    song = make_song(lib)
    job = manager.submit(song.id)
    assert runner.started.wait(5)
    assert manager.cancel_song(song.id, wait=5) is True
    assert manager.get(job.id)["status"] == "cancelled"
    assert manager.cancel_song(song.id) is False
    manager.shutdown()


def test_runner_error_marks_song_and_job(lib):
    def boom(song_id, on_progress, cancel_event):
        raise RuntimeError("fallo de prueba")

    manager = JobManager(lib, boom)
    song = make_song(lib)
    job = manager.submit(song.id)
    assert wait_until(lambda: manager.get(job.id)["status"] == "error")
    assert manager.get(job.id)["error"] == "fallo de prueba"
    meta = lib.get_song(song.id).meta
    assert meta["status"] == "error" and meta["error"] == "fallo de prueba"
    # el hilo sigue vivo: el siguiente trabajo se procesa
    manager.runner = Recorder(lib)
    job2 = manager.submit(make_song(lib).id)
    assert wait_until(lambda: manager.get(job2.id)["status"] == "done")
    manager.shutdown()


def test_progress_from_other_thread(lib):

    def runner(song_id, on_progress, cancel_event):
        def beat():
            on_progress("separating", 0.25, "latido")

        t = threading.Thread(target=beat)  # como el latido del motor
        t.start()
        t.join()
        on_progress("saving", 0.75, "guardando")
        time.sleep(0.2)

    manager = JobManager(lib, runner)
    job = manager.submit(make_song(lib).id)
    assert wait_until(lambda: manager.get(job.id)["stage"] == "saving")
    state = manager.get(job.id)
    assert (state["stage"], state["fraction"], state["message"]) == ("saving", 0.75, "guardando")
    assert wait_until(lambda: manager.get(job.id)["status"] == "done")
    manager.shutdown()


def test_progress_hammered_from_threads(lib):
    def runner(song_id, on_progress, cancel_event):
        threads = [
            threading.Thread(
                target=lambda: [on_progress("separating", 0.5, "x") for _ in range(300)]
            )
            for _ in range(4)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    manager = JobManager(lib, runner)
    reader_errors = []

    def reader():
        for _ in range(300):
            try:
                manager.list()
            except Exception as exc:  # noqa: BLE001
                reader_errors.append(exc)

    r = threading.Thread(target=reader)
    r.start()
    job = manager.submit(make_song(lib).id)
    assert wait_until(lambda: manager.get(job.id)["status"] == "done")
    r.join()
    assert reader_errors == []
    manager.shutdown()


def test_post_processes_run_after_success_and_failures_are_warnings(lib):
    calls = []

    def ok_step(library, song_id, cancel_event):
        calls.append(song_id)
        library.update_meta(song_id, {"bpm": 120})

    def bad_step(library, song_id, cancel_event):
        raise RuntimeError("no se pudo analizar")

    manager = JobManager(lib, Recorder(lib), post_processes=[ok_step, bad_step])
    song = make_song(lib)
    job = manager.submit(song.id)
    assert wait_until(lambda: manager.get(job.id)["status"] == "done")
    meta = lib.get_song(song.id).meta
    assert calls == [song.id] and meta["bpm"] == 120 and meta["status"] == "ready"
    assert "no se pudo analizar" in meta["warnings"][0]
    manager.shutdown()


def test_post_processes_skipped_on_error(lib):
    calls = []

    def boom(song_id, on_progress, cancel_event):
        raise RuntimeError("x")

    manager = JobManager(lib, boom, post_processes=[lambda *a: calls.append(1)])
    job = manager.submit(make_song(lib).id)
    assert wait_until(lambda: manager.get(job.id)["status"] == "error")
    assert calls == []
    manager.shutdown()


def test_default_runner_downloads_missing_model(lib, monkeypatch):
    from backend.api import jobs as jobs_module
    from backend.separation import engine, model

    calls = []
    monkeypatch.setattr(model, "is_model_ready", lambda: False)

    def fake_ensure(cb):
        cb(10, 100)
        calls.append("ensure")

    monkeypatch.setattr(model, "ensure_model", fake_ensure)
    monkeypatch.setattr(
        engine, "separate_song", lambda song_id, **kw: lib.set_status(song_id, "ready")
    )
    progress = []
    jobs_module.default_runner(lib)(
        make_song(lib).id, lambda *a: progress.append(a), threading.Event()
    )
    assert calls == ["ensure"] and progress == [
        ("loading_model", pytest.approx(0.03), "Descargando el modelo")
    ]
    cancel = threading.Event()
    cancel.set()
    monkeypatch.setattr(model, "ensure_model", lambda cb: cb(1, 2))
    with pytest.raises(SeparationCancelled):
        jobs_module.default_runner(lib)(make_song(lib).id, lambda *a: None, cancel)


# ---------------------------------------------------------------- robustez del hilo trabajador


def test_worker_survives_failing_error_handling(lib, monkeypatch):
    """Si hasta el manejo del error lanza (p. ej. PermissionError de os.replace), el trabajo
    acaba en error y el hilo sigue con el siguiente."""
    a, b = make_song(lib, "a.wav"), make_song(lib, "b.wav")
    original = lib.set_status

    def flaky(song_id, status, *args, **kw):
        if status == "error":
            raise PermissionError("os.replace denegado")
        return original(song_id, status, *args, **kw)

    def runner(song_id, on_progress, cancel_event):
        if song_id == a.id:
            raise RuntimeError("fallo del motor")
        lib.set_status(song_id, "ready")

    monkeypatch.setattr(lib, "set_status", flaky)
    manager = JobManager(lib, runner=runner)
    ja, jb = manager.submit(a.id), manager.submit(b.id)
    assert wait_until(lambda: manager.get(jb.id)["status"] == "done")
    first = manager.get(ja.id)
    assert first["status"] == "error" and first["finished_at"] and first["error"]
    assert manager._thread.is_alive()
    manager.shutdown()


def test_worker_survives_post_process_error_handling_failure(lib, monkeypatch):
    a = make_song(lib)

    def boom(*args):
        raise OSError("disco lleno")

    def step(library, song_id, cancel_event):
        raise RuntimeError("análisis roto")

    monkeypatch.setattr(lib, "get_song", boom)
    manager = JobManager(lib, runner=lambda s, p, c: None, post_processes=[step])
    job = manager.submit(a.id)
    assert wait_until(lambda: manager.get(job.id)["status"] not in ("queued", "running"))
    assert manager._thread.is_alive()
    manager.shutdown()


# ---------------------------------------------------------------- cancelar en «analyzing»


def _analysis_step(started, release=None):
    def step(library, song_id, cancel_event):
        started.set()
        while not cancel_event.is_set():
            time.sleep(0.01)
        from backend.separation.engine import SeparationCancelled

        raise SeparationCancelled("cancelado")

    return step


def test_cancel_during_analyzing_deletes_song_for_separate_jobs(lib):
    song = make_song(lib)
    started = threading.Event()
    manager = JobManager(
        lib,
        runner=lambda s, p, c: lib.set_status(s, "ready"),
        post_processes=[_analysis_step(started)],
    )
    job = manager.submit(song.id)
    assert started.wait(5) and manager.get(job.id)["stage"] == "analyzing"
    manager.cancel(job.id, wait=5)
    assert manager.get(job.id)["status"] == "cancelled"
    assert not lib.song_dir(song.id).exists()
    manager.shutdown()


def test_cancel_during_analyzing_keeps_song_for_analyze_jobs(lib):
    song = make_song(lib)
    lib.set_status(song.id, "ready")
    started = threading.Event()
    manager = JobManager(lib, runner=lambda s, p, c: None, post_processes=[_analysis_step(started)])
    job = manager.submit(song.id, kind="analyze")
    assert started.wait(5)
    manager.cancel(job.id, wait=5)
    assert manager.get(job.id)["status"] == "cancelled"
    assert lib.get_song(song.id).meta["status"] == "ready"
    manager.shutdown()


def test_cancel_set_after_post_process_returns_still_cancels(lib):
    song = make_song(lib)

    def step(library, song_id, cancel_event):
        cancel_event.set()  # ignora la cancelación y termina «bien»

    manager = JobManager(
        lib, runner=lambda s, p, c: lib.set_status(s, "ready"), post_processes=[step]
    )
    job = manager.submit(song.id)
    assert wait_until(lambda: manager.get(job.id)["status"] == "cancelled")
    assert not lib.song_dir(song.id).exists()
    manager.shutdown()


# ---------------------------------------------------------------- cierre limpio


def test_shutdown_interrupts_instead_of_cancelling(lib):
    from backend.separation.engine import INTERRUPTED_MESSAGE

    song = make_song(lib)
    started = threading.Event()

    def runner(song_id, on_progress, cancel_event):
        # imita al motor real: ante la cancelación decide según ``interrupted``
        lib.set_status(song_id, "processing")
        started.set()
        while not cancel_event.is_set():
            time.sleep(0.01)
        raise SeparationCancelled("x")

    manager = JobManager(lib, runner=runner)
    job = manager.submit(song.id)
    assert started.wait(5)
    manager.shutdown()
    state = manager.get(job.id)
    assert state["status"] == "error" and state["error"] == INTERRUPTED_MESSAGE
    meta = lib.get_song(song.id).meta  # NO se borró
    assert meta["status"] == "error" and meta["error"] == INTERRUPTED_MESSAGE


def test_engine_keeps_song_when_interrupted(tmp_path, data_dir, fake_separation):
    from conftest import wav_bytes

    from backend.api.jobs import JobCancelEvent
    from backend.separation.engine import INTERRUPTED_MESSAGE, separate_song

    lib = Library(tmp_path / "lib")
    song = lib.create_song(io.BytesIO(wav_bytes(1.0)), "a.wav")
    event = JobCancelEvent()
    event.interrupted = True
    event.set()
    with pytest.raises(SeparationCancelled):
        separate_song(song.id, cancel_event=event, library_dir=lib.root)
    assert lib.get_song(song.id).meta["error"] == INTERRUPTED_MESSAGE
    plain = JobCancelEvent()
    plain.set()
    with pytest.raises(SeparationCancelled):
        separate_song(song.id, cancel_event=plain, library_dir=lib.root)
    assert not lib.song_dir(song.id).exists()


def test_heartbeat_updates_during_analyzing(lib, monkeypatch):
    import backend.api.jobs as jobs_mod

    monkeypatch.setattr(jobs_mod, "HEARTBEAT_SECONDS", 0.05)
    song = make_song(lib)
    release = threading.Event()

    def step(library, song_id, cancel_event):
        release.wait(5)

    manager = JobManager(
        lib, runner=lambda s, p, c: lib.set_status(s, "ready"), post_processes=[step]
    )
    job = manager.submit(song.id)
    assert wait_until(lambda: manager.get(job.id)["stage"] == "analyzing")
    first = manager.get(job.id)
    assert first["message"] == "Analizando el tempo…"
    assert wait_until(lambda: manager.get(job.id)["fraction"] > first["fraction"] + 0.001)
    assert manager.get(job.id)["updated_at"] >= first["updated_at"]
    release.set()
    assert wait_until(lambda: manager.get(job.id)["status"] == "done")
    manager.shutdown()
