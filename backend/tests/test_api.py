import io
import json
import threading

import pytest
import soundfile as sf
from conftest import LOCAL, SOURCES, wav_bytes
from fastapi.testclient import TestClient

from backend import config
from backend.api import create_app
from backend.api.app import INTERRUPTED_MESSAGE
from backend.api.jobs import wait_until
from backend.library import Library
from backend.separation.engine import SeparationCancelled, separate_song


@pytest.fixture
def make_client(data_dir, fake_separation):
    """Cliente sobre la app real con separación simulada; cierra el hilo trabajador al final."""
    created = []

    def make(settings=None, **kw):
        client = TestClient(create_app(settings or config.Settings(), **kw), base_url=LOCAL)
        created.append(client)
        return client

    yield make
    for client in created:
        client.app.state.jobs.shutdown()


@pytest.fixture
def client(make_client):
    return make_client()


def upload(client, name="Mi canción.wav", data=None):
    return client.post("/api/songs", files={"file": (name, data or wav_bytes(1.0), "audio/wav")})


def wait_job(client, job_id, status="done"):
    assert wait_until(lambda: client.get(f"/api/jobs/{job_id}").json()["status"] == status, 20)
    return client.get(f"/api/jobs/{job_id}").json()


def upload_ready(client):
    body = upload(client).json()
    wait_job(client, body["job"]["id"])
    return body["song"]["id"]


def test_upload_and_process(client, data_dir):
    resp = upload(client)
    assert resp.status_code == 201
    body = resp.json()
    song, job = body["song"], body["job"]
    assert len(song["id"]) == 32 and song["title"] == "Mi canción" and job["song_id"] == song["id"]
    assert job["status"] in ("queued", "running", "done")
    done = wait_job(client, job["id"])
    assert done["fraction"] == 1.0 and done["error"] is None
    meta = client.get(f"/api/songs/{song['id']}").json()
    assert meta["status"] == "ready" and meta["stems"] == SOURCES and meta["job"] is None
    assert meta["duration_seconds"] == pytest.approx(1.0, abs=0.01)
    assert [s["id"] for s in client.get("/api/songs").json()] == [song["id"]]
    assert [j["id"] for j in client.get("/api/jobs").json()] == [job["id"]]
    assert (data_dir / "biblioteca" / song["id"] / "stems" / "bass.flac").is_file()


def test_upload_validation(client):
    bad = upload(client, "notas.txt", b"hola")
    assert bad.status_code == 422 and "Formato no admitido" in bad.json()["detail"]
    assert upload(client, "sin_extension", b"x").status_code == 422
    assert client.post("/api/songs").status_code == 422
    assert client.post("/api/songs", files={"otro": ("a.wav", b"x")}).status_code == 422
    assert client.get("/api/songs").json() == []
    for ext in ("mp3", "flac", "ogg", "m4a", "aac", "opus", "aiff", "WAV"):
        assert upload(client, f"a.{ext}", b"no es audio").status_code == 201


def test_invalid_audio_ends_in_error_and_retry(client):
    body = upload(client, "roto.mp3", b"no es audio").json()
    wait_job(client, body["job"]["id"], "error")
    meta = client.get(f"/api/songs/{body['song']['id']}").json()
    assert meta["status"] == "error" and "No se pudo leer" in meta["error"]
    # reintento con el mismo (mal) original: vuelve a fallar pero se encola y se ejecuta
    again = client.post(f"/api/songs/{meta['id']}/retry")
    assert again.status_code == 202 and again.json()["song"]["status"] == "pending"
    wait_job(client, again.json()["job"]["id"], "error")


def test_retry_after_interrupted_start(data_dir, fake_separation, make_client):
    lib = Library(config.library_dir(config.Settings()))
    song = lib.create_song(io.BytesIO(wav_bytes()), "a.wav")
    lib.set_status(song.id, "processing")
    lib.create_song(io.BytesIO(wav_bytes()), "b.wav")  # pending
    ready = lib.create_song(io.BytesIO(wav_bytes()), "c.wav")
    lib.set_status(ready.id, "ready")
    client = make_client()
    songs = {s["title"]: s for s in client.get("/api/songs").json()}
    assert songs["a"]["status"] == "error" and songs["a"]["error"] == INTERRUPTED_MESSAGE
    assert songs["b"]["status"] == "error" and songs["c"]["status"] == "ready"
    resp = client.post(f"/api/songs/{song.id}/retry")
    assert resp.status_code == 202
    wait_job(client, resp.json()["job"]["id"])
    after = client.get(f"/api/songs/{song.id}").json()
    assert after["status"] == "ready" and after["error"] is None and len(after["stems"]) == 6
    assert client.post(f"/api/songs/{song.id}/retry").status_code == 409  # ya está lista
    assert client.post(f"/api/songs/{'0' * 32}/retry").status_code == 404


def test_retry_conflicts(make_client):
    gate = threading.Event()
    started = threading.Event()

    client = make_client()
    runner_calls = []

    def runner(song_id, on_progress, cancel_event):
        runner_calls.append(song_id)
        started.set()
        gate.wait(10)
        raise RuntimeError("fallo")

    client.app.state.jobs.runner = runner
    song_id = upload(client).json()["song"]["id"]
    assert started.wait(5)
    # trabajo activo: no se puede reintentar (y la canción no está en error)
    assert client.post(f"/api/songs/{song_id}/retry").status_code == 409
    gate.set()
    assert wait_until(lambda: client.get(f"/api/songs/{song_id}").json()["status"] == "error")
    assert wait_wait_no_active(client, song_id)
    # sin original: no se puede reintentar
    lib = client.app.state.library
    song = lib.get_song(song_id)
    lib.original_path(song).unlink()
    resp = client.post(f"/api/songs/{song_id}/retry")
    assert resp.status_code == 409 and "original" in resp.json()["detail"]


def wait_wait_no_active(client, song_id):
    return wait_until(lambda: client.get(f"/api/songs/{song_id}").json()["job"] is None)


def test_patch_song(client):
    song_id = upload_ready(client)
    url = f"/api/songs/{song_id}"
    resp = client.patch(
        url, json={"title": "  Otro  ", "favorite": True, "mixer_state": {"v": [1, 2]}}
    )
    assert resp.status_code == 200
    meta = resp.json()
    assert (
        meta["title"] == "Otro"
        and meta["favorite"] is True
        and meta["mixer_state"] == {"v": [1, 2]}
    )
    assert client.get(url).json()["favorite"] is True
    assert client.patch(url, json={"favorite": False}).json()["mixer_state"] == {"v": [1, 2]}
    assert client.patch(url, json={"mixer_state": None}).json()["mixer_state"] is None
    assert client.patch(url, json={"title": "   "}).status_code == 422
    assert client.patch(url, json={"title": "x" * 201}).status_code == 422
    assert client.patch(url, json={"favorite": "quizá"}).status_code == 422
    assert client.patch(url, json={"mixer_state": [1]}).status_code == 422
    assert client.patch(url, json={"id": "x"}).status_code == 422  # campo no permitido
    big = {"x": "y" * (300 * 1024)}
    assert client.patch(url, json={"mixer_state": big}).status_code == 413
    assert client.patch(f"/api/songs/{'0' * 32}", json={"favorite": True}).status_code == 404


def test_delete_song(client, data_dir):
    song_id = upload_ready(client)
    assert client.delete(f"/api/songs/{song_id}").status_code == 204
    assert client.get(f"/api/songs/{song_id}").status_code == 404
    assert client.delete(f"/api/songs/{song_id}").status_code == 404
    assert not (data_dir / "biblioteca" / song_id).exists()


def test_delete_song_with_active_job_cancels_it(make_client):
    client = make_client()
    started = threading.Event()

    def runner(song_id, on_progress, cancel_event):
        started.set()
        while not cancel_event.wait(0.01):
            pass
        raise SeparationCancelled("cancelada")

    client.app.state.jobs.runner = runner
    body = upload(client).json()
    assert started.wait(5)
    assert client.delete(f"/api/songs/{body['song']['id']}").status_code == 204
    assert client.get(f"/api/jobs/{body['job']['id']}").json()["status"] == "cancelled"
    assert client.get("/api/songs").json() == []


def test_cancel_job_queued_and_running(make_client):
    client = make_client()
    started, gate = threading.Event(), threading.Event()
    order = []

    def runner(song_id, on_progress, cancel_event):
        order.append(song_id)
        started.set()
        while not cancel_event.wait(0.01):
            if gate.is_set():
                return
        raise SeparationCancelled("cancelada")

    client.app.state.jobs.runner = runner
    first = upload(client, "uno.wav").json()
    second = upload(client, "dos.wav").json()
    assert started.wait(5)
    assert client.get(f"/api/jobs/{second['job']['id']}").json()["queue_position"] == 1
    res = client.delete(f"/api/jobs/{second['job']['id']}")
    assert res.status_code == 200 and res.json()["status"] == "cancelled"
    assert client.get(f"/api/songs/{second['song']['id']}").status_code == 404
    client.delete(f"/api/jobs/{first['job']['id']}")
    wait_job(client, first["job"]["id"], "cancelled")
    assert client.get("/api/songs").json() == []
    assert order == [first["song"]["id"]]
    assert client.delete(f"/api/jobs/{'a' * 32}").status_code == 404
    assert client.get("/api/jobs/zzz").status_code == 404


def test_progress_visible_through_api(make_client):
    client = make_client()
    proceed = threading.Event()

    def runner(song_id, on_progress, cancel_event):
        t = threading.Thread(target=on_progress, args=("separating", 0.4, "Separando pistas"))
        t.start()
        t.join()
        proceed.wait(10)

    client.app.state.jobs.runner = runner
    job = upload(client).json()["job"]
    assert wait_until(lambda: client.get(f"/api/jobs/{job['id']}").json()["fraction"] == 0.4)
    state = client.get(f"/api/jobs/{job['id']}").json()
    assert state["status"] == "running" and state["stage"] == "separating"
    assert state["message"] == "Separando pistas"
    proceed.set()
    wait_job(client, job["id"])


def test_stems_full_and_ranges(client):
    song_id = upload_ready(client)
    url = f"/api/songs/{song_id}/stems/bass"
    full = client.get(url)
    assert full.status_code == 200 and full.headers["content-type"] == "audio/flac"
    assert full.headers["accept-ranges"] == "bytes" and full.headers["cache-control"] == "no-cache"
    assert full.headers["etag"] and full.headers["last-modified"]
    data = full.content
    assert data[:4] == b"fLaC" and len(data) > 1000
    assert sf.info(io.BytesIO(data)).samplerate == 44100

    part = client.get(url, headers={"Range": "bytes=0-99"})
    assert part.status_code == 206
    assert part.headers["content-range"] == f"bytes 0-99/{len(data)}"
    assert part.content == data[:100] and part.headers["content-length"] == "100"
    mid = client.get(url, headers={"Range": "bytes=100-199"})
    assert (
        mid.headers["content-range"] == f"bytes 100-199/{len(data)}"
        and mid.content == data[100:200]
    )
    tail = client.get(url, headers={"Range": f"bytes={len(data) - 10}-"})
    assert tail.status_code == 206 and tail.content == data[-10:]
    suffix = client.get(url, headers={"Range": "bytes=-20"})
    assert suffix.status_code == 206 and suffix.content == data[-20:]
    bad = client.get(url, headers={"Range": f"bytes={len(data) + 5}-"})
    assert bad.status_code == 416 and bad.headers["content-range"] == f"bytes */{len(data)}"
    head = client.head(url)
    assert head.status_code == 200 and head.headers["content-length"] == str(len(data))
    # revalidación condicional: 304 sin cuerpo
    cond = client.get(url, headers={"If-None-Match": full.headers["etag"]})
    assert cond.status_code == 304 and not cond.content
    since = client.get(url, headers={"If-Modified-Since": full.headers["last-modified"]})
    assert since.status_code == 304
    stale = client.get(url, headers={"If-None-Match": '"otro"'})
    assert stale.status_code == 200 and stale.content == data


@pytest.mark.parametrize("rng", ["bytes=4-2", "bytes=abc", "bytes=-", "bytes=-0", "items=0-1"])
def test_malformed_ranges_are_416(client, rng):
    song_id = upload_ready(client)
    url = f"/api/songs/{song_id}/stems/bass"
    size = len(client.get(url).content)
    resp = client.get(url, headers={"Range": rng})
    assert resp.status_code == 416 and resp.headers["content-range"] == f"bytes */{size}"


def test_peaks_no_cache(client):
    song_id = upload_ready(client)
    assert client.get(f"/api/songs/{song_id}/peaks").headers["cache-control"] == "no-cache"


def test_retry_concurrent_submit_is_409(client, monkeypatch):
    song_id = upload_ready(client)
    client.app.state.library.set_status(song_id, "error", error="x")

    def busy(*a, **k):
        raise ValueError("La canción ya tiene un trabajo activo.")

    monkeypatch.setattr(client.app.state.jobs, "submit", busy)
    resp = client.post(f"/api/songs/{song_id}/retry")
    assert resp.status_code == 409 and "trabajo activo" in resp.json()["detail"]


# ---------------------------------------------------------------- seguridad local


def test_testserver_host_is_rejected_and_local_hosts_pass(make_client, data_dir):
    client = make_client()
    for host in ("127.0.0.1:8765", "localhost", "LOCALHOST:1234", "[::1]:8765"):
        assert client.get("/api/system", headers={"Host": host}).status_code == 200, host
    for host in ("evil.example.com", "evil.example.com:8765", "192.168.1.5:8765", "testserver"):
        resp = client.get("/api/system", headers={"Host": host})
        assert resp.status_code == 400, host


def test_lan_hosts_only_when_allowed(make_client, data_dir):
    import socket

    closed = make_client()
    assert closed.get("/api/system", headers={"Host": "192.168.1.5:8765"}).status_code == 400
    lan = make_client(config.Settings(allow_lan=True))
    for host in ("192.168.1.5:8765", "10.0.0.2", "172.16.4.4:80", socket.gethostname().lower()):
        assert lan.get("/api/system", headers={"Host": host}).status_code == 200, host
    for host in ("8.8.8.8:8765", "evil.example.com"):
        assert lan.get("/api/system", headers={"Host": host}).status_code == 400, host


def test_origin_checked_on_mutating_methods(client, data_dir):
    body = {"favorite": True}
    song_id = upload_ready(client)
    url = f"/api/songs/{song_id}"
    ok = ["http://127.0.0.1", "http://localhost:5173", "http://127.0.0.1:5173"]
    for origin in ok:
        assert client.patch(url, json=body, headers={"Origin": origin}).status_code == 200, origin
    assert client.patch(url, json=body).status_code == 200  # sin Origin (curl, scripts)
    for origin in ("http://evil.example.com", "http://localhost:9999", "null"):
        resp = client.patch(url, json=body, headers={"Origin": origin})
        assert resp.status_code == 403, origin
        assert client.post(f"{url}/analyze", headers={"Origin": origin}).status_code == 403
        assert client.delete(url, headers={"Origin": origin}).status_code == 403
        # los GET no se bloquean por Origin
        assert client.get(url, headers={"Origin": origin}).status_code == 200
    assert client.get(url).status_code == 200  # la canción sigue ahí


def test_same_host_origin_allowed_on_lan(make_client, data_dir):
    lan = make_client(config.Settings(allow_lan=True))
    resp = lan.put(
        "/api/settings",
        json={"allow_lan": True},
        headers={"Host": "192.168.1.5:8765", "Origin": "http://192.168.1.5:8765"},
    )
    assert resp.status_code == 200


def test_upload_size_limit(make_client, data_dir):
    client = make_client(max_upload_bytes=50_000)
    resp = upload(client, data=wav_bytes(1.0))  # ~350 kB
    assert resp.status_code == 413 and "límite" in resp.json()["detail"]
    assert client.get("/api/songs").json() == []  # no se creó nada

    def chunks():  # sin Content-Length (chunked): se corta al pasarse
        yield b'--zzz\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n\r\n'
        for _ in range(100):
            yield b"x" * 10_000

    resp = client.post(
        "/api/songs",
        content=chunks(),
        headers={"Content-Type": "multipart/form-data; boundary=zzz"},
    )
    assert resp.status_code == 413
    assert upload(client, data=b"RIFF" + b"\0" * 100).status_code in (201, 422)  # pequeño: pasa


def test_upload_limit_from_env(monkeypatch, make_client, data_dir):
    monkeypatch.setenv("JAMSPLITTER_MAX_UPLOAD_MB", "0.01")
    assert upload(make_client()).status_code == 413


def test_stems_errors_and_traversal(client, data_dir):
    song_id = upload_ready(client)
    base = f"/api/songs/{song_id}"
    assert client.get(f"{base}/stems/nope").status_code == 404
    assert client.get(f"{base}/stems/bass.flac").status_code == 404
    assert client.get(f"{base}/stems/..%2F..%2Fmeta.json").status_code == 404
    assert client.get(f"{base}/stems/%2e%2e/meta.json").status_code == 404
    assert client.get(f"/api/songs/{'0' * 32}/stems/bass").status_code == 404
    for bad_id in ("%2e%2e", "..%2f..%2fetc", "A" * 32, "x" * 33):
        assert client.get(f"/api/songs/{bad_id}").status_code == 404
        assert client.get(f"/api/songs/{bad_id}/peaks").status_code == 404
        assert client.get(f"/api/songs/{bad_id}/stems/bass").status_code == 404
        assert client.delete(f"/api/songs/{bad_id}").status_code in (404, 405)
    assert (data_dir / "biblioteca" / song_id / "meta.json").is_file()
    # canción sin terminar: no hay pistas ni picos
    pending = Library(config.library_dir(config.Settings())).create_song(io.BytesIO(b"x"), "p.wav")
    assert client.get(f"/api/songs/{pending.id}/stems/bass").status_code == 404
    assert client.get(f"/api/songs/{pending.id}/peaks").status_code == 404


def test_peaks_endpoint(client):
    song_id = upload_ready(client)
    resp = client.get(f"/api/songs/{song_id}/peaks")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("application/json")
    peaks = resp.json()
    assert peaks["version"] == 1 and peaks["rate"] == 100 and set(peaks["stems"]) == set(SOURCES)
    assert len(peaks["stems"]["bass"]) == 200  # 1 s * 100 cubos * (min, max)
    low, high = peaks["stems"]["bass"][2:4]
    assert low < 0 < high <= 1


def test_system_and_json_errors(client, data_dir):
    resp = client.get("/api/system")
    assert resp.status_code == 200
    body = resp.json()
    assert body["device"] == "cpu" and isinstance(body["model_ready"], bool)
    assert body["queued_jobs"] == 0 and body["version"]
    from backend.doctor import anonymize

    assert body["library_dir"] == anonymize(data_dir / "biblioteca")
    miss = client.get("/api/songs/" + "0" * 32)
    assert miss.status_code == 404 and miss.json() == {"detail": "La canción no existe."}
    unknown = client.get("/api/nada")
    assert unknown.status_code == 404 and unknown.json() == {"detail": "No encontrado."}
    assert client.post("/api/system").status_code == 404
    invalid = client.patch("/api/songs/" + "0" * 32, json={"favorite": [1]})
    assert invalid.status_code == 422 and invalid.json()["errors"]


def test_system_anonymizes_home(make_client, monkeypatch, tmp_path):
    home = tmp_path / "casa"
    home.mkdir()
    monkeypatch.setenv("JAMSPLITTER_DATA_DIR", str(home / "datos"))
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: home))
    client = make_client()
    assert client.get("/api/system").json()["library_dir"].startswith("~")


def test_cors_only_for_vite_dev_server(client):
    ok = client.get("/api/songs", headers={"Origin": "http://localhost:5173"})
    assert ok.headers["access-control-allow-origin"] == "http://localhost:5173"
    other = client.get("/api/songs", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in other.headers
    pre = client.options(
        "/api/songs",
        headers={"Origin": "http://127.0.0.1:5173", "Access-Control-Request-Method": "POST"},
    )
    assert pre.status_code == 200
    assert pre.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"


def test_root_without_frontend(make_client, tmp_path):
    client = make_client(frontend_dist=tmp_path / "no-dist")
    resp = client.get("/")
    assert resp.status_code == 200 and "frontend" in resp.text
    assert client.get("/otra-ruta").status_code == 404


def test_spa_fallback(make_client, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>SPA</html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "secreto.txt").write_text("no", encoding="utf-8")
    client = make_client(frontend_dist=dist)
    assert client.get("/").text == "<html>SPA</html>"
    assert client.get("/cancion/123").text == "<html>SPA</html>"
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.get("/assets/falta.js").text == "<html>SPA</html>"
    assert client.get("/%2e%2e/secreto.txt").text == "<html>SPA</html>"
    assert client.get("/..%2fsecreto.txt").text == "<html>SPA</html>"
    api = client.get("/api/no-existe")
    assert api.status_code == 404 and api.json()["detail"] == "No encontrado."
    assert client.get("/api/songs").json() == []  # la API sigue funcionando


def test_settings_get_put(make_client, data_dir, tmp_path):
    client = make_client()
    got = client.get("/api/settings").json()
    assert got["port"] == 8765 and got["allow_lan"] is False and got["library_dir"] is None
    assert got["restart_required"] is False
    lib_dir = tmp_path / "otra biblioteca"
    resp = client.put(
        "/api/settings", json={"port": 9000, "allow_lan": True, "library_dir": str(lib_dir)}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["port"] == 9000 and body["allow_lan"] is True and body["restart_required"] is True
    assert "reiniciar" in body["message"] and lib_dir.is_dir()
    saved = json.loads((data_dir / "settings.json").read_text(encoding="utf-8"))
    assert saved == {"port": 9000, "library_dir": str(lib_dir), "allow_lan": True}
    assert config.library_dir() == lib_dir  # CLI y API leen el mismo ajuste
    assert client.get("/api/settings").json()["port"] == 9000
    # actualización parcial y vuelta a los valores en ejecución
    back = client.put("/api/settings", json={"port": 8765, "allow_lan": False, "library_dir": None})
    assert back.json()["restart_required"] is False and "message" not in back.json()
    assert config.load_settings() == config.Settings()


def test_settings_validation(client, tmp_path):
    assert client.put("/api/settings", json={"port": 80}).status_code == 422
    assert client.put("/api/settings", json={"port": 70000}).status_code == 422
    assert client.put("/api/settings", json={"allow_lan": "si"}).status_code == 422
    assert client.put("/api/settings", json={"otro": 1}).status_code == 422
    blocker = tmp_path / "archivo"
    blocker.write_text("x")
    res = client.put("/api/settings", json={"library_dir": str(blocker / "sub")})
    assert res.status_code == 422 and "carpeta" in res.json()["detail"]
    assert client.get("/api/settings").json()["library_dir"] is None


def test_app_uses_library_dir_from_settings(make_client, tmp_path):
    lib_dir = tmp_path / "mi-biblioteca"
    client = make_client(config.Settings(library_dir=str(lib_dir)))
    song_id = upload_ready(client)
    assert (lib_dir / song_id / "meta.json").is_file()


def test_runner_default_uses_engine(make_client):
    """Sin runner inyectado se usa el motor real (con modelo simulado): el trabajo termina."""
    client = make_client()
    assert client.app.state.jobs.runner is not None
    song_id = upload_ready(client)
    assert client.get(f"/api/songs/{song_id}").json()["status"] == "ready"


def test_engine_separate_song_states(data_dir, fake_separation):
    lib = Library(config.library_dir(config.Settings()))
    song = lib.create_song(io.BytesIO(wav_bytes()), "a.wav")
    events = []
    seen_status = []

    def on_progress(stage, fraction, message):
        events.append(stage)
        seen_status.append(lib.get_song(song.id).meta["status"])

    result = separate_song(song.id, on_progress=on_progress, library_dir=lib.root)
    assert result.meta["status"] == "ready" and result.id == song.id
    assert set(seen_status[:-1]) == {"processing"} and events[-1] == "done"
    assert (lib.root / song.id / "peaks.json").is_file()


def test_shutdown_calls_callback_only_from_loopback(data_dir, fake_separation):
    stopped = []
    app = create_app(config.Settings(), on_shutdown=lambda: stopped.append(1))
    try:
        local = TestClient(app, base_url=LOCAL, client=("127.0.0.1", 5000))
        assert local.post("/api/shutdown").status_code == 202
        assert stopped == [1]
        v6 = TestClient(app, base_url=LOCAL, client=("::1", 5000))
        assert v6.post("/api/shutdown").status_code == 202
        stopped.clear()
        remote = TestClient(app, base_url=LOCAL, client=("192.168.1.20", 5000))
        assert remote.post("/api/shutdown").status_code == 403
        assert stopped == []
    finally:
        app.state.jobs.shutdown()


def test_shutdown_respects_origin_and_needs_a_callback(data_dir, fake_separation):
    app = create_app(config.Settings(), on_shutdown=lambda: None)
    plain = create_app(config.Settings())
    try:
        local = TestClient(app, base_url=LOCAL, client=("127.0.0.1", 5000))
        assert (
            local.post("/api/shutdown", headers={"Origin": "http://evil.example"}).status_code
            == 403
        )
        assert local.get("/api/shutdown").status_code in (404, 405)
        no_cb = TestClient(plain, base_url=LOCAL, client=("127.0.0.1", 5000))
        assert no_cb.post("/api/shutdown").status_code == 409
    finally:
        app.state.jobs.shutdown()
        plain.state.jobs.shutdown()
