"""Is our hook listed in Claude Code's settings? READ ONLY: the file is opened for reading,
nothing in it is kept except the yes or no answer, and it is never written.

configured(): "installed" (a hook command mentions a cos_hook.py that exists), "absent" (no file,
no such command, or the command points at a cos_hook.py that is gone), or "unknown" (the file
exists but cannot be read or understood).
"""

import json
import os
import re
from pathlib import Path

from . import config

MARK = "cos_hook.py"
_CACHE = {}


def settings_path():
    return Path(os.environ.get("COS_CLAUDE_SETTINGS") or (config.HOME / ".claude" / "settings.json"))


def _tolerant_json(text):
    """json.loads, else the same with // comment lines and trailing commas removed."""
    try:
        return json.loads(text)
    except ValueError:
        pass
    cleaned = re.sub(r"(?m)^\s*//.*$", "", text)
    cleaned = re.sub(r",(\s*[}\]])", r"\1", cleaned)
    return json.loads(cleaned)


def _commands(doc):
    hooks = doc.get("hooks") if isinstance(doc, dict) else None
    if not isinstance(hooks, dict):
        return
    for entries in hooks.values():
        for entry in entries if isinstance(entries, list) else []:
            for h in (entry.get("hooks") if isinstance(entry, dict) else None) or []:
                if isinstance(h, dict) and isinstance(h.get("command"), str):
                    yield h["command"]


def _script_exists(command):
    """False only when the command names a cos_hook.py path that is not a file on this PC.
    A command with no readable path counts as fine (we only say "gone" when sure)."""
    paths = [a or b for a, b in re.findall(r'"([^"]*cos_hook\.py)"|(\S*cos_hook\.py)', command)]
    paths = [p for p in paths if p and (("/" in p) or ("\\" in p))]
    return all(Path(p).is_file() for p in paths) if paths else True


def configured(path=None):
    path = Path(path or settings_path())
    try:
        st = path.stat()
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "unknown"
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key in _CACHE:
        return _CACHE[key]
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            text = f.read()
        doc = _tolerant_json(text)
        answer = "installed" if any(MARK in c and _script_exists(c) for c in _commands(doc)) else "absent"
    except (OSError, ValueError, UnicodeDecodeError):
        answer = "unknown"
    _CACHE[key] = answer
    return answer
