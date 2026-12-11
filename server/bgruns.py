"""M7 Step 8.7 (2026-11-19: "You can't just run something in the background and not show
it"): work started through the run wrapper (tools/bgrun.py) announces itself in data/bg-runs.jsonl,
without the live hook. One JSON object per line, append only:

- {"v": 1, "kind": "start", "id", "ts", "who", "what", "session", "limit_s", "tests", "total"}
- {"v": 1, "kind": "progress", "id", "ts", "done", "total"}
- {"v": 1, "kind": "end", "id", "ts", "code", "done", "total"}

"who" is the run's name as it was launched ("builder: 8.7 round 1"); none, or a name that starts with
"main session" or "supervisor" ("supervisor: 8.3 close"), is the chat itself. "session" is the chat's
session id (Claude Code gives it to every command). "what" is plain words from the caller ("unit
tests"), never the command. Nothing else is kept.

This module reads the file (only its tail; a damaged or half-written line is skipped), folds the lines
into one record per id, and joins each record to the run (same session, same run name) or the chat it
belongs to, as rec["wrap"] on a COPY of the history (the saved history never holds it). A record whose
name matches no run of its session shows on that session's chat (M7 Step 8.3 round 2; the owner:
everything running shows on the board): it is never dropped while its chat is known. The states
(running, ended, ended without a word after its time limit) are read in server/livestate.py.
"""

import json
import os

NAME = "bg-runs.jsonl"
TAIL_BYTES = 1 << 20          # only the newest 1 MB is read: a start older than that is long over
DEFAULT_LIMIT_S = 7200        # a run with no end after 2 hours "ended without a word" (the wrapper may set its own)
MIN_LIMIT_S, MAX_LIMIT_S = 60, 86400
WHAT_MAX = 60
JOIN_SLACK_S = 60             # a run's start line may come a little after the wrapper's start (clock and hook delay)
CHAT_WHO = ("main session", "supervisor")     # the chat's own names; more words may follow ("supervisor: 8.3 close")

_cache = {}


def path(data_dir):
    return os.path.join(str(data_dir), NAME)


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _text(v, n):
    if not isinstance(v, str):
        return None
    v = "".join(c for c in v if c.isprintable()).strip()
    return v[:n] or None


def read(p):
    """The lines of the file at p (the newest TAIL_BYTES), each a dict; a missing file is []. A line
    that is not a JSON object (damaged, or half written while it is read) is skipped. Cached by the
    file's size and change time, so the board's loop reads it again only when it changed."""
    try:
        st = os.stat(p)
    except OSError:
        return []
    key = (st.st_size, st.st_mtime_ns)
    got = _cache.get(p)
    if got and got[0] == key:
        return got[1]
    out = []
    try:
        with open(p, "rb") as f:
            if st.st_size > TAIL_BYTES:
                f.seek(st.st_size - TAIL_BYTES)
                f.readline()                       # the cut line is not whole
            raw = f.read()
    except OSError:
        return []
    for line in raw.split(b"\n"):
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(e, dict) and isinstance(e.get("id"), str) and isinstance(e.get("ts"), str):
            out.append(e)
    _cache[p] = (key, out)
    return out


def fold(lines):
    """{id: record} from the lines: {"id", "who", "what", "session", "start", "end", "code", "done",
    "total", "limit_s", "tests", "last"}. A progress or end line whose start was never read is dropped
    (it cannot be joined to anyone)."""
    recs = {}
    for e in sorted(lines, key=lambda e: e["ts"]):
        k, i = e.get("kind"), e["id"]
        if k == "start":
            if i in recs:
                continue
            limit = _int(e.get("limit_s"))
            recs[i] = {"id": i, "who": _text(e.get("who"), 120), "what": _text(e.get("what"), WHAT_MAX),
                       "session": _text(e.get("session"), 80), "start": e["ts"], "end": None, "code": None,
                       "done": None, "total": _int(e.get("total")),
                       "limit_s": max(MIN_LIMIT_S, min(MAX_LIMIT_S, limit)) if limit else DEFAULT_LIMIT_S,
                       "tests": e.get("tests") is True, "last": e["ts"]}
            continue
        r = recs.get(i)
        if r is None or r["end"]:
            continue
        r["last"] = e["ts"]
        if _int(e.get("done")) is not None:
            r["done"] = e["done"]
        if _int(e.get("total")) is not None:
            r["total"] = e["total"]
        if k == "end":
            r["end"] = e["ts"]
            r["code"] = _int(e.get("code"))
    return recs


def _who(r):
    return (r.get("who") or "").strip().lower()


def is_chat(who):
    """True when a record's "who" (lower case, trimmed) is the chat itself: no name, or one of the chat's
    own names, alone or with more words after it."""
    return not who or who.startswith(CHAT_WHO)


def _secs(a, b):
    from .agents_live import parse_ts
    ta, tb = parse_ts(a), parse_ts(b)
    if ta is None or tb is None:
        return None
    return (tb - ta).total_seconds()


def owner(rec, runs):
    """The agent id of the run a record belongs to, or None (the chat's own work, or no run of that
    name: join then shows it on the session's chat): a run of the record's session whose name (or agent
    id) is the record's "who", the newest one started before the record (with JOIN_SLACK_S), else the
    newest of that name."""
    who = _who(rec)
    if is_chat(who):
        return None
    cands = [r for r in runs.values() if isinstance(r, dict) and r.get("session") == rec.get("session")
             and ((r.get("description") or "").strip().lower() == who or str(r.get("agent") or "").lower() == who)]
    if not cands:
        return None

    def first(r):
        s = r.get("starts") or []
        return (s[0] if s else r.get("first")) or ""
    before = [r for r in cands if (_secs(first(r), rec["start"]) or 0) >= -JOIN_SLACK_S]
    best = max(before or cands, key=lambda r: (first(r), str(r.get("agent"))))
    return best.get("agent")


def join(hist, recs, live_of=None):
    """A copy of hist whose runs and chats carry "wrap": the record each one shows. A run or chat with
    several records shows its newest one that has not ended, else its newest one. A record goes to the
    run of its name, else to its session's chat: the chat's own work, and work whose name matches no run
    (a run the board has not seen yet, or a name nobody launched), which so never vanishes. Only a
    record with no session, or whose session has no chat in hist, has no box to show on and is left out.
    live_of(record) -> bool says whether a record is still running (server/livestate.work_state at the
    board's clock); None: no end yet."""
    if not isinstance(hist, dict) or not recs:
        return hist
    runs, chats = hist.get("runs") or {}, hist.get("chats") or {}
    live_of = live_of or (lambda r: not r.get("end"))
    mine = {}
    for r in recs.values():
        sid = r.get("session")
        if not sid:
            continue
        aid = owner(r, runs)
        if aid is not None:
            key = ("runs", aid)
        elif sid in chats:
            key = ("chats", sid)
        else:
            continue
        mine.setdefault(key, []).append(r)
    if not mine:
        return hist
    out = dict(hist)
    parts = {"runs": dict(runs), "chats": dict(chats)}
    for (part, k), rs in mine.items():
        best = max(rs, key=lambda r: (1 if live_of(r) else 0, r["start"], r["id"]))
        parts[part][k] = dict(parts[part][k], wrap=dict(best))
    out["runs"], out["chats"] = parts["runs"], parts["chats"]
    return out
