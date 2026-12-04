"""Selección del dispositivo de cálculo (regla de CLAUDE.md).

1. ``MI_DEVICE=cpu|cuda|mps`` fuerza el dispositivo (si no está disponible: aviso y CPU).
2. ``cuda`` si ``torch.cuda.is_available()``.
3. ``mps`` solo en macOS con ``platform.machine() == "arm64"`` y si está disponible.
4. ``cpu``.

Todas las dependencias del entorno (variables, torch, SO, arquitectura) se pueden inyectar
para probar la lógica sin hardware.
"""

from __future__ import annotations

import logging
import os
import platform
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)

DEVICE_ENV = "MI_DEVICE"
VALID_DEVICES = ("cpu", "cuda", "mps")


def _cuda_available(torch_module: Any) -> bool:
    try:
        return bool(torch_module.cuda.is_available())
    except Exception:  # noqa: BLE001 - un driver roto no debe tumbar la app
        return False


def _mps_available(torch_module: Any, system: str, machine: str) -> bool:
    if system != "Darwin" or machine != "arm64":
        return False
    try:
        return bool(torch_module.backends.mps.is_available())
    except Exception:  # noqa: BLE001
        return False


def select_device(
    env: Mapping[str, str] | None = None,
    torch_module: Any = None,
    system: str | None = None,
    machine: str | None = None,
) -> str:
    """Devuelve ``"cuda"``, ``"mps"`` o ``"cpu"``."""
    env = os.environ if env is None else env
    system = platform.system() if system is None else system
    machine = platform.machine() if machine is None else machine
    if torch_module is None:
        import torch as torch_module

    forced = (env.get(DEVICE_ENV) or "").strip().lower()
    if forced:
        if forced not in VALID_DEVICES:
            logger.warning(
                "%s=%r no es válido (usa cpu, cuda o mps); se usa cpu.", DEVICE_ENV, forced
            )
            return "cpu"
        if forced == "cuda" and not _cuda_available(torch_module):
            logger.warning("%s=cuda pero CUDA no está disponible; se usa cpu.", DEVICE_ENV)
            return "cpu"
        if forced == "mps" and not _mps_available(torch_module, system, machine):
            logger.warning("%s=mps pero MPS no está disponible; se usa cpu.", DEVICE_ENV)
            return "cpu"
        return forced

    if _cuda_available(torch_module):
        return "cuda"
    if _mps_available(torch_module, system, machine):
        return "mps"
    return "cpu"
