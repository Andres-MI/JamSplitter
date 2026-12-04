# JamSplitter

App para practicar un instrumento: separa una canción en pistas (bajo, guitarras, batería,
voz, piano, resto) y permite silenciar, ralentizar y repetir fragmentos para tocar por encima.

**De momento es de uso personal.** La distribución pública (instaladores, firma, CI de
builds) es la última fase del plan. Aun así, el código se escribe portable desde el
principio para no tener que rehacerlo después.

El plan completo, con fases y tareas numeradas, está en `docs/PLAN.md`.
Antes de empezar cualquier tarea, lee la tarea correspondiente allí.

## Plataformas

**Ahora (uso personal), obligatorias:**

| Equipo | Arquitectura | Aceleración |
|---|---|---|
| Windows 10/11 con GPU NVIDIA | x86_64 | CUDA |
| macOS Intel (i5, 2018) | x86_64 | ninguna → CPU |

**Más adelante (distribución pública):** también macOS Apple Silicon (MPS), Linux y
Windows sin GPU. No hace falta probarlas todavía, pero **no escribir nada que las impida**
(rutas con `pathlib`, nada específico de un SO sin alternativa, dependencias con builds
para todas).

Móviles y tablets no separan audio; podrán usar el reproductor por la red local
conectándose a un ordenador que ejecute la app.

## Dependencias

- **Python 3.11**.
- **Demucs 4.0.1**, modelo `htdemucs_6s` (drums, bass, other, vocals, guitar, piano).
- **PyTorch**: dos líneas, fijadas en archivos de bloqueo por plataforma (`backend/locks/`):
  - **macOS Intel**: torch/torchaudio **2.2.2** + **numpy < 2** (última versión con builds x86_64 para Mac).
  - **Resto**: la última versión estable de PyTorch verificada con Demucs 4.0.1
    (necesaria para GPUs NVIDIA recientes).
  - El código debe funcionar con **ambas** líneas: no usar APIs de torch posteriores a 2.2.
  - No usar `torchaudio` para leer/escribir audio (su E/S cambia entre versiones):
    usar ffmpeg + `soundfile`.
- **Pistas en FLAC** (sin pérdida). Nunca MP3 para las pistas: desalinea por el padding del encoder.
- ffmpeg vía `imageio-ffmpeg` (incluye binario). No depender de `ffprobe` ni de ffmpeg del sistema.
- Backend: **FastAPI** + uvicorn. Frontend: **Vite + TypeScript + React** (Node.js ≥ 22.12, linter oxlint).
- Interfaz traducible (i18n) desde el principio, con **español** como idioma inicial.
  Código e identificadores en inglés.

## Dispositivo de cálculo (regla importante)

La GPU se usa **solo si existe y funciona**. Nunca es un requisito; la CPU siempre es válida.

1. La variable de entorno `MI_DEVICE=cpu|cuda|mps` fuerza el dispositivo.
2. Si no: `cuda` si `torch.cuda.is_available()`.
3. Si no: `mps` solo si `platform.machine() == "arm64"` en macOS y está disponible.
4. Si no: `cpu`.
5. Si la inferencia falla en GPU (memoria, driver, operación no soportada…), reintentar
   automáticamente en CPU, registrarlo y mostrarlo al usuario sin tratarlo como error.

Cada canción se separa una sola vez y se guarda, así que la velocidad es secundaria.

## Almacenamiento

Carpeta de datos del usuario (vía `platformdirs`), configurable en ajustes:

```
biblioteca/<id>/
├── original.<ext>
├── meta.json      # título, duración, modelo, dispositivo usado, bpm, favorita, fecha, estado del mezclador
└── stems/         # bass.flac guitar.flac drums.flac vocals.flac piano.flac other.flac
                   # (+ guitar_L.flac guitar_C.flac guitar_R.flac si se usa la opción estéreo)
modelos/           # pesos de Demucs, descargados en el primer uso
```

## Audio en el frontend

- **Un único `AudioContext` y un único reloj** para todas las pistas. Prohibido un
  `<audio>`/media element por pista arrancado por separado (se desincronizan).
- Velocidad y tono con **Signalsmith Stretch** (WASM) en un AudioWorklet.
- Bucles programados con el reloj del AudioContext, no con eventos `timeupdate`.
- Probar en Chrome/Edge y Safari (WebKit), que son los motores de los futuros envoltorios de escritorio.

## Estructura

```
backend/
  separation/   # Demucs, detección de dispositivo, progreso, gestión del modelo
  stereo/       # separación experimental de guitarras L/C/R
  library/      # biblioteca en disco, meta.json
  analysis/     # BPM y primer pulso (librosa)
  api/          # FastAPI, cola de trabajos
  locks/        # dependencias fijadas por plataforma
  tests/
frontend/
  src/audio/    # motor de audio (reloj, pistas, stretch, bucle, metrónomo)
  src/ui/       # componentes
  src/i18n/     # traducciones
scripts/        # instalación, arranque y diagnóstico por plataforma
docs/PLAN.md
```

## Forma de trabajar

- Una tarea del plan cada vez. No cambiar la arquitectura ni añadir dependencias fuera
  del plan sin decirlo explícitamente en la respuesta.
- Todo el código es propio. No copiar código de otros proyectos salvo que su licencia lo
  permita y se cite. No nombrar proyectos de referencia en archivos, commits ni PRs.
- Al terminar una tarea: tests pasando y marcar la tarea como hecha en `docs/PLAN.md`,
  apuntando cualquier decisión nueva en la sección "Decisiones".
- Comandos útiles (cuando existan):
  - Backend: `cd backend && python -m pytest`
  - Frontend: `cd frontend && npm run dev` / `npm run build` / `npm test`
  - Diagnóstico: `python -m backend.doctor`
  - Arrancar todo: `scripts/start.sh` / `scripts/start.ps1`
