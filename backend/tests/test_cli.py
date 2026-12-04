import io

from backend.separation import __main__ as cli


class FakeOut(io.StringIO):
    def __init__(self, tty):
        super().__init__()
        self._tty = tty

    def isatty(self):
        return self._tty


def test_progress_tty_pads_without_ansi(monkeypatch):
    out = FakeOut(True)
    monkeypatch.setattr(cli.sys, "stdout", out)
    p = cli._Progress()
    p.update("Separando: 50 %  largo")
    p.update("corto")
    text = out.getvalue()
    assert "\x1b" not in text
    assert text == "\rSeparando: 50 %  largo\r" + "corto".ljust(len("Separando: 50 %  largo"))


def test_progress_non_tty_lines_only_on_change(monkeypatch):
    out = FakeOut(False)
    monkeypatch.setattr(cli.sys, "stdout", out)
    p = cli._Progress()
    p.update("a", ("sep", 1))
    p.update("b", ("sep", 1))
    p.update("c", ("sep", 2))
    assert out.getvalue() == "a\nc\n"


def test_reconfigure_streams(monkeypatch):
    calls = []

    class S:
        def reconfigure(self, **kw):
            calls.append(kw)

    monkeypatch.setattr(cli.sys, "stdout", S())
    monkeypatch.setattr(cli.sys, "stderr", S())
    cli._reconfigure_streams()
    assert calls == [{"errors": "replace"}] * 2
