"""The KOSync requests LORE makes, and nothing else.

Implemented from the protocol's description (lore.kosync), not from any
AGPL source. Every request sends `Accept: application/vnd.koreader.v1+json`:

- `GET {base}/users/auth`: 200 `{"authorized": "OK"}` when the credentials
  are good, 401 when not (Test connection);
- `GET {base}/syncs/progress/{document}`: `{document, percentage, progress,
  device, device_id, timestamp}`, or `{}` when the server has nothing for it.

- `PUT {base}/syncs/progress` `{document, progress, percentage, device,
  device_id}`: the web reader's position, sent when the reader moves.

LORE never registers a user (`POST /users/create`).

Two ways to sign in (`mode`):

- STANDARD (koreader-sync-server, Booklore at `/api/koreader`, Komga at
  `/koreader` with an API key as the user name, Kavita with its key in the
  path): `x-auth-user: <user name>` and `x-auth-key: <lowercase hex
  md5(password)>`, so only the MD5 is ever stored;
- CWA, Calibre-Web Automated (`/kosync`): HTTP Basic auth with the password
  itself (its cps/progress_syncing/protocols/kosync.py checks the
  Authorization header against the Calibre-Web user, and ignores the x-auth
  headers). Its database keeps `percentage` as 0-100; current versions turn
  it back into a 0-1 fraction on GET, the very first one did not, so a
  value above 1 is read as 0-100 (`fraction`).

Redirects are never followed, and the guard (lore.kosync.guard) sees every
request. Timeouts are short: a sync must never hold an answer up for long.
"""
from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx

from lore.kosync.guard import AddressRefused, AnyAddress, PublicOnly
from lore.kosync.hashing import BINARY, valid_document

def _certificate_refused(exc: BaseException) -> bool:
    """Whether a connection failed on the server's TLS certificate."""
    import ssl
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(exc):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


STANDARD = "standard"
CWA = "cwa"
AUTH_MODES = (STANDARD, CWA)
ACCEPT = "application/vnd.koreader.v1+json"
TIMEOUT_S = 4.0


def auth_key(password: str) -> str:
    """What the standard protocol sends for a password: its MD5, lowercase hex."""
    return hashlib.md5(password.encode("utf-8"), usedforsecurity=False).hexdigest()


@dataclass(frozen=True)
class Account:
    """A reader's sync settings. `secret` is md5(password) in STANDARD mode
    and the password itself in CWA mode; it is never shown back."""

    base_url: str
    username: str
    mode: str = STANDARD
    hash_method: str = BINARY
    secret: str = field(default="", repr=False)


@dataclass(frozen=True)
class Remote:
    """One document's progress on the server. `percentage` is a 0-1 fraction."""

    document: str
    percentage: float | None
    progress: str | None
    device: str | None
    timestamp: int | None


class SyncError(Exception):
    """A request that did not work; `message` is in plain words, never a secret."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def fraction(value) -> float | None:
    """The server's percentage as a 0-1 fraction: a value above 1 is 0-100."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number < 0:
        return None
    if number > 1.0:
        number /= 100.0
    return min(number, 1.0)


class KosyncClient:
    def __init__(self, account: Account, *, guard: AnyAddress | PublicOnly | None = None,
                 transport: httpx.BaseTransport | None = None,
                 timeout: float = TIMEOUT_S) -> None:
        self.account = account
        self._guard = guard or AnyAddress()
        self._guard.check_base(account.base_url)
        self._base = account.base_url.strip().rstrip("/")
        self._http = httpx.Client(transport=self._guard.transport(transport),
                                  timeout=timeout, follow_redirects=False)

    def __enter__(self) -> "KosyncClient":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": ACCEPT}
        if self.account.mode == CWA:
            token = f"{self.account.username}:{self.account.secret}".encode("utf-8")
            headers["Authorization"] = "Basic " + base64.b64encode(token).decode("ascii")
        else:
            headers["x-auth-user"] = self.account.username
            headers["x-auth-key"] = self.account.secret
        return headers

    def _get(self, path: str, *, missing: tuple[int, ...] = ()) -> httpx.Response | None:
        return self._request("GET", path, missing=missing)

    def _request(self, method: str, path: str, *, body: dict | None = None,
                 missing: tuple[int, ...] = ()) -> httpx.Response | None:
        """The server's answer to `method` `path`; None for a status in `missing`
        (how a server says it has nothing there)."""
        try:
            response = self._http.request(method, self._base + path, headers=self._headers(),
                                          json=body)
        except AddressRefused as exc:
            raise SyncError("address_refused", str(exc)) from None
        except httpx.TimeoutException:
            raise SyncError("timeout", "The sync server took too long to answer.") from None
        except httpx.HTTPError as exc:
            if _certificate_refused(exc):
                fix = ("The sync server needs a certificate from a real authority"
                       " (e.g. Let's Encrypt) to be reached from here."
                       if self._guard.hosted else
                       "On your own server, set LORE_KOSYNC_TRUST_SELF_SIGNED=1, or put the"
                       " sync server behind a reverse proxy with a real certificate.")
                raise SyncError("certificate", "The sync server's certificate isn't trusted"
                                f" (a self-signed certificate?). {fix}") from None
            raise SyncError("unreachable", "Couldn't reach the sync server. Check the address"
                                           " and that the server is running.") from None
        if response.status_code in (401, 403):
            raise SyncError("unauthorized", "The sync server refused the user name or"
                                            " password.")
        if 300 <= response.status_code < 400:
            raise SyncError("redirect", "The sync server sent LORE somewhere else. Use the"
                                        " address it moved to, including its path.")
        if response.status_code in missing:
            return None
        if response.status_code == 404:
            raise SyncError("not_found", "No sync server answered at that address. Check its"
                                         " path (for example /kosync or /api/koreader).")
        if response.status_code >= 400:
            raise SyncError("server_error", f"The sync server answered with an error"
                                            f" ({response.status_code}).")
        return response

    def check_auth(self) -> None:
        """Raises SyncError unless the server accepts the credentials."""
        response = self._get("/users/auth")
        try:
            body = response.json()
        except ValueError:
            body = None
        # {"authorized": "OK"}: koreader-sync-server, Booklore, Komga. Kavita
        # (#42) signs in with the API key in the path and answers with who
        # that is, {"username": "admin"}; a 200 there already means the key
        # is good.
        signed_in = isinstance(body, dict) and (
            str(body.get("authorized", "")).upper() == "OK"
            or (isinstance(body.get("username"), str) and body["username"].strip() != ""))
        if not signed_in:
            raise SyncError("not_kosync", "Something answered at that address, but it isn't"
                                          " a KOReader sync server.")

    def progress(self, document: str) -> Remote | None:
        """The server's progress for `document`, or None when it has none."""
        if not valid_document(document):
            raise SyncError("bad_document", "That book's id can't be sent to the server.")
        # A book the server doesn't have: {} (koreader-sync-server), or 400
        # "file not found" (Kavita, #42) or 404. The address itself was
        # checked by Test connection, so a 404 here means the document.
        response = self._get("/syncs/progress/" + quote(document, safe=""), missing=(400, 404))
        if response is None:
            return None
        try:
            body = response.json()
        except ValueError:
            raise SyncError("not_kosync", "The sync server's answer could not be read.") from None
        if not isinstance(body, dict) or not body or body.get("progress") in (None, "") \
                and body.get("percentage") is None:
            return None
        stamp = body.get("timestamp")
        try:
            stamp = int(stamp) if stamp is not None and not isinstance(stamp, bool) else None
        except (TypeError, ValueError):
            stamp = None
        progress = body.get("progress")
        return Remote(document=str(body.get("document") or document),
                      percentage=fraction(body.get("percentage")),
                      progress=None if progress is None else str(progress)[:2000],
                      device=str(body["device"])[:100] if body.get("device") else None,
                      timestamp=stamp)

    def push(self, document: str, *, percentage: float, progress: str, device: str,
             device_id: str) -> int | None:
        """Send the reader's position for `document`; the server's timestamp for it, if it says."""
        if not valid_document(document):
            raise SyncError("bad_document", "That book's id can't be sent to the server.")
        response = self._request("PUT", "/syncs/progress", body={
            "document": document, "progress": progress, "percentage": percentage,
            "device": device, "device_id": device_id})
        try:
            stamp = response.json().get("timestamp") if response is not None else None
        except (ValueError, AttributeError):
            return None
        return int(stamp) if isinstance(stamp, (int, float)) and not isinstance(stamp, bool) else None
