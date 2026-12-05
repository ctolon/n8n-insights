"""Reading n8n's execution payload (execution_data.data, "flatted" JSON) and workflow node lists.

Only structure is extracted: node names, timings, item counts and the error. Item
contents are touched solely by ``preview`` and only when payload previews are enabled.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any


class Flat:
    """Lazy reader for flatted JSON: inside containers, every string is an index into the top array."""

    def __init__(self, raw: str | list):
        arr = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        self.flat = isinstance(arr, list)
        self.a = arr if self.flat else [arr]
        self.root = self.a[0] if self.a else None

    def d(self, v: Any) -> Any:
        if self.flat and isinstance(v, str):
            try:
                return self.a[int(v)]
            except (ValueError, IndexError):
                return v
        return v

    def get(self, obj: Any, *path: Any) -> Any:
        cur = obj
        for key in path:
            if isinstance(cur, dict):
                if key not in cur:
                    return None
                cur = self.d(cur[key])
            elif isinstance(cur, list) and isinstance(key, int) and -len(cur) <= key < len(cur):
                cur = self.d(cur[key])
            else:
                return None
        return cur

    def items(self, obj: Any):
        if isinstance(obj, dict):
            for k, v in obj.items():
                yield k, self.d(v)

    def each(self, obj: Any):
        if isinstance(obj, list):
            for v in obj:
                yield self.d(v)

    def preview(self, v: Any, depth: int = 5, width: int = 12, strlen: int = 300) -> Any:
        """Bounded materialisation (cycle-safe by depth)."""
        if isinstance(v, str):
            return v if len(v) <= strlen else v[:strlen] + "…"
        if depth <= 0:
            return "…" if isinstance(v, (dict, list)) else v
        if isinstance(v, dict):
            out = {k: self.preview(self.d(x), depth - 1, width, strlen) for k, x in list(v.items())[:width]}
            if len(v) > width:
                out["…"] = f"+{len(v) - width}"
            return out
        if isinstance(v, list):
            out = [self.preview(self.d(x), depth - 1, width, strlen) for x in v[:width]]
            if len(v) > width:
                out.append(f"… +{len(v) - width}")
            return out
        return v


# --------------------------------------------------------------------------- errors
_CATEGORIES: list[tuple[str, re.Pattern]] = [
    ("canceled", re.compile(r"cancel+ed|manually stopped|execution was cancel", re.I)),
    ("authentication", re.compile(r"\b40[13]\b|unauthori[sz]ed|forbidden|invalid (?:credentials?|api key|token)|"
                                    r"authentication|token (?:has )?expired|access denied|permission", re.I)),
    ("rate limit", re.compile(r"\b429\b|rate.?limit|too many requests|quota", re.I)),
    ("timeout", re.compile(r"time(?:d)?.?out|ETIMEDOUT|ESOCKETTIMEDOUT|deadline exceeded", re.I)),
    ("network", re.compile(r"ECONNREFUSED|ENOTFOUND|ECONNRESET|EAI_AGAIN|EHOSTUNREACH|socket hang up|getaddrinfo|"
                      r"network|connection (?:refused|reset|closed|lost)|certificate|SSL|TLS", re.I)),
    ("upstream 5xx", re.compile(r"\b50[0234]\b|internal server error|bad gateway|service unavailable|gateway time", re.I)),
    ("not found", re.compile(r"\b404\b|not found|does not exist|no such", re.I)),
    ("memory", re.compile(r"out of memory|heap|allocation failed|ENOMEM", re.I)),
    ("code", re.compile(r"ReferenceError|TypeError|SyntaxError|RangeError|is not defined|is not a function|"
                       r"cannot read propert|undefined|unexpected token", re.I)),
    ("data / validation", re.compile(r"\b4(?:00|22)\b|bad request|invalid|required|missing|validation|malformed|"
                                  r"unexpected|parse|json", re.I)),
    ("configuration", re.compile(r"credentials? (?:not|could not|are not)|not configured|no trigger|"
                                r"workflow (?:could not|has no)|node type|unknown node|disabled", re.I)),
]

_NORMALISERS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"https?://[^\s\"'<>)]+"), "<url>"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "<email>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b[0-9a-f]{16,}\b", re.I), "<hex>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"), "<ts>"),
    (re.compile(r"\"[^\"]{0,200}\"|'[^']{0,200}'|`[^`]{0,200}`"), "<str>"),
    (re.compile(r"\b\d+(?:\.\d+)?\b"), "<n>"),
    (re.compile(r"\s+"), " "),
]


def categorize(message: str | None, http_code: Any = None, status: str | None = None) -> str:
    text = f"{http_code or ''} {message or ''}"
    if status == "canceled":
        return "canceled"
    for name, rx in _CATEGORIES:
        if rx.search(text):
            return name
    return "other" if (message or "").strip() else "unknown"


def fingerprint(message: str | None, node_type: str | None, error_name: str | None) -> str:
    """Group errors by what broke, not by the exact text: volatile parts are normalised away."""
    norm = (message or "").strip().lower()[:600]
    for rx, repl in _NORMALISERS:
        norm = rx.sub(repl, norm)
    basis = f"{node_type or ''}|{error_name or ''}|{norm.strip()}"
    return hashlib.sha1(basis.encode("utf-8", "replace")).hexdigest()[:12]


def _error_fields(f: Flat, err: Any) -> dict:
    node = f.get(err, "node")
    msg = f.get(err, "message")
    desc = f.get(err, "description")
    messages = f.get(err, "messages")
    if not isinstance(msg, str):
        msg = None
    if not msg and isinstance(messages, list) and messages:
        first = f.d(messages[0])
        msg = first if isinstance(first, str) else None
    code = f.get(err, "httpCode")
    return {
        "message": msg,
        "description": desc if isinstance(desc, str) else None,
        "error_name": (f.get(err, "name") if isinstance(f.get(err, "name"), str) else None),
        "http_code": str(code) if code not in (None, "") else None,
        "node_name": (f.get(node, "name") if isinstance(node, dict) else None),
        "node_type": (f.get(node, "type") if isinstance(node, dict) else None),
        "stack": (f.get(err, "stack") if isinstance(f.get(err, "stack"), str) else None),
    }


def summarize_error(raw: str | list | None, status: str | None = None) -> dict:
    """The error of one execution, or a dict of Nones when the payload holds none."""
    empty = {"message": None, "description": None, "error_name": None, "http_code": None,
             "node_name": None, "node_type": None, "stack": None}
    if not raw:
        info = dict(empty)
    else:
        try:
            f = Flat(raw)
            rd = f.get(f.root, "resultData")
            err = f.get(rd, "error")
            info = _error_fields(f, err) if isinstance(err, dict) else dict(empty)
            last = f.get(rd, "lastNodeExecuted")
            if not info["node_name"] and isinstance(last, str):
                info["node_name"] = last
            if not info["message"]:
                # errors recorded on a node run without failing the whole execution
                for name, runs in f.items(f.get(rd, "runData")):
                    for run in f.each(runs):
                        e = f.get(run, "error")
                        if isinstance(e, dict):
                            info = _error_fields(f, e)
                            info["node_name"] = info["node_name"] or name
                            break
                    if info["message"]:
                        break
        except (ValueError, TypeError, AttributeError):
            info = dict(empty)
            info["message"] = "(execution data could not be read)"
    info["category"] = categorize(info["message"], info["http_code"], status)
    info["fingerprint"] = fingerprint(info["message"], info["node_type"], info["error_name"])
    return info


def trace(raw: str | list | None, with_preview: bool = False) -> dict:
    """Node-level trace of one execution: order, timing, status, item counts."""
    out: dict = {"nodes": [], "last_node": None, "error": None}
    if not raw:
        return out
    f = Flat(raw)
    rd = f.get(f.root, "resultData")
    last = f.get(rd, "lastNodeExecuted")
    out["last_node"] = last if isinstance(last, str) else None
    err = f.get(rd, "error")
    if isinstance(err, dict):
        out["error"] = _error_fields(f, err)
    for name, runs in f.items(f.get(rd, "runData")):
        for idx, run in enumerate(f.each(runs)):
            if not isinstance(run, dict):
                continue
            items = 0
            main = f.get(run, "data", "main")
            sample = None
            for branch in f.each(main):
                if isinstance(branch, list):
                    items += len(branch)
                    if with_preview and sample is None and branch:
                        sample = f.preview(f.get(f.d(branch[0]), "json"))
            e = f.get(run, "error")
            start, took = f.get(run, "startTime"), f.get(run, "executionTime")
            out["nodes"].append({
                "node": name, "run": idx,
                "start_ms": start if isinstance(start, (int, float)) else None,
                "duration_ms": took if isinstance(took, (int, float)) else None,
                "status": f.get(run, "executionStatus") or ("error" if isinstance(e, dict) else "success"),
                "items": items,
                "error": (_error_fields(f, e)["message"] if isinstance(e, dict) else None),
                "sample": sample,
            })
    out["nodes"].sort(key=lambda n: (n["start_ms"] is None, n["start_ms"] or 0, n["run"]))
    return out


def _num(v: Any) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def node_stats(raw: str | list | None) -> list[dict]:
    """Per node of one execution: runs, time spent, failures and — for AI model nodes — token usage.

    Token counts are the numbers n8n records under ``data.ai_languageModel[..].json.tokenUsage``;
    prompts and completions themselves are not read.
    """
    if not raw:
        return []
    try:
        f = Flat(raw)
        run_data = f.get(f.root, "resultData", "runData")
        out = []
        for name, runs in f.items(run_data):
            n = {"node": name, "runs": 0, "ms": 0.0, "failed": 0, "calls": 0, "prompt": 0.0, "completion": 0.0, "tokens": 0.0}
            for run in f.each(runs):
                if not isinstance(run, dict):
                    continue
                n["runs"] += 1
                n["ms"] += _num(f.get(run, "executionTime"))
                if isinstance(f.get(run, "error"), dict) or f.get(run, "executionStatus") == "error":
                    n["failed"] += 1
                for branch in f.each(f.get(run, "data", "ai_languageModel")):
                    for item in f.each(branch):
                        usage = f.get(item, "json", "tokenUsage") or f.get(item, "json", "tokenUsageEstimate")
                        if not isinstance(usage, dict):
                            continue
                        prompt, completion = _num(f.get(usage, "promptTokens")), _num(f.get(usage, "completionTokens"))
                        n["calls"] += 1
                        n["prompt"] += prompt
                        n["completion"] += completion
                        n["tokens"] += _num(f.get(usage, "totalTokens")) or prompt + completion
            if n["runs"]:
                out.append(n)
        return out
    except (ValueError, TypeError, AttributeError):
        return []


# --------------------------------------------------------------------------- workflow nodes
_TRIGGER_TYPES = {"n8n-nodes-base.webhook", "n8n-nodes-base.cron", "n8n-nodes-base.start", "n8n-nodes-base.interval",
                  "n8n-nodes-base.emailReadImap", "n8n-nodes-base.rssFeedRead"}


def short_type(node_type: str | None) -> str:
    t = node_type or ""
    for prefix in ("n8n-nodes-base.", "@n8n/n8n-nodes-langchain.", "@n8n/"):
        if t.startswith(prefix):
            return t[len(prefix):]
    return t


def is_core_node(node_type: str | None) -> bool:
    t = node_type or ""
    return t.startswith(("n8n-nodes-base.", "@n8n/"))


def reduce_nodes(nodes: Any) -> list[dict]:
    """Workflow node list reduced to name/type/credential references. Parameters are dropped here
    and never travel further — they can embed secrets and business data."""
    if isinstance(nodes, (str, bytes)):
        try:
            nodes = json.loads(nodes)
        except ValueError:
            return []
    out = []
    for n in nodes or []:
        if not isinstance(n, dict):
            continue
        creds = []
        for ctype, ref in (n.get("credentials") or {}).items():
            if isinstance(ref, dict):
                creds.append({"type": ctype, "id": str(ref.get("id") or ""), "name": ref.get("name") or ""})
        t = n.get("type") or ""
        out.append({"name": n.get("name") or "", "type": t, "disabled": bool(n.get("disabled")), "creds": creds,
                    "trigger": ("trigger" in t.lower()) or t in _TRIGGER_TYPES})
    return out
