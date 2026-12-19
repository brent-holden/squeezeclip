from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from squeezeclip.engines import SubprocessRunner, detect_capabilities
from squeezeclip.pipeline import OptimizeOptions, optimize_file

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
GS = shutil.which("gs")

video_required = pytest.mark.skipif(
    not (FFMPEG and FFPROBE), reason="ffmpeg/ffprobe not installed"
)
gs_required = pytest.mark.skipif(not GS, reason="Ghostscript not installed")


def run(argv, timeout=180):
    return subprocess.run(
        [str(arg) for arg in argv],
        check=True,
        capture_output=True,
        timeout=timeout,
    )


def optimize(source: Path, out: Path, **kwargs):
    caps = detect_capabilities(use_cache=False)
    return optimize_file(
        str(source),
        OptimizeOptions(output_dir=str(out), **kwargs),
        SubprocessRunner(),
        caps,
    )


def probe(path: Path) -> dict:
    result = subprocess.run(
        [
            FFPROBE,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_name,codec_type,width,height,pix_fmt",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return json.loads(result.stdout)


def make_video(path: Path, *, audio: bool = False, duration: int = 2) -> Path:
    argv = [
        FFMPEG,
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=321x241:rate=24:duration={duration}",
    ]
    if audio:
        argv += ["-f", "lavfi", "-i", f"sine=frequency=1000:duration={duration}"]
    argv += ["-c:v", "libx264", "-crf", "8", "-pix_fmt", "yuv420p"]
    if audio:
        argv += ["-c:a", "aac", "-shortest"]
    else:
        argv += ["-an"]
    argv.append(path)
    run(argv)
    return path


def make_pdf(path: Path) -> Path:
    ps = path.with_suffix(".ps")
    lines = ["%!PS", "/Helvetica findfont 18 scalefont setfont"]
    for index in range(40):
        lines.append(f"72 {760 - index * 16} moveto (SqueezeClip line {index}) show")
    lines.append("showpage")
    ps.write_text("\n".join(lines))
    run(
        [
            GS,
            "-q",
            "-dNOPAUSE",
            "-dBATCH",
            "-dSAFER",
            "-sDEVICE=pdfwrite",
            f"-sOutputFile={path}",
            ps,
        ]
    )
    return path


@video_required
def test_real_video_odd_dimensions_and_no_audio(tmp_path):
    source = make_video(tmp_path / "clip.mp4", audio=False)
    before_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    before_stat = source.stat()
    result = optimize(source, tmp_path / "out", max_dimension=300)
    assert result.status == "optimized", result.error
    info = probe(Path(result.output_path))
    streams = info["streams"]
    video = next(s for s in streams if s["codec_type"] == "video")
    assert video["codec_name"] == "h264"
    assert video["pix_fmt"] == "yuv420p"
    assert (video["width"], video["height"]) == (300, 224)
    assert all(s["codec_type"] != "audio" for s in streams)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before_hash
    assert source.stat().st_mtime_ns == before_stat.st_mtime_ns


@video_required
def test_real_video_target_is_best_effort_and_bounded(tmp_path):
    source = make_video(tmp_path / "clip.mp4", audio=True)
    result = optimize(source, tmp_path / "out", target_bytes=60 * 1024)
    assert result.status in ("optimized", "skipped_larger"), result.error
    assert result.attempts <= 2
    if result.status == "optimized":
        info = probe(Path(result.output_path))
        assert any(s["codec_type"] == "video" for s in info["streams"])
        if result.target_met:
            assert result.output_bytes <= 60 * 1024
        else:
            assert "best effort" in result.message


@video_required
def test_real_audio_only_file_is_rejected_cleanly(tmp_path):
    source = tmp_path / "audio.m4a"
    run(
        [
            FFMPEG,
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000:duration=1",
            "-c:a",
            "aac",
            source,
        ]
    )
    result = optimize(source, tmp_path / "out")
    assert result.status == "error"
    assert "no video stream" in result.error
    assert list((tmp_path / "out").iterdir()) == []


@gs_required
def test_real_pdf_optimization_is_safe(tmp_path):
    source = make_pdf(tmp_path / "doc.pdf")
    before_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    out = tmp_path / "out"
    result = optimize(source, out)
    assert result.status in ("optimized", "skipped_larger"), result.error
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before_hash
    if result.status == "optimized":
        output = Path(result.output_path)
        assert output.read_bytes().startswith(b"%PDF-")
        run(
            [
                GS,
                "-q",
                "-dNOPAUSE",
                "-dBATCH",
                "-dSAFER",
                "-sDEVICE=nullpage",
                output,
            ]
        )
    else:
        assert list(out.iterdir()) == []


@gs_required
def test_real_corrupt_pdf_is_rejected(tmp_path):
    source = tmp_path / "broken.pdf"
    source.write_bytes(b"%PDF-1.4\nthis is not a valid pdf body\n")
    out = tmp_path / "out"
    result = optimize(source, out)
    assert result.status == "error"
    assert result.error
    assert list(out.iterdir()) == []


@gs_required
def test_real_encrypted_pdf_is_rejected_cleanly(tmp_path):
    plain = make_pdf(tmp_path / "plain.pdf")
    encrypted = tmp_path / "encrypted.pdf"
    run(
        [
            GS,
            "-q",
            "-dNOPAUSE",
            "-dBATCH",
            "-dSAFER",
            "-sOwnerPassword=owner123",
            "-sUserPassword=user123",
            "-dEncryptionR=3",
            "-dKeyLength=128",
            "-sDEVICE=pdfwrite",
            f"-sOutputFile={encrypted}",
            plain,
        ]
    )
    out = tmp_path / "out"
    result = optimize(encrypted, out)
    assert result.status == "error"
    assert "password" in result.error.lower()
    assert list(out.iterdir()) == []