"""Engine detection, command construction, and process execution.

All subprocesses use absolute executable paths and argv arrays (never a shell).
Long-running engines run in their own process group so timeouts/cancellation can
kill the whole group and leave no orphaned children.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Protocol, Sequence

from . import hostexec

IMAGE_FORMATS = {
    "jpeg": ".jpg",
    "png": ".png",
    "webp": ".webp",
    "avif": ".avif",
}

IMAGE_LIMITS = (
    "-limit", "memory", "256MiB",
    "-limit", "map", "512MiB",
    "-limit", "disk", "1GiB",
    "-limit", "area", "128MP",
    "-limit", "time", "120",
)

PDF_PRESETS = ("screen", "ebook", "printer")


class EngineError(RuntimeError):
    """An engine is missing, failed, or produced an invalid result."""


@dataclass(frozen=True)
class RunResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: bytes = b""
    stderr: bytes = b""
    timed_out: bool = False
    cancelled: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.cancelled

    @property
    def stderr_text(self) -> str:
        return self.stderr.decode("utf-8", "replace").strip()


class Runner(Protocol):
    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float = 120.0,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> RunResult:
        ...


def _kill_process_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except (ProcessLookupError, OSError):
            pass


class SubprocessRunner:
    """Real runner. Never uses shell=True; kills the process group on timeout."""

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float = 120.0,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> RunResult:
        if not argv:
            raise EngineError("empty command")
        argv = list(argv)
        if hostexec.enabled():
            try:
                argv = hostexec.wrap_argv(argv)
            except hostexec.HostExecError as exc:
                raise EngineError(str(exc)) from exc
        exe = argv[0]
        if not os.path.isabs(exe):
            resolved = shutil.which(exe)
            if resolved is None:
                raise EngineError(f"executable not found: {exe}")
            exe = resolved
            argv[0] = exe
        if not os.path.isabs(exe):
            raise EngineError(f"refusing non-absolute executable: {exe}")

        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
            shell=False,
            start_new_session=True,
        )
        deadline = time.monotonic() + max(0.1, float(timeout))
        timed_out = False
        cancelled = False
        while True:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                _kill_process_group(proc)
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                _kill_process_group(proc)
                break
            try:
                out, err = proc.communicate(timeout=min(0.2, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        else:  # pragma: no cover - defensive
            out, err = b"", b""
        if timed_out or cancelled:
            try:
                out, err = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:  # pragma: no cover - defensive
                out, err = b"", b""
        return RunResult(
            argv=tuple(argv),
            returncode=proc.returncode if proc.returncode is not None else -1,
            stdout=out or b"",
            stderr=err or b"",
            timed_out=timed_out,
            cancelled=cancelled,
        )


@dataclass(frozen=True)
class EnginePaths:
    magick: str | None = None
    ffmpeg: str | None = None
    ffprobe: str | None = None
    gs: str | None = None
    wl_paste: str | None = None

    @classmethod
    def detect(cls, which=shutil.which) -> "EnginePaths":
        if hostexec.enabled():
            host = hostexec.detect_host_engines(which=which)
            return cls(
                magick=host["magick"],
                ffmpeg=host["ffmpeg"],
                ffprobe=host["ffprobe"],
                gs=host["gs"],
                wl_paste=which("wl-paste"),
            )
        return cls(
            magick=which("magick"),
            ffmpeg=which("ffmpeg"),
            ffprobe=which("ffprobe"),
            gs=which("gs"),
            wl_paste=which("wl-paste"),
        )


@dataclass(frozen=True)
class Capabilities:
    paths: EnginePaths
    magick: bool = False
    avif: bool = False
    ffmpeg: bool = False
    ffprobe: bool = False
    libx264: bool = False
    libopenh264: bool = False
    aac: bool = False
    ghostscript: bool = False

    @property
    def h264_encoder(self) -> str | None:
        if self.libx264:
            return "libx264"
        if self.libopenh264:
            return "libopenh264"
        return None

    def missing_for(self, media_type: str) -> list[str]:
        missing: list[str] = []
        if media_type == "image" and not self.magick:
            missing.append("ImageMagick (magick)")
        elif media_type == "video":
            if not self.ffmpeg:
                missing.append("ffmpeg")
            if not self.ffprobe:
                missing.append("ffprobe")
            if self.ffmpeg and self.h264_encoder is None:
                missing.append("an H.264 encoder (libx264 or libopenh264)")
        elif media_type == "pdf" and not self.ghostscript:
            missing.append("Ghostscript (gs)")
        return missing


_CAP_CACHE: dict[EnginePaths, Capabilities] = {}


def parse_magick_formats(text: str) -> bool:
    """Return True when ImageMagick can write AVIF."""
    return bool(re.search(r"^\s*AVIF\*?\s+\S+\s+rw[+-]*\s", text, re.MULTILINE))


def parse_ffmpeg_encoders(text: str) -> dict[str, bool]:
    def has(name: str) -> bool:
        return bool(re.search(rf"^\s*[VASD.X]{{6}}\s+{re.escape(name)}\s", text, re.MULTILINE))

    return {
        "libx264": has("libx264"),
        "libopenh264": has("libopenh264"),
        "aac": has("aac"),
    }


def detect_capabilities(
    runner: Runner | None = None,
    paths: EnginePaths | None = None,
    *,
    use_cache: bool = True,
) -> Capabilities:
    paths = paths or EnginePaths.detect()
    if use_cache and paths in _CAP_CACHE:
        return _CAP_CACHE[paths]
    runner = runner or SubprocessRunner()

    magick = bool(paths.magick)
    avif = False
    if magick:
        result = runner.run([paths.magick, "-list", "format"], timeout=30)
        if result.ok:
            avif = parse_magick_formats(result.stdout.decode("utf-8", "replace"))
        else:
            magick = False

    ffmpeg = bool(paths.ffmpeg)
    encoders = {"libx264": False, "libopenh264": False, "aac": False}
    if ffmpeg:
        result = runner.run(
            [paths.ffmpeg, "-hide_banner", "-encoders"], timeout=30
        )
        if result.ok:
            encoders = parse_ffmpeg_encoders(result.stdout.decode("utf-8", "replace"))
        else:
            ffmpeg = False

    caps = Capabilities(
        paths=paths,
        magick=magick,
        avif=avif,
        ffmpeg=ffmpeg,
        ffprobe=bool(paths.ffprobe),
        libx264=encoders["libx264"],
        libopenh264=encoders["libopenh264"],
        aac=encoders["aac"],
        ghostscript=bool(paths.gs),
    )
    if use_cache:
        _CAP_CACHE[paths] = caps
    return caps


@dataclass(frozen=True)
class ImageOptions:
    max_dimension: int | None = None
    quality: int = 85
    strip_metadata: bool = True
    output_format: str = "jpeg"  # canonical format of the destination


def _abs(path: str) -> str:
    return os.path.abspath(path)


def build_identify_argv(magick: str, source: str) -> list[str]:
    return [
        magick,
        "identify",
        "-limit", "memory", "256MiB",
        "-limit", "map", "512MiB",
        "-limit", "disk", "1GiB",
        "-limit", "time", "60",
        "-format", "%n|%w|%h\n",
        _abs(source),
    ]


def parse_identify(text: str) -> tuple[int, int, int]:
    """Parse '%n|%w|%h' output into (frame_count, width, height)."""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise EngineError("ImageMagick identify returned no information")
    parts = lines[0].split("|")
    if len(parts) != 3:
        raise EngineError(f"unexpected identify output: {lines[0]!r}")
    try:
        return int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        raise EngineError(f"unexpected identify output: {lines[0]!r}") from None


def build_image_argv(
    magick: str,
    source: str,
    destination: str,
    options: ImageOptions,
) -> list[str]:
    """Build a hardened ImageMagick command.

    The source is an absolute path, so a filename beginning with '-' is never
    parsed as an option. PDFs are never routed here (see pipeline.detect_media).
    """
    fmt = options.output_format
    args = [magick, *IMAGE_LIMITS, f"{_abs(source)}[0]", "-auto-orient"]
    if options.max_dimension:
        args += ["-resize", f"{int(options.max_dimension)}x{int(options.max_dimension)}>"]
    if options.strip_metadata:
        # Remove common metadata but deliberately keep the ICC profile so
        # colors are not silently changed. -strip would remove ICC too.
        args += [
            "+profile", "exif",
            "+profile", "iptc",
            "+profile", "xmp",
            "+profile", "8bim",
            "+comment",
        ]
    if fmt == "jpeg":
        # JPEG has no alpha; composite on white instead of ImageMagick's
        # default black background.
        args += ["-background", "white", "-alpha", "remove", "-alpha", "off"]
    if fmt == "png":
        args += ["-define", "png:compression-level=9"]
    elif fmt in ("jpeg", "webp", "avif"):
        args += ["-quality", str(int(options.quality))]
    args.append(_abs(destination))
    return args


@dataclass(frozen=True)
class VideoProbe:
    duration: float
    width: int
    height: int
    rotation: int = 0
    has_audio: bool = False
    video_codec: str = ""
    audio_codec: str | None = None

    @property
    def display_width(self) -> int:
        return self.height if self.rotation in (90, 270) else self.width

    @property
    def display_height(self) -> int:
        return self.width if self.rotation in (90, 270) else self.height


def build_video_probe_argv(ffprobe: str, source: str) -> list[str]:
    return [
        ffprobe,
        "-v", "error",
        "-show_entries",
        "stream=codec_type,codec_name,width,height,duration,side_data_list,disposition:stream_tags=rotate:format=duration",
        "-of", "json",
        _abs(source),
    ]


def _rotation_from_stream(stream: dict) -> int:
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                return int(round(float(side["rotation"]))) % 360
            except (TypeError, ValueError):
                pass
    tags = stream.get("tags") or {}
    if "rotate" in tags:
        try:
            return int(round(float(tags["rotate"]))) % 360
        except (TypeError, ValueError):
            pass
    return 0


def parse_video_probe(data: dict) -> VideoProbe:
    streams = data.get("streams") or []
    video = None
    for stream in streams:
        if stream.get("codec_type") != "video":
            continue
        disposition = stream.get("disposition") or {}
        if disposition.get("attached_pic"):
            continue
        video = stream
        break
    if video is None:
        raise EngineError("no video stream found (audio-only and image files are not videos)")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format") or {}
    duration_text = fmt.get("duration") or video.get("duration")
    try:
        duration = float(duration_text) if duration_text is not None else 0.0
    except (TypeError, ValueError):
        duration = 0.0
    try:
        width = int(video.get("width") or 0)
        height = int(video.get("height") or 0)
    except (TypeError, ValueError):
        width = height = 0
    if width <= 0 or height <= 0:
        raise EngineError("video stream has invalid dimensions")
    return VideoProbe(
        duration=duration,
        width=width,
        height=height,
        rotation=_rotation_from_stream(video),
        has_audio=audio is not None,
        video_codec=str(video.get("codec_name") or ""),
        audio_codec=str(audio.get("codec_name")) if audio else None,
    )


def probe_video(ffprobe: str, source: str, runner: Runner, timeout: float = 60) -> VideoProbe:
    result = runner.run(build_video_probe_argv(ffprobe, source), timeout=timeout)
    if not result.ok:
        raise EngineError(result.stderr_text or "ffprobe failed")
    try:
        data = json.loads(result.stdout.decode("utf-8", "replace"))
    except json.JSONDecodeError as exc:
        raise EngineError(f"ffprobe returned invalid JSON: {exc}") from exc
    return parse_video_probe(data)


def _even(value: float) -> int:
    number = int(value)
    number -= number % 2
    return max(2, number)


def video_output_dimensions(probe: VideoProbe, max_dimension: int | None) -> tuple[int, int]:
    """Compute even H.264 dimensions; never upscale; rotation-aware."""
    width, height = probe.display_width, probe.display_height
    if max_dimension and max(width, height) > max_dimension:
        scale = max_dimension / max(width, height)
        width = max(2, int(width * scale))
        height = max(2, int(height * scale))
    return _even(width), _even(height)


def compute_video_bitrate_kbps(
    target_bytes: int,
    duration: float,
    *,
    has_audio: bool,
    audio_bitrate_kbps: int = 128,
    overhead_ratio: float = 0.05,
    min_kbps: int = 50,
) -> tuple[int, bool]:
    """Return (video bitrate kbps, feasible).

    Budget = target bytes * 8, minus a 5% container/muxing margin and AAC audio.
    The result is clamped to a sane minimum; feasibility=False means the target
    is physically implausible and the caller must report target_met=false.
    """
    if duration <= 0:
        raise EngineError("cannot compute a target bitrate without a duration")
    total_bits = target_bytes * 8 * (1.0 - overhead_ratio)
    audio_bits = audio_bitrate_kbps * 1000 * duration if has_audio else 0
    video_bits = total_bits - audio_bits
    kbps = int(video_bits / duration / 1000)
    return max(min_kbps, kbps), kbps >= min_kbps


def build_video_argv(
    ffmpeg: str,
    source: str,
    destination: str,
    *,
    probe: VideoProbe,
    max_dimension: int | None = None,
    crf: int = 23,
    encoder: str = "libx264",
    audio_bitrate_kbps: int = 128,
    video_bitrate_kbps: int | None = None,
) -> list[str]:
    width, height = video_output_dimensions(probe, max_dimension)
    args = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel", "error",
        "-y",  # destination is our private .squeezeclip-* temp file
        "-i", _abs(source),
        "-map", "0:v:0",
    ]
    if probe.has_audio:
        args += [
            "-map", "0:a:0?",
            "-c:a", "aac",
            "-b:a", f"{int(audio_bitrate_kbps)}k",
        ]
    else:
        args += ["-an"]
    args += [
        "-c:v", encoder,
        "-pix_fmt", "yuv420p",
        "-vf", f"scale={width}:{height},setsar=1",
    ]
    if encoder == "libx264":
        args += ["-preset", "medium"]
        if video_bitrate_kbps:
            args += [
                "-b:v", f"{int(video_bitrate_kbps)}k",
                "-maxrate", f"{int(video_bitrate_kbps)}k",
                "-bufsize", f"{max(int(video_bitrate_kbps) * 2, int(video_bitrate_kbps) + 50)}k",
            ]
        else:
            args += ["-crf", str(int(crf))]
    else:
        # libopenh264 does not support CRF or x264 presets.
        args += ["-b:v", f"{int(video_bitrate_kbps or 2500)}k"]
    args += [
        "-map_metadata", "-1",
        "-movflags", "+faststart",
        _abs(destination),
    ]
    return args


def build_pdf_argv(gs: str, source: str, destination: str, preset: str) -> list[str]:
    if preset not in PDF_PRESETS:
        raise EngineError(f"unknown PDF preset: {preset}")
    return [
        gs,
        "-q",
        "-dNOPAUSE",
        "-dBATCH",
        "-dSAFER",
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.7",
        f"-dPDFSETTINGS=/{preset}",
        "-dDetectDuplicateImages=true",
        f"-sOutputFile={_abs(destination)}",
        _abs(source),
    ]


def build_pdf_validate_argv(gs: str, pdf_path: str) -> list[str]:
    return [
        gs,
        "-q",
        "-dNOPAUSE",
        "-dBATCH",
        "-dSAFER",
        "-sDEVICE=nullpage",
        _abs(pdf_path),
    ]