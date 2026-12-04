import os
import shutil
import stat

from backend import fsutil
from backend.fsutil import remove_tree


def test_remove_tree_readonly(tmp_path):
    d = tmp_path / "a" / "b"
    d.mkdir(parents=True)
    f = d / "x.txt"
    f.write_text("x")
    os.chmod(f, stat.S_IREAD)
    os.chmod(d, stat.S_IREAD | stat.S_IEXEC)
    remove_tree(tmp_path / "a")
    assert not (tmp_path / "a").exists()


def test_remove_tree_missing(tmp_path):
    remove_tree(tmp_path / "nope")


def test_remove_tree_returns_true_when_removed(tmp_path):
    (tmp_path / "a").mkdir()
    assert remove_tree(tmp_path / "a") is True


def test_remove_tree_retries_then_succeeds(tmp_path, monkeypatch):
    target = tmp_path / "a"
    target.mkdir()
    real, calls = shutil.rmtree, []

    def flaky(path, onerror=None):
        calls.append(path)
        if len(calls) < 3:
            return  # «archivo abierto»: rmtree no logra borrar (el error se ignora)
        real(path, onerror=onerror)

    monkeypatch.setattr(fsutil.shutil, "rmtree", flaky)
    assert remove_tree(target, retries=5, delay=0) is True
    assert len(calls) == 3


def test_remove_tree_reports_leftovers(tmp_path, monkeypatch):
    target = tmp_path / "a"
    target.mkdir()
    calls = []

    def stuck(path, onerror=None):
        calls.append(path)
        raise PermissionError("en uso")

    monkeypatch.setattr(fsutil.shutil, "rmtree", stuck)
    assert remove_tree(target, retries=2, delay=0) is False
    assert len(calls) == 3 and target.exists()
