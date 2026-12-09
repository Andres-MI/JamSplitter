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

## Probar la app empaquetada

Para probar JamSplitter sin instalar Python ni Node, descarga el paquete generado por GitHub Actions:

1. En GitHub, abre la pestaña **Actions** del repositorio, elige la ejecución más reciente del
   workflow **Paquete personal** (rama `paquete-personal` o una etiqueta `v*`; también se puede lanzar a
   mano con *Run workflow*) y descarga el artefacto de tu equipo (se conservan 14 días):
   - `JamSplitter-macos-intel` (Mac Intel): contiene `JamSplitter-macos-intel.zip`.
   - `JamSplitter-windows-x64-cuda` (Windows con GPU NVIDIA): contiene `JamSplitter-windows-x64-cuda.zip`
     (varios GB por incluir CUDA; sin GPU usa la CPU).
2. Descomprime el artefacto descargado (GitHub lo entrega dentro de otro zip).

**macOS (Intel)**: descomprime `JamSplitter-macos-intel.zip` y mueve `JamSplitter.app` a *Aplicaciones*.
Como la app no está firmada por un desarrollador, la primera vez haz **clic derecho → Abrir → Abrir**; o bien,
en la Terminal: `xattr -cr /Applications/JamSplitter.app`. La app no tiene ventana: arranca el servidor en
segundo plano y abre el navegador. Para cerrarla usa el botón **Cerrar JamSplitter** (al final de la
biblioteca) o *Salir* desde el Dock.

**Windows**: descomprime `JamSplitter-windows-x64-cuda.zip` y ejecuta `JamSplitter.exe` de la carpeta
descomprimida. SmartScreen avisará de que la app no es conocida: pulsa **Más información → Ejecutar de todas
formas**. Se abre una ventana de consola con la dirección (`http://127.0.0.1:8765`) y se abre el navegador;
no la cierres mientras uses JamSplitter (cerrarla cierra la app, igual que el botón **Cerrar JamSplitter**).

Si JamSplitter ya está abierto, volver a ejecutarlo solo abre el navegador. El modelo de separación va
incluido en el paquete: no hace falta conexión a internet.

**Dónde se guardan los datos** (carpeta de usuario, `JAMSPLITTER_DATA_DIR` para cambiarla):

| Sistema | Carpeta |
|---|---|
| macOS | `~/Library/Application Support/JamSplitter` |
| Windows | `%LOCALAPPDATA%\JamSplitter` |

Dentro: `biblioteca/` (canciones y pistas), `modelos/`, `settings.json` y `logs/jamsplitter.log` (el registro,
útil si algo falla; rota solo al llegar a 1 MB). Para comprobar el paquete sin abrir el navegador:
`JamSplitter --smoke-test` (es lo que ejecuta el CI).

## Más información

- Plan y decisiones: [docs/PLAN.md](docs/PLAN.md).
- Instrucciones para Claude Code y convenciones del proyecto: [CLAUDE.md](CLAUDE.md).
