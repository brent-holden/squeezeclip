"""Media detection, bounded optimization, and safe output publication.

Publication policy (binding):
  * Default mode publishes only a strictly smaller valid candidate.
  * Explicit image format conversion is the only override of that rule.
  * Final names are reserved atomically with os.link(), which fails with
    EEXIST instead of replacing an existing file, then the temp is unlinked.
  * Temp files live in the destination directory and are named
    .squeezeclip-*; final names are stem.optimized.ext / stem.optimized-2.ext.
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
from dataclasses import dataclass

from . import engines
from .engines import (
    Capabilities,
    EngineError,
    ImageOptions,
    Runner,
    VideoProbe,
    build_identify_argv,
    build_image_argv,
    build_pdf_argv,
    build_pdf_validate_argv,
    build_video_argv,
    compute_video_bitrate_kbps,
    parse_identify,
    probe_video,
)
from .paths import canonical_dir, ensure_dir, expand_path

STATUS_OPTIMIZED = "optimized"
STATUS_SKIPPED_LARGER = "skipped_larger"
STATUS_ERROR = "error"
STATUS_MISSING = "missing_dependency"
STATUS_UNSUPPORTED = "unsupported"

IMAGE_QUALITY_LADDER = (85, 72, 60, 48, 36, 28)
IMAGE_DIMENSION_STEPS = (0.8, 0.64, 0.5)
PNG_DIMENSION_STEPS = (0.8, 0.64, 0.5, 0.4)
VIDEO_AUDIO_BITRATE_KBPS = 128

_GENERATED_RE = re.compile(r"\.optimized(?:-\d+)?\.[^.]+$")


@dataclass
class OptimizeOptions:
    output_dir: str
    max_dimension: int | None = None
    quality: int = 85
    target_bytes: int | None = None
    output_format: str | None = None
    strip_metadata: bool = True
    pdf_preset: str = "ebook"
    timeout: float = 300.0


@dataclass
class OptimizeResult:
    input_path: str
    media_type: str
    status: str
    input_bytes: int
    output_bytes: int | None = None
    output_path: str | None = None
    target_bytes: int | None = None
    target_met: bool | None = None
    error: str | None = None
    engine: str | None = None
    attempts: int = 0
    message: str = ""

    @property
    def published(self) -> bool:
        return self.status == STATUS_OPTIMIZED and self.output_path is not None

    def to_json(self) -> dict:
        return {
            "input": self.input_path,
            "media_type": self.media_type,
            "status": self.status,
            "input_bytes": self.input_bytes,
            "output_bytes": self.output_bytes,
            "output_path": self.output_path,
            "target_bytes": self.target_bytes,
            "target_met": self.target_met,
            "error": self.error,
            "engine": self.engine,
            "attempts": self.attempts,
            "message": self.message,
        }


def is_generated_name(name: str) -> bool:
    """True for every name SqueezeClip can create (final or temp)."""
    if name.startswith(".squeezeclip-"):
        return True
    if ".optimized." in name:
        return True
    return bool(_GENERATED_RE.search(name))


def _is_within(path: str, directory: str) -> bool:
    try:
        return os.path.commonpath([path, directory]) == directory
    except ValueError:
        return False


def should_ignore_path(path: str, watch_dir: str, output_dir: str | None) -> bool:
    """Watcher suppression and file-identity rules.

    Ignores the canonical output directory, all generated final/temp names,
    directories, symlinks, and non-regular files.
    """
    if not path:
        return True
    if os.path.islink(path):
        return True
    name = os.path.basename(path)
    if is_generated_name(name):
        return True
    canonical = os.path.realpath(path)
    if output_dir:
        out = canonical_dir(output_dir)
        if _is_within(canonical, out):
            return True
    try:
        mode = os.stat(path, follow_symlinks=False).st_mode
    except OSError:
        return True
    if not stat.S_ISREG(mode):
        return True
    return False


def detect_media(path: str) -> str:
    """Return 'image', 'video', 'pdf', or 'unknown'.

    Magic bytes win over extensions so a PDF is never sent to ImageMagick even
    when its filename lies. Extension fallback lets corrupt media reach the
    appropriate engine and produce a useful error.
    """
    try:
        with open(path, "rb") as handle:
            head = handle.read(1024)
    except OSError as exc:
        raise EngineError(f"cannot read input: {exc}") from exc

    # The PDF specification permits the header within the first 1024 bytes.
    # Checking the whole prefix keeps PDFs with leading junk away from
    # ImageMagick's delegates.
    if b"%PDF-" in head:
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image"
    if head.startswith(b"\xff\xd8\xff"):
        return "image"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "video"  # WebM/Matroska (EBML)
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"avif", b"avis"):
            return "image"
        return "video"  # MP4/MOV/M4V and friends

    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return "pdf"
    if ext in (".jpg", ".jpeg", ".jpe", ".png", ".webp"):
        return "image"
    if ext in (".mp4", ".webm", ".mov", ".m4v", ".mkv"):
        return "video"
    return "unknown"


def detect_image_format(path: str) -> str | None:
    try:
        with open(path, "rb") as handle:
            head = handle.read(16)
    except OSError:
        return None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[4:8] == b"ftyp" and head[8:12] in (b"avif", b"avis"):
        return "avif"
    ext = os.path.splitext(path)[1].lower()
    return {
        ".jpg": "jpeg",
        ".jpeg": "jpeg",
        ".jpe": "jpeg",
        ".png": "png",
        ".webp": "webp",
    }.get(ext)


def create_temp(output_dir: str, extension: str) -> str:
    fd, path = tempfile.mkstemp(prefix=".squeezeclip-", suffix=extension, dir=output_dir)
    os.close(fd)
    return path


def remove_quietly(path: str | None) -> None:
    if not path:
        return
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _fsync_file(path: str) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_dir(path: str) -> None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def publish_atomic(temp_path: str, output_dir: str, stem: str, extension: str) -> str:
    """Publish temp at a unique final name without replacing anything."""
    _fsync_file(temp_path)
    index = 1
    while index <= 10000:
        if index == 1:
            name = f"{stem}.optimized{extension}"
        else:
            name = f"{stem}.optimized-{index}{extension}"
        final_path = os.path.join(output_dir, name)
        try:
            # Atomic no-replace reservation. Unlike os.replace(), link() fails
            # with EEXIST rather than clobbering a concurrent writer's file.
            os.link(temp_path, final_path)
        except FileExistsError:
            index += 1
            continue
        except OSError as exc:
            raise EngineError(f"could not publish output: {exc}") from exc
        remove_quietly(temp_path)
        _fsync_dir(output_dir)
        return final_path
    raise EngineError("could not allocate a unique output name")


def _source_stem(path: str) -> str:
    name = os.path.basename(path)
    stem, _ext = os.path.splitext(name)
    return stem or "output"


@dataclass(frozen=True)
class _ImageAttempt:
    max_dimension: int | None
    quality: int
    note: str


def _quality_ladder(base_quality: int) -> list[int]:
    values: list[int] = []
    for quality in (base_quality, *IMAGE_QUALITY_LADDER):
        if quality <= base_quality and quality not in values:
            values.append(quality)
        if len(values) >= 6:
            break
    return values


def _image_attempts(
    source_format: str,
    output_format: str,
    width: int,
    height: int,
    options: OptimizeOptions,
) -> list[_ImageAttempt]:
    if options.target_bytes is None:
        return [
            _ImageAttempt(
                max_dimension=options.max_dimension,
                quality=options.quality,
                note=f"quality {options.quality}",
            )
        ]

    attempts: list[_ImageAttempt] = []
    if output_format == "png":
        # PNG is lossless: quality does not control size, so bound the search
        # to a fixed set of dimension reductions.
        base = max(width, height)
        if options.max_dimension:
            base = min(base, options.max_dimension)
        for scale in PNG_DIMENSION_STEPS:
            attempts.append(
                _ImageAttempt(
                    max_dimension=max(16, int(base * scale)),
                    quality=options.quality,
                    note=f"dimensions {int(scale * 100)}%",
                )
            )
        return attempts

    ladder = _quality_ladder(options.quality)
    for quality in ladder:
        attempts.append(
            _ImageAttempt(
                max_dimension=options.max_dimension,
                quality=quality,
                note=f"quality {quality}",
            )
        )
    base = max(width, height)
    if options.max_dimension:
        base = min(base, options.max_dimension)
    step_quality = min(60, options.quality)
    for scale in IMAGE_DIMENSION_STEPS:
        attempts.append(
            _ImageAttempt(
                max_dimension=max(16, int(base * scale)),
                quality=step_quality,
                note=f"dimensions {int(scale * 100)}% at quality {step_quality}",
            )
        )
    return attempts


def _validate_image(magick: str, path: str, runner: Runner) -> bool:
    result = runner.run(build_identify_argv(magick, path), timeout=60)
    if not result.ok:
        return False
    try:
        frames, width, height = parse_identify(result.stdout.decode("utf-8", "replace"))
    except EngineError:
        return False
    return frames >= 1 and width > 0 and height > 0


def _optimize_image(
    path: str,
    options: OptimizeOptions,
    runner: Runner,
    caps: Capabilities,
    input_bytes: int,
    output_dir: str,
    cancel_event=None,
) -> OptimizeResult:
    magick = caps.paths.magick
    assert magick
    source_format = detect_image_format(path) or "png"
    requested = options.output_format
    if requested is not None and requested not in engines.IMAGE_FORMATS:
        return OptimizeResult(
            input_path=path,
            media_type="image",
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error=f"unsupported output format: {requested}",
            engine="imagemagick",
        )
    if requested == "avif" and not caps.avif:
        return OptimizeResult(
            input_path=path,
            media_type="image",
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error="AVIF output is not supported by this ImageMagick build",
            engine="imagemagick",
        )

    output_format = requested or source_format
    if output_format == "avif" and not caps.avif:
        return OptimizeResult(
            input_path=path,
            media_type="image",
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error="AVIF input/output is not supported by this ImageMagick build",
            engine="imagemagick",
        )
    conversion = requested is not None and requested != source_format
    if requested:
        extension = engines.IMAGE_FORMATS[requested]
    else:
        original_ext = os.path.splitext(path)[1].lower()
        extension = original_ext if original_ext in (".jpg", ".jpeg", ".jpe", ".png", ".webp") else engines.IMAGE_FORMATS[output_format]

    identify = runner.run(build_identify_argv(magick, path), timeout=60)
    if not identify.ok:
        return OptimizeResult(
            input_path=path,
            media_type="image",
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error=f"could not read image (corrupt or unsupported): {identify.stderr_text or 'identify failed'}",
            engine="imagemagick",
        )
    try:
        frames, width, height = parse_identify(identify.stdout.decode("utf-8", "replace"))
    except EngineError as exc:
        return OptimizeResult(
            input_path=path,
            media_type="image",
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error=str(exc),
            engine="imagemagick",
        )
    if frames > 1:
        return OptimizeResult(
            input_path=path,
            media_type="image",
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error="animated/multi-frame images are not supported",
            engine="imagemagick",
        )

    attempts_plan = _image_attempts(source_format, output_format, width, height, options)
    best_size: int | None = None
    best_path: str | None = None
    best_note = ""
    last_error = ""
    attempts_made = 0
    target_met: bool | None = None

    try:
        for attempt in attempts_plan:
            if cancel_event is not None and cancel_event.is_set():
                remove_quietly(best_path)
                return OptimizeResult(
                    input_path=path,
                    media_type="image",
                    status=STATUS_ERROR,
                    input_bytes=input_bytes,
                    target_bytes=options.target_bytes,
                    error="cancelled",
                    engine="imagemagick",
                    attempts=attempts_made,
                )
            temp_path = create_temp(output_dir, extension)
            image_options = ImageOptions(
                max_dimension=attempt.max_dimension,
                quality=attempt.quality,
                strip_metadata=options.strip_metadata,
                output_format=output_format,
            )
            argv = build_image_argv(magick, path, temp_path, image_options)
            result = runner.run(argv, timeout=options.timeout, cancel_event=cancel_event)
            attempts_made += 1
            if not result.ok:
                last_error = result.stderr_text or (
                    "ImageMagick timed out" if result.timed_out else "ImageMagick failed"
                )
                remove_quietly(temp_path)
                if result.timed_out or result.cancelled:
                    break
                continue
            if not _validate_image(magick, temp_path, runner):
                last_error = "ImageMagick produced an invalid image"
                remove_quietly(temp_path)
                continue
            size = os.path.getsize(temp_path)
            if best_size is None or size < best_size:
                remove_quietly(best_path)
                best_size, best_path, best_note = size, temp_path, attempt.note
            else:
                remove_quietly(temp_path)
            if options.target_bytes is not None and size <= options.target_bytes:
                target_met = True
                break
    finally:
        # best_path is published below; all other temps are removed above.
        pass

    if best_path is None or best_size is None:
        return OptimizeResult(
            input_path=path,
            media_type="image",
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error=last_error or "image optimization failed",
            engine="imagemagick",
            attempts=attempts_made,
        )

    if options.target_bytes is not None and target_met is None:
        target_met = best_size <= options.target_bytes

    if best_size >= input_bytes and not conversion:
        remove_quietly(best_path)
        return OptimizeResult(
            input_path=path,
            media_type="image",
            status=STATUS_SKIPPED_LARGER,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            target_met=False if options.target_bytes is not None else None,
            engine="imagemagick",
            attempts=attempts_made,
            message=(
                f"smallest candidate was {best_size} bytes, not smaller than "
                f"the {input_bytes}-byte input"
            ),
        )

    final_path = publish_atomic(
        best_path, output_dir, _source_stem(path), extension
    )
    message = f"published {best_note}"
    if options.target_bytes is not None and not target_met:
        message = (
            f"best effort: smallest candidate {best_size} bytes exceeds "
            f"target {options.target_bytes} bytes after {attempts_made} attempt(s)"
        )
    elif options.target_bytes is not None:
        message = f"target met with {best_note}"
    return OptimizeResult(
        input_path=path,
        media_type="image",
        status=STATUS_OPTIMIZED,
        input_bytes=input_bytes,
        output_bytes=best_size,
        output_path=final_path,
        target_bytes=options.target_bytes,
        target_met=target_met,
        engine="imagemagick",
        attempts=attempts_made,
        message=message,
    )


def _validate_video(ffprobe: str, path: str, runner: Runner) -> VideoProbe | None:
    try:
        probe = probe_video(ffprobe, path, runner, timeout=60)
    except EngineError:
        return None
    if probe.duration <= 0:
        return None
    return probe


def _optimize_video(
    path: str,
    options: OptimizeOptions,
    runner: Runner,
    caps: Capabilities,
    input_bytes: int,
    output_dir: str,
    cancel_event=None,
) -> OptimizeResult:
    ffmpeg = caps.paths.ffmpeg
    ffprobe = caps.paths.ffprobe
    encoder = caps.h264_encoder
    assert ffmpeg and ffprobe and encoder
    try:
        probe = probe_video(ffprobe, path, runner)
    except EngineError as exc:
        return OptimizeResult(
            input_path=path,
            media_type="video",
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error=f"could not probe video: {exc}",
            engine="ffmpeg",
        )
    if probe.has_audio and not caps.aac:
        return OptimizeResult(
            input_path=path,
            media_type="video",
            status=STATUS_MISSING,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error=(
                "missing dependency for video: the ffmpeg AAC audio encoder "
                "is required for videos with audio"
            ),
            engine="ffmpeg",
        )

    bitrate: int | None = None
    feasible = True
    if options.target_bytes is not None:
        if probe.duration <= 0:
            return OptimizeResult(
                input_path=path,
                media_type="video",
                status=STATUS_ERROR,
                input_bytes=input_bytes,
                target_bytes=options.target_bytes,
                error="target-size video optimization requires a known duration",
                engine="ffmpeg",
            )
        bitrate, feasible = compute_video_bitrate_kbps(
            options.target_bytes,
            probe.duration,
            has_audio=probe.has_audio,
            audio_bitrate_kbps=VIDEO_AUDIO_BITRATE_KBPS,
        )

    best_size: int | None = None
    best_path: str | None = None
    attempts_made = 0
    last_error = ""
    target_met: bool | None = None
    max_attempts = 2 if options.target_bytes is not None and feasible else 1

    for attempt_index in range(max_attempts):
        if cancel_event is not None and cancel_event.is_set():
            remove_quietly(best_path)
            return OptimizeResult(
                input_path=path,
                media_type="video",
                status=STATUS_ERROR,
                input_bytes=input_bytes,
                target_bytes=options.target_bytes,
                error="cancelled",
                engine="ffmpeg",
                attempts=attempts_made,
            )
        temp_path = create_temp(output_dir, ".mp4")
        argv = build_video_argv(
            ffmpeg,
            path,
            temp_path,
            probe=probe,
            max_dimension=options.max_dimension,
            encoder=encoder,
            audio_bitrate_kbps=VIDEO_AUDIO_BITRATE_KBPS,
            video_bitrate_kbps=bitrate,
        )
        result = runner.run(argv, timeout=options.timeout, cancel_event=cancel_event)
        attempts_made += 1
        if not result.ok:
            last_error = result.stderr_text or (
                "ffmpeg timed out" if result.timed_out else "ffmpeg failed"
            )
            remove_quietly(temp_path)
            break
        if _validate_video(ffprobe, temp_path, runner) is None:
            last_error = "ffmpeg produced an invalid or empty video"
            remove_quietly(temp_path)
            break
        size = os.path.getsize(temp_path)
        if best_size is None or size < best_size:
            remove_quietly(best_path)
            best_size, best_path = size, temp_path
        else:
            remove_quietly(temp_path)
        if options.target_bytes is None:
            break
        if size <= options.target_bytes:
            target_met = True
            break
        if attempt_index == 0 and max_attempts > 1:
            # One bounded retry: scale the bitrate by the observed miss and
            # keep a small safety margin. Never use -fs to truncate output.
            scaled = int(bitrate * (options.target_bytes / size) * 0.95)
            bitrate = max(50, min(scaled, int(bitrate * 0.9)))

    if best_path is None or best_size is None:
        return OptimizeResult(
            input_path=path,
            media_type="video",
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error=last_error or "video optimization failed",
            engine="ffmpeg",
            attempts=attempts_made,
        )

    if options.target_bytes is not None and target_met is None:
        target_met = best_size <= options.target_bytes

    if best_size >= input_bytes:
        remove_quietly(best_path)
        return OptimizeResult(
            input_path=path,
            media_type="video",
            status=STATUS_SKIPPED_LARGER,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            target_met=False if options.target_bytes is not None else None,
            engine="ffmpeg",
            attempts=attempts_made,
            message=(
                f"smallest candidate was {best_size} bytes, not smaller than "
                f"the {input_bytes}-byte input"
            ),
        )

    final_path = publish_atomic(best_path, output_dir, _source_stem(path), ".mp4")
    if options.target_bytes is not None and not target_met:
        message = (
            f"best effort: smallest candidate {best_size} bytes exceeds "
            f"target {options.target_bytes} bytes after {attempts_made} attempt(s)"
        )
    elif options.target_bytes is not None:
        message = "target met"
    else:
        message = f"H.264 ({encoder}) one-pass encode"
    return OptimizeResult(
        input_path=path,
        media_type="video",
        status=STATUS_OPTIMIZED,
        input_bytes=input_bytes,
        output_bytes=best_size,
        output_path=final_path,
        target_bytes=options.target_bytes,
        target_met=target_met,
        engine="ffmpeg",
        attempts=attempts_made,
        message=message,
    )


def _gs_error_line(text: str) -> str:
    """Ghostscript often exits 0 after printing a fatal diagnostic."""
    for line in text.splitlines():
        stripped = line.strip()
        lowered = stripped.lower()
        if "****" in stripped or "error" in lowered or "password" in lowered:
            return stripped
    return ""


def _result_diagnostics(result) -> str:
    """Ghostscript writes fatal diagnostics to stdout, not always stderr."""
    stdout = result.stdout.decode("utf-8", "replace").strip()
    stderr = result.stderr_text
    return "\n".join(part for part in (stdout, stderr) if part).strip()


def _validate_pdf(gs: str, path: str, runner: Runner) -> bool:
    try:
        with open(path, "rb") as handle:
            if handle.read(5) != b"%PDF-":
                return False
    except OSError:
        return False
    result = runner.run(build_pdf_validate_argv(gs, path), timeout=60)
    if not result.ok:
        return False
    return not _gs_error_line(_result_diagnostics(result))


def _optimize_pdf(
    path: str,
    options: OptimizeOptions,
    runner: Runner,
    caps: Capabilities,
    input_bytes: int,
    output_dir: str,
    cancel_event=None,
) -> OptimizeResult:
    gs = caps.paths.gs
    assert gs
    if options.target_bytes is not None:
        presets = list(engines.PDF_PRESETS)
    else:
        presets = [options.pdf_preset]

    best_size: int | None = None
    best_path: str | None = None
    best_preset = ""
    attempts_made = 0
    errors: list[str] = []

    for preset in presets:
        if cancel_event is not None and cancel_event.is_set():
            remove_quietly(best_path)
            return OptimizeResult(
                input_path=path,
                media_type="pdf",
                status=STATUS_ERROR,
                input_bytes=input_bytes,
                target_bytes=options.target_bytes,
                error="cancelled",
                engine="ghostscript",
                attempts=attempts_made,
            )
        temp_path = create_temp(output_dir, ".pdf")
        argv = build_pdf_argv(gs, path, temp_path, preset)
        result = runner.run(argv, timeout=options.timeout, cancel_event=cancel_event)
        attempts_made += 1
        diagnostics = _result_diagnostics(result)
        gs_error = _gs_error_line(diagnostics)
        if not result.ok or gs_error:
            detail = diagnostics or (
                "timed out" if result.timed_out else "failed"
            )
            errors.append(f"{preset}: {detail}")
            remove_quietly(temp_path)
            if result.timed_out or result.cancelled:
                break
            continue
        if not _validate_pdf(gs, temp_path, runner):
            errors.append(f"{preset}: Ghostscript produced an invalid PDF")
            remove_quietly(temp_path)
            continue
        size = os.path.getsize(temp_path)
        if best_size is None or size < best_size:
            remove_quietly(best_path)
            best_size, best_path, best_preset = size, temp_path, preset
        else:
            remove_quietly(temp_path)

    if best_path is None or best_size is None:
        return OptimizeResult(
            input_path=path,
            media_type="pdf",
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error="; ".join(errors) or "PDF optimization failed",
            engine="ghostscript",
            attempts=attempts_made,
        )

    target_met: bool | None = None
    if options.target_bytes is not None:
        target_met = best_size <= options.target_bytes

    if best_size >= input_bytes:
        remove_quietly(best_path)
        return OptimizeResult(
            input_path=path,
            media_type="pdf",
            status=STATUS_SKIPPED_LARGER,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            target_met=False if options.target_bytes is not None else None,
            engine="ghostscript",
            attempts=attempts_made,
            message=(
                f"smallest candidate ({best_preset}) was {best_size} bytes, "
                f"not smaller than the {input_bytes}-byte input"
            ),
        )

    final_path = publish_atomic(best_path, output_dir, _source_stem(path), ".pdf")
    if options.target_bytes is not None and not target_met:
        message = (
            f"best effort: smallest preset {best_preset} produced {best_size} bytes, "
            f"exceeding target {options.target_bytes} bytes"
        )
    elif options.target_bytes is not None:
        message = f"target met with {best_preset} preset"
    else:
        message = f"{best_preset} preset"
    return OptimizeResult(
        input_path=path,
        media_type="pdf",
        status=STATUS_OPTIMIZED,
        input_bytes=input_bytes,
        output_bytes=best_size,
        output_path=final_path,
        target_bytes=options.target_bytes,
        target_met=target_met,
        engine="ghostscript",
        attempts=attempts_made,
        message=message,
    )


def optimize_file(
    path: str,
    options: OptimizeOptions,
    runner: Runner,
    caps: Capabilities,
    cancel_event=None,
) -> OptimizeResult:
    """Optimize one file. Never modifies the source."""
    path = os.path.abspath(path)
    try:
        input_bytes = os.path.getsize(path)
    except OSError as exc:
        return OptimizeResult(
            input_path=path,
            media_type="unknown",
            status=STATUS_ERROR,
            input_bytes=0,
            target_bytes=options.target_bytes,
            error=f"cannot stat input: {exc}",
        )

    try:
        media_type = detect_media(path)
    except EngineError as exc:
        return OptimizeResult(
            input_path=path,
            media_type="unknown",
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error=str(exc),
        )

    if media_type == "unknown":
        return OptimizeResult(
            input_path=path,
            media_type="unknown",
            status=STATUS_UNSUPPORTED,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error="unsupported or unrecognized media type",
        )

    missing = caps.missing_for(media_type)
    if missing:
        return OptimizeResult(
            input_path=path,
            media_type=media_type,
            status=STATUS_MISSING,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error=(
                f"missing dependency for {media_type}: {', '.join(missing)}. "
                "Install the required Fedora package and try again."
            ),
        )

    try:
        output_dir = canonical_dir(expand_path(options.output_dir))
        ensure_dir(output_dir)
    except OSError as exc:
        return OptimizeResult(
            input_path=path,
            media_type=media_type,
            status=STATUS_ERROR,
            input_bytes=input_bytes,
            target_bytes=options.target_bytes,
            error=f"cannot create output directory: {exc}",
        )

    if media_type == "image":
        return _optimize_image(
            path, options, runner, caps, input_bytes, output_dir, cancel_event
        )
    if media_type == "video":
        return _optimize_video(
            path, options, runner, caps, input_bytes, output_dir, cancel_event
        )
    return _optimize_pdf(
        path, options, runner, caps, input_bytes, output_dir, cancel_event
    )


def exit_code_for(results: list[OptimizeResult]) -> int:
    """Map per-file results to the stable CLI exit-code contract."""
    from . import (
        EXIT_FAILURE,
        EXIT_MISSING_DEP,
        EXIT_OK,
        EXIT_PARTIAL,
        EXIT_SKIPPED_LARGER,
        EXIT_TARGET_NOT_MET,
    )

    if not results:
        return EXIT_OK
    statuses = [r.status for r in results]
    if any(status == STATUS_MISSING for status in statuses):
        return EXIT_MISSING_DEP
    failed = [status in (STATUS_ERROR, STATUS_UNSUPPORTED) for status in statuses]
    if all(failed):
        return EXIT_FAILURE
    if any(failed):
        return EXIT_PARTIAL
    if any(status == STATUS_SKIPPED_LARGER for status in statuses):
        return EXIT_SKIPPED_LARGER
    if any(r.target_met is False for r in results):
        return EXIT_TARGET_NOT_MET
    return EXIT_OK