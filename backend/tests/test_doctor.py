import importlib

import pytest

from backend import doctor
from backend.doctor import FAIL, OK, WARN, Section


def test_anonymize_replaces_home():
    assert doctor.anonymize("/home/ana/x/y", home="/home/ana") == "~/x/y"
    assert doctor.anonymize("C:\\Users\\Ana\\a", home="C:\\Users\\Ana") == "~\\a"
    assert doctor.anonymize("C:/Users/Ana/a", home="C:\\Users\\Ana") == "~/a"
    assert doctor.anonymize("/opt/x", home="/home/ana") == "/opt/x"


def test_anonymize_ignores_root_home():
    assert doctor.anonymize("/usr/bin", home="/") == "/usr/bin"


def test_format_bytes():
    assert doctor.format_bytes(512) == "512 B"
    assert doctor.format_bytes(1536) == "1.5 KB"
    assert doctor.format_bytes(8 * 1024**3) == "8.0 GB"


def test_total_ram_unknown_on_error(monkeypatch):
    monkeypatch.setattr(doctor.os, "name", "posix")
    monkeypatch.setattr(doctor.os, "sysconf", lambda name: (_ for _ in ()).throw(ValueError()))
    assert doctor.total_ram_bytes() is None


def test_total_ram_posix(monkeypatch):
    monkeypatch.setattr(doctor.os, "name", "posix")
    monkeypatch.setattr(doctor.os, "sysconf", lambda name: 4096 if name == "SC_PAGE_SIZE" else 1000)
    assert doctor.total_ram_bytes() == 4096 * 1000


def test_format_report_and_exit_code():
    ok = Section("Uno")
    ok.add("clave", "valor", OK)
    bad = Section("Dos", critical_failed=True)
    bad.add("torch", "no instalado", FAIL)
    text = doctor.format_report([ok])
    assert "[Uno]" in text and "[OK]" in text and "todo correcto" in text
    assert doctor.exit_code([ok]) == 0
    text = doctor.format_report([ok, bad])
    assert "[ERROR]" in text and "problemas críticos" in text
    assert doctor.exit_code([ok, bad]) == 1


def test_warning_is_not_critical():
    sec = Section("x")
    sec.add("modelo", "no descargado", WARN)
    assert doctor.exit_code([sec]) == 0


def test_run_checks_tolerates_failures():
    def boom():
        raise RuntimeError("fallo /home/x")

    def fine():
        sec = Section("Bien")
        sec.add("a", "b", OK)
        return sec

    results = doctor.run_checks(sections=[("Roto", boom), ("Bien", fine)])
    assert [s.title for s in results] == ["Roto", "Bien"]
    assert results[0].lines[0].status == FAIL
    assert "RuntimeError" in results[0].lines[0].value
    assert results[1].lines[0].status == OK


def test_check_packages_missing_torch(monkeypatch):
    real = importlib.import_module

    def fake_import(name, *a, **k):
        if name == "torch":
            raise ImportError("no hay torch")
        return real(name, *a, **k)

    monkeypatch.setattr(doctor.importlib, "import_module", fake_import)
    monkeypatch.setattr(doctor, "_package_version", lambda n: None if n == "torch" else "1.0")
    sec = doctor.check_packages()
    assert sec.critical_failed
    torch_line = next(line for line in sec.lines if line.label == "torch")
    assert torch_line.status == FAIL and "no instalado" in torch_line.value


def test_check_ffmpeg_missing(monkeypatch):
    import imageio_ffmpeg

    def fail():
        raise RuntimeError("sin binario")

    monkeypatch.setattr(imageio_ffmpeg, "get_ffmpeg_exe", fail)
    sec = doctor.check_ffmpeg()
    assert sec.critical_failed and sec.lines[0].status == FAIL


def test_check_model_not_ready(monkeypatch, tmp_path):
    monkeypatch.setenv("JAMSPLITTER_DATA_DIR", str(tmp_path))
    sec = doctor.check_model()
    assert sec.lines[0].status == WARN and "no descargado" in sec.lines[0].value


def test_inference_skipped_without_model(monkeypatch, tmp_path):
    monkeypatch.setenv("JAMSPLITTER_DATA_DIR", str(tmp_path))
    sec = doctor.check_inference()
    assert "omitida" in sec.lines[0].value
    assert "--download-model" in sec.lines[0].value
    assert not sec.critical_failed


def test_check_device_forced(monkeypatch):
    pytest.importorskip("torch")
    monkeypatch.setenv("MI_DEVICE", "cpu")
    sec = doctor.check_device()
    chosen = next(line for line in sec.lines if line.label == "Dispositivo elegido")
    assert "cpu" in chosen.value and "MI_DEVICE" in chosen.value


def test_main_no_test_exit_code(monkeypatch, capsys):
    fake = Section("Falso", critical_failed=True)
    fake.add("x", "y", FAIL)
    monkeypatch.setattr(doctor, "run_checks", lambda run_test: [fake])
    assert doctor.main(["--no-test"]) == 1
    assert "Diagnóstico de JamSplitter" in capsys.readouterr().out


def test_total_ram_darwin_uses_sysctl(monkeypatch):
    monkeypatch.setattr(doctor.os, "name", "posix")
    monkeypatch.setattr(doctor.sys, "platform", "darwin")
    monkeypatch.setattr(doctor.os, "sysconf", lambda name: (_ for _ in ()).throw(ValueError()))

    class Done:
        stdout = "17179869184\n"

    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return Done()

    monkeypatch.setattr(doctor.subprocess, "run", fake_run)
    assert doctor.total_ram_bytes() == 17179869184
    assert seen["cmd"] == ["sysctl", "-n", "hw.memsize"]


def test_total_ram_darwin_tolerates_failure(monkeypatch):
    monkeypatch.setattr(doctor.os, "name", "posix")
    monkeypatch.setattr(doctor.sys, "platform", "darwin")

    def boom(*a, **k):
        raise FileNotFoundError("sysctl")

    monkeypatch.setattr(doctor.subprocess, "run", boom)
    assert doctor.total_ram_bytes() is None


def test_anonymize_windows_case_insensitive_and_short_name(monkeypatch):
    monkeypatch.setattr(doctor, "_short_path_83", lambda p: "C:\\Users\\ANAGAR~1")
    out = doctor.anonymize(
        "c:\\users\\anagarcia\\x y C:\\Users\\ANAGAR~1\\z", home="C:\\Users\\AnaGarcia",
        username="", windows=True,
    )  # fmt: skip
    assert out == "~\\x y ~\\z"


def test_anonymize_username(monkeypatch):
    assert doctor.anonymize("hola ana-pc", home="/h/q", username="ana-pc") == "hola <usuario>"
    assert doctor.anonymize("ab y ab", home="/h/q", username="ab") == "ab y ab"  # muy corto
    assert doctor.anonymize("Ana-PC", home="/h/q", username="ana-pc", windows=True) == "<usuario>"
    assert doctor.anonymize("Ana-PC", home="/h/q", username="ana-pc", windows=False) == "Ana-PC"


def test_main_reconfigures_streams(monkeypatch, capsys):
    calls = []

    class Stream:
        def reconfigure(self, **kw):
            calls.append(kw)

        def write(self, s):
            return len(s)

        def flush(self):
            pass

    monkeypatch.setattr(doctor, "run_checks", lambda run_test=True: [])
    monkeypatch.setattr(doctor.sys, "stdout", Stream())
    monkeypatch.setattr(doctor.sys, "stderr", Stream())
    doctor.main(["--no-test"])
    assert calls == [{"errors": "replace"}] * 2


def test_anonymize_username_only_as_whole_word():
    from backend.doctor import anonymize

    text = "/tmp/pytest-of-runner/x banana runner C:\\Users\\runner\\y"
    out = anonymize(text, home="/nohome", username="runner", windows=False)
    assert "pytest-of-runner" in out
    assert out.count("<usuario>") == 2
    assert anonymize("banana", home="/nohome", username="ana", windows=False) == "banana"
