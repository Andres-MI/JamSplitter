import json
import subprocess
import threading
import time
from types import SimpleNamespace

import imageio_ffmpeg
import numpy as np
import pytest
import soundfile as sf
import torch

from backend.separation import engine

SOURCES = ["drums", "bass", "other", "vocals", "guitar", "piano"]


def make_audio(path, fmt="wav", seconds=1.0, rate=44100, channels=2):
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i",
           f"sine=frequency=440:duration={seconds}:sample_rate={rate}", "-ac", str(channels)]  # fmt: skip
    if fmt == "mp3":
        cmd += ["-c:a", "libmp3lame"]
    subprocess.run([*cmd, str(path)], check=True)
    return path


class FakeModel:
    sources = SOURCES
    samplerate = 44100

    def to(self, device):
        return self


def fake_apply(scale=0.1, segments=4, sleep=0.0, fail_on=()):
    """apply_model falso: itera el tqdm de demucs.apply como lo haría el real."""

    def apply(model, mix, device=None, **kwargs):
        import demucs.apply as demucs_apply

        if device in fail_on:
            raise RuntimeError("CUDA out of memory")
        for _ in demucs_apply.tqdm.tqdm(range(segments)):
            time.sleep(sleep)
        return mix[:, None].repeat(1, len(SOURCES), 1, 1) * scale

    return apply


@pytest.fixture
def audio(tmp_path):
    return make_audio(tmp_path / "Mi canción.wav", seconds=1.0)


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(engine, "load_model", lambda: FakeModel())
    monkeypatch.setattr("demucs.apply.apply_model", fake_apply())


def run(audio, tmp_path, **kw):
    return engine.separate(
        audio, library_dir=tmp_path / "lib", device=kw.pop("device", "cpu"), **kw
    )


def test_read_wav(tmp_path):
    data = engine.read_audio(make_audio(tmp_path / "a.wav", seconds=1.0, rate=22050, channels=1))
    assert data.dtype == np.float32 and data.shape[0] == 2
    assert data.shape[1] == pytest.approx(44100, abs=100)
    np.testing.assert_allclose(data[0], data[1])


def test_read_mp3(tmp_path):
    data = engine.read_audio(make_audio(tmp_path / "a.mp3", "mp3", seconds=1.0))
    assert data.shape[0] == 2
    assert data.shape[1] == pytest.approx(44100, abs=4000)  # padding del codificador
    assert np.abs(data).max() > 0.05


def test_read_invalid(tmp_path):
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"no es audio")
    with pytest.raises(engine.AudioReadError):
        engine.read_audio(bad)


def test_output_structure_and_meta(audio, tmp_path, patched):
    events = []
    result = run(audio, tmp_path, on_progress=lambda *a: events.append(a))
    assert result.path == tmp_path / "lib" / result.id
    assert (result.path / "original.wav").is_file()
    flacs = sorted(p.stem for p in (result.path / "stems").glob("*.flac"))
    assert flacs == sorted(SOURCES)
    info = sf.info(str(result.path / "stems" / "bass.flac"))
    assert info.subtype == "PCM_24" and info.samplerate == 44100 and info.channels == 2
    meta = json.loads((result.path / "meta.json").read_text(encoding="utf-8"))
    assert meta == result.meta
    assert meta["schema_version"] == 1 and meta["status"] == "ready"
    assert meta["id"] == result.id and len(result.id) == 32
    assert meta["title"] == "Mi canción" and meta["original_filename"] == "Mi canción.wav"
    assert meta["model"] == "htdemucs_6s" and meta["device"] == "cpu"
    assert meta["fallback_from"] is None and meta["stems"] == SOURCES
    assert meta["duration_seconds"] == pytest.approx(1.0, abs=0.01)
    assert meta["sample_rate"] == 44100 and meta["created_at"].endswith("+00:00")
    assert info.frames == pytest.approx(44100, abs=100)
    assert not (result.path / "meta.json.tmp").exists()
    stages = [e[0] for e in events]
    assert stages[0] == "loading_model" and stages[-1] == "done"
    assert {"separating", "saving"} <= set(stages)
    order = ["loading_model", "separating", "saving", "done"]
    assert [order.index(s) for s in stages] == sorted(order.index(s) for s in stages)
    sep = [e[1] for e in events if e[0] == "separating"]
    assert sep == sorted(sep) and sep[-1] == 1.0


def test_denormalization_restores_level(audio, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "load_model", lambda: FakeModel())
    monkeypatch.setattr("demucs.apply.apply_model", fake_apply(scale=1.0))
    result = run(audio, tmp_path)
    original, _ = sf.read(str(audio), dtype="float32")
    stem, _ = sf.read(str(result.path / "stems" / "drums.flac"), dtype="float32")
    n = min(len(original), len(stem))
    np.testing.assert_allclose(stem[:n], original[:n], atol=1e-4)


def test_clipping_is_clamped_and_recorded(audio, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "load_model", lambda: FakeModel())
    monkeypatch.setattr("demucs.apply.apply_model", fake_apply(scale=20.0))
    result = run(audio, tmp_path)
    assert result.meta["clipped_stems"] == SOURCES
    data, _ = sf.read(str(result.path / "stems" / "vocals.flac"))
    assert np.abs(data).max() <= 1.0


def test_no_clipping_recorded_when_clean(audio, tmp_path, patched):
    assert run(audio, tmp_path).meta["clipped_stems"] == []


def test_cancel_cleans_up(audio, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "load_model", lambda: FakeModel())
    monkeypatch.setattr("demucs.apply.apply_model", fake_apply(segments=6))
    cancel = threading.Event()

    def on_progress(stage, fraction, message):
        if stage == "separating" and fraction >= 0.3:
            cancel.set()

    with pytest.raises(engine.SeparationCancelled):
        run(audio, tmp_path, on_progress=on_progress, cancel_event=cancel)
    assert list((tmp_path / "lib").iterdir()) == []
    import demucs.apply as demucs_apply

    assert hasattr(demucs_apply.tqdm, "tqdm") and demucs_apply.tqdm.__name__ == "tqdm"


def test_cancel_before_start(audio, tmp_path, patched):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(engine.SeparationCancelled):
        run(audio, tmp_path, cancel_event=cancel)
    assert list((tmp_path / "lib").iterdir()) == []


def test_gpu_failure_falls_back_to_cpu(audio, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(engine, "load_model", lambda: FakeModel())
    monkeypatch.setattr("demucs.apply.apply_model", fake_apply(fail_on=("cuda",)))
    result = run(audio, tmp_path, device="cuda")
    assert result.meta["device"] == "cpu" and result.meta["fallback_from"] == "cuda"
    assert result.meta["status"] == "ready"
    assert "se reintenta en cpu" in caplog.text
    assert len(list((result.path / "stems").glob("*.flac"))) == 6


def test_cpu_failure_leaves_error_meta(audio, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "load_model", lambda: FakeModel())
    monkeypatch.setattr("demucs.apply.apply_model", fake_apply(fail_on=("cpu",)))
    with pytest.raises(RuntimeError):
        run(audio, tmp_path)
    (song,) = (tmp_path / "lib").iterdir()
    meta = json.loads((song / "meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "error" and "memory" in meta["error"]
    assert not (song / "stems").exists()


def test_missing_input(tmp_path):
    with pytest.raises(FileNotFoundError):
        engine.separate(tmp_path / "nope.wav", library_dir=tmp_path / "lib")
    assert not (tmp_path / "lib").exists()


def test_heartbeat_repeats_last_progress(audio, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(engine, "load_model", lambda: FakeModel())
    monkeypatch.setattr("demucs.apply.apply_model", fake_apply(segments=2, sleep=0.3))
    events = []
    run(audio, tmp_path, on_progress=lambda *a: events.append(a))
    separating = [e for e in events if e[0] == "separating"]
    assert len(separating) > 6
    assert len(separating) > len(set(separating))  # hay repeticiones del mismo valor


def test_default_device_uses_select_device(audio, tmp_path, patched, monkeypatch):
    monkeypatch.setattr(engine, "select_device", lambda: "cpu")
    result = engine.separate(audio, library_dir=tmp_path / "lib")
    assert result.meta["device"] == "cpu"


def test_torch_tensor_shape_passed(audio, tmp_path, monkeypatch):
    seen = {}

    def apply(model, mix, **kw):
        seen.update(kw, shape=tuple(mix.shape), mean=float(mix.mean()), std=float(mix.std()))
        return mix[:, None].repeat(1, 6, 1, 1) * 0.1

    monkeypatch.setattr(engine, "load_model", lambda: FakeModel())
    monkeypatch.setattr("demucs.apply.apply_model", apply)
    run(audio, tmp_path)
    assert seen["shape"][:2] == (1, 2) and seen["split"] is True
    assert seen["overlap"] == 0.25 and seen["shifts"] == 1 and seen["progress"] is True
    assert abs(seen["mean"]) < 1e-3 and seen["std"] == pytest.approx(1.0, abs=0.05)
    assert isinstance(torch.zeros(1), torch.Tensor) and SimpleNamespace
