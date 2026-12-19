"""Target-size parsing.

Contract (binding):
  * KB/MB/GB are decimal (1000, 1000**2, 1000**3).
  * KiB/MiB/GiB are binary (1024, 1024**2, 1024**3).
  * A bare number means bytes.
  * Zero, negative, malformed, and unreasonably small targets are rejected.
  * Targets are best effort, never a guarantee.
"""

from __future__ import annotations

import re

MIN_TARGET_BYTES = 1024  # 1 KiB; smaller targets are not meaningful for real media.

_UNITS = {
    "b": 1,
    "kb": 1000,
    "mb": 1000**2,
    "gb": 1000**3,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
}

_TARGET_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s*$")


class TargetSizeError(ValueError):
    """Raised when a --target-size value is invalid."""


def parse_target_size(text: str) -> int:
    if text is None:
        raise TargetSizeError("target size is required")
    raw = str(text).strip()
    if not raw:
        raise TargetSizeError("target size is empty")
    if raw.startswith(("-", "+")):
        raise TargetSizeError(f"invalid target size {text!r}: negative values are not allowed")
    match = _TARGET_RE.match(raw)
    if not match:
        raise TargetSizeError(
            f"invalid target size {text!r}: use forms such as 500KB, 1.5MB, or 800KiB"
        )
    number_text, unit_text = match.groups()
    unit = (unit_text or "b").lower()
    if unit not in _UNITS:
        raise TargetSizeError(
            f"invalid target size {text!r}: unknown unit {unit_text!r} "
            "(use KB, MB, KiB, or MiB)"
        )
    try:
        value = float(number_text) * _UNITS[unit]
    except OverflowError:
        raise TargetSizeError(f"invalid target size {text!r}: value is too large") from None
    if value <= 0:
        raise TargetSizeError(f"invalid target size {text!r}: must be greater than zero")
    size = int(round(value))
    if size < MIN_TARGET_BYTES:
        raise TargetSizeError(
            f"invalid target size {text!r}: minimum is {MIN_TARGET_BYTES} bytes (1 KiB)"
        )
    return size


def format_bytes(size: int | None) -> str:
    if size is None:
        return "unknown"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1000.0 or unit == "GB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1000.0
    return f"{size} B"