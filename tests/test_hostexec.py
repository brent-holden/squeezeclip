from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from squeezeclip import hostexec
from squeezeclip.engines import (
    EngineError,
    EnginePaths,
    SubprocessRunner,
    detect_capabilities,
)

FAKE_SPAWN = r'''#!{python}
import json
import os
import sys

log = os.environ.get("FAKE_FLATPAK_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(sys.argv[1:]) + "\n")

args = sys.argv[1:]
if len(args) == 3 and args[:2] == ["--host", "which"]:
    engines = json.loads(os.environ.get("FAKE_HOST_ENGINES", "{{}}"))
    target = engines.get(args[2])
    if target:
        print(target)
        sys.exit(0)
    sys.exit(1)

if args and args[0] == "--host":
    command = args[1:]
    if command and "magick" in command[0] and "-list" in command:
        print(" AVIF* AVIF rw+   AVIF Image Format")
        sys.exit(0)
    if command and "ffmpeg" in command[0] and "-encoders" in command:
        print(" V....D libx264              libx264 H.264")
        print(" V....D libopenh264          OpenH264")
        print(" A....D aac                  AAC")
        sys.exit(0)
    sys.exit(0)

sys.exit(2)
'''


@pytest.fixture
def fake_spawn(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    spawn = bindir / "flatpak-spawn"
    spawn.write_text(FAKE_SPAWN.format(python=sys.executable))
    spawn.chmod(spawn.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    log = tmp_path / "spawn-log.jsonl"
    monkeypatch.setenv("FAKE_FLATPAK_LOG", str(log))
    monkeypatch.setenv(
        "FAKE_HOST_ENGINES",
        json.dumps(
            {
                "magick": "/usr/bin/magick",
                "ffmpeg": "/usr/bin/ffmpeg",
                "ffprobe": "/usr/bin/ffprobe",
                "gs": "/usr/bin/gs",
            }
        ),
    )
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv(hostexec.ENV_FLAG, "1")
    return spawn, log


def logged(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def test_normal_host_detection_unchanged_without_flag(monkeypatch):
    monkeypatch.delenv(hostexec.ENV_FLAG, raising=False)
    seen = []

    def which(name):
        seen.append(name)
        return f"/usr/bin/{name}"

    paths = EnginePaths.detect(which=which)
    assert paths.magick == "/usr/bin/magick"
    assert paths.ffmpeg == "/usr/bin/ffmpeg"
    assert paths.ffprobe == "/usr/bin/ffprobe"
    assert paths.gs == "/usr/bin/gs"
    assert paths.wl_paste == "/usr/bin/wl-paste"
    assert seen == ["magick", "ffmpeg", "ffprobe", "gs", "wl-paste"]


def test_host_engines_resolve_through_flatpak_spawn(fake_spawn):
    _spawn, log = fake_spawn
    paths = EnginePaths.detect()
    assert paths.magick == "/usr/bin/magick"
    assert paths.ffmpeg == "/usr/bin/ffmpeg"
    assert paths.ffprobe == "/usr/bin/ffprobe"
    assert paths.gs == "/usr/bin/gs"
    assert logged(log) == [
        ["--host", "which", "magick"],
        ["--host", "which", "ffmpeg"],
        ["--host", "which", "ffprobe"],
        ["--host", "which", "gs"],
    ]


def test_engine_argv_is_prefixed_without_shell(fake_spawn):
    spawn, log = fake_spawn
    runner = SubprocessRunner()
    result = runner.run(
        ["/usr/bin/magick", "-list", "format", "; touch /tmp/should-not-exist"],
        timeout=10,
    )
    assert result.ok
    assert result.argv[0] == str(spawn)
    assert result.argv[1:4] == ("--host", "/usr/bin/magick", "-list")
    assert result.argv[-1] == "; touch /tmp/should-not-exist"
    assert logged(log)[-1] == [
        "--host",
        "/usr/bin/magick",
        "-list",
        "format",
        "; touch /tmp/should-not-exist",
    ]
    assert not Path("/tmp/should-not-exist").exists()


def test_host_capability_detection_uses_prefixed_commands(fake_spawn):
    _spawn, log = fake_spawn
    caps = detect_capabilities(use_cache=False)
    assert caps.magick
    assert caps.avif
    assert caps.ffmpeg
    assert caps.ffprobe
    assert caps.libx264
    assert caps.libopenh264
    assert caps.aac
    assert caps.ghostscript
    assert ["--host", "/usr/bin/magick", "-list", "format"] in logged(log)
    assert [
        "--host",
        "/usr/bin/ffmpeg",
        "-hide_banner",
        "-encoders",
    ] in logged(log)


def test_missing_flatpak_spawn_is_a_clean_missing_engine(tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setenv(hostexec.ENV_FLAG, "1")
    paths = EnginePaths.detect()
    assert paths == EnginePaths()
    caps = detect_capabilities(use_cache=False)
    assert not caps.magick
    assert not caps.ffmpeg
    with pytest.raises(EngineError, match="flatpak-spawn"):
        SubprocessRunner().run(["/usr/bin/magick", "-list", "format"], timeout=5)