"""The KOSync client and the hosted site's address guard, against a fake server."""
import base64
import hashlib
import json

import httpx
import pytest

from lore.kosync.client import CWA, STANDARD, Account, KosyncClient, SyncError, auth_key, fraction
from lore.kosync.guard import AddressRefused, AnyAddress, PublicOnly, public_ip


def server(routes: dict, seen: list | None = None):
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        status, body = routes.get(request.url.path, (404, {"message": "nope"}))
        return httpx.Response(status, content=json.dumps(body).encode(),
                              headers={"content-type": "application/json"})
    return httpx.MockTransport(handle)


STD = Account("http://sync.lan:7200", "ann", STANDARD, secret=auth_key("pw"))


def test_auth_sends_the_koreader_headers_and_the_md5_of_the_password():
    seen = []
    with KosyncClient(STD, transport=server({"/users/auth": (200, {"authorized": "OK"})}, seen)) as c:
        c.check_auth()
    r = seen[0]
    assert r.method == "GET" and str(r.url) == "http://sync.lan:7200/users/auth"
    assert r.headers["accept"] == "application/vnd.koreader.v1+json"
    assert r.headers["x-auth-user"] == "ann"
    assert r.headers["x-auth-key"] == hashlib.md5(b"pw").hexdigest()
    assert "authorization" not in r.headers


def test_a_refused_login_is_said_plainly():
    with KosyncClient(STD, transport=server({"/users/auth": (401, {"message": "Unauthorized"})})) as c:
        with pytest.raises(SyncError) as err:
            c.check_auth()
    assert err.value.code == "unauthorized" and "pw" not in err.value.message


def test_a_wrong_path_and_a_non_kosync_answer():
    with KosyncClient(STD, transport=server({})) as c:
        with pytest.raises(SyncError) as err:
            c.check_auth()
    assert err.value.code == "not_found"
    with KosyncClient(STD, transport=server({"/users/auth": (200, {"hello": 1})})) as c:
        with pytest.raises(SyncError) as err:
            c.check_auth()
    assert err.value.code == "not_kosync"


def test_progress_of_a_document_and_none():
    body = {"document": "abc", "percentage": 0.42, "progress": "/body/DocFragment[3].0",
            "device": "Kobo", "device_id": "x", "timestamp": 1700000000}
    t = server({"/base/syncs/progress/abc": (200, body), "/base/syncs/progress/def": (200, {})})
    acct = Account("http://h/base/", "ann", STANDARD, secret="k")
    with KosyncClient(acct, transport=t) as c:
        got = c.progress("abc")
        assert got.percentage == 0.42 and got.progress == "/body/DocFragment[3].0"
        assert got.timestamp == 1700000000 and got.device == "Kobo"
        assert c.progress("def") is None
        with pytest.raises(SyncError):
            c.progress("../users")


def test_redirects_are_never_followed():
    def handle(request):
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})
    with KosyncClient(STD, transport=httpx.MockTransport(handle)) as c:
        with pytest.raises(SyncError) as err:
            c.check_auth()
    assert err.value.code == "redirect"


def test_cwa_uses_basic_auth_and_its_percentage_may_be_0_to_100():
    seen = []
    body = {"document": "abc", "percentage": 45.67, "progress": "/body/DocFragment[2].0",
            "device": "KOReader", "timestamp": 1700000001}
    t = server({"/kosync/users/auth": (200, {"authorized": "OK"}),
                "/kosync/syncs/progress/abc": (200, body)}, seen)
    acct = Account("https://cwa.example/kosync", "Ann", CWA, secret="pa:ss")
    with KosyncClient(acct, transport=t) as c:
        c.check_auth()
        got = c.progress("abc")
    assert got.percentage == pytest.approx(0.4567)
    auth = seen[0].headers["authorization"]
    assert auth == "Basic " + base64.b64encode(b"Ann:pa:ss").decode()
    assert "x-auth-key" not in seen[0].headers
    assert seen[0].headers["accept"] == "application/vnd.koreader.v1+json"


def test_fraction():
    assert fraction(0.5) == 0.5 and fraction(1) == 1.0 and fraction("0.25") == 0.25
    assert fraction(99.5) == pytest.approx(0.995) and fraction(100) == 1.0
    assert fraction(None) is None and fraction("x") is None and fraction(-1) is None
    assert fraction(True) is None


# --- the hosted site's guard ---------------------------------------------------------

@pytest.mark.parametrize("ip", ["10.0.0.5", "172.16.3.4", "192.168.1.9", "127.0.0.1",
                                "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
                                "::1", "fe80::1", "fd00:ec2::254", "::ffff:127.0.0.1",
                                "2002:7f00:1::"])
def test_inner_addresses_are_not_public(ip):
    assert not public_ip(ip)


def test_public_addresses_are():
    assert public_ip("93.184.216.34") and public_ip("2606:2800:220:1:248:1893:25c8:1946")


def resolver(table):
    def resolve(host, port):
        return table[host]() if callable(table[host]) else table[host]
    return resolve


def test_hosted_needs_https_and_public_addresses():
    guard = PublicOnly(resolver({"sync.example": ["93.184.216.34"],
                                 "inner.example": ["10.1.2.3"],
                                 "mixed.example": ["93.184.216.34", "127.0.0.1"]}))
    guard.check_base("https://sync.example/kosync")
    for url in ("http://sync.example", "https://inner.example", "https://mixed.example",
                "https://127.0.0.1", "https://[::1]:8443", "https://169.254.169.254/latest",
                "https://ann:pw@sync.example", "ftp://sync.example"):
        with pytest.raises(AddressRefused):
            guard.check_base(url)


def test_self_host_and_local_allow_the_lan():
    AnyAddress().check_base("http://192.168.1.20:7200")
    with pytest.raises(AddressRefused):
        AnyAddress().check_base("file:///etc/passwd")


def test_hosted_checks_every_request_and_connects_to_the_checked_address():
    answers = iter([["93.184.216.34"], ["10.0.0.1"]])  # DNS rebinding after the first check
    guard = PublicOnly(resolver({"sync.example": lambda: next(answers)}))
    seen = []
    t = server({"/users/auth": (200, {"authorized": "OK"})}, seen)
    # check_base is the first resolution; the request is the second.
    client = KosyncClient(Account("https://sync.example", "ann", secret="k"), guard=guard,
                          transport=t)
    with pytest.raises(SyncError) as err:
        client.check_auth()
    assert err.value.code == "address_refused" and not seen
    client.close()

    guard = PublicOnly(resolver({"sync.example": ["93.184.216.34"]}))
    with KosyncClient(Account("https://sync.example", "ann", secret="k"), guard=guard,
                      transport=t) as c:
        c.check_auth()
    req = seen[-1]
    assert req.url.host == "93.184.216.34"
    assert req.headers["host"] == "sync.example"
    assert req.extensions["sni_hostname"] == "sync.example"


def test_a_refused_address_fails_before_any_request():
    guard = PublicOnly(resolver({"inner.example": ["192.168.0.2"]}))
    with pytest.raises(AddressRefused):
        KosyncClient(Account("https://inner.example", "a", secret="k"), guard=guard,
                     transport=server({}))


def test_self_signed_certificates_are_trusted_only_when_asked_and_never_hosted():
    # The official koreader-sync-server image serves https with a self-signed
    # certificate (checked against koreader/kosync, 2026-11-30): unreachable
    # on a LAN unless the self-host owner opts in.
    import ssl

    from lore.kosync.guard import AnyAddress, PublicOnly
    from lore.kosync.service import guard_for

    def verifies(guard) -> bool:
        transport = guard.transport()
        return transport._pool._ssl_context.verify_mode == ssl.CERT_REQUIRED

    assert verifies(guard_for(False, False, env={}))                       # local, default
    assert not verifies(guard_for(False, False, env={"LORE_KOSYNC_TRUST_SELF_SIGNED": "1"}))
    assert not verifies(guard_for(True, True, env={"LORE_KOSYNC_TRUST_SELF_SIGNED": "true"}))
    hosted = guard_for(True, False, env={"LORE_KOSYNC_TRUST_SELF_SIGNED": "1"})
    assert isinstance(hosted, PublicOnly) and not isinstance(hosted, AnyAddress)


def test_a_refused_certificate_says_so_with_the_fix_for_the_mode():
    import ssl

    from lore.kosync.client import Account, KosyncClient, SyncError
    from lore.kosync.guard import AnyAddress, PublicOnly

    def refuse(request):
        raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] self-signed certificate",
                                 request=request) from ssl.SSLCertVerificationError()

    account = Account("https://sync.example.com", "ann", "standard", "binary", "k")
    local = KosyncClient(account, guard=AnyAddress(), transport=httpx.MockTransport(refuse))
    with pytest.raises(SyncError) as e:
        local.check_auth()
    assert e.value.code == "certificate" and "LORE_KOSYNC_TRUST_SELF_SIGNED" in e.value.message
    hosted = KosyncClient(account, guard=PublicOnly(lambda h, p: ["93.184.216.34"]),
                          transport=httpx.MockTransport(refuse))
    with pytest.raises(SyncError) as e:
        hosted.check_auth()
    assert e.value.code == "certificate" and "LORE_KOSYNC" not in e.value.message


def test_kavita_says_who_signed_in_and_400_for_a_book_it_does_not_have():
    # #42 (Kavita 1.102.4): /users/auth answers {"username": ...} (the API key
    # in the path signs in), and an unknown document is 400 "file not found",
    # not koreader-sync-server's empty {}.
    base = "/api/koreader/KEY123"
    known = {"document": "abc", "percentage": 0.25, "progress": "/body/DocFragment[4].0",
             "device": "Kobo", "timestamp": 1700000000}
    t = server({f"{base}/users/auth": (200, {"username": "admin"}),
                f"{base}/syncs/progress/abc": (200, known),
                f"{base}/syncs/progress/def": (400, {"message": "file not found"})})
    acct = Account(f"https://kavita.example.com{base}", "admin", STANDARD, secret="k")
    with KosyncClient(acct, transport=t) as c:
        c.check_auth()                              # no longer "isn't a KOReader sync server"
        assert c.progress("abc").percentage == 0.25
        assert c.progress("def") is None            # "not found on the server", not an error


def test_an_empty_username_is_still_not_a_sync_server():
    with KosyncClient(STD, transport=server({"/users/auth": (200, {"username": ""})})) as c:
        with pytest.raises(SyncError) as err:
            c.check_auth()
    assert err.value.code == "not_kosync"


def test_a_full_sync_with_a_wrong_address_is_an_error_not_every_book_missing(tmp_path):
    from lore.kosync.service import KosyncService

    class Store:
        recorded = []

        def get(self, user_id):
            from lore.kosync.accounts import Stored
            return Stored(Account("http://h/wrong", "ann", STANDARD, secret="k"), None, None)

        def record(self, user_id, when, error):
            Store.recorded.append(error)

    service = KosyncService(Store(), AnyAddress(), transport=server({}))   # 404 everywhere
    report = service.sync("u", tmp_path / "lore.db")
    assert report.error and report.error_code == "not_found"
    assert Store.recorded and Store.recorded[-1] == report.error
