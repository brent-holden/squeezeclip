#!/usr/bin/env bash
# Install SqueezeClip's files into a root tree, as a system package lays
# them out.  Shared by the .rpm and .deb builds.
#
#   packaging/stage.sh DESTDIR
#
#   /usr/bin/squeezeclip                    launcher
#   /usr/share/squeezeclip/squeezeclip/     the Python package
#   /usr/share/applications, icons, metainfo, license
set -euo pipefail
dest="${1:?usage: stage.sh DESTDIR}"
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
id=org.squeezeclip.SqueezeClip

install -d "$dest/usr/share/squeezeclip/squeezeclip"
install -m 0644 "$here"/squeezeclip/*.py "$dest/usr/share/squeezeclip/squeezeclip/"
install -Dm 0755 "$here/packaging/squeezeclip-launcher" "$dest/usr/bin/squeezeclip"
install -Dm 0644 "$here/data/$id.svg" \
    "$dest/usr/share/icons/hicolor/scalable/apps/$id.svg"
install -Dm 0644 "$here/data/$id.metainfo.xml" \
    "$dest/usr/share/metainfo/$id.metainfo.xml"
install -Dm 0644 "$here/data/$id.desktop" \
    "$dest/usr/share/applications/$id.desktop"
install -Dm 0644 "$here/LICENSE" "$dest/usr/share/licenses/squeezeclip/LICENSE"