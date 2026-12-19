from __future__ import annotations

import errno
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from squeezeclip import hostexec  # noqa: E402
from squeezeclip.engines import Capabilities, EnginePaths, RunResult  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_user_dirs(tmp_path, monkeypatch):
    """Keep every test (and CLI subprocess) out of the real user's files."""
    home = tmp_path / "home"
    config = tmp_path / "config"
    data = tmp_path / "data"
    cache = tmp_path / "cache"
    runtime = tmp_path / "runtime"
    for directory in (home, config, data, cache, runtime):
        directory.mkdir(parents=True, exist_ok=True)
    runtime.chmod(0o700)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("GSETTINGS_BACKEND", "memory")
    monkeypatch.setenv("GTK_A11Y", "none")
    monkeypatch.delenv(hostexec.ENV_FLAG, raising=False)


@pytest.fixture(autouse=True)
def block_inet_sockets(monkeypatch):
    """Fail any test that tries to create an IPv4/IPv6 socket."""
    real_socket = socket.socket

    class NoInetSocket(real_socket):
        def __init__(self, family=-1, type=-1, proto=-1, fileno=None):
            if family in (socket.AF_INET, socket.AF_INET6):
                raise OSError(errno.EACCES, "network disabled in tests")
            super().__init__(family, type, proto, fileno)
            if self.family in (socket.AF_INET, socket.AF_INET6):
                self.close()
                raise OSError(errno.EACCES, "network disabled in tests")

    def blocked(*args, **kwargs):
        raise OSError(errno.EACCES, "network disabled in tests")

    monkeypatch.setattr(socket, "socket", NoInetSocket)
    monkeypatch.setattr(socket, "create_connection", blocked)


class FakeRunner:
    """Scriptable runner: handlers match argv and may write output files."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.handlers: list[tuple] = []
        self.default = RunResult(argv=(), returncode=0)

    def add(self, predicate, response) -> None:
        self.handlers.append((predicate, response))

    def run(
        self,
        argv,
        *,
        timeout=120.0,
        cwd=None,
        env=None,
        cancel_event=None,
    ) -> RunResult:
        argv = list(argv)
        self.calls.append({"argv": argv, "timeout": timeout})
        for predicate, response in self.handlers:
            if predicate(argv):
                if callable(response):
                    return response(argv)
                return response
        return self.default


def contains(needle: str):
    def predicate(argv):
        return any(needle in arg for arg in argv)

    return predicate


def has_arg(*needles: str):
    def predicate(argv):
        return all(needle in argv for needle in needles)

    return predicate


def identify_result(frames: int = 1, width: int = 100, height: int = 100, ok: bool = True):
    return RunResult(
        argv=(),
        returncode=0 if ok else 1,
        stdout=f"{frames}|{width}|{height}\n".encode(),
        stderr=b"" if ok else b"identify: corrupt image",
    )


def output_path_from_argv(argv) -> str:
    for arg in argv:
        if arg.startswith("-sOutputFile="):
            return arg.split("=", 1)[1]
    return argv[-1]


def write_output(data: bytes, returncode: int = 0, stderr: bytes = b""):
    def handler(argv):
        path = output_path_from_argv(argv)
        Path(path).write_bytes(data)
        return RunResult(argv=tuple(argv), returncode=returncode, stderr=stderr)

    return handler


@pytest.fixture
def fake_runner() -> FakeRunner:
    return FakeRunner()


@pytest.fixture
def caps_all() -> Capabilities:
    return Capabilities(
        paths=EnginePaths(
            magick="/usr/bin/magick",
            ffmpeg="/usr/bin/ffmpeg",
            ffprobe="/usr/bin/ffprobe",
            gs="/usr/bin/gs",
            wl_paste="/usr/bin/wl-paste",
        ),
        magick=True,
        avif=False,
        ffmpeg=True,
        ffprobe=True,
        libx264=True,
        libopenh264=True,
        aac=True,
        ghostscript=True,
    )


@pytest.fixture
def jpeg_file(tmp_path: Path) -> Path:
    path = tmp_path / "photo.jpg"
    path.write_bytes(b"\xff\xd8\xff" + b"\x11" * 4000)
    return path


@pytest.fixture
def png_file(tmp_path: Path) -> Path:
    path = tmp_path / "graphic.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x22" * 4000)
    return path