#!/usr/bin/env bash
# Instala JamSplitter para desarrollo/uso personal en macOS (Intel) y Linux.
# Uso: scripts/install.sh
# Variable opcional: JAMSPLITTER_VENV=/ruta/al/venv (por defecto, .venv en la raíz del repo).
# Es idempotente: se puede ejecutar varias veces.
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${JAMSPLITTER_VENV:-$RAIZ/.venv}"
PYPI="https://pypi.org/simple"
TORCH_IDX="https://download.pytorch.org/whl"

msg() { printf '==> %s\n' "$*"; }
fallo() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

SO="$(uname -s)"
ARQ="$(uname -m)"
msg "Sistema detectado: $SO $ARQ"

# Elige el archivo de bloqueo y los índices de paquetes.
LOCK=""
INDICES=()
case "$SO" in
  Darwin)
    if [ "$ARQ" = "x86_64" ]; then
      LOCK="macos-x86_64.txt"
    else
      fallo "macOS con $ARQ (Apple Silicon) todavía no está soportado: aún no hay archivo de bloqueo para esta plataforma (fase 8 del plan)."
    fi
    ;;
  Linux)
    if [ "$ARQ" != "x86_64" ]; then
      fallo "Linux con $ARQ todavía no está soportado (solo x86_64)."
    fi
    LOCK="linux-x86_64-cpu.txt"
    INDICES=(--index-url "$TORCH_IDX/cpu" --extra-index-url "$PYPI")
    if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
      msg "AVISO: se detecta una GPU NVIDIA, pero de momento solo hay lock de Linux para CPU; se usará la CPU."
    fi
    ;;
  *)
    fallo "Sistema $SO no soportado por este script (en Windows usa scripts/install.ps1)."
    ;;
esac

# Busca Python 3.11.
PYTHON=""
if command -v python3.11 >/dev/null 2>&1; then
  PYTHON="$(command -v python3.11)"
elif command -v python3 >/dev/null 2>&1 \
     && [ "$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)" = "3.11" ]; then
  PYTHON="$(command -v python3)"
fi
if [ -z "$PYTHON" ]; then
  if [ "$SO" = "Darwin" ]; then
    fallo "No se encuentra Python 3.11. Instálalo con: brew install python@3.11  y vuelve a ejecutar este script."
  fi
  fallo "No se encuentra Python 3.11 (python3.11). Instálalo con el gestor de paquetes de tu distribución y vuelve a ejecutar este script."
fi
msg "Python: $PYTHON ($("$PYTHON" --version))"

if [ ! -x "$VENV/bin/python" ]; then
  msg "Creando el entorno virtual en $VENV"
  "$PYTHON" -m venv "$VENV"
else
  msg "El entorno virtual ya existe: $VENV"
  if [ "$("$VENV/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])')" != "3.11" ]; then
    fallo "El entorno $VENV no usa Python 3.11. Bórralo y vuelve a ejecutar este script."
  fi
fi

msg "Actualizando pip"
"$VENV/bin/python" -m pip install --quiet --upgrade pip

msg "Instalando dependencias fijadas (backend/locks/$LOCK); la primera vez descarga varios cientos de MB"
"$VENV/bin/python" -m pip install -r "$RAIZ/backend/locks/$LOCK" ${INDICES[@]+"${INDICES[@]}"}

msg "Instalando JamSplitter"
"$VENV/bin/python" -m pip install --quiet -e "$RAIZ" --no-deps

msg "Ejecutando el diagnóstico"
cd "$RAIZ"
"$VENV/bin/python" -m backend.doctor
