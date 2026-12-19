"""Small JSON settings store under XDG_CONFIG_HOME."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass

from .paths import config_dir, default_output_dir, ensure_dir


@dataclass
class Settings:
    output_dir: str = ""
    max_dimension: int | None = None
    quality: int = 85
    target_size: str = ""
    output_format: str = ""
    pdf_preset: str = "ebook"
    strip_metadata: bool = True
    watch_dir: str = ""
    watch_enabled: bool = False

    def resolved_output_dir(self) -> str:
        return self.output_dir or default_output_dir()


class SettingsStore:
    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(config_dir(), "settings.json")
        self.settings = Settings()
        self.load()

    def load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        current = asdict(self.settings)
        for key in current:
            if key in raw:
                current[key] = raw[key]
        try:
            quality = int(current["quality"])
            if not 1 <= quality <= 100:
                quality = 85
        except (TypeError, ValueError):
            quality = 85
        max_dimension = current["max_dimension"]
        try:
            max_dimension = int(max_dimension) if max_dimension else None
            if max_dimension is not None and max_dimension <= 0:
                max_dimension = None
        except (TypeError, ValueError):
            max_dimension = None
        self.settings = Settings(
            output_dir=str(current["output_dir"] or ""),
            max_dimension=max_dimension,
            quality=quality,
            target_size=str(current["target_size"] or ""),
            output_format=str(current["output_format"] or ""),
            pdf_preset=str(current["pdf_preset"] or "ebook"),
            strip_metadata=bool(current["strip_metadata"]),
            watch_dir=str(current["watch_dir"] or ""),
            watch_enabled=bool(current["watch_enabled"]),
        )

    def save(self) -> None:
        ensure_dir(os.path.dirname(self.path))
        temp_path = self.path + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(asdict(self.settings), handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, self.path)