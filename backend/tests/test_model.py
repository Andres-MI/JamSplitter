import hashlib
import http.server
import threading

import pytest

from backend.separation import model


@pytest.fixture
def data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("JAMSPLITTER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(model, "RETRY_DELAY_SECONDS", 0)
    return tmp_path


def serve(payload: bytes, fail_first: int = 0):
    state = {"hits": 0}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            state["hits"] += 1
            if state["hits"] <= fail_first:
                self.send_error(503)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, state


def patch_remote(monkeypatch, server, payload):
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(model, "MODEL_URL", f"http://127.0.0.1:{server.server_port}/m.th")
    monkeypatch.setattr(model, "MODEL_SHA256", sha)
    monkeypatch.setattr(model, "MODEL_CHECKSUM_PREFIX", sha[:8])


def test_constants_match_demucs():
    from demucs.pretrained import REMOTE_ROOT, _parse_remote_files

    urls = _parse_remote_files(REMOTE_ROOT / "files.txt")
    assert urls[model.MODEL_SIGNATURE] == model.MODEL_URL
    assert model.CHECKPOINT_NAME == f"{model.MODEL_SIGNATURE}-{model.MODEL_CHECKSUM_PREFIX}.th"
    assert model.MODEL_SHA256.startswith(model.MODEL_CHECKSUM_PREFIX)


def test_download_with_progress(data_dir, monkeypatch):
    payload = b"x" * 3_000_000
    server, _ = serve(payload)
    patch_remote(monkeypatch, server, payload)
    calls = []
    assert not model.is_model_ready()
    path = model.ensure_model(lambda d, t: calls.append((d, t)))
    server.shutdown()
    assert model.is_model_ready()
    assert path.read_bytes() == payload
    assert calls[-1] == (len(payload), len(payload))
    assert [c[0] for c in calls] == sorted(c[0] for c in calls)
    assert not list(path.parent.glob("*.part"))


def test_retries_after_failure(data_dir, monkeypatch):
    payload = b"abc" * 1000
    server, state = serve(payload, fail_first=2)
    patch_remote(monkeypatch, server, payload)
    model.ensure_model()
    server.shutdown()
    assert state["hits"] == 3
    assert model.is_model_ready()


def test_bad_checksum_never_installs(data_dir, monkeypatch):
    server, _ = serve(b"corrupto")
    patch_remote(monkeypatch, server, b"otro contenido")
    with pytest.raises(model.ModelNotAvailableError, match="No se pudo descargar"):
        model.ensure_model()
    server.shutdown()
    assert not model.is_model_ready()
    assert not list(model.checkpoint_path().parent.glob("*.part"))


def test_no_network_clear_error(data_dir, monkeypatch):
    monkeypatch.setattr(model, "MODEL_URL", "http://127.0.0.1:1/m.th")
    with pytest.raises(model.ModelNotAvailableError, match="conexión a internet"):
        model.ensure_model()


def test_load_without_model_clear_error(data_dir):
    with pytest.raises(model.ModelNotAvailableError, match="no está descargado"):
        model.load_model()


def test_load_rejects_corrupt_file(data_dir):
    model.checkpoint_path().parent.mkdir(parents=True)
    model.checkpoint_path().write_bytes(b"basura")
    with pytest.raises(model.ModelNotAvailableError, match="dañado"):
        model.load_model()


def test_install_from_copies_and_verifies(data_dir, monkeypatch, tmp_path):
    payload = b"pesos de prueba" * 100
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(model, "MODEL_SHA256", sha)
    monkeypatch.setattr(model, "MODEL_CHECKSUM_PREFIX", sha[:8])
    source = tmp_path / "paquete.th"
    source.write_bytes(payload)
    final = model.install_from(source)
    assert final == model.checkpoint_path() and final.read_bytes() == payload
    assert not list(final.parent.glob("*.copy"))
    source.unlink()
    assert model.install_from(source) == final  # ya instalado: no toca el origen


def test_install_from_rejects_corrupt_source(data_dir, tmp_path):
    source = tmp_path / "malo.th"
    source.write_bytes(b"corrupto")
    with pytest.raises(model.ModelNotAvailableError):
        model.install_from(source)
    assert not model.is_model_ready()
    assert not list(model.checkpoint_path().parent.glob("*"))
