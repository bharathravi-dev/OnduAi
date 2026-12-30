import pytest

from app.tools.url_policy import UrlRefused, check_url

ALLOWED = frozenset({"example.com"})


def public(_host):
    return ["93.184.216.34"]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://example.com", "https://example.com/"),
        ("HTTPS://WWW.Example.com:443/a?b=2&a=1&utm_source=x#top", "https://www.example.com/a?a=1&b=2"),
    ],
)
def test_allowed_address_is_normalised(url, expected):
    checked = check_url(url, ALLOWED, public)
    assert checked.canonical == expected
    assert checked.addresses == ("93.184.216.34",)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/",
        "file:///etc/passwd",
        "gopher://example.com/",
        "https://user:pw@example.com/",
        "https://example.com@evil.test/",
        "https://example.com:8443/",
        "https://evil.test/",
        "https://notexample.com/",
        "https://example.com.evil.test/",
        "https://169.254.169.254/",
        "https://[::1]/",
        "https://2130706433/",
        "https://example.com\\@evil.test/",
        "https://exam\nple.com/",
        "https://example.com:bad/",
        "",
        "//example.com/",
    ],
)
def test_unsafe_address_is_refused(url):
    with pytest.raises(UrlRefused):
        check_url(url, ALLOWED, public)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fe80::1%eth0",
        "fc00::1",
        "::ffff:10.0.0.1",
        "64:ff9b::a9fe:a9fe",
        "2002:7f00:1::",
    ],
)
def test_allowed_name_with_a_private_address_is_refused(address):
    with pytest.raises(UrlRefused, match="private"):
        check_url("https://example.com/", ALLOWED, lambda _h: ["93.184.216.34", address])


def test_unresolvable_name_is_refused():
    def fail(_host):
        raise OSError

    for resolver in (fail, lambda _h: []):
        with pytest.raises(UrlRefused):
            check_url("https://example.com/", ALLOWED, resolver)
