# Archivos de bloqueo (locks)

Dependencias fijadas por plataforma, generadas con `uv pip compile` desde `pyproject.toml`
(sin el extra `dev`) más un archivo de restricciones por línea de PyTorch (`constraints/`).

| Archivo | PyTorch | Índice |
|---|---|---|
| `macos-x86_64.txt` | 2.2.2 (+ numpy<2) | PyPI |
| `linux-x86_64-cpu.txt` | 2.11.0 CPU | `https://download.pytorch.org/whl/cpu` |
| `windows-x86_64-cpu.txt` | 2.11.0 CPU | `https://download.pytorch.org/whl/cpu` |
| `windows-x86_64-cuda.txt` | 2.11.0 + CUDA 12.8 | `https://download.pytorch.org/whl/cu128` |

Cada archivo lleva en la cabecera el comando para regenerarlo y el índice para instalarlo.
Los de PyTorch reciente necesitan **dos líneas** de índice: el de PyTorch (`--index-url`) y PyPI
(`--extra-index-url`), por ejemplo:

```bash
pip install -r backend/locks/linux-x86_64-cpu.txt \
  --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple
pip install -e . --no-deps
```

Regenerar todos (necesita `uv` y red): `scripts/update-locks.sh`. Para otro índice CUDA
(p. ej. `cu130`, que exige driver NVIDIA ≥ 580): `CUDA_TAG=cu130 scripts/update-locks.sh` (solo si esa versión de
torch tiene ruedas en ese índice).
