import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--run-slow",
        action="store_true",
        default=False,
        help="Ejecuta también los tests marcados como slow (descargan el modelo real).",
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-slow"):
        return
    skip = pytest.mark.skip(reason="test lento: usa --run-slow para ejecutarlo")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)


# ---------------------------------------------------------------- fixtures compartidas (API)

import io

import numpy as np
import soundfile as sf

LOCAL = "http://127.0.0.1"  # base_url de TestClient: «testserver» no pasa la validación de Host
SOURCES = ["drums", "bass", "other", "vocals", "guitar", "piano"]


def wav_bytes(seconds: float = 1.0, rate: int = 44100) -> bytes:
    t = np.arange(int(seconds * rate)) / rate
    data = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, np.stack([data, data * 0.5], axis=1), rate, format="WAV", subtype="FLOAT")
    return buf.getvalue()


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    path = tmp_path / "datos"
    monkeypatch.setenv("JAMSPLITTER_DATA_DIR", str(path))
    return path


@pytest.fixture
def fake_separation(monkeypatch):
    """Sustituye el modelo y ``apply_model`` de Demucs por versiones instantáneas."""
    from backend.separation import engine

    class FakeModel:
        sources = SOURCES
        samplerate = 44100

        def to(self, device):
            return self

    def apply(model, mix, device=None, **kwargs):
        import demucs.apply as demucs_apply

        for _ in demucs_apply.tqdm.tqdm(range(3)):
            pass
        return mix[:, None].repeat(1, len(SOURCES), 1, 1) * 0.1

    monkeypatch.setattr(engine, "load_model", lambda: FakeModel())
    monkeypatch.setattr("demucs.apply.apply_model", apply)
    monkeypatch.setattr(engine, "select_device", lambda: "cpu")
