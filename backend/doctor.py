"""Diagnóstico: ``python -m backend.doctor [--no-test]``.

Imprime, en español, un informe pensado para pegarlo en un issue: sin nombre de usuario
(las rutas bajo el home se muestran con ``~``). Cada sección es tolerante a fallos: si una
falla se anota en el informe y las demás siguen. Código de salida 0 si todo lo crítico va
bien (torch y demucs importan, ffmpeg existe) y 1 si no.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import importlib.metadata
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from backend import __version__

OK = "OK"
WARN = "AVISO"
FAIL = "ERROR"
INFO = "·"


@dataclass
class Line:
    label: str
    value: str
    status: str = INFO


@dataclass
class Section:
    title: str
    lines: list[Line] = field(default_factory=list)
    critical_failed: bool = False

    def add(self, label: str, value: str, status: str = INFO) -> None:
        self.lines.append(Line(label, value, status))


# ---------------------------------------------------------------- utilidades


def _short_path_83(path: str) -> str | None:
    """Forma corta 8.3 de una ruta en Windows (``None`` si no aplica o no se puede)."""
    if os.name != "nt":
        return None
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, len(buf))  # type: ignore[attr-defined]
        return buf.value if 0 < n < len(buf) else None
    except Exception:  # noqa: BLE001
        return None


def _replace_ci(text: str, needle: str, repl: str) -> str:
    return re.sub(re.escape(needle), lambda _m: repl, text, flags=re.IGNORECASE)


def anonymize(
    text: object,
    home: str | None = None,
    username: str | None = None,
    *,
    windows: bool | None = None,
) -> str:
    """Sustituye el directorio personal por ``~`` y el nombre de usuario por ``<usuario>``.

    El home se reconoce con separadores mezclados; en Windows, sin distinguir mayúsculas y
    también en su forma corta 8.3. El nombre de usuario solo se sustituye si tiene >= 3
    caracteres (para no destrozar texto corto).
    """
    out = str(text)
    windows = os.name == "nt" if windows is None else windows
    home = str(Path.home()) if home is None else home
    if home and home not in ("/", "\\"):
        variants = {home, home.replace("\\", "/"), home.replace("/", "\\")}
        short = _short_path_83(home) if windows else None
        if short:
            variants |= {short, short.replace("\\", "/")}
        # Primero las variantes más largas, para no dejar restos de una más corta.
        for variant in sorted(variants, key=len, reverse=True):
            out = _replace_ci(out, variant, "~") if windows else out.replace(variant, "~")
    if username is None:
        username = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if len(username) >= 3:
        # Solo como palabra completa: no dentro de otra (p. ej. «pytest-of-runner»,
        # «banana» con el usuario «ana»).
        pattern = re.compile(
            rf"(?<![\w.-]){re.escape(username)}(?![\w.-])", re.IGNORECASE if windows else 0
        )
        out = pattern.sub("<usuario>", out)
    return out


def format_bytes(n: float) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"  # pragma: no cover


def total_ram_bytes() -> int | None:
    """RAM total sin dependencias extra; ``None`` si no se puede saber."""
    try:
        if os.name == "nt":
            import ctypes

            class MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemStatus()
            status.dwLength = ctypes.sizeof(MemStatus)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                return None
            return int(status.ullTotalPhys)
        if sys.platform == "darwin":
            return _darwin_ram_bytes()
        pages = os.sysconf("SC_PHYS_PAGES")
        size = os.sysconf("SC_PAGE_SIZE")
        if pages <= 0 or size <= 0:
            return None
        return int(pages) * int(size)
    except Exception:  # noqa: BLE001
        return None


def _darwin_ram_bytes() -> int | None:
    """RAM total en macOS con ``sysctl -n hw.memsize`` (``SC_PHYS_PAGES`` no existe allí)."""
    try:
        out = subprocess.run(
            ["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5, check=False
        ).stdout
        value = int(out.strip())
        return value if value > 0 else None
    except Exception:  # noqa: BLE001
        return None


def _package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _error_text(exc: BaseException) -> str:
    return anonymize(f"{type(exc).__name__}: {exc}")


# ------------------------------------------------------------------ secciones


def check_app() -> Section:
    sec = Section("JamSplitter")
    sec.add("Versión", __version__)
    return sec


def check_system() -> Section:
    sec = Section("Sistema")
    sec.add("Sistema operativo", f"{platform.system()} {platform.release()}")
    sec.add("Versión del SO", platform.version())
    sec.add("Arquitectura", platform.machine())
    sec.add("Python", f"{platform.python_version()} ({platform.python_implementation()})")
    sec.add("Ejecutable", anonymize(sys.executable))
    ram = total_ram_bytes()
    sec.add("RAM total", format_bytes(ram) if ram else "desconocida")
    return sec


def check_packages() -> Section:
    sec = Section("Paquetes")
    for module, dist, critical in (
        ("torch", "torch", True),
        ("torchaudio", "torchaudio", False),
        ("numpy", "numpy", False),
        ("demucs", "demucs", True),
    ):
        try:
            importlib.import_module(module)
        except ImportError:
            version = _package_version(dist)
            if version is None:
                sec.add(dist, "no instalado", FAIL if critical else WARN)
            else:
                sec.add(dist, f"{version} (instalado, pero no se puede importar)", FAIL)
            sec.critical_failed |= critical
        except Exception as exc:  # noqa: BLE001
            sec.add(dist, f"error al importar: {_error_text(exc)}", FAIL if critical else WARN)
            sec.critical_failed |= critical
        else:
            sec.add(dist, _package_version(dist) or "desconocida", OK)
    return sec


def check_device() -> Section:
    from backend.separation.device import DEVICE_ENV, select_device

    sec = Section("Aceleración")
    try:
        import torch
    except Exception as exc:  # noqa: BLE001
        sec.add("PyTorch", f"no disponible: {_error_text(exc)}", FAIL)
        return sec

    cuda = False
    try:
        cuda = bool(torch.cuda.is_available())
    except Exception as exc:  # noqa: BLE001
        sec.add("CUDA", f"error al consultar: {_error_text(exc)}", WARN)
    else:
        sec.add("CUDA (compilado)", str(getattr(torch.version, "cuda", None) or "no"))
        sec.add("CUDA disponible", "sí" if cuda else "no", OK if cuda else INFO)
    if cuda:
        try:
            for i in range(torch.cuda.device_count()):
                props = torch.cuda.get_device_properties(i)
                sec.add(f"GPU {i}", f"{props.name}, {format_bytes(props.total_memory)}")
        except Exception as exc:  # noqa: BLE001
            sec.add("GPU", f"error al leer: {_error_text(exc)}", WARN)

    try:
        mps = bool(torch.backends.mps.is_available())
    except Exception:  # noqa: BLE001
        mps = False
    sec.add("MPS disponible", "sí" if mps else "no")

    try:
        device = select_device()
    except Exception as exc:  # noqa: BLE001
        sec.add("Dispositivo elegido", f"error: {_error_text(exc)}", FAIL)
        return sec
    forced = (os.environ.get(DEVICE_ENV) or "").strip()
    sec.add(
        "Dispositivo elegido",
        f"{device} (forzado por {DEVICE_ENV}={forced})" if forced else f"{device} (automático)",
        OK,
    )
    return sec


def check_ffmpeg() -> Section:
    sec = Section("ffmpeg")
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # noqa: BLE001
        sec.add("imageio-ffmpeg", f"no se encuentra ffmpeg: {_error_text(exc)}", FAIL)
        sec.critical_failed = True
        return sec
    if not exe or not Path(exe).exists():
        sec.add("Ruta", f"no existe: {anonymize(exe)}", FAIL)
        sec.critical_failed = True
        return sec
    sec.add("Ruta", anonymize(exe), OK)
    try:
        out = subprocess.run(
            [exe, "-version"], capture_output=True, text=True, timeout=15, check=False
        ).stdout
        first = out.splitlines()[0] if out else "desconocida"
        sec.add("Versión", first)
    except Exception as exc:  # noqa: BLE001
        sec.add("Versión", f"no se pudo ejecutar: {_error_text(exc)}", FAIL)
        sec.critical_failed = True
    return sec


def check_model() -> Section:
    from backend.separation import model

    sec = Section("Modelo")
    try:
        path = model.checkpoint_path()
        if model.is_model_ready():
            sec.add(model.MODEL_NAME, f"listo ({format_bytes(path.stat().st_size)})", OK)
        else:
            sec.add(model.MODEL_NAME, "no descargado", WARN)
        sec.add("Ruta", anonymize(path))
    except Exception as exc:  # noqa: BLE001
        sec.add("Modelo", f"error: {_error_text(exc)}", WARN)
    return sec


def check_storage() -> Section:
    from backend import config

    sec = Section("Datos")
    data = config.data_dir()
    sec.add("Carpeta de datos", anonymize(data))
    try:
        sec.add("Biblioteca", anonymize(config.library_dir()))
        probe = data
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        sec.add("Espacio libre en disco", format_bytes(shutil.disk_usage(probe).free))
    except Exception as exc:  # noqa: BLE001
        sec.add("Espacio libre en disco", f"desconocido: {_error_text(exc)}", WARN)
    return sec


def check_inference() -> Section:
    """Separa 2 s de ruido en memoria con el dispositivo elegido."""
    from backend.separation import model
    from backend.separation.device import select_device

    sec = Section("Prueba de separación")
    if not model.is_model_ready():
        sec.add(
            "Prueba",
            "omitida: el modelo no está descargado. Descárgalo con "
            "`python -m backend.separation --download-model`",
            WARN,
        )
        return sec
    try:
        import numpy as np
        import torch
        from demucs.apply import apply_model

        device = select_device()
        net = model.load_model()
        net.to(device)
        rng = np.random.default_rng(0)
        mix = torch.from_numpy(rng.standard_normal((1, 2, 2 * 44100)).astype(np.float32) * 0.1)
        start = time.perf_counter()
        with torch.no_grad():
            out = apply_model(net, mix, shifts=0, split=True, progress=False, device=device)
        elapsed = time.perf_counter() - start
        sec.add("Resultado", f"correcta con {device}: {tuple(out.shape)} en {elapsed:.1f} s", OK)
    except Exception as exc:  # noqa: BLE001
        sec.add("Resultado", f"falló: {_error_text(exc)}", FAIL)
    return sec


# -------------------------------------------------------------------- informe

_SECTIONS: list[tuple[str, Callable[[], Section]]] = [
    ("JamSplitter", check_app),
    ("Sistema", check_system),
    ("Paquetes", check_packages),
    ("Aceleración", check_device),
    ("ffmpeg", check_ffmpeg),
    ("Modelo", check_model),
    ("Datos", check_storage),
]


def run_checks(
    run_test: bool = True,
    sections: list[tuple[str, Callable[[], Section]]] | None = None,
) -> list[Section]:
    """Ejecuta cada comprobación aislada; un fallo inesperado se anota y se sigue."""
    plan = list(_SECTIONS if sections is None else sections)
    if run_test and sections is None:
        plan.append(("Prueba de separación", check_inference))
    results: list[Section] = []
    for title, func in plan:
        try:
            results.append(func())
        except Exception as exc:  # noqa: BLE001
            sec = Section(title)
            sec.add("Error", f"la comprobación falló: {_error_text(exc)}", FAIL)
            results.append(sec)
    return results


def format_report(sections: list[Section]) -> str:
    width = max((len(line.label) for sec in sections for line in sec.lines), default=0)
    out: list[str] = ["=== Diagnóstico de JamSplitter ==="]
    for sec in sections:
        out.append("")
        out.append(f"[{sec.title}]")
        for line in sec.lines:
            mark = f"[{line.status}]" if line.status not in (INFO,) else "   "
            out.append(f"  {mark:<8} {line.label:<{width}}  {line.value}")
    ok = exit_code(sections) == 0
    out.append("")
    out.append(
        "Resultado: todo correcto."
        if ok
        else "Resultado: hay problemas críticos (revisa las líneas [ERROR])."
    )
    return "\n".join(out)


def exit_code(sections: list[Section]) -> int:
    return 1 if any(sec.critical_failed for sec in sections) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.doctor", description="Diagnóstico de la instalación."
    )
    parser.add_argument(
        "--no-test", action="store_true", help="No ejecutar la prueba de separación de 2 s"
    )
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # stdout redirigido en Windows (cp1252)
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(Exception):
                reconfigure(errors="replace")
    sections = run_checks(run_test=not args.no_test)
    print(format_report(sections))
    return exit_code(sections)


if __name__ == "__main__":
    raise SystemExit(main())
