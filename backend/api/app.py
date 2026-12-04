"""Aplicación FastAPI: biblioteca, cola de trabajos, pistas, ajustes y frontend compilado."""

from __future__ import annotations

import contextlib
import inspect
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import __version__, config
from backend.library import CorruptSong, Library, LibraryError, SongNotFound

from .jobs import JobManager, PostProcess, Runner

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS = (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus", ".aiff")
DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
INTERRUPTED_MESSAGE = "Interrumpida al cerrar la app"
MAX_MIXER_STATE_BYTES = 256 * 1024
REPO_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


class SongPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=200)
    favorite: bool | None = None
    mixer_state: dict[str, Any] | None = None
    bpm: float | None = Field(default=None, ge=20, le=300)
    first_beat_seconds: float | None = Field(default=None, ge=0)


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    port: int | None = Field(default=None, ge=1024, le=65535)
    library_dir: str | None = None
    allow_lan: bool | None = None


def _error(status: int, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"detail": message, **extra}, status_code=status)


def recover_interrupted(library: Library) -> int:
    """Canciones que quedaron en pending/processing de una ejecución anterior -> error."""
    count = 0
    for song in library.list_songs():
        if song.meta.get("status") in ("pending", "processing"):
            with contextlib.suppress(LibraryError):
                library.set_status(song.id, "error", error=INTERRUPTED_MESSAGE)
                count += 1
    return count


def create_app(
    settings: config.Settings | None = None,
    *,
    runner: Runner | None = None,
    post_processes: list[PostProcess] | None = None,
    frontend_dist: str | Path | None = None,
) -> FastAPI:
    """Crea la app. ``runner`` y ``post_processes`` se inyectan en tests o para el análisis."""
    settings = settings or config.load_settings()
    library = Library(config.library_dir(settings))
    jobs = JobManager(library, runner=runner, post_processes=post_processes or [])
    recover_interrupted(library)
    running = settings.to_dict()  # valores con los que arrancó el servidor
    cache: dict[str, Any] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        jobs.shutdown()

    extra: dict[str, Any] = {}
    if "telemetry" in inspect.signature(FastAPI.__init__).parameters:
        # La telemetría integrada de FastAPI recientes no aporta nada aquí y falla con
        # algunas versiones de opentelemetry-api; se desactiva por completo.
        extra["telemetry"] = {
            "tracing": False, "metrics": False, "logs": False, "operation_spans": False,
        }  # fmt: skip
    app = FastAPI(title="JamSplitter", version=__version__, lifespan=lifespan, **extra)
    app.state.settings = settings
    app.state.library = library
    app.state.jobs = jobs
    app.add_middleware(
        CORSMiddleware,
        allow_origins=DEV_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
    )

    # ------------------------------------------------------------------ errores en español

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        texts = {404: "No encontrado.", 405: "Método no permitido."}
        detail = exc.detail if isinstance(exc.detail, str) and exc.detail else None
        if exc.status_code in texts and (
            detail is None or detail in ("Not Found", "Method Not Allowed")
        ):
            detail = texts[exc.status_code]
        return _error(exc.status_code, detail or "Error en la petición.")

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        errors = [
            {
                "campo": ".".join(str(p) for p in e["loc"][1:]) or str(e["loc"][0]),
                "mensaje": e["msg"],
            }
            for e in exc.errors()
        ]
        return _error(422, "Datos no válidos en la petición.", errors=errors)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        logger.exception("Error no controlado en %s", request.url.path)
        return _error(500, "Error interno del servidor.")

    @app.exception_handler(SongNotFound)
    async def not_found(request: Request, exc: SongNotFound):
        return _error(404, "La canción no existe.")

    @app.exception_handler(CorruptSong)
    async def corrupt(request: Request, exc: CorruptSong):
        return _error(500, f"Los datos de la canción están dañados: {exc}")

    # ------------------------------------------------------------------ canciones

    api = APIRouter(prefix="/api")

    def song_json(song) -> dict[str, Any]:
        return song.meta

    @api.post("/songs", status_code=201)
    def upload_song(file: UploadFile):
        name = file.filename or ""
        ext = PurePosixPath(name.replace("\\", "/")).suffix.lower()
        if ext not in AUDIO_EXTENSIONS:
            raise HTTPException(
                422,
                "Formato no admitido. Usa uno de: "
                + ", ".join(e.lstrip(".") for e in AUDIO_EXTENSIONS)
                + ".",
            )
        song = library.create_song(file.file, name)  # copia por bloques, sin cargarlo en memoria
        job = jobs.submit(song.id)
        return {"song": song_json(song), "job": jobs.get(job.id)}

    @api.get("/songs")
    def list_songs():
        return [song_json(s) for s in library.list_songs()]

    @api.get("/songs/{song_id}")
    def get_song(song_id: str):
        song = library.get_song(song_id)
        return {**song_json(song), "job": jobs.active_for_song(song_id)}

    @api.patch("/songs/{song_id}")
    def patch_song(song_id: str, body: SongPatch):
        library.get_song(song_id)
        fields = body.model_fields_set
        kwargs: dict[str, Any] = {}
        if "title" in fields and body.title is not None:
            if not body.title.strip():
                raise HTTPException(422, "El título no puede estar vacío.")
            kwargs["title"] = body.title
        if "favorite" in fields and body.favorite is not None:
            kwargs["favorite"] = body.favorite
        if "mixer_state" in fields:
            if len(json.dumps(body.mixer_state)) > MAX_MIXER_STATE_BYTES:
                raise HTTPException(413, "El estado del mezclador es demasiado grande.")
            kwargs["mixer_state"] = body.mixer_state
        if "bpm" in fields and body.bpm is not None:
            kwargs["bpm"] = body.bpm
        if "first_beat_seconds" in fields and body.first_beat_seconds is not None:
            duration = library.get_song(song_id).meta.get("duration_seconds")
            if duration and body.first_beat_seconds >= duration:
                raise HTTPException(422, "El primer pulso debe estar dentro de la canción.")
            kwargs["first_beat_seconds"] = body.first_beat_seconds
        return song_json(library.update_song(song_id, **kwargs))

    @api.delete("/songs/{song_id}", status_code=204)
    def delete_song(song_id: str):
        library.get_song(song_id)
        jobs.cancel_song(song_id)  # si había trabajo activo, ya habrá borrado la canción
        with contextlib.suppress(SongNotFound):
            library.delete_song(song_id)

    @api.post("/songs/{song_id}/retry", status_code=202)
    def retry_song(song_id: str):
        song = library.get_song(song_id)
        if song.meta.get("status") != "error":
            raise HTTPException(409, "Solo se pueden reintentar canciones con error.")
        if jobs.active_for_song(song_id):
            raise HTTPException(409, "La canción ya tiene un trabajo activo.")
        if not library.original_path(song).is_file():
            raise HTTPException(
                409, "Falta el archivo original; borra la canción y súbela de nuevo."
            )
        song = library.set_status(song_id, "pending")
        job = jobs.submit(song_id)
        return {"song": song_json(song), "job": jobs.get(job.id)}

    @api.post("/songs/{song_id}/analyze", status_code=202)
    def analyze_song(song_id: str):
        song = library.get_song(song_id)
        if song.meta.get("status") != "ready":
            raise HTTPException(409, "Solo se pueden analizar canciones listas.")
        try:
            job = jobs.submit(song_id, kind="analyze")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"song": song_json(song), "job": jobs.get(job.id)}

    @api.api_route("/songs/{song_id}/stems/{name}", methods=["GET", "HEAD"])
    def get_stem(song_id: str, name: str):
        song = library.get_song(song_id)
        path = library.stem_path(song, name)
        if path is None:
            raise HTTPException(404, "La pista no existe.")
        # FileResponse (Starlette) admite «Range» (206 + Content-Range) y envía ETag. Las pistas
        # solo cambian si se vuelve a separar, así que se permite caché privada corta.
        return FileResponse(
            path,
            media_type="audio/flac",
            headers={"Cache-Control": "private, max-age=300"},
        )

    @api.get("/songs/{song_id}/peaks")
    def get_peaks(song_id: str):
        library.get_song(song_id)
        path = library.peaks_path(song_id)
        if not path.is_file():
            raise HTTPException(404, "La canción todavía no tiene picos.")
        return FileResponse(
            path, media_type="application/json", headers={"Cache-Control": "private, max-age=300"}
        )

    # ------------------------------------------------------------------ trabajos

    @api.get("/jobs")
    def list_jobs():
        return jobs.list()

    @api.get("/jobs/{job_id}")
    def get_job(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "El trabajo no existe.")
        return job

    @api.delete("/jobs/{job_id}")
    def cancel_job(job_id: str):
        job = jobs.cancel(job_id)
        if job is None:
            raise HTTPException(404, "El trabajo no existe.")
        return job

    # ------------------------------------------------------------------ sistema y ajustes

    @api.get("/system")
    def system():
        from backend.doctor import anonymize
        from backend.separation import model
        from backend.separation.device import select_device

        if "device" not in cache:
            cache["device"] = select_device()
        return {
            "version": __version__,
            "device": cache["device"],
            "model_ready": model.is_model_ready(),
            "library_dir": anonymize(library.root),
            "queued_jobs": jobs.queued_count(),
        }

    def settings_json(extra: dict[str, Any] | None = None) -> dict[str, Any]:
        from backend.doctor import anonymize

        current = app.state.settings
        return {
            **current.to_dict(),
            "effective_library_dir": anonymize(config.library_dir(current)),
            "restart_required": current.to_dict() != running,
            **(extra or {}),
        }

    @api.get("/settings")
    def get_settings():
        return settings_json()

    @api.put("/settings")
    def put_settings(body: SettingsUpdate):
        current = config.Settings(**app.state.settings.to_dict())
        fields = body.model_fields_set
        if "port" in fields and body.port is not None:
            current.port = body.port
        if "allow_lan" in fields and body.allow_lan is not None:
            current.allow_lan = body.allow_lan
        if "library_dir" in fields:
            lib = (body.library_dir or "").strip()
            if lib:
                target = Path(lib).expanduser()
                try:
                    target.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise HTTPException(422, f"No se puede usar esa carpeta: {exc}") from exc
                current.library_dir = lib
            else:
                current.library_dir = None
        config.save_settings(current)
        app.state.settings = current
        changed = current.to_dict() != running
        return settings_json(
            {"message": "Los cambios se aplicarán al reiniciar la app."} if changed else None
        )

    @api.api_route("/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def api_not_found(rest: str):
        raise HTTPException(404, "No encontrado.")

    app.include_router(api)

    # ------------------------------------------------------------------ frontend (SPA)

    dist = Path(frontend_dist) if frontend_dist is not None else REPO_FRONTEND_DIST
    index = dist / "index.html"
    if index.is_file():
        dist_root = dist.resolve()

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path:
                candidate = (dist_root / path).resolve()
                if candidate.is_file() and candidate.is_relative_to(dist_root):
                    return FileResponse(candidate)
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
    else:

        @app.get("/", include_in_schema=False)
        def root():
            return PlainTextResponse(
                "JamSplitter: la API está activa en /api, pero no se encontró el frontend "
                "compilado (frontend/dist). Ejecuta «npm run build» en frontend/."
            )

    return app
