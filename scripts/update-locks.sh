#!/usr/bin/env bash
# Regenera los archivos de bloqueo de backend/locks/ con uv.
# Uso: scripts/update-locks.sh   (desde cualquier carpeta; necesita `uv` y red)
set -euo pipefail

cd "$(dirname "$0")/.."

PYPI="https://pypi.org/simple"
TORCH_IDX="https://download.pytorch.org/whl"
CUDA_TAG="${CUDA_TAG:-cu128}"      # índice CUDA de la línea reciente (cu128: driver NVIDIA >= 570, soporta RTX 50)
LOCKS="backend/locks"

# generar <archivo> <restricciones> <plataforma uv> <índice principal|""> <opciones de instalación>
generar() {
  local out="$1" constraints="$2" platform="$3" index="$4"
  local cmd=(uv pip compile pyproject.toml --constraints "$constraints"
             --python-version 3.11 --python-platform "$platform" --no-header --quiet)
  local install_opts=""
  if [ -n "$index" ]; then
    cmd+=(--index-url "$index" --extra-index-url "$PYPI" --index-strategy unsafe-best-match)
    install_opts=" --index-url $index --extra-index-url $PYPI"
  fi
  local regen="scripts/update-locks.sh"
  {
    echo "# Regenerar: $regen   (equivale a: ${cmd[*]} > $out)"
    echo "# Instalar con: pip install -r $out$install_opts"
    "${cmd[@]}"
  } > "$out.tmp"
  mv "$out.tmp" "$out"
  echo "OK  $out"
}

generar "$LOCKS/macos-x86_64.txt"        "$LOCKS/constraints/torch-2.2.txt"  x86_64-apple-darwin      ""
generar "$LOCKS/linux-x86_64-cpu.txt"    "$LOCKS/constraints/torch-2.11.txt" x86_64-manylinux_2_28    "$TORCH_IDX/cpu"
generar "$LOCKS/windows-x86_64-cpu.txt"  "$LOCKS/constraints/torch-2.11.txt" x86_64-pc-windows-msvc   "$TORCH_IDX/cpu"
generar "$LOCKS/windows-x86_64-cuda.txt" "$LOCKS/constraints/torch-2.11.txt" x86_64-pc-windows-msvc   "$TORCH_IDX/$CUDA_TAG"

# Comprobación: cada lock debe resolverse con SOLO ruedas binarias para su plataforma destino
# (evita pines sin rueda, p. ej. versiones sin build para macOS Intel). Falla si alguna no resuelve.
# demucs 4.0.1 solo se publica como código fuente (Python puro): es la única excepción.
# uv pip necesita un entorno virtual aunque sea un dry-run: se usa uno temporal.
VERIFY_VENV="$(mktemp -d)"
trap 'rm -rf "$VERIFY_VENV"' EXIT
uv venv --quiet --python 3.11 "$VERIFY_VENV"

verificar() {
  local lock="$1" platform="$2" index="$3"
  local cmd=(uv pip install --dry-run --only-binary :all: --no-binary demucs --python-platform "$platform"
             --python-version 3.11 --python "$VERIFY_VENV/bin/python" -r "$lock" --quiet)
  if [ -n "$index" ]; then
    cmd+=(--index-url "$index" --extra-index-url "$PYPI" --index-strategy unsafe-best-match)
  fi
  if "${cmd[@]}"; then
    echo "OK  ruedas binarias: $lock ($platform)"
  else
    echo "ERROR: $lock no resuelve solo con ruedas binarias para $platform" >&2
    return 1
  fi
}

verificar "$LOCKS/macos-x86_64.txt"        x86_64-apple-darwin    ""
verificar "$LOCKS/linux-x86_64-cpu.txt"    x86_64-manylinux_2_28  "$TORCH_IDX/cpu"
verificar "$LOCKS/windows-x86_64-cpu.txt"  x86_64-pc-windows-msvc "$TORCH_IDX/cpu"
verificar "$LOCKS/windows-x86_64-cuda.txt" x86_64-pc-windows-msvc "$TORCH_IDX/$CUDA_TAG"
