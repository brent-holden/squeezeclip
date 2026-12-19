#!/usr/bin/env bash
# User-local SqueezeClip installer. No root required. Inspect before running.
set -euo pipefail

APP_ID="org.squeezeclip.SqueezeClip"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN_HOME="$HOME/.local/bin"
APP_HOME="$DATA_HOME/squeezeclip"
DESKTOP_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
METAINFO_DIR="$DATA_HOME/metainfo"

uninstall() {
    rm -rf "$APP_HOME"
    rm -f "$BIN_HOME/squeezeclip"
    rm -f "$DESKTOP_DIR/$APP_ID.desktop"
    rm -f "$ICON_DIR/$APP_ID.svg"
    rm -f "$METAINFO_DIR/$APP_ID.metainfo.xml"
    echo "SqueezeClip removed. Settings and history in"
    echo "  ${XDG_CONFIG_HOME:-$HOME/.config}/squeezeclip"
    echo "  $DATA_HOME/squeezeclip"
    echo "were left in place."
}

if [[ "${1:-}" == "--uninstall" ]]; then
    uninstall
    exit 0
fi
if [[ "${1:-}" == "--help" ]]; then
    echo "Usage: ./install.sh [--uninstall]"
    echo "Installs SqueezeClip for the current user; no root required."
    exit 0
fi

command -v python3 >/dev/null 2>&1 || {
    echo "error: python3 is required" >&2
    exit 1
}

install -d "$APP_HOME/lib" "$BIN_HOME" "$DESKTOP_DIR" "$ICON_DIR" "$METAINFO_DIR"
rm -rf "$APP_HOME/lib/squeezeclip"
cp -R "$SCRIPT_DIR/squeezeclip" "$APP_HOME/lib/"
find "$APP_HOME/lib/squeezeclip" -type d -name __pycache__ -prune -exec rm -rf {} +

cat > "$BIN_HOME/squeezeclip" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$APP_HOME/lib\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m squeezeclip "\$@"
EOF
chmod 755 "$BIN_HOME/squeezeclip"

install -m 644 "$SCRIPT_DIR/data/$APP_ID.desktop" "$DESKTOP_DIR/$APP_ID.desktop"
install -m 644 "$SCRIPT_DIR/data/$APP_ID.svg" "$ICON_DIR/$APP_ID.svg"
install -m 644 "$SCRIPT_DIR/data/$APP_ID.metainfo.xml" "$METAINFO_DIR/$APP_ID.metainfo.xml"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$DESKTOP_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "SqueezeClip installed."
echo "  Launcher: $BIN_HOME/squeezeclip"
echo "  Files:    $APP_HOME"
if [[ ":$PATH:" != *":$BIN_HOME:"* ]]; then
    echo "Note: $BIN_HOME is not on your PATH. Add it or run the launcher by full path."
fi
echo "Run 'squeezeclip' for the UI or 'squeezeclip optimize --help' for the CLI."