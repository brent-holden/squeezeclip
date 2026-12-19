#!/usr/bin/env bash
# Build the SqueezeClip Flatpak bundle and an unsigned local OSTree repo.
#
# Needs flatpak-builder and, from Flathub (per-user):
#   org.gnome.Platform//51 org.gnome.Sdk//51
#
#   ./build-flatpak.sh
#
# Outputs:
#   dist/squeezeclip-<version>.flatpak   single-file bundle for testing
#   dist/flatpak-repo/                   unsigned local repository
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$here"
app=org.squeezeclip.SqueezeClip
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' squeezeclip/__init__.py)
mkdir -p dist

flatpak-builder --user --force-clean --install-deps-from=flathub \
    --state-dir=dist/.flatpak-builder \
    --repo=dist/flatpak-repo \
    dist/flatpak-build \
    "flatpak/$app.yml"

flatpak build-bundle \
    --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    dist/flatpak-repo "dist/squeezeclip-$version.flatpak" "$app"
ls -la "dist/squeezeclip-$version.flatpak"
echo "Unsigned local repository: dist/flatpak-repo"