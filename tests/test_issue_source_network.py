"""The network guard of core/issue_source.py: only public https addresses are fetched.

DNS and sockets are faked: no test opens a real connection.
"""
import email.message
import io
import socket
import urllib.request
import urllib.response

import pytest

import core.issue_source as issue_source
from core.issue_source import IssueSourceError, fetch_issue

TOKEN = "secret-token-123"
PUBLIC_IP = "93.184.216.34"
OPT_IN = "ATG_ALLOW_PRIVATE_ISSUE_HOSTS"
REFUSED = "not a public internet address|a private or loopback address"


@pytest.fixture(autouse=True)
def private_hosts_not_allowed(monkeypatch):
    """The opt-in is off unless a test turns it on (the machine's own setting must not count)."""
    monkeypatch.delenv(OPT_IN, raising=False)


def _resolver(*addresses):
    """A getaddrinfo stand-in that answers every name with these addresses."""
    calls = []

    def fake(host, port, *args, **kwargs):
        calls.append((host, port))
        answers = []
        for address in addresses:
            if ":" in address:
                answers.append((socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, port, 0, 0)))
            else:
                answers.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)))
        return answers

    fake.calls = calls
    return fake


@pytest.fixture
def connections(monkeypatch):
    """Records each socket connection the guard makes, and refuses it (no real network)."""
    made = []

    def fake_connect(family, type_, proto, sockaddr, timeout):
        made.append(sockaddr)
        raise ConnectionRefusedError("refused by the test")

    monkeypatch.setattr(issue_source, "_connect", fake_connect)
    return made


BLOCKED = [
    "127.0.0.1",  # loopback
    "127.8.8.8",
    "10.1.2.3",  # RFC 1918
    "172.16.0.9",
    "172.31.255.255",
    "192.168.1.10",
    "169.254.169.254",  # link-local: cloud metadata
    "169.254.1.1",
    "0.0.0.0",  # unspecified
    "224.0.0.1",  # multicast
    "239.255.255.250",
    "240.0.0.1",  # reserved
    "255.255.255.255",
    "100.64.0.1",  # carrier-grade NAT, not public
    "::1",
    "::",
    "fc00::1",  # unique local (fc00::/7)
    "fd12:3456::1",
    "fe80::1",  # link-local
    "ff02::1",  # multicast
    "::ffff:127.0.0.1",  # IPv4-mapped loopback
    "::ffff:169.254.169.254",
    "64:ff9b::a9fe:a9fe",  # NAT64 form of 169.254.169.254
    "2002:a9fe:a9fe::1",  # 6to4 form of 169.254.169.254
]


@pytest.mark.parametrize("address", BLOCKED)
def test_a_name_that_resolves_to_a_non_public_address_is_refused(monkeypatch, connections, address):
    monkeypatch.setattr(issue_source, "_getaddrinfo", _resolver(address))
    with pytest.raises(IssueSourceError, match=REFUSED) as caught:
        fetch_issue("https://jira.example.com/browse/SHOP-1", jira_site="https://jira.example.com",
                    jira_token=TOKEN)
    assert connections == []  # refused before any connection
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "[::1]", "[fd00::1]"])
def test_a_raw_ip_host_in_a_blocked_range_is_refused(monkeypatch, connections, address):
    # The real resolver answers an IP literal with itself, offline.
    monkeypatch.setattr(issue_source, "_getaddrinfo", socket.getaddrinfo)
    with pytest.raises(IssueSourceError, match=REFUSED):
        fetch_issue(f"https://{address}/browse/SHOP-1")
    assert connections == []


def test_a_name_with_one_private_address_among_public_ones_is_refused(monkeypatch, connections):
    monkeypatch.setattr(issue_source, "_getaddrinfo", _resolver(PUBLIC_IP, "10.0.0.1"))
    with pytest.raises(IssueSourceError, match=REFUSED):
        fetch_issue("https://jira.example.com/browse/SHOP-1")
    assert connections == []


def test_the_connection_goes_to_the_checked_address_resolved_once(monkeypatch, connections):
    resolver = _resolver(PUBLIC_IP)
    monkeypatch.setattr(issue_source, "_getaddrinfo", resolver)
    with pytest.raises(IssueSourceError, match="Could not reach"):
        fetch_issue("acme/shop#7", github_token=TOKEN)
    # Pinned: the socket connects to the address that was checked, with no second lookup
    # in between that a rebinding DNS server could answer differently.
    assert connections == [(PUBLIC_IP, 443)]
    assert resolver.calls == [("api.github.com", 443)]


def test_a_port_other_than_443_is_refused(monkeypatch, connections):
    monkeypatch.setattr(issue_source, "_getaddrinfo", _resolver(PUBLIC_IP))
    with pytest.raises(IssueSourceError, match="Port 8443"):
        fetch_issue("https://jira.example.com:8443/browse/SHOP-1")
    assert connections == []


def test_the_port_of_the_jira_site_entered_is_allowed(monkeypatch, connections):
    monkeypatch.setattr(issue_source, "_getaddrinfo", _resolver(PUBLIC_IP))
    with pytest.raises(IssueSourceError, match="Could not reach"):
        fetch_issue("SHOP-1", jira_site="https://jira.example.com:8443")
    assert connections == [(PUBLIC_IP, 8443)]


def test_an_unknown_host_is_a_plain_message(monkeypatch, connections):
    def no_such_host(*args, **kwargs):
        raise socket.gaierror("Name or service not known")

    monkeypatch.setattr(issue_source, "_getaddrinfo", no_such_host)
    with pytest.raises(IssueSourceError, match="Could not find jira.example.com"):
        fetch_issue("https://jira.example.com/browse/SHOP-1")


def _redirecting_handler(monkeypatch, location):
    """The first https request answers 302 to `location`; later ones go through the guard."""
    original = issue_source._GuardedHTTPSHandler.https_open
    seen = []

    def https_open(self, request):
        seen.append(request.full_url)
        if len(seen) > 1:
            return original(self, request)
        headers = email.message.Message()
        headers["Location"] = location
        response = urllib.response.addinfourl(io.BytesIO(b""), headers, request.full_url, 302)
        response.msg = "Found"
        return response

    monkeypatch.setattr(issue_source._GuardedHTTPSHandler, "https_open", https_open)
    return seen


@pytest.mark.parametrize(
    "location",
    [
        "https://internal.example/latest/meta-data/",  # resolves to the metadata address
        "https://169.254.169.254/latest/meta-data/",
        "http://169.254.169.254/latest/meta-data/",  # and not https
        "https://jira.example.com:8080/browse/SHOP-1",
    ],
)
def test_a_redirect_to_a_private_address_is_refused(monkeypatch, connections, location):
    def resolve(host, port, *args, **kwargs):
        address = PUBLIC_IP if host == "jira.example.com" else "169.254.169.254"
        return _resolver(address)(host, port)

    monkeypatch.setattr(issue_source, "_getaddrinfo", resolve)
    seen = _redirecting_handler(monkeypatch, location)
    with pytest.raises(IssueSourceError, match="redirect|not a public|private or loopback|Port 8080") as caught:
        fetch_issue("https://jira.example.com/browse/SHOP-1", jira_site="https://jira.example.com",
                    jira_token=TOKEN)
    assert len(seen) == 1  # the redirect target was never requested
    assert connections == []
    assert TOKEN not in str(caught.value)


def test_proxies_from_the_environment_are_not_used(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.1:3128")
    opener = issue_source._guarded_opener({443})
    assert not any(isinstance(h, urllib.request.ProxyHandler) for h in opener.handlers)
    assert not any(type(h) is urllib.request.HTTPHandler for h in opener.handlers)


def test_a_slow_reply_is_cut_off_at_the_total_time_limit(monkeypatch):
    clock = iter(range(0, 1000, 10))  # every read takes 10 s
    monkeypatch.setattr(issue_source.time, "monotonic", lambda: next(clock))

    class Drip(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, size=-1):
            return b" "

    with pytest.raises(IssueSourceError, match="did not answer within"):
        fetch_issue("acme/shop#7", opener=lambda request, timeout=None: Drip())


# ---------- the opt-in for a self-hosted copy: ATG_ALLOW_PRIVATE_ISSUE_HOSTS ----------

PRIVATE = ["10.1.2.3", "172.16.0.9", "192.168.1.10", "fd12:3456::1", "127.0.0.1", "::1",
           "::ffff:10.0.0.7"]
ALWAYS_BLOCKED = ["169.254.169.254", "169.254.1.1", "fe80::1", "0.0.0.0", "::", "224.0.0.1",
                  "ff02::1", "240.0.0.1", "255.255.255.255", "100.64.0.1",
                  "::ffff:169.254.169.254", "64:ff9b::a9fe:a9fe"]


@pytest.mark.parametrize("address", PRIVATE)
def test_without_the_opt_in_a_private_address_is_refused_and_the_opt_in_is_named(
    monkeypatch, connections, address
):
    monkeypatch.setattr(issue_source, "_getaddrinfo", _resolver(address))
    with pytest.raises(IssueSourceError, match=OPT_IN) as caught:
        fetch_issue("https://jira.corp.example/browse/SHOP-1",
                    jira_site="https://jira.corp.example", jira_token=TOKEN)
    assert "private or loopback" in str(caught.value)
    assert connections == []
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize("value", ["1", "true", "yes"])
@pytest.mark.parametrize("address", PRIVATE)
def test_with_the_opt_in_a_private_address_is_fetched(monkeypatch, connections, address, value):
    monkeypatch.setenv(OPT_IN, value)
    monkeypatch.setattr(issue_source, "_getaddrinfo", _resolver(address))
    with pytest.raises(IssueSourceError, match="Could not reach"):
        fetch_issue("https://jira.corp.example/browse/SHOP-1")
    assert [sockaddr[0] for sockaddr in connections] == [address]


@pytest.mark.parametrize("address", ALWAYS_BLOCKED)
def test_with_the_opt_in_link_local_metadata_and_reserved_addresses_stay_refused(
    monkeypatch, connections, address
):
    monkeypatch.setenv(OPT_IN, "1")
    monkeypatch.setattr(issue_source, "_getaddrinfo", _resolver(address))
    with pytest.raises(IssueSourceError, match="not a public internet address") as caught:
        fetch_issue("https://jira.corp.example/browse/SHOP-1")
    assert OPT_IN not in str(caught.value)  # the opt-in would not help: do not suggest it
    assert connections == []


@pytest.mark.parametrize("value", ["", "0", "no", "false"])
def test_the_opt_in_is_off_unless_set_to_a_yes_value(monkeypatch, connections, value):
    monkeypatch.setenv(OPT_IN, value)
    monkeypatch.setattr(issue_source, "_getaddrinfo", _resolver("10.0.0.1"))
    with pytest.raises(IssueSourceError, match="private or loopback"):
        fetch_issue("https://jira.corp.example/browse/SHOP-1")
    assert connections == []


def test_with_the_opt_in_a_redirect_to_the_metadata_address_stays_refused(
    monkeypatch, connections
):
    monkeypatch.setenv(OPT_IN, "1")

    def resolve(host, port, *args, **kwargs):
        address = "10.0.0.8" if host == "jira.corp.example" else "169.254.169.254"
        return _resolver(address)(host, port)

    monkeypatch.setattr(issue_source, "_getaddrinfo", resolve)
    seen = _redirecting_handler(monkeypatch, "https://metadata.example/latest/")
    with pytest.raises(IssueSourceError, match="not a public internet address"):
        fetch_issue("https://jira.corp.example/browse/SHOP-1")
    assert len(seen) == 1
    assert connections == []
