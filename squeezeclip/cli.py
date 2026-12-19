"""SqueezeClip command-line interface.

This module must not import GTK or require a display. The GUI is imported
lazily only when no subcommand (or the explicit `gui` subcommand) is used.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import (
    EXIT_FAILURE,
    EXIT_INVALID_ARGS,
    EXIT_MISSING_DEP,
    EXIT_OK,
    __version__,
)
from .engines import PDF_PRESETS, SubprocessRunner, detect_capabilities
from .paths import default_output_dir, ensure_dir, expand_path, home
from .pipeline import OptimizeOptions, OptimizeResult, exit_code_for, optimize_file
from .targets import TargetSizeError, format_bytes, parse_target_size


class UsageError(ValueError):
    pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="squeezeclip",
        description=(
            "Optimize images, videos, and PDFs without overwriting originals. "
            "Run with no arguments to open the GTK/libadwaita UI."
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    subparsers = parser.add_subparsers(dest="command")

    def add_common(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--max-dimension",
            type=int,
            default=None,
            metavar="N",
            help="maximum longest edge in pixels; never upscales",
        )
        sub.add_argument(
            "--quality",
            type=int,
            default=85,
            metavar="N",
            help="image quality 1-100 (default: 85)",
        )
        sub.add_argument(
            "--target-size",
            default=None,
            metavar="SIZE",
            help="best-effort target, e.g. 500KB, 1.5MB, 800KiB (KB/MB decimal)",
        )
        sub.add_argument(
            "--output-dir",
            default=None,
            metavar="DIR",
            help=f"output directory (default: {default_output_dir()})",
        )
        sub.add_argument(
            "--format",
            choices=("jpeg", "png", "webp", "avif"),
            default=None,
            help="explicit image conversion; this is the only mode that may publish a larger file",
        )
        sub.add_argument(
            "--pdf-preset",
            choices=PDF_PRESETS,
            default="ebook",
            help="Ghostscript preset when no target size is given (default: ebook)",
        )
        sub.add_argument(
            "--no-strip-metadata",
            action="store_true",
            help="keep EXIF/IPTC/XMP metadata (ICC color profiles are always kept)",
        )
        sub.add_argument(
            "--json",
            action="store_true",
            help="emit machine-readable JSON",
        )

    optimize = subparsers.add_parser(
        "optimize", help="optimize one or more files", description="Optimize files."
    )
    optimize.add_argument("files", nargs="+", metavar="FILE")
    add_common(optimize)

    watch = subparsers.add_parser(
        "watch",
        help="watch a folder and optimize stable new files",
        description=(
            "Watch a folder for new files. With --once, wait for one stable "
            "file event, optimize that file, and exit; existing files are not "
            "processed."
        ),
    )
    watch.add_argument(
        "--watch-dir",
        default=None,
        metavar="DIR",
        help="folder to watch (default: ~/SqueezeClip)",
    )
    watch.add_argument(
        "--once",
        action="store_true",
        help="exit after the first stable file event",
    )
    add_common(watch)

    subparsers.add_parser("gui", help="open the GTK/libadwaita UI")
    return parser


def _options_from_args(args: argparse.Namespace) -> OptimizeOptions:
    if args.max_dimension is not None and args.max_dimension <= 0:
        raise UsageError("--max-dimension must be a positive integer")
    if not 1 <= args.quality <= 100:
        raise UsageError("--quality must be between 1 and 100")
    target_bytes = None
    if args.target_size:
        try:
            target_bytes = parse_target_size(args.target_size)
        except TargetSizeError as exc:
            raise UsageError(str(exc)) from exc
    return OptimizeOptions(
        output_dir=args.output_dir or default_output_dir(),
        max_dimension=args.max_dimension,
        quality=args.quality,
        target_bytes=target_bytes,
        output_format=args.format,
        strip_metadata=not args.no_strip_metadata,
        pdf_preset=args.pdf_preset,
    )


def _print_human(result: OptimizeResult) -> None:
    name = os.path.basename(result.input_path)
    if result.status == "optimized":
        before = format_bytes(result.input_bytes)
        after = format_bytes(result.output_bytes)
        saved = ""
        if result.output_bytes is not None and result.input_bytes:
            percent = 100.0 * (result.input_bytes - result.output_bytes) / result.input_bytes
            saved = f" ({percent:.1f}% smaller)"
        print(f"{name}: {before} -> {after}{saved}")
        print(f"  output: {result.output_path}")
        if result.target_bytes is not None:
            if result.target_met:
                print(f"  target met: {format_bytes(result.target_bytes)}")
            else:
                print(
                    f"  target not met (best effort): {format_bytes(result.target_bytes)}"
                )
    elif result.status == "skipped_larger":
        print(f"{name}: skipped; no candidate was smaller than the input")
        if result.message:
            print(f"  {result.message}")
    elif result.status == "missing_dependency":
        print(f"{name}: missing dependency: {result.error}", file=sys.stderr)
    elif result.status == "unsupported":
        print(f"{name}: unsupported: {result.error}", file=sys.stderr)
    else:
        print(f"{name}: error: {result.error}", file=sys.stderr)


def _run_optimize(args: argparse.Namespace, options: OptimizeOptions) -> int:
    caps = detect_capabilities()
    runner = SubprocessRunner()
    results = [
        optimize_file(expand_path(path), options, runner, caps)
        for path in args.files
    ]
    code = exit_code_for(results)
    if args.json:
        payload = {
            "version": 1,
            "results": [result.to_json() for result in results],
            "summary": {
                "total": len(results),
                "optimized": sum(r.status == "optimized" for r in results),
                "skipped_larger": sum(r.status == "skipped_larger" for r in results),
                "failed": sum(
                    r.status in ("error", "unsupported") for r in results
                ),
                "missing_dependency": sum(
                    r.status == "missing_dependency" for r in results
                ),
            },
            "exit_code": code,
        }
        print(json.dumps(payload, indent=2))
    else:
        for result in results:
            _print_human(result)
    return code


def _run_watch(args: argparse.Namespace, options: OptimizeOptions) -> int:
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import GLib
    except (ImportError, ValueError) as exc:
        print(
            f"squeezeclip: watch requires PyGObject/Gio: {exc}",
            file=sys.stderr,
        )
        return EXIT_MISSING_DEP

    from .watcher import FolderWatcher

    if args.watch_dir:
        watch_dir = expand_path(args.watch_dir)
        if not os.path.isdir(watch_dir):
            print(
                f"squeezeclip: watch folder does not exist: {watch_dir}",
                file=sys.stderr,
            )
            return EXIT_INVALID_ARGS
    else:
        watch_dir = os.path.join(home(), "SqueezeClip")
        ensure_dir(watch_dir)
    output_dir = expand_path(options.output_dir)
    ensure_dir(output_dir)

    caps = detect_capabilities()
    runner = SubprocessRunner()
    state = {"code": EXIT_OK, "count": 0, "interrupted": False}

    def on_file(path: str) -> None:
        result = optimize_file(path, options, runner, caps)
        code = exit_code_for([result])
        if args.json:
            print(json.dumps(result.to_json()), flush=True)
        else:
            _print_human(result)
        state["code"] = code
        state["count"] += 1
        if args.once:
            loop.quit()

    watcher = FolderWatcher(watch_dir, output_dir, on_file)
    try:
        watcher.start()
    except OSError as exc:
        print(f"squeezeclip: cannot watch {watch_dir}: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    loop = GLib.MainLoop()
    print(
        f"Watching {watcher.watch_dir} (output: {watcher.output_dir}); "
        "press Ctrl-C to stop",
        file=sys.stderr,
    )
    try:
        loop.run()
    except KeyboardInterrupt:
        state["interrupted"] = True
    finally:
        watcher.stop()
    if state["interrupted"]:
        return 130
    return state["code"]


def launch_gui(argv: list[str] | None = None) -> int:
    try:
        from .application import run_application
    except (ImportError, ValueError) as exc:
        print(
            "squeezeclip: the GUI needs Python GObject introspection, GTK4, "
            f"and libadwaita: {exc}",
            file=sys.stderr,
        )
        return EXIT_MISSING_DEP
    return run_application(argv)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in (None, "gui"):
        return launch_gui()
    try:
        options = _options_from_args(args)
    except UsageError as exc:
        print(f"squeezeclip: error: {exc}", file=sys.stderr)
        return EXIT_INVALID_ARGS
    if args.command == "optimize":
        return _run_optimize(args, options)
    if args.command == "watch":
        return _run_watch(args, options)
    parser.error(f"unknown command: {args.command}")
    return EXIT_INVALID_ARGS