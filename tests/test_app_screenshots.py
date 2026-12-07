"""Screenshots attached to a pasted requirement in app.py (Streamlit AppTest, AI mocked)."""
import io
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from streamlit.testing.v1 import AppTest

from core.ai_client import AIClient
from tests.test_app import FAKE_RESULT

APP_PATH = Path(__file__).parent.parent / "app.py"
REQUIREMENT = "As a user, I want to log in with OTP"


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _app(monkeypatch) -> AppTest:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    at = AppTest.from_file(str(APP_PATH))
    at.run(timeout=30)
    at.text_area[0].set_value(REQUIREMENT).run(timeout=30)
    return at


def _generate(at: AppTest):
    with patch.object(AIClient, "generate_test_cases", return_value=FAKE_RESULT) as mocked:
        at.button(key="generate_btn").click().run(timeout=30)
    return mocked


def test_attached_screenshots_go_to_the_ai_with_the_requirement(monkeypatch):
    at = _app(monkeypatch)
    png = _png()
    uploader = at.file_uploader(key="requirement_screenshots")
    uploader.upload("login.png", png, "image/png")
    uploader.upload("error.png", png, "image/png").run(timeout=30)

    mocked = _generate(at)

    assert not at.exception
    assert mocked.call_args.args[1] == REQUIREMENT
    images = mocked.call_args.kwargs["images"]
    assert [(image["name"], image["media_type"]) for image in images] == [
        ("login.png", "image/png"),
        ("error.png", "image/png"),
    ]
    assert images[0]["data"] == png
    assert at.session_state["last_result"]["summary"]["total"] == 1
    # The history keeps the requirement, never the image bytes.
    assert "images" not in at.session_state["history"][-1]
    assert png not in repr(at.session_state["history"][-1]).encode()


def test_without_screenshots_the_call_has_no_images(monkeypatch):
    at = _app(monkeypatch)

    mocked = _generate(at)

    assert not at.exception
    assert "images" not in mocked.call_args.kwargs


def test_a_png_that_cannot_be_decoded_does_not_break_the_page(monkeypatch):
    at = _app(monkeypatch)
    broken = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    at.file_uploader(key="requirement_screenshots").upload("broken.png", broken, "image/png").run(
        timeout=30
    )

    mocked = _generate(at)

    assert not at.exception
    assert mocked.call_args.kwargs["images"][0]["name"] == "broken.png"


def test_a_file_that_is_not_an_image_is_refused_before_any_ai_call(monkeypatch):
    at = _app(monkeypatch)
    at.file_uploader(key="requirement_screenshots").upload(
        "fake.png", b"just some text", "image/png"
    ).run(timeout=30)
    assert any("fake.png is not a PNG or JPEG image." in error.value for error in at.error)

    mocked = _generate(at)

    assert not at.exception
    mocked.assert_not_called()
    assert any("Fix or remove the screenshots" in warning.value for warning in at.warning)
    assert "last_result" not in at.session_state
