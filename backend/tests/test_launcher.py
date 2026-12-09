import io
import json
import logging
import socket
import threading

import soundfile as sf

from backend import config, launcher


def test_synthetic_audio_is_a_short_stereo_wav():
    data, rate = sf.read(io.BytesIO(launcher.synthetic_audio()))
    assert rate == 44100 and data.ndim == 2 and data.shape[1] == 2
    assert 3.9 < len(data) / rate < 4.1 and abs(data).max() > 0.1


def test_free_port_and_port_is_free():
    port = launcher.free_port()
    assert launcher.port_is_free("127.0.0.1", port)
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))
        assert not launcher.port_is_free("127.0.0.1", port)


def test_is_jamsplitter_distinguishes_other_servers(data_dir):
    import http.server

    class Other(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"hola": 1}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    other = http.server.HTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        assert not launcher.is_jamsplitter(other.server_port)
    finally:
        other.shutdown()
    assert not launcher.is_jamsplitter(launcher.free_port(), timeout=0.5)


def test_is_jamsplitter_true_for_real_server(data_dir, fake_separation):
    from backend.api.server import build_server

    settings = config.Settings(port=launcher.free_port())
    server = build_server(settings, log_config=None)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        assert launcher._wait_started(server, thread, 20)
        assert launcher.is_jamsplitter(settings.port)
    finally:
        server.should_exit = True
        thread.join(20)
    assert not thread.is_alive()


def test_install_bundled_model(data_dir, monkeypatch, tmp_path):
    import hashlib

    from backend.separation import model

    payload = b"modelo" * 50
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(model, "MODEL_SHA256", sha)
    monkeypatch.setattr(model, "MODEL_CHECKSUM_PREFIX", sha[:8])
    monkeypatch.setattr(launcher, "resource_root", lambda: tmp_path)
    assert not launcher.install_bundled_model()  # el paquete no lo incluye
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / model.CHECKPOINT_NAME).write_bytes(payload)
    assert launcher.install_bundled_model()
    assert model.is_model_ready()


def test_setup_logging_writes_file(data_dir):
    path = launcher.setup_logging()
    try:
        logging.getLogger("jamsplitter.test").info("hola desde el test")
        for handler in logging.getLogger().handlers:
            handler.flush()
        assert path == data_dir / "logs" / launcher.LOG_NAME
        assert "hola desde el test" in path.read_text(encoding="utf-8")
    finally:
        root = logging.getLogger()
        for handler in list(root.handlers):
            handler.close()
            root.removeHandler(handler)
