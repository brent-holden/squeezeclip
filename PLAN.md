# SqueezeClip implementation plan

## Problem and evidence

Clop's defining workflow is automatic optimization of copied/dropped media, not merely another
image converter. Fedora has good manual tools (OptiImage, Converseen, Constrict, PDF Tricks), but
no integrated clipboard/drop/watch pipeline with shared image/video/PDF size controls. SqueezeClip
will provide that missing workflow using Fedora's existing command-line engines.

## Scope

- **Images:** JPEG, PNG, WebP; optional WebP/AVIF conversion when the installed ImageMagick
  supports it; resize, quality, metadata stripping, target-size search.
- **Video:** MP4/WebM/MOV input; H.264 MP4 output, scale/CRF controls, optional target-size
  bitrate calculation using ffprobe. Audio-only optimization is explicitly out of scope.
- **PDF:** Ghostscript pdfwrite with screen/ebook/printer presets and optional target-size attempt.
- Clipboard monitoring on Wayland via `wl-paste`; a drop zone; optional Gio file-monitor watched
  folder. Output goes to a user-selected directory and defaults to `~/Optimized`.
- A history window with before/after sizes, status/errors, copy-result, and open-output-folder.
- CLI: `squeezeclip optimize FILE... [--max-dimension N] [--quality N] [--target-size SIZE]
  [--output-dir DIR] [--json]` and `squeezeclip watch [--once]`.

## Safety and behavior

- Never overwrite originals. Output names use `.optimized` or a numeric suffix and are created
  atomically from a temporary file in the destination directory.
- Never write an output larger than the input unless the user explicitly requests conversion;
  retain the smallest successful candidate.
- Clipboard images become new files; they are not written back over another application's data.
  File copies are treated as references, not permission to modify the source.
- Watched folders ignore their own output directory and names matching `*.optimized.*`.
- Detect `wl-paste`, ImageMagick (`magick`), `ffmpeg`, `ffprobe`, and `gs`; show actionable
  missing-dependency messages. Starting the UI must not require every optional engine.
- All subprocesses use argument arrays, timeouts, cancellation, and no `shell=True`.

## Architecture

- `engines.py`: capability detection, command construction, target-size parsing, and process
  execution behind a testable interface.
- `pipeline.py`: media-type detection, output naming, candidate selection, size policy, and
  atomic publication.
- `clipboard.py`: wl-clipboard polling/watch adapter with content hashing and feedback-loop
  prevention.
- `watcher.py`: Gio file monitor and output-loop suppression.
- `window.py` / `application.py`: GTK4/libadwaita UI, settings, history, drop target, and CLI.
- `data/`: desktop entry, AppStream metainfo, SVG icon.

## Verification

- Unit tests with a fake runner: command arguments, timeout/error propagation, target-size parser,
  output collision handling, no-larger-output selection, watched-output suppression.
- Real image integration test using ImageMagick on a generated temporary image.
- Optional real ffmpeg/Ghostscript smoke tests that skip cleanly when an engine is unavailable.
- CLI integration test in an isolated XDG/output directory proving originals remain unchanged.
- GTK smoke test under Xvfb and validation of desktop/AppStream metadata.

## Binding review addendum

The independent review in `PLAN_REVIEW.md` returned **REVISE** after testing the actual engines.
The following decisions are now binding and override conflicting earlier wording:

1. **Clipboard scope:** GNOME 51/Mutter does not expose the data-control protocol required by
   `wl-paste --watch`. V1 therefore has **no automatic clipboard monitor**. Its dependable core is
   the drop zone, CLI, and optional watched folder. A user-initiated clipboard action may be
   added only if a bounded one-shot prototype works without hanging; it must be labeled
   experimental. The UI and README must not promise Clop-style automatic clipboard capture.
2. **Target-size contract:** `KB`/`MB` are decimal and `KiB`/`MiB` binary; reject invalid,
   zero, negative, and unreasonably small targets. Targets are **best effort**, not guarantees.
   Image search is bounded in quality and then dimensions, with a documented attempt limit.
   Video uses one-pass H.264 with a duration/audio/overhead-aware bitrate and at most one bounded
   retry. PDF tries a fixed set of Ghostscript presets. Results report `target_met` and a reason;
   never use ffmpeg `-fs` to truncate output.
3. **Publication policy:** default mode publishes only a strictly smaller valid candidate;
   otherwise it returns `skipped_larger`. Explicit format conversion may publish a larger file
   and is the only override of that rule. Reserve final names atomically without replacement
   (for example hard-link the completed temp to the final name, failing on `EEXIST`, then unlink
   the temp). Use `stem.optimized.ext`, `stem.optimized-2.ext`, and `.squeezeclip-*` temps; all
   generated/temp names and the canonical output directory are watcher-suppressed.
4. **Engine hardening:** absolute paths and argv arrays only; no shell. Use process groups and
   cleanup on timeout/cancel. Set ImageMagick resource limits, handle orientation/ICC/alpha and
   reject animated inputs; do not send PDF through ImageMagick. Detect `libx264` (or use a
   compatible fallback), AAC audio, `yuv420p`, even dimensions, rotation, and missing video.
   Ghostscript uses `-dNOPAUSE -dBATCH -dSAFER`; validate outputs by probing/reopening.
5. **Watcher and CLI:** wait for `CHANGES_DONE_HINT` plus stable size/mtime, ignore directories,
   non-regular files, symlinks, and generated outputs. CLI modules must not import GTK or need a
   display. Define stable exit codes for success, partial failure, skipped-larger, target-not-met,
   missing dependency, and invalid arguments; JSON includes per-file status/bytes/path/
   `target_met`/error.
6. **Scope and verification:** native/RPM first, no Flatpak. Detect AVIF rather than promising
   it. Add the review's no-clobber, watcher-loop, target-miss, corrupt-media, filename-injection,
   timeout, and no-display tests. Xvfb is only an X11 UI smoke test with isolated XDG/D-Bus
   state; it is not evidence of Wayland clipboard or drag-and-drop behavior.
