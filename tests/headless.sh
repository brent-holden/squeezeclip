#!/usr/bin/env bash
# Run the complete test suite with no access to the developer's desktop,
# session bus, HOME, or XDG directories:
#
#   tests/headless.sh                 # full suite
#   tests/headless.sh tests/test_cli.py
#
# A private Xvfb and a private D-Bus session are created for the run.  The
# caller's DISPLAY, WAYLAND_DISPLAY, and DBUS_SESSION_BUS_ADDRESS are saved
# only so the isolation test can prove they are not being used.
set -euo pipefail

here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d "${TMPDIR:-/tmp}/squeezeclip-headless.XXXXXX")"
cleanup() {
    rm -rf "$work"
}
trap cleanup EXIT

host_home="${HOME:?HOME must be set}"
host_display="${DISPLAY:-}"
host_bus="${DBUS_SESSION_BUS_ADDRESS:-}"

mkdir -p "$work/home" "$work/config" "$work/data" "$work/cache" \
    "$work/runtime" "$work/tmp"
chmod 700 "$work/runtime"

export HOME="$work/home"
export XDG_CONFIG_HOME="$work/config"
export XDG_DATA_HOME="$work/data"
export XDG_CACHE_HOME="$work/cache"
export XDG_RUNTIME_DIR="$work/runtime"
export TMPDIR="$work/tmp"
export XAUTHORITY="$work/Xauthority"
export ICEAUTHORITY="$work/ICEauthority"
export GSETTINGS_BACKEND=memory
export GTK_A11Y=none
export NO_AT_BRIDGE=1
export GDK_BACKEND=x11
export LIBGL_ALWAYS_SOFTWARE=1
export PYTHONDONTWRITEBYTECODE=1
export SQUEEZECLIP_HEADLESS=1
export SQUEEZECLIP_HEADLESS_ROOT="$work"
export SQUEEZECLIP_HEADLESS_HOME="$work/home"
export SQUEEZECLIP_HOST_HOME="$host_home"
export SQUEEZECLIP_HOST_DISPLAY="$host_display"
export SQUEEZECLIP_HOST_DBUS_SESSION_BUS_ADDRESS="$host_bus"
unset SQUEEZECLIP_HOST_EXEC
unset DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS

cd "$here"
set +e
xvfb-run -a -s "-screen 0 1280x1024x24 -nolisten tcp" \
    dbus-run-session -- python3 -m pytest "$@"
status=$?
set -e
exit "$status"