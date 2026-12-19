"""GTK4/libadwaita application entry point."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio

from . import APP_ID, APP_NAME
from .window import SqueezeClipWindow


class SqueezeClipApplication(Adw.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self.window: SqueezeClipWindow | None = None

    def do_activate(self) -> None:
        if self.window is None:
            self.window = SqueezeClipWindow(application=self)
        self.window.present()


def run_application(argv: list[str] | None = None) -> int:
    app = SqueezeClipApplication()
    # Do not pass CLI subcommand arguments into GApplication's parser.
    return app.run([APP_NAME])