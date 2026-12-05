"""PreToolUse hook: keep real secrets files out of the conversation.

Blocks Read/Edit/Write of the secrets file and .env, and shell commands that name them. The dev stack's
throwaway files (devstack/secrets.json) and the *.example files are not protected.
Exit code 2 blocks the tool call; the message on stderr is shown to Claude.
"""
import json
import re
import sys

PROTECTED = re.compile(r"(^|[/\s\"'=])(config/+secrets\.json|\.env)($|[\s\"';|&)])")


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    tool_input = event.get("tool_input") or {}
    target = tool_input.get("command") if event.get("tool_name") == "Bash" else tool_input.get("file_path")
    if target and PROTECTED.search(str(target).replace(chr(92), "/")):  # chr(92): backslash, for Windows paths
        print("Blocked: config/secrets.json and .env hold real secrets and are not read or changed here. "
              "Use config/secrets.example.json for the shape, `python -m app.config` to see what is set "
              "(values masked), or ask the user to make the change.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
