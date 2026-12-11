"""The states of M7 Step 4b, from facts only (agent starts, stops, tool steps and permission
prompts; never chat text). Pure functions over the records of server/runhistory.py.

A run (one sub-agent, told apart by its agent id) is:
- "working": it has not stopped and showed a sign of life lately;
- "waiting", wait "permission": a permission prompt came right after its own last tool step (an
  unanswered prompt is a sign of life: it waits, however long, and never reads "no signal");
- "finished": the hook saw its stop line after its last start and tool step (a resumed agent,
  started again, is working again: never a flicker to finished);
- "stopped", with a reason, in the run's history only (the box shows the run going now):
  "replaced": it has no stop line and a newer run of its role started after its last sign of
  life (a run the user stops leaves no stop line, Certain: skeptic run a119d987, 2026-10-29);
  "chat_ended": its chat ended after its last sign of life, with no stop line;
  "no_signal": no stop line from the hook and no sign of life for NO_SIGNAL_S (or only the
  backfill's stop, which is written when its transcript has gone quiet);
  "usage_limit" and "signed_out" (M7 Step 10c): Claude Code stopped it on a usage limit or an expired
  sign-in (halted), read before every other reason.

- "working" with wait "bg" (M7 Step 4b round 3, item 1): it stopped its turn while its own
  background command may still run (bg_wait): waiting on its own command, which counts as working;
- "stopped", reason "perm_unanswered" (round 3, item 12): it was asking for a permission and the
  log then recorded its end (the backfill's stop line): the question was never answered.
- M7 Step 8.7: work started through the run wrapper (server/bgruns.py, rec["wrap"]) keeps a run or a
  chat "working" with wait "bg" while it runs and until the run reports back; with no end line by its
  time limit the run is "stopped", reason "no_word" ("ended without a word").

A chat (a session's main session) is "working" (its own turn goes, or a run of it works or waits),
"waiting" with wait "permission" (a permission prompt of the chat itself is unanswered; a run's own
prompt makes the run wait, never its chat: mockup 4b-F), "question" (an AskUserQuestion prompt is
open; 4b.2.1 round 2), "reply" (it ended its turn), or "idle"
(nothing for IDLE_S), or "finished" (its session ended).
"""

from datetime import timedelta, timezone

from . import model_names
from .agents_live import parse_ts

NO_SIGNAL_S = 1800           # the board's stale time: a run quiet this long has no signal
IDLE_S = 1800                # a chat waiting this long is idle
REPLACE_GRACE_S = 30         # a run started this long before the older one is called replaced
STALL_S = 180                # "waiting, but nothing is running" after a few minutes
SAME_FILE_S = 900            # "two runs, one file": both edited it within 15 minutes of each other
# The three times above and NO_SIGNAL_S are the designer's proposals (docs/M7-STEP4B-DESIGN.md
# section 13 item 2), named so the owner's answer changes one line.
PENDING_S = 60               # a nameless run just started: its name comes at its first tool step
BG_WAIT_S = 3600             # round 3 (item 1): the longest wait on its own background command
# M7 Step 4b.2.1: an end counted on a stop line is never given to a background command the run started
# this close before that stop (a test run cannot end in seconds); the one number to change if the owner
# wants it looser or tighter.
BG_SETTLE_S = 60
# M7 Step 8.7: work started through the run wrapper (server/bgruns.py, rec["wrap"]). The tool step that
# starts the wrapper comes just before the wrapper's own start line; an ended (or lost) record still
# shows its result this long.
WORK_SLACK_S = 10
WORK_RECENT_S = 1800


def seconds_between(a, b):
    """|b - a| in seconds for two ISO times, or None."""
    ta, tb = parse_ts(a), parse_ts(b)
    if ta is None or tb is None:
        return None
    return abs((tb - ta).total_seconds())


def age(now, ts):
    t = parse_ts(ts)
    return (now - t).total_seconds() if t else float("inf")


def later(*xs):
    xs = [x for x in xs if x]
    return max(xs) if xs else None


def earlier(*xs):
    xs = [x for x in xs if x]
    return min(xs) if xs else None


def active(rec):
    """The run's last start or tool step (its last sign of working)."""
    return later(*(rec.get("starts") or []), (rec.get("tool") or {}).get("ts"), rec.get("first"))


def started(rec):
    starts = rec.get("starts") or []
    return starts[0] if starts else rec.get("first")


def stopped(rec):
    """True when the run's stop line (hook, or backfill for a run the hook never saw) comes after
    its last start and tool step."""
    stop = rec.get("stop")
    return bool(stop) and stop >= (active(rec) or "")


BACKFILL_SLACK_S = 60        # the backfill's stop carries the transcript's last reply time


def backfill_end(rec):
    """True when the hook saw the run but only the backfill wrote its stop line: its transcript
    went quiet (the backfill waits 10 minutes) with no stop from the hook, as when the user stops
    a run. The backfill's time is the transcript's last reply, which can be a little before the
    hook's last tool line; a start line after it, or a tool step well after it, is a resume."""
    sa = rec.get("stop_any")
    if not (rec.get("hook") and sa and not rec.get("stop")):
        return False
    starts = rec.get("starts") or []
    if starts and max(starts) > sa:
        return False
    tool_ts = (rec.get("tool") or {}).get("ts")
    if tool_ts and tool_ts > sa:
        t0, t1 = parse_ts(sa), parse_ts(tool_ts)
        if t0 is None or t1 is None or (t1 - t0).total_seconds() > BACKFILL_SLACK_S:
            return False
    return True


HALTS = ("usage_limit", "signed_out")


def halted(rec):
    """M7 Step 10c: "usage_limit" or "signed_out" when Claude Code stopped the run on a usage limit or an expired
    sign-in (rec["halt"], from its stop line or its transcript's newest line) and it has not gone on since: no start
    after it, and no tool step well after it (its last tool step can come a moment after the halt's time, as with
    the backfill's stop); else None."""
    h = rec.get("halt") if isinstance(rec, dict) else None
    if not (isinstance(h, dict) and h.get("kind") in HALTS and h.get("ts")):
        return None
    if any(s > h["ts"] for s in rec.get("starts") or []):
        return None
    tool_ts = (rec.get("tool") or {}).get("ts")
    if tool_ts and tool_ts > h["ts"]:
        t0, t1 = parse_ts(h["ts"]), parse_ts(tool_ts)
        if t0 is None or t1 is None or (t1 - t0).total_seconds() > BACKFILL_SLACK_S:
            return None
    return h["kind"]


def _plus(ts, s):
    """The ISO time s seconds after ts, or None."""
    t = parse_ts(ts)
    if t is None:
        return None
    return (t + timedelta(seconds=s)).astimezone(timezone.utc).replace(microsecond=0, tzinfo=None).isoformat() + "Z"


def _heard(w):
    """The newest line of a wrapper record: its start or its latest progress line."""
    return later(w.get("start"), w.get("last"))


def work_state(w, now):
    """M7 Step 8.7: the state of a run wrapper record (server/bgruns.py): "running", "ended" (its end
    line came), "no_word" (no line at all for its time limit since its newest line, start or
    progress: a crash, the PC off; never running forever), or None for no record."""
    if not isinstance(w, dict) or not w.get("start"):
        return None
    if w.get("end"):
        return "ended"
    if age(now, _heard(w)) >= (w.get("limit_s") or BG_WAIT_S):
        return "no_word"
    return "running"


def _reported(rec, w):
    """A run that reported back after its wrapper started waits on it no more (plan: "until it reports")."""
    back = (rec or {}).get("bg_back")
    return bool(back) and back >= w["start"]


def work_open(rec, now):
    """M7 Step 8.7: the wrapper record a run or a chat waits on now (running, and the run has not
    reported back since it started), else None."""
    w = (rec or {}).get("wrap")
    if work_state(w, now) != "running" or _reported(rec, w):
        return None
    return w


def work_lost(rec, now):
    """M7 Step 8.7: True when the run's wrapper record had no end line by its time limit and the run
    never reported back since it started: it "ended without a word"."""
    w = (rec or {}).get("wrap")
    return work_state(w, now) == "no_word" and not _reported(rec, w)


def work_fact(rec, now):
    """M7 Step 8.7: what the page shows of a run's or chat's wrapper record: {"what", "since", "end",
    "code", "done", "total", "tests", "state"}, while it runs and for WORK_RECENT_S after it ended (or
    after its time limit passed with no end), else None. Facts only, never a command."""
    w = (rec or {}).get("wrap")
    state = work_state(w, now)
    if state is None:
        return None
    if state != "running" and age(now, w.get("end") or _plus(_heard(w), w.get("limit_s") or BG_WAIT_S)) > WORK_RECENT_S:
        return None
    return {"what": w.get("what"), "since": w["start"], "end": w.get("end"), "code": w.get("code"),
            "done": w.get("done"), "total": w.get("total"), "tests": bool(w.get("tests")), "state": state}


def bg_wait(rec, now, stop_key="bg_stop", bg_wait_s=BG_WAIT_S):
    """M7 Step 4b round 3 (item 1): the time a run (or a chat, stop_key "bg_reply") stopped its turn
    while its own background command may still run, else None. It waits from its first stop line
    after the command started (the hook's "bg": true) until its next start or tool step, a later
    stop line (written after the command could have ended), or bg_wait_s.
    M7 Step 8.7: work it started through the run wrapper and that still runs: the wrapper's start,
    whatever the hook's lines say (the hook cannot see a chat's command end, and its rule gives up
    after a later turn or an hour)."""
    rec = rec or {}
    w = work_open(rec, now)
    if w:
        return w["start"]
    # a wrapper that ended without a word is the background command the hook saw (its "bg" step comes just
    # before the wrapper's start): the hook's rule never keeps it waiting past the wrapper's own limit; a
    # command started after it is another one and keeps the rule
    if work_lost(rec, now):
        newest = later(rec.get("bg"), *(k for k in (rec.get("bg_starts") or {}) if isinstance(k, str)))
        if (newest or "") <= (_plus(rec["wrap"]["start"], WORK_SLACK_S) or ""):
            return None
    if stop_key == "bg_stop":
        # M7 Step 4b.1 round 3 (item 7): a run waits while ANY of its own background commands still
        # runs: at its last stop, the commands it started (since its last report-back) less those whose
        # end woke it. It waits from that stop. When the log cannot tell (bg_open None), the rule below.
        stop = rec.get("stop")
        n = bg_open(rec, stop) if stop else None
        if n is not None:
            if not n or (active(rec) or "") > stop or age(now, stop) >= bg_wait_s:
                return None
            return stop
    bg, at = rec.get("bg"), rec.get(stop_key)
    if not bg or not at or at < bg:
        return None
    if stop_key == "bg_stop" and rec.get("stop") != at:
        return None
    if (active(rec) or "") > at:
        return None
    if age(now, at) >= bg_wait_s:
        return None
    return at


def bg_open(rec, at):
    """M7 Step 4b.1 round 3 (item 7): how many of the run's own background commands still run at time
    at (its stop line): those it started after its last report-back (a report-back ends every wait at
    once, 4b round 4) and up to at, less those that ended in that time: the hook's count on each of its
    stop lines after the first of those starts (per turn: the notice that woke it, and those that reached
    it while it worked). None when the log cannot tell: no starts counted (a record from before this
    count), or a stop line in that time that carries no count (an older hook, the backfill, or a
    transcript the hook could not read): the caller keeps the rule before (a later stop ends the wait).
    M7 Step 4b.1 round 4 (item b, 2026-11-02): a stop line with no count turns the count off
    only for its own turn, never for the whole run. At a stop with no count: None (the rule before
    decides that turn). At a later stop with its count, the commands started up to the newest stop
    with no count are under the rule before (a later stop ends their wait), and the count goes on
    with the commands started after it. Ends counted after that stop may still be the older
    commands' ends (a count says how many ended, never which): they are given to the older commands
    first (as many as could still have run), so an older end never ends a newer command's wait."""
    rec = rec or {}
    starts = rec.get("bg_starts")
    if not at or not isinstance(starts, dict) or not starts:
        return None
    back = rec.get("bg_back") or ""
    mine = sorted(t for t in starts if back < t <= at)
    n = sum(starts[t] for t in mine if _count(starts[t]))
    if not mine or not n:
        return 0
    done = rec.get("bg_done") if isinstance(rec.get("bg_done"), dict) else {}
    times = {s[0] for s in rec.get("stops") or [] if isinstance(s, (list, tuple)) and s and isinstance(s[0], str)}
    times = sorted(t for t in times | {at} if mine[0] < t <= at and t > back)
    if not _count(done.get(at)):
        return None
    # the newest stop with no count before this one: the commands up to it are the older ones
    base = max([t for t in times if t < at and not _count(done.get(t))] or [""])
    old = [t for t in mine if t <= base]
    new = [t for t in mine if t > base]
    old_left = sum(starts[t] for t in old if _count(starts[t])) - sum(done[t] for t in times if t <= base and _count(done.get(t)))
    old_left = max(0, old_left)
    n = sum(starts[t] for t in new if _count(starts[t]))
    if not new or not n:
        return 0
    # M7 Step 4b.2.1 (2026-11-05: a run waiting on its own tests never shows finished): an end
    # counted at a stop is given to the older commands first, then to the commands started in that
    # turn, but never to one started less than BG_SETTLE_S before the stop (the critic of 5b round 5
    # started its last browser rerun 9 s before it stopped its turn; its stop line counted 2 ends, one
    # of them a command the hook had never counted as a start, so the count read 0 open and the box
    # said finished for 27 minutes). More ends than could have happened: the count cannot be trusted,
    # None, and the caller waits until the command's end is seen or the hour runs out.
    ended = 0
    for t in times:
        if t <= base:
            continue
        k = done.get(t)
        if not _count(k):
            return None
        take = min(old_left, k)
        old_left -= take
        rest = k - take
        if rest:
            could = sum(starts[s] for s in new if s <= t and _count(starts[s])
                        and (seconds_between(s, t) or 0) >= BG_SETTLE_S) - ended
            if rest > max(0, could):
                return None
        ended += rest
    return max(0, n - ended)


def _count(v):
    """A whole count (never a bool)."""
    return isinstance(v, int) and not isinstance(v, bool)


def run_status(rec, now, newer_start=None, chat_ended=None, no_signal_s=NO_SIGNAL_S):
    """(status, reason, wait) for one run record. newer_start: the start time of the first newer
    run of the same role that started at or after this run's last line (None when there is
    none). chat_ended: the time its chat ended, or None."""
    # M7 Step 10c: Claude Code stopped it (a usage limit, a sign-out): the plain cause, before any other reading
    halt = halted(rec)
    if halt:
        return "stopped", halt, None
    if stopped(rec):
        # round 3 (item 1): a stop while its own background command runs is a wait, never an end
        # (unless a newer run of the same name has started since)
        if bg_wait(rec, now) and not (newer_start and newer_start >= (rec.get("stop") or "")):
            # M7 Step 4b.1 (item A9): a run whose chat has ended since it stopped its turn can never
            # be woken to report back (its chat is gone): it no longer waits on its own command. It
            # never reported back, so it is "stopped" (its chat ended), not "finished"
            if chat_ended and chat_ended >= (rec.get("stop") or ""):
                return "stopped", "chat_ended", None
            return "working", None, "bg"
        # M7 Step 8.7: its wrapper's work had no end line by its time limit and it never reported back:
        # it ended without a word (never "finished", never running forever)
        if work_lost(rec, now) and not (newer_start and newer_start >= (rec.get("stop") or "")):
            if chat_ended and chat_ended >= (rec.get("stop") or ""):
                return "stopped", "chat_ended", None
            return "stopped", "no_word", None
        # M7 Step 4b.2 (item I.1, the owner's yes): a run that stopped its turn while its own background
        # command could still run, and was neither woken nor reported back within BG_WAIT_S, never
        # finished: it stopped with no sign of life (its chat ended since: "chat_ended")
        if bg_wait(rec, now, bg_wait_s=float("inf")) and not (newer_start and newer_start >= (rec.get("stop") or "")):
            if chat_ended and chat_ended >= (rec.get("stop") or ""):
                return "stopped", "chat_ended", None
            return "stopped", "no_signal", None
        return "finished", None, None
    last = rec.get("last")
    if newer_start and newer_start >= (last or "") and age(now, newer_start) >= REPLACE_GRACE_S:
        return "stopped", "replaced", None
    if chat_ended and chat_ended >= (last or ""):
        return "stopped", "chat_ended", None
    # M7 Step 4b round 2 (S1): an unanswered prompt is a sign of life, tested before the
    # no-signal time (and before the backfill's stop, written once the transcript went quiet).
    if rec.get("perm") and rec["perm"] >= (active(rec) or ""):
        # round 3 (item 12, the owner's yes): once the log records its end while the prompt is open
        # (the backfill's stop line), it is no longer waiting: it stopped, its question unanswered
        if backfill_end(rec):
            return "stopped", "perm_unanswered", None
        return "waiting", None, wait_kind(rec)
    # M7 Step 8.7: in its own turn while its wrapper's work runs: never "no signal" (a long test run in
    # the foreground leaves no tool step); with no tool step since the work started it waits on it
    w = work_open(rec, now)
    if w:
        quiet = ((rec.get("tool") or {}).get("ts") or "") <= (_plus(w["start"], WORK_SLACK_S) or "")
        return "working", None, "bg" if quiet else None
    if backfill_end(rec) or age(now, last) > no_signal_s:
        return "stopped", "no_word" if work_lost(rec, now) else "no_signal", None
    return "working", None, None


def seen_until(rec, status, now_text, newer_start=None, chat_ended=None, no_signal_s=NO_SIGNAL_S):
    """M7 Step 9c round 9b (SF-1): until when the board showed a run going. now_text while it works or waits.
    Once it does not, a time fixed by its log: the time of the reason it stopped when the log holds it (its
    chat's end, the newer run's start plus the grace), else the latest its rule can have flipped it (its last
    line plus the no-signal time, its stop plus the background wait's limit, its wrapper's limit). Its last
    line alone can come long before the flip (a run shown working until it was quiet for the no-signal time),
    so it never seems to have ended before the runs that started while it was still shown going."""
    if status[0] in ("working", "waiting"):
        return now_text
    rec = rec or {}
    w = rec.get("wrap") if isinstance(rec.get("wrap"), dict) else {}
    ts = [rec.get("stop"), rec.get("last"), rec.get("stop_any"), rec.get("perm"), rec.get("bg_back"), w.get("end")]
    if status[0] == "finished":
        # a newer run of its name ends its wait on its own background command (run_status)
        ts.append(newer_start)
    elif status[1] == "chat_ended":
        ts.append(chat_ended)
    elif status[1] == "replaced":
        ts.append(_plus(newer_start, REPLACE_GRACE_S))
    elif status[1] in HALTS:
        ts.append((rec.get("halt") or {}).get("ts"))       # M7 Step 10c: the moment Claude Code stopped it
    else:
        ts += [_plus(rec.get("last"), no_signal_s), _plus(rec.get("stop"), BG_WAIT_S) if stopped(rec) else None,
               _plus(_heard(w), w.get("limit_s") or BG_WAIT_S) if w.get("start") else None]
    return later(*ts)


def chat_seen_until(chat, state, now_text, ended=None, runs_seen=()):
    """M7 Step 9c round 9b (SF-1): seen_until for a chat (state as the feed gives it): now_text while it works or
    waits; finished: its end; quiet: the latest it can have gone quiet (its last line plus the idle time, the
    newest time its own runs were shown going, its background wait's or its wrapper's limit)."""
    if state in ("working", "waiting"):
        return now_text
    chat = chat or {}
    if state == "finished":
        return later(ended, chat.get("ended"), chat.get("last"))
    w = chat.get("wrap") if isinstance(chat.get("wrap"), dict) else {}
    return later(chat.get("last"), _plus(chat.get("last"), IDLE_S), _plus(((chat.get("main") or {}).get("ts")), NO_SIGNAL_S),
                 _plus(chat.get("bg_reply"), BG_WAIT_S), _plus(_heard(w), w.get("limit_s") or BG_WAIT_S) if w.get("start") else None,
                 *runs_seen)


def bar(rec, status, usual):
    """The bar value of a run (M7 Step 4b; the look waits for the designer): (value, kind,
    phases_done, phases_total). With a phase marker: done / total, at most 99 until the run has
    finished, 100 when finished (kind "phases"). Without one: its steps against usual, the
    median steps of its role's finished runs on this project, at most 99, 100 when finished
    (kind "steps"). No marker and no usual total: (None, None, None, None), never a made-up
    number."""
    ph = rec.get("phases")
    finished = status == "finished"
    if isinstance(ph, list) and len(ph) == 2 and ph[1]:
        v = 100 if finished else min(99, int(round(100.0 * ph[0] / ph[1])))
        return v, "phases", ph[0], ph[1]
    if usual:
        v = 100 if finished else min(99, int(round(100.0 * (rec.get("steps") or 0) / usual)))
        return v, "steps", None, None
    return None, None, None, None


def time_left(rec, status, running_s, usual_steps=None, usual_s=None):
    """M7 Step 4b.1 (item H): (left_s, kind, over) for one run, an estimate from its own pace,
    never a made-up number. A run going now:
    - with a phase marker (done of total): the time per phase so far times the phases left
      (kind "phases"); all phases marked: 0;
    - else with the role's usual step count on this project: the time per step so far times the
      steps left to the usual total (kind "steps"); at or past the usual total: over (more work
      than usual), no time given;
    - else with the role's usual time on this project: the usual time minus the time it has run
      (kind "usual_time"); past it: over;
    - else (None, None, False): no history yet.
    A finished run: (0, "done", False). Any other (a stopped run): (None, None, False).
    M7 Step 4b.1 round 3 (item 2): a run going now whose time has reached its role's usual time is
    over (more work than usual) whatever its pace says, never a time left from its pace (the
    skeptic's critic: 65 min of a usual 43, 2 of 105 steps, read "about 55 h 50 min left"); the kind
    stays the one its estimate would have used.
    M7 Step 4b.1 round 4 (item a, 2026-11-02): the time left is capped. With a usual time
    (0 included), a run's time left is never more than that usual time minus the time it has run:
    when its pace says more, it is over (more work than usual), never a number (the skeptic's
    builder: 2 of 105 steps at 42 min 59 s of a usual 43 min read "about 36 h 53 min left"). Every
    time left on screen comes from here (the box, its history rows, the step line's going part)."""
    if status == "finished":
        return 0, "done", False
    if status not in ("working", "waiting") or not _num(running_s):
        return None, None, False
    cap = usual_s if _num(usual_s) else None
    if cap is not None and running_s >= cap:
        return None, _left_kind(rec, usual_steps), True
    left, kind, over = _pace_left(rec, running_s, usual_steps)
    if left is None and not over and cap is not None:
        left, kind = int(round(cap - running_s)), "usual_time"
    if left is not None and cap is not None and left > cap - running_s:
        return None, kind, True
    return left, kind, over


def _num(v):
    """A real number of seconds (never a bool, never None)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _pace_left(rec, running_s, usual_steps):
    """(left_s, kind, over) from the run's own pace alone: its phase marker, else its steps against
    the usual step count; (None, None, False) when it has neither."""
    ph = rec.get("phases") if isinstance(rec, dict) else None
    if isinstance(ph, list) and len(ph) == 2 and ph[1] and ph[0]:
        if ph[0] >= ph[1]:
            return 0, "phases", False
        return int(round(running_s * (ph[1] - ph[0]) / float(ph[0]))), "phases", False
    steps = (rec or {}).get("steps") or 0
    if usual_steps and steps:
        if steps >= usual_steps:
            return None, "steps", True
        return int(round(running_s * (usual_steps - steps) / float(steps))), "steps", False
    return None, None, False


def _left_kind(rec, usual_steps):
    """The kind of estimate time_left would use for rec: "phases", "steps" or "usual_time"."""
    ph = rec.get("phases") if isinstance(rec, dict) else None
    if isinstance(ph, list) and len(ph) == 2 and ph[1] and ph[0]:
        return "phases"
    if usual_steps and (rec or {}).get("steps"):
        return "steps"
    return "usual_time"


def stretches(rec, status, now_text):
    """M7 Step 4b.1 round 2 (item 4, the owner's yes 2026-11-01): a woken run (it reported back, then
    was woken again) counts only the stretches it was working: from its start, or a wake (a later
    start line), to its next report-back; the one going now counts up to now. A stop while its own
    background command could still run is no report-back (it still works). Returns None for a run of
    one stretch (its time stays start to stop), else {"worked_s", "stretches", "from", "to"}: the
    worked seconds, the number of stretches, its first start and its last report-back (None while
    it goes)."""
    stops = [s for s in (rec or {}).get("stops") or [] if isinstance(s, (list, tuple)) and len(s) == 2 and s[0]]
    starts = sorted(set(x for x in (rec or {}).get("starts") or [] if x))
    if not starts and rec and rec.get("first"):
        starts = [rec["first"]]
    if len(starts) < 2 or not stops:
        return None
    events = sorted([(t, 0, "start") for t in starts] + [(t, 1, k) for t, k in stops])
    total, n, on, since, last_end = 0.0, 0, False, None, None
    for t, _, k in events:
        if k == "start":
            if not on:
                on, since, n = True, t, n + 1
        elif k in ("back", "stop") and on:
            total += seconds_between(since, t) or 0.0
            on, last_end = False, t
    if on:
        going = status in ("working", "waiting")
        end = now_text if going else ((rec.get("stop") if status == "finished" else rec.get("last")) or since)
        if not going and end < since:
            end = since
        total += seconds_between(since, end) or 0.0
        if not going:
            last_end = end
    if n < 2:
        return None
    return {"worked_s": int(round(total)), "stretches": n, "from": starts[0],
            "to": None if status in ("working", "waiting") else last_end, "this_since": since if on else None}


def work_spans(rec, status, now_text):
    """M7 Step 4b.2 round 2 (item H, the owner's yes): the spans [start, end, going] a run worked, the
    same walk as stretches above: from its start, or a wake, to its next report-back; the span going
    now (the run works or waits) ends now. A run of one stretch is one span, from its start to its
    stop (to its last line when it did not finish), or to now while it goes. [] with no start."""
    going = status in ("working", "waiting")
    rec = rec or {}
    stops = [s for s in rec.get("stops") or [] if isinstance(s, (list, tuple)) and len(s) == 2 and s[0]]
    starts = sorted(set(x for x in rec.get("starts") or [] if x))
    if not starts and rec.get("first"):
        starts = [rec["first"]]
    if not starts:
        return []
    done_end = (rec.get("stop") if status == "finished" else rec.get("last")) or rec.get("last")
    if len(starts) < 2 or not stops:
        end = now_text if going else done_end
        if not end:
            return []
        return [[starts[0], max(starts[0], end), going]]
    events = sorted([(t, 0, "start") for t in starts] + [(t, 1, k) for t, k in stops])
    out, on, since = [], False, None
    for t, _, k in events:
        if k == "start":
            if not on:
                on, since = True, t
        elif k in ("back", "stop") and on:
            out.append([since, max(since, t), False])
            on = False
    if on:
        end = now_text if going else (done_end or since)
        out.append([since, max(since, end), going])
    return out


def chat_stretches(chat, state, now_text, spans=None):
    """M7 Step 4b.2 (item H): a main session timed by stretches, like a woken run (stretches above):
    its turns (server/runhistory.py "turns": from its prompt, or its first own line after a reply, to
    its reply). The newest turn, while it is open and the chat goes (working or waiting), counts up to
    now; every other turn counts to its last line. Round 2 (the owner's yes): the chat's time also counts
    while any of its own runs work (spans: their work_spans), so the time agrees with its working box;
    a turn and a run's span that overlap or touch are one stretch, and the stretch that reaches now
    while the chat goes is "this_since". None for a chat of fewer than 2 stretches (its time stays its
    first line to now, 4b.1 section 14.4), else {"worked_s", "stretches", "from", "to", "this_since"}
    as stretches gives them."""
    chat = chat or {}
    turns = [t for t in chat.get("turns") or [] if isinstance(t, (list, tuple)) and len(t) == 3 and t[0] and t[1]]
    cut = chat.get("turns_cut") if isinstance(chat.get("turns_cut"), dict) else None
    if not turns:
        return None
    going = state in ("working", "waiting")
    parts = []
    for i, (a, b, is_open) in enumerate(turns):
        if i == len(turns) - 1 and is_open and going:
            parts.append([a, max(a, now_text), True])
        else:
            parts.append([a, max(a, b), False])
    for sp in spans or []:
        if isinstance(sp, (list, tuple)) and len(sp) == 3 and sp[0] and sp[1]:
            # a run's span counts only while the chat goes, or up to its own end when it does not
            parts.append([sp[0], max(sp[0], sp[1]), bool(sp[2]) and going])
    if cut and cut.get("to"):
        # the folded turns are in cut already: a span counts only after them, never twice
        parts = [[max(p[0], cut["to"]), p[1], p[2]] for p in parts if p[1] > cut["to"]]
    parts.sort(key=lambda p: (p[0], p[1]))
    merged = []
    for p in parts:
        if merged and p[0] <= merged[-1][1]:
            m = merged[-1]
            if p[1] > m[1]:
                m[1] = p[1]
            m[2] = m[2] or p[2]
        else:
            merged.append(list(p))
    n = len(merged) + int((cut or {}).get("n") or 0)
    if n < 2 or not merged:
        return None
    total = float((cut or {}).get("s") or 0) + sum(seconds_between(a, b) or 0.0 for a, b, _ in merged)
    since = next((m[0] for m in reversed(merged) if m[2]), None) if going else None
    return {"worked_s": int(round(total)), "stretches": n, "from": chat.get("first") if cut else merged[0][0],
            "to": None if going else merged[-1][1], "this_since": since,
            # M7 Step 4b.2.1 (PAUSED): the stretches themselves, so a pause inside one is taken off
            "spans": [list(m) for m in merged]}


def paused_overlap(spans, pauses, now_text):
    """M7 Step 4b.2.1 (PAUSED, 2026-11-04: paused time is not counted as worked time): the
    seconds of spans ([start, end, going], as work_spans gives them) that fall inside the pauses
    ([from, to], to None for the pause going now, which ends at now_text). 0 with none."""
    total = 0.0
    for sp in spans or []:
        if not (isinstance(sp, (list, tuple)) and len(sp) >= 2 and sp[0] and sp[1]):
            continue
        a, b = sp[0], max(sp[0], sp[1])
        for p in pauses or []:
            if not (isinstance(p, (list, tuple)) and len(p) >= 2 and p[0]):
                continue
            pa, pb = p[0], p[1] or now_text
            if not pb or pb < pa:
                continue
            lo, hi = max(a, pa), min(b, pb)
            if hi > lo:
                total += seconds_between(lo, hi) or 0.0
    return int(round(total))


def median(xs):
    xs = sorted(x for x in xs if isinstance(x, (int, float)))
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2.0


def doing(tool):
    """A tool step as a fact for "doing now": {"tool", "detail", "ts", "text": "Edit,
    page/app.js"}; None when there is none. Never chat text."""
    if not isinstance(tool, dict) or not tool.get("tool"):
        return None
    detail = tool.get("detail")
    text = tool["tool"] + (", " + detail if detail else "")
    return {"tool": tool["tool"], "detail": detail, "ts": tool.get("ts"), "outside": bool(tool.get("outside")),
            "text": text}


def chat_doing(chat, state):
    """M7 Step 4b round 4 (item 2): what a working chat shows as its step. While the chat works it
    keeps its own last tool step; when its last main line is not a tool step (a prompt, a reply, a
    permission prompt), that step is marked "last_step": True, so the page reads "last step Bash, at
    15:39", never "no tool step yet" beside its step count. None when it is not working or has no
    tool step at all."""
    if state != "working":
        return None
    d = doing((chat or {}).get("tool"))
    if d and ((chat or {}).get("main") or {}).get("kind") != "tool":
        d["last_step"] = True
    return d


def wait_kind(rec):
    """ "question" when the prompt followed an AskUserQuestion step (a question to the user, the
    designer's section 13 item 7), else "permission". M7 Step 4b.2.1 round 2 (build note 12b, the owner
    2026-11-07): a question has its own wait word; "reply" is only a chat that ended its turn."""
    return "question" if rec.get("perm_kind") == "question" else "permission"


def chat_perm_pending(chat, runs=None):
    """True when a permission prompt of the chat itself waits (after its own last line of work).
    M7 Step 4b round 2 (C3, S8): a run's prompt makes that run wait, never its chat. A prompt the
    board could not give to one run (two or more runs had a tool step just before it,
    server/runhistory.py) is the chat's until every one of those runs has taken a step after it,
    stopped, or any run of the chat started after it ("perm_clear"). Round 3 (item 5): runs, when
    given, is {agent: (status, reason, wait)}: a candidate that finished, stopped or went no-signal
    is dropped too, so the prompt clears when none is left."""
    chat = chat or {}
    perm = chat.get("perm")
    if not perm:
        return False
    if chat.get("perm_clear") and chat["perm_clear"] >= perm:
        return False
    cands = chat.get("perm_runs")
    if cands and isinstance(runs, dict):
        left = [a for a in cands if (runs.get(a) or ("working",))[0] in ("working", "waiting")]
        if not left:
            return False
    main = chat.get("main") or {}
    return main.get("kind") == "permission_wait" or perm >= (main.get("ts") or "")


def chat_wait_at(chat, run_by=None):
    """M7 Step 4b.1 (item B): when a waiting chat's open wait began: the time of its own open
    permission prompt (or question), else the time of its own last main line (the reply that
    ended its turn). None for no chat."""
    chat = chat or {}
    if chat_perm_pending(chat, run_by):
        return chat.get("perm")
    return (chat.get("main") or {}).get("ts") or chat.get("reply") or chat.get("last")


def chat_state(chat, run_states, now, session_state=None, stale_s=NO_SIGNAL_S, idle_s=IDLE_S, run_by=None):
    """(state, wait) of a chat. chat: its history record (or None); run_states: the
    (status, reason, wait) of its runs; session_state: agents_live's state of the session when it
    is in the live window ("ended" there wins); run_by: {agent: (status, reason, wait)} of its
    runs, for the prompt candidates (round 3, item 5)."""
    chat = chat or {}
    main = chat.get("main") or {}
    if session_state == "ended" or chat.get("ended") or main.get("kind") == "session_end":
        return "finished", None
    if chat_perm_pending(chat, run_by):
        # what the open prompt is: a permission, or a question to the user (AskUserQuestion)
        return "waiting", wait_kind(chat)
    if main.get("kind") in ("prompt", "tool") and age(now, main.get("ts")) <= stale_s:
        return "working", None
    # M7 Step 8.7 (case b of the diagnosis): the chat's own work started through the run wrapper runs:
    # its box waits on it, what and since when, even while its agents work and after later turns
    if work_open(chat, now):
        return "working", "bg"
    # a run that works, or waits on its own prompt, keeps its chat's turn going (mockup 4b-F:
    # the critic waits on a permission, the supervisor box stays working)
    if any(s[0] in ("working", "waiting") for s in run_states):
        return "working", None
    quiet = age(now, chat.get("last"))
    # round 3 (item 1): the chat ended its turn while its own background command may still run
    if main.get("kind") == "reply" and main.get("ts") == chat.get("bg_reply") and bg_wait(chat, now, "bg_reply"):
        return "working", "bg"
    if quiet >= idle_s:
        return "waiting", "idle"
    if main.get("kind") in ("prompt", "tool"):
        return "waiting", "idle"
    return "waiting", "reply"


def statuses(recs, now, chat_ended_of, key_of):
    """{agent: (status, reason, wait)} for run records. key_of(rec) groups the runs that can
    replace each other (a team role, else the run's own name); chat_ended_of(session) gives the
    time a chat ended, or None."""
    groups = {}
    for r in recs:
        groups.setdefault(key_of(r), []).append(r)
    out = {}
    for rs in groups.values():
        rs.sort(key=lambda r: (started(r) or "", str(r.get("agent"))))
        for i, r in enumerate(rs):
            last = r.get("last") or ""
            newer = next((started(y) for y in rs[i + 1:] if (started(y) or "") >= last), None)
            out[r.get("agent")] = run_status(r, now, newer, chat_ended_of(r.get("session")))
    return out


def sessions_facts(hist, sessions, now):
    """For Who is awake (every project, team file or not): {session: {"chat_state", "wait",
    "stall", "doing"}} for the live sessions, from the run history joined with the live window.
    Runs that can replace each other are the runs of one name (or one agent type).
    M7 Step 4b round 2 (C5): also "agents", the session's runs of the live window each with its
    4b "status", "reason", "wait", "doing" (its last tool step while it goes), "started" and
    "stopped_at", and the engine from the history when the window has none; and the chat's own
    engine ("model", "model_name", "model_kind") from the history when the window has none."""
    hist = hist if isinstance(hist, dict) else {}
    runs = hist.get("runs") or {}
    chats = hist.get("chats") or {}
    sids = set(sessions)
    mine = [r for r in runs.values() if isinstance(r, dict) and r.get("session") in sids]

    def ended(sid):
        s = sessions.get(sid) or {}
        if s.get("state") == "ended":
            return s.get("last_event")
        return (chats.get(sid) or {}).get("ended")

    st = statuses(mine, now, ended, lambda r: (r.get("session"), r.get("description") or r.get("agent_type") or r.get("agent")))
    by = {}
    for r in mine:
        by.setdefault(r.get("session"), []).append(r)
    out = {}
    for sid, s in sessions.items():
        ch = chats.get(sid)
        rs = by.get(sid, [])
        raw, raw_wait = chat_state(ch, [st[r.get("agent")] for r in rs], now, s.get("state"),
                                   run_by={r.get("agent"): st[r.get("agent")] for r in rs})
        state, wait = feed_state(raw, raw_wait)
        out[sid] = {"chat_state": state, "wait": wait,
                    # The owner's correction: a quiet chat reads "not doing anything since <time>"
                    "quiet_since": ((ch or {}).get("last") or s.get("last_event")) if state == "quiet" else None,
                    "stall": stall(ch, [(r, st[r.get("agent")]) for r in rs], raw, raw_wait, now),
                    "doing": chat_doing(ch, state),
                    "idle_counted": idle_counted(state, wait, [st[r.get("agent")] for r in rs]),
                    "bg_since": bg_wait(ch, now, "bg_reply") if wait == "bg" else None,
                    "bg_tests": bool((ch or {}).get("bg_tests")) if wait == "bg" else False,
                    # M7 Step 8.7: its own work through the run wrapper (what, since, count, result)
                    "bg_work": work_fact(ch, now)}
        if not s.get("model"):
            m = _last_model(ch)
            if m:
                out[sid].update(_engine(m))
        agents = []
        for a in s.get("agents") or []:
            rec = runs.get(a.get("agent"))
            got = st.get(a.get("agent")) if isinstance(rec, dict) else None
            if not got:
                agents.append(a)
                continue
            a = dict(a, status=got[0], reason=got[1], wait=got[2],
                     bg_since=bg_wait(rec, now) if got[2] == "bg" else None, bg_tests=bool(rec.get("bg_tests")),
                     bg_work=work_fact(rec, now),
                     doing=doing(rec.get("tool")) if got[0] in ("working", "waiting") else None,
                     started=started(rec), last=rec.get("last"),
                     stopped_at=rec.get("stop") if got[0] == "finished" else rec.get("last") if got[0] == "stopped" else None)
            if not a.get("model"):
                m = _last_model(rec)
                if m:
                    a.update(_engine(m))
            agents.append(a)
        out[sid]["agents"] = agents
        # M7 Step 4b.1 (item A4, 4b open item 4): when the chat really started (its first line in
        # the history, else its first line in the live window), for "chat started HH:MM" on Who
        # is awake, where two "Main session" rows looked the same
        out[sid]["started"] = earlier((ch or {}).get("first"), s.get("since"))
    # 4b.1 (item A4): two chats of one project started in the same minute are told apart to the
    # second ("same_minute"), as on the map's chats
    minutes = {}
    for sid, f in out.items():
        key = (str((sessions.get(sid) or {}).get("project") or "").lower(), str(f.get("started") or "")[:16])
        minutes.setdefault(key, []).append(sid)
    for sid, f in out.items():
        key = (str((sessions.get(sid) or {}).get("project") or "").lower(), str(f.get("started") or "")[:16])
        f["same_minute"] = bool(f.get("started")) and len(minutes[key]) > 1
    return out


def _last_model(rec):
    ms = [m for m, _ in (rec or {}).get("models") or [] if m]
    return ms[-1] if ms else None


def _engine(model):
    return {"model": model, "model_name": model_names.screen_name(model), "model_kind": model_names.screen_kind(model)}


def feed_state(state, wait):
    """The chat's state as the feed gives it. The owner's correction (2026-10-31, during the pause):
    a quiet chat is NOT "waiting on you"; it reads "not doing anything since <time>". Only a real
    question (the chat ended its turn waiting on their reply) or a permission prompt is waiting on
    them. chat_state's ("waiting", "idle") becomes ("quiet", None); every other state stays."""
    if state == "waiting" and wait == "idle":
        return "quiet", None
    return state, wait


def idle_counted(state, wait, run_states):
    """Whether a quiet chat counts as one of the "waiting on you". The owner's correction (2026-10-31,
    during the pause): never; a quiet chat is not doing anything, it is not waiting on them (this
    replaces the quiet-chat count of rounds 2 and 3). The arguments stay for the callers."""
    return False


def stall(chat, runs, state, wait, now, stall_s=STALL_S):
    """ "waiting, but nothing is running" (2026-10-28): the chat waits (its turn ended, or
    idle), it has launched agents, none of them works or waits, and none started, stopped or used
    a tool for stall_s. Returns None, or {"last_agent": time of its runs' last sign of life,
    "last_stop": time its last run stopped (its stop line, else its last line),
    "unanswered": True when the chat took no turn after that stop (its last reply is older)}.
    runs: [(record, (status, reason, wait))] of the chat."""
    if state != "waiting" or wait not in ("reply", "idle") or not runs:
        return None
    if any(st[0] in ("working", "waiting") for _, st in runs):
        return None
    last_agent = later(*(r.get("last") for r, _ in runs))
    if age(now, last_agent) < stall_s:
        return None
    last_stop = later(*((r.get("stop") or r.get("last")) for r, _ in runs))
    reply = (chat or {}).get("reply")
    return {"last_agent": last_agent, "last_stop": last_stop,
            "unanswered": bool(last_stop and (not reply or reply < last_stop))}
