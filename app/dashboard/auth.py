"""Dashboard logins: salted PIN hashes, a signed session cookie, and a lock-out after repeated failures."""

from __future__ import annotations

import hashlib
import hmac
import os
import time

from itsdangerous import BadSignature, URLSafeTimedSerializer

SESSION_DAYS = 30
MAX_FAILURES = 5
LOCK_SECONDS = 10 * 60
ACCOUNT_MAX_FAILURES = 10
ACCOUNT_LOCK_SECONDS = 15 * 60
_ACCOUNT_SCOPE_IP = "__account__"
ADMIN_USERNAME = "admin"  # the admin's password is the client's dashboard secret (client.yaml dashboard.password_secret)


def hash_pin(pin: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_pin(pin: str, stored: str) -> bool:
    try:
        scheme, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        check = hashlib.scrypt(pin.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
        return hmac.compare_digest(check.hex(), digest)
    except ValueError:
        return False


def same_secret(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


class Sessions:
    """Signed, expiring cookie value holding the client id and username."""

    def __init__(self, secret: str) -> None:
        self._signer = URLSafeTimedSerializer(secret, salt="dashboard-session")

    def make(self, client_id: str, username: str, auth_version: int = 1) -> str:
        return self._signer.dumps({"c": client_id, "u": username, "v": int(auth_version or 1)})

    def read_session(self, token: str | None, client_id: str) -> tuple[str, int] | None:
        """Return (username, auth_version) for a valid, unexpired cookie for this client, else None."""
        if not token:
            return None
        try:
            data = self._signer.loads(token, max_age=SESSION_DAYS * 86400)
        except BadSignature:
            return None
        if data.get("c") != client_id or not data.get("u"):
            return None
        return str(data["u"]), int(data.get("v", 1) or 1)

    def read(self, token: str | None, client_id: str) -> str | None:
        """The username in a valid, unexpired cookie made for this client, else None."""
        parsed = self.read_session(token, client_id)
        return parsed[0] if parsed else None

    def csrf_token(self, session_cookie: str, client_id: str, username: str) -> str:
        """Deterministic HMAC CSRF token bound to the current signed session cookie."""
        secret = self._signer.secret_key
        key_bytes = secret[-1] if isinstance(secret, list) else secret
        if isinstance(key_bytes, str):
            key_bytes = key_bytes.encode()
        msg = f"csrf:{client_id}:{username}:{session_cookie}".encode()
        return hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()[:32]

    def verify_csrf(self, session_cookie: str | None, client_id: str, username: str, provided: str | None) -> bool:
        if not session_cookie or not provided:
            return False
        expected = self.csrf_token(session_cookie, client_id, username)
        return hmac.compare_digest(expected, provided.strip())


class LoginThrottle:
    """5 wrong PINs in a row lock that username (from that address) for 10 minutes."""

    def __init__(self, repo=None, *, now_fn=None) -> None:
        self._repo = repo
        self._now = now_fn or time.time
        self._failures: dict[tuple[str, str], tuple[int, float]] = {}

    def _is_scope_locked(self, ip: str, username: str, max_failures: int, now: float) -> bool:
        if self._repo is not None and hasattr(self._repo, "get_login_attempt"):
            count, locked_until = self._repo.get_login_attempt(username, ip)
            if count >= max_failures and locked_until > now:
                return True
            if count >= max_failures and locked_until <= now:
                self._repo.clear_login_attempts(username, ip)
            return False
        count, locked_until = self._failures.get((ip, username), (0, 0.0))
        if count >= max_failures and locked_until > now:
            return True
        if count >= max_failures:
            del self._failures[(ip, username)]
        return False

    def _record_scope_failure(self, ip: str, username: str, max_failures: int, lock_seconds: int, now: float) -> None:
        if self._repo is not None and hasattr(self._repo, "record_login_failure"):
            self._repo.record_login_failure(username, ip, now, max_failures, lock_seconds)
            return
        count, locked_until = self._failures.get((ip, username), (0, 0.0))
        if count >= max_failures and locked_until <= now:
            count = 0
        new_count = count + 1
        new_lock = (now + lock_seconds) if new_count >= max_failures else 0.0
        self._failures[(ip, username)] = (new_count, new_lock)

    def _clear_scope(self, ip: str, username: str) -> None:
        if self._repo is not None and hasattr(self._repo, "clear_login_attempts"):
            self._repo.clear_login_attempts(username, ip)
            return
        self._failures.pop((ip, username), None)

    def locked(self, key: tuple[str, str]) -> bool:
        ip, username = key
        now = float(self._now())
        return (
            self._is_scope_locked(ip, username, MAX_FAILURES, now)
            or self._is_scope_locked(_ACCOUNT_SCOPE_IP, username, ACCOUNT_MAX_FAILURES, now)
        )

    def failed(self, key: tuple[str, str]) -> None:
        ip, username = key
        now = float(self._now())
        self._record_scope_failure(ip, username, MAX_FAILURES, LOCK_SECONDS, now)
        self._record_scope_failure(_ACCOUNT_SCOPE_IP, username, ACCOUNT_MAX_FAILURES, ACCOUNT_LOCK_SECONDS, now)

    def ok(self, key: tuple[str, str]) -> None:
        ip, username = key
        self._clear_scope(ip, username)
        self._clear_scope(_ACCOUNT_SCOPE_IP, username)
