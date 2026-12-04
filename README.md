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

Instalación automática (crea `.venv`, instala las dependencias fijadas de `backend/locks/`
y ejecuta el diagnóstico):

```bash
scripts/install.sh      # macOS Intel y Linux
```

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1   # Windows (usa CUDA si hay NVIDIA)
```

Para desarrollo, añade además pytest/ruff: `.venv/bin/pip install pytest httpx ruff`
(en Windows, `.venv\Scripts\`). Diagnóstico en cualquier momento: `python -m backend.doctor`.
Descargar el modelo sin separar nada: `python -m backend.separation --download-model`.
Detalles de los locks y cómo regenerarlos: [backend/locks/README.md](backend/locks/README.md).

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
