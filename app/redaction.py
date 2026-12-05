"""Redaction of sensitive data before anything reaches the browser or an export.

Two mechanisms, applied together:

* structural — a value whose *key* looks sensitive is replaced wholesale;
* pattern    — secrets and personal data recognised inside free text.

Credential contents (credentials_entity.data) and user password hashes are never
selected from the database in the first place, so they never get here at all.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

MASK = "[REDACTED{}]"

_KEY_SUBSTR = (
    "password", "passwd", "passphrase", "secret", "token", "apikey", "authorization", "cookie", "credential",
    "privatekey", "signature", "bearer", "accesskey", "sessionid", "cvv", "cvc", "iban", "tckn", "ssn",
    "cardnumber", "kartno", "sifre", "parola", "kimlikno", "xapikey", "clientsecret", "refreshtoken",
)
_KEY_EXACT = {"auth", "pin", "pass", "key", "otp", "pwd", "jwt", "sid"}


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _tckn(d: str) -> bool:
    if len(d) != 11 or d[0] == "0":
        return False
    n = [int(c) for c in d]
    odd, even = sum(n[0:9:2]), sum(n[1:8:2])
    return (odd * 7 - even) % 10 == n[9] and sum(n[:10]) % 10 == n[10]


def _card(m: re.Match) -> str:
    digits = re.sub(r"\D", "", m.group(0))
    return MASK.format(":card") if 13 <= len(digits) <= 19 and _luhn(digits) else m.group(0)


def _tc(m: re.Match) -> str:
    return MASK.format(":national-id") if _tckn(m.group(0)) else m.group(0)


def _email(m: re.Match) -> str:
    return f"{m.group(1)[0]}***@{m.group(2)}"


_SECRET_WORDS = r"pass(?:word|wd)?|secret|token|api[_-]?key|access[_-]?key|authorization|auth|signature|sig|key|sifre|parola"

# (name, compiled regex, replacement) — order matters: most specific first.
_PATTERNS: list[tuple[str, re.Pattern, Any]] = [
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
     MASK.format(":private-key")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{3,}"), MASK.format(":jwt")),
    ("auth_header", re.compile(r"\b(Bearer|Basic|Token)\s+[A-Za-z0-9._~+/=-]{8,}", re.I), r"\1 " + MASK.format("")),
    ("url_userinfo", re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"), MASK.format("")),
    ("query_secret", re.compile(rf"([?&](?:{_SECRET_WORDS}|access_token|client_secret)=)[^&\s\"'<>]+", re.I),
     r"\1" + MASK.format("")),
    ("kv_secret", re.compile(
        rf"((?<![A-Za-z])[\"']?(?:{_SECRET_WORDS}|client_secret|x-api-key)[\"']?\s*[:=]\s*)"
        r"(\"[^\"]*\"|'[^']*'|[^\s,;&}\]]+)", re.I),
     r"\1" + MASK.format("")),
    ("vendor_key", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{30,}|xox[abprs]-[A-Za-z0-9-]{10,}"
                              r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|glpat-[A-Za-z0-9_-]{16,})"), MASK.format(":key")),
    ("email", re.compile(r"\b([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b"), _email),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,3})?\b"), MASK.format(":iban")),
    ("card", re.compile(r"(?<![\d.])(?:\d[ -]?){12,18}\d(?![\d.])"), _card),
    ("tckn", re.compile(r"(?<!\d)[1-9]\d{10}(?!\d)"), _tc),
    ("phone", re.compile(r"(?<![\w.])(?:\+90|0090|0)?[ ]?\(?5\d{2}\)?[ -]?\d{3}[ -]?\d{2}[ -]?\d{2}(?!\d)"
                         r"|(?<![\w.])\+\d{1,3}[ -]?\(?\d{2,4}\)?[ -]?\d{3}[ -]?\d{2,4}(?:[ -]?\d{2,4})?(?!\d)"),
     MASK.format(":phone")),
    ("long_hex", re.compile(r"\b[A-Fa-f0-9]{32,}\b"), MASK.format(":hex")),
]
_IP = re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])")


class Redactor:
    def __init__(self, *, enabled: bool = True, extra_keys: list[str] | None = None,
                 extra_patterns: list[str] | None = None, redact_ips: bool = False,
                 workflow_names: bool = False, persons: bool = True, salt: str = ""):
        self.enabled = enabled
        self.redact_ips = redact_ips
        self.workflow_names = workflow_names
        self.persons = persons
        self._salt = salt
        self._extra_keys = {re.sub(r"[^a-z0-9]", "", k.lower()) for k in (extra_keys or [])}
        self._extra = [re.compile(p) for p in (extra_patterns or [])]

    @classmethod
    def from_settings(cls, s) -> Redactor:
        from .config import csv
        patterns = json.loads(s.redact_extra_patterns) if s.redact_extra_patterns.strip() else []
        return cls(enabled=s.redaction_enabled, extra_keys=csv(s.redact_extra_keys), extra_patterns=patterns,
                   redact_ips=s.redact_ips, workflow_names=s.redact_workflow_names, persons=s.redact_persons,
                   salt=s.secrets.secret_key.get_secret_value())

    # -- keys ---------------------------------------------------------
    def sensitive_key(self, key: Any) -> bool:
        k = re.sub(r"[^a-z0-9]", "", str(key).lower())
        if not k:
            return False
        return k in _KEY_EXACT or k in self._extra_keys or any(s in k for s in _KEY_SUBSTR) \
            or any(s in k for s in self._extra_keys)

    # -- values -------------------------------------------------------
    def text(self, value: Any) -> Any:
        if not self.enabled or not isinstance(value, str) or not value:
            return value
        out = value
        for rx in self._extra:
            out = rx.sub(MASK.format(""), out)
        for _name, rx, repl in _PATTERNS:
            out = rx.sub(repl, out)
        if self.redact_ips:
            out = _IP.sub(MASK.format(":ip"), out)
        return out

    def data(self, value: Any, _depth: int = 0) -> Any:
        """Recursively redact a JSON-like structure."""
        if not self.enabled:
            return value
        if _depth > 40:
            return MASK.format(":depth")
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                if self.sensitive_key(k) and v not in (None, "", [], {}):
                    out[k] = MASK.format("")
                else:
                    out[k] = self.data(v, _depth + 1)
            return out
        if isinstance(value, (list, tuple)):
            return [self.data(v, _depth + 1) for v in value]
        if isinstance(value, str):
            return self.text(value)
        return value

    def person(self, value: Any) -> Any:
        """Names / e-mail addresses of people (workflow authors)."""
        if not self.enabled or not self.persons or not isinstance(value, str) or not value:
            return value
        masked = self.text(value)
        if masked != value:
            return masked
        return ", ".join(" ".join(w[0] + "." for w in part.split() if w) for part in value.split(","))

    def email(self, value: Any) -> Any:
        """The e-mail address of an n8n user: masked only while people are masked."""
        return self.text(value) if self.persons else value

    def wfname(self, value: Any) -> Any:
        if not self.enabled or not self.workflow_names or not isinstance(value, str) or not value:
            return self.text(value) if self.enabled and isinstance(value, str) else value
        digest = hashlib.sha256((self._salt + value).encode()).hexdigest()[:8]
        return f"workflow-{digest}"

    def apply(self, kind: str, value: Any) -> Any:
        if kind == "text":
            return self.text(value)
        if kind == "json":
            return self.data(value)
        if kind == "person":
            return self.person(value)
        if kind == "wfname":
            return self.wfname(value)
        if kind == "email":
            return self.email(value)
        return value
