"""The "From an issue" tab of app.py (Streamlit AppTest; the issue fetch and the AI are mocked)."""
from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from core.ai_client import AIClient
from core.issue_source import IssueSourceError
from tests.test_app import FAKE_RESULT

APP_PATH = Path(__file__).parent.parent / "app.py"
TOKEN = "secret-token-123"
ISSUE = {
    "tracker": "jira",
    "id": "SHOP-42",
    "url": "https://acme.atlassian.net/browse/SHOP-42",
    "title": "Log in with OTP",
    "text": "SHOP-42: Log in with OTP\nSource: https://acme.atlassian.net/browse/SHOP-42\n\n"
    "As a user, I want to log in with my phone number and an OTP.",
}


@pytest.fixture(autouse=True)
def no_tracker_settings(monkeypatch):
    """The machine's own tracker settings must not leak into these tests."""
    for name in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")


def _field(at: AppTest, label: str):
    return next(widget for widget in at.text_input if widget.label == label)


def _fetch(at: AppTest, reference: str, fetch, **fields):
    at.text_input(key="issue_reference").set_value(reference)
    for label, value in fields.items():
        _field(at, label).set_value(value)
    with patch("core.issue_source.fetch_issue", side_effect=fetch) as mocked:
        at.button(key="fetch_issue_btn").click().run(timeout=30)
    return mocked


def _app() -> AppTest:
    at = AppTest.from_file(str(APP_PATH))
    at.run(timeout=30)
    return at


def test_an_issue_is_fetched_then_generated_and_keeps_its_id(isolated_history_dir):
    at = _app()
    fetch = _fetch(
        at,
        "SHOP-42",
        lambda *args, **kwargs: dict(ISSUE),
        **{
            "Jira site address": "https://acme.atlassian.net",
            "Jira e-mail (Jira Cloud)": "me@acme.com",
            "Jira API token or personal access token": TOKEN,
        },
    )
    assert not at.exception
    assert fetch.call_args.args == ("SHOP-42",)
    assert fetch.call_args.kwargs == {
        "jira_site": "https://acme.atlassian.net",
        "jira_email": "me@acme.com",
        "jira_token": TOKEN,
        "github_token": "",
    }
    assert at.text_area(key="issue_requirement_text").value == ISSUE["text"]

    with patch.object(AIClient, "generate_test_cases", return_value=FAKE_RESULT) as generate:
        at.button(key="generate_issue_btn").click().run(timeout=30)

    assert not at.exception
    assert generate.call_args.args[1] == ISSUE["text"]
    result = at.session_state["last_result"]
    assert result["requirement_source"] == {
        "tracker": "jira",
        "id": "SHOP-42",
        "url": "https://acme.atlassian.net/browse/SHOP-42",
        "title": "Log in with OTP",
    }
    entry = at.session_state["history"][-1]
    assert entry["kind"] == "Issue"
    assert entry["requirement_excerpt"].startswith("SHOP-42: Log in with OTP")
    assert any(
        "Requirement from **[SHOP-42](https://acme.atlassian.net/browse/SHOP-42)**" in item.value
        for item in at.markdown
    )

    # The token stays out of everything that is kept: the result, the history and its files.
    assert TOKEN not in repr(result) and TOKEN not in repr(entry)
    saved = [path.read_text(encoding="utf-8") for path in isolated_history_dir.glob("*.json")]
    assert saved and all(TOKEN not in text for text in saved)


def test_the_issue_id_comes_back_with_a_restored_run():
    at = _app()
    _fetch(at, "acme/shop#7", lambda *args, **kwargs: dict(ISSUE))
    with patch.object(AIClient, "generate_test_cases", return_value=FAKE_RESULT):
        at.button(key="generate_issue_btn").click().run(timeout=30)
        issue_entry = at.session_state["history"][-1]
        at.text_area[0].set_value("As a user, I want to log out").run(timeout=30)
        at.button(key="generate_btn").click().run(timeout=30)
    assert "requirement_source" not in at.session_state["last_result"]
    assert not any("Requirement from" in item.value for item in at.markdown)

    at.button(key=f"restore_history_{issue_entry['id']}").click().run(timeout=30)

    assert not at.exception
    assert at.session_state["last_result"]["requirement_source"]["id"] == "SHOP-42"
    assert any("Requirement from **[SHOP-42]" in item.value for item in at.markdown)


def test_the_requirement_from_the_issue_can_be_edited_before_generating():
    at = _app()
    _fetch(at, "acme/shop#7", lambda *args, **kwargs: dict(ISSUE))
    at.text_area(key="issue_requirement_text").set_value("SHOP-42: shorter text").run(timeout=30)
    with patch.object(AIClient, "generate_test_cases", return_value=FAKE_RESULT) as generate:
        at.button(key="generate_issue_btn").click().run(timeout=30)
    assert generate.call_args.args[1] == "SHOP-42: shorter text"
    assert at.session_state["last_result"]["requirement_source"]["id"] == "SHOP-42"


def test_a_fetch_error_is_shown_and_nothing_is_generated():
    at = _app()
    error = IssueSourceError("GitHub issue acme/shop#7 was not found.")
    _fetch(at, "acme/shop#7", error)
    assert not at.exception
    assert any("acme/shop#7 was not found" in item.value for item in at.error)
    assert at.button(key="generate_issue_btn").disabled
    assert "last_result" not in at.session_state


def test_tokens_from_the_environment_are_used_when_the_fields_are_blank(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    at = _app()
    fetch = _fetch(at, "acme/shop#7", lambda *args, **kwargs: dict(ISSUE))
    assert fetch.call_args.kwargs["github_token"] == TOKEN
    assert fetch.call_args.kwargs["jira_site"] == "https://acme.atlassian.net"


def test_a_too_long_issue_is_refused_like_pasted_text():
    at = _app()
    long_issue = dict(ISSUE, text="x" * 40001)
    _fetch(at, "SHOP-42", lambda *args, **kwargs: long_issue,
           **{"Jira site address": "https://acme.atlassian.net"})
    with patch.object(AIClient, "generate_test_cases", return_value=FAKE_RESULT) as generate:
        at.button(key="generate_issue_btn").click().run(timeout=30)
    assert not generate.called
    assert any("too long" in item.value for item in at.error)
