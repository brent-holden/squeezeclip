from __future__ import annotations

import os

from squeezeclip.watcher import FolderWatcher, StabilityTracker, file_signature


def test_stability_tracker_counts_consecutive_identical_signatures():
    tracker = StabilityTracker()
    assert tracker.observe("a", (10, 1)) == 1
    assert tracker.observe("a", (10, 1)) == 2
    assert tracker.observe("a", (11, 2)) == 1  # still being written
    assert tracker.observe("a", (11, 2)) == 2
    assert tracker.observe("a", None) == 0
    assert tracker.observe("a", (11, 2)) == 1


def test_file_signature_rejects_directories_and_symlinks(tmp_path):
    regular = tmp_path / "file.jpg"
    regular.write_bytes(b"abc")
    directory = tmp_path / "dir"
    directory.mkdir()
    link = tmp_path / "link.jpg"
    link.symlink_to(regular)

    assert file_signature(str(regular)) == (3, regular.stat().st_mtime_ns)
    assert file_signature(str(directory)) is None
    assert file_signature(str(link)) is None
    assert file_signature(str(tmp_path / "missing")) is None


def make_watcher(tmp_path, callback):
    watch = tmp_path / "watch"
    out = watch / "out"
    out.mkdir(parents=True)
    watcher = FolderWatcher(str(watch), str(out), callback)
    watcher._schedule = lambda path: None  # deterministic: no GLib timers
    return watcher, watch, out


def test_watcher_waits_for_stable_file_before_callback(tmp_path):
    calls = []
    watcher, watch, _out = make_watcher(tmp_path, calls.append)
    path = watch / "new.jpg"
    path.write_bytes(b"partial")
    watcher._timers[str(path)] = 1

    # No CHANGES_DONE_HINT: require four identical observations.
    for expected in (1, 2, 3):
        assert watcher._check_stable(str(path)) is False
        assert calls == []
    assert watcher._check_stable(str(path)) is False
    assert calls == [str(path)]


def test_watcher_uses_changes_done_hint_for_faster_callback(tmp_path):
    calls = []
    watcher, watch, _out = make_watcher(tmp_path, calls.append)
    path = watch / "new.jpg"
    path.write_bytes(b"complete")
    watcher._done_hints.add(str(path))
    watcher._timers[str(path)] = 1

    assert watcher._check_stable(str(path)) is False
    assert calls == []
    assert watcher._check_stable(str(path)) is False
    assert calls == [str(path)]


def test_watcher_slow_copy_does_not_fire_until_complete(tmp_path):
    calls = []
    watcher, watch, _out = make_watcher(tmp_path, calls.append)
    path = watch / "slow.jpg"
    path.write_bytes(b"part1")
    watcher._timers[str(path)] = 1

    assert watcher._check_stable(str(path)) is False
    path.write_bytes(b"part1-part2")
    os.utime(path, None)
    assert watcher._check_stable(str(path)) is False
    assert calls == []
    # File is now complete; stable observations accumulate.
    for _ in range(3):
        watcher._check_stable(str(path))
    assert calls == [str(path)]


def test_watcher_suppresses_outputs_inside_watched_dir(tmp_path):
    calls = []
    watcher, _watch, out = make_watcher(tmp_path, calls.append)
    output_file = out / "new.optimized.jpg"
    output_file.write_bytes(b"optimized")
    temp_file = out / ".squeezeclip-temp.jpg"
    temp_file.write_bytes(b"temp")

    assert watcher._check_stable(str(output_file)) is False
    assert watcher._check_stable(str(temp_file)) is False
    assert calls == []