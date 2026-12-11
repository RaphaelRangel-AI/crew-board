"""How full a project's chat is, for the quiet "good time to /clear" line (M7 Step 8.6, 2026-11-18).

Every Crew Board project runs in one chat; NOW.md and the log (tools/now.py) are its memory. When the
project's newest main chat has used 60 percent of its room and its NOW.md is saved, the board shows one
quiet line: "Good time to /clear in <name>: memory is saved." A chat cannot press /clear itself, so the
line is for the person. After a /clear the newest chat is a new, small one, and after a shrink the chat
itself is small again: the line goes.

The room is never guessed (2026-11-19): the line shows only when the chat's own session file
states its room (room_of). When the room cannot be known, there is no line, never a wrong one.

Where the facts come from (read only):
- the last 2 hours of activity lines (the caller's window): each project's newest main chat (a line
  with no agent), whether that chat has ended (a session_end line), and when the project's agents last
  did something;
- that chat's own session file in ~/.claude/projects, read from its end only (TAIL_BYTES, more once
  when nothing is found): the newest reply's usage (input, cache read and cache write tokens), or a
  shrink's marker ("compact_boundary") when it is newer; cached by the file's size and time;
- the project's team file (its current step and when that step began) and its folder: the NOW.md that
  Crew Board wrote (its mark line), under any name tools/now.py can give it (file_names).
Facts only: the project's id, name and a whole percent; never chat text.
"""

import datetime as dt
import json
import os
from pathlib import Path

NUDGE_AT = 60                      # percent of the chat's room
TAIL_BYTES = 1024 * 1024           # the session file is read from its end, this much first
MORE_BYTES = 8 * 1024 * 1024       # once more, this much, when the first read found nothing
_CACHE = {}


def file_names(base, pid):
    """The names Crew Board's NOW.md or LOG.md can have in a project's folder, in the order tools/now.py
    picks them: the plain name, then <base>-<id>.md, then -2 to -99, when a person's own file already
    holds the name before (theirs is never written to)."""
    return ["%s.md" % base, "%s-%s.md" % (base, pid)] + ["%s-%s-%d.md" % (base, pid, k) for k in range(2, 100)]


def mark_head(kind, pid):
    """The start of the mark line Crew Board puts in its own NOW.md ("now") and log ("log")."""
    return "<!-- crew-board %s: %s." % (kind, pid)


def _scan(raw):
    """Used tokens from a session file's tail (bytes), newest first: the newest main reply's usage, or
    a shrink's postTokens (0 when not given) when the shrink is newer. None when neither is there."""
    for line in reversed(raw.split(b"\n")):
        if b'"usage"' not in line and b'"compact_boundary"' not in line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict) or obj.get("isSidechain"):
            continue
        if obj.get("type") == "system" and obj.get("subtype") == "compact_boundary":
            meta = obj.get("compactMetadata") if isinstance(obj.get("compactMetadata"), dict) else {}
            post = meta.get("postTokens")
            return post if isinstance(post, int) and post >= 0 else 0
        msg = obj.get("message")
        use = msg.get("usage") if obj.get("type") == "assistant" and isinstance(msg, dict) else None
        if isinstance(use, dict):
            n = sum(v for k, v in use.items() if k in ("input_tokens", "cache_read_input_tokens",
                                                      "cache_creation_input_tokens") and isinstance(v, int))
            return n
    return None


def used_tokens(transcript):
    """How many tokens the chat's newest reply had in its room, or None (no file, nothing found)."""
    try:
        st = os.stat(transcript)
    except (OSError, TypeError):
        return None
    key = str(transcript)
    hit = _CACHE.get(key)
    if hit and hit[0] == (st.st_size, st.st_mtime_ns):
        return hit[1]
    got = None
    try:
        with open(transcript, "rb") as f:
            for want in (TAIL_BYTES, MORE_BYTES):
                start = max(0, st.st_size - want)
                f.seek(start)
                got = _scan(f.read(st.st_size - start))
                if got is not None or start == 0:
                    break
    except OSError:
        return None
    _CACHE[key] = ((st.st_size, st.st_mtime_ns), got)
    return got


def room_of(transcript):
    """The chat's room in tokens when its own session file states it, else None.

    Nothing states it today, so this is None and the line stays hidden. Checked on 2026-11-20 against the
    85 newest session files of a real PC: no line carries a room or window size; the model name carries
    none; no request asks for a bigger room; the one token number Claude Code writes there (the
    "total_tokens_reminder") is a whole budget of millions, not the room; and chats on one model shrank
    anywhere from about 212,000 to 665,000 tokens and grew past 790,000, so no fixed room can be read off
    them either. A room is never guessed (2026-11-19)."""
    return None


def percent(used, room):
    """The whole percent of the room used, or None when the use or the room is not known."""
    if not isinstance(used, int) or used < 0 or not isinstance(room, int) or room <= 0:
        return None
    return min(100, used * 100 // room)


def newest_main_chats(lines):
    """{project id: (session, launch, ended)} for each project's newest main chat in the lines."""
    out = {}
    for ln in lines:
        if not isinstance(ln, dict) or ln.get("agent"):
            continue
        pid, sid = ln.get("project"), ln.get("session")
        if not pid or pid == "unassigned" or not isinstance(sid, str) or not sid:
            continue
        ts = ln.get("ts") or ""
        cur = out.get(pid)
        if cur is None or ts >= cur[0]:
            same = cur is not None and cur[1] == sid
            ended = ln.get("kind") == "session_end"
            launch = ln.get("launch") or (cur[2] if same else None)
            out[pid] = (ts, sid, launch, ended)
    return {pid: (v[1], v[2], v[3]) for pid, v in out.items()}


def _when(text):
    """A time written as ISO 8601 with its zone ("2026-11-19T10:00:00Z"), or None."""
    try:
        t = dt.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def saved_now(folder, pid, team_file, lines=()):
    """True when the NOW.md Crew Board keeps for this project is recent enough to be true. The rule:
    - it is Crew Board's (its mark line), under the name tools/now.py would write to now;
    - it names the step the team file names now (its "- Step:" line), and its file time is not older
      than the moment that step began (the team file's current_step_since): a NOW.md from an earlier
      step, or from before this step was set, is old;
    - no agent of the project did anything after it was written (the lines' newest agent line): a round
      that ran since the last save is not in it yet.
    Why: NOW.md is rewritten at go, at every step start and at every verdict, from the team file and the
    log; when it names today's step and nothing ran since, a /clear loses nothing the board can see. The
    board reads no chat text, so a verdict said in the chat with no agent line after the save stays
    unseen. Anything unreadable counts as not saved."""
    try:
        team = json.loads(Path(team_file).read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(team, dict):
        return False
    cur, since = team.get("current_step"), _when(team.get("current_step_since"))
    if not isinstance(cur, str) or not cur.strip() or since is None:
        return False
    for name in file_names("NOW", pid):
        p = Path(folder) / name
        try:
            if p.is_dir():
                continue
            with open(p, "rb") as f:
                head = f.read(4096).decode("utf-8", "replace")
            written = dt.datetime.fromtimestamp(os.stat(p).st_mtime, dt.timezone.utc)
        except (OSError, TypeError, ValueError):
            return False
        if mark_head("now", pid) in head:
            break
    else:
        return False
    step = "- Step: " + cur
    if not any(ln == step or ln.startswith(step + " (since ") for ln in head.splitlines()):
        return False
    if written < since:
        return False
    agents = [_when(ln.get("ts")) for ln in lines or []
              if isinstance(ln, dict) and ln.get("agent") and ln.get("project") == pid]
    agents = [t for t in agents if t is not None]
    return not agents or max(agents) <= written


NOW_HEAD_BYTES = 4096              # Crew Board's mark line must be in this head (it is line 2), else not ours
NOW_READ_MAX = 65536               # at most this much is read, line by line, to reach the whole wait line
_WAITS_HEAD = "## What waits for you"
_VERDICT_LINE = "- Last verdict: Step "


def _now_lines(f, mark):
    """The whole lines of an open NOW.md (bytes mode) up to the first line under "## What waits for you", or None
    when the mark line is not in the first NOW_HEAD_BYTES. Never more than NOW_READ_MAX bytes: a line the cap
    would cut is left out, so a half line is never read as the wait."""
    lines, size, ours, heading = [], 0, False, False
    while size < NOW_READ_MAX:
        raw = f.readline(NOW_READ_MAX - size)
        if not raw:
            break
        size += len(raw)
        if not raw.endswith(b"\n") and size >= NOW_READ_MAX:
            break
        ln = raw.decode("utf-8", "replace").rstrip("\r\n")
        lines.append(ln)
        ours = ours or mark in ln
        if not ours and size >= NOW_HEAD_BYTES:
            return None
        if heading and ln.strip():
            break
        heading = heading or ln.strip() == _WAITS_HEAD
    return lines if ours else None


def now_facts(folder, pid):
    """M7 Step 10d (the round summary): the facts of the NOW.md Crew Board keeps for this project, or None when
    there is none (or it cannot be read). Read only, line by line up to the wait line (_now_lines; at most
    NOW_READ_MAX), under the name tools/now.py would write to (the first name with no file, or with Crew Board's
    mark line in its head, ends the search: a person's own file is never read past its head). {"step": its
    "- Step:" line's step words, "verdict": [step id, round] of its "- Last verdict:" line (None when it names
    none), "waits": the first line under "## What waits for you" (None when none), "at": the file's time, UTC like
    "2026-11-25T10:00:00Z"}. Facts the file already says; never chat text."""
    if not folder or not pid:
        return None
    mark = mark_head("now", pid)
    for name in file_names("NOW", pid):
        p = Path(folder) / name
        try:
            if p.is_dir():
                continue
            with open(p, "rb") as f:
                lines = _now_lines(f, mark)
            written = dt.datetime.fromtimestamp(os.stat(p).st_mtime, dt.timezone.utc)
        except FileNotFoundError:
            return None
        except (OSError, TypeError, ValueError):
            return None
        if lines is not None:
            break
    else:
        return None
    out = {"step": None, "verdict": None, "waits": None, "at": written.strftime("%Y-%m-%dT%H:%M:%SZ")}
    for i, ln in enumerate(lines):
        if ln.startswith("- Step: ") and out["step"] is None:
            out["step"] = ln[len("- Step: "):].split(" (since ")[0].strip() or None
        elif ln.startswith(_VERDICT_LINE) and out["verdict"] is None:
            bits = ln[len(_VERDICT_LINE):].split(" ")
            if len(bits) >= 3 and bits[1] == "round" and bits[2].rstrip(",").isdigit():
                out["verdict"] = [bits[0], int(bits[2].rstrip(","))]
        elif ln.strip() == _WAITS_HEAD and out["waits"] is None:
            nxt = next((x for x in lines[i + 1:] if x.strip()), "")
            if nxt.startswith("- "):
                out["waits"] = nxt[2:].strip() or None
    return out


def nudges(lines, projects_by_id, names, transcript_for, teams_dir):
    """[{"id", "name", "pct"}] for each project whose newest main chat, still open, has a room its own
    session file states and has used NUDGE_AT percent or more of it, with its NOW.md saved (saved_now);
    sorted by name. transcript_for(launch, session) gives the chat's session file or None; teams_dir is
    the board's folder of team files."""
    out = []
    for pid, (sid, launch, ended) in newest_main_chats(lines).items():
        if ended:
            continue
        transcript = transcript_for(launch, sid)
        size = room_of(transcript)
        if size is None:
            continue
        rules = projects_by_id.get(pid) or {}
        folders = [f for f in rules.get("folders") or [] if isinstance(f, str) and f.strip()]
        if not folders or not saved_now(folders[0], pid, Path(teams_dir) / (pid + ".json"), lines):
            continue
        pct = percent(used_tokens(transcript), size)
        if pct is not None and pct >= NUDGE_AT:
            out.append({"id": pid, "name": names.get(pid) or pid, "pct": pct})
    out.sort(key=lambda x: (x["name"].lower(), x["id"]))
    return out
