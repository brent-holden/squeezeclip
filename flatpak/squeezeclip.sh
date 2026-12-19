#!/bin/sh
# Launcher installed as /app/bin/squeezeclip inside the Flatpak.
export PYTHONPATH=/app/share/squeezeclip${PYTHONPATH:+:$PYTHONPATH}
exec python3 -m squeezeclip "$@"