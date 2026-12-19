# SqueezeClip plan review

**Verdict: REVISE**

Reviewed against Fedora 45, GNOME Shell/Mutter 51.2, Wayland, with the installed engines. The ImageMagick, ffmpeg, and Ghostscript portions are feasible, and the subprocess/atomic-output direction is sound. However, the clipboard-monitoring premise does not work on this target, and target-size/output semantics need to be made precise before implementation.

## Verified environment findings

- `wl-paste --watch` **fails on this GNOME Wayland session**: `Watch mode requires a compositor that supports the data-control protocol` (exit 1). wl-clipboard 2.3.0 supports both `zwlr_data_control_manager_v1` and `ext_data_control_manager_v1`; Mutter 51.2 exposes neither. One-shot `wl-paste --list-types` works through wl-clipboard's popup fallback, but that fallback cannot provide background monitoring.
- ImageMagick 7.1.2 provides `magick`; JPEG/PNG/WebP work. **AVIF is not available** in this build (`magick -list format` has no AVIF and a test encode fails with `no encode delegate`).
- ffmpeg-free 9.0.3 provides `libx264`, `libopenh264`, AAC, and the needed scaling/encoding path. A generated 2-second H.264/AAC test encoded successfully.
- Ghostscript 10.07.1 `pdfwrite` works, including paths with spaces. On a small test PDF, every preset made the file larger (3026 bytes input; 3061-7832 bytes output), so discrete presets and no-larger-output selection matter.
- A simple video bitrate calculation targeting 100 KiB produced **106,585 bytes**, demonstrating that duration/audio-bitrate math alone does not guarantee a target.
- GTK4, libadwaita, PyGObject, Xvfb, and `xvfb-run` are installed.

## Prioritized checklist

### P0 — resolve before implementation

- [ ] **Replace or explicitly rescope automatic clipboard monitoring.** Do not build v1 on `wl-paste --watch`; it cannot work on GNOME 51/Mutter as installed. Choose one:
  - **Achievable v1:** remove background clipboard monitoring; keep the drop zone, watched folder, CLI, and a user-initiated "optimize clipboard now" action (prototype the one-shot path first; wl-clipboard's popup fallback can have focus/hang issues). Update the product description so it does not promise Clop-style automatic clipboard optimization.
  - **If automatic clipboard is non-negotiable:** require a separate validated design, such as a GNOME Shell extension or an X11/XWayland/XFixes helper, with its own lifecycle, security, packaging, and test costs. This is not a small `clipboard.py` adapter and should not be assumed feasible without a prototype.
  In either case, detect unavailable monitoring at runtime and show a clear degraded state rather than retrying a failing watcher forever.

- [ ] **Specify target-size as a bounded, best-effort contract per media type.** The current words "search"/"attempt" do not define success.
  - Define `SIZE` parsing and units (`KB` vs `KiB`, `MB` vs `MiB`), rejection of zero/negative/garbage values, and whether targets below a documented minimum are rejected.
  - Images: define the search space (quality only, or quality plus dimension reduction), min/max quality, maximum encode attempts, and behavior for PNG/lossless inputs. Use a bounded search; quality/size is not perfectly monotonic across formats.
  - Video: compute total bit budget from duration, subtract an explicitly chosen audio bitrate and a container-overhead margin. State whether one-pass or two-pass is used. One-pass can miss; either do a bounded retry at a lower bitrate or report `target_met=false`. Never use `-fs` to force a size, because truncation is not a successful optimization.
  - PDF: Ghostscript presets are discrete, not a continuous size control. Run only a bounded set of allowed presets/settings and select the smallest; report when none meets the target.
  - Define whether a smallest-but-over-target candidate is still published, and expose `target_met` plus a reason in CLI JSON/history. Do not report "success" solely because an encoder exited 0.

- [ ] **Fix atomic publication so it cannot overwrite an existing destination.** "Temporary file plus atomic rename" is not sufficient: `os.replace()`/`os.rename()` atomically replace an existing name. Reserve the final name with an atomic no-replace operation (for example `os.link(temp, final)`, which fails with `EEXIST`, then unlink the temp; or `renameat2(RENAME_NOREPLACE)`), with numeric-suffix retry. Create the temp with `mkstemp` in the destination directory. Test that an existing destination and a competing writer are never clobbered.

- [ ] **Make every generated name suppressible by the watcher.** A fallback such as `foo.1.jpg` does not match `*.optimized.*`. Use one scheme such as `stem.optimized.ext`, `stem.optimized-2.ext`, and hidden temp names such as `.squeezeclip-*`; ignore the canonical output directory, all final names, and all temp names. Cover the case where the output directory is the watched directory or lies inside it, including outputs created by other concurrent jobs.

### P1 — required for a correct v1

- [ ] **Remove ambiguity in the size/conversion policy.** Add an explicit conversion request (for example `--format {jpeg,png,webp,avif}` and the corresponding UI setting), or drop format conversion from v1. Define: default mode publishes only a strictly smaller candidate; if all candidates are larger, publish nothing and return `skipped_larger`; explicit conversion may publish a larger result but still chooses the smallest candidate; state whether `--target-size` can ever override the no-larger rule. Define the same behavior for PDFs/videos and for an output that already exists from an earlier run.

- [ ] **Harden each engine invocation.**
  - Use absolute input/output paths and argument arrays throughout. This avoids option/filename injection for names beginning with `-` (also use `-nostdin` for ffmpeg and `-dNOPAUSE -dBATCH -dSAFER` for Ghostscript). Kill the whole process group on timeout/cancel and remove partial temps.
  - ImageMagick: set explicit memory/map/disk/area/time limits rather than relying on host defaults; handle `-auto-orient`; preserve or correctly convert the ICC profile before `-strip`; define animated PNG/WebP/multi-frame behavior (reject or explicitly select a frame); detect AVIF at runtime and hide it when unavailable. Do not route PDFs through ImageMagick.
  - ffmpeg: detect `libx264` rather than assuming it; if falling back to `libopenh264`, do not pass CRF options it does not support. Define audio behavior (for example, AAC at a fixed bitrate; do not silently use `-c:a copy` while assuming its size). Force compatible H.264 output (`yuv420p`, even dimensions), account for rotation metadata when applying `--max-dimension`, and reject files with no video stream. Defer two-pass encoding unless a strict target requirement justifies its complexity.
  - Ghostscript: handle encrypted, corrupt, and non-PDF input cleanly; validate the output by reopening/probing it, not only by exit status. Keep `-dSAFER` explicit.

- [ ] **Define watcher completion and file-identity rules.** Gio monitors emit repeated events and can observe partially written files. Wait for `CHANGES_DONE_HINT` and/or debounce plus stable size/mtime, ignore directories and non-regular files, and define symlink behavior. Canonicalize the watched/output paths so `..`, symlinked output directories, and output-dir creation cannot cause loops. Add a test where a file is copied slowly into the watched folder.

- [ ] **Complete the clipboard contract if any clipboard feature remains.** Specify MIME selection (`image/png`, JPEG/WebP where offered, `text/uri-list`, and GNOME Files' `x-special/gnome-copied-files`), URI decoding and local-file-only checks, multiple files, empty/cleared clipboard, sensitive content, and very large payloads. For copy-result, use a testable self-suppression mechanism (expected content hash/URI with a short TTL); do not persist clipboard contents in history. Define watcher restart/backoff on exit and session lock. Add tests proving a copied result is not re-ingested.

- [ ] **Define the CLI and JSON contract.** Document exit codes for success, partial failure, skipped-larger, target-not-met, missing dependency, and invalid arguments. Include per-file status, input/output bytes, output path, `target_met`, and error text in `--json`. Clarify `watch --once` (optimize current clipboard once versus wait for one event). `--max-dimension` should mean longest edge and must not upscale. CLI commands must not import GTK or require `DISPLAY`/`WAYLAND_DISPLAY`; the UI must start with any optional engine missing.

- [ ] **Expand tests around the risky behavior.** Add:
  - no-clobber publication with pre-existing output and a simulated competing writer;
  - output-dir-inside-watched-dir, temp-file suppression, numeric-suffix suppression, and source-unchanged checks (hash, size, mtime);
  - target parser units/invalid input, unreachable image/PDF targets, video target miss, and all-candidates-larger behavior;
  - odd dimensions, rotation metadata, alpha-to-JPEG, animated image rejection, corrupt/encrypted PDF, no-audio/odd-size video, and filenames with spaces/leading dashes;
  - timeout/cancellation cleanup and concurrent jobs using distinct temp files;
  - CLI with a minimal `PATH` proving missing optional engines produce actionable errors and the UI still starts;
  - CLI with no display. Generate small media fixtures in the test rather than committing large binaries.

### P2 — keep scope controlled

- [ ] **Package native/RPM first.** Do not add Flatpak in v1: sandbox/portal behavior for clipboard access, arbitrary watched folders, and external engine binaries adds separate constraints. Document required versus optional Fedora packages and use capability detection for features such as AVIF.

- [ ] **Make the UI test honest about coverage.** `xvfb-run` exercises the X11 backend only; it does not validate Wayland clipboard behavior or Wayland drag-and-drop. Run GTK smoke tests with an isolated XDG runtime/config/data/output directory and a D-Bus session, and keep headless/no-display tests separate. Validate metadata with `desktop-file-validate` and `appstreamcli validate` (skip with a clear reason if the tools are absent).

## Scope recommendation

Keep the v1 core as: drop zone + CLI + optional Gio watched folder, ImageMagick image optimization, one-pass H.264 video optimization with best-effort targets, and bounded Ghostscript preset selection. Defer automatic clipboard monitoring, AVIF-specific UI, strict video size guarantees, and two-pass encoding until the P0 design questions are resolved. With those changes, the remaining plan is achievable and testable.