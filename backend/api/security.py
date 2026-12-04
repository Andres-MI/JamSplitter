"""Protección de la API local: validación de ``Host`` (anti DNS rebinding), ``Origin`` en
peticiones que modifican datos (anti CSRF desde otras webs) y tamaño máximo de las peticiones.

Middleware ASGI puro (sin ``BaseHTTPMiddleware``) para no interferir con la subida en flujo.
"""

from __future__ import annotations

import ipaddress
import json
import os
import socket
from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Message, Receive, Scope, Send

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEV_ORIGIN_HOSTS = frozenset({"localhost:5173", "127.0.0.1:5173"})  # servidor de Vite
MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
DEFAULT_MAX_UPLOAD_BYTES = 500 * 1024 * 1024
MAX_UPLOAD_ENV = "JAMSPLITTER_MAX_UPLOAD_MB"


def max_upload_bytes_from_env(default: int = DEFAULT_MAX_UPLOAD_BYTES) -> int:
    try:
        return int(float(os.environ[MAX_UPLOAD_ENV]) * 1024 * 1024)
    except (KeyError, ValueError):
        return default


def split_host(value: str) -> tuple[str, str | None]:
    """``"[::1]:8765"`` -> (``"::1"``, ``"8765"``); ``"Localhost"`` -> (``"localhost"``, None)."""
    value = value.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return "", None
        host, rest = value[1:end], value[end + 1 :]
        return host, rest[1:] if rest.startswith(":") else None
    host, sep, port = value.partition(":")
    return host, (port if sep else None)


def _machine_names() -> set[str]:
    name = socket.gethostname().strip().lower()
    names = {name, name.split(".")[0]} if name else set()
    return names | {f"{n}.local" for n in list(names)}


def host_allowed(host: str, allow_lan: bool, machine_names: Iterable[str] = ()) -> bool:
    if host in LOCAL_HOSTS:
        return True
    if not allow_lan:
        return False
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return host in set(machine_names)


class _TooLarge(Exception):
    pass


class LocalSecurityMiddleware:
    def __init__(self, app: ASGIApp, *, allow_lan: bool = False, max_body_bytes: int | None = None):
        self.app = app
        self.allow_lan = allow_lan
        self.max_body_bytes = DEFAULT_MAX_UPLOAD_BYTES if max_body_bytes is None else max_body_bytes
        self.machine_names = _machine_names() if allow_lan else set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        host_header = headers.get("host", "")
        host, _ = split_host(host_header)
        if not host_allowed(host, self.allow_lan, self.machine_names):
            await self._reply(send, 400, "Host no permitido.")
            return
        if scope["method"] in MUTATING and "origin" in headers:
            origin = urlsplit(headers["origin"]).netloc.lower()
            if origin != host_header.strip().lower() and origin not in DEV_ORIGIN_HOSTS:
                await self._reply(send, 403, "Origen no permitido.")
                return
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > self.max_body_bytes:
            await self._too_large(send)
            return

        received = 0
        exceeded = False
        replaced = False

        async def counting_receive() -> Message:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    exceeded = True
                    raise _TooLarge
            return message

        async def tracking_send(message: Message) -> None:
            # Quien lee el cuerpo puede convertir nuestra excepción en otro error (p. ej. 400 al
            # procesar el formulario): si nos pasamos del límite, la respuesta es siempre 413.
            nonlocal replaced
            if exceeded:
                if message["type"] == "http.response.start" and not replaced:
                    replaced = True
                    await self._too_large(send)
                return
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _TooLarge:
            if not replaced:
                await self._too_large(send)

    async def _too_large(self, send: Send) -> None:
        mb = self.max_body_bytes // (1024 * 1024) or 1
        await self._reply(send, 413, f"El archivo supera el límite de {mb} MB.")

    @staticmethod
    async def _reply(send: Send, status: int, detail: str) -> None:
        body = json.dumps({"detail": detail}, ensure_ascii=False).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"connection", b"close"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
