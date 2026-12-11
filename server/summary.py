"""The summary at your hour (M7 Step 8.4, docs/M7-PLAN.md "Step 8.4").

At the hour chosen in setup ("summary_hour" in data/local-settings.json, 06:00 by default) the
board writes "While you were away:" and one line per step finished since the last summary, per
project. When the PC was off or asleep at that hour, the summary is written as soon as the board
starts again: it is due once after the latest chosen hour (config.slot_start), never skipped.

Facts only, no model call: each project's lines come from that project's own milestones (its card's
milestones from projects.yaml and, when readable, its team file's milestones), never another
project's, never chat text. It works with the planner off.

data/summary.json (written atomically, tmp then os.replace):
- written_at: when it was written (UTC, ISO);
- first: True for the very first summary, which only records what is done and lists nothing;
- lines: [{"id", "name", "steps": [step titles]}], the projects with a step finished since the last
  summary;
- seen: {project id: {"card": [done titles], "team": [done titles]}} at this summary, so the next
  one lists only newer steps.

Which steps count as finished, per project and per source (card or team file): a title done now and
not done at the last summary, at most as many as the done count rose (a renamed done step raises
nothing, so it lists nothing; when more titles are new than the rise, the later ones in the list are
taken). A project seen for the first time only records. A team file that cannot be read now keeps
its earlier record, so its steps never come back as new when it is readable again. A project gone
from the board keeps its record too."""

import datetime as dt
import json
import os
import time
from pathlib import Path

from . import config, words

NAME = "summary.json"


def _iso(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(ts):
    """Seconds since 1970 for a saved time, or None when it is not one (or before 1970)."""
    try:
        t = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return t if t >= 0 else None


def _titles(v):
    """A saved list of step titles, or None when it is not a list of strings."""
    return list(v) if isinstance(v, list) and all(isinstance(t, str) for t in v) else None


def _record(v):
    """One project's saved record {"card": [...], "team": [...] or None}, or None when it cannot be read
    (then the project counts as new: it only records, it lists nothing)."""
    if not isinstance(v, dict):
        return None
    card, team = _titles(v.get("card")), v.get("team")
    if card is None or (team is not None and _titles(team) is None):
        return None
    return {"card": card, "team": _titles(team) if team is not None else None}


def mtime(data_dir):
    try:
        return (Path(data_dir) / NAME).stat().st_mtime_ns
    except OSError:
        return None


def done_titles(card):
    """One project's done step titles, from its own card and its own readable team file only:
    {"card": [...], "team": [...] or None when the team file is not readable}."""
    def titles(ms):
        return [str(m.get("title")).strip() for m in ms or []
                if isinstance(m, dict) and m.get("done") and str(m.get("title") or "").strip()]
    team = card.get("team")
    readable = isinstance(team, dict) and team.get("ok")
    return {"card": titles(card.get("milestones")), "team": titles(team.get("milestones")) if readable else None}


def newly_done(before, now):
    """The titles in now and not in before, at most as many as the count rose; when more are new than
    that, the later ones in the list, in list order."""
    rise = len(now) - len(before)
    if rise <= 0:
        return []
    old = set(before)
    fresh = [t for t in now if t not in old]
    return fresh[-rise:] if len(fresh) > rise else fresh


class Summary:
    """Owns data/summary.json: when it is due, writing it, and what the board shows."""

    def __init__(self, data_dir, board_fn, now_fn=time.time):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / NAME
        self.board_fn = board_fn
        self.now_fn = now_fn
        self.last_error = None

    def load(self):
        try:
            with open(self.path, "r", encoding="ascii") as f:
                d = json.load(f)
        except (OSError, ValueError, RecursionError):
            return None
        return d if isinstance(d, dict) else None

    def due(self):
        """True when no summary was written since the latest chosen hour (or none ever)."""
        rec = self.load() or {}
        written = _epoch(rec.get("written_at"))
        slot = config.slot_start(self.now_fn(), config.summary_hour(self.data_dir))
        return written is None or written < slot.timestamp()

    def write(self, board=None):
        """Write the summary now. Returns what was saved, or None when the board is still reading
        its files (the next check writes it)."""
        board = board if board is not None else self.board_fn()
        if not isinstance(board, dict) or board.get("updating"):
            return None
        rec = self.load()
        first = rec is None
        seen_before = (rec or {}).get("seen") if isinstance((rec or {}).get("seen"), dict) else {}
        # A record it cannot read is dropped, so a damaged file never stops the summary (that project
        # only records this time).
        seen = {pid: r for pid, r in ((pid, _record(v)) for pid, v in seen_before.items()) if r is not None}
        lines = []
        for card in board.get("projects") or []:
            if not isinstance(card, dict) or not card.get("id"):
                continue
            pid = card["id"]
            now = done_titles(card)
            old = seen.get(pid)
            steps = []
            if old is not None and not first:
                steps += newly_done(old.get("card") or [], now["card"])
                if now["team"] is not None and old.get("team") is not None:
                    steps += newly_done(old.get("team") or [], now["team"])
            if now["team"] is None and old is not None:
                now["team"] = old.get("team")             # unreadable now: the earlier record stays
            seen[pid] = now
            steps = list(dict.fromkeys(steps))           # a title in both the card and the team file once
            if steps:
                lines.append({"id": pid, "name": str(card.get("name") or pid), "steps": steps})
        out = {"written_at": _iso(self.now_fn()), "first": first, "lines": lines, "seen": seen}
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="ascii") as f:
            json.dump(out, f, ensure_ascii=True, indent=1)
        os.replace(tmp, self.path)
        self.last_error = None
        return out

    def status(self):
        """What the board shows: the last summary's lines and when it was written (local date too),
        whether it is from the latest chosen hour (current), the hour, and whether it was the first one.
        Never the seen record. A file it cannot read (a number where a list belongs, a time before 1970,
        any other odd shape) gives the empty status, so the board is always built."""
        hour = config.summary_hour(self.data_dir)
        last_error = words.now(self.last_error)       # Step 13e: a kept word, in the language of the moment
        empty = {"written_at": None, "written_date": None, "first": False, "current": False, "lines": [],
                 "hour": hour, "last_error": last_error}
        rec = self.load() or {}
        try:
            written = rec.get("written_at")
            wt = _epoch(written)
            raw = rec.get("lines", [])
            if wt is None or not isinstance(raw, list):
                return empty
            lines = []
            for ln in raw:
                steps = _titles(ln.get("steps")) if isinstance(ln, dict) else None
                if steps is None or not isinstance(ln.get("id"), str) or not isinstance(ln.get("name"), str):
                    return empty
                lines.append({"id": ln["id"], "name": ln["name"], "steps": steps})
            return {"written_at": str(written),
                    "written_date": dt.datetime.fromtimestamp(wt).date().isoformat(),
                    "first": rec.get("first") is True,
                    "current": wt >= config.slot_start(self.now_fn(), hour).timestamp(),
                    "lines": lines, "hour": hour, "last_error": last_error}
        except Exception:                                 # the board must never die with the summary
            return empty
