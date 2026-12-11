"""Crew Board's team greeter (M7 Step 9a: a person who set up a team should not have to explain it
again in every new chat). Claude Code runs it on its SessionStart event: a chat
that starts, resumes, or comes back after /clear or a shrink. In a folder that is a board project
it hands the chat, as added context, the project, its current step, the roles of that step (name,
role, engine, what each does), who reviews whom, and that agents launched as "<role>: <step> round
<n>" show on its map (server/teambrief.py writes those words, kept short; no way of working is
pushed). In any other folder it prints nothing.

Input (stdin, JSON, UTF-8 bytes): session_id, transcript_path, cwd, hook_event_name ("SessionStart")
and source ("startup", "resume", "clear" or "compact"). The project is found the way the memory
saver finds it (hooks/now_hook.py project_for: the chat's launch folder, then cwd, then the chat the
starter linked), and only a project with a team file counts. Output (stdout): Claude Code's JSON form
for added context, {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": ...}}.

It reads only Crew Board's data folder, writes nothing, and never stops or slows a chat: any problem
prints nothing and ends with exit 0. Setup puts it into Claude Code's settings only on the person's
yes: an older install gets it by running setup again (start/setup.py) and saying yes at its hook step.
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.dont_write_bytecode = True


def context(raw, data=None):
    """The added context for this chat, or None (not a board project, no team file, bad input)."""
    try:
        ev = json.loads(raw or "{}")
    except ValueError:
        return None
    if not isinstance(ev, dict) or ev.get("hook_event_name", "SessionStart") != "SessionStart":
        return None
    cwd, session, transcript = ev.get("cwd"), ev.get("session_id"), ev.get("transcript_path")
    cwd = cwd if isinstance(cwd, str) and cwd.strip() else None
    transcript = transcript if isinstance(transcript, str) and transcript.strip() else None
    if cwd is None and transcript is None:
        return None
    for p in (str(ROOT), str(HERE)):
        if p not in sys.path:
            sys.path.insert(0, p)
    import now_hook
    from server import config, teambrief
    import os
    data = Path(data or os.environ.get("COS_DATA_DIR") or config.DATA_DIR)
    pid = now_hook.project_for(cwd, session if isinstance(session, str) else None, data, transcript)
    if not pid:
        return None
    try:
        team = json.loads((data / "teams" / (pid + ".json")).read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(team, dict) or not isinstance(team.get("agents"), list):
        return None
    return teambrief.session_context(team, pid)


def run(raw, data=None):
    """The hook's whole stdout: the JSON line, or "" when there is nothing to hand the chat."""
    text = context(raw, data)
    if not text:
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}})


def main():
    try:
        out = run(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
        if out:
            sys.stdout.write(out + "\n")
            sys.stdout.flush()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
