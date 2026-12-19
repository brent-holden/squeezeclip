"""Flatpak host execution for the external media engines.

The Flatpak sandbox deliberately does not bundle ImageMagick, ffmpeg, or
Ghostscript.  When SQUEEZECLIP_HOST_EXEC=1, host engine paths are resolved
with ``flatpak-spawn --host which`` and every engine argv is prefixed with
``flatpak-spawn --host``.  All commands remain argv arrays executed with
shell=False.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Sequence

ENV_FLAG = "SQUEEZECLIP_HOST_EXEC"
HOST_ENGINE_NAMES = ("magick", "ffmpeg", "ffprobe", "gs")


class HostExecError(RuntimeError):
    """Host execution was requested but flatpak-spawn is unavailable."""


def enabled() -> bool:
    return os.environ.get(ENV_FLAG) == "1"


def find_flatpak_spawn(which=shutil.which) -> str | None:
    return which("flatpak-spawn")


def resolve_host_executable(
    name: str,
    *,
    spawn: str | None = None,
    timeout: float = 15.0,
) -> str | None:
    """Resolve one host executable through flatpak-spawn.

    Returns an absolute host path, or None when flatpak-spawn/the executable
    is unavailable.  ``which`` is a fixed host command; no shell is involved.
    """
    spawn = spawn or find_flatpak_spawn()
    if not spawn:
        return None
    try:
        result = subprocess.run(
            [spawn, "--host", "which", name],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        candidate = line.strip()
        if candidate.startswith("/"):
            return candidate
    return None


def detect_host_engines(
    *,
    which=shutil.which,
    spawn: str | None = None,
) -> dict[str, str | None]:
    """Resolve all host engines, returning None for missing ones."""
    spawn = spawn if spawn is not None else find_flatpak_spawn(which)
    if not spawn:
        return {name: None for name in HOST_ENGINE_NAMES}
    return {
        name: resolve_host_executable(name, spawn=spawn)
        for name in HOST_ENGINE_NAMES
    }


def wrap_argv(argv: Sequence[str], *, which=shutil.which) -> list[str]:
    """Prefix an engine argv with flatpak-spawn --host."""
    spawn = find_flatpak_spawn(which)
    if not spawn:
        raise HostExecError(
            f"{ENV_FLAG}=1 but flatpak-spawn was not found on PATH"
        )
    return [spawn, "--host", *argv]