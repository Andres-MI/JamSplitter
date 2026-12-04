import numpy as np
import pytest
import soundfile as sf

from backend.separation import engine, model


@pytest.mark.slow
def test_real_model_separates_synthetic_audio(tmp_path, monkeypatch):
    monkeypatch.setenv("JAMSPLITTER_DATA_DIR", str(tmp_path / "datos"))
    model.ensure_model()
    assert model.is_model_ready()

    rate = 44100
    t = np.arange(int(4 * rate)) / rate
    rng = np.random.default_rng(0)
    tones = sum(np.sin(2 * np.pi * f * t) for f in (110, 440, 1760)) / 6
    noise = 0.05 * rng.standard_normal((2, t.size))
    mix = (tones[None] + noise).astype(np.float32)
    source = tmp_path / "sintetico.wav"
    sf.write(str(source), mix.T, rate, subtype="FLOAT")

    events = []
    result = engine.separate(source, device="cpu", on_progress=lambda *a: events.append(a))

    assert result.meta["status"] == "ready" and result.meta["device"] == "cpu"
    assert events[-1][0] == "done"
    flacs = sorted((result.path / "stems").glob("*.flac"))
    assert [p.stem for p in flacs] == sorted(
        ["drums", "bass", "other", "vocals", "guitar", "piano"]
    )
    for path in flacs:
        info = sf.info(str(path))
        assert info.frames == t.size and info.channels == 2 and info.samplerate == rate
        assert info.subtype == "PCM_24"
