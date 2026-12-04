from types import SimpleNamespace

import pytest

from backend import config
from backend.separation.device import select_device


def fake_torch(cuda=False, mps=False):
    return SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: cuda),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: mps)),
    )


def pick(env=None, cuda=False, mps=False, system="Linux", machine="x86_64"):
    return select_device(
        env=env or {}, torch_module=fake_torch(cuda, mps), system=system, machine=machine
    )


def test_mac_intel_is_cpu():
    assert pick(system="Darwin", machine="x86_64") == "cpu"


def test_mac_arm64_with_mps():
    assert pick(mps=True, system="Darwin", machine="arm64") == "mps"


def test_mac_intel_ignores_mps_even_if_reported_available():
    assert pick(mps=True, system="Darwin", machine="x86_64") == "cpu"


def test_mps_not_used_outside_macos():
    assert pick(mps=True, system="Linux", machine="arm64") == "cpu"


def test_nvidia_is_cuda():
    assert pick(cuda=True, system="Windows", machine="AMD64") == "cuda"


def test_no_gpu_is_cpu():
    assert pick() == "cpu"


def test_forced_cpu_wins_over_cuda():
    assert pick(env={"MI_DEVICE": "cpu"}, cuda=True) == "cpu"


def test_forced_cuda_when_available():
    assert pick(env={"MI_DEVICE": "CUDA"}, cuda=True) == "cuda"


def test_forced_cuda_unavailable_falls_back_with_warning(caplog):
    assert pick(env={"MI_DEVICE": "cuda"}) == "cpu"
    assert "no está disponible" in caplog.text


def test_forced_mps_on_intel_falls_back():
    assert pick(env={"MI_DEVICE": "mps"}, mps=True, system="Darwin", machine="x86_64") == "cpu"


def test_forced_invalid_is_cpu(caplog):
    assert pick(env={"MI_DEVICE": "tpu"}, cuda=True) == "cpu"
    assert "no es válido" in caplog.text


def test_broken_torch_cuda_check_is_cpu():
    def boom():
        raise RuntimeError("driver")

    torch_mod = SimpleNamespace(cuda=SimpleNamespace(is_available=boom))
    assert select_device(env={}, torch_module=torch_mod, system="Linux", machine="x86_64") == "cpu"


def test_data_dir_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("JAMSPLITTER_DATA_DIR", str(tmp_path / "x"))
    assert config.data_dir() == tmp_path / "x"
    assert config.library_dir() == tmp_path / "x" / "biblioteca"
    assert config.models_dir() == tmp_path / "x" / "modelos"


def test_data_dir_default(monkeypatch):
    monkeypatch.delenv("JAMSPLITTER_DATA_DIR", raising=False)
    assert "JamSplitter" in str(config.data_dir())


@pytest.mark.parametrize("value", ["", "  "])
def test_empty_override_ignored(monkeypatch, value):
    monkeypatch.setenv("JAMSPLITTER_DATA_DIR", value)
    assert "JamSplitter" in str(config.data_dir())


def test_settings_defaults_and_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv(config.DATA_DIR_ENV, str(tmp_path))
    settings = config.load_settings()
    assert settings == config.Settings() and settings.port == 8765 and settings.host == "127.0.0.1"
    config.save_settings(
        config.Settings(port=9001, allow_lan=True, library_dir=str(tmp_path / "b"))
    )
    loaded = config.load_settings()
    assert (
        loaded.port == 9001 and loaded.host == "0.0.0.0" and config.library_dir() == tmp_path / "b"
    )


def test_settings_tolerates_garbage(tmp_path, monkeypatch):
    monkeypatch.setenv(config.DATA_DIR_ENV, str(tmp_path))
    (tmp_path / "settings.json").write_text("{no json", encoding="utf-8")
    assert config.load_settings() == config.Settings()
    (tmp_path / "settings.json").write_text(
        '{"port": 99999, "allow_lan": "si", "library_dir": 3}', encoding="utf-8"
    )
    assert config.load_settings() == config.Settings()
    (tmp_path / "settings.json").write_text('{"port": 9000, "extra": 1}', encoding="utf-8")
    assert config.load_settings().port == 9000
