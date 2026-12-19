"""Optional Gio watched-folder support.

Gio is imported lazily so the optimize CLI never needs a display or GTK.
The watcher waits for CHANGES_DONE_HINT where available and always requires
stable size/mtime observations before handing a file to the pipeline.
"""

from __future__ import annotations

import os
import stat
from typing import Callable

from .paths import canonical_dir, ensure_dir
from .pipeline import should_ignore_path


def file_signature(path: str) -> tuple[int, int] | None:
    """Return (size, mtime_ns) for a regular file, else None."""
    try:
        info = os.stat(path, follow_symlinks=False)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return info.st_size, info.st_mtime_ns


class StabilityTracker:
    """Count consecutive identical observations of a file signature."""

    def __init__(self) -> None:
        self._state: dict[str, tuple[int, tuple[int, int] | None]] = {}

    def observe(self, key: str, signature: tuple[int, int] | None) -> int:
        if signature is None:
            self._state.pop(key, None)
            return 0
        count, previous = self._state.get(key, (0, None))
        if signature == previous:
            count += 1
        else:
            count = 1
        self._state[key] = (count, signature)
        return count

    def reset(self, key: str) -> None:
        self._state.pop(key, None)


class FolderWatcher:
    """Watch a directory and call callback(path) for stable, safe new files."""

    def __init__(
        self,
        watch_dir: str,
        output_dir: str | None,
        callback: Callable[[str], None],
        *,
        debounce_ms: int = 750,
    ) -> None:
        self.watch_dir = canonical_dir(watch_dir)
        self.output_dir = canonical_dir(output_dir) if output_dir else None
        self.callback = callback
        self.debounce_ms = debounce_ms
        self._monitor = None
        self._timers: dict[str, int] = {}
        self._tracker = StabilityTracker()
        self._done_hints: set[str] = set()
        self._Gio = None
        self._GLib = None

    def start(self) -> None:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        self._Gio = Gio
        self._GLib = GLib
        if not os.path.isdir(self.watch_dir):
            raise OSError(f"watch folder does not exist: {self.watch_dir}")
        if self.output_dir:
            ensure_dir(self.output_dir)
        watched = Gio.File.new_for_path(self.watch_dir)
        self._monitor = watched.monitor_directory(
            Gio.FileMonitorFlags.WATCH_MOVES, None
        )
        self._monitor.connect("changed", self._on_changed)

    def stop(self) -> None:
        if self._monitor is not None:
            self._monitor.cancel()
            self._monitor = None
        if self._GLib is not None:
            for source_id in list(self._timers.values()):
                try:
                    self._GLib.source_remove(source_id)
                except Exception:
                    pass
        self._timers.clear()
        self._done_hints.clear()

    def _on_changed(self, _monitor, file, _other, event) -> None:
        Gio = self._Gio
        if event in (
            Gio.FileMonitorEvent.DELETED,
            Gio.FileMonitorEvent.UNMOUNTED,
        ):
            return
        path = file.get_path() if file is not None else None
        if not path:
            return
        if event == Gio.FileMonitorEvent.CHANGES_DONE_HINT:
            self._done_hints.add(path)
        if should_ignore_path(path, self.watch_dir, self.output_dir):
            return
        self._schedule(path)

    def _schedule(self, path: str) -> None:
        if path in self._timers or self._GLib is None:
            return
        self._timers[path] = self._GLib.timeout_add(
            self.debounce_ms, self._check_stable, path
        )

    def _check_stable(self, path: str) -> bool:
        self._timers.pop(path, None)
        if should_ignore_path(path, self.watch_dir, self.output_dir):
            self._tracker.reset(path)
            self._done_hints.discard(path)
            return False
        signature = file_signature(path)
        count = self._tracker.observe(path, signature)
        if count == 0:
            self._done_hints.discard(path)
            return False
        # With a CHANGES_DONE_HINT two identical observations are enough.
        # Without one, require a longer stable window as a safe fallback.
        required = 2 if path in self._done_hints else 4
        if count >= required:
            self._tracker.reset(path)
            self._done_hints.discard(path)
            try:
                self.callback(path)
            except Exception:
                import traceback

                traceback.print_exc()
            return False
        self._schedule(path)
        return False