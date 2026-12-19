from __future__ import annotations

import os
import time

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="GTK smoke test needs a display (run under xvfb-run)",
)


@pytest.fixture(autouse=True)
def isolated_xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))


def pump_events(duration: float = 0.3) -> None:
    from gi.repository import GLib

    context = GLib.MainContext.default()
    end = time.monotonic() + duration
    while time.monotonic() < end:
        while context.pending():
            context.iteration(False)
        time.sleep(0.01)


@pytest.fixture(scope="module")
def app():
    from squeezeclip.application import SqueezeClipApplication

    application = SqueezeClipApplication()
    application.register(None)
    return application


def make_window(app):
    from squeezeclip.window import SqueezeClipWindow

    return SqueezeClipWindow(application=app)


def test_window_builds_drop_zone_and_history(app):
    from squeezeclip.history import HistoryEntry

    window = make_window(app)
    try:
        assert window.get_title() == "SqueezeClip"
        assert window.drop_target is not None
        entry = HistoryEntry(
            id="test",
            timestamp="2026-01-01T00:00:00+00:00",
            input_path="/tmp/photo.jpg",
            output_path="/tmp/out/photo.optimized.jpg",
            media_type="image",
            status="optimized",
            input_bytes=1000,
            output_bytes=500,
            target_bytes=None,
            target_met=None,
            error=None,
            message="test",
        )
        window._prepend_history_row(entry)
        assert window.history_list.get_row_at_index(0) is not None
        window._copy_result(entry.output_path)
        window._clear_history()
        assert window.history_list.get_row_at_index(0) is None
        window.present()
        pump_events()
    finally:
        window.destroy()


def test_window_starts_with_missing_engines(monkeypatch, app):
    import squeezeclip.window as window_module
    from squeezeclip.engines import Capabilities, EnginePaths

    monkeypatch.setattr(
        window_module,
        "detect_capabilities",
        lambda: Capabilities(paths=EnginePaths()),
    )
    window = make_window(app)
    try:
        assert window.banner.get_revealed()
        assert "ImageMagick" in window.banner.get_title()
        assert window.drop_target is not None
    finally:
        window.destroy()