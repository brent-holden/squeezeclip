from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAGICK = shutil.which("magick")


def run_cli(args, *, env=None, timeout=180):
    child_env = os.environ.copy()
    child_env.pop("DISPLAY", None)
    child_env.pop("WAYLAND_DISPLAY", None)
    child_env["PYTHONPATH"] = str(ROOT)
    if env:
        child_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "squeezeclip", *args],
        cwd=ROOT,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def make_noisy_image(path: Path, size: str = "256x256") -> Path:
    subprocess.run(
        [MAGICK, "-size", size, "plasma:fractal", "-quality", "95", str(path)],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return path


@pytest.mark.skipif(not MAGICK, reason="ImageMagick not installed")
def test_cli_runs_without_display_and_preserves_original(tmp_path):
    source = make_noisy_image(tmp_path / "photo.jpg")
    out = tmp_path / "out"
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    env = {
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
    }
    result = run_cli(
        [
            "optimize",
            str(source),
            "--output-dir",
            str(out),
            "--max-dimension",
            "200",
            "--json",
        ],
        env=env,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    entry = payload["results"][0]
    assert entry["status"] == "optimized"
    assert entry["input_bytes"] == source.stat().st_size
    assert entry["output_bytes"] < entry["input_bytes"]
    assert Path(entry["output_path"]).is_file()
    assert entry["target_met"] is None
    assert entry["error"] is None
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    assert payload["exit_code"] == 0


@pytest.mark.skipif(not MAGICK, reason="ImageMagick not installed")
def test_cli_missing_dependency_with_minimal_path(tmp_path):
    source = tmp_path / "photo.jpg"
    source.write_bytes(b"\xff\xd8\xff" + b"\x00" * 100)
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    result = run_cli(
        ["optimize", str(source), "--output-dir", str(tmp_path / "out"), "--json"],
        env={"PATH": str(empty_bin)},
    )
    assert result.returncode == 5
    payload = json.loads(result.stdout)
    entry = payload["results"][0]
    assert entry["status"] == "missing_dependency"
    assert "ImageMagick" in entry["error"]


def test_cli_invalid_target_exits_six(tmp_path):
    source = tmp_path / "photo.jpg"
    source.write_bytes(b"\xff\xd8\xff" + b"\x00" * 100)
    result = run_cli(
        [
            "optimize",
            str(source),
            "--target-size",
            "0KB",
            "--output-dir",
            str(tmp_path / "out"),
        ]
    )
    assert result.returncode == 6
    assert "target size" in result.stderr


def test_cli_unknown_file_is_clean_error(tmp_path):
    result = run_cli(
        [
            "optimize",
            str(tmp_path / "does-not-exist.jpg"),
            "--output-dir",
            str(tmp_path / "out"),
            "--json",
        ]
    )
    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert payload["results"][0]["status"] == "error"
    assert "cannot stat" in payload["results"][0]["error"]


@pytest.mark.skipif(not MAGICK, reason="ImageMagick not installed")
def test_cli_partial_failure_exit_code(tmp_path):
    source = make_noisy_image(tmp_path / "photo.jpg")
    text = tmp_path / "notes.txt"
    text.write_text("not media")
    result = run_cli(
        [
            "optimize",
            str(source),
            str(text),
            "--output-dir",
            str(tmp_path / "out"),
            "--json",
        ]
    )
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    statuses = {entry["status"] for entry in payload["results"]}
    assert statuses == {"optimized", "unsupported"}


@pytest.mark.skipif(not MAGICK, reason="ImageMagick not installed")
def test_cli_no_clobber_existing_output(tmp_path):
    source = make_noisy_image(tmp_path / "photo.jpg")
    out = tmp_path / "out"
    out.mkdir()
    existing = out / "photo.optimized.jpg"
    existing.write_bytes(b"keep me")
    result = run_cli(
        ["optimize", str(source), "--output-dir", str(out), "--json"]
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["results"][0]["output_path"].endswith("photo.optimized-2.jpg")
    assert existing.read_bytes() == b"keep me"


@pytest.mark.skipif(not MAGICK, reason="ImageMagick not installed")
def test_cli_target_not_met_exit_code_four(tmp_path):
    source = make_noisy_image(tmp_path / "big.jpg", "1024x1024")
    result = run_cli(
        [
            "optimize",
            str(source),
            "--output-dir",
            str(tmp_path / "out"),
            "--target-size",
            "1KiB",
            "--json",
        ],
        timeout=300,
    )
    assert result.returncode == 4, result.stderr
    payload = json.loads(result.stdout)
    entry = payload["results"][0]
    assert entry["status"] == "optimized"
    assert entry["target_met"] is False
    assert entry["output_bytes"] > 1024


def test_watch_once_rejects_missing_directory(tmp_path):
    result = run_cli(
        [
            "watch",
            "--once",
            "--watch-dir",
            str(tmp_path / "missing"),
            "--output-dir",
            str(tmp_path / "out"),
        ]
    )
    assert result.returncode == 6
    assert "does not exist" in result.stderr