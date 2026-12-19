import pytest

from squeezeclip.targets import (
    MIN_TARGET_BYTES,
    TargetSizeError,
    format_bytes,
    parse_target_size,
)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("100KB", 100_000),
        ("100KiB", 102_400),
        ("1.5MB", 1_500_000),
        ("2MiB", 2 * 1024 * 1024),
        ("1GB", 1_000_000_000),
        ("1GiB", 1024**3),
        ("1024", 1024),
        ("2kb", 2000),
        ("  3 MiB  ", 3 * 1024 * 1024),
    ],
)
def test_parse_units(text, expected):
    assert parse_target_size(text) == expected


@pytest.mark.parametrize(
    "text",
    ["", "   ", "0", "0KB", "-5MB", "+5MB", "abc", "1XB", "500B", "0.5KB", "1.2.3MB"],
)
def test_reject_invalid(text):
    with pytest.raises(TargetSizeError):
        parse_target_size(text)


def test_minimum_is_documented():
    assert MIN_TARGET_BYTES == 1024
    assert parse_target_size("1KiB") == 1024


def test_format_bytes():
    assert format_bytes(500) == "500 B"
    assert format_bytes(1500) == "1.5 KB"
    assert format_bytes(2_500_000) == "2.5 MB"
    assert format_bytes(None) == "unknown"