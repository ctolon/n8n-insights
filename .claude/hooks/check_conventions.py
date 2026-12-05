"""PostToolUse hook: check an edited file against the project's hard rules (see CLAUDE.md).

Reports only patterns that are wrong in this project by design. Exit code 2 sends the findings to Claude.
"""
import json
import os
import re
import sys

# (applies to, pattern, message)
PY_RULES = [
    (lambda p: not p.endswith("etl.py"), re.compile(  # a write built with SQLAlchemy, or written as raw SQL
r"(?<![.\w])(insert|update|delete)\(|text\(\s*[\"'](insert|update|delete|alter|drop|create)\b", re.I),
     "builds an INSERT/UPDATE/DELETE: the app is read-only; only app/etl.py writes, to its own replica"),
    (lambda p: True, re.compile(r"\bbegin_nested\("),
     "begin_nested() issues SAVEPOINT, which the read-only guard refuses; use a separate connection"),
    (lambda p: True, re.compile(r"\bcred\.c\.data\b|\.c\.(password|mfaSecret|mfaRecoveryCodes)\b"),
     "reads a column that must never be read (credential data, password, MFA secret)"),
    (lambda p: True, re.compile(r"(print|log\w*\.\w+)\([^)\n]*get_secret_value\(\)"),
     "prints or logs a secret value"),
]
HTML_RULES = [
    (re.compile(r"<script(?![^>]*\bsrc=)[^>]*>", re.I), "inline <script>: the CSP forbids it; put the code in app/static/js"),
    (re.compile(r"\sstyle=\"", re.I), "inline style attribute: the CSP forbids it; use a class in app.css"),
    (re.compile(r"\son[a-z]+=\"", re.I), "inline event handler: the CSP forbids it; bind it in app.js"),
]


def findings(path: str, text: str) -> list[str]:
    rel = path.replace("\\", "/")
    out = []
    lines = text.splitlines()
    if rel.endswith(".py") and "/app/" in "/" + rel:
        for applies, pattern, message in PY_RULES:
            if applies(rel):
                out += [f"{rel}:{n}: {message}" for n, line in enumerate(lines, 1)
                        if pattern.search(line) and not line.lstrip().startswith("#")]
    if rel.endswith(".html") and "/templates/" in rel:
        for pattern, message in HTML_RULES:
            out += [f"{rel}:{n}: {message}" for n, line in enumerate(lines, 1) if pattern.search(line)]
    return out


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    path = (event.get("tool_input") or {}).get("file_path") or ""
    if not path or not os.path.isfile(path):
        return 0
    try:
        with open(path, encoding="utf-8") as fh:
            found = findings(path, fh.read())
    except (OSError, UnicodeDecodeError):
        return 0
    if found:
        print("Project rule check (CLAUDE.md):\n" + "\n".join(found), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
