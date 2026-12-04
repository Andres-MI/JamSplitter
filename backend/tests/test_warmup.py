import threading
import time

from backend.analysis import tempo, warmup


def test_synthetic_clicks_have_detectable_tempo():
    result = tempo.analyze_samples(warmup.synthetic_clicks(6.0, 120.0))
    assert abs(result.bpm - 120.0) < 2


def test_warm_up_makes_next_analysis_fast():
    warmup.warm_up()  # compila (o carga de la caché de numba) lo que usa el análisis
    started = time.monotonic()
    tempo.analyze_samples(warmup.synthetic_clicks(20.0, 97.0))
    assert time.monotonic() - started < 3.0


def test_start_warm_up_does_not_block(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(warmup, "warm_up", lambda: release.wait(5))
    started = time.monotonic()
    thread = warmup.start_warm_up()
    assert time.monotonic() - started < 0.5 and thread.is_alive() and thread.daemon
    release.set()
    thread.join(5)
    assert not thread.is_alive()


def test_warm_up_failure_is_swallowed(monkeypatch):
    def boom():
        raise RuntimeError("sin librosa")

    monkeypatch.setattr(warmup, "warm_up", boom)
    warmup.start_warm_up().join(5)  # no propaga ni deja el hilo colgado
