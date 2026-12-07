"""
Screenshots of a screen, attached to a requirement as extra input for the AI: checked
here (PNG or JPEG, size, count) before they are sent as images, and whether the chosen
provider and model can read images at all.
"""
from __future__ import annotations

import base64
import re

MAX_SCREENSHOTS = 5
# The Claude API takes up to 10 MB per image once base64-encoded (a third bigger), so 5 MB
# of file stays under it with room to spare.
MAX_SCREENSHOT_BYTES = 5 * 1024 * 1024
# All of them together: sent as base64 (a third bigger), they must still fit in one request
# on the smaller request limits some providers and cloud platforms set.
MAX_TOTAL_SCREENSHOT_BYTES = 15 * 1024 * 1024

_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
)

# Models known to read text only. Every other Claude and Gemini model reads images; for an
# OpenAI model not listed here, or a model on another server, the app can't tell.
_TEXT_ONLY_MODELS = {
    "anthropic": re.compile(r"^claude-(instant|1|2)(\b|[.-])", re.IGNORECASE),
    "openai": re.compile(
        r"^(gpt-3\.5|gpt-4(-\d{4})?$|gpt-4-32k|o1-mini|o3-mini|babbage|davinci)",
        re.IGNORECASE,
    ),
}


class ScreenshotError(ValueError):
    """A screenshot that can't be sent; the message says why, for the UI."""


def media_type(data: bytes) -> str | None:
    """"image/png" or "image/jpeg" from the file's first bytes; None for anything else."""
    for signature, kind in _SIGNATURES:
        if data.startswith(signature):
            return kind
    return None


def read_screenshots(uploaded_files) -> list[dict]:
    """
    [{"name", "media_type", "data"}] from uploaded files (objects with `.name` and
    `.getvalue()`). Raises ScreenshotError for too many files, a file that is too big or
    empty, too many megabytes together, or one that is not really a PNG or JPEG (the extension alone is not trusted).
    """
    files = list(uploaded_files or [])
    if len(files) > MAX_SCREENSHOTS:
        raise ScreenshotError(
            f"{len(files)} screenshots are attached; attach at most {MAX_SCREENSHOTS}."
        )
    screenshots = []
    total = 0
    for uploaded in files:
        data = uploaded.getvalue()
        if not data:
            raise ScreenshotError(f"{uploaded.name} is empty.")
        if len(data) > MAX_SCREENSHOT_BYTES:
            raise ScreenshotError(
                f"{uploaded.name} is {len(data) / 1024 / 1024:.1f} MB; a screenshot can be at "
                f"most {MAX_SCREENSHOT_BYTES // 1024 // 1024} MB. Crop it or save it as JPEG."
            )
        total += len(data)
        if total > MAX_TOTAL_SCREENSHOT_BYTES:
            raise ScreenshotError(
                f"The screenshots are {sum(len(f.getvalue()) for f in files) / 1024 / 1024:.1f} MB "
                f"together; send at most {MAX_TOTAL_SCREENSHOT_BYTES // 1024 // 1024} MB per run. "
                "Attach fewer, crop them or save them as JPEG."
            )
        kind = media_type(data)
        if kind is None:
            raise ScreenshotError(f"{uploaded.name} is not a PNG or JPEG image.")
        screenshots.append({"name": uploaded.name, "media_type": kind, "data": data})
    return screenshots


def vision_support(provider_id: str, model: str) -> bool | None:
    """True when the model reads images, False when it is known not to, None when unknown."""
    text_only = _TEXT_ONLY_MODELS.get(provider_id)
    if text_only is not None and text_only.search(str(model or "").strip()):
        return False
    if provider_id in ("anthropic", "gemini"):
        return True
    return None


def as_base64(screenshot: dict) -> str:
    return base64.b64encode(screenshot["data"]).decode("ascii")
