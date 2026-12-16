"""Reading a requirement from a Jira or GitHub issue (HTTP is faked: no test reaches a network)."""
import io
import json
import socket
import urllib.error
import urllib.request

import pytest

from core.issue_source import (
    MAX_RESPONSE_BYTES,
    IssueSourceError,
    fetch_issue,
    parse_issue_ref,
)

TOKEN = "secret-token-123"
SITE = "https://acme.atlassian.net"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeOpener:
    """Stands in for urllib.request.urlopen: records the request, answers or raises."""

    def __init__(self, body=None, error=None):
        self.body = body
        self.error = error
        self.requests = []
        self.timeouts = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        self.timeouts.append(timeout)
        if self.error is not None:
            raise self.error
        data = self.body if isinstance(self.body, bytes) else json.dumps(self.body).encode()
        return FakeResponse(data)


def _http_error(url, code, headers=None):
    return urllib.error.HTTPError(url, code, "error", headers or {}, io.BytesIO(b"{}"))


def _auth(request):
    return request.unredirected_hdrs.get("Authorization") or request.headers.get("Authorization")


JIRA_ISSUE = {
    "key": "SHOP-42",
    "names": {"summary": "Summary", "customfield_10050": "Acceptance Criteria"},
    "fields": {
        "summary": "Log in with OTP",
        "description": "As a user, I want to log in with my phone number and an OTP.",
        "issuetype": {"name": "Story"},
        "customfield_10050": "1. A valid OTP logs the user in\n2. A wrong OTP shows an error",
    },
}

GITHUB_ISSUE = {
    "number": 7,
    "title": "Checkout keeps the cart",
    "body": "When I pay, the cart should empty.\n\n- [ ] AC-1 cart is empty after payment",
    "html_url": "https://github.com/acme/shop/issues/7",
    "labels": [{"name": "story"}],
}


# ---------- parsing ----------


@pytest.mark.parametrize(
    "text, site, key, api, web",
    [
        (
            "https://acme.atlassian.net/browse/SHOP-42",
            "",
            "SHOP-42",
            "https://acme.atlassian.net/rest/api/2/issue/SHOP-42?expand=names",
            "https://acme.atlassian.net/browse/SHOP-42",
        ),
        (
            "https://acme.atlassian.net/jira/software/projects/SHOP/boards/1?selectedIssue=SHOP-42",
            "",
            "SHOP-42",
            "https://acme.atlassian.net/rest/api/2/issue/SHOP-42?expand=names",
            "https://acme.atlassian.net/browse/SHOP-42",
        ),
        (
            "https://jira.example.com/jira/browse/OPS-7",
            "",
            "OPS-7",
            "https://jira.example.com/jira/rest/api/2/issue/OPS-7?expand=names",
            "https://jira.example.com/jira/browse/OPS-7",
        ),
        (
            "shop-42",
            "https://acme.atlassian.net/",
            "SHOP-42",
            "https://acme.atlassian.net/rest/api/2/issue/SHOP-42?expand=names",
            "https://acme.atlassian.net/browse/SHOP-42",
        ),
    ],
)
def test_jira_references(text, site, key, api, web):
    ref = parse_issue_ref(text, jira_site=site)
    assert (ref.tracker, ref.key, ref.api_url, ref.web_url) == ("jira", key, api, web)


@pytest.mark.parametrize(
    "text",
    [
        "https://github.com/acme/shop/issues/7",
        "https://github.com/acme/shop/issues/7#issuecomment-1",
        "acme/shop#7",
        " acme/shop#7 ",
    ],
)
def test_github_references(text):
    ref = parse_issue_ref(text)
    assert ref.tracker == "github"
    assert ref.key == "acme/shop#7"
    assert ref.api_url == "https://api.github.com/repos/acme/shop/issues/7"
    assert ref.web_url == "https://github.com/acme/shop/issues/7"


@pytest.mark.parametrize(
    "text, words",
    [
        ("", "Enter"),
        ("SHOP-42", "Jira site"),
        ("http://acme.atlassian.net/browse/SHOP-42", "https"),
        ("https://user:pw@acme.atlassian.net/browse/SHOP-42", "user name or password"),
        ("https://github.com/acme/shop/pulls", "issue"),
        ("https://github.com/acme/../issues/7", "issue"),
        ("https://gitlab.com/acme/shop/-/issues/7", "Jira"),
        ("hello world", "Jira"),
    ],
)
def test_refused_references(text, words):
    with pytest.raises(IssueSourceError, match=words):
        parse_issue_ref(text)


def test_a_jira_site_must_be_https():
    with pytest.raises(IssueSourceError, match="https"):
        parse_issue_ref("SHOP-42", jira_site="http://jira.local")


# ---------- Jira ----------


def test_jira_issue_becomes_a_requirement_with_its_key():
    opener = FakeOpener(JIRA_ISSUE)
    issue = fetch_issue("https://acme.atlassian.net/browse/SHOP-42", opener=opener)

    assert issue["tracker"] == "jira"
    assert issue["id"] == "SHOP-42"
    assert issue["url"] == "https://acme.atlassian.net/browse/SHOP-42"
    assert issue["title"] == "Log in with OTP"
    text = issue["text"]
    assert text.startswith("SHOP-42: Log in with OTP\nSource: https://acme.atlassian.net/browse/SHOP-42")
    assert "As a user, I want to log in" in text
    assert "Acceptance Criteria:\n1. A valid OTP logs the user in" in text
    assert opener.requests[0].full_url == (
        "https://acme.atlassian.net/rest/api/2/issue/SHOP-42?expand=names"
    )
    assert opener.timeouts[0]
    assert _auth(opener.requests[0]) is None


def test_jira_cloud_token_with_email_is_basic_auth_and_not_redirected():
    opener = FakeOpener(JIRA_ISSUE)
    fetch_issue(
        "https://acme.atlassian.net/browse/SHOP-42",
        jira_site=SITE,
        jira_email="me@acme.com",
        jira_token=TOKEN,
        opener=opener,
    )
    request = opener.requests[0]
    assert request.unredirected_hdrs["Authorization"].startswith("Basic ")
    # A redirect must not carry the token to the next address.
    assert "Authorization" not in request.headers
    moved = urllib.request.HTTPRedirectHandler().redirect_request(
        request, None, 302, "Found", {}, "https://elsewhere.example/browse/SHOP-42"
    )
    assert _auth(moved) is None


def test_jira_token_without_email_is_a_bearer_token():
    opener = FakeOpener(JIRA_ISSUE)
    fetch_issue(
        "https://jira.example.com/jira/browse/SHOP-42",
        jira_site="https://JIRA.example.com:443/jira",
        jira_token=TOKEN,
        opener=opener,
    )
    assert opener.requests[0].unredirected_hdrs["Authorization"] == f"Bearer {TOKEN}"


def test_jira_description_in_rich_text_is_flattened():
    issue = json.loads(json.dumps(JIRA_ISSUE))
    issue["fields"]["description"] = {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "First line."}]},
            {"type": "paragraph", "content": [{"type": "text", "text": "Second line."}]},
        ],
    }
    text = fetch_issue("https://acme.atlassian.net/browse/SHOP-42", opener=FakeOpener(issue))["text"]
    assert "First line.\nSecond line." in text


def test_jira_issue_without_description_still_has_its_title():
    issue = json.loads(json.dumps(JIRA_ISSUE))
    issue["fields"]["description"] = None
    del issue["fields"]["customfield_10050"]
    text = fetch_issue("https://acme.atlassian.net/browse/SHOP-42", opener=FakeOpener(issue))["text"]
    assert text.startswith("SHOP-42: Log in with OTP")


@pytest.mark.parametrize(
    "reference, site",
    [
        ("https://issues.apache.org/jira/browse/KAFKA-1", SITE),  # another Jira
        ("https://evil.example/browse/X-1", SITE),
        ("https://acme.atlassian.net.evil.example/browse/SHOP-42", SITE),
        ("https://acme.atlassian.net:8443/browse/SHOP-42", SITE),  # another port
        ("https://acme.atlassian.net/browse/SHOP-42", ""),  # no site: the token has no home
    ],
)
def test_the_jira_token_goes_only_to_the_jira_site_entered(reference, site):
    opener = FakeOpener(JIRA_ISSUE)
    fetch_issue(
        reference, jira_site=site, jira_email="me@acme.com", jira_token=TOKEN, opener=opener
    )
    assert _auth(opener.requests[0]) is None


def test_a_withheld_jira_token_is_explained_when_the_issue_needs_a_login():
    opener = FakeOpener(error=_http_error("https://evil.example", 401))
    with pytest.raises(IssueSourceError, match="Jira site address") as caught:
        fetch_issue(
            "https://other.atlassian.net/browse/X-1", jira_site=SITE, jira_token=TOKEN, opener=opener
        )
    assert "other.atlassian.net" in str(caught.value)
    assert TOKEN not in str(caught.value)


# ---------- GitHub ----------


def test_github_issue_becomes_a_requirement_with_its_key():
    opener = FakeOpener(GITHUB_ISSUE)
    issue = fetch_issue("acme/shop#7", opener=opener)

    assert issue == {
        "tracker": "github",
        "id": "acme/shop#7",
        "url": "https://github.com/acme/shop/issues/7",
        "title": "Checkout keeps the cart",
        "text": issue["text"],
    }
    assert issue["text"].startswith(
        "acme/shop#7: Checkout keeps the cart\nSource: https://github.com/acme/shop/issues/7"
    )
    assert "AC-1 cart is empty after payment" in issue["text"]
    request = opener.requests[0]
    assert request.full_url == "https://api.github.com/repos/acme/shop/issues/7"
    assert request.headers["Accept"] == "application/vnd.github+json"
    assert _auth(request) is None


def test_github_token_is_sent_only_to_the_github_api():
    opener = FakeOpener(GITHUB_ISSUE)
    fetch_issue("acme/shop#7", github_token=TOKEN, jira_token="jira-only", opener=opener)
    request = opener.requests[0]
    assert request.unredirected_hdrs["Authorization"] == f"Bearer {TOKEN}"
    assert "Authorization" not in request.headers


def test_jira_token_is_never_sent_to_github_and_github_token_never_to_jira():
    jira = FakeOpener(JIRA_ISSUE)
    fetch_issue("https://acme.atlassian.net/browse/SHOP-42", github_token=TOKEN, opener=jira)
    assert _auth(jira.requests[0]) is None
    github = FakeOpener(GITHUB_ISSUE)
    fetch_issue(
        "acme/shop#7", jira_site=SITE, jira_token=TOKEN, jira_email="me@acme.com", opener=github
    )
    assert _auth(github.requests[0]) is None


# ---------- errors ----------


@pytest.mark.parametrize(
    "ref, code, headers, token, words",
    [
        ("acme/shop#7", 404, None, "", "private"),
        ("acme/shop#7", 401, None, TOKEN, "token"),
        ("acme/shop#7", 403, {"X-RateLimit-Remaining": "0"}, "", "limit"),
        ("acme/shop#7", 403, None, TOKEN, "permission"),
        ("https://acme.atlassian.net/browse/SHOP-42", 401, None, "", "e-mail and API token"),
        ("https://acme.atlassian.net/browse/SHOP-42", 404, None, TOKEN, "not found"),
        ("https://acme.atlassian.net/browse/SHOP-42", 500, None, TOKEN, "500"),
    ],
)
def test_http_errors_are_plain_messages_without_the_token(ref, code, headers, token, words):
    url = "https://example/" + TOKEN  # even if a server echoed it, the message must not
    opener = FakeOpener(error=_http_error(url, code, headers))
    with pytest.raises(IssueSourceError, match=words) as caught:
        fetch_issue(ref, jira_site=SITE, github_token=token, jira_token=token, opener=opener)
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize(
    "error, words",
    [
        (urllib.error.URLError(f"no route {TOKEN}"), "Could not reach"),
        (socket.timeout("timed out"), "did not answer"),
        (TimeoutError(), "did not answer"),
    ],
)
def test_network_errors_are_plain_messages(error, words):
    with pytest.raises(IssueSourceError, match=words) as caught:
        fetch_issue("acme/shop#7", github_token=TOKEN, opener=FakeOpener(error=error))
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize(
    "text", ["https://[broken/browse/A-1", "https://acme.atlassian.net:99999/browse/A-1"]
)
def test_a_malformed_address_is_a_plain_message(text):
    with pytest.raises(IssueSourceError):
        parse_issue_ref(text)


def test_a_broken_connection_is_a_plain_message():
    import http.client

    opener = FakeOpener(error=http.client.IncompleteRead(b"part"))
    with pytest.raises(IssueSourceError, match="Could not read"):
        fetch_issue("acme/shop#7", opener=opener)


def test_a_reply_that_is_not_json_is_refused():
    opener = FakeOpener(b"<html>Log in to Jira</html>")
    with pytest.raises(IssueSourceError, match="not an issue"):
        fetch_issue("https://acme.atlassian.net/browse/SHOP-42", opener=opener)


def test_a_huge_reply_is_refused():
    opener = FakeOpener(b" " * (MAX_RESPONSE_BYTES + 10))
    with pytest.raises(IssueSourceError, match="too large"):
        fetch_issue("acme/shop#7", opener=opener)


def test_the_result_never_holds_a_token():
    issue = fetch_issue(
        "acme/shop#7", github_token=TOKEN, jira_token=TOKEN, opener=FakeOpener(GITHUB_ISSUE)
    )
    assert TOKEN not in json.dumps(issue)
