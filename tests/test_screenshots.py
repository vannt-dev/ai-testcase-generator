"""Tests for core/screenshots.py: checking screenshots and which models read images."""
from types import SimpleNamespace

import pytest

from core.screenshots import (
    MAX_SCREENSHOT_BYTES,
    MAX_SCREENSHOTS,
    MAX_TOTAL_SCREENSHOT_BYTES,
    ScreenshotError,
    as_base64,
    read_screenshots,
    vision_support,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16


def _file(name: str, data: bytes):
    return SimpleNamespace(name=name, getvalue=lambda: data)


def test_png_and_jpeg_are_read_by_their_content():
    shots = read_screenshots([_file("login.png", PNG), _file("error.JPG", JPEG)])

    assert [(shot["name"], shot["media_type"]) for shot in shots] == [
        ("login.png", "image/png"),
        ("error.JPG", "image/jpeg"),
    ]
    assert shots[0]["data"] == PNG
    assert as_base64(shots[0]) == "iVBORw0KGgoAAAAAAAAAAAAAAAAAAAAA"


def test_no_files_is_no_screenshots():
    assert read_screenshots(None) == []
    assert read_screenshots([]) == []


def test_screenshots_too_big_together_are_refused():
    each = PNG + b"\x00" * (MAX_TOTAL_SCREENSHOT_BYTES // 4)
    files = [_file(f"{n}.png", each) for n in range(4)]

    with pytest.raises(ScreenshotError, match="together"):
        read_screenshots(files)
    assert len(read_screenshots(files[:3])) == 3


@pytest.mark.parametrize(
    "files, message",
    [
        ([_file("x.png", b"GIF89a....")], "not a PNG or JPEG"),
        ([_file("x.png", b"")], "empty"),
        ([_file("big.png", PNG + b"\x00" * MAX_SCREENSHOT_BYTES)], "at most 5 MB"),
        ([_file(f"{n}.png", PNG) for n in range(MAX_SCREENSHOTS + 1)], "at most 5"),
    ],
)
def test_files_that_cannot_be_sent_are_refused_with_a_reason(files, message):
    with pytest.raises(ScreenshotError, match=message):
        read_screenshots(files)


@pytest.mark.parametrize(
    "provider, model, expected",
    [
        ("anthropic", "claude-sonnet-5", True),
        ("anthropic", "claude-2.1", False),
        ("anthropic", "claude-instant-1.2", False),
        ("gemini", "gemini-2.5-flash", True),
        ("openai", "gpt-5", None),
        ("openai", "gpt-4o-mini", None),
        ("openai", "gpt-3.5-turbo", False),
        ("openai", "gpt-4", False),
        ("openai", "o3-mini", False),
        ("compatible", "llama3.1", None),
    ],
)
def test_vision_support_is_known_only_where_it_can_be(provider, model, expected):
    assert vision_support(provider, model) is expected
