"""Main window: drop zone, options, optional watched folder, and history."""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import APP_NAME
from .engines import PDF_PRESETS, SubprocessRunner, detect_capabilities
from .history import HistoryEntry, HistoryStore
from .pipeline import OptimizeOptions, OptimizeResult, optimize_file
from .settings import SettingsStore
from .targets import TargetSizeError, format_bytes, parse_target_size
from .watcher import FolderWatcher

STATUS_TEXT = {
    "optimized": "optimized",
    "skipped_larger": "skipped (larger)",
    "missing_dependency": "missing dependency",
    "unsupported": "unsupported",
    "error": "error",
}

CSS = b"""
.drop-zone {
    border: 2px dashed #9a9a9a;
    border-radius: 12px;
    padding: 20px;
}
.drop-zone.drag-hover {
    border-color: #3584e4;
    background-color: rgba(53, 132, 228, 0.08);
}
"""


class SqueezeClipWindow(Adw.ApplicationWindow):
    def __init__(self, *, application: Adw.Application) -> None:
        super().__init__(application=application)
        self.set_title(APP_NAME)
        self.set_default_size(800, 820)

        self.settings_store = SettingsStore()
        self.settings = self.settings_store.settings
        self.history_store = HistoryStore()
        self.runner = SubprocessRunner()
        self.caps = detect_capabilities()
        self.executor = ThreadPoolExecutor(max_workers=2)
        self.cancel_event = threading.Event()
        self.watcher: FolderWatcher | None = None
        self._watcher_running = False

        self._install_css()
        self._build_ui()
        self._refresh_dependency_banner()
        self._load_history()
        if self.settings.watch_enabled and self.settings.watch_dir:
            if not self._start_watcher():
                self.watch_switch.set_active(False)
        self.connect("close-request", self._on_close_request)

    # ------------------------------------------------------------------ UI
    def _install_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def _build_ui(self) -> None:
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.WindowTitle(title=APP_NAME, subtitle="Safe media optimization")
        )
        toolbar.add_top_bar(header)

        self.toast_overlay = Adw.ToastOverlay()
        toolbar.set_content(self.toast_overlay)
        self.set_content(toolbar)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(14)
        content.set_margin_bottom(14)
        content.set_margin_start(16)
        content.set_margin_end(16)
        self.toast_overlay.set_child(content)

        self.banner = Adw.Banner()
        self.banner.set_revealed(False)
        content.append(self.banner)

        content.append(self._build_drop_zone())
        content.append(self._build_options_group())
        content.append(self._build_watch_group())
        content.append(self._build_history())

    def _build_drop_zone(self) -> Gtk.Widget:
        self.drop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.drop_box.add_css_class("drop-zone")
        self.drop_box.set_size_request(-1, 150)
        self.drop_box.set_halign(Gtk.Align.FILL)
        self.drop_box.set_valign(Gtk.Align.CENTER)

        icon = Gtk.Image.new_from_icon_name("document-send-symbolic")
        icon.set_pixel_size(38)
        self.drop_box.append(icon)

        title = Gtk.Label(label="Drop images, videos, or PDFs here")
        title.add_css_class("title-3")
        self.drop_box.append(title)

        subtitle = Gtk.Label(
            label="Originals are never modified. Output goes to the folder below."
        )
        subtitle.add_css_class("dim-label")
        self.drop_box.append(subtitle)

        choose = Gtk.Button(label="Choose Files…")
        choose.set_halign(Gtk.Align.CENTER)
        choose.connect("clicked", lambda *_: self._choose_files())
        self.drop_box.append(choose)

        target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        target.connect("drop", self._on_drop)
        target.connect("enter", self._on_drag_enter)
        target.connect("leave", self._on_drag_leave)
        self.drop_box.add_controller(target)
        self.drop_target = target
        return self.drop_box

    def _build_options_group(self) -> Gtk.Widget:
        group = Adw.PreferencesGroup(title="Optimization")

        self.output_row = Adw.ActionRow(title="Output folder")
        self.output_row.set_use_markup(False)
        self.output_row.set_subtitle(self.settings.resolved_output_dir())
        output_button = Gtk.Button(label="Choose…")
        output_button.set_valign(Gtk.Align.CENTER)
        output_button.connect("clicked", lambda *_: self._choose_output_dir())
        self.output_row.add_suffix(output_button)
        group.add(self.output_row)

        dimension_row = Adw.ActionRow(
            title="Maximum longest edge",
            subtitle="Pixels; 0 means no resize limit and images are never upscaled",
        )
        self.dimension_spin = Gtk.SpinButton.new_with_range(0, 10000, 100)
        self.dimension_spin.set_value(self.settings.max_dimension or 0)
        self.dimension_spin.set_valign(Gtk.Align.CENTER)
        dimension_row.add_suffix(self.dimension_spin)
        group.add(dimension_row)

        quality_row = Adw.ActionRow(
            title="Image quality",
            subtitle="Used for JPEG/WebP/AVIF; PNG searches dimensions instead",
        )
        self.quality_spin = Gtk.SpinButton.new_with_range(1, 100, 1)
        self.quality_spin.set_value(self.settings.quality)
        self.quality_spin.set_valign(Gtk.Align.CENTER)
        quality_row.add_suffix(self.quality_spin)
        group.add(quality_row)

        target_row = Adw.ActionRow(
            title="Target size (best effort)",
            subtitle="KB/MB are decimal; KiB/MiB are binary; empty means no target",
        )
        self.target_entry = Gtk.Entry()
        self.target_entry.set_placeholder_text("e.g. 500KB")
        self.target_entry.set_text(self.settings.target_size)
        self.target_entry.set_width_chars(14)
        self.target_entry.set_valign(Gtk.Align.CENTER)
        target_row.add_suffix(self.target_entry)
        group.add(target_row)

        format_row = Adw.ActionRow(
            title="Image format",
            subtitle="Explicit conversion is the only mode allowed to publish a larger file",
        )
        self.format_values = [""]
        format_labels = ["Same as input", "JPEG", "PNG", "WebP"]
        self.format_values += ["jpeg", "png", "webp"]
        if self.caps.avif:
            format_labels.append("AVIF")
            self.format_values.append("avif")
        self.format_dropdown = Gtk.DropDown.new_from_strings(format_labels)
        self.format_dropdown.set_valign(Gtk.Align.CENTER)
        if self.settings.output_format in self.format_values:
            self.format_dropdown.set_selected(
                self.format_values.index(self.settings.output_format)
            )
        format_row.add_suffix(self.format_dropdown)
        group.add(format_row)

        pdf_row = Adw.ActionRow(
            title="PDF preset",
            subtitle="Used when no target size is set; targets try all presets",
        )
        self.pdf_values = list(PDF_PRESETS)
        self.pdf_dropdown = Gtk.DropDown.new_from_strings(
            ["Screen (smallest)", "eBook", "Printer"]
        )
        self.pdf_dropdown.set_valign(Gtk.Align.CENTER)
        if self.settings.pdf_preset in self.pdf_values:
            self.pdf_dropdown.set_selected(
                self.pdf_values.index(self.settings.pdf_preset)
            )
        pdf_row.add_suffix(self.pdf_dropdown)
        group.add(pdf_row)

        strip_row = Adw.ActionRow(
            title="Strip metadata",
            subtitle="Removes EXIF/IPTC/XMP; ICC color profiles are always preserved",
        )
        self.strip_switch = Gtk.Switch()
        self.strip_switch.set_active(self.settings.strip_metadata)
        self.strip_switch.set_valign(Gtk.Align.CENTER)
        strip_row.add_suffix(self.strip_switch)
        group.add(strip_row)

        return group

    def _build_watch_group(self) -> Gtk.Widget:
        group = Adw.PreferencesGroup(
            title="Watched folder (optional)",
            description=(
                "New files are optimized after they finish copying. "
                "SqueezeClip's own output directory and generated names are ignored."
            ),
        )
        self.watch_row = Adw.ActionRow(title="Watch folder")
        self.watch_row.set_use_markup(False)
        self.watch_row.set_subtitle(self.settings.watch_dir or "Not selected")
        choose = Gtk.Button(label="Choose…")
        choose.set_valign(Gtk.Align.CENTER)
        choose.connect("clicked", lambda *_: self._choose_watch_dir(False))
        self.watch_row.add_suffix(choose)
        self.watch_switch = Gtk.Switch()
        self.watch_switch.set_valign(Gtk.Align.CENTER)
        self.watch_switch.set_active(
            self.settings.watch_enabled and bool(self.settings.watch_dir)
        )
        self.watch_switch.connect("state-set", self._on_watch_state_set)
        self.watch_row.add_suffix(self.watch_switch)
        group.add(self.watch_row)
        return group

    def _build_history(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_vexpand(True)
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title = Gtk.Label(label="History")
        title.add_css_class("title-4")
        title.set_hexpand(True)
        title.set_xalign(0)
        header.append(title)
        clear = Gtk.Button(label="Clear")
        clear.connect("clicked", lambda *_: self._clear_history())
        header.append(clear)
        box.append(header)

        self.history_list = Gtk.ListBox()
        self.history_list.add_css_class("boxed-list")
        self.history_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.history_empty = Gtk.Label(label="No optimizations yet.")
        self.history_empty.add_css_class("dim-label")
        self.history_empty.set_margin_top(18)
        self.history_empty.set_margin_bottom(18)
        self.history_list.set_placeholder(self.history_empty)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.set_min_content_height(220)
        scroll.set_child(self.history_list)
        box.append(scroll)
        return box

    # ------------------------------------------------------------- settings
    def _refresh_dependency_banner(self) -> None:
        missing: list[str] = []
        if not self.caps.magick:
            missing.append("ImageMagick (magick) for images")
        if (
            not self.caps.ffmpeg
            or not self.caps.ffprobe
            or self.caps.h264_encoder is None
            or not self.caps.aac
        ):
            missing.append("ffmpeg/ffprobe with H.264 and AAC for video")
        if not self.caps.ghostscript:
            missing.append("Ghostscript (gs) for PDFs")
        if missing:
            self.banner.set_title(
                "Unavailable: " + "; ".join(missing) + ". Other formats still work."
            )
        self.banner.set_revealed(bool(missing))

    def _sync_settings_from_widgets(self) -> None:
        self.settings.output_dir = self.output_row.get_subtitle() or ""
        dimension = int(self.dimension_spin.get_value())
        self.settings.max_dimension = dimension if dimension > 0 else None
        self.settings.quality = int(self.quality_spin.get_value())
        self.settings.target_size = self.target_entry.get_text().strip()
        selected = self.format_dropdown.get_selected()
        if 0 <= selected < len(self.format_values):
            self.settings.output_format = self.format_values[selected]
        pdf_selected = self.pdf_dropdown.get_selected()
        if 0 <= pdf_selected < len(self.pdf_values):
            self.settings.pdf_preset = self.pdf_values[pdf_selected]
        self.settings.strip_metadata = self.strip_switch.get_active()
        self.settings_store.save()

    def _current_options(self) -> OptimizeOptions | None:
        self._sync_settings_from_widgets()
        target_bytes = None
        if self.settings.target_size:
            try:
                target_bytes = parse_target_size(self.settings.target_size)
            except TargetSizeError as exc:
                self._toast(str(exc))
                return None
        return OptimizeOptions(
            output_dir=self.settings.resolved_output_dir(),
            max_dimension=self.settings.max_dimension,
            quality=self.settings.quality,
            target_bytes=target_bytes,
            output_format=self.settings.output_format or None,
            strip_metadata=self.settings.strip_metadata,
            pdf_preset=self.settings.pdf_preset,
        )

    # --------------------------------------------------------------- actions
    def _choose_files(self) -> None:
        dialog = Gtk.FileDialog(title="Choose media to optimize", modal=True)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        media_filter = Gtk.FileFilter()
        media_filter.set_name("Images, video, and PDF")
        for mime in (
            "image/jpeg",
            "image/png",
            "image/webp",
            "video/mp4",
            "video/webm",
            "video/quicktime",
            "application/pdf",
        ):
            media_filter.add_mime_type(mime)
        filters.append(media_filter)
        all_files = Gtk.FileFilter()
        all_files.set_name("All files")
        all_files.add_pattern("*")
        filters.append(all_files)
        dialog.set_filters(filters)
        dialog.open_multiple(self, None, self._on_files_chosen)

    def _on_files_chosen(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            model = dialog.open_multiple_finish(result)
        except GLib.Error:
            return
        paths = []
        for index in range(model.get_n_items()):
            file = model.get_item(index)
            path = file.get_path() if file is not None else None
            if path:
                paths.append(path)
        self.enqueue_files(paths)

    def _choose_output_dir(self) -> None:
        dialog = Gtk.FileDialog(title="Choose output folder", modal=True)
        dialog.select_folder(self, None, self._on_output_dir_chosen)

    def _on_output_dir_chosen(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        path = folder.get_path() if folder is not None else None
        if not path:
            return
        self.settings.output_dir = path
        self.output_row.set_subtitle(path)
        self.settings_store.save()
        if self._watcher_running:
            self._stop_watcher()
            self._start_watcher()

    def _choose_watch_dir(self, enable_after: bool) -> None:
        dialog = Gtk.FileDialog(title="Choose watched folder", modal=True)
        dialog.select_folder(
            self, None, lambda d, r: self._on_watch_dir_chosen(d, r, enable_after)
        )

    def _on_watch_dir_chosen(
        self, dialog: Gtk.FileDialog, result, enable_after: bool
    ) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        path = folder.get_path() if folder is not None else None
        if not path:
            return
        self.settings.watch_dir = path
        self.watch_row.set_subtitle(path)
        self.settings_store.save()
        if self._watcher_running:
            self._stop_watcher()
            self._start_watcher()
        elif enable_after:
            self.watch_switch.set_active(True)

    def _on_watch_state_set(self, switch: Gtk.Switch, state: bool) -> bool:
        if state:
            if not self.settings.watch_dir:
                self._choose_watch_dir(True)
                return True
            if not self._start_watcher():
                switch.set_active(False)
                return True
        else:
            self._stop_watcher()
        self.settings.watch_enabled = state
        self.settings_store.save()
        return False

    def _start_watcher(self) -> bool:
        if not self.settings.watch_dir:
            return False
        try:
            watcher = FolderWatcher(
                self.settings.watch_dir,
                self.settings.resolved_output_dir(),
                lambda path: GLib.idle_add(self._on_watched_file, path),
            )
            watcher.start()
        except OSError as exc:
            self._toast(f"Cannot watch folder: {exc}")
            return False
        self.watcher = watcher
        self._watcher_running = True
        self.settings.watch_enabled = True
        self.settings_store.save()
        self._toast(f"Watching {watcher.watch_dir}")
        return True

    def _stop_watcher(self, *, persist: bool = True) -> None:
        if self.watcher is not None:
            self.watcher.stop()
            self.watcher = None
        self._watcher_running = False
        if persist:
            self.settings.watch_enabled = False
            self.settings_store.save()

    def _on_watched_file(self, path: str) -> bool:
        self.enqueue_files([path])
        return False

    def enqueue_files(self, paths: list[str]) -> None:
        options = self._current_options()
        if options is None:
            return
        for path in paths:
            if not os.path.isfile(path):
                self._toast(f"Not a regular file: {path}")
                continue
            self.executor.submit(self._run_job, path, options)

    def _run_job(self, path: str, options: OptimizeOptions) -> None:
        try:
            result = optimize_file(
                path, options, self.runner, self.caps, self.cancel_event
            )
        except Exception as exc:  # keep the UI alive on unexpected engine errors
            result = OptimizeResult(
                input_path=path,
                media_type="unknown",
                status="error",
                input_bytes=0,
                target_bytes=options.target_bytes,
                error=str(exc),
            )
        GLib.idle_add(self._on_job_done, HistoryEntry.from_result(result))

    def _on_job_done(self, entry: HistoryEntry) -> bool:
        self.history_store.add(entry)
        self._prepend_history_row(entry)
        name = os.path.basename(entry.input_path)
        if entry.status == "optimized":
            message = (
                f"{name}: {format_bytes(entry.input_bytes)} → "
                f"{format_bytes(entry.output_bytes)}"
            )
            if entry.target_bytes is not None and not entry.target_met:
                message += " (target not met)"
            self._toast(message)
        elif entry.status == "skipped_larger":
            self._toast(f"{name}: no candidate was smaller than the input")
        else:
            self._toast(f"{name}: {entry.error or entry.status}")
        return False

    # -------------------------------------------------------------- history
    def _load_history(self) -> None:
        for entry in self.history_store.all():
            self._append_history_row(entry)

    def _history_subtitle(self, entry: HistoryEntry) -> str:
        media = entry.media_type.upper()
        if entry.status == "optimized":
            text = (
                f"{media} · {format_bytes(entry.input_bytes)} → "
                f"{format_bytes(entry.output_bytes)}"
            )
            if entry.target_bytes is not None:
                text += " · target met" if entry.target_met else " · target not met"
        elif entry.status == "skipped_larger":
            text = f"{media} · {format_bytes(entry.input_bytes)} · no smaller output"
        else:
            text = f"{media} · {entry.error or STATUS_TEXT.get(entry.status, entry.status)}"
        return text

    def _make_history_row(self, entry: HistoryEntry) -> Adw.ActionRow:
        row = Adw.ActionRow()
        row.set_use_markup(False)
        row.set_title(os.path.basename(entry.input_path) or entry.input_path)
        row.set_subtitle(self._history_subtitle(entry))
        row.set_subtitle_lines(2)

        copy_button = Gtk.Button(icon_name="edit-copy-symbolic")
        copy_button.set_tooltip_text("Copy output file URI and path")
        copy_button.set_valign(Gtk.Align.CENTER)
        copy_button.connect(
            "clicked", lambda *_: self._copy_result(entry.output_path)
        )
        open_button = Gtk.Button(icon_name="folder-open-symbolic")
        open_button.set_tooltip_text("Open output folder")
        open_button.set_valign(Gtk.Align.CENTER)
        open_button.connect(
            "clicked", lambda *_: self._open_output_folder(entry.output_path)
        )
        if not entry.output_path:
            copy_button.set_sensitive(False)
            open_button.set_sensitive(False)
        row.add_suffix(copy_button)
        row.add_suffix(open_button)
        return row

    def _prepend_history_row(self, entry: HistoryEntry) -> None:
        self.history_list.prepend(self._make_history_row(entry))

    def _append_history_row(self, entry: HistoryEntry) -> None:
        self.history_list.append(self._make_history_row(entry))

    def _clear_history(self) -> None:
        self.history_store.clear()
        while True:
            row = self.history_list.get_row_at_index(0)
            if row is None:
                break
            self.history_list.remove(row)

    def _copy_result(self, output_path: str | None) -> None:
        if not output_path:
            return
        display = Gdk.Display.get_default()
        if display is None:
            self._toast("No display clipboard available")
            return
        clipboard = display.get_clipboard()
        try:
            uri = Gio.File.new_for_path(output_path).get_uri()
            uri_bytes = GLib.Bytes.new((uri + "\r\n").encode("utf-8"))
            text_bytes = GLib.Bytes.new(output_path.encode("utf-8"))
            provider = Gdk.ContentProvider.new_union(
                [
                    Gdk.ContentProvider.new_for_bytes("text/uri-list", uri_bytes),
                    Gdk.ContentProvider.new_for_bytes(
                        "text/plain;charset=utf-8", text_bytes
                    ),
                ]
            )
            clipboard.set_content(provider)
        except Exception:
            clipboard.set_text(output_path)
        self._toast("Output file URI and path copied")

    def _open_output_folder(self, output_path: str | None) -> None:
        if not output_path:
            return
        directory = os.path.dirname(output_path)
        try:
            uri = GLib.filename_to_uri(directory, None)
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except GLib.Error as exc:
            self._toast(f"Could not open folder: {exc.message}")

    # ------------------------------------------------------------- drag/drop
    def _on_drag_enter(self, _target, _x: float, _y: float) -> Gdk.DragAction:
        self.drop_box.add_css_class("drag-hover")
        return Gdk.DragAction.COPY

    def _on_drag_leave(self, _target) -> None:
        self.drop_box.remove_css_class("drag-hover")

    def _on_drop(self, _target, value, _x: float, _y: float) -> bool:
        self.drop_box.remove_css_class("drag-hover")
        paths: list[str] = []
        if isinstance(value, Gdk.FileList):
            for file in value.get_files():
                path = file.get_path() if file is not None else None
                if path:
                    paths.append(path)
        if not paths:
            self._toast("Drop did not contain local files")
            return False
        self.enqueue_files(paths)
        return True

    # ---------------------------------------------------------------- misc
    def _toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(4)
        self.toast_overlay.add_toast(toast)

    def _on_close_request(self, _window) -> bool:
        self.cancel_event.set()
        self._stop_watcher(persist=False)
        self.executor.shutdown(wait=False, cancel_futures=True)
        return False