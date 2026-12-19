from __future__ import annotations

import errno
import json
import os
from pathlib import Path

from squeezeclip import (
    EXIT_FAILURE,
    EXIT_MISSING_DEP,
    EXIT_OK,
    EXIT_PARTIAL,
    EXIT_SKIPPED_LARGER,
    EXIT_TARGET_NOT_MET,
)
from squeezeclip.engines import RunResult
from squeezeclip.pipeline import (
    OptimizeOptions,
    OptimizeResult,
    create_temp,
    detect_media,
    exit_code_for,
    is_generated_name,
    optimize_file,
    publish_atomic,
    should_ignore_path,
)
from conftest import FakeRunner, identify_result


def add_image_handlers(
    runner: FakeRunner,
    source: Path,
    sizes: list[int],
    *,
    frames: int = 1,
    width: int = 100,
    height: int = 100,
    identify_ok: bool = True,
):
    runner.add(
        lambda argv: "identify" in argv and str(source) in argv,
        identify_result(frames, width, height, identify_ok),
    )
    runner.add(
        lambda argv: "identify" in argv,
        identify_result(1, width, height, True),
    )
    counter = {"index": 0}

    def encode(argv):
        index = counter["index"]
        counter["index"] += 1
        size = sizes[min(index, len(sizes) - 1)]
        Path(argv[-1]).write_bytes(b"\x00" * size)
        return RunResult(argv=tuple(argv), returncode=0)

    runner.add(lambda argv: "identify" not in argv, encode)
    return counter


def make_video_source(path: Path, size: int = 200_000) -> Path:
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * (size - 12))
    return path


def add_video_handlers(runner: FakeRunner, sizes: list[int], probe: dict | None = None):
    probe = probe or {
        "streams": [
            {
                "codec_type": "video",
                "codec_name": "h264",
                "width": 320,
                "height": 240,
            }
        ],
        "format": {"duration": "2.0"},
    }
    runner.add(
        lambda argv: "-show_entries" in argv,
        RunResult(argv=(), returncode=0, stdout=json.dumps(probe).encode()),
    )
    counter = {"index": 0}

    def encode(argv):
        index = counter["index"]
        counter["index"] += 1
        size = sizes[min(index, len(sizes) - 1)]
        Path(argv[-1]).write_bytes(b"\x00" * size)
        return RunResult(argv=tuple(argv), returncode=0)

    runner.add(lambda argv: "ffmpeg" in argv[0], encode)
    return counter


def add_pdf_handlers(
    runner: FakeRunner,
    sizes: dict[str, int],
    *,
    fail: bool = False,
):
    def optimize(argv):
        if fail:
            return RunResult(
                argv=tuple(argv),
                returncode=1,
                stderr=b"GPL Ghostscript: invalid file access",
            )
        preset = next(
            arg.split("=", 1)[1].lstrip("/")
            for arg in argv
            if arg.startswith("-dPDFSETTINGS=")
        )
        path = next(
            arg.split("=", 1)[1]
            for arg in argv
            if arg.startswith("-sOutputFile=")
        )
        Path(path).write_bytes(b"%PDF-1.7\n" + b"\x00" * (sizes[preset] - 9))
        return RunResult(argv=tuple(argv), returncode=0)

    runner.add(lambda argv: "-sDEVICE=pdfwrite" in argv, optimize)
    runner.add(
        lambda argv: "-sDEVICE=nullpage" in argv,
        RunResult(argv=(), returncode=0),
    )


def test_media_detection_magic_beats_extension(tmp_path):
    pdf = tmp_path / "actually-pdf.jpg"
    pdf.write_bytes(b"%PDF-1.7\n" + b"\x00" * 50)
    assert detect_media(str(pdf)) == "pdf"

    png = tmp_path / "image.bin"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 50)
    assert detect_media(str(png)) == "image"

    jpeg = tmp_path / "image.bin"
    jpeg.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 50)
    assert detect_media(str(jpeg)) == "image"

    webp = tmp_path / "image.bin"
    webp.write_bytes(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 50)
    assert detect_media(str(webp)) == "image"

    webm = tmp_path / "video.bin"
    webm.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 50)
    assert detect_media(str(webm)) == "video"

    mp4 = tmp_path / "video.bin"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 50)
    assert detect_media(str(mp4)) == "video"

    corrupt_pdf = tmp_path / "broken.pdf"
    corrupt_pdf.write_bytes(b"not really a pdf")
    assert detect_media(str(corrupt_pdf)) == "pdf"

    sneaky_pdf = tmp_path / "leading-junk.jpg"
    sneaky_pdf.write_bytes(b"junk" * 20 + b"%PDF-1.7\n" + b"\x00" * 50)
    assert detect_media(str(sneaky_pdf)) == "pdf"

    unknown = tmp_path / "notes.txt"
    unknown.write_text("hello")
    assert detect_media(str(unknown)) == "unknown"


def test_generated_name_suppression():
    assert is_generated_name("photo.optimized.jpg")
    assert is_generated_name("photo.optimized-2.jpg")
    assert is_generated_name(".squeezeclip-abc123.jpg")
    assert is_generated_name("photo.optimized.jpg.backup")
    assert not is_generated_name("photo.jpg")
    assert not is_generated_name("optimized-photo.jpg")


def test_watcher_ignores_output_dir_temps_and_non_regular(tmp_path):
    watch = tmp_path / "watch"
    out = watch / "out"
    out.mkdir(parents=True)
    normal = watch / "new.jpg"
    normal.write_bytes(b"x")
    generated = watch / "new.optimized.jpg"
    generated.write_bytes(b"x")
    temp = watch / ".squeezeclip-abc.jpg"
    temp.write_bytes(b"x")
    nested_output = out / "other.jpg"
    nested_output.write_bytes(b"x")
    directory = watch / "folder"
    directory.mkdir()
    link = watch / "link.jpg"
    link.symlink_to(normal)

    assert not should_ignore_path(str(normal), str(watch), str(out))
    assert should_ignore_path(str(generated), str(watch), str(out))
    assert should_ignore_path(str(temp), str(watch), str(out))
    assert should_ignore_path(str(nested_output), str(watch), str(out))
    assert should_ignore_path(str(directory), str(watch), str(out))
    assert should_ignore_path(str(link), str(watch), str(out))


def test_publish_atomic_never_clobbers_existing(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    existing = out / "photo.optimized.jpg"
    existing.write_bytes(b"original output")
    second = out / "photo.optimized-2.jpg"
    second.write_bytes(b"second output")

    temp = create_temp(str(out), ".jpg")
    Path(temp).write_bytes(b"new data")
    final = publish_atomic(temp, str(out), "photo", ".jpg")

    assert final == str(out / "photo.optimized-3.jpg")
    assert existing.read_bytes() == b"original output"
    assert second.read_bytes() == b"second output"
    assert Path(final).read_bytes() == b"new data"
    assert not Path(temp).exists()


def test_publish_atomic_survives_competing_writer(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    competitor = out / "photo.optimized.jpg"

    real_link = os.link
    calls = {"count": 0}

    def racing_link(src, dst):
        calls["count"] += 1
        if calls["count"] == 1:
            Path(dst).write_bytes(b"competitor")
            raise FileExistsError(errno.EEXIST, "exists", dst)
        return real_link(src, dst)

    monkeypatch.setattr(os, "link", racing_link)
    temp = create_temp(str(out), ".jpg")
    Path(temp).write_bytes(b"ours")
    final = publish_atomic(temp, str(out), "photo", ".jpg")

    assert final == str(out / "photo.optimized-2.jpg")
    assert competitor.read_bytes() == b"competitor"
    assert Path(final).read_bytes() == b"ours"


def test_smaller_image_is_published_and_source_unchanged(tmp_path, fake_runner, caps_all, jpeg_file):
    original = jpeg_file.read_bytes()
    out = tmp_path / "out"
    add_image_handlers(fake_runner, jpeg_file, [1000])
    result = optimize_file(
        str(jpeg_file),
        OptimizeOptions(output_dir=str(out)),
        fake_runner,
        caps_all,
    )
    assert result.status == "optimized"
    assert result.output_bytes == 1000
    assert result.target_met is None
    assert Path(result.output_path).name == "photo.optimized.jpg"
    assert jpeg_file.read_bytes() == original
    assert not list(out.glob(".squeezeclip-*"))


def test_larger_image_is_skipped_by_default(tmp_path, fake_runner, caps_all, jpeg_file):
    out = tmp_path / "out"
    add_image_handlers(fake_runner, jpeg_file, [5000])
    result = optimize_file(
        str(jpeg_file),
        OptimizeOptions(output_dir=str(out)),
        fake_runner,
        caps_all,
    )
    assert result.status == "skipped_larger"
    assert result.output_path is None
    assert list(out.iterdir()) == []


def test_explicit_conversion_may_publish_larger(tmp_path, fake_runner, caps_all, png_file):
    out = tmp_path / "out"
    add_image_handlers(fake_runner, png_file, [5000])
    result = optimize_file(
        str(png_file),
        OptimizeOptions(output_dir=str(out), output_format="jpeg"),
        fake_runner,
        caps_all,
    )
    assert result.status == "optimized"
    assert result.output_bytes == 5000
    assert result.output_path.endswith("graphic.optimized.jpg")


def test_image_target_search_stops_when_met(tmp_path, fake_runner, caps_all, jpeg_file):
    out = tmp_path / "out"
    counter = add_image_handlers(fake_runner, jpeg_file, [3500, 3000, 1400])
    result = optimize_file(
        str(jpeg_file),
        OptimizeOptions(output_dir=str(out), target_bytes=2000),
        fake_runner,
        caps_all,
    )
    assert result.status == "optimized"
    assert result.target_met is True
    assert result.output_bytes == 1400
    assert result.attempts == 3
    assert counter["index"] == 3


def test_image_target_miss_is_bounded_and_reported(tmp_path, fake_runner, caps_all, jpeg_file):
    out = tmp_path / "out"
    counter = add_image_handlers(
        fake_runner,
        jpeg_file,
        [3500, 3000, 2500, 2200, 2100, 2000, 1800, 1700, 1600],
    )
    result = optimize_file(
        str(jpeg_file),
        OptimizeOptions(output_dir=str(out), target_bytes=1500),
        fake_runner,
        caps_all,
    )
    assert result.status == "optimized"
    assert result.target_met is False
    assert result.output_bytes == 1600
    assert result.attempts == 9
    assert counter["index"] == 9
    assert "best effort" in result.message


def test_image_all_candidates_larger_is_skipped(tmp_path, fake_runner, caps_all, jpeg_file):
    out = tmp_path / "out"
    add_image_handlers(fake_runner, jpeg_file, [5000] * 9)
    result = optimize_file(
        str(jpeg_file),
        OptimizeOptions(output_dir=str(out), target_bytes=2000),
        fake_runner,
        caps_all,
    )
    assert result.status == "skipped_larger"
    assert result.output_path is None
    assert result.target_met is False
    assert list(out.iterdir()) == []


def test_animated_image_is_rejected(tmp_path, fake_runner, caps_all, jpeg_file):
    out = tmp_path / "out"
    add_image_handlers(fake_runner, jpeg_file, [1000], frames=3)
    result = optimize_file(
        str(jpeg_file),
        OptimizeOptions(output_dir=str(out)),
        fake_runner,
        caps_all,
    )
    assert result.status == "error"
    assert "animated" in result.error
    assert not any(
        "identify" not in call["argv"] for call in fake_runner.calls
    )


def test_corrupt_image_is_an_error(tmp_path, fake_runner, caps_all, jpeg_file):
    out = tmp_path / "out"
    add_image_handlers(fake_runner, jpeg_file, [1000], identify_ok=False)
    result = optimize_file(
        str(jpeg_file),
        OptimizeOptions(output_dir=str(out)),
        fake_runner,
        caps_all,
    )
    assert result.status == "error"
    assert "corrupt" in result.error
    assert list(out.iterdir()) == []


def test_video_target_retry_is_bounded_and_never_truncates(
    tmp_path, fake_runner, caps_all
):
    source = make_video_source(tmp_path / "clip.mp4")
    out = tmp_path / "out"
    add_video_handlers(fake_runner, [100_000, 90_000])
    result = optimize_file(
        str(source),
        OptimizeOptions(output_dir=str(out), target_bytes=50_000),
        fake_runner,
        caps_all,
    )
    assert result.status == "optimized"
    assert result.target_met is False
    assert result.output_bytes == 90_000
    assert result.attempts == 2
    ffmpeg_calls = [c for c in fake_runner.calls if "ffmpeg" in c["argv"][0]]
    assert len(ffmpeg_calls) == 2
    assert all("-fs" not in c["argv"] for c in ffmpeg_calls)


def test_video_target_met_on_first_attempt(tmp_path, fake_runner, caps_all):
    source = make_video_source(tmp_path / "clip.mp4")
    out = tmp_path / "out"
    add_video_handlers(fake_runner, [40_000])
    result = optimize_file(
        str(source),
        OptimizeOptions(output_dir=str(out), target_bytes=50_000),
        fake_runner,
        caps_all,
    )
    assert result.status == "optimized"
    assert result.target_met is True
    assert result.attempts == 1


def test_video_with_audio_requires_aac(tmp_path, fake_runner, caps_all):
    from dataclasses import replace

    source = make_video_source(tmp_path / "clip.mp4")
    probe = {
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 320, "height": 240},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "2.0"},
    }
    add_video_handlers(fake_runner, [1000], probe=probe)
    result = optimize_file(
        str(source),
        OptimizeOptions(output_dir=str(tmp_path / "out")),
        fake_runner,
        replace(caps_all, aac=False),
    )
    assert result.status == "missing_dependency"
    assert "AAC" in result.error


def test_video_without_audio_does_not_require_aac(tmp_path, fake_runner, caps_all):
    from dataclasses import replace

    source = make_video_source(tmp_path / "clip.mp4")
    add_video_handlers(fake_runner, [1000])
    result = optimize_file(
        str(source),
        OptimizeOptions(output_dir=str(tmp_path / "out")),
        fake_runner,
        replace(caps_all, aac=False),
    )
    assert result.status == "optimized"


def test_video_without_video_stream_is_an_error(tmp_path, fake_runner, caps_all):
    source = make_video_source(tmp_path / "audio.mp4")
    out = tmp_path / "out"
    add_video_handlers(fake_runner, [1000], probe={"streams": [], "format": {}})
    result = optimize_file(
        str(source),
        OptimizeOptions(output_dir=str(out)),
        fake_runner,
        caps_all,
    )
    assert result.status == "error"
    assert "no video stream" in result.error


def test_pdf_target_tries_all_presets_and_picks_smallest(
    tmp_path, fake_runner, caps_all
):
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.7\n" + b"\x00" * 10_000)
    out = tmp_path / "out"
    add_pdf_handlers(fake_runner, {"screen": 4000, "ebook": 3000, "printer": 5000})
    result = optimize_file(
        str(source),
        OptimizeOptions(output_dir=str(out), target_bytes=3500),
        fake_runner,
        caps_all,
    )
    assert result.status == "optimized"
    assert result.output_bytes == 3000
    assert result.target_met is True
    assert result.attempts == 3
    assert "ebook" in result.message


def test_pdf_without_target_uses_one_preset(tmp_path, fake_runner, caps_all):
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.7\n" + b"\x00" * 10_000)
    out = tmp_path / "out"
    add_pdf_handlers(fake_runner, {"screen": 4000, "ebook": 3000, "printer": 5000})
    result = optimize_file(
        str(source),
        OptimizeOptions(output_dir=str(out), pdf_preset="ebook"),
        fake_runner,
        caps_all,
    )
    assert result.status == "optimized"
    assert result.attempts == 1
    assert result.output_bytes == 3000


def test_corrupt_pdf_is_a_clean_error(tmp_path, fake_runner, caps_all):
    source = tmp_path / "broken.pdf"
    source.write_bytes(b"%PDF-1.7\n" + b"\x00" * 100)
    out = tmp_path / "out"
    add_pdf_handlers(fake_runner, {}, fail=True)
    result = optimize_file(
        str(source),
        OptimizeOptions(output_dir=str(out)),
        fake_runner,
        caps_all,
    )
    assert result.status == "error"
    assert "Ghostscript" in result.error
    assert list(out.iterdir()) == []


def test_missing_dependency_status(tmp_path, fake_runner, jpeg_file):
    from squeezeclip.engines import Capabilities, EnginePaths

    caps = Capabilities(paths=EnginePaths())
    result = optimize_file(
        str(jpeg_file),
        OptimizeOptions(output_dir=str(tmp_path / "out")),
        fake_runner,
        caps,
    )
    assert result.status == "missing_dependency"
    assert "ImageMagick" in result.error


def test_exit_code_contract():
    def result(status, target_met=None):
        return OptimizeResult(
            input_path="x",
            media_type="image",
            status=status,
            input_bytes=10,
            target_met=target_met,
        )

    assert exit_code_for([]) == EXIT_OK
    assert exit_code_for([result("optimized")]) == EXIT_OK
    assert exit_code_for([result("optimized", False)]) == EXIT_TARGET_NOT_MET
    assert exit_code_for([result("skipped_larger")]) == EXIT_SKIPPED_LARGER
    assert exit_code_for([result("error")]) == EXIT_FAILURE
    assert exit_code_for([result("unsupported")]) == EXIT_FAILURE
    assert exit_code_for([result("optimized"), result("error")]) == EXIT_PARTIAL
    assert (
        exit_code_for([result("optimized"), result("missing_dependency")])
        == EXIT_MISSING_DEP
    )