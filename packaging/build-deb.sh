#!/usr/bin/env bash
# Build the SqueezeClip .deb (all architectures) into dist/.
#   packaging/build-deb.sh          needs: dpkg-deb (Debian/Ubuntu)
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$here/squeezeclip/__init__.py")
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
chmod 755 "$root"
"$here/packaging/stage.sh" "$root"

# Debian keeps the licence and changelog in /usr/share/doc/<package>/.
rm -rf "$root/usr/share/licenses"
install -d "$root/usr/share/doc/squeezeclip"
{
    cat <<'COPYRIGHT'
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: SqueezeClip
Source: https://github.com/brent-holden/squeezeclip

Files: *
Copyright: 2026 new-apps contributors
License: MIT
COPYRIGHT
    sed 's/^/ /; s/^ $/ ./' "$here/LICENSE" | tail -n +3
} > "$root/usr/share/doc/squeezeclip/copyright"
printf 'squeezeclip (%s) unstable; urgency=medium\n\n  * SqueezeClip %s; see https://github.com/brent-holden/squeezeclip/releases\n\n -- Brent Holden <brent.holden@gmail.com>  %s\n' \
  "$version" "$version" "$(LC_ALL=C date -R)" \
  | gzip -9n > "$root/usr/share/doc/squeezeclip/changelog.gz"
chmod 0644 "$root/usr/share/doc/squeezeclip/"*

install -d "$root/DEBIAN"
size=$(du -sk --exclude=DEBIAN "$root" | cut -f1)
cat > "$root/DEBIAN/control" <<CONTROL
Package: squeezeclip
Version: $version
Section: graphics
Priority: optional
Architecture: all
Maintainer: Brent Holden <brent.holden@gmail.com>
Installed-Size: $size
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1
Recommends: imagemagick, ffmpeg, ghostscript
Homepage: https://github.com/brent-holden/squeezeclip
Description: Safe, bounded image, video, and PDF optimization
 SqueezeClip optimizes images, videos, and PDFs without ever modifying the
 originals. It provides a GTK4/libadwaita drop zone, a headless command-line
 interface, and an optional watched folder. Outputs are published atomically
 with no-clobber names, and the default policy refuses to publish a larger
 file.
CONTROL
mkdir -p "$here/dist"
out="$here/dist/squeezeclip_${version}_all.deb"
dpkg-deb --build --root-owner-group -Zxz "$root" "$out" >/dev/null
echo "$out"