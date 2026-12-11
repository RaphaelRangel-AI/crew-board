"""M7 Step 10c: a run Claude Code stopped on a usage limit or an expired sign-in, seen while it happens.

Why: the hook gets no stop line for such a stop (Certain for the one real case on this PC, a critic run of
2026-11-21: only the backfill wrote its stop line), and the backfill runs when the server starts. So for a run
that has gone quiet with no stop line, the newest lines of its own transcript (the last TAIL_BYTES) are read for
Claude Code's error line (hooks/cos_hook.py turn_halt). Only the fixed word and two times are kept, never text.

Push or poll: no new timer. This runs inside the board's own rebuild of the live view, only for runs quiet at
least QUIET_S and at most MAX_AGE_S, and a transcript is read again only when its size or time changed (cached).
Round 3b: a halt found is kept in memory per run, so after MAX_AGE_S the run keeps its stop reason with no file
read at all (it never turns into "no sign of life" while the board stays up); a read that failed is never kept
as "no halt" (read again at the next rebuild). The record it changes is a copy: the saved run history never
holds it (as server/bgruns.py's join).
"""

import time
from pathlib import Path

from . import activity, livestate, placing

hook = activity.hook

QUIET_S = 20                 # the error line comes a moment after the run's last tool step
MAX_AGE_S = 2 * 86400        # an older quiet run is never read again: only a halt found before is kept
TAIL_BYTES = 16 * 1024
MISS_S = 60                  # Step 10d: a run whose transcript was not found is looked for again after this long


class Peek:
    """Reads a run's transcript tail for a halt. claude_projects: the Claude projects folder; names: a function
    giving {small letters: real name} of its folders (the log keeps the launch folder in small letters)."""

    def __init__(self, claude_projects, names=None, clock=None):
        self.root = claude_projects
        self.names = names or (lambda: {})
        self.clock = clock or time.monotonic
        self.cache = {}              # path: ((size, mtime), halt or None), from a read that worked
        self.found = {}              # run id: the halt its transcript showed (round 3b, S1)
        self.paths = {}              # run id: its transcript, once found
        self.missed = {}             # run id: when its transcript was last looked for and not found (Step 10d)

    def path(self, rec):
        """The run's transcript: <launch>/<session>/subagents/agent-<id>.jsonl, or a workflow agent's one level
        down in subagents/workflows/<workflow run>/ (the record's "workflow", else the newest folders that
        hold it, as hook.read_meta looks), else None. Step 10d (critic r3b note 1): a run not found is not looked
        for again (no folder scan) for MISS_S."""
        launch, session, agent = rec.get("launch"), rec.get("session"), hook.run_id(rec.get("agent"))
        if not (self.root and agent and isinstance(launch, str) and launch and isinstance(session, str)
                and placing.SESSION.fullmatch(session)) or "/" in launch or "\\" in launch or launch in (".", ".."):
            return None
        known = self.paths.get(agent)
        if known is not None and known.is_file():
            return known
        miss = self.missed.get(agent)
        if miss is not None and self.clock() - miss < MISS_S:
            return None
        p = self._look(launch, session, agent, rec)
        if p is None:
            self.missed[agent] = self.clock()
        else:
            self.missed.pop(agent, None)
        return p

    def _look(self, launch, session, agent, rec):
        """The folder search of path()."""
        name, wf = "agent-%s.jsonl" % agent, hook.run_id(rec.get("workflow"))
        for folder in (launch, (self.names() or {}).get(launch.lower())):
            if not folder:
                continue
            sub = Path(self.root) / folder / session / "subagents"
            for p in [sub / name] + ([sub / "workflows" / wf / name] if wf else []):
                if p.is_file():
                    self.paths[agent] = p
                    return p
            try:
                runs = sorted(x.name for x in (sub / "workflows").iterdir())
            except OSError:
                continue
            for run in reversed(runs[-hook.WORKFLOW_RUNS_MAX:]):
                p = sub / "workflows" / run / name
                if hook.run_id(run) and p.is_file():
                    self.paths[agent] = p
                    return p
        return None

    def _read(self, rec):
        """(True, {"kind", "ts", "resets"} or None) when the run's transcript could be read: the halt it ends on,
        if any. (False, None) when it could not (no file, a read error): nothing is learnt or cached."""
        p = self.path(rec)
        if p is None:
            return False, None
        try:
            st = p.stat()
        except OSError:
            return False, None
        key = (st.st_size, st.st_mtime)
        hit = self.cache.get(str(p))
        if hit and hit[0] == key:
            return True, hit[1]
        lines = hook.tail_lines(p, TAIL_BYTES)
        if not lines and st.st_size:
            return False, None       # a read error (or no whole line in the tail): read again next time
        h = hook.turn_halt(lines)
        halt = None
        if h:
            last = next((d for d in reversed(lines) if d.get("type") == "assistant"), {})
            ts = hook.norm_ts(last.get("timestamp"))
            if ts:
                halt = {"kind": h["halt"], "ts": ts, "resets": h.get("resets")}
        self.cache[str(p)] = (key, halt)
        return True, halt

    def halt_of(self, rec):
        """{"kind", "ts", "resets"} when the run's transcript (rec["agent"] its id) ends on a usage limit or a
        sign-out, else None. A halt found is kept for the run; a read that fails gives the one kept."""
        aid = rec.get("agent")
        ok, h = self._read(rec)
        if not ok:
            return self.found.get(aid)
        if h:
            self.found[aid] = h
        else:
            self.found.pop(aid, None)
        return h


def join(hist, peek, now):
    """hist with a copy of each quiet run's record that its transcript shows halted given that halt."""
    if not isinstance(hist, dict) or peek is None:
        return hist
    runs = hist.get("runs") or {}
    for gone in [a for a in peek.found if a not in runs]:
        peek.found.pop(gone, None)
    for gone in [a for a in peek.paths if a not in runs]:
        peek.paths.pop(gone, None)
    for gone in [a for a in peek.missed if a not in runs]:
        peek.missed.pop(gone, None)
    out = None
    for aid, rec in runs.items():
        if not isinstance(rec, dict) or livestate.halted(rec) or livestate.stopped(rec):
            peek.found.pop(aid, None)            # its own stop line says it now
            continue
        quiet = livestate.age(now, rec.get("last"))
        if quiet < QUIET_S:
            continue
        # quiet longer than MAX_AGE_S: no file is touched, only a halt found before is kept
        h = peek.halt_of(dict(rec, agent=aid)) if quiet <= MAX_AGE_S else peek.found.get(aid)
        if h:
            out = out if out is not None else dict(runs)
            out[aid] = dict(rec, halt=h)
    return dict(hist, runs=out) if out is not None else hist
