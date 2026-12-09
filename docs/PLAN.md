# Plan — JamSplitter

Leyenda: `[ ]` pendiente · `[x]` hecha · **Agente** sugerido: `opus` (sesión principal),
`implementador` (Sonnet), `ayudante` (Haiku), `revisor` (Sonnet).

Cada tarea tiene un criterio de **Hecho**. Una tarea no está hecha hasta que lo cumple.

Fases 0–7: app de **uso personal** en Windows (NVIDIA) y Mac Intel.
Fase 8: distribución pública para todas las plataformas.

---

## Fase 0 — Esqueleto

- [x] **0.1** Estructura de carpetas según `CLAUDE.md`, `.gitignore`
  (venv, node_modules, biblioteca, modelos, builds). — *ayudante*
- [x] **0.2** `pyproject.toml` en la raíz del repo (Python 3.11, demucs 4.0.1, fastapi, uvicorn,
  python-multipart, soundfile, imageio-ffmpeg, librosa, platformdirs, pytest), **sin fijar torch
  en él**: torch se instala desde `backend/locks/` (tarea 1.1). — *ayudante*
  *La instalación con torch CPU se verifica en CI (el entorno de la sesión en la nube no puede acceder a download.pytorch.org).*
- [x] **0.3** `frontend/` con Vite + React + TS, oxlint, Vitest, i18n (es). — *ayudante*
  **Hecho:** `npm run build` y `npm test` pasan.
- [x] **0.4** CI mínima en GitHub Actions: tests de backend (CPU, con torch simulado o lock
  CPU) y frontend en Linux. — *ayudante*
- [x] **0.5** README: qué es y cómo instalar/arrancar (esqueleto). — *ayudante*

## Fase 1 — Dependencias y motor de separación

> Lección aprendida de apps similares: las versiones para Mac Intel compiladas desde Apple
> Silicon fallan. Aquí cada plataforma se instala y valida en su propio hardware.

- [x] **1.1** Archivos de bloqueo en `backend/locks/` — *implementador*
  - `macos-x86_64.txt`: torch/torchaudio 2.2.2, numpy<2.
  - `windows-x86_64-cuda.txt`: última torch estable verificada, rueda CUDA reciente.
  - `windows-x86_64-cpu.txt`, `linux-x86_64-cpu.txt` (desarrollo y CI).
  **Hecho:** Demucs 4.0.1 importa y separa 2 s de audio con el lock de Linux en CI.
- [x] **1.2** Scripts de instalación — *implementador*
  `scripts/install.sh` (macOS/Linux) y `scripts/install.ps1` (Windows): detectan SO y
  arquitectura, detectan NVIDIA (`nvidia-smi`) para elegir CUDA o CPU, crean `.venv`, instalan
  y terminan con `python -m backend.doctor`. Idempotentes. En Mac, si falta Python 3.11,
  indicar cómo instalarlo (`brew install python@3.11`).
- [x] **1.3** `backend/doctor.py` (diagnóstico) — *implementador*
  SO y arquitectura, Python, torch, numpy, CUDA/MPS, GPU detectada, dispositivo elegido,
  ffmpeg, modelo descargado o no, carpeta de biblioteca, memoria, e inferencia de prueba de 2 s.
- [x] **1.4** `backend/separation/device.py` — *implementador*
  Regla de `CLAUDE.md`. Tests con `torch` simulado: Mac Intel → cpu, Mac arm64 → mps,
  NVIDIA → cuda, sin GPU → cpu, forzado por variable.
- [x] **1.5** `backend/separation/` motor — *implementador*
  - Lee audio con ffmpeg de `imageio-ffmpeg` → WAV temporal → `soundfile`.
  - API de Python de Demucs (`get_model`, `apply_model`), no subprocess.
  - Separación por segmentos para limitar memoria.
  - Progreso por callback (cargando modelo, separando %, guardando) + "latido" periódico
    para que la interfaz no parezca colgada.
  - Si falla en GPU → reintenta en CPU.
  - Guarda FLAC por pista y `meta.json` (incluye dispositivo usado y tiempo). Cancelable.
  **Hecho:** test con audio sintético corto y prueba manual con una canción real.
- [x] **1.6** Gestión del modelo — *implementador*
  Descarga en el primer uso con progreso y reintentos a la carpeta `modelos/`.
  Error claro si no hay modelo y no hay red.
- [x] **1.7** CLI: `python -m backend.separation <archivo>` — *implementador*
- [ ] **1.8** **Validación en hardware real** — *usuario + opus*
  Instalación, `doctor` y CLI con una canción en el **Mac Intel** y en el **Windows con NVIDIA**.
  Corregir cualquier fallo antes de la fase 2.
- [ ] **1.9** Revisión de fase — *revisor*

## Fase 2 — API y biblioteca

- [x] **2.1** `backend/library/`: crear, listar, leer, renombrar, favorita, borrar;
  carpeta configurable; `meta.json` con versión de esquema. — *implementador*
- [x] **2.2** `backend/api/` — *implementador*
  - `POST /api/songs` (subida) → crea canción y encola trabajo.
  - `GET /api/jobs/{id}` estado y progreso; `DELETE /api/jobs/{id}` cancela.
  - Cola de **un trabajo a la vez** fuera del hilo de la API.
  - `GET /api/songs`, `GET/PATCH/DELETE /api/songs/{id}`.
  - `GET /api/songs/{id}/stems/{nombre}` con soporte de rangos HTTP.
  - `GET /api/songs/{id}/peaks` (picos precalculados para dibujar la forma de onda).
  - `GET /api/system` (versión, dispositivo, modelo listo).
  - El backend sirve también el frontend compilado (una sola dirección para abrir).
- [x] **2.3** `backend/analysis/`: BPM y primer pulso con librosa tras separar
  (sobre la batería si existe), guardado en `meta.json`. — *implementador*
- [x] **2.4** Configuración: puerto, carpeta de biblioteca, y "permitir acceso desde la red
  local" (desactivado por defecto). — *implementador*
- [x] **2.5** Tests de API con `TestClient` y separación simulada. — *ayudante*
- [x] **2.6** Revisión de fase — *revisor*

## Fase 3 — Reproductor multipista

- [x] **3.1** **Motor de audio** `frontend/src/audio/` — *opus (sin subagente)*
  - Un `AudioContext`; cada pista a `AudioBuffer`; cadena `source → gain (volumen) → gain (mute/solo) → master`.
  - Todas las fuentes arrancan con el mismo `when` → sincronía exacta.
  - play / pausa / saltar / posición derivada del reloj.
  - Mute, solo (varios) y volumen sin clics (rampas cortas).
  - Memoria razonable con canciones largas (6 pistas decodificadas).
  - API independiente de React y tests de la lógica de tiempos.
- [x] **3.2** UI de biblioteca: lista, arrastrar archivo, progreso en vivo, renombrar,
  favorita, borrar. — *implementador*
- [x] **3.3** UI del mezclador: fila por pista (nombre, color, mute, solo, volumen), forma de
  onda, cursor, clic para saltar. Diseño adaptable (también usable desde tablet). — *implementador*
- [x] **3.4** Revisión de fase — *revisor*, foco en sincronía y memoria.

## Fase 4 — Herramientas de práctica

- [ ] **4.1** **Velocidad y tono** — *opus*
  Signalsmith Stretch en un AudioWorklet sobre la mezcla: velocidad 50–120 % sin cambiar el
  tono, tono ±6 semitonos. Posición de reproducción exacta.
- [ ] **4.2** Bucle A-B: arrastrar sobre la forma de onda, ajustar bordes, salto programado en el
  reloj. — *opus diseña, implementador la UI*
- [ ] **4.3** Metrónomo sincronizado con BPM y primer pulso, ajustable (tap tempo), escala con
  la velocidad; conteo de entrada opcional. — *implementador*
- [ ] **4.4** Atajos de teclado: espacio, ←/→, L (bucle), M (metrónomo), 1–6 mute, +/- velocidad. — *ayudante*
- [ ] **4.5** Guardar por canción el último estado del mezclador en `meta.json`. — *implementador*
- [ ] **4.6** Revisión de fase — *revisor*

## Fase 5 — Exportar

- [ ] **5.1** Exportar la mezcla actual (sin pistas silenciadas, con volúmenes; opcionalmente
  con velocidad/tono) a WAV/MP3. — *implementador*
- [ ] **5.2** Paquete para DAW: ZIP con todas las pistas WAV alineadas + `info.txt` con BPM. — *ayudante*

## Fase 6 — Guitarras por posición estéreo (experimental)

- [ ] **6.1** `backend/stereo/`: STFT de `guitar.flac`, índice de panorama por bin,
  máscaras suaves → `guitar_L`, `guitar_C`, `guitar_R`. — *implementador*
- [ ] **6.2** Puntuación de "candidata" (cuánta guitarra va abierta a los lados), mostrada en la UI. — *implementador*
- [ ] **6.3** Botón "Separar guitarras por lado (experimental)"; las pistas nuevas sustituyen a `guitar`. — *implementador*
- [ ] **6.4** Revisión — *revisor*

## Fase 7 — Paquete personal (sin instalar Python)

> Objetivo: que el usuario pruebe la app con doble clic, sin instalar Python, Node ni nada.
> Sin firma de código ni actualizaciones (eso es la fase 8).

- [x] **7.1** Backend + frontend compilado congelados con PyInstaller en una carpeta
  autocontenida; al abrir el ejecutable arranca el servidor y abre el navegador. — *implementador*
- [x] **7.2** GitHub Actions que genera, a petición, dos descargas: **Windows x64 con CUDA**
  y **macOS Intel** (runner Intel nativo de GitHub; si no está disponible, script para
  compilarlo en el propio Mac). Se publican como artefactos/release privada. — *implementador*
  (Hecho para macOS Intel y Windows x64 CUDA: `.github/workflows/package.yml`.)
- [x] **7.3** Modelo: descarga en el primer arranque con progreso visible (opción: incluirlo
  en el paquete). — *implementador*
- [x] **7.4** Instrucciones para abrir la app sin firmar (Gatekeeper en Mac, SmartScreen en
  Windows). — *ayudante*
- [ ] **7.5** Usar el PC Windows (GPU) como servidor y practicar desde el Mac, móvil o tablet
  por la red local: instrucciones y comprobación. — *implementador*

> Además, durante el desarrollo (desde la fase 3) se puede probar la interfaz sin instalar
> nada, ejecutándola en la sesión de Claude Code en la nube y abriendo la vista previa.

## Fase 8 — Distribución pública (última fase)

- [ ] **8.1** Ampliar plataformas: macOS Apple Silicon, Linux y Windows sin GPU; locks
  adicionales y CI con tests en las cuatro. — *implementador*
- [ ] **8.2** i18n: añadir inglés. — *ayudante*
- [ ] **8.3** Backend congelado con PyInstaller, **compilado de forma nativa en cada plataforma**
  (nada de compilación cruzada ni emulación). — *implementador*
- [ ] **8.4** App de escritorio con Tauri: arranca el backend como proceso hijo en un puerto
  libre, espera a que responda, lo cierra al salir; pantalla de carga. Probar en WebView2,
  WKWebView y WebKitGTK. — *implementador*
- [ ] **8.5** Estrategia de tamaño y GPU — *opus decide, con el usuario*
  Propuesta: instalador base con PyTorch CPU + "paquete de aceleración NVIDIA" descargable
  desde la app si detecta una GPU NVIDIA; modelo descargado en el primer arranque.
- [ ] **8.6** GitHub Actions que genera en cada versión: Windows x64, `.dmg` arm64, `.dmg` x64
  (runner Intel nativo o el Mac Intel del usuario), `.AppImage`/`.deb`. — *implementador*
- [ ] **8.7** Firma de código: Apple Developer ID + notarización; certificado de Windows.
  Presentar costes y opciones al usuario antes de nada. — *opus + usuario*
- [ ] **8.8** Actualizaciones automáticas (actualizador de Tauri). — *implementador*
- [ ] **8.9** Licencias de terceros (Demucs y pesos, PyTorch, ffmpeg, Signalsmith Stretch…),
  licencia propia y pantalla "Acerca de". — *opus*
- [ ] **8.10** Página de descarga con requisitos mínimos. — *ayudante*
- [ ] **8.11** Validación final en las cuatro plataformas — *usuario + CI*

## Fase 9 — Opcional

- [ ] **9.1** Detección de acordes.
- [ ] **9.2** Modelos alternativos (RoFormer vía `audio-separator`) seleccionables.
- [ ] **9.3** Importar desde URL (uso personal; para la versión pública tiene riesgos legales).

---

## Decisiones

- Uso personal primero (Windows NVIDIA + Mac Intel); distribución pública al final.
  El código se mantiene portable para no rehacerlo.
- Modelo `htdemucs_6s`: con el modelo de 4 pistas la guitarra queda dentro de "other".
- FLAC en lugar de MP3 para evitar pérdida y desalineación entre pistas.
- Un solo reloj de Web Audio en lugar de un reproductor por pista.
- Dos líneas de PyTorch: 2.2.2 para macOS Intel; versión reciente para el resto.
  El código se limita a lo que soporta 2.2.
- GPU solo si existe; CPU siempre válida y como respaldo ante errores.
- Hasta la fase 8, la app se usa en el navegador servida por el backend local.
- pyproject.toml en la raíz del repo (paquete `backend`), para ejecutar `python -m backend.*` desde la raíz.
- i18n con i18next + react-i18next.
- Linter del frontend: oxlint (el que trae la plantilla actual de Vite) en lugar de ESLint.
- Node.js 22.12 o superior (lo exigen Vite 8 y Vitest).
- Carpeta de datos: `platformdirs.user_data_dir("JamSplitter")`, sobrescribible con la variable
  `JAMSPLITTER_DATA_DIR` (la CLI lo fija con `--data-dir`). Biblioteca en `biblioteca/`, pesos en `modelos/`.
- Modelo sin red: se descarga el `.th` de `htdemucs_6s` a `modelos/` (archivo temporal + renombrado,
  3 reintentos, SHA-256 completo fijado además del prefijo que comprueba Demucs). `load_model()` lo lee
  con `torch.load(weights_only=False)` + `demucs.states.load_model(paquete)`, sin `get_model`/repos/torch.hub:
  cero red y compatible con torch recientes (cuyo `weights_only=True` por defecto rompe la carga de Demucs).
- Progreso de la separación: se sustituye temporalmente `demucs.apply.tqdm` por un envoltorio propio que
  avanza por segmento y comprueba la cancelación (no se reimplementa el bucle de solapes de Demucs).
  Más un latido cada 2 s que re-emite el último progreso.
- Pistas en FLAC `PCM_24`; si una pista supera [-1, 1] se recorta y se anota en `clipped_stems` de `meta.json`.
- PyTorch reciente elegido: **2.11.0** (torch y torchaudio) con numpy 1.26.4. Es la última versión que
  tiene a la vez torch y torchaudio con ruedas win_amd64/cp311 y Linux CPU (torchaudio ya no publica
  2.12+; torch llega a 2.15 sin torchaudio, y Demucs 4.0.1 importa torchaudio). Índice CUDA: **cu128**
  (driver NVIDIA ≥ 570, soporta la serie RTX 50; se prefiere a cu130, que exige driver ≥ 580,
  por compatibilidad. Para cambiarlo: `CUDA_TAG=cu130 scripts/update-locks.sh` y el índice de `install.ps1`). numpy<2 en todos los
  locks (librosa/numba/Demucs funcionan con 1.26; sin motivo para numpy 2).
- Locks: `uv pip compile pyproject.toml` + restricciones en `backend/locks/constraints/`
  (`scripts/update-locks.sh` regenera los cuatro). Las líneas con torch reciente se instalan con
  `--index-url https://download.pytorch.org/whl/<cpu|cu128> --extra-index-url https://pypi.org/simple`.
  Verificado en Linux: lock reciente (torch 2.11.0+cpu) y lock de Mac (2.2.2+cpu) con la batería
  completa incluido el test lento. CI prueba las dos líneas en Linux CPU.
- `scripts/install.sh|ps1`: `JAMSPLITTER_VENV` cambia la ruta del venv. Linux siempre usa CPU de momento.
  `python -m backend.separation --download-model` descarga solo el modelo.
- `python -m backend.doctor [--no-test]`: sin datos personales (rutas con `~`), exit 1 si torch/demucs
  no importan o falta ffmpeg; la prueba de 2 s solo si el modelo está descargado.
- Si la separación falla, se conserva la carpeta con `status: "error"` y `error`; si se cancela, se borra.

- BPM y primer pulso con librosa sobre los primeros 90 s (mono, 22050 Hz): `beat_track` sobre la curva
  de onsets, pulsos refinados al sub-fotograma y ajuste lineal (±1 BPM y ±30 ms en pistas sintéticas).
  Octava plegada solo si cae fuera de 70–180 BPM. Se analiza `drums.flac` si tiene energía; si no, la
  mezcla. `meta.json` guarda `bpm`, `first_beat_seconds`, `bpm_confidence` y `bpm_source`
  ("drums"/"mix"/"manual"). Sin pulso → aviso en `warnings`; la canción sigue `ready`.
- `POST /api/songs/{id}/analyze` encola un trabajo `kind="analyze"`; cancelarlo o su fallo nunca borra
  la canción. `PATCH` admite `bpm` (20–300) y `first_beat_seconds` para el tap tempo.
- Pendiente: la primera llamada a librosa tarda ~30 s por la compilación JIT de numba; valorar
  precalentarla al arrancar la app.
- Interfaz sin router ni librería de componentes: navegación por `location.hash`. Progreso por sondeo
  de `GET /api/jobs` y `GET /api/songs` cada 500 ms solo mientras haya trabajos activos.
- Mezclador: cursor y tiempo actualizados en un único bucle de `requestAnimationFrame` (variable CSS),
  sin estado de React por fotograma.

- Seguridad local: la API valida `Host` (anti DNS rebinding) y exige que `Origin` sea del mismo host
  o de Vite (5173) en POST/PUT/PATCH/DELETE. Límite de subida 500 MB (`JAMSPLITTER_MAX_UPLOAD_MB`).
- Cerrar la app con una separación en curso deja la canción en `error` ("Interrumpida al cerrar la
  app", reintentable), no la borra. El trabajador de la cola sobrevive a cualquier excepción.
- Borrado robusto: `remove_tree` reintenta; si no puede, la carpeta pasa a `.trash-*` dentro de la
  biblioteca y se vacía al arrancar.
- Pistas y picos con `Cache-Control: no-cache` y revalidación (304). Rangos inválidos → 416.
- La JIT de numba se precalienta en segundo plano al arrancar (primer análisis: 19 s → 0,15 s).
- Motor de audio: fundidos por sesión (sin clic al saltar), `play()` protegido ante dobles llamadas,
  carga de pistas de dos en dos y AudioContext a 44,1 kHz.
- Interfaz: deslizador de posición con un solo salto al soltar; Espacio ignorado sobre controles;
  sondeo encadenado con descarte de respuestas obsoletas y backoff hasta 10 s con aviso de conexión.
- Pendiente de probar en un Safari real: `decodeAudioData` de FLAC de 24 bits.

## Prompts para cada fase (sesión principal)

- **Fase 0:** "Lee CLAUDE.md y docs/PLAN.md. Lanza el subagente `ayudante` con las tareas 0.1–0.5, una tras otra. Revisa el resultado, marca las tareas y haz commit."
- **Fase 1:** "Haz la fase 1. Lanza `implementador` para 1.1–1.7 de una en una, revisando cada resultado antes de la siguiente. Al final dame los comandos exactos para la validación 1.8 en mi Mac Intel y en mi Windows, y lanza `revisor`."
- **Fase 2:** "Haz la fase 2 con `implementador` (2.1–2.4) y `ayudante` (2.5). Termina con `revisor`."
- **Fase 3:** "Implementa tú la tarea 3.1 (motor de audio), sin subagente. Después lanza `implementador` para 3.2 y 3.3, y `revisor` al final."
- **Fase 4:** "Implementa tú 4.1 y la lógica de 4.2. Lanza `implementador` para la UI de 4.2, 4.3 y 4.5, y `ayudante` para 4.4. Termina con `revisor`."
- **Fase 8:** "Empieza por 8.5, 8.7 y 8.9: preséntame las opciones y costes antes de implementar nada. Después lanza `implementador` para el resto."
- **Resto:** "Haz la fase N siguiendo los agentes indicados en cada tarea del PLAN."
- Locks: `numba<=0.62.1` y `llvmlite<=0.45.1` en `constraints/torch-2.2.txt` (las últimas con rueda cp311
  macOS x86_64; llvmlite 0.50/numba 0.68 ya no la tienen). `scripts/update-locks.sh` termina verificando los
  cuatro locks con `uv pip install --dry-run --only-binary :all: --python-platform <destino>` y sus índices
  (falla si alguno no resuelve); el job `locks` de CI hace lo mismo.
- Cancelación: ffmpeg se lanza en su propio grupo de procesos (no recibe el Ctrl+C de la consola), se sondea
  `cancel_event` y se termina si se cancela; un fallo con cancelación activa es `SeparationCancelled`.
  `KeyboardInterrupt` cuenta como cancelación (se borra la carpeta).
- GPU: tras el fallo se guarda solo el mensaje, se sale del `except` y entonces se libera (`_release_gpu`:
  `gc` + `cuda.empty_cache` + `torch.mps.empty_cache` si existe); también tras una separación correcta en GPU.
- `backend/fsutil.remove_tree` (rmtree que vence el solo-lectura de Windows); el original se copia con `copyfile`.
- CLI/doctor: sin secuencias ANSI (relleno con espacios tras `\r`; sin TTY, líneas solo al cambiar de etapa o cada
  10 %); `stdout/stderr.reconfigure(errors="replace")`. `anonymize` en Windows ignora mayúsculas, trata la forma
  8.3 del home y sustituye el nombre de usuario (>= 3 caracteres) por `<usuario>`. RAM en macOS: `sysctl hw.memsize`.
- El lock global de `_patch_lock` durante la inferencia es intencionado: la fase 2 usa una cola de un trabajo a la vez.
- API/biblioteca (fase 2): estados de canción `pending` -> `processing` -> `ready` | `error` (`meta["error"]`);
  de trabajo `queued` -> `running` -> `done` | `error` | `cancelled`. Cancelar (en cola o en ejecución) borra la
  canción; al arrancar, `pending`/`processing` pasan a `error` ("Interrumpida al cerrar la app") y se reintentan
  con `POST /api/songs/{id}/retry`. Ids: uuid4 hex (32), validados con regex. `meta.json` es la fuente de
  verdad, con `schema_version` y `MIGRATIONS[v]` (v -> v+1); escritura atómica y lock por canción.
- Puerto por defecto **8765**, escucha en 127.0.0.1 (`allow_lan` -> 0.0.0.0). `settings.json` en la carpeta de datos
  (`port`, `library_dir`, `allow_lan`); `PUT /api/settings` guarda y marca `restart_required` (los tres se aplican
  al reiniciar). `python -m backend.api [--port N] [--lan] [--data-dir RUTA]` (`--port/--lan` no se persisten).
  Sin autenticación: con `allow_lan` cualquiera en la red puede usar la API.
- `peaks.json` (formato en `backend/library/peaks.py`): `{version:1, rate:100, duration_seconds, stems:{nombre:
  [min0,max0,min1,max1,...]}}`, mono = media de canales, 3 decimales, cubos de 441 muestras (el último puede ser
  más corto). Se calcula tras escribir cada FLAC (etapa `saving`), a partir de lo realmente guardado (ya recortado).
- Punto de enganche para la 2.3: `JobManager(post_processes=[f(library, song_id, cancel_event)])` (también
  `create_app(post_processes=...)`); se ejecutan tras separar con éxito (etapa `analyzing`); si fallan, el aviso
  se guarda en `meta["warnings"]` y la canción queda `ready`. `meta["bpm"]` ya existe (null).
- `create_app(settings, runner=, post_processes=, frontend_dist=)`; el runner por defecto descarga el modelo si
  falta (como la CLI) y llama a `engine.separate_song`. `engine.separate(archivo)` (CLI) crea la canción en la
  biblioteca y la separa. FastAPI 0.165 + opentelemetry-api 1.46 fallaba (telemetría integrada): se desactiva con
  `telemetry={...}` si el constructor lo admite. Pistas con `FileResponse` (Range nativo en Starlette 1.x),
  `Cache-Control: private, max-age=300`. Errores siempre `{"detail": "mensaje en español"}`.

### Paquete personal (fase 7: 7.1-7.4, solo macOS Intel y Windows x64 CUDA)

- Punto de entrada `backend/launcher.py`: si ya hay una instancia en el puerto solo abre el navegador;
  si el puerto lo usa otro programa, elige uno libre. Registro con rotación en `<datos>/logs/jamsplitter.log`.
- El paquete **incluye** el checkpoint de `htdemucs_6s` (~55 MB, 7.3): al arrancar se copia a `models_dir()`
  verificando el SHA-256 completo (`model.install_from`); funciona sin red. La descarga con progreso sigue
  existiendo como respaldo si el paquete no lo trae.
- `--smoke-test` (CI): servidor en puerto libre y datos temporales, sube un WAV sintético de 4 s, espera `done`,
  comprueba 6 pistas, BPM, picos y un `Range` de FLAC, y pide `POST /api/shutdown`. Se ejecuta sobre el binario ya
  empaquetado.
- `POST /api/shutdown` (con la protección Host/Origin de siempre): solo acepta clientes 127.0.0.1/::1 (403 si no)
  y responde 202 antes de parar uvicorn (`server.should_exit`). Botón discreto «Cerrar JamSplitter» al final de la
  biblioteca, con confirmación. SIGTERM/SIGINT los gestiona uvicorn (cierre limpio desde el Dock o Ctrl+C).
- PyInstaller solo en el workflow de empaquetado (no es dependencia del proyecto); `packaging/jamsplitter.spec`,
  modo onedir. macOS: `.app` sin consola, firma ad hoc. Windows: carpeta con `JamSplitter.exe` con consola.
- CI `package.yml` en `workflow_dispatch`, tags `v*` y la rama `paquete-personal`. macOS en runner Intel nativo
  (`macos-15-intel`), nunca arm64 con Rosetta. En Windows el smoke test corre en CPU (el runner no tiene GPU):
  valida el respaldo a CPU, no CUDA. Zips con compresión mínima (el contenido ya está comprimido).
- Sin firma de código ni actualizaciones (fase 8): Gatekeeper y SmartScreen avisan, ver README.
