"""Assertions that only run under tests/headless.sh.

They prove the suite has a private display, private session bus, temporary
HOME/XDG directories, and no IPv4/IPv6 network access.
"""

from __future__ import annotations

import os
import socket
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("SQUEEZECLIP_HEADLESS") != "1",
    reason="run through tests/headless.sh",
)


def test_private_temporary_home_and_xdg():
    root = Path(os.environ["SQUEEZECLIP_HEADLESS_ROOT"])
    host_home = Path(os.environ["SQUEEZECLIP_HOST_HOME"])
    script_home = Path(os.environ["SQUEEZECLIP_HEADLESS_HOME"])

    assert root in script_home.parents
    assert script_home.is_dir()
    assert Path.home() != host_home
    assert host_home not in Path.home().parents
    assert Path(os.environ["XDG_CONFIG_HOME"]).is_dir()
    assert Path(os.environ["XDG_DATA_HOME"]).is_dir()
    assert Path(os.environ["XDG_CACHE_HOME"]).is_dir()
    assert Path(os.environ["XDG_RUNTIME_DIR"]).is_dir()
    assert os.environ["GSETTINGS_BACKEND"] == "memory"
    assert os.environ["GTK_A11Y"] == "none"


def test_private_display_and_session_bus():
    display = os.environ.get("DISPLAY", "")
    assert display.startswith(":"), display
    assert not os.environ.get("WAYLAND_DISPLAY")
    bus = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
    assert bus.startswith("unix:"), bus

    host_display = os.environ.get("SQUEEZECLIP_HOST_DISPLAY", "")
    if host_display:
        assert display != host_display
    host_bus = os.environ.get("SQUEEZECLIP_HOST_DBUS_SESSION_BUS_ADDRESS", "")
    if host_bus:
        assert bus != host_bus


def test_ipv4_and_ipv6_sockets_are_blocked():
    for family in (socket.AF_INET, socket.AF_INET6):
        with pytest.raises(OSError):
            socket.socket(family, socket.SOCK_STREAM)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", 9), timeout=0.2)
    with pytest.raises(OSError):
        socket.create_connection(("::1", 9), timeout=0.2)


def test_settings_history_and_default_output_stay_in_temp_dirs():
    from squeezeclip.history import HistoryStore
    from squeezeclip.paths import default_output_dir
    from squeezeclip.settings import SettingsStore

    root = Path(os.environ["SQUEEZECLIP_HEADLESS_ROOT"])
    host_home = Path(os.environ["SQUEEZECLIP_HOST_HOME"])

    settings = SettingsStore()
    settings.save()
    history = HistoryStore()
    history.save()

    for path in (settings.path, history.path, default_output_dir()):
        resolved = Path(path).resolve()
        assert root in resolved.parents, resolved
        assert host_home not in resolved.parents, resolved
    assert Path(settings.path).is_file()
    assert Path(history.path).is_file()