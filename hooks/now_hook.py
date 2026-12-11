"""Crew Board's memory saver (M7 Step 8.6, 2026-11-18). Claude Code runs it on its PreCompact
event, just before it shrinks a chat (on its own when the chat is full, or on /compact). It rewrites
the project's NOW.md (tools/now.py write_now) so the shrunk chat picks up from it. Nothing else: no log
entry, no chat text read, nothing printed. It never stops or slows the shrink: every problem ends
quietly with exit 0.

Input (stdin, JSON, from Claude Code, UTF-8 bytes, so a folder with an accent arrives whole): session_id,
transcript_path, cwd, hook_event_name ("PreCompact") and trigger ("manual" or "auto"). Only
transcript_path, cwd and session_id are used: the project is the one whose folder the chat was opened in
(its launch folder, from transcript_path, as hooks/cos_hook.py does, because cwd drifts while Claude
changes folders), else the one whose folder holds cwd (the board's own project map), else the one the
starter linked this chat to; only a project with a team file gets a NOW.md.

Setup puts it into Claude Code's settings only on the person's yes (start/setup.py --memory-saver).
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True


def project_for(cwd, session, data, transcript=None):
    """The board project of this chat, or None: its launch folder first, then cwd, then the starter's link."""
    from server import activity, starter
    pid = activity.hook.map_project(cwd or "", activity.hook.load_project_map(data),
                                    launch=activity.hook.launch_of(transcript))
    if pid and pid != "unassigned":
        return pid
    try:
        doc = starter.load(data)
    except Exception:
        return None
    for rec in (doc.get("projects") or {}).values():
        if isinstance(rec, dict) and session and rec.get("session") == session and rec.get("project"):
            return rec["project"]
    return None


def run(raw, data=None):
    """NOW.md's path when it was rewritten, else None."""
    try:
        ev = json.loads(raw or "{}")
    except ValueError:
        return None
    if not isinstance(ev, dict) or ev.get("hook_event_name", "PreCompact") != "PreCompact":
        return None
    cwd, session, transcript = ev.get("cwd"), ev.get("session_id"), ev.get("transcript_path")
    cwd = cwd if isinstance(cwd, str) and cwd.strip() else None
    transcript = transcript if isinstance(transcript, str) and transcript.strip() else None
    if cwd is None and transcript is None:
        return None
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools import now
    data = Path(data or now.data_dir())
    pid = project_for(cwd, session if isinstance(session, str) else None, data, transcript)
    if not pid or not (data / "teams" / (pid + ".json")).is_file():
        return None
    return now.write_now(pid, "shrink", data=data)


def main():
    try:
        run(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
