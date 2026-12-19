"""XDG paths and small filesystem helpers.

This module is deliberately free of GTK/Gio imports so the CLI can run headless.
"""

from __future__ import annotations

import os
from pathlib import Path


def home() -> str:
    return str(Path.home())


def xdg_config_home() -> str:
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(home(), ".config")


def xdg_data_home() -> str:
    return os.environ.get("XDG_DATA_HOME") or os.path.join(home(), ".local", "share")


def xdg_cache_home() -> str:
    return os.environ.get("XDG_CACHE_HOME") or os.path.join(home(), ".cache")


def config_dir() -> str:
    return os.path.join(xdg_config_home(), "squeezeclip")


def data_dir() -> str:
    return os.path.join(xdg_data_home(), "squeezeclip")


def default_output_dir() -> str:
    return os.path.join(home(), "Optimized")


def expand_path(path: str) -> str:
    """Expand ~ and make a path absolute without resolving symlinks."""
    return os.path.abspath(os.path.expanduser(path))


def canonical_dir(path: str) -> str:
    """Canonical path used for watcher/output-loop suppression."""
    return os.path.realpath(os.path.abspath(os.path.expanduser(path)))


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path