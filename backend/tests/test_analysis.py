import io
import threading

import numpy as np
import pytest
import soundfile as sf
from conftest import LOCAL, SOURCES
from fastapi.testclient import TestClient

from backend import config
from backend.analysis import NoRhythmError, analyze_song, analyze_tempo
from backend.analysis.tempo import SAMPLE_RATE, fold_octave
from backend.api import create_app
from backend.api.jobs import wait_until
from backend.library import Library
from backend.separation.engine import SeparationCancelled

OFFSET = 0.37


def click_track(bpm, offset=OFFSET, seconds=30.0, sr=SAMPLE_RATE, amp=0.8):
    y = np.zeros(int(seconds * sr), dtype=np.float32)
    n = int(0.02 * sr)
    k = np.arange(n) / sr
    click = (amp * np.sin(2 * np.pi * 1000 * k) * np.exp(-k * 200)).astype(np.float32)
    t = offset
    while t < seconds - 0.05:
        i = round(t * sr)
        y[i : i + n] += click[: len(y) - i]
        t += 60.0 / bpm
    return y


def drum_pattern(bpm, offset=OFFSET, seconds=30.0, sr=SAMPLE_RATE):
    """Bombo en 1 y 3, caja en 2 y 4, hi-hat a corcheas (ruido con envolvente)."""
    rng = np.random.default_rng(1)
    y = np.zeros(int(seconds * sr), dtype=np.float32)
    beat = 60.0 / bpm

    def hit(t, freq, decay, amp, noise=0.0):
        n = int(0.15 * sr)
        k = np.arange(n) / sr
        s = np.sin(2 * np.pi * freq * k) * (1 - noise) + rng.standard_normal(n) * noise
        i = round(t * sr)
        if i + n < len(y):
            y[i : i + n] += (amp * s * np.exp(-k * decay)).astype(np.float32)

    for b in range(int((seconds - offset) / beat)):
        t = offset + b * beat
        hit(t, 60, 25, 0.9 if b % 4 == 0 or b % 4 == 2 else 0.0)
        if b % 4 in (1, 3):
            hit(t, 200, 30, 0.7, noise=0.6)
        hit(t, 8000, 120, 0.15, noise=0.95)
        hit(t + beat / 2, 8000, 120, 0.1, noise=0.95)
    return y


@pytest.mark.parametrize("bpm", [90, 120, 150])
def test_click_tracks(bpm):
    result = analyze_tempo(click_track(bpm))
    assert abs(result.bpm - bpm) <= 1
    assert abs(result.first_beat_seconds - OFFSET) <= 0.03
    assert 0.5 <= result.confidence <= 1.0


def test_result_is_rounded_to_a_tenth():
    result = analyze_tempo(click_track(123))
    assert result.bpm == round(result.bpm, 1) and abs(result.bpm - 123) <= 1


def test_drum_pattern():
    result = analyze_tempo(drum_pattern(100))
    assert abs(result.bpm - 100) <= 1
    assert abs(result.first_beat_seconds - OFFSET) <= 0.03


def test_analyze_file_path_and_stereo_array(tmp_path):
    y = click_track(120, sr=44100)
    path = tmp_path / "x.flac"
    sf.write(str(path), np.stack([y, y], axis=1), 44100)  # otra frecuencia: se remuestrea
    from_file = analyze_tempo(path)
    assert abs(from_file.bpm - 120) <= 1 and abs(from_file.first_beat_seconds - OFFSET) <= 0.03
    assert abs(analyze_tempo(np.stack([y, y]), sr=44100).bpm - 120) <= 1


def test_only_first_90_seconds_are_analyzed(tmp_path):
    path = tmp_path / "long.flac"
    sf.write(str(path), click_track(120, seconds=200), SAMPLE_RATE)
    assert abs(analyze_tempo(path).bpm - 120) <= 1


def test_octave_rule_is_conservative():
    assert fold_octave(60) == 120 and fold_octave(200) == 100 and fold_octave(30) == 120
    for inside in (70, 90, 120, 180):  # dentro del rango no se toca
        assert fold_octave(inside) == inside


def test_silence_raises_controlled_error():
    with pytest.raises(NoRhythmError):
        analyze_tempo(np.zeros(SAMPLE_RATE * 10, dtype=np.float32))
    with pytest.raises(NoRhythmError):
        analyze_tempo(np.zeros(100, dtype=np.float32))


def test_noise_gives_low_confidence():
    noise = (np.random.default_rng(0).standard_normal(SAMPLE_RATE * 20) * 0.1).astype(np.float32)
    try:
        result = analyze_tempo(noise)
    except NoRhythmError:
        return
    assert result.confidence < 0.5


def test_cancelled_analysis():
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(SeparationCancelled):
        analyze_tempo(click_track(120), cancel_event=cancel)


# ----------------------------------------------------------------- post-proceso y API


def write_song(library, drums, others=(), silent_drums=False):
    """Crea una canción lista con pistas FLAC sintéticas."""
    song = library.create_song(io.BytesIO(b"x"), "cancion.wav")
    stems = library.stems_dir(song.id)
    stems.mkdir(parents=True)
    tracks = {"drums": drums * (0.0 if silent_drums else 1.0)}
    for name in SOURCES[1:]:
        tracks[name] = others[0] if name == "bass" and others else np.zeros_like(drums)
    for name, data in tracks.items():
        sf.write(str(stems / f"{name}.flac"), data, SAMPLE_RATE, subtype="PCM_24")
    library.set_status(song.id, "ready", stems=list(tracks), duration_seconds=30.0)
    return song.id


def test_postprocess_prefers_drums(data_dir):
    library = Library(data_dir)
    song_id = write_song(library, click_track(120))
    analyze_song(library, song_id, threading.Event())
    meta = library.get_song(song_id).meta
    assert meta["bpm_source"] == "drums" and abs(meta["bpm"] - 120) <= 1
    assert abs(meta["first_beat_seconds"] - OFFSET) <= 0.03 and meta["bpm_confidence"] > 0.5


def test_postprocess_falls_back_to_mix_without_drums(data_dir):
    library = Library(data_dir)
    song_id = write_song(library, click_track(90), others=[click_track(90)], silent_drums=True)
    analyze_song(library, song_id, threading.Event())
    meta = library.get_song(song_id).meta
    assert meta["bpm_source"] == "mix" and abs(meta["bpm"] - 90) <= 1


def test_postprocess_cancel_keeps_meta(data_dir):
    library = Library(data_dir)
    song_id = write_song(library, click_track(120))
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(SeparationCancelled):
        analyze_song(library, song_id, cancel)
    assert library.get_song(song_id).meta["bpm"] is None


@pytest.fixture
def make_client(data_dir, fake_separation):
    created = []

    def make(**kw):
        client = TestClient(create_app(config.Settings(), **kw), base_url=LOCAL)
        created.append(client)
        return client

    yield make
    for client in created:
        client.app.state.jobs.shutdown()


def click_wav(bpm=120, seconds=12.0):
    y = click_track(bpm, seconds=seconds, sr=44100)
    buf = io.BytesIO()
    sf.write(buf, np.stack([y, y], axis=1), 44100, format="WAV", subtype="FLOAT")
    return buf.getvalue()


def wait_done(client, job_id, status="done"):
    assert wait_until(lambda: client.get(f"/api/jobs/{job_id}").json()["status"] == status, 60)
    return client.get(f"/api/jobs/{job_id}").json()


def test_upload_runs_analysis_and_endpoint_reanalyzes(make_client):
    client = make_client(post_processes=[analyze_song])
    body = client.post("/api/songs", files={"file": ("c.wav", click_wav(), "audio/wav")}).json()
    wait_done(client, body["job"]["id"])
    song_id = body["song"]["id"]
    meta = client.get(f"/api/songs/{song_id}").json()
    assert meta["status"] == "ready" and abs(meta["bpm"] - 120) <= 1
    assert meta["bpm_source"] == "drums" and not meta.get("warnings")

    client.patch(f"/api/songs/{song_id}", json={"bpm": 100})
    resp = client.post(f"/api/songs/{song_id}/analyze")
    assert resp.status_code == 202 and resp.json()["job"]["kind"] == "analyze"
    wait_done(client, resp.json()["job"]["id"])
    meta = client.get(f"/api/songs/{song_id}").json()
    assert abs(meta["bpm"] - 120) <= 1 and meta["bpm_source"] == "drums"


def test_analyze_conflicts_and_errors(make_client):
    client = make_client(post_processes=[analyze_song])
    assert client.post(f"/api/songs/{'0' * 32}/analyze").status_code == 404
    gate = threading.Event()

    def runner(song_id, on_progress, cancel_event):
        gate.wait(10)

    client = make_client(runner=runner)
    song_id = client.post("/api/songs", files={"file": ("c.wav", click_wav(), "audio/wav")}).json()[
        "song"
    ]["id"]
    assert client.post(f"/api/songs/{song_id}/analyze").status_code == 409  # no está lista
    gate.set()


def test_analyze_failure_keeps_song_ready(make_client):
    def boom(library, song_id, cancel_event):
        raise RuntimeError("sin pulso")

    client = make_client(post_processes=[boom])
    body = client.post("/api/songs", files={"file": ("c.wav", click_wav(), "audio/wav")}).json()
    wait_done(client, body["job"]["id"])
    song_id = body["song"]["id"]
    assert "sin pulso" in client.get(f"/api/songs/{song_id}").json()["warnings"][0]
    job = client.post(f"/api/songs/{song_id}/analyze").json()["job"]
    result = wait_done(client, job["id"], "error")
    assert "sin pulso" in result["error"]
    assert client.get(f"/api/songs/{song_id}").json()["status"] == "ready"


def test_cancel_analyze_job_keeps_song(make_client):
    started = threading.Event()

    def slow(library, song_id, cancel_event):
        if started.is_set():  # primera llamada (tras separar): inmediata; después: espera
            cancel_event.wait(10)
            raise SeparationCancelled("cancelado")
        started.set()

    client = make_client(post_processes=[slow])
    body = client.post("/api/songs", files={"file": ("c.wav", click_wav(), "audio/wav")}).json()
    wait_done(client, body["job"]["id"])
    song_id = body["song"]["id"]
    job = client.post(f"/api/songs/{song_id}/analyze").json()["job"]
    assert wait_until(lambda: client.get(f"/api/jobs/{job['id']}").json()["stage"] == "analyzing")
    client.delete(f"/api/jobs/{job['id']}")
    wait_done(client, job["id"], "cancelled")
    assert client.get(f"/api/songs/{song_id}").status_code == 200


def test_patch_bpm_and_first_beat(make_client):
    client = make_client()
    body = client.post("/api/songs", files={"file": ("c.wav", click_wav(), "audio/wav")}).json()
    wait_done(client, body["job"]["id"])
    url = f"/api/songs/{body['song']['id']}"
    duration = client.get(url).json()["duration_seconds"]
    meta = client.patch(url, json={"bpm": 133.5, "first_beat_seconds": 0.25}).json()
    assert meta["bpm"] == 133.5 and meta["first_beat_seconds"] == 0.25
    assert meta["bpm_source"] == "manual"
    for bad in (
        {"bpm": 19.9},
        {"bpm": 300.1},
        {"bpm": "rápido"},
        {"first_beat_seconds": -0.1},
        {"first_beat_seconds": duration},
        {"first_beat_seconds": duration + 5},
    ):
        assert client.patch(url, json=bad).status_code == 422, bad
    assert client.get(url).json()["bpm"] == 133.5


def test_cli_analysis_failure_is_a_warning(data_dir):
    from backend.separation.__main__ import _analyze

    library = Library(data_dir)
    song_id = write_song(library, click_track(120))

    def boom(lib, sid, cancel):
        raise RuntimeError("fallo")

    song = library.get_song(song_id)
    assert "fallo" in _analyze(song, [boom], threading.Event())
    assert _analyze(song, [analyze_song], threading.Event()) is None
    assert abs(library.get_song(song_id).meta["bpm"] - 120) <= 1
