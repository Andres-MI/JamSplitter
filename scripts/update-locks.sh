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
