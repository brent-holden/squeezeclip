# SqueezeClip

SqueezeClip is a native Python 3/PyGObject/GTK4/libadwaita media optimizer for
Fedora 45+ and GNOME. It optimizes images with ImageMagick, video with a
one-pass H.264 ffmpeg encode, and PDFs with bounded Ghostscript presets. Its
dependable workflow is the drop zone, the command-line interface, and an
optional Gio watched folder.

**SqueezeClip does not monitor the clipboard automatically and does not claim
feature parity with Clop.** GNOME 51/Mutter does not expose the data-control
protocol required by `wl-paste --watch`, so v1 has no background clipboard
capture. The "copy result" action copies a file URI (`text/uri-list`) plus the
plain output path; it does not write media back into another application.

Native RPM/DEB packages and a Flatpak are supported. The Flatpak runs the
host's ImageMagick, ffmpeg, and Ghostscript through `flatpak-spawn --host`
(see `SQUEEZECLIP_HOST_EXEC` below); it does not bundle separate encoders.

## Features

- JPEG, PNG, and WebP image optimization; AVIF is offered only when the
  installed ImageMagick build can actually encode it.
- Resize (longest edge, never upscale), quality, metadata stripping that keeps
  ICC color profiles, and alpha-safe JPEG conversion.
- MP4/WebM/MOV input to H.264 MP4 with AAC audio, `yuv420p`, even dimensions,
  rotation-aware scaling, and optional best-effort target bitrate.
- PDF optimization through Ghostscript `pdfwrite` with `screen`, `ebook`, and
  `printer` presets. PDFs are never sent to ImageMagick.
- Best-effort target sizes with bounded searches and explicit `target_met`
  reporting. A target never overrides the no-larger-output rule.
- Atomic no-clobber publication: `name.optimized.ext`,
  `name.optimized-2.ext`, and so on. Existing files are never replaced.
- Optional watched folder with `CHANGES_DONE_HINT` handling, stable
  size/mtime checks, symlink/directory/non-regular-file rejection, and
  suppression of SqueezeClip's own output directory, final names, and
  `.squeezeclip-*` temporary files.
- History window with before/after sizes, status, errors, target state, copy
  output path, and open output folder.
- CLI that works without GTK or a display, with stable exit codes and JSON.

## User interface

The window has a large drop zone and a file chooser, optimization controls
(output folder, maximum longest edge, quality, best-effort target, image
format, PDF preset, metadata switch), an optional watched-folder group, and a
history list. A banner reports unavailable engines; the UI still starts and
the unaffected formats remain usable.

## Dependencies

Required for the GUI:

- Python 3.11+
- PyGObject, GTK4, libadwaita (Fedora packages: `python3-gobject`, `gtk4`,
  `libadwaita`)

Required for the corresponding media type (detected at runtime):

- Images: ImageMagick 7 (`magick`)
- Video: `ffmpeg` and `ffprobe`, with `libx264` or `libopenh264`; AAC is
  required only for videos that actually have an audio stream
- PDF: Ghostscript (`gs`)

Optional:

- `wl-clipboard` is detected but **not used for monitoring** on this GNOME
  version. See Limitations.

The CLI needs only Python and the engine for the file type being processed. It
never imports GTK.

### Flatpak host engines

The Flatpak manifest sets `SQUEEZECLIP_HOST_EXEC=1`. In that mode
`squeezeclip/hostexec.py` resolves `magick`, `ffmpeg`, `ffprobe`, and `gs` with
`flatpak-spawn --host which`, then prefixes every engine argv with
`flatpak-spawn --host`. All commands are argv arrays with `shell=False`; there
is no shell interpolation. The host tools must be installed on the host. When
the variable is unset or not exactly `1`, detection and execution use the
normal local `PATH` exactly as before. `--talk-name=org.freedesktop.Flatpak`
is required for the sandbox-to-host spawn.

## Install

### Flatpak

Once the GitHub Pages ref is published, install with the command on the
[project page](https://brent-holden.github.io/squeezeclip/):

```sh
flatpak install --user https://brent-holden.github.io/squeezeclip/squeezeclip.flatpakref
```

A local single-file bundle is built for testing with `./build-flatpak.sh`:

```sh
flatpak install --user dist/squeezeclip-0.1.0.flatpak
flatpak run org.squeezeclip.SqueezeClip --version
flatpak uninstall org.squeezeclip.SqueezeClip
```

The bundle uses the `org.gnome.Platform` 51 runtime and host media engines.
`dist/flatpak-repo` is an unsigned local OSTree repository; it is not a
published or signed update channel.

### RPM (Fedora)

```sh
packaging/build-rpm.sh
sudo dnf install dist/squeezeclip-0.1.0-*.rpm
```

The package installs `/usr/share/squeezeclip`, `/usr/bin/squeezeclip`, the
desktop entry, AppStream metainfo, icon, and MIT license. It recommends
`ImageMagick`, `ffmpeg-free`, and `ghostscript`.

### DEB (Ubuntu)

```sh
packaging/build-deb.sh
sudo apt install ./dist/squeezeclip_0.1.0_all.deb
```

It recommends `imagemagick`, `ffmpeg`, and `ghostscript`.

### User-local install (no root)

```sh
./install.sh
```

This copies the package to `$XDG_DATA_HOME/squeezeclip` (default
`~/.local/share/squeezeclip`), installs a launcher at `~/.local/bin/squeezeclip`,
and installs the desktop entry, AppStream metainfo, and icon under
`~/.local/share`. It does not install system packages or change system
settings. Inspect the script first if you prefer. Remove it with:

```sh
./install.sh --uninstall
```

Uninstall leaves settings and history in place.

For development, run from the checkout without installing:

```sh
python3 -m squeezeclip --help
python3 -m squeezeclip optimize --help
```

## CLI

```sh
squeezeclip optimize FILE... [--max-dimension N] [--quality N] \
    [--target-size SIZE] [--output-dir DIR] [--format {jpeg,png,webp,avif}] \
    [--pdf-preset {screen,ebook,printer}] [--no-strip-metadata] [--json]

squeezeclip watch [--once] [--watch-dir DIR] [optimization options]

squeezeclip          # open the GTK/libadwaita UI
squeezeclip gui      # same
```

Examples:

```sh
squeezeclip optimize photo.jpg --max-dimension 1600 --quality 82 \
    --target-size 500KB --output-dir ~/Optimized --json
squeezeclip optimize clip.mp4 --target-size 8MiB
squeezeclip optimize document.pdf --pdf-preset ebook
squeezeclip watch --watch-dir ~/SqueezeClip --once
```

`watch --once` waits for one new stable file event, optimizes that file, and
exits. It does not process files that were already in the folder. Continuous
`watch` prints one JSON object per file when `--json` is used.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success |
| 1 | Partial failure: at least one file succeeded and at least one failed |
| 2 | Failure: all files failed or were unsupported |
| 3 | Skipped larger: no output was published because no candidate was strictly smaller |
| 4 | Target not met: output was published, but at least one best-effort target was missed |
| 5 | Missing dependency for at least one input |
| 6 | Invalid arguments (including invalid target sizes) |

When categories overlap, precedence is invalid arguments, missing dependency,
failure/partial failure, skipped-larger, target-not-met, success. Ctrl-C during
`watch` exits 130.

### JSON

`optimize --json` emits:

```json
{
  "version": 1,
  "results": [
    {
      "input": "/path/in.jpg",
      "media_type": "image",
      "status": "optimized",
      "input_bytes": 328390,
      "output_bytes": 32572,
      "output_path": "/path/out/in.optimized.jpg",
      "target_bytes": 40000,
      "target_met": true,
      "error": null,
      "engine": "imagemagick",
      "attempts": 1,
      "message": "target met with quality 85"
    }
  ],
  "summary": {"total": 1, "optimized": 1, "skipped_larger": 0,
               "failed": 0, "missing_dependency": 0},
  "exit_code": 0
}
```

Per-file `status` is one of `optimized`, `skipped_larger`, `error`,
`missing_dependency`, or `unsupported`. `target_met` is `null` when no target
was requested. `watch --json` emits one result object per line.

## Safety and publication policy

- Originals are opened read-only and are never overwritten. Tests verify hash,
  size, and mtime preservation.
- Every engine writes to a private temporary file in the destination directory
  (`.squeezeclip-*`). The completed file is `fsync`ed and published with
  `os.link(temp, final)`, which fails with `EEXIST` rather than replacing an
  existing file. Numeric suffixes are retried, then the temp is unlinked.
- Default mode publishes only a strictly smaller valid candidate. If all
  candidates are larger or equal, the result is `skipped_larger` and no output
  remains. Explicit image format conversion is the only override; even then
  the smallest candidate is chosen. A target-size request is not an override.
- All subprocesses use absolute executable paths and argv arrays, never
  `shell=True`. ffmpeg gets `-nostdin`; Ghostscript gets `-dNOPAUSE -dBATCH
  -dSAFER`. Engines run in their own process group and are killed as a group on
  timeout or cancellation.
- ImageMagick gets explicit memory/map/disk/area/time limits, `-auto-orient`,
  alpha flattening for JPEG, and metadata removal that preserves ICC profiles.
  Animated/multi-frame images are rejected.
- Video output is validated by reopening it with ffprobe. PDF output must have
  a `%PDF-` header and pass a Ghostscript `nullpage` reopen; Ghostscript
  diagnostics are checked even when `gs` exits 0.
- The watcher ignores its canonical output directory, all generated names,
  symlinks, directories, and non-regular files. Keep the watched folder and
  output folder different: if they are the same directory, the output
  suppression rule intentionally ignores everything in it.

## Target-size contract (best effort, never a guarantee)

- `KB`, `MB`, `GB` are decimal; `KiB`, `MiB`, `GiB` are binary. A bare number
  means bytes. Zero, negative, malformed, and targets below 1 KiB are rejected.
- Images without a target use one encode. For JPEG/WebP/AVIF targets, the
  bounded search tries up to six quality values (the requested quality, then
  72, 60, 48, 36, 28, filtered to values no greater than requested), stopping
  early when a candidate meets the target. If none does, it tries up to three
  dimension reductions (80%, 64%, 50% of the base longest edge) at quality
  `min(60, requested)`. Maximum: 9 encodes. PNG output uses up to four
  dimension reductions (80%, 64%, 50%, 40%) because quality is not a useful
  PNG size control.
- Video uses one one-pass H.264 encode. With a target, the bitrate budget is
  `target_bytes * 8`, minus a 5% container/muxing margin and 128 kb/s AAC audio
  when audio is present. There is at most one bounded retry, scaled from the
  observed miss. ffmpeg `-fs` is never used, so output is never truncated to
  fake a size. If the target is physically implausible, one minimum-bitrate
  attempt is made and `target_met=false` is reported.
- PDF without a target runs one preset (default `ebook`). With a target, it
  runs all three presets (`screen`, `ebook`, `printer`) and keeps the smallest
  valid result. Presets are discrete; there is no continuous PDF size control.
- A smallest candidate that is still over target is published only if it is
  strictly smaller than the input (or explicit image conversion was
  requested). The result reports `target_met=false` and a best-effort reason.

## Watched folders

The optional Gio watcher waits for `CHANGES_DONE_HINT` when available and always
requires stable size/mtime observations (two checks with a hint, four without)
before optimizing. It ignores directories, symlinks, non-regular files, the
canonical output directory, `*.optimized.*` names, numeric-suffix outputs, and
`.squeezeclip-*` temps. This prevents feedback loops when the output directory
is inside the watched directory.

## History and settings

- Settings: `$XDG_CONFIG_HOME/squeezeclip/settings.json` (default
  `~/.config/squeezeclip/settings.json`).
- History: `$XDG_DATA_HOME/squeezeclip/history.json` (default
  `~/.local/share/squeezeclip/history.json`), capped at 500 entries.
- History stores file metadata only. Clipboard contents are never persisted.

## Tests

The suite uses temporary directories only and never overwrites source
fixtures. It includes a scriptable fake runner, no-clobber/competing-writer
tests, watcher loop-suppression and slow-copy tests, target parser/search
bounds, corrupt media, filename-injection cases, timeout/cancellation cleanup,
CLI exit-code/JSON contracts, host-exec argv tests with a fake
`flatpak-spawn`, real generated-image integration, and optional real
ffmpeg/Ghostscript integration that skips when an engine is absent.

Run the full suite the supported way:

```sh
tests/headless.sh
```

`tests/headless.sh` starts a private Xvfb and private D-Bus session, unsets
the caller's `DISPLAY`, `WAYLAND_DISPLAY`, and `DBUS_SESSION_BUS_ADDRESS`, and
uses temporary `HOME`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`,
`XDG_RUNTIME_DIR`, and `TMPDIR`. It sets `GSETTINGS_BACKEND=memory`,
`GTK_A11Y=none`, `GDK_BACKEND=x11`, and `LIBGL_ALWAYS_SOFTWARE=1`. The
autouse fixtures in `tests/conftest.py` additionally block all AF_INET and
AF_INET6 socket creation and redirect user files into per-test temporary
directories, including for CLI subprocesses. `tests/test_headless_isolation.py`
proves the private display/bus, temporary HOME/XDG, and blocked IPv4/IPv6
sockets.

You can also run `python3 -m pytest` directly, but that does not provide the
private display/bus. The autouse fixtures still isolate user files and block
INET sockets.

Validate metadata:

```sh
desktop-file-validate data/org.squeezeclip.SqueezeClip.desktop
appstreamcli validate --no-net data/org.squeezeclip.SqueezeClip.metainfo.xml
```

### Recorded results (2026-12-18, Fedora 45)

Environment: ImageMagick 7.1.2-38 (no AVIF delegate), ffmpeg 9.0.3
(libx264/libopenh264/AAC), Ghostscript 10.07.1, GTK 4.24.2, libadwaita
1.10.0, Python 3.15.3.

- `tests/headless.sh`: **96 passed, 15 warnings in 7.44s** (exit 0), including
  the GTK smoke tests and the isolation test. The warnings are GTK/Python
  deprecation warnings, not failures. This is an X11 UI construction test;
  it is not evidence of Wayland clipboard or drag-and-drop behavior.
- `tests/test_hostexec.py` uses a fake `flatpak-spawn` to verify host path
  resolution, `flatpak-spawn --host` argv prefixing, capability detection,
  no shell interpolation, and unchanged non-Flatpak detection.
- CLI integration with a generated 800x600 JPEG, no `DISPLAY` or
  `WAYLAND_DISPLAY`, isolated XDG directories:
  `squeezeclip optimize ... --max-dimension 400 --target-size 40KB --json`
  exited **0**; 328,390 bytes became 32,572 bytes at
  `photo.optimized.jpg`; `target_met=true`; the source SHA-256, size, and mtime
  were unchanged; no `.squeezeclip-*` files remained.
- `desktop-file-validate`: **exit 0**, no diagnostics.
- `appstreamcli validate --no-net`: **exit 0**, "Validation was successful".
- Isolated `HOME`/`XDG` run of `./install.sh`, launcher `--version`, and
  `./install.sh --uninstall`: **exit 0**; launcher reported
  `squeezeclip 0.1.0`.

### Package build/install results (2026-12-18)

- `packaging/build-rpm.sh`: built
  `dist/squeezeclip-0.1.0-1.fc45.noarch.rpm`; `rpm -qp --recommends` reports
  `ImageMagick`, `ffmpeg-free`, `ghostscript`.
- Rootless Podman `registry.fedoraproject.org/fedora:45` install of that RPM:
  **exit 0**; `squeezeclip --version` printed `squeezeclip 0.1.0`; the package
  import, launcher, desktop entry, metainfo, icon, and license were present.
- `packaging/build-deb.sh`: built `dist/squeezeclip_0.1.0_all.deb` with
  `Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1` and
  `Recommends: imagemagick, ffmpeg, ghostscript`.
- Rootless Podman `docker.io/library/ubuntu:26.04` install of that DEB:
  **exit 0**; `squeezeclip --version` printed `squeezeclip 0.1.0`; `dpkg-query`
  reported `squeezeclip 0.1.0`.
- `./build-flatpak.sh`: built `dist/squeezeclip-0.1.0.flatpak` (45,340 bytes)
  and the unsigned `dist/flatpak-repo` using `org.gnome.Platform`/Sdk 51.
- `flatpak install --user` of the bundle, `flatpak run
  org.squeezeclip.SqueezeClip --version`, then `flatpak uninstall`: **exit 0**;
  the run printed `squeezeclip 0.1.0`; uninstall completed cleanly.
- Flatpak host-engine check: with the bundle installed, a generated JPEG under
  `/home` was optimized through `flatpak-spawn --host` ImageMagick, exiting
  **0**; 91,770 bytes became 9,516 bytes, and the source stayed untouched.

## Limitations

- **No automatic clipboard monitoring and no Clop clipboard parity.** On
  GNOME 51/Mutter, `wl-paste --watch` fails with "Watch mode requires a
  compositor that supports the data-control protocol". SqueezeClip does not
  retry that broken watcher, does not use a shell-extension workaround, and
  does not promise Clop-style capture. The one-shot clipboard popup fallback
  was not used because it can have focus/hang issues. Copy result is a
  user-initiated file URI/path copy only.
- Target sizes are best effort. Video is one-pass with at most one retry;
  PDF presets are discrete; image searches are bounded. A target never forces
  truncation or a larger output.
- AVIF is not promised. It appears only when `magick -list format` reports a
  writable AVIF delegate. The build used for the recorded tests has none.
- Audio-only optimization is out of scope. Files without a video stream are
  rejected cleanly.
- Animated/multi-frame images are rejected rather than silently flattened to
  one frame. Corrupt or encrypted PDFs are rejected with an error.
- The Flatpak needs ImageMagick/ffmpeg/Ghostscript installed on the **host**;
  it does not bundle them. Host execution depends on
  `flatpak-spawn --host` and `--talk-name=org.freedesktop.Flatpak`.
  `--filesystem=host` covers user files, but the sandbox has its own `/tmp`;
  a file that exists only in the host's `/tmp` is not visible unless the
  Flatpak is also granted host temp access. Files under `/home` work.
- The local Flatpak repository and bundle are unsigned. No GitHub Pages
  repository, signed ref, or GitHub release is created from this checkout;
  publishing is a separate release step.
- The Xvfb smoke test exercises X11 only. It does not validate Wayland
  clipboard behavior or Wayland drag-and-drop.
- The history UI is local to this app. It does not integrate with GNOME Shell
  or provide a background service when the window is closed.

## Inspiration

SqueezeClip is inspired by [Clop](https://lowtechguys.com/clop/) on macOS,
which popularized automatic clipboard/drop media optimization. This project
borrows the broad "make media smaller with little effort" idea but implements
only the drop zone, CLI, and optional watched folder on Fedora/GNOME. It does
not claim Clop's clipboard automation or feature parity.