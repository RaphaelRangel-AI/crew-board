"""Advisor: which project to do first and which can wait, with one plain reason each.

Facts only: deadlines, overdue milestones, closeness to done, this week's activity, and
whether a project has a plan (milestones). No model is called; the same facts always give
the same advice, so it can be tested and trusted. It is shown as a suggestion.

Rules:
- Deadlines and overdue milestones weigh more than activity: a near deadline always beats
  a busy week.
- Only open, active projects can be under "Do first": never a resting (quiet 14+ days) or
  a done project.
- The reason shown is the strongest POSITIVE factor; penalties never appear as reasons.

Step 13e: every reason, basis line and day name is said through server/words.py (say), in the
language the board is built in; English is word for word as before.
"""

from . import words
from .words import say

W_DEADLINE_PAST = 200
W_DEADLINE_7 = 160
W_DEADLINE_21 = 100
W_OVERDUE_MILESTONE = 80
W_DEADLINE_60 = 40
W_CLOSE_TO_DONE = 15
W_FLOW_MAX = 20            # replies this week add at most this much
W_NO_PLAN = 5


def _int_or_none(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v == v:
        return int(v)
    return None


def _score(p):
    """(score, reason) for one project card. Higher means do it sooner."""
    score, reasons = 0.0, []
    d = _int_or_none(p.get("days_left"))
    if d is not None:
        if d < 0:
            score += W_DEADLINE_PAST
            reasons.append((W_DEADLINE_PAST, say("adv.deadlinePassed")))
        elif d <= 7:
            score += W_DEADLINE_7
            reasons.append((W_DEADLINE_7, say("adv.deadlineIn", n=d)))
        elif d <= 21:
            score += W_DEADLINE_21
            reasons.append((W_DEADLINE_21, say("adv.deadlineIn", n=d)))
        elif d <= 60:
            score += W_DEADLINE_60
            reasons.append((W_DEADLINE_60, say("adv.deadlineIn", n=d)))
    milestones = p.get("milestones") if isinstance(p.get("milestones"), list) else []
    overdue = sum(1 for m in milestones if isinstance(m, dict) and m.get("overdue"))
    if overdue:
        score += W_OVERDUE_MILESTONE
        reasons.append((W_OVERDUE_MILESTONE, say("adv.milestonesOverdue", n=overdue)))
    week = p.get("week") if isinstance(p.get("week"), dict) else {}
    replies = _int_or_none(week.get("replies")) or 0
    if replies > 0:
        pts = min(float(W_FLOW_MAX), replies / 10.0)
        score += pts
        reasons.append((pts, say("adv.inFlow")))
    prog = _int_or_none(p.get("progress"))
    if prog is not None and 60 <= prog < 100 and not p.get("done"):
        score += W_CLOSE_TO_DONE
        reasons.append((W_CLOSE_TO_DONE, say("adv.aboutDone", pct=prog)))
    if not milestones:
        score += W_NO_PLAN
        reasons.append((W_NO_PLAN, say("adv.needsPlan")))
    reasons.sort(key=lambda r: -r[0])
    return score, (reasons[0][1] if reasons else say("adv.nothingYet"))


def _later_reason(p):
    bits = []
    if p.get("stale"):
        bits.append(say("adv.quietTwoWeeks"))
    if _int_or_none(p.get("days_left")) is None:
        bits.append(say("adv.noDeadline"))
    if not bits:
        bits.append(say("adv.nothingThisWeek"))
    return say("adv.both", a=bits[0], b=bits[1]) if len(bits) > 1 else bits[0]


def advise(cards, first_n=2, later_n=2):
    """{first: [{id, name, reason}], later: [...], basis} from board cards."""
    open_cards = [c for c in cards if isinstance(c, dict) and not c.get("done")]
    if not open_cards:
        return {"first": [], "later": [], "basis": say("adv.noOpen")}
    scored = [(_score(c), c) for c in open_cards]
    active = [(s, c) for s, c in scored if not c.get("stale")]
    active.sort(key=lambda x: (-x[0][0], x[1].get("name") or ""))
    first = [{"id": c["id"], "name": c["name"], "reason": r} for (sc, r), c in active[:first_n]]
    taken = {f["id"] for f in first}
    rest = [(s, c) for s, c in scored if c["id"] not in taken]
    # Resting projects wait first, then the lowest scores.
    rest.sort(key=lambda x: (not x[1].get("stale"), x[0][0], x[1].get("name") or ""))
    later = [{"id": c["id"], "name": c["name"], "reason": _later_reason(c)} for s, c in rest[:later_n]]
    return {"first": first, "later": later, "basis": say("adv.basis")}


# ---------------------------------------------------------------- lanes
#
# Four lanes, by rule, so each placement can be explained in one chip word:
#   today  Do today               deadline in 3 days or past, an overdue milestone, a block today
#   more   If you have more time  deadline in 4 to 14 days, a milestone due within 7 days, a
#                                 block later this week, or about 60% done and busy this week
#   wait   Can wait               open, not resting, nothing above
#   later  Later                  resting (quiet 14+ days)
# With no deadline, no due or overdue milestone and no block anywhere, the lanes fall back to
# recent work and the basis line says so. Same facts in, same lanes out.

import datetime as _dt

LANE_KEYS = ("today", "more", "wait", "later")


def lane_title(lane):
    """The lane's title, the page's own word for it (lane.today ... lane.later)."""
    return say("lane." + lane) if lane in LANE_KEYS else lane


def _day(d):
    """ "Tue" / "ter": the short day name in the language the board is built in."""
    return words.weekday(d, words.spoken())


def _iso(s):
    try:
        return _dt.date.fromisoformat(s) if isinstance(s, str) else None
    except ValueError:
        return None


def lane_facts(card, today, blocks_today, blocks_week):
    """The inputs of the lane rules for one open card. blocks_*: project id -> [blocks]."""
    ms = card.get("milestones") if isinstance(card.get("milestones"), list) else []
    overdue = sum(1 for m in ms if isinstance(m, dict) and m.get("overdue"))
    soon = []
    for m in ms:
        if not isinstance(m, dict) or m.get("done") or m.get("overdue"):
            continue
        d = _iso(m.get("due"))
        if d is not None and 0 <= (d - today).days <= 7:
            soon.append(d)
    week = card.get("week") if isinstance(card.get("week"), dict) else {}
    dq = _int_or_none(card.get("days_quiet"))
    return {
        "days_left": _int_or_none(card.get("days_left")),
        "overdue": overdue,
        "due_soon": len(soon),
        "due_soon_first": min(soon) if soon else None,
        "block_today": (blocks_today.get(card.get("id")) or [None])[0],
        "block_week": (blocks_week.get(card.get("id")) or [None])[0],
        "replies_week": _int_or_none(week.get("replies")) or 0,
        "files_week": _int_or_none(week.get("files_edited")) or 0,
        "days_quiet": 999 if dq is None else dq,
        "stale": bool(card.get("stale")),
        "progress": _int_or_none(card.get("progress")),
        "done": bool(card.get("done")),
    }


def quiet_words(days, short=True):
    if days >= 999:
        return say("adv.quietNothing") if short else say("adv.nothingLogged")
    if days == 0:
        return say("adv.activeToday")
    if days >= 21 and short:
        return say("adv.quietWeeks", n=days // 7)
    return say("adv.quietDays", n=days)


def _deadline_long(d):
    if d < 0:
        return say("adv.deadlineDaysPast", n=-d)
    if d == 0:
        return say("adv.deadlineToday")
    if d == 1:
        return say("adv.deadlineTomorrow")
    return say("adv.deadlineIn", n=d)


def _deadline_chip(d):
    if d < 0:
        return say("adv.daysPast", n=-d)
    return say("adv.dueToday") if d == 0 else say("adv.dueTomorrow") if d == 1 else say("adv.dueIn", n=d)


def _why(f):
    """Every factor that counted, long form, at most 6 (the Why group of More detail)."""
    out = []
    d = f["days_left"]
    if d is not None and d <= 14:
        out.append(_deadline_long(d))
    if f["overdue"]:
        out.append(say("adv.milestonesOverdue", n=f["overdue"]))
    if f["due_soon"]:
        out.append(say("adv.milestonesDueWeek", n=f["due_soon"]))
    b = f["block_today"]
    if b:
        out.append(say("adv.blockToday", start=b["start"], end=b["end"]))
    b = f["block_week"]
    if b:
        out.append(say("adv.blockDay", day=_day(b["date"]), start=b["start"], end=b["end"]))
    p = f["progress"]
    if p is not None and 60 <= p < 100 and f["replies_week"] > 0:
        out.append(say("adv.closeToFinished"))
    if f["replies_week"]:
        # Words, not a count of replies (M7 Step 3f: no counts of how often we talked).
        out.append(say("adv.busyWeek"))
    if f["stale"]:
        out.append(say("adv.quietTwoWeeks"))
    elif f["days_quiet"] >= 1:
        out.append(quiet_words(f["days_quiet"], short=False))
    if d is None:
        out.append(say("adv.noDeadline"))
    return out[:6]


def _rule_lane(f):
    """(lane, chip reason) by the lane rules, first match wins."""
    d = f["days_left"]
    if d is not None and d <= 3:
        return "today", _deadline_chip(d)
    if f["overdue"]:
        return "today", say("adv.nOverdue", n=f["overdue"])
    if f["block_today"]:
        return "today", say("adv.atToday", start=f["block_today"]["start"])
    if d is not None and 4 <= d <= 14:
        return "more", _deadline_chip(d)
    if f["due_soon"]:
        return "more", say("adv.milestoneOn", day=_day(f["due_soon_first"]))
    if f["block_week"]:
        b = f["block_week"]
        return "more", "%s %s" % (_day(b["date"]), b["start"])
    p = f["progress"]
    if p is not None and p >= 60 and f["replies_week"] > 0:
        return "more", say("adv.closeToFinished")
    if not f["stale"] and f["days_quiet"] <= 14:
        return "wait", _activity_reason(f)
    return "later", quiet_words(f["days_quiet"]) if f["days_quiet"] >= 1 else say("adv.noDeadline")


def _activity_reason(f):
    return say("adv.busyWeek") if f["replies_week"] else quiet_words(f["days_quiet"])


def lanes(cards, blocks, today):
    """The four lanes for board.json. blocks: parsed schedule blocks (schedule.parse);
    today: the local date. The server sends every entry in order, with its rank."""
    from . import schedule as sched
    blocks_today, blocks_week = {}, {}
    for b in sched.blocks_for(blocks or [], today):
        blocks_today.setdefault(b["project"], []).append(b)
    for day in sched.week_of(today):
        if day <= today:
            continue
        for b in sched.blocks_for(blocks or [], day):
            blocks_week.setdefault(b["project"], []).append(dict(b, date=day))
    open_cards = [c for c in cards if isinstance(c, dict) and c.get("id") and not c.get("done")]
    facts = {c["id"]: lane_facts(c, today, blocks_today, blocks_week) for c in open_cards}
    has_deadlines = any(f["days_left"] is not None for f in facts.values())
    has_blocks = any(blocks_today.get(i) or blocks_week.get(i) for i in facts)
    pressing = any(f["overdue"] or f["due_soon"] for f in facts.values())
    fallback = not (has_deadlines or has_blocks or pressing)
    out = {k: [] for k in LANE_KEYS}
    names = {c["id"]: c.get("name") or c["id"] for c in open_cards}
    scores = {c["id"]: _score(c)[0] for c in open_cards}

    def entry(cid, lane, reason):
        why = _why(facts[cid])
        if fallback:
            why = why[:5] + [say("adv.whyFallback")]
        return {"id": cid, "name": names[cid], "reason": reason, "why": why, "lane": lane,
                "lane_title": lane_title(lane)}

    def by_work(i):
        return (-facts[i]["replies_week"], facts[i]["days_quiet"], names[i])

    if fallback:
        active = [i for i in facts if not facts[i]["stale"] and facts[i]["days_quiet"] <= 14]
        busy = sorted((i for i in active if facts[i]["replies_week"] > 0), key=by_work)
        placed = {}
        for i in busy[:2]:
            placed[i] = "today"
        for i in busy[2:4]:
            placed[i] = "more"
        for i in active:
            p = facts[i]["progress"]
            if i not in placed and p is not None and p >= 60:
                placed[i] = "more"
        for i in facts:
            placed.setdefault(i, "wait" if i in active else "later")
        for i, lane in placed.items():
            out[lane].append(entry(i, lane, _activity_reason(facts[i])))
        out["today"].sort(key=lambda e: by_work(e["id"]))
        out["more"].sort(key=lambda e: by_work(e["id"]))
    else:
        for i, f in facts.items():
            lane, reason = _rule_lane(f)
            out[lane].append(entry(i, lane, reason))

        def key_today(e):
            f = facts[e["id"]]
            d = f["days_left"]
            b = f["block_today"]
            return (0 if d is not None and d < 0 else 1, d if d is not None and d <= 3 else 9999,
                    -f["overdue"], b["start"] if b else "99:99", e["name"])

        def key_more(e):
            f = facts[e["id"]]
            d = f["days_left"]
            return (d if d is not None and d >= 0 else 9999, -f["due_soon"], -f["replies_week"], e["name"])

        out["today"].sort(key=key_today)
        out["more"].sort(key=key_more)
    # Inside "Can wait" the scores order projects whose activity ties.
    out["wait"].sort(key=lambda e: (-facts[e["id"]]["replies_week"], -scores[e["id"]],
                                    facts[e["id"]]["days_quiet"], e["name"]))
    out["later"].sort(key=lambda e: (facts[e["id"]]["days_quiet"], e["name"]))
    for k in LANE_KEYS:
        for rank, e in enumerate(out[k], 1):
            e["rank"] = rank
    if fallback:
        basis, text = "fallback", say("adv.basisFallback", tell=say("tell.label"))
    else:
        every = all(f["days_left"] is not None or f["overdue"] or f["due_soon"]
                    or blocks_today.get(i) or blocks_week.get(i) for i, f in facts.items())
        basis, text = "facts", say("adv.basisFacts") if every else say("adv.basisPartial")
    out.update(basis=basis, basis_text=text, has_deadlines=has_deadlines, has_blocks=has_blocks)
    return out, facts, blocks_today
