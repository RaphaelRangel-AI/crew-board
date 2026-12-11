"""Live agents from the facts log: which sessions and sub-agents are awake right now.

States: running, waiting, blocked, stale, ended, plus sleeping for planned
agents with no live match. Works on facts only: kinds, times, agent ids and types, model,
tool name and file.

Rules this module keeps:
- A session starts as "waiting" (session_start), runs on a prompt or tool, waits after a
  reply, ends on session_end. A late tool line after session_end (the async PreToolUse
  hook can land late) is ignored until a new prompt or session_start.
- A reused sub-agent id that starts again or uses a tool after stopping is running again.
- Lines dated more than 2 minutes in the future are ignored; unparsable times too.
- Unknown model words ("inherit", "default") are not shown: the parent session's model is
  used, else none. "model" is the id exactly as recorded (claude-opus-5-5, or a bare alias
  such as opus); "model_name" is what the screen shows, from server/model_names.screen_name
  ("Opus 5.5", any other id as recorded, "model not recorded"), and "model_kind" says which
  (named, raw, none). M7 Step 3c: the engine is named once, one form, everywhere.
"""

import re
from datetime import datetime, timedelta, timezone

from . import model_names

RUNNING_KINDS = {"prompt", "tool", "agent_start", "agent_stop"}
AWAKE = {"running", "waiting", "blocked"}
SHOW_FOR_S = 2 * 3600          # stale or ended sessions stay visible this long
FUTURE_SLACK_S = 120
STATE_ORDER = {"running": 0, "blocked": 1, "waiting": 2, "stale": 3, "ended": 4}
HOOK_QUIET_S = 1800
HOOK_ERROR_RECENT_S = 24 * 3600
MODEL_ALIASES = set(model_names.ALIASES)
LATE_AFTER_END = {"tool", "permission_wait"}


def parse_ts(ts):
    """Aware UTC datetime, or None for anything that is not a real ISO time."""
    if not isinstance(ts, str) or len(ts) < 10:
        return None
    try:
        t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _age(now, ts):
    t = parse_ts(ts)
    return (now - t).total_seconds() if t else float("inf")


def clean_model(m):
    """The model id worth keeping, exactly as recorded (spaces around it taken off, at most 60
    characters), or None: a claude- id or a bare alias such as "opus". Other words
    ("inherit", "default") are no model."""
    if not isinstance(m, str):
        return None
    m = m.strip()
    if m.lower().startswith("claude-") or m.lower() in MODEL_ALIASES:
        return m[:60]
    return None


def better_model(old, new):
    """The model to keep when a line names one (M7 Step 4a): a full id ("claude-...") always
    wins; a bare alias from a meta file ("haiku") never replaces a full id the transcript gave,
    only an alias or nothing."""
    new = clean_model(new)
    if not new:
        return old
    if old and str(old).lower().startswith("claude-") and not new.lower().startswith("claude-"):
        return old
    return new


def with_name(d):
    """d with model_name and model_kind for its model id (server/model_names.py)."""
    d["model_name"] = model_names.screen_name(d.get("model"))
    d["model_kind"] = model_names.screen_kind(d.get("model"))
    return d


def _usable(evs, now):
    return [e for e in evs if parse_ts(e.get("ts")) is not None and _age(now, e.get("ts")) >= -FUTURE_SLACK_S]


def _drop_late_after_end(evs):
    out, ended = [], False
    for e in evs:
        k = e.get("kind")
        if k == "session_end":
            ended = True
        elif k in ("prompt", "session_start"):
            ended = False
        elif ended and k in LATE_AFTER_END:
            continue
        out.append(e)
    return out


def session_states(lines, now, stale_s=1800):
    """Return {session_id: session dict} for sessions with an event in the last SHOW_FOR_S."""
    # Cheap first pass on the ISO time strings: only sessions with a line in the last
    # SHOW_FOR_S (plus a margin) can be shown, so the rest is never parsed.
    cutoff = (now - timedelta(seconds=SHOW_FOR_S + FUTURE_SLACK_S)).strftime("%Y-%m-%dT%H:%M:%S")
    recent = {ln.get("session") for ln in lines
              if isinstance(ln.get("ts"), str) and ln["ts"] >= cutoff and ln.get("session")}
    by_session = {}
    for ln in lines:
        s = ln.get("session")
        if s in recent:
            by_session.setdefault(s, []).append(ln)
    out = {}
    for sid, evs in by_session.items():
        evs = _usable(evs, now)
        if not evs:
            continue
        evs.sort(key=lambda x: parse_ts(x.get("ts")))
        evs = _drop_late_after_end(evs)
        last = evs[-1]
        age = _age(now, last.get("ts"))
        if age > SHOW_FOR_S:
            continue
        if last.get("kind") == "session_end":
            state = "ended"
        elif age > stale_s:
            state = "stale"
        elif last.get("kind") == "permission_wait":
            state = "blocked"
        elif last.get("kind") in RUNNING_KINDS:
            state = "running"
        else:
            state = "waiting"
        model = next((clean_model(e.get("model")) for e in reversed(evs)
                      if clean_model(e.get("model")) and e.get("kind") in ("reply", "session_start")), None)
        tool = next((e for e in reversed(evs) if e.get("kind") == "tool" and not e.get("agent")), None)
        agents = {}
        for e in evs:
            aid = e.get("agent")
            if not aid or e.get("kind") not in ("agent_start", "agent_stop", "agent_meta", "tool"):
                continue
            a = agents.setdefault(aid, {"agent": aid, "agent_type": None, "description": None,
                                        "model": None, "since": e.get("ts"), "last_event": None,
                                        "stopped": False, "current": None, "steps": 0,
                                        "parent": None, "depth": None, "workflow": None,
                                        "tree_known": False, "started": False})
            a["last_event"] = e.get("ts")
            k = e.get("kind")
            if "depth" in e and k != "tool":
                # The run's place in the tree (M7 Step 4a), from its meta file: the first line
                # that has it decides.
                if not a["tree_known"]:
                    a["parent"] = e.get("parent") if isinstance(e.get("parent"), str) else None
                    d = e.get("depth")
                    a["depth"] = d if isinstance(d, int) and not isinstance(d, bool) else None
                    a["workflow"] = e.get("workflow") if isinstance(e.get("workflow"), str) else None
                    # an old line's workflow_phase (a title) is never read (2026-10-29)
                    a["tree_known"] = True
            if k == "agent_start":
                a["stopped"] = False                      # a reused id starts again
                a["started"] = True                       # a start line was seen (round 3, N3)
                a["agent_type"] = e.get("agent_type") or a["agent_type"]
                a["description"] = e.get("description") or a["description"]
                a["model"] = better_model(a["model"], e.get("model"))
            elif k == "agent_meta":
                # Written once by the run's first tool call when its start line had no meta.
                a["agent_type"] = a["agent_type"] or e.get("agent_type")
                a["description"] = a["description"] or e.get("description")
                a["model"] = better_model(a["model"], e.get("model"))
            elif k == "agent_stop":
                a["stopped"] = True
                a["model"] = better_model(a["model"], e.get("model"))
                a["agent_type"] = a["agent_type"] or e.get("agent_type")
                a["description"] = a["description"] or e.get("description")
            else:
                a["stopped"] = False                      # working again
                a["current"] = {"tool": e.get("tool"), "file": e.get("file")}
                a["steps"] += 1                           # one tool call is one step
                # The run's full model id, read by the hook from the run's own transcript at
                # its first tool step (round 3, N2), when no agent_meta line was written then.
                a["model"] = better_model(a["model"], e.get("model"))
        for a in agents.values():
            # "under": the parent run when it is a run of this session, else None (the run
            # hangs under the session's main chat: level 1, a workflow agent, or a parent
            # this log never saw). A parent chain that loops back is cut at the loop.
            p, seen = a["parent"], {a["agent"]}
            while p and p in agents and p not in seen:
                seen.add(p)
                p = agents[p]["parent"]
            a["under"] = a["parent"] if a["parent"] in agents and not (p and p in seen) else None
            if a["stopped"]:
                a["state"] = "ended"
            elif _age(now, a["last_event"]) > stale_s or state in ("stale", "ended"):
                a["state"] = "stale"
            else:
                a["state"] = "running"
            if a["state"] != "running":
                a["current"] = None
            a["model"] = a["model"] or model          # parent's model, else none
            with_name(a)
        out[sid] = with_name({
            "session": sid, "project": last.get("project"), "state": state,
            "since": evs[0].get("ts"), "last_event": last.get("ts"),
            "model": model, "events": len(evs),
            # The main chat's own tool calls (M7 Step 4a: its box shows the count).
            "steps": sum(1 for e in evs if e.get("kind") == "tool" and not e.get("agent")),
            "current": ({"tool": tool.get("tool"), "file": tool.get("file")}
                        if tool and state == "running" else None),
            "agents": sorted(agents.values(), key=lambda a: a["since"] or ""),
        })
    return out


def _prefix_match(description, prefix):
    """"Critic" matches "Critic: review step two" and "critic review", never "Criticism of the
    plan", "critical path" or "Critical bug fix"."""
    d = (description or "").strip()
    p = str(prefix or "").strip()
    if not p:
        return False
    return re.match(r"(?i)%s(?=$|[:\s])" % re.escape(p), d) is not None


def _matches(rule, agent=None, session=None, skills_recent=None):
    m = (rule or {}).get("match") or {}
    if "agent_type" in m:
        return bool(agent) and str(agent.get("agent_type") or "").strip().lower() == str(m["agent_type"]).strip().lower()
    if "description_prefix" in m:
        return bool(agent) and _prefix_match(agent.get("description"), m["description_prefix"])
    if "skill" in m:
        return bool(skills_recent) and str(m["skill"]).lower() in skills_recent
    if m.get("main_session"):
        return session is not None and agent is None
    return False


def _same_project(a, b):
    return str(a or "").lower() == str(b or "").lower()


class HistoryIndex:
    """One pass over the history, so planned agents never rescan it per session and rule
    (a big log would otherwise make the board slow).
    skills[session] = [(ts, skill lower)]; main[project] = newest prompt or reply time;
    agents[project] = {(agent_type lower, description): newest time}; skill_seen[(project,
    skill lower)] = newest time."""

    def __init__(self, history):
        self.skills, self.main, self.agents, self.skill_seen = {}, {}, {}, {}
        for e in history:
            ts = e.get("ts")
            if not isinstance(ts, str):
                continue
            pid = str(e.get("project") or "").lower()
            k = e.get("kind")
            sk = e.get("skill")
            if sk:
                skl = str(sk).lower()
                self.skills.setdefault(e.get("session"), []).append((ts, skl))
                key = (pid, skl)
                if ts > self.skill_seen.get(key, ""):
                    self.skill_seen[key] = ts
            if k in ("reply", "prompt"):
                if ts > self.main.get(pid, ""):
                    self.main[pid] = ts
            elif k in ("agent_start", "agent_stop"):
                key = (str(e.get("agent_type") or "").strip().lower(), (e.get("description") or "").strip())
                d = self.agents.setdefault(pid, {})
                if ts > d.get(key, ""):
                    d[key] = ts

    def recent_skills(self, session, now, stale_s):
        return {s for ts, s in self.skills.get(session, []) if _age(now, ts) <= stale_s}

    def last_seen(self, rule, pid):
        m = (rule or {}).get("match") or {}
        p = str(pid or "").lower()
        if m.get("main_session"):
            return self.main.get(p)
        if "skill" in m:
            return self.skill_seen.get((p, str(m["skill"]).lower()))
        best = None
        for (atype, desc), ts in (self.agents.get(p) or {}).items():
            if _matches(rule, agent={"agent_type": atype, "description": desc}):
                best = ts if best is None or ts > best else best
        return best


def planned_agents(project, sessions, history, now=None, stale_s=1800, index=None):
    """Planned agents of one project, each awake (with model and current tool) or sleeping
    (with last seen time from the history it is given). Pass a HistoryIndex built once per
    board to keep this fast on a big log."""
    pid = project.get("id")
    now = now or datetime.now(timezone.utc)
    index = index or HistoryIndex(history)
    mine = [s for s in sessions.values() if _same_project(s.get("project"), pid)]
    out = []
    for rule in project.get("planned_agents") or []:
        if not isinstance(rule, dict):
            continue
        entry = {"name": rule.get("name"), "state": "sleeping", "model": None,
                 "current": None, "last_seen": None, "agent": None}
        for s in mine:
            # A skill wakes its agent only when it was used in this session lately.
            recent = index.recent_skills(s["session"], now, stale_s)
            if s["state"] in AWAKE and _matches(rule, session=s, skills_recent=recent):
                entry.update(state=s["state"], model=s["model"], current=s["current"])
                break
            hit = next((a for a in s["agents"] if a["state"] == "running" and _matches(rule, agent=a)), None)
            if hit:
                # "agent": the sub-agent this planned agent is (the full map leaves it out of
                # the agents that are not in the plan).
                entry.update(state="running", model=hit["model"], current=hit["current"], agent=hit["agent"])
                break
        if entry["state"] == "sleeping":
            entry["last_seen"] = index.last_seen(rule, pid)
        out.append(with_name(entry))
    return out


def _last_seen(rule, pid, history):
    m = (rule or {}).get("match") or {}
    for e in reversed(history):
        if not _same_project(e.get("project"), pid):
            continue
        k = e.get("kind")
        if m.get("main_session") and k in ("reply", "prompt"):
            return e.get("ts")
        if k in ("agent_start", "agent_stop") and _matches(rule, agent=e):
            return e.get("ts")
        if "skill" in m and str(e.get("skill") or "").lower() == str(m["skill"]).lower():
            return e.get("ts")
    return None


def live_projects(sessions, names, planned_by_project):
    """One live card per project that has a session in the last 2 hours. Two sessions in
    two projects give two cards. The card's state is its liveliest session's state."""
    by_project = {}
    for s in sessions.values():
        by_project.setdefault(s.get("project") or "unassigned", []).append(s)
    cards = []
    for pid, ss in by_project.items():
        ss.sort(key=lambda s: (STATE_ORDER.get(s["state"], 9), -_ts_key(s.get("last_event"))))
        best = ss[0]["state"]
        cards.append({"id": pid, "name": names.get(pid, pid), "state": best,
                      "awake": best in AWAKE, "sessions": ss,
                      "planned": planned_by_project.get(pid, [])})
    cards.sort(key=lambda c: (STATE_ORDER.get(c["state"], 9), c["name"] or ""))
    return cards


def _ts_key(ts):
    t = parse_ts(ts)
    return t.timestamp() if t else 0.0


def hook_status(lines, now, errors_mtime=None, quiet_s=HOOK_QUIET_S, prior_last=None,
                configured=None):
    """Plain words on whether the hook is installed and talking.
    state: not_installed (never a hook line), live (a hook line in the last quiet_s),
    quiet (installed, nothing lately), clock_wrong (hook lines dated in the future: the PC
    clock seems to have jumped back), errors (an error log but never a working line).
    errors: True when data/hook-errors.log is newer than the last hook line, or less than
    24 hours old; shown as a small note, the live view stays on.
    prior_last: the newest hook time already known (from a full rebuild)."""
    times = [parse_ts(ln.get("ts")) for ln in lines if ln.get("source") == "hook"]
    times = [t for t in times if t is not None]
    future = [t for t in times if (t - now).total_seconds() > FUTURE_SLACK_S]
    good = [t for t in times if (t - now).total_seconds() <= FUTURE_SLACK_S]
    pl = parse_ts(prior_last) if prior_last else None
    if pl is not None and (pl - now).total_seconds() <= FUTURE_SLACK_S:
        good.append(pl)
    last = max(good) if good else None
    err_recent = False
    if errors_mtime:
        e = datetime.fromtimestamp(errors_mtime, timezone.utc)
        err_recent = (last is None or e > last) or (now - e).total_seconds() < HOOK_ERROR_RECENT_S
    if future and (last is None or max(future) > now):
        state = "clock_wrong"
    elif last is None:
        # No line from the hook yet. Claude's settings say whether it is installed (it then
        # starts with the next new session) or whether we cannot tell.
        if err_recent:
            state = "errors"
        elif configured == "installed":
            state = "installed_waiting"
        elif configured == "unknown":
            state = "unknown"
        else:
            state = "not_installed"
    elif (now - last).total_seconds() <= quiet_s:
        state = "live"
    else:
        state = "quiet"
    return {"state": state, "last_seen": last.strftime("%Y-%m-%dT%H:%M:%SZ") if last else None,
            "errors": bool(err_recent)}


def now_utc():
    return datetime.now(timezone.utc)
