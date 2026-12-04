# JamSplitter

JamSplitter separa una canción en pistas (bajo, guitarras, batería, voz, piano y el resto)
usando Demucs, y ofrece un reproductor multipista para practicar un instrumento tocando por
encima: silenciar pistas, ralentizar, repetir fragmentos y guiarse con el metrónomo.

**Estado:** en desarrollo, fase 0 (esqueleto del proyecto). Todavía no hay una versión
utilizable. El plan completo, con fases y tareas, está en [docs/PLAN.md](docs/PLAN.md).

## Requisitos de desarrollo

- **Python 3.11** (`requires-python` es `>=3.11,<3.12`).
- **Node.js 22.12 o superior** (Vitest 5 y Vite 8 no soportan Node 18).
- Git.

## Preparar el entorno de desarrollo

Desde la raíz del repositorio.

### Backend

Con [uv](https://docs.astral.sh/uv/):

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv torch==2.2.2 torchaudio==2.2.2 "numpy<2" --index-url https://download.pytorch.org/whl/cpu
uv pip install --python .venv -e ".[dev]"
```

Con pip normal:

```bash
python3.11 -m venv .venv
.venv/bin/pip install torch==2.2.2 torchaudio==2.2.2 "numpy<2" --index-url https://download.pytorch.org/whl/cpu
.venv/bin/pip install -e ".[dev]"
```

En Windows, los ejecutables están en `.venv\Scripts\` en lugar de `.venv/bin/`.

Las versiones de PyTorch de este paso son provisionales; la tarea 1.1 las sustituirá por
archivos de bloqueo por plataforma en `backend/locks/`.

### Frontend

```bash
cd frontend
npm install
```

## Ejecutar los tests y comprobaciones

Backend (desde la raíz):

```bash
.venv/bin/python -m pytest
.venv/bin/ruff check backend
```

Frontend (desde `frontend/`):

```bash
npm run lint
npm test
npm run build
```

## Más información

- Plan y decisiones: [docs/PLAN.md](docs/PLAN.md).
- Instrucciones para Claude Code y convenciones del proyecto: [CLAUDE.md](CLAUDE.md).
