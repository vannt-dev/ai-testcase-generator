"""
Reads a requirement from a Jira issue or a GitHub issue, given its key or its
address, and keeps the issue's id and link so the test cases trace back to it.

- Jira (Cloud, Server and Data Center): REST API 2, which returns the description
  as text on every edition. A description in Atlassian's rich text format is
  flattened to text, and fields named like "Acceptance criteria" are added.
  Cloud logs in with an e-mail and an API token, Server and Data Center with a
  personal access token alone.
- GitHub: github.com issues through api.github.com; a token only for private
  repositories (or more requests per hour).

Only public internet addresses are fetched, so a hosted copy cannot be made to
read its own network: every host, also after a redirect, is resolved and refused
when any of its addresses is loopback, private, link-local, multicast, reserved
or otherwise not global, and the socket then connects to the address that was
checked (no second lookup a rebinding DNS server could answer differently). Only
https on port 443 (or the port of the Jira site entered), no proxy, at most 3
redirects, 5 MiB and 30 seconds per reply.

Tokens are sent only to the tracker they belong to (a Jira token only to the
Jira site address entered with it), only over https, and never to an address a
redirect points to. They are not part of any result or error
message, so they cannot end up in the history or on the screen.
"""
from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

TIMEOUT_SECONDS = 20  # for each connection step and each read
TOTAL_SECONDS = 30  # for reading the whole reply
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 3
DEFAULT_PORT = 443
_READ_CHUNK = 64 * 1024

# Replaced in tests: DNS and the socket connection, so no test reaches a network.
_getaddrinfo = socket.getaddrinfo
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

# Opt-in for a copy you run yourself against a Jira on a private network: private (RFC 1918,
# fc00::/7) and loopback addresses are then allowed. Read only from the environment, never
# from the app's page, and off by default, so a public deployment stays closed. Link-local
# (cloud metadata), unspecified, multicast and reserved addresses stay refused either way.
ALLOW_PRIVATE_ENV = "ATG_ALLOW_PRIVATE_ISSUE_HOSTS"
_OPT_IN_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
                    "fc00::/7", "::1/128")
)
_PRIVATE = "a private or loopback address"

_JIRA_KEY = re.compile(r"[A-Z][A-Z0-9_]{0,99}-\d{1,12}", re.IGNORECASE)
_GITHUB_OWNER = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})"
_GITHUB_REPO = r"[A-Za-z0-9_.-]{1,100}"
_GITHUB_SHORT = re.compile(rf"({_GITHUB_OWNER})/({_GITHUB_REPO})#(\d{{1,10}})")
_GITHUB_PATH = re.compile(rf"/({_GITHUB_OWNER})/({_GITHUB_REPO})/issues/(\d{{1,10}})/?")
_GITHUB_HOSTS = ("github.com", "www.github.com")
_TRACKER_NAMES = {"jira": "Jira", "github": "GitHub"}

_NOT_AN_ISSUE = (
    "This is not a Jira issue (a key such as SHOP-42, or an address with /browse/SHOP-42) or a "
    "GitHub issue (github.com/owner/repo/issues/123, or owner/repo#123)."
)


class IssueSourceError(ValueError):
    """An issue that cannot be read, with a message for the user (never with a token in it)."""


@dataclass(frozen=True)
class IssueRef:
    tracker: str  # "jira" or "github"
    key: str  # SHOP-42, or owner/repo#7
    api_url: str
    web_url: str


def parse_issue_ref(text: str, jira_site: str = "") -> IssueRef:
    """
    The issue a key or an address names. A bare Jira key needs `jira_site`, the
    address the Jira pages are under (https://acme.atlassian.net).
    """
    text = (text or "").strip()
    if not text:
        raise IssueSourceError(
            "Enter a Jira issue key or address, or a GitHub issue address or owner/repo#123."
        )
    if re.match(r"[a-z][a-z0-9+.-]*://", text, re.IGNORECASE):
        return _ref_from_address(text)
    short = _GITHUB_SHORT.fullmatch(text)
    if short:
        return _github_ref(*short.groups())
    if _JIRA_KEY.fullmatch(text):
        if not (jira_site or "").strip():
            raise IssueSourceError(
                f"To fetch {text.upper()}, enter your Jira site address "
                "(https://your-company.atlassian.net), or paste the issue's address instead."
            )
        return _jira_ref(_site(jira_site), text.upper())
    raise IssueSourceError(_NOT_AN_ISSUE)


def _checked_parts(address: str):
    try:
        parts = urlsplit(address)
        _ = parts.port  # a port that is not a number in range raises ValueError
    except ValueError:
        raise IssueSourceError(_NOT_AN_ISSUE) from None
    if parts.username is not None or parts.password is not None:
        raise IssueSourceError(
            "Leave the user name or password out of the address; enter the token in its own field."
        )
    if parts.scheme.lower() != "https":
        raise IssueSourceError(
            "Use the https:// address: a token must not travel over an unencrypted connection."
        )
    if not parts.hostname:
        raise IssueSourceError(_NOT_AN_ISSUE)
    return parts


def _site(address: str) -> str:
    address = address.strip()
    if "://" not in address:
        address = "https://" + address
    parts = _checked_parts(address)
    if parts.query or parts.fragment:
        raise IssueSourceError(
            "Enter only the Jira site address, such as https://acme.atlassian.net."
        )
    return f"https://{parts.netloc}{parts.path.rstrip('/')}"


def _ref_from_address(address: str) -> IssueRef:
    parts = _checked_parts(address)
    host = parts.hostname.lower()
    if host in _GITHUB_HOSTS:
        match = _GITHUB_PATH.fullmatch(parts.path)
        if not match:
            raise IssueSourceError(
                "That GitHub address is not an issue: use github.com/owner/repo/issues/123."
            )
        return _github_ref(*match.groups())

    browse = re.fullmatch(r"(.*?)/browse/([^/]+)/?", parts.path)
    if browse and _JIRA_KEY.fullmatch(browse.group(2)):
        return _jira_ref(f"https://{parts.netloc}{browse.group(1)}", browse.group(2).upper())
    selected = parse_qs(parts.query).get("selectedIssue", [""])[0]
    if _JIRA_KEY.fullmatch(selected):
        return _jira_ref(f"https://{parts.netloc}", selected.upper())
    raise IssueSourceError(_NOT_AN_ISSUE)


def _github_ref(owner: str, repo: str, number: str) -> IssueRef:
    if repo in (".", ".."):
        raise IssueSourceError(
            "That GitHub address is not an issue: use github.com/owner/repo/issues/123."
        )
    number = str(int(number))
    return IssueRef(
        "github",
        f"{owner}/{repo}#{number}",
        f"https://api.github.com/repos/{owner}/{repo}/issues/{number}",
        f"https://github.com/{owner}/{repo}/issues/{number}",
    )


def _jira_ref(site: str, key: str) -> IssueRef:
    return IssueRef(
        "jira", key, f"{site}/rest/api/2/issue/{key}?expand=names", f"{site}/browse/{key}"
    )


def fetch_issue(
    text: str,
    *,
    jira_site: str = "",
    jira_email: str = "",
    jira_token: str = "",
    github_token: str = "",
    opener=None,
) -> dict:
    """
    Fetches the issue `text` names. Returns {"tracker", "id", "url", "title", "text"}:
    `text` is the requirement to generate from, starting with the id, title and link.
    `opener` stands in for urllib.request.urlopen (tests). Raises IssueSourceError.
    """
    ref = parse_issue_ref(text, jira_site)
    headers = {"User-Agent": "ai-testcase-generator"}
    authorization = ""
    withheld = ""
    if ref.tracker == "github":
        headers["Accept"] = "application/vnd.github+json"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
        if (github_token or "").strip():
            authorization = f"Bearer {github_token.strip()}"
    else:
        headers["Accept"] = "application/json"
        token = (jira_token or "").strip()
        if token and not _on_site(ref, jira_site):
            # The token belongs to the Jira site entered with it: never hand it to another host.
            withheld = urlsplit(ref.api_url).hostname
            token = ""
        if token and (jira_email or "").strip():
            pair = f"{jira_email.strip()}:{token}".encode()
            authorization = "Basic " + base64.b64encode(pair).decode()
        elif token:
            authorization = f"Bearer {token}"

    request = urllib.request.Request(ref.api_url, headers=headers)
    if authorization:
        # Unredirected: a redirect to another address does not carry the token along.
        request.add_unredirected_header("Authorization", authorization)
    if opener is None:
        opener = _guarded_opener(_allowed_ports(jira_site)).open
    data = _read_json(request, ref, opener, bool(authorization), withheld)
    try:
        title, body = _jira_parts(data) if ref.tracker == "jira" else _github_parts(data)
    except RecursionError:
        raise IssueSourceError(_not_an_issue_reply(ref)) from None
    sections = [f"{ref.key}: {title}\nSource: {ref.web_url}"] + [part for part in body if part]
    return {
        "tracker": ref.tracker,
        "id": ref.key,
        "url": ref.web_url,
        "title": title,
        "text": "\n\n".join(sections),
    }


def _allowed_ports(jira_site: str) -> set[int]:
    """443, and the port the Jira site entered names, if it names one."""
    ports = {DEFAULT_PORT}
    if (jira_site or "").strip():
        try:
            port = urlsplit(_site(jira_site)).port
        except IssueSourceError:
            port = None
        if port:
            ports.add(port)
    return ports


def _blocked_reason(address: str) -> str:
    """Why an address may not be fetched ("" when it is a public internet address)."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return "an address that cannot be read"
    if ip.version == 6:
        # IPv6 forms that carry an IPv4 address: judge the IPv4 address they lead to.
        embedded = ip.ipv4_mapped or ip.sixtofour or (ip.teredo or (None, None))[1]
        if ip in _NAT64:
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None:
            return _blocked_reason(str(embedded))
    if any(ip in network for network in _OPT_IN_NETWORKS):
        return "" if _private_hosts_allowed() else _PRIVATE
    if (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return "not a public internet address"
    return ""


def _private_hosts_allowed() -> bool:
    return os.environ.get(ALLOW_PRIVATE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def _checked_addresses(host: str, port: int, allowed_ports) -> list:
    """The addresses `host` resolves to, every one of them public; else IssueSourceError."""
    if port not in allowed_ports:
        raise IssueSourceError(
            f"Port {port} is not allowed: only {DEFAULT_PORT}, or the port in the Jira site "
            "address you entered."
        )
    try:
        answers = _getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        answers = []
    if not answers:
        raise IssueSourceError(f"Could not find {host}. Check the address.")
    for *_, sockaddr in answers:
        reason = _blocked_reason(str(sockaddr[0]))
        if reason == _PRIVATE:
            raise IssueSourceError(
                f"{host} leads to {sockaddr[0]}, which is {reason}: only public addresses "
                "can be fetched. A copy you run yourself can read a Jira on your own network: "
                f"set {ALLOW_PRIVATE_ENV}=1 in its environment (never on a public server)."
            )
        if reason:
            raise IssueSourceError(
                f"{host} leads to {sockaddr[0]}, which is {reason}: only public addresses "
                "can be fetched."
            )
    return answers


def _connect(family, type_, proto, sockaddr, timeout):
    sock = socket.socket(family, type_, proto)
    try:
        if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
            sock.settimeout(timeout)
        sock.connect(sockaddr)
    except BaseException:
        sock.close()
        raise
    return sock


class _GuardedHTTPSConnection(http.client.HTTPSConnection):
    """An https connection to a checked public address; TLS still verifies the host name."""

    def __init__(self, host, *, allowed_ports, **kwargs):
        super().__init__(host, **kwargs)
        self._allowed_ports = frozenset(allowed_ports)
        self._create_connection = self._connect_checked

    def _connect_checked(
        self, address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None
    ):
        host, port = address
        last_error = None
        answers = _checked_addresses(host, port, self._allowed_ports)
        for family, type_, proto, _, sockaddr in answers:
            try:
                return _connect(family, type_, proto, sockaddr, timeout)
            except OSError as error:
                last_error = error
        raise last_error


class _GuardedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, allowed_ports):
        super().__init__()
        self._allowed_ports = frozenset(allowed_ports)

    def https_open(self, req):
        def connection(host, **kwargs):
            return _GuardedHTTPSConnection(host, allowed_ports=self._allowed_ports, **kwargs)

        return self.do_open(connection, req, context=self._context)


class _GuardedRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS

    def __init__(self, allowed_ports):
        self._allowed_ports = frozenset(allowed_ports)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            parts = urlsplit(newurl)
            port = parts.port or DEFAULT_PORT
        except ValueError:
            raise IssueSourceError(
                "The tracker redirected to an address that cannot be read."
            ) from None
        plain = parts.scheme.lower() == "https" and parts.hostname
        if not plain or parts.username or parts.password:
            raise IssueSourceError(
                "The tracker redirected to an address that is not a plain https address: refused."
            )
        # Checked here and again when connecting, which connects to the checked address.
        _checked_addresses(parts.hostname, port, self._allowed_ports)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _guarded_opener(allowed_ports) -> urllib.request.OpenerDirector:
    """https only, through the address guard; no proxy, no http, ftp, file or data handler."""
    opener = urllib.request.OpenerDirector()
    for handler in (
        _GuardedHTTPSHandler(allowed_ports),
        _GuardedRedirectHandler(allowed_ports),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPErrorProcessor(),
        urllib.request.UnknownHandler(),
    ):
        opener.add_handler(handler)
    return opener


def _on_site(ref: IssueRef, jira_site: str) -> bool:
    """True when the issue is on the Jira site entered (same host and port)."""
    return bool((jira_site or "").strip()) and _origin(ref.api_url) == _origin(_site(jira_site))


def _origin(address: str) -> tuple[str, int]:
    parts = urlsplit(address)
    return (parts.hostname or "").lower(), parts.port or 443


def _read_json(request, ref: IssueRef, opener, has_token: bool, withheld: str = "") -> dict:
    name = _TRACKER_NAMES[ref.tracker]
    host = urlsplit(ref.api_url).hostname
    try:
        with opener(request, timeout=TIMEOUT_SECONDS) as response:
            raw = _read_capped(response, name, host)
    except IssueSourceError:
        raise
    except urllib.error.HTTPError as error:
        message = _http_message(ref, error.code, error.headers, has_token)
        if withheld and error.code in (401, 403, 404):
            message += (
                f" The Jira token was not sent: it goes only to the Jira site address entered "
                f"with it, and this issue is on {withheld}. Enter that site if the token is for it."
            )
        raise IssueSourceError(message) from None
    except TimeoutError:
        raise IssueSourceError(_timeout_message(host)) from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise IssueSourceError(_timeout_message(host)) from None
        raise IssueSourceError(
            f"Could not reach {host}. Check the address and your connection."
        ) from None
    except OSError:
        raise IssueSourceError(
            f"Could not reach {host}. Check the address and your connection."
        ) from None
    except (http.client.HTTPException, ValueError):
        raise IssueSourceError(
            f"Could not read the reply from {host}. Try again later."
        ) from None
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise IssueSourceError(_not_an_issue_reply(ref))
    return data


def _read_capped(response, name: str, host: str) -> bytes:
    """The reply, refused past MAX_RESPONSE_BYTES or past TOTAL_SECONDS for the whole of it."""
    deadline = time.monotonic() + TOTAL_SECONDS
    chunks, size = [], 0
    while True:
        chunk = response.read(_READ_CHUNK)
        if not chunk:
            return b"".join(chunks)
        size += len(chunk)
        if size > MAX_RESPONSE_BYTES:
            raise IssueSourceError(f"The reply from {name} is too large (over 5 MiB).")
        if time.monotonic() > deadline:
            raise IssueSourceError(f"{host} did not answer within {TOTAL_SECONDS} seconds.")
        chunks.append(chunk)


def _timeout_message(host: str) -> str:
    return f"{host} did not answer within {TIMEOUT_SECONDS} seconds. Try again later."


def _not_an_issue_reply(ref: IssueRef) -> str:
    return (
        f"The reply from {_TRACKER_NAMES[ref.tracker]} is not an issue (a login page or a proxy "
        "may have answered). Check the address and the token."
    )


def _http_message(ref: IssueRef, code: int, headers, has_token: bool) -> str:
    name = _TRACKER_NAMES[ref.tracker]
    login = (
        "your Jira e-mail and API token (or a personal access token)"
        if ref.tracker == "jira"
        else "a GitHub token"
    )
    if code == 401:
        if has_token:
            return (
                f"{name} refused the token (HTTP 401). Check that it is right and has not expired."
            )
        return f"{name} asks for a login to read {ref.key}: enter {login}."
    if code in (403, 429):
        remaining = str((headers or {}).get("X-RateLimit-Remaining") or "")
        if ref.tracker == "github" and (remaining == "0" or code == 429):
            if has_token:
                return "GitHub's request limit for this token is reached. Try again later."
            return (
                "GitHub's limit for requests without a token is reached. Enter a token, or try "
                "again later."
            )
        if has_token:
            return (
                f"{name} refused to show {ref.key} (HTTP {code}): the token has no permission "
                "to read it."
            )
        return (
            f"{name} refused to show {ref.key} (HTTP {code}): enter {login} with permission to "
            "read it."
        )
    if code == 404:
        if has_token:
            return f"{name} issue {ref.key} was not found, or the token cannot see it."
        if ref.tracker == "github":
            return (
                f"GitHub issue {ref.key} was not found. If the repository is private, enter a "
                "token that can read it."
            )
        return f"Jira issue {ref.key} was not found. If it is not public, enter {login}."
    return f"{name} answered HTTP {code} for {ref.key}. Try again later."


def _jira_parts(data: dict) -> tuple[str, list[str]]:
    fields = data.get("fields")
    if not isinstance(fields, dict):
        raise IssueSourceError("The reply from Jira is not an issue. Check the address.")
    title = _one_line(fields.get("summary"))
    body = [_field_text(fields.get("description"))]
    names = data.get("names") if isinstance(data.get("names"), dict) else {}
    for field_id, label in names.items():
        if field_id == "description" or "acceptance" not in str(label).lower():
            continue
        value = _field_text(fields.get(field_id))
        if value:
            body.append(f"{label}:\n{value}")
    return title, body


def _github_parts(data: dict) -> tuple[str, list[str]]:
    if "title" not in data:
        raise IssueSourceError("The reply from GitHub is not an issue. Check the address.")
    return _one_line(data.get("title")), [_field_text(data.get("body"))]


def _one_line(value) -> str:
    return " ".join(str(value or "").split())


def _field_text(value) -> str:
    """A field's text: a string as it is, Atlassian rich text flattened, anything else dropped."""
    if isinstance(value, str):
        text = value
    elif isinstance(value, (dict, list)):
        text = _rich_text(value)
    else:
        return ""
    text = re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n"))
    return text.strip()


_RICH_BLOCKS = {
    "paragraph", "heading", "codeBlock", "blockquote", "rule", "panel", "tableRow",
    "mediaSingle", "bulletList", "orderedList", "table",
}


def _rich_text(node) -> str:
    if isinstance(node, list):
        return "".join(_rich_text(item) for item in node)
    if not isinstance(node, dict):
        return ""
    kind = node.get("type")
    attrs = node.get("attrs") if isinstance(node.get("attrs"), dict) else {}
    if kind == "text":
        return str(node.get("text") or "")
    if kind == "hardBreak":
        return "\n"
    if kind in ("mention", "emoji", "inlineCard", "status", "date"):
        return str(attrs.get("text") or attrs.get("shortName") or attrs.get("url") or "")
    inner = _rich_text(node.get("content") or [])
    if kind == "listItem":
        return "- " + inner.strip() + "\n"
    if kind == "tableCell" or kind == "tableHeader":
        return inner.strip() + " | "
    if kind in _RICH_BLOCKS:
        return inner.rstrip("\n") + "\n"
    return inner
