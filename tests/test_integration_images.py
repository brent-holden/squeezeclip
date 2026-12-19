from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from squeezeclip.engines import SubprocessRunner, detect_capabilities
from squeezeclip.pipeline import OptimizeOptions, optimize_file

MAGICK = shutil.which("magick")

pytestmark = pytest.mark.skipif(not MAGICK, reason="ImageMagick not installed")


def run_magick(*args, timeout=90):
    subprocess.run(
        [MAGICK, *map(str, args)],
        check=True,
        capture_output=True,
        timeout=timeout,
    )


def identify(path: Path, fmt: str = "%m|%w|%h|%[channels]") -> str:
    result = subprocess.run(
        [MAGICK, "identify", "-format", fmt, str(path)],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return result.stdout.decode().strip()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def optimize(source: Path, out: Path, **kwargs):
    caps = detect_capabilities(use_cache=False)
    options = OptimizeOptions(output_dir=str(out), **kwargs)
    return optimize_file(str(source), options, SubprocessRunner(), caps)


def test_real_generated_image_optimization_preserves_source(tmp_path):
    source = tmp_path / "photo.jpg"
    run_magick("-size", "800x600", "plasma:fractal", "-quality", "95", source)
    before_stat = source.stat()
    before_hash = sha256(source)
    out = tmp_path / "out"

    result = optimize(source, out, max_dimension=400, quality=80)

    assert result.status == "optimized", result.error
    assert result.output_path is not None
    assert result.output_bytes < result.input_bytes
    assert identify(Path(result.output_path)).startswith("JPEG|")
    width, height = map(int, identify(Path(result.output_path), "%w|%h").split("|"))
    assert max(width, height) <= 400
    assert sha256(source) == before_hash
    assert source.stat().st_size == before_stat.st_size
    assert source.stat().st_mtime_ns == before_stat.st_mtime_ns
    assert not list(out.glob(".squeezeclip-*"))


def test_alpha_png_to_jpeg_is_flattened(tmp_path):
    source = tmp_path / "alpha.png"
    run_magick(
        "-size",
        "120x80",
        "xc:none",
        "-fill",
        "rgba(255,0,0,0.5)",
        "-draw",
        "circle 60,40 60,5",
        source,
    )
    result = optimize(source, tmp_path / "out", output_format="jpeg")
    assert result.status == "optimized", result.error
    fmt, _width, _height, channels = identify(Path(result.output_path)).split("|")
    assert fmt == "JPEG"
    assert "a" not in channels.lower()


def test_orientation_is_applied_before_max_dimension(tmp_path):
    source = tmp_path / "rotated.png"
    run_magick(
        "-size",
        "400x200",
        "plasma:fractal",
        "-orient",
        "RightTop",
        source,
    )
    result = optimize(source, tmp_path / "out", max_dimension=100)
    assert result.status == "optimized", result.error
    width, height = map(int, identify(Path(result.output_path), "%w|%h").split("|"))
    assert (width, height) == (50, 100)


def test_animated_webp_is_rejected(tmp_path):
    source = tmp_path / "animated.webp"
    run_magick("-size", "32x32", "xc:red", "xc:blue", "-loop", "0", source)
    frames = int(identify(source, "%n").splitlines()[0])
    assert frames > 1
    out = tmp_path / "out"
    result = optimize(source, out)
    assert result.status == "error"
    assert "animated" in result.error
    assert list(out.iterdir()) == []


def test_filename_with_spaces_and_leading_dash_is_safe(tmp_path):
    source = tmp_path / "-odd name;$(touch PWNED).jpg"
    run_magick("-size", "300x200", "plasma:fractal", "-quality", "95", source)
    marker = Path.cwd() / "PWNED"
    if marker.exists():
        marker.unlink()
    result = optimize(source, tmp_path / "out", max_dimension=100)
    assert result.status == "optimized", result.error
    assert Path(result.output_path).is_file()
    assert not marker.exists()


def test_target_size_miss_reports_best_effort(tmp_path):
    source = tmp_path / "big.jpg"
    run_magick("-size", "1024x1024", "plasma:fractal", "-quality", "95", source)
    result = optimize(source, tmp_path / "out", target_bytes=1024)
    assert result.status == "optimized", result.error
    assert result.target_met is False
    assert result.attempts == 9
    assert "best effort" in result.message
    assert result.output_bytes > 1024