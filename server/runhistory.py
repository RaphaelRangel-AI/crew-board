"""Run history (M7 Step 4b): every run of every chat, as facts, kept past the board's 2 hour
live window.

Why: the live feed (server/agents_live.py) reads only the last 2 hours of the log, so a role
that finished at 14:00 read "not started" at 16:01 (4a open item 3), and a step count fell as
old lines left the window. The history keeps one small record per run (a sub-agent, by its
agent id, never by its name) and one per chat (a session), built from the facts log.

Where it lives: the full board build (server/main.py, _full_build) already reads the whole log
in the background; it builds the records from those lines and merges them into
data/run-history.json, which the server alone writes: atomically (a temp file, then a rename),
only when something changed, and never dropping a record. So a run stays known after its lines
leave the log's 14 day reading range or the log is rotated, and a restart starts from the file.
A request never reads the whole log: the board merges the saved records with the records of
the last 2 hours of lines it already holds (merge_live).

A run record, facts only (no chat text, no command, no prompt):
  agent, session, project, description (the short run name the hook keeps), agent_type,
  parent, depth, workflow (the run tree, when known), first and last (times of its first and
  last line), starts (times of its start lines; a resumed agent has several), hook (True when
  the hook wrote any line of it), stop (time of its stop line from the hook, or from the
  backfill when the hook never saw the run), stop_any (its last stop line of any source),
  steps (tool calls), tool (its last tool step: tool, detail, ts, outside), models
  ([[model, first time], ...] in order: an engine switch is a second entry), edits ({file:
  last edit time}, files inside the project only), perm (time of the last permission prompt
  that followed its own tool step), bg, bg_tests and bg_stop (M7 Step 4b round 3: its newest
  tool step started in the background, whether it was a test runner, and its first hook stop
  line after it), bg_back (round 4: the time of its report-back step, which clears bg), stops
  (M7 Step 4b.1 round 2: its hook stop lines, [[time, kind], ...] in order, kind "back" when it
  reported back in that turn, "bg" when it stopped its turn while its own background command could
  still run, else "stop"; a woken run's time counts only the stretches it worked), bg_starts and
  bg_done (4b.1 round 3, item 7: {time: count} of its background command starts, and {time: count}
  of its hook stop lines that say how many of its own background commands ended in that turn), so it
  waits while any of them still runs. 4b.2.1 round 2 (option c): a stop line's "bg_moved" (the times
  of the turn's foreground commands Claude Code moved to the background) adds those starts too.
A chat record: session, project, first, last, main (kind and time of the chat's own last line:
prompt, tool, reply, permission_wait, session_start or session_end), ended (time of its
session_end when that is its last line), steps (its own tool calls), tool (its own last tool
step), models, edits, perm (a permission prompt that followed its own tool step, or one the
board could not give to one run), perm_clear (when every run that could have asked for that
prompt had taken a step after it, stopped, or a run of the chat started after it), perm_runs (the
runs still able to have asked for it), reply (time of its last reply line), bg, bg_tests and
bg_reply (its own background command and its first reply after it), turns and turns_cut (M7 Step
4b.2, item H: its own turns, the stretches a main session is timed by; see _turn_line).
"""

import json
import os
import time
from pathlib import Path

NAME = "run-history.json"
VERSION = 1
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
EDITS_MAX = 100              # files kept per run (the newest)
STARTS_MAX = 20
STOPS_MAX = 20               # 4b.1 round 2: stop lines kept per run, as many as its starts
MODELS_MAX = 10
PERM_LINK_S = 60             # a permission prompt belongs to the tool step just before it (under 60 s)
RUN_KINDS = ("agent_start", "agent_stop", "agent_meta", "tool")
MAIN_KINDS = ("prompt", "tool", "reply", "permission_wait", "session_start", "session_end")
ALIASES = ("opus", "sonnet", "haiku", "fable")


def _ts(v):
    return v if isinstance(v, str) and len(v) >= 19 else None


def _secs(a, b):
    """b minus a in seconds, for two ISO times of the log ("...Z", second precision)."""
    from .agents_live import parse_ts
    ta, tb = parse_ts(a), parse_ts(b)
    if ta is None or tb is None:
        return None
    return (tb - ta).total_seconds()


def family(model):
    """ "opus" for "claude-opus-5-5" or "opus"; None for anything else."""
    if not isinstance(model, str):
        return None
    m = model.strip().lower()
    if m in ALIASES:
        return m
    if m.startswith("claude-"):
        part = m[len("claude-"):].split("-", 1)[0]
        return part or None
    return None


def full_id(model):
    return isinstance(model, str) and model.strip().lower().startswith("claude-")


def add_model(models, model, ts):
    """models: [[model, first time], ...]. A full id takes the place of an alias of its own family
    seen before it (the meta file said "fable", the transcript "claude-fable-5-1"); an alias never
    takes the place of a full id and adds nothing when its family is known. A new engine is a new
    entry (an engine switch)."""
    if not isinstance(model, str) or family(model) is None:
        return
    model = model.strip()[:60]
    if any(m == model for m, _ in models):
        return
    fam = family(model)
    if full_id(model):
        for item in models:
            if not full_id(item[0]) and family(item[0]) == fam:
                item[0] = model
                return
    elif any(family(m) == fam for m, _ in models):
        return
    if len(models) < MODELS_MAX:
        models.append([model, ts])


def _detail(e):
    """The fact a tool step names: its file, else its skill or sub-agent type, else None."""
    for key in ("file", "skill", "subagent_type"):
        v = e.get(key)
        if isinstance(v, str) and v:
            return v[:200]
    return None


def _tool(e):
    return {"tool": e.get("tool") if isinstance(e.get("tool"), str) else None, "detail": _detail(e),
            "ts": e.get("ts"), "outside": bool(e.get("outside"))}


def _phase(rec, e):
    """The phase marker (M7 Step 4b): the hook put only two numbers on the tool line, "phase":
    [done, total], from "python tools/phase.py 3 7". The newest one counts."""
    v = e.get("phase")
    if (isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) and not isinstance(x, bool) for x in v)
            and 1 <= v[0] <= v[1] <= 99):
        rec["phases"] = [v[0], v[1]]
        rec["phase_ts"] = e.get("ts")


BG_KEEP = 40                 # 4b.1 round 3 (item 7): background starts and stop counts kept per run (the newest)


def _keep(d):
    """d ({time: value}) with only its BG_KEEP newest times."""
    if len(d) > BG_KEEP:
        for t in sorted(d)[:len(d) - BG_KEEP]:
            d.pop(t, None)
    return d


def _done(rec, e):
    """M7 Step 4b.1 round 3 (item 7): a hook stop line's count of the run's own background commands that
    ended in that turn (the hook's "bg_ends": the notice that woke it and those that reached it while it
    worked; 0 included). A stop line without it (an older hook, or no transcript) is not counted."""
    n = e.get("bg_ends")
    if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= 99:
        d = rec.setdefault("bg_done", {})
        d[e["ts"]] = max(d.get(e["ts"], 0), n)
        _keep(d)


def _moved(rec, e):
    """M7 Step 4b.2.1 round 2 (option c, 2026-11-07): the hook's stop line (a run's agent_stop, a
    chat's reply) lists the times of the turn's foreground commands Claude Code MOVED to the background
    ("bg_moved": [time, ...]): starts the PreToolUse hook could not see. Each counts as a background
    start at that time (a run: one more in bg_starts; its newest one sets bg as a real one would), so the
    end notice that follows is matched to it instead of ending a newer command's wait (the 5b round 5
    critic read "finished" while its tests still ran). Never a test runner (the command is not known).
    A time after the stop line, or not a time, is ignored; a time before the report-back never sets bg."""
    moved = e.get("bg_moved")
    if not isinstance(moved, list):
        return
    ts = e.get("ts") or ""
    times = sorted(t for t in moved if _ts(t) and t <= ts)[:BG_KEEP]
    if not times:
        return
    if "bg_stop" in rec:
        s = rec.setdefault("bg_starts", {})
        for t in set(times):
            s[t] = max(s.get(t, 0), times.count(t))
        _keep(s)
    back = rec.get("bg_back") or ""
    newest = times[-1]
    if newest > back and newest > (rec.get("bg") or ""):
        rec["bg"] = newest
        rec["bg_tests"] = False
        if "bg_stop" in rec:
            rec["bg_stop"] = None
        else:
            rec["bg_reply"] = None


def _bg(rec, e):
    """M7 Step 4b round 3 (item 1): a tool step started in the background (the hook's "bg": true).
    The newest one counts; its first stop line (a run's hook stop, a chat's reply) is written when
    the run or chat stops its turn while the command may still run.
    4b.1 round 3 (item 7): a run also counts every one of them by its time ("bg_starts"), so it waits
    while any of them is still running."""
    if e.get("bg") is True:
        if "bg_stop" in rec:
            s = rec.setdefault("bg_starts", {})
            s[e["ts"]] = s.get(e["ts"], 0) + 1
            _keep(s)
        rec["bg"] = e.get("ts")
        rec["bg_tests"] = e.get("bg_tests") is True
        if "bg_stop" in rec:
            rec["bg_stop"] = None
        else:
            rec["bg_reply"] = None


HANDBACK_TOOL = "SubagentHandback"
VERDICTS = ("pass", "sent_back")


def _verdict(rec, e):
    """M7 Step 4b.1 (the owner's yes, 2026-11-01): a reviewer's verdict, the fixed word the hook put on
    its tool line ("verdict": "pass" or "sent_back", from "python tools/verdict.py pass"). The
    newest one counts. M7 Step 10: with its counts ("verdict_must", "verdict_notes", whole numbers 0 to
    99), each None when the line has none, so a newer plain verdict clears older counts and an old
    record with no counts reads as unknown, never as 0."""
    v = e.get("verdict")
    if v in VERDICTS:
        rec["verdict"] = v
        rec["verdict_ts"] = e.get("ts")
        for key in VERDICT_COUNTS:
            rec[key] = verdict_count(e.get(key))


VERDICT_COUNTS = ("verdict_must", "verdict_notes")


def verdict_count(n):
    """A verdict count as kept: a whole number 0 to 99, else None (unknown)."""
    return n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= 99 else None


def _stop_kind(rec, ts):
    """M7 Step 4b.1 round 2 (item 4): note a hook stop line with its kind. "back": the run reported
    back in this turn (its report-back step since its last start); "bg": it stopped its turn while
    its own background command could still run (it still works); else "stop"."""
    stops = rec.setdefault("stops", [])
    if any(t == ts for t, _ in stops) or len(stops) >= STOPS_MAX:
        return
    since = max([x for x in rec.get("starts") or [] if x <= ts] or [rec.get("first") or ""])
    from .livestate import bg_open
    n = bg_open(rec, ts)
    if rec.get("bg_back") and since <= rec["bg_back"] <= ts:
        kind = "back"
    elif n is not None:
        # 4b.1 round 3 (item 7): a stop while any of its own background commands still runs
        kind = "bg" if n > 0 else "stop"
    elif rec.get("bg") and rec.get("bg_stop") == ts:
        kind = "bg"
    else:
        kind = "stop"
    stops.append([ts, kind])


def _handback(rec, e):
    """M7 Step 4b round 4 (item 1): a run's report-back (its "SubagentHandback" tool step, about a
    second before its stop line) ends its wait on its own background command: nothing of its own is
    left to wait for. The time is kept ("bg_back") so a merge with an older record that still holds
    the command never brings the wait back; a new background command after it counts again."""
    if e.get("tool") == HANDBACK_TOOL:
        rec["bg"] = None
        rec["bg_tests"] = False
        rec["bg_stop"] = None
        rec["bg_back"] = e.get("ts")


def _handed_back(e):
    """M7 Step 4b.1 (item A9): True when a hook stop line's tool counts hold a report-back."""
    tools = e.get("tools")
    n = tools.get(HANDBACK_TOOL) if isinstance(tools, dict) else None
    return isinstance(n, int) and not isinstance(n, bool) and n > 0


def _edit(rec, e):
    if e.get("tool") in EDIT_TOOLS and isinstance(e.get("file"), str) and e.get("file") and not e.get("outside"):
        edits = rec["edits"]
        edits[e["file"][:200]] = e["ts"]
        if len(edits) > EDITS_MAX:
            for f, _ in sorted(edits.items(), key=lambda kv: kv[1])[:len(edits) - EDITS_MAX]:
                edits.pop(f, None)


def new_run(agent, e):
    return {"agent": agent, "session": e.get("session"), "project": e.get("project"),
            "description": None, "agent_type": None, "parent": None, "depth": None, "workflow": None,
            "tree": False, "first": e.get("ts"), "last": e.get("ts"), "starts": [], "hook": False,
            "stop": None, "stop_any": None, "steps": 0, "tool": None, "models": [], "edits": {},
            "perm": None, "perm_kind": None, "phases": None, "phase_ts": None,
            "bg": None, "bg_tests": False, "bg_stop": None, "bg_back": None, "verdict": None, "verdict_ts": None,
            "verdict_must": None, "verdict_notes": None, "stops": [], "bg_starts": {}, "bg_done": {},
            # M7 Step 10c: its launch folder (to find its own transcript), its tokens so far at each stop line
            # ([[time, tokens], ...]) and why it stopped when Claude Code stopped it (a usage limit, a sign-out)
            "launch": None, "tokens_at": [], "halt": None,
            # M7 Step 12 part B (#13): the tool whose step came just before its permission prompt (the one asking)
            "perm_tool": None}


def new_chat(sid, e):
    return {"session": sid, "project": e.get("project"), "first": e.get("ts"), "last": e.get("ts"),
            "main": None, "ended": None, "steps": 0, "tool": None, "models": [], "edits": {},
            "perm": None, "perm_kind": None, "perm_clear": None, "perm_runs": None, "reply": None, "phases": None,
            "phase_ts": None, "bg": None, "bg_tests": False, "bg_reply": None, "turns": [], "turns_cut": None,
            "launch": None, "perm_tool": None}


# M7 Step 4b.2 (item H): a main session is timed by stretches, like a woken run. A chat's turn (its
# stretch) opens at its own prompt, or its first own line after a reply (a wake by a notice), and ends
# at its reply; a reply while its own background command may still run (its first reply after the
# command started) does not end it, as a run's stop then is no report-back. A turn with no line of
# the session (its own or its runs') for TURN_GAP_S ends at its last line: the chat went quiet.
# A chat record keeps "turns": [[start, last, open], ...] in time order, and "turns_cut": the turns
# folded past TURNS_MAX ({"s": seconds, "n": count, "to": time}, or None).
TURN_GAP_S = 1800            # the board's no-signal time (server/livestate.py NO_SIGNAL_S)
TURNS_MAX = 400
TURN_OPENERS = ("prompt", "tool", "permission_wait", "session_start")


def _turn_alive(c, ts):
    """Any line of the session at ts: an open turn quiet for more than TURN_GAP_S ends at its last
    line; one that is still going is alive at ts."""
    turns = c.setdefault("turns", [])
    if turns and turns[-1][2]:
        gap = _secs(turns[-1][1], ts)
        if gap is not None and gap > TURN_GAP_S:
            turns[-1][2] = False
        elif ts > turns[-1][1]:
            turns[-1][1] = ts


def _turn_line(c, k, ts):
    """The chat's own line of kind k at ts: it opens a turn, or a reply (or the session's end) ends one."""
    turns = c.setdefault("turns", [])
    is_open = bool(turns) and turns[-1][2]
    if k in TURN_OPENERS and not is_open:
        turns.append([ts, ts, True])
    elif k == "reply" and is_open:
        if c.get("bg") and not c.get("bg_reply") and ts >= c["bg"]:
            return                     # its own background command may still run: the turn goes on
        turns[-1][1], turns[-1][2] = ts, False
    elif k == "session_end" and is_open:
        turns[-1][1], turns[-1][2] = ts, False


def _turn_ok(t):
    return isinstance(t, (list, tuple)) and len(t) == 3 and _ts(t[0]) and _ts(t[1]) and t[1] >= t[0]


def merge_turns(o, n):
    """(turns, turns_cut) of two records of one chat (the saved one o, a newer build n). Turns that
    overlap are one turn (a build of the last 2 hours sees a turn from the window's edge): an open
    turn joins a later one that starts within TURN_GAP_S of its last line; the joined turn is open
    when its newest last line is (a tie: closed, the record that saw the reply knows more). Turns
    folded into turns_cut (the record whose fold reaches later) are never counted twice."""
    cuts = [x for x in ((o or {}).get("turns_cut"), (n or {}).get("turns_cut")) if isinstance(x, dict) and _ts(x.get("to"))]
    cut = max(cuts, key=lambda x: x["to"]) if cuts else None
    rows = [list(t) for t in ((o or {}).get("turns") or []) + ((n or {}).get("turns") or []) if _turn_ok(t)]
    if cut:
        rows = [t for t in rows if t[0] > cut["to"]]
    rows.sort(key=lambda t: (t[0], t[1]))
    out = []
    for t in rows:
        if out:
            c = out[-1]
            gap = _secs(c[1], t[0])
            if t[0] <= c[1] or (c[2] and gap is not None and gap <= TURN_GAP_S):
                if t[1] > c[1]:
                    c[1], c[2] = t[1], bool(t[2])
                elif t[1] == c[1]:
                    c[2] = bool(c[2] and t[2])
                continue
        out.append([t[0], t[1], bool(t[2])])
    if len(out) > TURNS_MAX:
        old, out = out[:len(out) - TURNS_MAX], out[len(out) - TURNS_MAX:]
        cut = {"s": int((cut or {}).get("s") or 0) + int(round(sum(_secs(t[0], t[1]) or 0 for t in old))),
               "n": int((cut or {}).get("n") or 0) + len(old), "to": old[-1][1]}
    return out, (dict(cut) if cut else None)


def build(lines):
    """{"runs": {agent: record}, "chats": {session: record}} from log lines (any order; each line
    id counts once; a start line counts once per id and time: M7 Step 4b.1 round 3, item 1, an old
    run's wake kept its first start's id at a later time, as server/activity.py line_key)."""
    rows, seen = [], set()
    for e in lines or []:
        if not isinstance(e, dict) or not _ts(e.get("ts")):
            continue
        lid = e.get("id")
        if lid is not None and e.get("kind") == "agent_start":
            lid = (lid, e["ts"])
        if lid is not None:
            if lid in seen:
                continue
            seen.add(lid)
        rows.append(e)
    rows.sort(key=lambda e: e["ts"])
    runs, chats, last_tool = {}, {}, {}
    recent = {}        # session: [(time, agent or None, tool)] of its tool steps of the last PERM_LINK_S
    unsure = {}        # session: the runs that could have asked for the chat's open prompt
    for e in rows:
        k = e.get("kind")
        sid = e.get("session")
        aid = e.get("agent")
        ts = e["ts"]
        if sid is not None:
            c = chats.setdefault(sid, new_chat(sid, e))
            _turn_alive(c, ts)
            c["last"] = ts
            if e.get("project"):
                c["project"] = e.get("project")
            # M7 Step 12 part B (#13): its launch folder, to find its own session file (server/asks.py)
            if isinstance(e.get("launch"), str) and e["launch"]:
                c["launch"] = e["launch"][:200]
        else:
            c = None
        if aid and isinstance(aid, str) and k in RUN_KINDS:
            r = runs.setdefault(aid, new_run(aid, e))
            r["last"] = max(r["last"] or ts, ts)
            if e.get("project"):
                r["project"] = e.get("project")
            if isinstance(e.get("launch"), str) and e["launch"]:
                r["launch"] = e["launch"][:200]
            if e.get("source") == "hook":
                r["hook"] = True
            if k != "tool":
                r["description"] = e.get("description") or r["description"]
                r["agent_type"] = e.get("agent_type") or r["agent_type"]
                if "depth" in e and not r["tree"]:
                    r["parent"] = e.get("parent") if isinstance(e.get("parent"), str) else None
                    d = e.get("depth")
                    r["depth"] = d if isinstance(d, int) and not isinstance(d, bool) else None
                    r["workflow"] = e.get("workflow") if isinstance(e.get("workflow"), str) else None
                    r["tree"] = True
            add_model(r["models"], e.get("model"), ts)
            if k == "agent_start":
                if ts not in r["starts"] and len(r["starts"]) < STARTS_MAX:
                    r["starts"].append(ts)
                # M7 Step 4b round 3 (item 5): any run of the chat that starts after a prompt the
                # board could not give to one run means the chat went on: the prompt was answered
                if sid is not None and sid in unsure and c is not None and c.get("perm") and ts > c["perm"]:
                    c["perm_clear"] = ts
                    unsure.pop(sid, None)
            elif k == "agent_stop":
                r["stop_any"] = ts
                _cost(r, e, ts)           # M7 Step 10c: from a stop line of any source
                if e.get("source") == "hook":
                    r["stop"] = ts
                    _moved(r, e)          # 4b.2.1 round 2: its commands moved to the background, as starts
                    if r.get("bg") and not r.get("bg_stop") and ts >= r["bg"]:
                        r["bg_stop"] = ts
                    # M7 Step 4b.1 (item A9): the hook's stop line counts the turn's tool calls
                    # ("tools": {"Bash": 3, "SubagentHandback": 1}); a report-back counted there
                    # ends the wait even when its own tool line never reached the log
                    if _handed_back(e):
                        _handback(r, dict(e, tool=HANDBACK_TOOL))
                    _done(r, e)
                    _stop_kind(r, ts)
                # round 3 (item 5): a candidate that stops is no longer a candidate
                if sid is not None and sid in unsure and aid in unsure[sid]:
                    unsure[sid].discard(aid)
                    if not unsure[sid]:
                        if c is not None:
                            c["perm_clear"] = ts
                        unsure.pop(sid, None)
            elif k == "tool":
                r["steps"] += 1
                r["tool"] = _tool(e)
                _edit(r, e)
                _phase(r, e)
                _verdict(r, e)
                _bg(r, e)
                _handback(r, e)
                if sid is not None:
                    last_tool[sid] = (ts, aid, e.get("tool"))
                    _recent(recent, sid, ts, aid, e.get("tool"))
                    if sid in unsure and aid in unsure[sid]:
                        unsure[sid].discard(aid)
                        if not unsure[sid]:
                            if c is not None:
                                c["perm_clear"] = ts
                            unsure.pop(sid, None)
            continue
        if c is None or k not in MAIN_KINDS:
            continue
        if k == "permission_wait":
            # The hook gets no agent id with a permission prompt (Certain, 136 of 136 real lines).
            # Claude Code asks right after the tool step that needs the yes (an AskUserQuestion
            # step asks too), so the prompt belongs to the run (or the chat) whose tool step came
            # just before it, within a minute. A run's prompt is not the chat's own line.
            prev = last_tool.get(sid)
            gap = _secs(prev[0], ts) if prev else None
            near = prev is not None and gap is not None and 0 <= gap < PERM_LINK_S
            kind = "question" if near and prev[2] == "AskUserQuestion" else "permission"
            # M7 Step 4b round 2 (S3): when two or more runs of the chat had a tool step inside
            # PERM_LINK_S, the board cannot tell which one asked: the prompt goes on the chat,
            # never on a guessed run.
            askers = set()
            for t0, a, _ in recent.get(sid) or []:
                g = _secs(t0, ts)
                if a and g is not None and 0 <= g < PERM_LINK_S:
                    askers.add(a)
            asker_tool = prev[2] if near and isinstance(prev[2], str) else None
            if near and prev[1] and prev[1] in runs and len(askers) <= 1:
                runs[prev[1]]["perm"] = ts
                runs[prev[1]]["perm_kind"] = kind
                runs[prev[1]]["perm_tool"] = asker_tool
                continue
            c["perm"] = ts
            c["perm_kind"] = kind
            c["perm_tool"] = asker_tool
            if near and prev[1] and len(askers) > 1:
                unsure[sid] = set(askers)
            else:
                unsure.pop(sid, None)
            c["perm_runs"] = sorted(unsure[sid]) if sid in unsure else None
        c["main"] = {"kind": k, "ts": ts}
        _turn_line(c, k, ts)
        if k == "session_end":
            c["ended"] = ts
        else:
            c["ended"] = None
        if k == "tool":
            c["steps"] += 1
            c["tool"] = _tool(e)
            _edit(c, e)
            _phase(c, e)
            _bg(c, e)
            last_tool[sid] = (ts, None, e.get("tool"))
            _recent(recent, sid, ts, None, e.get("tool"))
            unsure.pop(sid, None)
        elif k == "reply":
            c["reply"] = ts
            _moved(c, e)                  # 4b.2.1 round 2: its commands moved to the background, as starts
            if c.get("bg") and not c.get("bg_reply") and ts >= c["bg"]:
                c["bg_reply"] = ts
            add_model(c["models"], e.get("model"), ts)
        elif k == "session_start":
            add_model(c["models"], e.get("model"), ts)
    for sid, xs in unsure.items():
        if sid in chats:
            chats[sid]["perm_runs"] = sorted(xs)
    # A backfill stop of a run the hook never saw is the only stop it can have (the hook was off).
    for r in runs.values():
        if not r["hook"] and r["stop"] is None and r["stop_any"]:
            r["stop"] = r["stop_any"]
    return {"runs": runs, "chats": chats}


HALTS = ("usage_limit", "signed_out")
TOKENS_AT_MAX = 2 * STOPS_MAX


def _halt(kind, ts, resets):
    """A halt as the record keeps it: its fixed word, the stop line's time and, for a usage limit, the reset
    time when the line gave one."""
    return {"kind": kind, "ts": ts, "resets": resets if kind == "usage_limit" and _ts(resets) else None}


def _cost(r, e, ts):
    """M7 Step 10c: a stop line's facts on its run. tokens: the run's tokens so far at this stop (the hook and the
    backfill write it when the transcript could be read; a line from before Step 10c has none: unknown, never 0).
    halt: Claude Code stopped it on a usage limit or a sign-out. A later stop line with no halt (it was woken and
    stopped again) clears an older halt."""
    t = e.get("tokens")
    if isinstance(t, int) and not isinstance(t, bool) and t >= 0:
        r["tokens_at"] = _merge_tokens(r.get("tokens_at"), [[ts, t]])
    h = e.get("halt")
    if h in HALTS:
        r["halt"] = _halt(h, ts, e.get("resets"))
    elif isinstance(r.get("halt"), dict) and ts > (r["halt"].get("ts") or ""):
        r["halt"] = None


def _merge_tokens(a, b):
    """Both lists of [time, tokens], one per time (the larger count: both saw the same lines), in time order;
    the newest TOKENS_AT_MAX kept (round 3b), so the run's tokens so far stay current."""
    by = {}
    for item in list(a or []) + list(b or []):
        if (isinstance(item, (list, tuple)) and len(item) == 2 and _ts(item[0]) and isinstance(item[1], int)
                and not isinstance(item[1], bool) and item[1] >= 0):
            by[item[0]] = max(by.get(item[0], 0), item[1])
    return [[t, by[t]] for t in sorted(by)][-TOKENS_AT_MAX:]


def _recent(recent, sid, ts, aid, tool):
    """Keep the session's tool steps of the last PERM_LINK_S (the rows come in time order)."""
    xs = recent.setdefault(sid, [])
    xs.append((ts, aid, tool))
    while xs and (_secs(xs[0][0], ts) or 0) >= PERM_LINK_S:
        xs.pop(0)


def _later(a, b):
    """The later of two ISO times (None when both are None)."""
    if not a:
        return b
    if not b:
        return a
    return max(a, b)


def _earlier(a, b):
    if not a:
        return b
    if not b:
        return a
    return min(a, b)


def _merge_models(a, b):
    out = [list(x) for x in sorted((a or []) + (b or []), key=lambda x: str(x[1] or ""))]
    merged = []
    for m, ts in out:
        add_model(merged, m, ts)
    return merged


def _merge_edits(a, b):
    out = dict(a or {})
    for f, ts in (b or {}).items():
        out[f] = _later(out.get(f), ts)
    if len(out) > EDITS_MAX:
        keep = sorted(out.items(), key=lambda kv: kv[1], reverse=True)[:EDITS_MAX]
        out = dict(keep)
    return out


def _newer_of(o, n):
    """o and n are two records of one run or chat; the one whose last line is newer, n on a tie."""
    return n if (n.get("last") or "") >= (o.get("last") or "") else o


def _merge_phase(out, o, n):
    """The newer phase marker of the two records."""
    pick = n if (n.get("phase_ts") or "") >= (o.get("phase_ts") or "") else o
    if not pick.get("phases"):
        pick = o if pick is n else n
    out["phases"] = pick.get("phases")
    out["phase_ts"] = pick.get("phase_ts")


def _merge_bg(out, o, n, end):
    """The newer background command of the two records (round 3, item 1), with the first stop
    line after it that either record saw."""
    bo, bn = o.get("bg") or "", n.get("bg") or ""
    pick = n if bn >= bo else o
    out["bg"] = pick.get("bg")
    out["bg_tests"] = bool(pick.get("bg_tests"))
    out[end] = _earlier(o.get(end), n.get(end)) if bo == bn else pick.get(end)
    if end == "bg_stop":
        # round 4 (item 1): a report-back after the command ends its wait in the joined record too
        back = _later(o.get("bg_back"), n.get("bg_back"))
        out["bg_back"] = back
        if back and out["bg"] and back >= out["bg"]:
            out["bg"], out["bg_tests"], out["bg_stop"] = None, False, None


def merge_run(o, n, live=False):
    """One run's record from an older record o (the saved file, or the last full build) and a
    newer one n (a later full build, or the last 2 hours: live=True). Nothing known is ever
    lost: the first time, the start times, the edits and the engines are joined; the step
    count never shrinks. live=True: n was built from the last 2 hours only, so its steps after
    o's last tool step are added to o's count; otherwise the larger count is kept (a full
    build counts every line still in reach)."""
    top = _newer_of(o, n)
    out = dict(top)
    out["first"] = _earlier(o.get("first"), n.get("first"))
    out["last"] = _later(o.get("last"), n.get("last"))
    out["starts"] = sorted(set((o.get("starts") or []) + (n.get("starts") or [])))[:STARTS_MAX]
    out["hook"] = bool(o.get("hook") or n.get("hook"))
    for key in ("description", "agent_type", "project", "launch"):
        out[key] = top.get(key) or o.get(key) or n.get(key)
    if live and o.get("project"):
        out["project"] = o["project"]       # the full build's project, mapped by projects.yaml
    if not out.get("tree"):
        other = o if top is n else n
        if other.get("tree"):
            for key in ("parent", "depth", "workflow", "tree"):
                out[key] = other.get(key)
    out["stop"] = _later(o.get("stop"), n.get("stop"))
    out["stop_any"] = _later(o.get("stop_any"), n.get("stop_any"))
    out["stops"] = _merge_stops(o.get("stops"), n.get("stops"))
    # M7 Step 10c: the tokens of both records (a saved record from before has none), and the newer halt; a stop
    # line after it (seen by either record: it was woken and stopped again) ends it
    out["tokens_at"] = _merge_tokens(o.get("tokens_at"), n.get("tokens_at"))
    halts = [h for h in (o.get("halt"), n.get("halt")) if isinstance(h, dict) and h.get("kind") in HALTS and _ts(h.get("ts"))]
    h = max(halts, key=lambda h: h["ts"]) if halts else None
    out["halt"] = h if h and (out["stop_any"] or "") <= h["ts"] else None
    # 4b.1 round 3 (item 7): both records' background starts and stop counts (the larger count of one
    # time: both saw the same lines)
    bs, bd = {}, {}
    for key, into in (("bg_starts", bs), ("bg_done", bd)):
        for d in (o.get(key), n.get(key)):
            for t, c in (d or {}).items() if isinstance(d, dict) else ():
                if _ts(t) and isinstance(c, int) and not isinstance(c, bool):
                    into[t] = max(into.get(t, 0), c)
    out["bg_starts"], out["bg_done"] = _keep(bs), _keep(bd)
    out["perm"] = _later(o.get("perm"), n.get("perm"))
    out["perm_kind"] = (n if (n.get("perm") or "") >= (o.get("perm") or "") else o).get("perm_kind")
    out["perm_tool"] = (n if (n.get("perm") or "") >= (o.get("perm") or "") else o).get("perm_tool")
    _merge_phase(out, o, n)
    # M7 Step 4b.1: the newer verdict of the two records
    vpick = n if (n.get("verdict_ts") or "") >= (o.get("verdict_ts") or "") else o
    if not vpick.get("verdict"):
        vpick = o if vpick is n else n
    out["verdict"], out["verdict_ts"] = vpick.get("verdict"), vpick.get("verdict_ts")
    # M7 Step 10: its counts travel with the picked verdict (a saved record from before has none: None)
    for key in VERDICT_COUNTS:
        out[key] = verdict_count(vpick.get(key))
    _merge_bg(out, o, n, "bg_stop")
    tools = [t for t in (o.get("tool"), n.get("tool")) if isinstance(t, dict)]
    out["tool"] = max(tools, key=lambda t: t.get("ts") or "") if tools else None
    if live:
        since = (o.get("tool") or {}).get("ts") or ""
        extra = sum(1 for t in n.get("_tool_ts") or [] if t > since)
        out["steps"] = max(o.get("steps") or 0, (o.get("steps") or 0) + extra, n.get("steps") or 0)
    else:
        out["steps"] = max(o.get("steps") or 0, n.get("steps") or 0)
    out["models"] = _merge_models(o.get("models"), n.get("models"))
    out["edits"] = _merge_edits(o.get("edits"), n.get("edits"))
    out.pop("_tool_ts", None)
    return out


def _merge_stops(a, b):
    """4b.1 round 2: both records' stop lines, one per time, in order (a "back" or "bg" kind wins
    over a plain "stop" of the same time: the record that saw the turn's report-back knows more)."""
    by = {}
    for item in list(a or []) + list(b or []):
        if not (isinstance(item, (list, tuple)) and len(item) == 2 and _ts(item[0])):
            continue
        t, k = item[0], item[1] if item[1] in ("back", "bg", "stop") else "stop"
        if by.get(t) in (None, "stop"):
            by[t] = k
    return [[t, by[t]] for t in sorted(by)][:STOPS_MAX]


def merge_chat(o, n, live=False):
    top = _newer_of(o, n)
    out = dict(top)
    out["first"] = _earlier(o.get("first"), n.get("first"))
    out["last"] = _later(o.get("last"), n.get("last"))
    out["project"] = (o.get("project") if live else None) or top.get("project") or o.get("project") or n.get("project")
    out["perm"] = _later(o.get("perm"), n.get("perm"))
    out["perm_kind"] = (n if (n.get("perm") or "") >= (o.get("perm") or "") else o).get("perm_kind")
    out["perm_clear"] = _later(o.get("perm_clear"), n.get("perm_clear"))
    out["perm_runs"] = (n if (n.get("perm") or "") >= (o.get("perm") or "") else o).get("perm_runs")
    out["perm_tool"] = (n if (n.get("perm") or "") >= (o.get("perm") or "") else o).get("perm_tool")
    out["launch"] = top.get("launch") or o.get("launch") or n.get("launch")      # M7 Step 12 part B (#13)
    _merge_phase(out, o, n)
    _merge_bg(out, o, n, "bg_reply")
    out["reply"] = _later(o.get("reply"), n.get("reply"))
    tools = [t for t in (o.get("tool"), n.get("tool")) if isinstance(t, dict)]
    out["tool"] = max(tools, key=lambda t: t.get("ts") or "") if tools else None
    mains = [m for m in (o.get("main"), n.get("main")) if isinstance(m, dict)]
    out["main"] = max(mains, key=lambda m: m.get("ts") or "") if mains else None
    out["ended"] = out["main"]["ts"] if out["main"] and out["main"].get("kind") == "session_end" else None
    if live:
        since = (o.get("tool") or {}).get("ts") or ""
        extra = sum(1 for t in n.get("_tool_ts") or [] if t > since)
        out["steps"] = max(o.get("steps") or 0, (o.get("steps") or 0) + extra, n.get("steps") or 0)
    else:
        out["steps"] = max(o.get("steps") or 0, n.get("steps") or 0)
    out["models"] = _merge_models(o.get("models"), n.get("models"))
    out["edits"] = _merge_edits(o.get("edits"), n.get("edits"))
    # M7 Step 4b.2 (item H): both records' turns, joined
    out["turns"], out["turns_cut"] = merge_turns(o, n)
    out.pop("_tool_ts", None)
    return out


def merge(old, new, live=False):
    """old and new histories joined (see merge_run). Every record of old stays."""
    old = old if isinstance(old, dict) else {}
    new = new if isinstance(new, dict) else {}
    out = {"runs": dict(old.get("runs") or {}), "chats": dict(old.get("chats") or {})}
    for aid, n in (new.get("runs") or {}).items():
        o = out["runs"].get(aid)
        out["runs"][aid] = merge_run(o, n, live) if o else _clean(n)
    for sid, n in (new.get("chats") or {}).items():
        o = out["chats"].get(sid)
        out["chats"][sid] = merge_chat(o, n, live) if o else _clean(n)
    return out


def _clean(rec):
    out = dict(rec)
    out.pop("_tool_ts", None)
    return out


def build_live(lines):
    """build() for the last 2 hours of lines, with each record's tool step times kept (as
    "_tool_ts", never saved) so merge(..., live=True) can add the steps the saved record has
    not counted yet."""
    hist = build(lines)
    times = {}
    for e in lines or []:
        if isinstance(e, dict) and e.get("kind") == "tool" and _ts(e.get("ts")):
            key = ("run", e.get("agent")) if e.get("agent") else ("chat", e.get("session"))
            times.setdefault(key, set()).add((e["ts"], e.get("id")))
    for aid, r in hist["runs"].items():
        r["_tool_ts"] = sorted(t for t, _ in times.get(("run", aid), ()))
    for sid, c in hist["chats"].items():
        c["_tool_ts"] = sorted(t for t, _ in times.get(("chat", sid), ()))
    return hist


def for_project(hist, pid):
    """The runs and chats of one project (case-insensitive id)."""
    p = str(pid or "").lower()
    hist = hist if isinstance(hist, dict) else {}
    return {"runs": {k: v for k, v in (hist.get("runs") or {}).items() if str(v.get("project") or "").lower() == p},
            "chats": {k: v for k, v in (hist.get("chats") or {}).items() if str(v.get("project") or "").lower() == p}}


# ------------------------------------------------------------------ the saved file

def load(path):
    """The saved history, or an empty one. A file that cannot be read is moved aside (kept in
    data/ as run-history.json.unreadable-<time>, never deleted) so the next save starts clean."""
    path = Path(path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("runs"), dict) and isinstance(d.get("chats"), dict):
            return {"runs": d["runs"], "chats": d["chats"]}
        raise ValueError("not a run history")
    except FileNotFoundError:
        return {"runs": {}, "chats": {}}
    except (OSError, ValueError):
        try:
            aside = path.with_name("%s.unreadable-%s" % (path.name, time.strftime("%Y%m%d-%H%M%S")))
            n = 1
            while aside.exists():
                n += 1
                aside = path.with_name("%s.unreadable-%s-%d" % (path.name, time.strftime("%Y%m%d-%H%M%S"), n))
            os.rename(str(path), str(aside))
        except OSError:
            pass
        return {"runs": {}, "chats": {}}


def dump(hist):
    return json.dumps({"version": VERSION, "runs": hist.get("runs") or {}, "chats": hist.get("chats") or {}},
                      ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def save(path, hist, last_text=None):
    """Write the history atomically when it differs from last_text. Returns the text written
    (or last_text when nothing changed, or when the write failed: the next build tries again)."""
    text = dump(hist)
    if text == last_text:
        return last_text
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="ascii", newline="\n") as f:
            f.write(text)
            f.write("\n")
        os.replace(tmp, path)
    except OSError:
        return last_text
    return text
