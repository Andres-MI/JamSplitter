# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller (modo onedir) para el paquete personal de JamSplitter.

Uso (desde la raíz del repositorio, con el frontend compilado y el modelo descargado):
    pyinstaller packaging/jamsplitter.spec --noconfirm --distpath dist --workpath build

Salida:
    macOS:   dist/JamSplitter.app
    Windows: dist/JamSplitter/JamSplitter.exe
    Linux:   dist/JamSplitter/JamSplitter
"""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
sys.path.insert(0, str(ROOT))

from backend import config  # noqa: E402
from backend.separation.model import CHECKPOINT_NAME  # noqa: E402

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

frontend_dist = ROOT / "frontend" / "dist"
model_file = config.models_dir() / CHECKPOINT_NAME
if not (frontend_dist / "index.html").is_file():
    raise SystemExit(f"Falta el frontend compilado: {frontend_dist} (npm run build)")
if not model_file.is_file():
    raise SystemExit(f"Falta el modelo: {model_file} (python -m backend.separation --download-model)")

datas = [
    (str(frontend_dist), "frontend/dist"),
    (str(model_file), "models"),
]
binaries = []
hiddenimports = []

# Paquetes con datos, binarios o importaciones dinámicas que el análisis estático no ve:
#  - demucs: remote/*.yaml y files.txt (los lee demucs.pretrained).
#  - librosa: lazy_loader usa los archivos .pyi; también sus datos de ejemplo/ficheros auxiliares.
#  - numba/llvmlite: bibliotecas nativas y módulos cargados por nombre.
#  - soundfile: libsndfile va en _soundfile_data.
#  - imageio_ffmpeg: el binario de ffmpeg en imageio_ffmpeg/binaries.
#  - scipy/sklearn: librosa los usa (sklearn en decomposición/ordenación).
for package in (
    "demucs",
    "librosa",
    "lazy_loader",
    "numba",
    "llvmlite",
    "soundfile",
    "_soundfile_data",
    "imageio_ffmpeg",
    "scipy",
    "sklearn",
    "torchaudio",
):
    try:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    except Exception as exc:  # paquete no instalado en esta plataforma
        print(f"AVISO: collect_all({package}) falló: {exc}")
        continue
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

# uvicorn carga bucles y protocolos por nombre (uvicorn.loops.auto, uvicorn.protocols...).
hiddenimports += collect_submodules("uvicorn")
hiddenimports += ["multipart", "python_multipart", "email.mime.multipart"]
hiddenimports += collect_submodules("backend")

excludes = [
    "tkinter",
    "matplotlib",
    "IPython",
    "jupyter",
    "notebook",
    "pytest",
    "tensorboard",
    "torch.utils.tensorboard",
]

a = Analysis(
    [str(ROOT / "backend" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="JamSplitter",
    debug=False,
    strip=False,
    upx=False,
    # Windows: con consola (cerrar la ventana cierra la app). macOS: sin consola (.app).
    console=not IS_MAC,
    codesign_identity="-" if IS_MAC else None,
    target_arch=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="JamSplitter",
)

if IS_MAC:
    app = BUNDLE(
        coll,
        name="JamSplitter.app",
        bundle_identifier="app.jamsplitter.personal",
        codesign_identity="-",  # firma ad hoc (no es una firma de desarrollador)
        info_plist={
            "CFBundleName": "JamSplitter",
            "CFBundleDisplayName": "JamSplitter",
            "CFBundleShortVersionString": "0.1.0",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "10.15",
        },
    )
