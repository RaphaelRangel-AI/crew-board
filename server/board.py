"""Build the board (what the page shows) from projects.yaml, the facts log and the roster.

Facts only: every number and label here comes from facts (counts, kinds, times,
file names). No prompt, reply or command text exists in the inputs.

Time: activity times are UTC; every day bucket uses LOCAL dates.
"""

import datetime as dt
import time
from collections import defaultdict

from . import activity, advisor, agents_live, briefing, projects
from . import planner as planner_mod
from . import schedule as schedule_mod
from . import starter as starter_mod
from . import teamlive
from .words import say             # Step 13e: the card's words in the language the board is built in

hook = activity.hook
_GIT_CACHE = {}
GIT_TTL_S = 300


def local_tz():
    """None means: the operating system's own zone, applied PER TIMESTAMP by astimezone(),
    so daylight saving changes are honoured. A fixed offset taken once would be wrong for
    lines on the other side of a DST change. Tests inject a tzinfo instead."""
    return None


def local_date(ts, tz):
    t = agents_live.parse_ts(ts)
    return t.astimezone(tz).date() if t else None


def bucket_of(day, today):
    """today, last_2_days (1 or 2 days ago), last_week (3 to 7 days ago), or None."""
    if day is None:
        return None
    delta = (today - day).days
    if delta == 0:
        return "today"
    if delta in (1, 2):
        return "last_2_days"
    if 3 <= delta <= 7:
        return "last_week"
    return None


def _date(v):
    s = projects._date_str(v)
    try:
        return dt.date.fromisoformat(s) if s else None
    except ValueError:
        return None


def _git(repo):
    if not repo or not isinstance(repo, str):
        return None
    hit = _GIT_CACHE.get(repo)
    if hit and time.time() - hit[0] < GIT_TTL_S:
        return hit[1]
    g = projects.git_state(repo)
    # Facts only: branch and counts. Commit subjects are text and are not shown.
    val = {"branch": g["branch"], "commits_7d": g["commits_7d"]} if g else None
    _GIT_CACHE[repo] = (time.time(), val)
    return val


def progress_of(p, done_n, total):
    """(percent or None, source). Every percentage is an ESTIMATE, except done.
    done        status: done in projects.yaml, the bar is full;
    manual/scan an explicit progress: 0..100 (bad values were already turned into auto);
                progress_source: scan marks a number written by a future scanner;
    milestones  progress: auto, or progress_source: milestones, and milestones exist;
    unmeasured  nothing to measure: no percentage at all, never a 0% fill."""
    if str(p.get("status") or "").strip().lower() == "done":
        return 100, "done"
    declared = str(p.get("progress_source") or "").strip().lower()
    prog = p.get("progress")
    explicit = isinstance(prog, (int, float)) and not isinstance(prog, bool) and 0 <= prog <= 100
    if explicit and declared != "milestones":
        return int(round(prog)), ("scan" if declared == "scan" else "manual")
    if total:
        return round(100 * done_n / total), "milestones"
    return None, "unmeasured"


def team_progress(card, team):
    """M7 Step 4b.2 (item E, 2026-11-02): the card's bar from the team file's plan steps.
    card: a board card; team: its team view (server/teams.board_view). With a sound team file whose
    milestones list the plan's steps, the bar counts the done ones ("14 of 22 steps"): the card
    gains progress (the percent of steps done), progress_source "steps", steps_done and steps_total,
    and the count look ("milestones"). A card that is done (status: done in projects.yaml), or with
    no sound team file, or a team file with no milestones, is returned unchanged (projects.yaml
    decides, as before)."""
    if not isinstance(team, dict) or not team.get("ok") or card.get("progress_source") == "done":
        return card
    ms = [m for m in team.get("milestones") or [] if isinstance(m, dict)]
    if not ms:
        return card
    done = sum(1 for m in ms if m.get("done"))
    return dict(card, progress=int(round(100.0 * done / len(ms))), progress_source="steps", estimate=False,
                steps_done=done, steps_total=len(ms), view="resting" if card.get("view") == "resting" else "milestones")


def _counts():
    # "agents": the runs started, by agent id (M7 Step 4b.2, item I.3: a woken run writes another start
    # line with the same id, and is one run, never two)
    return {"prompts": 0, "replies": 0, "files": set(), "commits": 0, "agents": set(), "last": None}


def _add(c, ln):
    k = ln.get("kind")
    if k == "prompt":
        c["prompts"] += 1
    elif k == "reply":
        c["replies"] += 1
        c["commits"] += int(ln.get("commits") or 0) if isinstance(ln.get("commits"), int) else 0
        c["files"].update(ln.get("files") or [])
    elif k == "agent_start":
        c["agents"].add(run_key(ln))
    if not c["last"] or (ln.get("ts") or "") > c["last"]:
        c["last"] = ln.get("ts")


def run_key(ln):
    """M7 Step 4b.2 (item I.3): what tells one run apart in the count of agent runs: its agent id; a
    start line with no id counts on its own (its line id, else its time)."""
    a = ln.get("agent")
    return ("agent", a) if isinstance(a, str) and a else ("line", ln.get("id") or ln.get("ts"))


def _n(v):
    return len(v) if isinstance(v, (set, list, tuple)) else int(v or 0)


def counts_label(c):
    parts = []
    for n, key in ((c["prompts"], "act.prompts"), (c["replies"], "act.replies"),
                   (len(c["files"]), "act.filesEdited"), (c["commits"], "act.commits"),
                   (_n(c["agents"]), "act.agentRuns")):
        if n:
            parts.append(say(key, n=n))
    return ", ".join(parts) or say("act.activity")


def _public(c):
    files = sorted(c["files"])
    return {"prompts": c["prompts"], "replies": c["replies"], "files_edited": len(files),
            "files": files[:12], "commits": c["commits"], "agents": _n(c["agents"]),
            "last": c["last"], "label": counts_label(c)}


ELLIPSIS = "\u2026"
STATUS_WORDS = 8


def cut_words(text, n=STATUS_WORDS):
    words = (text or "").split()
    return " ".join(words) if len(words) <= n else " ".join(words[:n]).rstrip(".,;:") + ELLIPSIS


def status_line(c, f, block):
    """The ONE status line of a card, by a fixed order. Returns
    {kind, line, full_line}; kind says which rule fired."""
    d = c.get("days_left")
    overdue = (f or {}).get("overdue") or 0

    def out(kind, text, full=None, **kw):
        return dict({"kind": kind, "line": cut_words(text), "full_line": full or text}, **kw)
    if overdue:
        return out("overdue", say("adv.milestonesOverdue", n=overdue))
    if isinstance(d, int) and 0 <= d <= 14:
        return out("deadline", say("status.dueToday") if d == 0 else say("status.dueTomorrow") if d == 1
                   else say("status.dueIn", n=d))
    if isinstance(d, int) and d < 0:
        return out("deadline_past", say("status.daysPastDeadline", n=-d))
    if block:
        return out("block", say("status.blockAt", start=block["start"]), block_start=block["start"])
    if c.get("next_step"):
        return out("next_step", c["next_step"])
    undone = [m for m in c.get("milestones") or [] if not m.get("done")]
    if undone:
        return out("milestone", briefing._first_undone(c) or undone[0]["title"])
    if c.get("milestones_total"):
        return out("milestones", say("status.milestonesOf", done=c["milestones_done"], total=c["milestones_total"]))
    # No count of replies or prompts (M7 Step 3f): the quiet text says how recent the work is.
    dq = c.get("days_quiet")
    if isinstance(dq, int):
        return out("quiet", say("status.activeToday") if dq == 0 else say("status.quietDays", n=dq))
    return out("quiet", say("status.noActivity"))


def card_view(c):
    """The card's look: estimate, milestones, done, resting or unmeasured."""
    s = c.get("progress_source")
    if s == "done":
        return "done"
    if c.get("stale"):
        return "resting"
    if s in ("manual", "scan"):
        return "estimate"
    return "milestones" if s == "milestones" else "unmeasured"


def schedule_view(blocks, today, names):
    """What the page needs for the schedule strip and the week list (read only)."""
    def pub(b):
        return {"project": b["project"], "name": names.get(b["project"], b["project"]),
                "start": b["start"], "end": b["end"], "note": b.get("note"), "day": b["day"]}
    week = [{"date": d.isoformat(), "blocks": [pub(b) for b in schedule_mod.blocks_for(blocks, d)]}
            for d in schedule_mod.week_of(today)]
    nxt = None
    for i in range(1, 8):
        d = today + dt.timedelta(days=i)
        found = schedule_mod.blocks_for(blocks, d)
        if found:
            nxt = dict(pub(found[0]), date=d.isoformat())
            break
    return {"today": [pub(b) for b in schedule_mod.blocks_for(blocks, today)], "next": nxt, "week": week}


SKILL_USES_MAX = 50        # per project, newest first: the skills drawer lists who used which skill


AGENT_NAME_KINDS = ("agent_start", "agent_meta", "agent_stop")


def _skill_uses(skill_lines, run_names, agent_types=None):
    """M7 Step 9b: {project: [{"skill", "role", "run", "step", "ts"}, ...]} newest first, one entry per
    skill and run (its newest use). The hook already writes each Skill tool use as a line with the skill
    name, the agent id (none for the chat itself), the session and the time; the run's name comes from
    that agent's start, meta or stop line, whichever carries it ("builder: 9b round 1": role and step;
    on real data only the meta and stop lines do), never guessed. A line of the chat itself is the
    supervisor's (the chat is the supervisor box); a run with no name in that form takes its role from
    the agent's agent_type, else keeps its role and step empty."""
    agent_types = agent_types or {}
    out = defaultdict(list)
    seen = set()
    for pid, ln in sorted(skill_lines, key=lambda x: x[1].get("ts") or "", reverse=True):
        agent = ln.get("agent")
        run = run_names.get(agent) if agent else None
        key = (pid, ln["skill"], agent or ("chat", ln.get("session")))
        if key in seen or len(out[pid]) >= SKILL_USES_MAX:
            continue
        seen.add(key)
        parsed = teamlive.parse_name(run) if run else None
        role = parsed["role"] if parsed else (agent_types.get(agent) if agent else "supervisor")
        out[pid].append({"skill": ln["skill"], "role": role,
                         "run": run if agent else None, "step": parsed["step"] if parsed else None,
                         "ts": ln.get("ts")})
    return dict(out)


def build(doc, lines, roster, now=None, tz=None, health=None, git=True, planner=None,
          stale_s=1800, hook_errors_mtime=None, schedule=None, starter=None):
    """The whole board as a dict. now: aware datetime (default now); tz: local zone.
    schedule: {has_file, blocks, problems, showing_last_good} from schedule.Store.read.
    starter: data/starter.json as server/starter.load gives it (M7 Step 5b), or None."""
    tz = tz if tz is not None else local_tz()
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(tz).date()
    tomorrow = today + dt.timedelta(days=1)
    # M7 Step 5b: a project still planning with the starter has a planning card. Before it is in
    # projects.yaml (no name yet) the card stands on its own, made from the planning record.
    planning = starter_mod.open_records(starter)
    known = {p.get("id") for p in doc.get("projects") or [] if isinstance(p, dict)}
    plist = list(doc.get("projects") or [])
    for cid, part in planning.items():
        if cid not in known:
            plist.append({"id": cid, "name": part["name"] or say("plan.noName"), "tag": ""})
    names = {p.get("id"): p.get("name") or p.get("id") for p in plist if isinstance(p, dict)}
    names["unassigned"] = say("srv.otherSessions")

    # Day buckets: (bucket, local date, project) -> counts.
    buckets = defaultdict(_counts)
    week = defaultdict(_counts)
    last_activity = {}
    seen_skills = defaultdict(list)
    skill_lines = []                       # M7 Step 9b: (project, line) of each skill used, for who used it
    run_names = {}                         # agent id -> its run name ("builder: 9b round 1"), from its lines
    agent_types = {}                       # agent id -> its agent_type, the role when the name has none
    for ln in lines:
        pid = ln.get("project") or "unassigned"
        day = local_date(ln.get("ts"), tz)
        b = bucket_of(day, today)
        if b:
            _add(buckets[(b, day, pid)], ln)
            _add(week[pid], ln)
        if ln.get("ts") and (pid not in last_activity or ln["ts"] > last_activity[pid]):
            last_activity[pid] = ln["ts"]
        if ln.get("skill") and ln["skill"] not in seen_skills[pid]:
            seen_skills[pid].append(ln["skill"])
        if ln.get("skill"):
            skill_lines.append((pid, ln))
        if ln.get("kind") in AGENT_NAME_KINDS and ln.get("agent"):
            if isinstance(ln.get("description"), str) and ln["description"].strip():
                run_names[ln["agent"]] = ln["description"]
            if isinstance(ln.get("agent_type"), str) and ln["agent_type"].strip():
                agent_types[ln["agent"]] = ln["agent_type"]
    skill_uses = _skill_uses(skill_lines, run_names, agent_types)

    timeline = {"today": [], "last_2_days": [], "last_week": []}
    for (b, day, pid), c in buckets.items():
        e = _public(c)
        e.update(project=pid, name=names.get(pid, pid), date=day.isoformat())
        timeline[b].append(e)
    for b in timeline:
        timeline[b].sort(key=lambda e: (e["date"], e["last"] or ""), reverse=True)

    sessions = agents_live.session_states(lines, now, stale_s=stale_s)
    history_index = agents_live.HistoryIndex(lines)      # one pass, shared by all projects
    stale_days = int((doc.get("defaults") or {}).get("stale_after_days") or 14)
    cards, due_today, due_tomorrow, goals = [], [], [], []
    for p in plist:
        if not isinstance(p, dict) or not p.get("id"):
            continue
        pid = p["id"]
        ms = []
        for m in p.get("milestones") or []:
            if not isinstance(m, dict):
                continue
            done, due = _date(m.get("done")), _date(m.get("due"))
            ms.append({"title": hook.cap(str(m.get("title") or ""), 120),
                       "done": done.isoformat() if done else None,
                       "due": due.isoformat() if due else None,
                       "overdue": bool(due and not done and due < today)})
        total, done_n = len(ms), sum(1 for m in ms if m["done"])
        progress, source = progress_of(p, done_n, total)
        deadline = _date(p.get("deadline"))
        done_last_week = [m["title"] for m in ms if m["done"]
                          and 0 <= (today - dt.date.fromisoformat(m["done"])).days <= 7]
        nxt = next((m for m in sorted((m for m in ms if not m["done"]),
                                      key=lambda m: (m["due"] is None, m["due"] or ""))), None)
        goal = nxt["title"] if nxt else None
        for m in ms:
            if not m["done"] and m["due"] == today.isoformat():
                due_today.append({"project": pid, "name": p.get("name"), "title": m["title"]})
            if not m["done"] and m["due"] == tomorrow.isoformat():
                due_tomorrow.append({"project": pid, "name": p.get("name"), "title": m["title"]})
        if deadline == tomorrow:
            due_tomorrow.append({"project": pid, "name": p.get("name"), "title": "Deadline"})
        if goal:
            goals.append({"project": pid, "name": p.get("name"), "title": goal,
                          "due": nxt["due"], "overdue": nxt["overdue"]})
        last = last_activity.get(pid)
        last_day = local_date(last, tz) if last else None
        days_quiet = (today - last_day).days if last_day else None
        phase = p.get("phase")
        cards.append({
            "id": pid, "name": p.get("name") or pid, "tag": p.get("tag") or "",
            "phase": None if not phase or phase == "unknown" else hook.cap(str(phase), 100),
            "deadline": deadline.isoformat() if deadline else None,
            "days_left": (deadline - today).days if deadline else None,
            "next_step": hook.cap(str(p.get("next_step") or ""), 160),
            "progress": progress, "progress_source": source, "done": source == "done",
            # Only a hand or scanner estimate is an "estimate"; milestones are a count.
            "estimate": source in ("manual", "scan"),
            "has_plan": total > 0,
            "suggestion": None,
            "progress_note": hook.cap(str(p.get("progress_note")), 120) if p.get("progress_note") else None,
            "milestones": ms, "milestones_done": done_n, "milestones_total": total,
            "done_last_week": done_last_week, "this_week_goal": goal,
            "last_activity": last,
            "days_quiet": max(0, days_quiet) if days_quiet is not None else None,
            "stale": (last_day is None) or (today - last_day).days > stale_days,
            "week": _public(week[pid]) if pid in week else None,
            "git": _git(p.get("repo")) if git else None,
            "roster": dict(roster.for_project(p, seen_skills.get(pid, [])), skill_uses=skill_uses.get(pid, [])),
            "agents_live": agents_live.planned_agents(p, sessions, lines, now=now, stale_s=stale_s,
                                                      index=history_index),
        })
    # M7 Step 5b: planning cards come first, are never resting or done, and sit in no lane, the
    # planner's scope or the advice until "go" (docs/M7-STEP5B-DESIGN.md section 2).
    # M7 Step 9b round 2 (B2): a project on the board planned again ("replan") stays a normal card in its
    # lane, with its bar and in the planner's scope; it only carries its replanning part for the pill.
    planning_cards = []
    for c in cards:
        part = planning.get(c["id"])
        if part is not None and part.get("replanning"):
            c["planning"] = part
        elif part is not None:
            c.update(planning=part, stale=False, done=False, name=part["name"] or say("plan.noName"))
            planning_cards.append(c)
    cards = [c for c in cards if c not in planning_cards]
    awake = [c for c in cards if not c["stale"] and not c["done"]]
    resting = [c for c in cards if c["stale"] and not c["done"]]
    finished = [c for c in cards if c["done"]]
    for group in (awake, resting, finished):
        group.sort(key=lambda c: c["last_activity"] or "", reverse=True)
    planning_cards.sort(key=lambda c: c["planning"]["started"] or "", reverse=True)

    live = [dict(s, name=names.get(s["project"], s["project"])) for s in sessions.values()]
    live.sort(key=lambda s: s["last_event"] or "", reverse=True)
    planned_by_project = {c["id"]: c["agents_live"] for c in planning_cards + cards}
    live_cards = agents_live.live_projects({s["session"]: s for s in live}, names, planned_by_project)
    hook_state = agents_live.hook_status(lines, now, errors_mtime=hook_errors_mtime)
    plan = planner or {"connected": False, "reason": say("srv.plannerNotRun"),
                       "today": [], "tomorrow": [], "projects": {}, "briefing": ""}
    # A plan written earlier may name projects that are resting or done by now: their
    # entries and the sentences that name them are ignored (the same awake rule as above).
    scope = planner_mod.Scope(planning_cards + cards, [c["id"] for c in awake])
    plan = scope.restrict(plan)
    for c in planning_cards + awake + resting + finished:
        # Only active projects have entries left. An active project the planner left out
        # gets no invented text: "suggestion" stays None and the card shows its own
        # next_step from projects.yaml, or nothing.
        sug = (plan.get("projects") or {}).get(c["id"]) or {}
        if sug:
            c["suggestion"] = {"next_step": sug.get("suggested_next_step"),
                               "this_week_goal": sug.get("this_week_goal")}
        # The drawer's Report (M7 Step 3e): the one today and tomorrow sentence that names
        # this project, and whether the planner's text for it is held back. The server sets
        # planner_held again once the team files are attached (main.State._with_teams).
        c["planner_today"] = scope.sentence_for(c["id"], plan.get("today"))
        c["planner_tomorrow"] = scope.sentence_for(c["id"], plan.get("tomorrow"))
        c["planner_held"] = planner_mod.held_back(c, plan)
    sched = schedule or {"has_file": False, "blocks": [], "problems": [], "showing_last_good": False}
    ordered = awake + resting + finished
    lanes, lane_facts, blocks_today = advisor.lanes(ordered, sched.get("blocks") or [], today)
    entries = {e["id"]: e for k in advisor.LANE_KEYS for e in lanes[k]}
    week_ids = {b["project"] for d in schedule_mod.week_of(today) if d >= today
                for b in schedule_mod.blocks_for(sched.get("blocks") or [], d)}
    for c in planning_cards + ordered:
        e = entries.get(c["id"])
        block = (blocks_today.get(c["id"]) or [None])[0]
        c["status"] = status_line(c, lane_facts.get(c["id"]), block)
        c["view"] = card_view(c)
        f = lane_facts.get(c["id"]) or {}
        c["warning"] = bool(not c["done"] and (f.get("overdue") or (isinstance(c["days_left"], int)
                                                                     and c["days_left"] < 0)))
        c["lane"] = e["lane"] if e else None
        c["lane_rank"] = e["rank"] if e else None
        if e:
            e["action"] = briefing.chip_action(c)     # the chip shows the next action
        c["lane_reason"] = e["reason"] if e else None
        c["why"] = e["why"] if e else []
        c["detail"] = briefing.detail(c, e, c["id"] in week_ids, today)
    h = dict(health or {})
    h["schedule_error"] = sched.get("problems") or []
    h["schedule_showing_last_good"] = bool(sched.get("showing_last_good"))
    h.update(activity_lines=len(lines), planner_connected=bool(plan.get("connected")),
             planner_reason=plan.get("reason"), planner_last_error=plan.get("last_error"),
             planner_written_at=plan.get("written_at"))
    return {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "today": today.isoformat(),
        "tomorrow": tomorrow.isoformat(),
        "utc_offset_minutes": int(now.astimezone(tz).utcoffset().total_seconds() // 60),
        "planner": {k: plan.get(k) for k in ("connected", "reason", "today", "tomorrow",
                                              "briefing", "written_at", "last_error",
                                              "written_date", "stale", "next_try",
                                              "signatures", "hour")},          # hour: M7 Step 8.4
        "advisor": advisor.advise(awake + resting),
        "lanes": lanes,
        "schedule": dict(schedule_view(sched.get("blocks") or [], today, names),
                         has_file=bool(sched.get("has_file"))),
        "projects": planning_cards + ordered,
        # M7 Step 5b: the quiet "New project?" line, until a project was started with the starter.
        "starter": {"hint": starter_mod.hint(starter)},
        "today_panel": {"due": due_today, "activity": timeline["today"]},
        "tomorrow_panel": {"due": due_tomorrow, "goals": goals},
        "timeline": timeline,
        "live": {"sessions": live, "projects": live_cards, "hook": hook_state,
                 "stale_after_s": stale_s, "updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")},
        "roster_all": roster.totals(),
        "health": h,
    }
