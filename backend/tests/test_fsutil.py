import os
import stat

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
