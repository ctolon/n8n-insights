"""Authentication: LDAP (search-then-bind with a service account, or direct bind) and local users.

The user's password is only ever used for the bind itself; it is never stored or logged.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import ssl
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from .config import Config, csv

audit = logging.getLogger("ni.audit")


class AuthUnavailable(Exception):
    """The directory could not be reached / the service account could not bind."""


class AuthDenied(Exception):
    """Credentials are valid but the account is not allowed in (not on the allowed list / not in the group)."""


@dataclass
class User:
    username: str
    name: str
    mail: str

    def to_session(self) -> dict:
        return {"u": self.username, "n": self.name, "m": self.mail, "t": int(time.time())}


# ----------------------------------------------------------------------------- local users
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(digest, bytes.fromhex(digest_hex))
    except (ValueError, TypeError):
        return False


_DUMMY = hash_password("dummy-password-for-constant-time")


def local_authenticate(s: Config, username: str, password: str) -> User | None:
    found = None
    for entry in s.secrets.local_users.get_secret_value().split(","):
        parts = entry.strip().split(":")  # user:hash; the older user:role:hash is still accepted, the role is ignored
        if len(parts) in (2, 3) and hmac.compare_digest(parts[0].encode(), username.encode()):
            found = parts
    ok = verify_password(password, found[-1] if found else _DUMMY)  # same work whether or not the user exists
    if not (found and ok):
        return None
    return User(username=found[0], name=found[0], mail="")


# ----------------------------------------------------------------------------- LDAP
def _norm_dn(dn: str) -> str:
    return ",".join(p.strip() for p in dn.lower().split(","))


def _first(attrs: dict, attr: str) -> str:
    v = attrs.get(attr) if attr else None
    if isinstance(v, (list, tuple)):
        v = v[0] if v else ""
    return str(v or "")


def login_allowed(s: Config, login: str) -> bool:
    """Whether a directory login name is on ldap_allowed_users (case-insensitive). No list = no restriction."""
    allowed = {name.casefold() for name in csv(s.ldap_allowed_users)}
    return not allowed or login.strip().casefold() in allowed


def ldap_authenticate(s: Config, username: str, password: str) -> User | None:
    from ldap3 import BASE, NONE, SUBTREE, Connection, Server, Tls
    from ldap3.core.exceptions import LDAPException
    from ldap3.utils.conv import escape_filter_chars
    from ldap3.utils.dn import escape_rdn

    # An empty password turns a simple bind into an anonymous bind, which "succeeds". Never allow it.
    if not username or not password or "\x00" in username:
        return None
    if not s.ldap_url:
        raise AuthUnavailable("NI_LDAP_URL is not configured")

    tls = Tls(validate=ssl.CERT_REQUIRED if s.ldap_tls_verify else ssl.CERT_NONE,
              ca_certs_file=s.ldap_ca_file or None)
    server = Server(s.ldap_url, tls=tls, connect_timeout=s.ldap_timeout, get_info=NONE)

    def connect(dn: str, pw: str) -> Connection:
        conn = Connection(server, user=dn, password=pw, receive_timeout=s.ldap_timeout, raise_exceptions=False)
        conn.open()
        if s.ldap_start_tls and not s.ldap_url.lower().startswith("ldaps://") and not conn.start_tls():
            raise AuthUnavailable("StartTLS failed")
        return conn

    attrs = sorted({a for a in (s.ldap_attr_username, s.ldap_attr_name, s.ldap_attr_mail, s.ldap_group_attr) if a})
    try:
        if s.ldap_bind_dn:
            # search-then-bind: the service account finds the user's DN, then the user's own bind proves the password
            svc = connect(s.ldap_bind_dn, s.secrets.ldap_bind_password.get_secret_value())
            if not svc.bind():
                raise AuthUnavailable(f"service account bind failed: {svc.result.get('description')}")
            try:
                flt = s.ldap_user_filter.format(username=escape_filter_chars(username))
                svc.search(s.ldap_user_base, flt, search_scope=SUBTREE, attributes=attrs, size_limit=2)
                entries = [e for e in svc.response or [] if e.get("type") == "searchResEntry"]
                if len(entries) != 1:
                    return None
                user_dn, found = entries[0]["dn"], entries[0].get("attributes", {})
                uc = connect(user_dn, password)
                try:
                    if not uc.bind():
                        return None
                finally:
                    uc.unbind()
                groups = _groups(s, svc, user_dn, found, SUBTREE)
            finally:
                svc.unbind()
        elif s.ldap_user_dn_template:
            user_dn = s.ldap_user_dn_template.format(username=escape_rdn(username))
            uc = connect(user_dn, password)
            try:
                if not uc.bind():
                    return None
                uc.search(user_dn, "(objectClass=*)", search_scope=BASE, attributes=attrs)
                entries = [e for e in uc.response or [] if e.get("type") == "searchResEntry"]
                found = entries[0].get("attributes", {}) if entries else {}
                groups = _groups(s, uc, user_dn, found, SUBTREE)
            finally:
                uc.unbind()
        else:
            raise AuthUnavailable("configure NI_LDAP_BIND_DN (search-then-bind) or NI_LDAP_USER_DN_TEMPLATE (direct bind)")
    except LDAPException as exc:
        raise AuthUnavailable(f"LDAP error: {type(exc).__name__}") from exc

    # Both checks run after the password was proven, so a denial tells nothing to someone guessing names.
    # The list is matched on the directory's own login attribute, not on what was typed: with a filter such as
    # (|(uid={username})(mail={username})) the typed value may be something else than the login name.
    login = _first(found, s.ldap_attr_username) or username
    if not login_allowed(s, login):
        raise AuthDenied("not on the allowed users list")
    if s.ldap_required_group and _norm_dn(s.ldap_required_group) not in groups:
        raise AuthDenied("not a member of the required group")
    return User(username=login, name=_first(found, s.ldap_attr_name) or login, mail=_first(found, s.ldap_attr_mail))


def _groups(s: Config, conn, user_dn: str, attrs: dict, subtree) -> set[str]:
    from ldap3.utils.conv import escape_filter_chars
    groups: set[str] = set()
    raw = attrs.get(s.ldap_group_attr) if s.ldap_group_attr else None
    if isinstance(raw, str):
        raw = [raw]
    for g in raw or []:
        groups.add(_norm_dn(str(g)))
    if s.ldap_group_filter and s.ldap_group_base:
        flt = s.ldap_group_filter.format(user_dn=escape_filter_chars(user_dn))
        conn.search(s.ldap_group_base, flt, search_scope=subtree, attributes=[], size_limit=500)
        for e in conn.response or []:
            if e.get("type") == "searchResEntry":
                groups.add(_norm_dn(e["dn"]))
    return groups


# ----------------------------------------------------------------------------- entry point + throttling
class LoginThrottle:
    def __init__(self, max_attempts: int, window_minutes: int):
        self.max, self.window = max_attempts, window_minutes * 60
        self._hits: dict[str, deque] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque:
        q = self._hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def blocked(self, *keys: str) -> bool:
        now = time.time()
        return any(len(self._prune(k, now)) >= self.max for k in keys)

    def fail(self, *keys: str) -> None:
        now = time.time()
        for k in keys:
            self._prune(k, now).append(now)
        if len(self._hits) > 20_000:
            self._hits.clear()

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)


def authenticate(s: Config, username: str, password: str) -> User | None:
    username = (username or "").strip()
    if len(username) > 128 or len(password or "") > 1024:
        return None
    if s.auth_mode == "ldap":
        user = ldap_authenticate(s, username, password)
        if user is None and s.secrets.local_users.get_secret_value():  # optional break-glass local account
            user = local_authenticate(s, username, password)
        return user
    if s.auth_mode == "local":
        return local_authenticate(s, username, password)
    return None


if __name__ == "__main__":  # python -m app.auth  -> prints a hash for NI_LOCAL_USERS
    import getpass
    print(hash_password(getpass.getpass("Password: ")))
