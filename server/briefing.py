"""The written "More detail" panel and the lane chip's next action, built from board FACTS only.

- detail(card, lane_entry, has_block_week, today): Start, Finish, Add and Why groups.
- chip_action(card): the next action for a lane chip, at most 5 words, scrubbed.

No model is called. Step 13e: every word through server/words.py (say), in the language the board is
built in; a "Tell Claude:" line starts with the list's tell.label, so the page bolds it in both."""

import datetime as dt
import re

from . import advisor
from . import planner
from .words import say


def _tell(key, **vars):
    return say(key, tell=say("tell.label"), **vars)


def _strip_dot(s):
    return (s or "").strip().rstrip(".").strip()


def _first_undone(c):
    ms = [m for m in c.get("milestones") or [] if isinstance(m, dict) and not m.get("done")]
    ms.sort(key=lambda m: (not m.get("overdue"), m.get("due") is None, m.get("due") or ""))
    return ms[0].get("title") if ms else None


def start_text(c):
    return _strip_dot(c.get("next_step")) or _strip_dot(_first_undone(c)) or None


def detail(c, entry, has_block_week, today):
    """The written "More detail" groups for one card. Facts only."""
    name = c.get("name") or c.get("id")
    start = start_text(c)
    finish = []
    ms = [m for m in c.get("milestones") or [] if isinstance(m, dict) and not m.get("done")]
    for m in ms:
        if m.get("overdue") and len(finish) < 3:
            finish.append(say("brief.overdue", title=_strip_dot(m.get("title"))))
    for m in sorted(ms, key=lambda m: m.get("due") or ""):
        if m.get("overdue") or not m.get("due") or len(finish) >= 3:
            continue
        try:
            days = (dt.date.fromisoformat(m["due"]) - today).days if today else None
        except ValueError:
            days = None
        if days is not None and 0 <= days <= 14:
            finish.append(say("brief.due", title=_strip_dot(m.get("title")), due=m["due"]))
    if c.get("phase") and len(finish) < 3:
        finish.append(say("brief.finishPhase", phase=_strip_dot(c["phase"])))
    add = []
    if not c.get("done"):
        if not c.get("deadline"):
            add.append(_tell("brief.addDeadline", name=name))
        if not c.get("has_plan"):
            add.append(_tell("brief.planIt", name=name))
        if not has_block_week:
            add.append(_tell("brief.putTuesday", name=name))
    why = []
    if entry:
        why.append(say("brief.lane", lane=advisor.lane_title(entry.get("lane"))))
        why.extend(entry.get("why") or [])
    elif c.get("done"):
        why.append(say("brief.doneNoLane"))
    return {"start": start or _tell("brief.nothingSet", name=name),
            "start_set": bool(start), "finish": finish[:3], "add": add[:3], "why": why[:6]}


ACTION_WORDS = 5
_STOP_TAIL = {"and", "or", "to", "the", "a", "an", "of", "with", "then", "for", "on", "in", "at", "so"}


def chip_action(c):
    """The next action for a lane chip, at most 5 words: the next step (or the first undone
    milestone), cut at the first clause when that fits, else at 5 words without a dangling
    little word. Scrubbed; no next action gives one neutral word, never the lane reason."""
    raw = start_text(c)
    if not raw:
        return say("brief.noAction")
    safe = planner.scrub(raw)
    if not safe:
        return say("brief.hiddenAction")
    first = re.split(r"[,;:.!?]|\s+then\s+|\s+and then\s+", safe, maxsplit=1)[0].strip()
    words = first.split()
    cut = len(words) > ACTION_WORDS
    words = words[:ACTION_WORDS]
    while cut and len(words) > 1 and words[-1].lower() in _STOP_TAIL:
        words.pop()
    if not words:
        return say("brief.noAction")
    return " ".join(words) + ("\u2026" if cut else "")
