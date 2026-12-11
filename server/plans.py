"""Plan versions: when a project's plan changes (milestones added or removed, a due date or
the deadline moved), the plan gets a new version number and the percentage is recomputed
on the new plan. The previous version's last percentage is kept for the hover and drawer.

Completing a milestone is progress, not a plan change, so it does not bump the version.
Stored in data/progress-history.json. A simple show of progress, not an accuracy score.
"""

import datetime as dt
import hashlib
import json
import os
from pathlib import Path

HISTORY_KEEP = 10
SIG_FORMAT = 2       # 2: milestone set, normalised titles


def signature(card):
    """The plan's shape: the SET of milestones (title with spacing and case normalised,
    plus its due date) and the deadline. Reordering milestones or retyping spaces in a
    title is not a new plan; adding or removing one, or moving a date, is."""
    items = sorted({"%s|%s" % (" ".join(str(m.get("title") or "").split()).lower(), m.get("due") or "")
                    for m in card.get("milestones") or [] if isinstance(m, dict)})
    parts = ["deadline:%s" % (card.get("deadline") or "")] + items
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(path, history):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="ascii") as f:
        json.dump(history, f, ensure_ascii=True, indent=1)
    os.replace(tmp, path)


def apply(cards, history, now=None):
    """Update history from the cards and add plan_version and previous_progress to each
    card. Returns True when history changed (the caller saves it)."""
    now = now or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    changed = False
    for c in cards:
        sig = signature(c)
        h = history.get(c["id"])
        if h is None:
            h = history[c["id"]] = {"plan_version": 1, "sig_format": SIG_FORMAT, "versions": [
                {"version": 1, "since": now, "signature": sig, "progress": c.get("progress"),
                 "milestones": c.get("milestones_total", 0), "deadline": c.get("deadline")}]}
            changed = True
        cur = h["versions"][-1]
        if h.get("sig_format") != SIG_FORMAT:
            # History saved with another signature recipe: re-baseline, do not bump.
            cur["signature"] = sig
            h["sig_format"] = SIG_FORMAT
            changed = True
        if cur.get("signature") != sig:
            h["plan_version"] = cur["version"] + 1
            h["versions"].append({"version": h["plan_version"], "since": now, "signature": sig,
                                  "progress": c.get("progress"),
                                  "milestones": c.get("milestones_total", 0),
                                  "deadline": c.get("deadline")})
            h["versions"] = h["versions"][-HISTORY_KEEP:]
            changed = True
        elif cur.get("progress") != c.get("progress"):
            cur["progress"] = c.get("progress")
            changed = True
        c["plan_version"] = h["plan_version"]
        prev = h["versions"][-2] if len(h["versions"]) > 1 else None
        c["previous_plan"] = ({"version": prev["version"], "progress": prev.get("progress"),
                               "milestones": prev.get("milestones"), "deadline": prev.get("deadline")}
                              if prev else None)
    return changed
