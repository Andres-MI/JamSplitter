import io
import json
import threading

import numpy as np
import pytest

from backend import library
from backend.library import (
    CorruptSong,
    InvalidSongId,
    Library,
    SongNotFound,
    migrate_meta,
    store,
)
from backend.library.peaks import compute_peaks, expected_buckets


@pytest.fixture
def lib(tmp_path):
    return Library(tmp_path / "lib")


def test_create_from_stream_and_path(lib, tmp_path):
    song = lib.create_song(io.BytesIO(b"datos"), "Mi Canción.MP3")
    assert len(song.id) == 32 and song.meta["status"] == "pending"
    assert song.meta["title"] == "Mi Canción" and song.meta["original"] == "original.mp3"
    assert (song.path / "original.mp3").read_bytes() == b"datos"
    assert song.meta["schema_version"] == store.SCHEMA_VERSION
    src = tmp_path / "x.wav"
    src.write_bytes(b"riff")
    other = lib.create_song(src)
    assert other.meta["title"] == "x" and (other.path / "original.wav").read_bytes() == b"riff"


def test_create_sanitizes_filename(lib):
    song = lib.create_song(io.BytesIO(b"x"), "../../etc/pass wd.m4a")
    assert song.path.parent == lib.root and song.meta["original_filename"] == "pass wd.m4a"
    weird = lib.create_song(io.BytesIO(b"x"), "..\\..\\a.@@@")
    assert weird.meta["original"] == "original" and weird.path.parent == lib.root


def test_create_failure_leaves_nothing(lib):
    class Boom(io.RawIOBase):
        def readable(self):
            return True

        def readinto(self, b):
            raise OSError("disco lleno")

    with pytest.raises(OSError):
        lib.create_song(Boom(), "a.wav")
    assert list(lib.root.iterdir()) == []


def test_get_update_delete(lib):
    song = lib.create_song(io.BytesIO(b"x"), "a.wav")
    assert lib.get_song(song.id).meta == song.meta
    updated = lib.update_song(song.id, title="  Nuevo  ", favorite=True, mixer_state={"a": [1]})
    assert updated.meta["title"] == "Nuevo" and updated.meta["favorite"] is True
    assert lib.get_song(song.id).meta["mixer_state"] == {"a": [1]}
    lib.update_song(song.id, mixer_state=None)
    assert lib.get_song(song.id).meta["mixer_state"] is None
    with pytest.raises(ValueError):
        lib.update_song(song.id, title="   ")
    with pytest.raises(ValueError):
        lib.update_song(song.id, mixer_state=[1])  # type: ignore[arg-type]
    lib.delete_song(song.id)
    with pytest.raises(SongNotFound):
        lib.get_song(song.id)
    with pytest.raises(SongNotFound):
        lib.delete_song(song.id)
    with pytest.raises(SongNotFound):
        lib.update_song(song.id, favorite=True)


def test_set_status(lib):
    song = lib.create_song(io.BytesIO(b"x"), "a.wav")
    lib.set_status(song.id, "error", error="mal")
    assert lib.get_song(song.id).meta["error"] == "mal"
    lib.set_status(song.id, "processing")
    meta = lib.get_song(song.id).meta
    assert meta["status"] == "processing" and meta["error"] is None
    with pytest.raises(ValueError):
        lib.set_status(song.id, "raro")


@pytest.mark.parametrize(
    "bad", ["", "..", "../x", "A" * 32, "g" * 32, "a" * 31, "a" * 33, "a/" * 16]
)
def test_invalid_ids(lib, bad):
    for call in (lib.get_song, lib.delete_song, lib.song_dir):
        with pytest.raises(InvalidSongId):
            call(bad)
    with pytest.raises(InvalidSongId):
        lib.update_song(bad, favorite=True)


def test_list_sorted_and_ignores_invalid(lib):
    first = lib.create_song(io.BytesIO(b"x"), "a.wav")
    second = lib.create_song(io.BytesIO(b"x"), "b.wav")
    lib.update_meta(first.id, {"created_at": "2020-01-01T00:00:00+00:00"})
    lib.update_meta(second.id, {"created_at": "2021-01-01T00:00:00+00:00"})
    (lib.root / "no-es-id").mkdir()
    (lib.root / ("f" * 32)).mkdir()  # sin meta.json
    (lib.root / ("e" * 32)).mkdir()
    (lib.root / ("e" * 32) / "meta.json").write_text("{no json", encoding="utf-8")
    (lib.root / ("d" * 32)).mkdir()
    (lib.root / ("d" * 32) / "meta.json").write_text(json.dumps({"id": "otro"}), encoding="utf-8")
    (lib.root / "suelto.txt").write_text("x")
    assert [s.id for s in lib.list_songs()] == [second.id, first.id]


def test_list_missing_root(tmp_path):
    assert Library(tmp_path / "nada").list_songs() == []


def test_corrupt_meta(lib):
    song = lib.create_song(io.BytesIO(b"x"), "a.wav")
    (song.path / "meta.json").write_text("{roto", encoding="utf-8")
    with pytest.raises(CorruptSong):
        lib.get_song(song.id)
    with pytest.raises(CorruptSong):
        lib.update_song(song.id, favorite=True)


def test_migration(lib, monkeypatch):
    song = lib.create_song(io.BytesIO(b"x"), "a.wav")
    assert migrate_meta({"schema_version": 1})["schema_version"] == 1
    meta = json.loads((song.path / "meta.json").read_text(encoding="utf-8"))
    del meta["schema_version"]  # ausente = versión 1
    (song.path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert lib.get_song(song.id).meta["schema_version"] == 1

    monkeypatch.setattr(store, "SCHEMA_VERSION", 2)
    monkeypatch.setitem(store.MIGRATIONS, 1, lambda m: {**m, "nuevo": True})
    got = lib.get_song(song.id).meta
    assert got["schema_version"] == 2 and got["nuevo"] is True
    lib.update_song(song.id, favorite=True)  # persiste la versión migrada
    assert json.loads((song.path / "meta.json").read_text(encoding="utf-8"))["schema_version"] == 2

    monkeypatch.setattr(store, "SCHEMA_VERSION", 3)
    with pytest.raises(CorruptSong):  # falta la migración 2 -> 3
        lib.get_song(song.id)
    monkeypatch.setattr(store, "SCHEMA_VERSION", 1)
    with pytest.raises(CorruptSong):  # esquema de una versión futura
        lib.get_song(song.id)
    with pytest.raises(CorruptSong):
        migrate_meta({"schema_version": "x"})


def test_concurrent_updates_do_not_lose_writes(lib):
    song = lib.create_song(io.BytesIO(b"x"), "a.wav")

    def work(n):
        for i in range(25):
            lib.update_meta(song.id, {f"k{n}_{i}": i})

    threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    meta = lib.get_song(song.id).meta
    assert sum(1 for k in meta if k.startswith("k")) == 150
    assert not list(song.path.glob("*.tmp"))


def test_stem_path_only_for_known_stems(lib):
    song = lib.create_song(io.BytesIO(b"x"), "a.wav")
    (song.path / "stems").mkdir()
    (song.path / "stems" / "bass.flac").write_bytes(b"x")
    (song.path / "secreto.flac").write_bytes(b"x")
    song = lib.update_meta(song.id, {"stems": ["bass", "../secreto"]})
    assert lib.stem_path(song, "bass") == song.path / "stems" / "bass.flac"
    assert lib.stem_path(song, "drums") is None
    assert lib.stem_path(song, "../secreto") is None  # aunque figure en meta.json
    assert lib.stem_path(song, "..") is None


def test_module_shortcuts(tmp_path):
    song = library.create_song(io.BytesIO(b"x"), "a.wav", root=tmp_path)
    assert library.get_song(song.id, root=tmp_path).id == song.id
    assert [s.id for s in library.list_songs(root=tmp_path)] == [song.id]
    library.update_song(song.id, root=tmp_path, favorite=True)
    library.set_status(song.id, "ready", root=tmp_path)
    library.delete_song(song.id, root=tmp_path)


def test_peaks_values_and_length():
    rate = 44100
    t = np.arange(int(1.005 * rate))
    stereo = np.stack([np.sin(t / 50), -np.sin(t / 50)], axis=1).astype(np.float32)
    peaks = compute_peaks(stereo, rate)
    assert len(peaks) == 2 * expected_buckets(1.005) == 202
    assert all(v == 0.0 for v in peaks)
    mono = np.zeros(rate, dtype=np.float32)
    mono[450] = 0.5
    mono[451] = -0.25
    peaks = compute_peaks(mono, rate)
    assert len(peaks) == 200 and peaks[2:4] == [-0.25, 0.5]
    assert peaks[0:2] == [0.0, 0.0] and compute_peaks(np.zeros(0, np.float32), rate) == []
    sig = np.linspace(-1, 1, rate, dtype=np.float32)
    assert compute_peaks(sig, rate)[0] == pytest.approx(-1.0, abs=1e-3)
    assert all(round(v, 3) == v for v in compute_peaks(sig, rate))


def test_list_skips_folders_without_meta_quietly(lib, caplog):
    import logging

    (lib.root / ("f" * 32)).mkdir(parents=True)
    with caplog.at_level(logging.WARNING, logger="backend.library.store"):
        assert lib.list_songs() == []
    assert not [r for r in caplog.records if r.name == "backend.library.store"]


def test_delete_failure_moves_to_trash_and_purge_cleans(lib, monkeypatch):
    from backend.library import store

    song = lib.create_song(io.BytesIO(b"x"), "a.wav")
    other = lib.create_song(io.BytesIO(b"x"), "b.wav")
    real = store.remove_tree
    monkeypatch.setattr(store, "remove_tree", lambda path, **kw: False)  # «archivo abierto»
    lib.delete_song(song.id)
    assert not lib.song_dir(song.id).exists()
    assert [s.id for s in lib.list_songs()] == [other.id]  # ya no aparece
    with pytest.raises(SongNotFound):
        lib.get_song(song.id)
    trash = [p for p in lib.root.iterdir() if p.name.startswith(".trash-")]
    assert len(trash) == 1 and song.id in trash[0].name and (trash[0] / "meta.json").exists()
    assert lib.purge_trash() == 1  # sigue bloqueada
    monkeypatch.setattr(store, "remove_tree", real)  # ya no está abierta
    assert lib.purge_trash() == 0
    assert not [p for p in lib.root.iterdir() if p.name.startswith(".trash-")]


def test_delete_fails_loudly_if_not_even_rename_works(lib, monkeypatch):
    from backend.library import LibraryError, store

    song = lib.create_song(io.BytesIO(b"x"), "a.wav")
    monkeypatch.setattr(store, "remove_tree", lambda path, **kw: False)

    def denied(*a, **k):
        raise PermissionError("denegado")

    monkeypatch.setattr(store.os, "replace", denied)
    with pytest.raises(LibraryError):
        lib.delete_song(song.id)
    assert lib.get_song(song.id).id == song.id


def test_app_start_purges_trash(data_dir, fake_separation):
    from backend import config
    from backend.api import create_app

    root = config.library_dir(config.Settings())
    trash = root / ".trash-abc-1"
    trash.mkdir(parents=True)
    (trash / "x.flac").write_bytes(b"x")
    create_app(config.Settings()).state.jobs.shutdown()
    assert not trash.exists()
