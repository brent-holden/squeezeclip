import sys
import threading
import time

import pytest

from squeezeclip.engines import (
    EngineError,
    ImageOptions,
    SubprocessRunner,
    VideoProbe,
    build_image_argv,
    build_pdf_argv,
    build_video_argv,
    compute_video_bitrate_kbps,
    parse_ffmpeg_encoders,
    parse_magick_formats,
    parse_video_probe,
    video_output_dimensions,
)


def test_subprocess_runner_uses_argv_without_shell():
    runner = SubprocessRunner()
    result = runner.run(
        [sys.executable, "-c", "import sys; print(sys.argv[1])", "hello world"],
        timeout=10,
    )
    assert result.ok
    assert result.stdout.strip() == b"hello world"


def test_subprocess_runner_timeout_kills_process():
    runner = SubprocessRunner()
    start = time.monotonic()
    result = runner.run(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        timeout=0.3,
    )
    elapsed = time.monotonic() - start
    assert result.timed_out
    assert not result.ok
    assert elapsed < 5


def test_subprocess_runner_cancellation():
    runner = SubprocessRunner()
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    start = time.monotonic()
    result = runner.run(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        timeout=20,
        cancel_event=cancel,
    )
    elapsed = time.monotonic() - start
    assert result.cancelled
    assert not result.ok
    assert elapsed < 5


def test_image_argv_is_absolute_and_hardened(tmp_path):
    source = tmp_path / "-odd name.jpg"
    source.write_bytes(b"x")
    dest = tmp_path / "out.jpg"
    argv = build_image_argv(
        "/usr/bin/magick",
        str(source),
        str(dest),
        ImageOptions(max_dimension=800, quality=70, output_format="jpeg"),
    )
    assert argv[0] == "/usr/bin/magick"
    assert str(source) + "[0]" in argv
    assert str(dest) in argv
    assert "-auto-orient" in argv
    assert "-resize" in argv and "800x800>" in argv
    assert "-limit" in argv and "256MiB" in argv
    assert "-alpha" in argv and "white" in argv
    assert not any("shell" in arg for arg in argv)


def test_image_argv_keeps_icc_and_removes_other_profiles(tmp_path):
    argv = build_image_argv(
        "/usr/bin/magick",
        str(tmp_path / "in.png"),
        str(tmp_path / "out.png"),
        ImageOptions(output_format="png"),
    )
    assert "-strip" not in argv
    assert "+profile" in argv
    assert "exif" in argv and "icc" not in argv
    assert "png:compression-level=9" in argv


def test_video_probe_rotation_and_dimensions():
    data = {
        "streams": [
            {
                "codec_type": "video",
                "codec_name": "h264",
                "width": 64,
                "height": 32,
                "side_data_list": [{"rotation": -90}],
            },
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "2.5"},
    }
    probe = parse_video_probe(data)
    assert probe.rotation == 270
    assert probe.display_width == 32
    assert probe.display_height == 64
    assert probe.has_audio
    assert video_output_dimensions(probe, 64) == (32, 64)
    assert video_output_dimensions(probe, 32) == (16, 32)


def test_video_probe_rejects_audio_only_and_attached_picture():
    with pytest.raises(EngineError):
        parse_video_probe({"streams": [{"codec_type": "audio"}]})
    with pytest.raises(EngineError):
        parse_video_probe(
            {
                "streams": [
                    {
                        "codec_type": "video",
                        "width": 10,
                        "height": 10,
                        "disposition": {"attached_pic": 1},
                    }
                ]
            }
        )


def test_video_dimensions_are_even_and_never_upscale():
    probe = VideoProbe(duration=1, width=321, height=241)
    assert video_output_dimensions(probe, 300) == (300, 224)
    assert video_output_dimensions(probe, None) == (320, 240)
    small = VideoProbe(duration=1, width=100, height=50)
    assert video_output_dimensions(small, 500) == (100, 50)


def test_video_bitrate_budget_and_infeasible_target():
    kbps, feasible = compute_video_bitrate_kbps(
        100 * 1024, 2.0, has_audio=True, audio_bitrate_kbps=128
    )
    assert feasible
    assert 200 < kbps < 300
    kbps, feasible = compute_video_bitrate_kbps(
        1024, 2.0, has_audio=True, audio_bitrate_kbps=128
    )
    assert kbps == 50
    assert not feasible


def test_video_argv_has_no_truncation_and_uses_aac(tmp_path):
    probe = VideoProbe(duration=2.0, width=320, height=240, has_audio=True)
    argv = build_video_argv(
        "/usr/bin/ffmpeg",
        str(tmp_path / "in.mp4"),
        str(tmp_path / "out.mp4"),
        probe=probe,
        encoder="libx264",
        video_bitrate_kbps=500,
    )
    assert "-nostdin" in argv
    assert "-pix_fmt" in argv and "yuv420p" in argv
    assert "-c:a" in argv and "aac" in argv
    assert "-fs" not in argv
    assert str(tmp_path / "in.mp4") in argv
    assert str(tmp_path / "out.mp4") in argv


def test_openh264_fallback_omits_crf(tmp_path):
    probe = VideoProbe(duration=2.0, width=320, height=240, has_audio=False)
    argv = build_video_argv(
        "/usr/bin/ffmpeg",
        str(tmp_path / "in.mp4"),
        str(tmp_path / "out.mp4"),
        probe=probe,
        encoder="libopenh264",
    )
    assert "libopenh264" in argv
    assert "-crf" not in argv
    assert "-preset" not in argv


def test_pdf_argv_has_safety_flags(tmp_path):
    argv = build_pdf_argv(
        "/usr/bin/gs", str(tmp_path / "in.pdf"), str(tmp_path / "out.pdf"), "ebook"
    )
    assert "-dNOPAUSE" in argv
    assert "-dBATCH" in argv
    assert "-dSAFER" in argv
    assert "-dPDFSETTINGS=/ebook" in argv
    assert f"-sOutputFile={tmp_path / 'out.pdf'}" in argv


def test_capability_parsers():
    assert parse_magick_formats(" AVIF* AVIF rw+   AVIF Image Format\n")
    assert not parse_magick_formats(" JPEG* JPEG rw-   Joint Photographic Experts Group\n")
    encoders = parse_ffmpeg_encoders(
        " V....D libx264              libx264 H.264\n"
        " V....D libopenh264          OpenH264\n"
        " A....D aac                  AAC\n"
    )
    assert encoders == {"libx264": True, "libopenh264": True, "aac": True}