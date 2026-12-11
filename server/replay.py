"""Replay a step (M7 Step 8.2, docs/M7-STEP8.2-DESIGN.md): the moments of each step, built only from
what the board already keeps. Read only: nothing is recorded, nothing is rewritten, no file is moved.

Where the facts come from:
- the run history (server/runhistory.py: data/run-history.json, joined with the last 2 hours of
  data/activity.jsonl by the caller): each run's start, its stop, its reviewer verdict and its last
  permission prompt;
- the team file (teams.board_view): the roles a run lands in (teamlive.match_run, the board's own
  matching, never a guess), the plan's step ids and names, and the milestones (a step marked done);
- the project's log file (the team file's log_file, else the board's convention): the step's verdict
  section, for its one line on what it teaches. A verdict with no such line gives no line; a line is
  never made up.

A moment is one fact with its time: a run started ("start"), a run started right after another role's
run ended ("handoff", with "from"), a run ended ("done", or "failed" when a reviewer sent the work back),
a run waited on you ("needs", its permission prompt), and the step passed ("passed", the step's last
moment, when the milestones mark it done or every reviewer of its last round said pass). Facts only:
role names, step ids, rounds, times and kinds; no run names, no chat text, no paths.
"""

import json
import re
from pathlib import Path

from . import report, runhistory, teamlive

MAX_MOMENTS = 400            # per step, the newest kept (a very long step still opens quickly)
LESSON_MAX = 280             # the tooltip is 280 px wide; a longer line is cut at a word
LOG_MAX = 16 * 1024 * 1024   # the log's newest part when it is bigger (the newest verdict counts)
KINDS = ("start", "handoff", "done", "failed", "needs", "passed")
_ORDER = {"done": 0, "failed": 0, "needs": 1, "start": 2}


def read_saved(path):
    """(history, ok) from data/run-history.json, read only. A missing file is an empty history; a file
    that cannot be read is (None, False): unlike runhistory.load, it is never moved aside here."""
    try:
        with open(Path(path), "r", encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return {"runs": {}, "chats": {}}, True
    except (OSError, ValueError):
        return None, False
    if isinstance(d, dict) and isinstance(d.get("runs"), dict):
        return {"runs": d["runs"], "chats": d.get("chats") if isinstance(d.get("chats"), dict) else {}}, True
    return None, False


def _ts(v):
    return v if isinstance(v, str) and runhistory._ts(v) else None


def _run_moments(role, rnd, rec):
    """The moments of one run: its first start, its waiting on you, its end (when it ended)."""
    starts = sorted(t for t in (rec.get("starts") or []) if _ts(t))
    start = starts[0] if starts else _ts(rec.get("first"))
    if not start:
        return []
    out = [{"t": start, "kind": "start", "role": role, "round": rnd}]
    end = _ts(rec.get("stop")) or _ts(rec.get("stop_any"))
    if end and end < start:
        end = None
    perm = _ts(rec.get("perm"))
    if perm and perm >= start and (end is None or perm <= end):
        out.append({"t": perm, "kind": "needs", "role": role, "round": rnd})
    if end:
        out.append({"t": end, "kind": "failed" if rec.get("verdict") == "sent_back" else "done",
                    "role": role, "round": rnd, "verdict": rec.get("verdict")})
    return out


def _step_done(view, sid):
    """The milestone date when the team file marks this step done, else None."""
    for m in view.get("milestones") or []:
        if isinstance(m, dict) and teamlive.same_step(teamlive.step_id(m.get("title")), sid) and m.get("done"):
            return m.get("done")
    return None


def build(hist, pid, view, lessons=None):
    """[step, ...] newest first. step: {"id", "title", "rounds", "first", "last", "passed", "current",
    "lesson", "cut", "moments": [{"t", "kind", "role", "round", "from", "run"}]}. hist: a run history; view: the
    project's sound team view; lessons: {step id lower: line} from lessons_of."""
    agents = view.get("agents") or []
    phases = view.get("phases") or []
    plan = {}
    for ph in phases:
        sid = teamlive.step_id(ph)
        if sid and sid.lower() not in plan:
            plan[sid.lower()] = (sid, ph)
    runs = runhistory.for_project(hist, pid)["runs"]
    by_step = {}
    for rec in runs.values():
        if not isinstance(rec, dict):
            continue
        role, _how, parsed = teamlive.match_run(rec, agents, [v[0] for v in plan.values()])
        if not role or not parsed or not parsed.get("step"):
            continue
        key = str(parsed["step"]).lower()
        by_step.setdefault(key, []).append((role, parsed.get("round"), rec))
    cur = str(view.get("current_step_id") or "").lower()
    out = []
    for key, items in by_step.items():
        moments, ended = [], True
        for n, (role, rnd, rec) in enumerate(items):
            ms = _run_moments(role, rnd, rec)
            if ms and ms[-1]["kind"] not in ("done", "failed"):
                ended = False
            for m in ms:
                m["run"] = n  # the run's number in the step: two runs of one role that overlap stay apart
            moments.extend(ms)
        if not moments:
            continue
        moments.sort(key=lambda m: (m["t"], _ORDER.get(m["kind"], 3), m["role"]))
        # rounds: a run with no round in its name takes the round before it
        last = None
        for m in moments:
            if m["round"] is None:
                m["round"] = last if last is not None else 1
            last = m["round"]
        # a hand-off: a run starts right after another role's run ended
        for i, m in enumerate(moments):
            m["from"] = None
            if m["kind"] == "start" and i > 0:
                p = moments[i - 1]
                if p["kind"] in ("done", "failed") and p["role"] != m["role"]:
                    m["kind"] = "handoff"
                    m["from"] = p["role"]
        top = max(m["round"] for m in moments)
        verdicts = [m.get("verdict") for m in moments if m["round"] == top and m.get("verdict")]
        passed = ended and (bool(_step_done(view, key)) or (bool(verdicts) and all(v == "pass" for v in verdicts)))
        if passed:
            moments.append({"t": moments[-1]["t"], "kind": "passed", "role": None, "round": top, "from": None})
        for m in moments:
            m.pop("verdict", None)
        cut = max(0, len(moments) - MAX_MOMENTS)
        sid, title = plan[key] if key in plan else (_step_word(items), None)
        out.append({"id": sid, "title": title or ("Step " + str(sid)), "rounds": top,
                    "first": moments[0]["t"], "last": moments[-1]["t"], "passed": passed,
                    "current": key == cur, "lesson": (lessons or {}).get(key), "cut": cut,
                    "moments": moments[cut:]})
    out.sort(key=lambda s: (s["last"], s["first"]), reverse=True)
    return out


def _step_word(items):
    """The step id as the first run named it (a step the plan does not list)."""
    for _role, _rnd, rec in items:
        p = teamlive.parse_name(rec.get("description"))
        if p and p.get("step"):
            return p["step"]
    return "?"


# ------------------------------------------------------------------ the lesson line

_HEAD = re.compile(r"^ {0,3}(#{1,6})[ \t]+")
_VERDICT = re.compile(r"(?i)^ {0,3}(#{1,6})[ \t]+step[ \t]+([0-9A-Za-z][0-9A-Za-z.\-]*?)[.:,]?[ \t]+verdict\b")
_LESSON = re.compile(r"(?i)^[ \t]*(?:[-*][ \t]+)?(?:\*\*|__)?(?:what (?:it|this step) teaches|teaches|lesson)"
                     r"[ \t]*(?:\*\*|__)?[ \t]*:[ \t]*(?:\*\*|__)?[ \t]*(\S.*?)[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(```|~~~)")


def _clean(text):
    t = re.sub(r"\*\*|__|`", "", text)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > LESSON_MAX:
        cut = t[:LESSON_MAX - 3]
        t = (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(",;:") + "..."
    return t


def lessons_of(text):
    """{step id lower: line}: in each "Step <id> verdict" section of the log, its line that starts with
    "What it teaches:" (or "What this step teaches:", "Teaches:", "Lesson:"). A later verdict of the same
    step wins. No such line, no entry."""
    out, cur, level, fence = {}, None, 0, False
    for line in (text or "").splitlines():
        if _FENCE.match(line):
            fence = not fence
            continue
        if fence:
            continue
        h = _HEAD.match(line)
        if h:
            v = _VERDICT.match(line)
            if v:
                cur, level = v.group(2).lower(), len(v.group(1))
            elif cur and len(h.group(1)) <= level:
                cur = None
            continue
        if cur:
            m = _LESSON.match(line)
            if m:
                out[cur] = _clean(m.group(1))
    return out


def read_log(project, view):
    """The project's log text (read only, its newest LOG_MAX bytes), or ""."""
    try:
        path = report.project_files(project, view).get("log")
    except Exception:
        return ""
    if path is None:
        return ""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - LOG_MAX))
            raw = f.read(LOG_MAX)
    except OSError:
        return ""
    return raw.decode("utf-8", errors="replace")
