"""The live team map of one project (M7 Step 4a): runs matched to the team file's roles, every
chat of the project on the one map, and the step mismatch flag. Facts only: run names (the
short descriptions the hook keeps), agent types, states, times and ids.

Three fixed words (docs/M7-PLAN.md): a step is a named part of the plan ("4a"), a role is one
box on the map (a team file agent, "critic"), a run is one agent launched for a role in a
step, named "<role>: <step> <round>" ("critic: 4a round 1").

feed(view, sessions) gives, for a sound team file (teams.board_view) and the project's live
sessions (agents_live.session_states values):
- "boxes": every team role with its basic state: "work" while a matched run goes, "done"
  when it stopped (a run of the current step, or one whose name has no step), "quiet" for a
  matched run that went quiet, "unused" for a role the current step does not use, else
  "idle" (not started). A running run lights an unused role too: a box never hides work.
  "working" counts the runs of the role going at once (two chats: "2 runs"), "now_runs" lists
  them, "chats" names the chats that light it.
- "runs": every run of the project's chats, with its match ("name", "type", "unclear" or
  "none"), its step and round from its name, whether its step is off the board's step, and
  "boss": the supervisor box it reports to (below).
- "chats": one per chat (session), for Who is awake and the banner's words. A chat is never a
  box of its own.
- "nodes": what the map draws besides the team's roles: the runs that light no role, each
  hung under its parent run (at any depth), else under the supervisor box its chat lights,
  else under the owner. Nothing floats. Round 5: a run is "role not clear" when it is unclear or
  no name of it is in view (no description), with the roles it could be; else, named and
  naming no role, "not in the plan".
- "flags": one per step off the board's step, for the banner, Who is awake and the drawer.

Matching, never a guess:
1. By name. "<role>: <step> <round>": <role> is the team file agent name (the box). The old
   form of step 3c, "<step> <role word> round <n>" ("3c critic round 1"; "build" means
   builder), also counts. A name that names no agent but a role word that exactly one agent
   has matches that agent; more than one is "unclear"; none is a run off the plan.
2. No name in that form: by agent type, when exactly one team agent has that role; more than
   one is "unclear"; none is off the plan.

One map per project (2026-10-29): the map is made of role boxes only, shared by every
step and every chat. A run from any chat lands in its role's box. A chat that launches agents
lights the supervisor box its agents report to in the team file: the TOP role under the owner on
the reports_to chain of the roles its own runs light, never a role in between (round 3, D1).
Round 5 (the owner's rule for planning chats): only when the run's role sits BELOW that top role.
A run of a top role itself lights only its own box, and the chat lights no supervisor for it;
a named run that names no role lights none either. A run whose role is not clear, or whose
chain never reaches the owner, goes with the chat's first such box, else the planned supervisor
(round 4). A chat that lights no supervisor hangs its runs that light no role under the owner. A
chat that launches none adds nothing to the map (Who is awake still lists it). the owner box
never lights. Two runs
of one role at once (two chats lighting one supervisor, or two runs of one role) are one box,
working, with "2 runs"; a run of a role and the chat that launched it, both lighting that
role's box, are one run (round 3, D3). A lone stop line (a stopped run with no start line, no
tool step, no name and no type) is left out (round 3, N3; round 4, see ghost()).
"""

import re
from datetime import datetime, timezone

from . import livestate, model_names

# "Step 4a: the plumbing" -> "4a"; "Wave 2: shop" -> "2"; "Final look step" has no id.
_PHASE_ID = re.compile(r"(?i)\s*(?:step|wave|phase)\s+([0-9A-Za-z](?:[0-9A-Za-z.\-]*[0-9A-Za-z])?)\s*(?::|$)")
_ROLE_HEAD = re.compile(r"(?i)\s*([a-z][a-z0-9]*(?:-[a-z0-9]+)*)\s*:\s*(.*)$", re.S)
# The step token at the start of the rest, an optional round ("round 1", "round1"), and a tail
# that is kept out (round 2, D2): "3c round 1.", "4a round 1 (fix CRLF)", "4a round 1 of 3".
# Round 3, D2: the token stops before "-round", so "4a-round-1" reads step 4a, round 1.
# M7 Step 4b (4a open item 7): "r" followed by a number is a round too ("critic: 4a-r1", "4a r2");
# "r" with no number after it is not ("4a-rc2" stays one step, "critic: r2" names no step).
_STEP_ROUND = re.compile(r"(?i)\s*(?:(?:step|wave|phase)\s+)?"
                         r"([0-9A-Za-z](?:(?:(?!-round|-r[0-9])[0-9A-Za-z.\-])*[0-9A-Za-z])?)"
                         r"(?:\s*[,\-]?\s*(?:round|r(?=[\s\-]*[0-9]))[\s\-]*([0-9]{1,3})(?![0-9]))?(.*)$", re.S)
# A tail with no round must start with a mark, never a word: "4a." and "4a (fix)" read 4a, but
# "2 fixes" names no step (it is a step that cannot be read, below).
_MARK_TAIL = re.compile(r"\s*(?:$|[^\w\s])")
# A name whose rest mentions a round or holds a digit, yet gives no step, has a step the board
# cannot read: it never counts as the current step.
_STEPPISH = re.compile(r"(?i)[0-9]|\b(?:round|step|wave|phase)\b")
_OLD = re.compile(r"(?i)\s*([0-9][0-9A-Za-z.]*)\s+([a-z][a-z\-]*)\s+round\s+([0-9]{1,3})\s*$")
OLD_WORDS = {"build": "builder"}
SUPERVISOR_ROLES = ("overseer", "supervisor")
TOP = "owner"
HELPER_KIND = "helper"          # M7 Step 9c (C): an agent's "kind" for an outside helper (teams.HELPER)


def step_id(phase):
    """The step id of a phase name ("Step 4a: the plumbing" -> "4a"), or None."""
    m = _PHASE_ID.match(phase) if isinstance(phase, str) else None
    return m.group(1) if m else None


def same_step(a, b):
    return a is not None and b is not None and str(a).lower() == str(b).lower()


def plan_steps(phases):
    """{step id lower: phase name} for the phases that have an id."""
    out = {}
    for ph in phases or []:
        sid = step_id(ph)
        if sid and sid.lower() not in out:
            out[sid.lower()] = ph
    return out


def phase_for(phases, wanted):
    """The phase a step id (or a whole phase name) names, or None."""
    w = str(wanted or "").strip()
    if not w:
        return None
    for ph in phases or []:
        if ph == w or same_step(step_id(ph), w):
            return ph
    for ph in phases or []:
        if ph.lower() == w.lower():
            return ph
    return None


def parse_name(description, plan_ids=()):
    """{"role": word, "step": id or None, "round": n or None, "form": "new" or "old"} from a
    run name, or None when the name is not in either form. A step must start with a digit or be
    a step id of the plan, so "designer: mockup" names the role and no step, and "critic: v2"
    names no step either (round 3, D2: "v2" is a version, not a step). A tail after the step
    and round is kept out ("critic: 4a round 1 (fix CRLF)")."""
    if not isinstance(description, str):
        return None
    m = _OLD.match(description)
    if m:
        return {"role": m.group(2).lower(), "step": m.group(1), "round": int(m.group(3)), "form": "old"}
    m = _ROLE_HEAD.match(description)
    if not m:
        return None
    out = {"role": m.group(1).lower(), "step": None, "round": None, "form": "new"}
    rest = m.group(2).strip()
    s = _STEP_ROUND.match(rest)
    if s:
        token = s.group(1)
        stepish = token[0].isdigit() or token.lower() in {str(x).lower() for x in plan_ids}
        if stepish and (s.group(2) or _MARK_TAIL.match(s.group(3))):
            out["step"] = token
            out["round"] = int(s.group(2)) if s.group(2) else None
    return out


def step_unclear(description, plan_ids=()):
    """True when a run name names a role but its step cannot be read ("critic: round two",
    "critic: 2 fixes"): such a run never counts as the current step (no finished mark)."""
    p = parse_name(description, plan_ids)
    if not p or p["form"] != "new" or p["step"] is not None:
        return False
    return bool(_STEPPISH.search(_ROLE_HEAD.match(description).group(2)))


# M7 Step 10: one letter right after a round's number marks a part of that round ("9c r8b", "10 round
# 1b"), so rounds 8, 8b and 8c stay apart. "round 1 (fix)" and "round 1st" have none.
_PART = re.compile(r"([A-Za-z])(?![0-9A-Za-z])")


def round_part(description, plan_ids=()):
    """The lowercase letter of a run name's round ("b" in "critic: 9c r8b"), or "" when it has none or
    the name gives no round. parse_name's answer is unchanged, so every older reader reads the same."""
    p = parse_name(description, plan_ids)
    if not p or p["form"] != "new" or p["round"] is None:
        return ""
    s = _STEP_ROUND.match(_ROLE_HEAD.match(description).group(2).strip())
    t = _PART.match(s.group(3)) if s else None
    return t.group(1).lower() if t else ""


# M7 Step 10d (item 4): a round outside a step ("critic: fix round 2", "builder: analysis r1", "critic: round 2b"):
# the words before the round are the loop's label; "r" is a round only with a number after it.
_LOOP_ROUND = re.compile(r"(?i)^(.*?)(?:\bround|(?<![0-9A-Za-z])r(?=[\s\-]*[0-9]))[\s\-]*([0-9]{1,3})([A-Za-z])?"
                         r"(?![0-9A-Za-z])")
LOOP_LABEL_MAX = 24          # characters of a loop's label in its round id (round 4b, note 4): cut at a word


def loop_round(description, plan_ids=()):
    """(label, round, part) of a run name that gives a round but no step: ("fix", 2, "") for "critic: fix round 2",
    ("no-step", 2, "b") for "critic: round 2b"; None for a name with a step, with no round, or in the old form.
    The label is the words before the round joined by "-", without the word "loop" (the round id adds it once:
    "critic: fix loop 2 round 1" is ("fix-2", 1, "")), at most LOOP_LABEL_MAX characters cut at a word."""
    p = parse_name(description, plan_ids)
    if not p or p["form"] != "new" or p["step"] is not None:
        return None
    m = _LOOP_ROUND.match(_ROLE_HEAD.match(description).group(2).strip())
    if not m:
        return None
    label = ""
    for w in (w for w in re.findall(r"[a-z0-9]+", m.group(1).lower()) if w != "loop"):
        if len(label) + len(w) + (1 if label else 0) > LOOP_LABEL_MAX:
            label = label or w[:LOOP_LABEL_MAX]
            break
        label = label + "-" + w if label else w
    return label or "no-step", int(m.group(2)), (m.group(3) or "").lower()


def loop_ids(entries):
    """M7 Step 10d (item 4): each run of a round outside a step gets its round id, "<label> loop r<round><part>"
    ("fix loop r2"), and a later loop of the same label its number ("fix loop 2 r1"). A step's round id is "<step>
    r<round>" and a step id never holds a space, so the two never clash. One loop is the runs of one label in start
    order (a run with no start time last); a run whose round is lower than the highest round of the loop so far
    starts the next loop (a retry of the same round stays in it). entries: (run id, start, (label, round, part));
    returns {run id: round id}."""
    out, loops = {}, {}
    for aid, start, (label, rnd, part) in sorted(entries, key=lambda e: (not e[1], e[1] or "", str(e[0]))):
        k, top = loops.get(label, (1, 0))
        if top and rnd < top:
            k, top = k + 1, 0
        loops[label] = (k, max(top, rnd))
        out[aid] = "%s loop%s r%d%s" % (label, "" if k == 1 else " %d" % k, rnd, part)
    return out


def match_run(run, agents, plan_ids=()):
    """(role name or None, how, parsed name or None). how: "name", "type", "unclear" or "none"."""
    return _match(run, agents, plan_ids)[:3]


def could_be(run, agents, plan_ids=()):
    """The team roles an unclear run could be, in team order (round 5): the roles that have the
    role word its name says, or, when its name does not say, its agent type. [] when the run is
    not unclear."""
    return _match(run, agents, plan_ids)[3]


def _match(run, agents, plan_ids=()):
    """match_run plus the roles an unclear run could be."""
    names = {}
    roles = {}
    for a in agents:
        n = str(a.get("name") or "")
        names[n.lower()] = n
        roles.setdefault(str(a.get("role") or "").strip().lower(), []).append(n)
    p = parse_name(run.get("description"), plan_ids)
    if p:
        words = [p["role"]]
        if p["form"] == "old" and p["role"] in OLD_WORDS:
            words.insert(0, OLD_WORDS[p["role"]])
        for w in words:
            if w in names:
                return names[w], "name", p, []
        for w in words:
            hits = roles.get(w) or []
            if len(hits) == 1:
                return hits[0], "name", p, []
            if len(hits) > 1:
                return None, "unclear", p, list(hits)
        return None, "none", p, []
    t = str(run.get("agent_type") or "").strip().lower()
    hits = roles.get(t) or [] if t else []
    if len(hits) == 1:
        return hits[0], "type", None, []
    if len(hits) > 1:
        return None, "unclear", None, list(hits)
    return None, "none", None, []


def planned_supervisor(agents):
    """The team agent a chat's main session is: the one agent under the owner whose role is
    overseer or supervisor (or whose name is supervisor); else the only agent under the owner;
    else None."""
    tops = [a for a in agents if a.get("reports_to") == TOP]
    sup = [a for a in tops if str(a.get("role") or "").lower() in SUPERVISOR_ROLES
           or str(a.get("name") or "").lower() == "supervisor"]
    if len(sup) == 1:
        return sup[0]["name"]
    if len(tops) == 1:
        return tops[0]["name"]
    return None


def ghost(run):
    """True for a lone stop line: a run that has stopped, with no start line, no tool step, no
    name and no type in the window (round 3, N3; seen: a lone agent_stop with description,
    agent_type and model all null, likely a Claude Code internal agent). It is not drawn, lights
    no box and does not make its chat count as launching agents; Who is awake (the live feed) is
    unchanged. A run still working, or one with tool steps, is never a ghost (round 4): a run
    that works longer than the board's live window loses its start line from the window, and
    stays on the map as an unmatched run. "started", "stopped" and "steps" come from the live
    feed (server/agents_live.py); a run without "started" or "stopped" is never a ghost."""
    return (run.get("started") is False and run.get("stopped") is True and not run.get("steps")
            and not run.get("description") and not run.get("agent_type"))


def pending(run, role, now):
    """True for a run that has just started and has no name yet (M7 Step 4b, 4a open item 1):
    its start line is in view, it has no name, no tool step and lights no role. Claude Code
    writes its name a moment later and the hook records it at the run's first tool step, so for
    up to livestate.PENDING_S it is left off the map and lights nothing (a planning chat no
    longer lights the supervisor for about 7 s at each launch). Who is awake still has it."""
    return (role is None and run.get("started") is True and not run.get("description") and not run.get("steps")
            and run.get("state") == "running" and livestate.age(now, run.get("since")) < livestate.PENDING_S)


def shared_top(could, boss_of):
    """The top role under the owner that every role in could sits under, or None when they sit
    under different ones (or one of them is a top role itself)."""
    tops = {boss_of(c) for c in could}
    return tops.pop() if len(tops) == 1 and None not in tops else None


def _unknown_role(r, boss_of, top_role):
    """True for a run whose place under a supervisor the board cannot read from the team file
    (round 5): its role is not clear (unclear, or no name in view), or its role's reports_to chain
    never reaches the owner. A run of a role below a top role, a run of a top role and a named run
    off the plan are never unknown."""
    if r["role"]:
        return not boss_of(r["role"]) and not top_role(r["role"])
    return bool(r["role_unclear"])


def _ended(run, session):
    return run.get("state") == "ended" or session.get("state") == "ended"


def basic_state(state):
    """A live state in the map's words, basic only (4a): running is "work", ended is "done",
    anything else (stale, waiting) is "quiet". Waiting and stall words come in 4b."""
    return "work" if state == "running" else "done" if state == "ended" else "quiet"


def feed(view, sessions, history=None, now=None, tests=None, now_md=None):
    """The live team map of one project (see the module text). view: teams.board_view of a
    sound team file. sessions: the project's sessions from agents_live.session_states.
    M7 Step 4b: history, the project's runs and chats from server/runhistory.py (the saved
    history joined with the last 2 hours; None: only the sessions are known); now, the clock
    (a datetime; the real one when None); tests, the "tests dropped" facts of
    server/testruns.dropped for this project (None: nothing missing). M7 Step 10d: now_md, the
    facts of the project's NOW.md (server/room.now_facts; None when it has none), for the round
    summary. See _alive for what they add."""
    clock = now or datetime.now(timezone.utc)
    hist = history if isinstance(history, dict) else {}
    hruns = hist.get("runs") or {}
    since_set = view.get("current_step_since")
    agents = list(view.get("agents") or [])
    names = {a["name"] for a in agents}
    phases = view.get("phases") or []
    plan = plan_steps(phases)
    cur_phase = view.get("current_step")
    cur = step_id(cur_phase) if cur_phase else None
    unused = set(view.get("unused") or [])
    helpers = {a["name"] for a in agents if a.get("kind") == HELPER_KIND}     # M7 Step 9c (C)
    sup = planned_supervisor(agents)
    sessions = sorted(sessions, key=lambda s: (s.get("since") or "", s.get("session") or ""))

    runs = []
    for s in sessions:
        for a in s.get("agents") or []:
            h = hruns.get(a.get("agent"))
            if h and (not a.get("description") or not a.get("agent_type")):
                # M7 Step 4b: a run whose start line left the live window keeps the name and type
                # the history has for it, so it still lands in its role's box.
                a = dict(a, description=a.get("description") or h.get("description"),
                         agent_type=a.get("agent_type") or h.get("agent_type"))
            if ghost(a):
                continue
            role, how, p, could = _match(a, agents, plan.keys())
            if pending(a, role, clock):
                continue
            step = p["step"] if p else None
            # M7 Step 4b, item 6: a run that ended before the current step was set was in step
            # while it ran; it is not a mismatch.
            before = bool(since_set) and _ended(a, s) and (a.get("last_event") or "") < since_set
            # M7 Step 9c (C): an outside helper watches any step; its runs are never off the step
            off = step is not None and not same_step(step, cur) and not before and role not in helpers
            runs.append({
                "agent": a.get("agent"), "session": s.get("session"),
                "name": a.get("description") or a.get("agent_type") or "sub-agent",
                "description": a.get("description"), "agent_type": a.get("agent_type"),
                "state": a.get("state"), "ended": _ended(a, s),
                "model": a.get("model"), "model_name": a.get("model_name"),
                "model_kind": a.get("model_kind"), "current": a.get("current"),
                "steps": a.get("steps") or 0, "since": a.get("since"),
                "last_event": a.get("last_event"), "parent": a.get("parent"),
                "under": a.get("under"), "depth": a.get("depth"),
                "workflow": a.get("workflow"),
                "role": role, "match": how, "step": step,
                "round": p["round"] if p else None, "off_step": off,
                "in_plan": bool(step) and step.lower() in plan,
                # the role word the name says, for an unclear run's own why text
                "said_role": p["role"] if p else None, "boss": None,
                "step_unclear": step_unclear(a.get("description"), plan.keys()),
                # Round 5: a run that lights no role is "role not clear" when it is unclear, or
                # when no name of it is in view (no description: a run working past the window,
                # whose start line is out of view, or one recorded before the hook could name
                # it); else, named and naming no role, it is "not in the plan".
                "role_unclear": role is None and (how == "unclear" or not a.get("description")),
                "could_be": could,
                # False when the run's start line is out of view; None when the feed does not say
                "started": a.get("started"),
            })
    by_agent = {(r["session"], r["agent"]): r for r in runs}

    def root(r):
        """The run its chat launched (level 1) that r hangs under; r itself at level 1."""
        seen = set()
        while r["under"] and (r["session"], r["under"]) in by_agent and r["agent"] not in seen:
            seen.add(r["agent"])
            r = by_agent[(r["session"], r["under"])]
        return r

    ups = {a["name"]: a.get("reports_to") for a in agents}

    def boss_of(role):
        """The supervisor box a chat lights for a run of this role (round 3, D1): the TOP role
        under the owner on the role's reports_to chain, never a role in between (a critic-research
        that reports to researcher, who reports to supervisor, gives supervisor). None when the
        role itself reports to the owner, or when the chain never reaches the owner (a loop, or a
        name that is not a role): the chat's default box is used then."""
        up, seen = ups.get(role), {role}
        while up in ups and up not in seen:
            seen.add(up)
            if ups[up] == TOP:
                return up
            up = ups[up]
        return None

    def top_role(role):
        """True for a role directly under the owner (its reports_to is "owner")."""
        return ups.get(role) == TOP

    # Chats: a chat that launches agents lights the supervisor box its agents report to; a chat
    # that launches none adds nothing to the map. A chat is never a box of its own.
    chats = []
    for s in sessions:
        sid = s.get("session")
        mine = [r for r in runs if r["session"] == sid]
        tops = sorted((r for r in mine if root(r) is r), key=lambda r: (r["since"] or "", str(r["agent"])))
        bosses = []
        shared = {}
        for r in tops:
            b = boss_of(r["role"]) if r["role"] else None
            if b is None and r["role"] is None and r["could_be"]:
                # M7 Step 4b (4a open item 1, designer's rule): an unclear run lights the top role
                # all the roles it could be share.
                b = shared[id(r)] = shared_top(r["could_be"], boss_of)
            if b and b not in bosses:
                bosses.append(b)
        # Round 5 (the owner's rule for planning chats): a chat lights the top role above a run only
        # when the run's role sits BELOW that top role. A run of a top role itself (a planning
        # chat's "researcher") lights only its own box, and a named run that names no role (not in
        # the plan) lights no supervisor either: a chat that lights none hangs those runs under
        # the owner. The planned supervisor stays the chat's box, as before (round 4), only for a
        # run whose role is not clear or whose chain never reaches the owner.
        # M7 Step 4b (4a open item 1, the owner's yes 2026-10-30): an unclear run whose possible roles
        # sit under different top roles lights no supervisor and hangs under the owner box, "role
        # not clear"; the round 4 default stays only for a run with no name in view (nothing to
        # compare) or a role whose chain never reaches the owner.
        def split(r):
            return r["role"] is None and bool(r["could_be"]) and not shared.get(id(r))
        if not bosses and sup and any(_unknown_role(r, boss_of, top_role) and not split(r) for r in tops):
            bosses.append(sup)
        default = bosses[0] if bosses else None
        for r in tops:
            if r["role"] and (boss_of(r["role"]) or top_role(r["role"])):
                r["boss"] = boss_of(r["role"])
            elif shared.get(id(r)):
                r["boss"] = shared[id(r)]
            elif split(r):
                r["boss"] = None
            else:
                r["boss"] = default
        for r in mine:
            if r is not root(r):
                r["boss"] = root(r)["boss"]
        off = []
        for r in mine:
            if r["off_step"] and r["step"] not in off:
                off.append(r["step"])
        chats.append({"session": sid, "box": default, "boxes": bosses, "state": s.get("state"),
                      "st": basic_state(s.get("state")), "since": s.get("since"),
                      "last_event": s.get("last_event"), "model": s.get("model"),
                      "model_name": s.get("model_name"), "model_kind": s.get("model_kind"),
                      "current": s.get("current"), "steps": s.get("steps") or 0, "off_steps": off,
                      "runs": [r["name"] for r in mine]})

    # Flags: one per step off the board's step, in the order the steps first ran.
    # "boxes": the supervisor boxes the flag lands on (each run's boss).
    def add_flag(flags, r):
        f = next((x for x in flags if same_step(x["step"], r["step"])), None)
        if f is None:
            f = {"step": r["step"], "in_plan": r["in_plan"], "runs": [], "sessions": [],
                 "awake_sessions": [], "boxes": [], "awake": False, "until": None}
            flags.append(f)
        if r["name"] not in f["runs"]:
            f["runs"].append(r["name"])
        if r["session"] not in f["sessions"]:
            f["sessions"].append(r["session"])
        if r["boss"] and r["boss"] not in f["boxes"]:
            f["boxes"].append(r["boss"])
        if not r["ended"]:
            f["awake"] = True
            if r["session"] not in f["awake_sessions"]:
                f["awake_sessions"].append(r["session"])
        if r["last_event"] and (f["until"] is None or r["last_event"] > f["until"]):
            f["until"] = r["last_event"]

    # Boxes: every team role, basic state only. A chat lighting a box counts as one run of it
    # (its main session).
    boxes = {}
    for a in agents:
        n = a["name"]
        mine = [r for r in runs if r["role"] == n]
        lights = [dict(c, kind="chat", name="main session", ended=c.get("state") == "ended", step=None)
                  for c in chats if n in c["boxes"]]

        def going(x):
            return x["state"] == "running" and not x["ended"]

        def done(x):
            # a run whose step cannot be read never finishes the current step (round 2, D2)
            return x["ended"] and not x.get("step_unclear") and (x.get("step") is None or same_step(x.get("step"), cur))

        def quiet(x):
            return not x["ended"] and x["state"] != "running"
        st, src = None, None
        for word, test in (("work", going), ("done", done), ("quiet", quiet)):
            hit = [r for r in mine if test(r)] or [x for x in lights if test(x)]
            if hit:
                st, src = word, max(hit, key=lambda r: r["last_event"] or "")
                break
        # A box a chat lights is never grey, whatever its own phase says (round 2, D6): the chat
        # launches the step's agents.
        if n in unused and st != "work" and not lights:
            st, src = "unused", None
        # A run of this role and the chat that launched it are one run, not two (round 3, D3: a
        # run named for the supervisor role, "supervisor: 4a round 1", in a chat lighting it).
        own = {r["session"] for r in mine if going(r)}
        now = sorted([dict(kind="run", name=r["name"], session=r["session"], since=r["since"], agent=r["agent"])
                      for r in mine if going(r)] +
                     [dict(kind="chat", name="main session", session=x["session"], since=x["since"], agent=None)
                      for x in lights if going(x) and x["session"] not in own],
                     key=lambda x: (x["since"] or "", str(x["session"])))
        boxes[n] = {"st": st or ("unused" if n in unused else "idle"), "ran": src is not None,
                    "model": src.get("model") if src else None,
                    "model_name": src.get("model_name") if src else None,
                    "model_kind": src.get("model_kind") if src else None,
                    "last_event": src.get("last_event") if src else None,
                    "steps": (src.get("steps") or 0) if src else 0,
                    # the run that lights the box (None when a chat or nothing does)
                    "run": src.get("agent") if src and src.get("kind") != "chat" else None,
                    "runs": [r["name"] for r in mine],
                    "working": len(now), "now_runs": now,
                    "chats": [x["session"] for x in lights],
                    # runs of this role whose step cannot be read: shown, never a finished mark
                    "step_unclear": [r["name"] for r in mine if r["step_unclear"]]}

    # Runs that light no role get a node, under their parent, else under the supervisor box their
    # chat lights, else under the owner. M7 Step 9c (D): runs of one role word (the role their name
    # says, else their agent type) under one head share one node. Round 8c (S6, SF-3): the node's id
    # depends only on the word and the head, from the run's first appearance, never on how many runs
    # share it or on the feed's order: "live-role-<word>" for a run whose head is the planned
    # supervisor or the owner (the chat's own boxes), "live-role-<word>--<head id>" under any other
    # head (the two share one node, drawn under the supervisor while any of its runs is). A run
    # with no name yet takes its agent type's word, so it keeps its node when its name comes with the
    # same word (another word moves it once). A run whose name could be several roles, or with no
    # word at all, keeps its own node, "live-<agent>".
    def word_of(r):
        if r["match"] == "unclear":
            return None
        return _role_word(r["said_role"], r["agent_type"])

    heads = {}            # node id -> its head (one head per node id)
    memo = {}             # (session, agent) -> (node id, head, launched by)
    helper_up = {a["name"]: a.get("reports_to") or TOP for a in agents if a["name"] in helpers}

    def above_helpers(name):
        # round 5 (B1): nothing hangs under an outside helper; a run its run launched goes under the
        # helper's own head (the checker refuses a helper under a helper; the seen set stops a circle)
        seen_h = set()
        while name in helper_up and name not in seen_h:
            seen_h.add(name)
            name = helper_up[name]
        return name

    def head_of(r, seen):
        if r["under"]:
            parent = by_agent.get((r["session"], r["under"]))
            if parent is not None and (parent["session"], parent["agent"]) not in seen:
                if parent["role"]:
                    return above_helpers(parent["role"]), "run"
                return node_of(parent, seen)[0], "run"
        return above_helpers(r["boss"] or TOP), "chat"

    def node_of(r, seen=frozenset()):
        k = (r["session"], r["agent"])
        if k not in memo:
            up, by = head_of(r, seen | {k})
            w = word_of(r)
            if w is None:
                nid = "live-" + str(r["agent"])
            elif up in (TOP, sup):
                nid = "live-role-" + w
            else:
                # Round 5 (S7): "--" joins the word and the head; a role word never holds two hyphens in a
                # row (word_of), so no two words or heads can make the same id
                nid = "%s--%s" % ("live-role-" + w, up)
            if nid not in heads or up == sup:
                heads[nid] = up              # the chat's runs under the owner and the supervisor: the supervisor
            memo[k] = (nid, up, by)
        return memo[k]

    groups = {}           # its id -> [(run, launched by)], in feed order
    for r in runs:
        if r["role"]:
            continue
        key, up, by = node_of(r)
        groups.setdefault(key, []).append((r, by))
        r["node"] = key
    nodes = []
    for key, items in groups.items():
        nid, up = key, heads[key]
        rs = [r for r, _ in items]
        work = [r for r in rs if r["state"] == "running" and not r["ended"]]

        def newest(xs):
            return max(xs, key=lambda x: (x["since"] or "", x["last_event"] or ""))
        r = newest(work) if work else newest(rs)
        by = next(b for x, b in items if x is r)
        now = sorted([dict(kind="run", name=x["name"], session=x["session"], since=x["since"], agent=x["agent"])
                      for x in work], key=lambda x: (x["since"] or "", str(x["session"])))
        nodes.append({"id": nid, "kind": "run", "session": r["session"],
                      "agent": r["agent"], "name": r["name"], "role": r["agent_type"] or "sub-agent",
                      "match": r["match"], "said_role": r["said_role"],
                      "st": basic_state(r["state"]) if not r["ended"] else "done",
                      "up": up, "launched_by": by,
                      "model": r["model"], "model_name": r["model_name"],
                      "model_kind": r["model_kind"], "current": r["current"], "steps": r["steps"],
                      "last_event": r["last_event"], "description": r["description"],
                      "step": r["step"], "off_step": r["off_step"],
                      # round 5: "role not clear" (else "not in the plan"), the roles an unclear
                      # run could be, its round, and whether its start line is in view
                      "role_unclear": r["role_unclear"], "could_be": r["could_be"],
                      "round": r["round"], "started": r["started"],
                      # 9c (D): every run of the node, newest first, and the ones working now
                      "runs": [x["name"] for x in sorted(rs, key=lambda x: (x["since"] or "", x["last_event"] or ""),
                                                          reverse=True)],
                      "agents": [x["agent"] for x in rs],
                      "working": len(now), "now_runs": now})

    flags = []
    for r in runs:
        if r["off_step"]:
            add_flag(flags, r)

    out = {"current_step": cur_phase, "current_step_id": cur, "supervisor": sup,
           "boxes": boxes, "runs": runs, "chats": chats, "nodes": nodes, "flags": flags}
    _alive(out, view, agents, sessions, hist, clock, tests, boss_of, plan, now_md)
    return out


# ------------------------------------------------------------------ M7 Step 4b: the map comes alive
#
# _alive adds to the feed, from facts only (agent starts, stops, tool steps and permission prompts;
# never chat text), using the run history (server/runhistory.py) when the board gives it:
# - each box: "state" (working, waiting, finished, stopped, idle, unused), "wait" (permission,
#   reply, idle), "engine" of the run going now (taken from the log, never from the plan),
#   "engine_switch", "doing" (its last tool step: "Edit, page/app.js"), "run_now", "history"
#   (the role's runs, newest first, each "finished", "working", "waiting", or "stopped" with its
#   reason: replaced, no_signal, chat_ended, and since Step 10c usage_limit and signed_out, with "resets"),
#   "warn" (the warnings on it); Step 10c: "stretch_tokens", "cost_rising", "resets" on the box, and
#   "tokens" too on each run row (None: unknown);
# - each run and node: "status", "reason", "wait", "doing", "steps_total" (never shrinks),
#   "off_plan";
# - each chat: "chat_state", "wait", "stall", "doing", "same_minute", "off_plan";
# - "counts" (for the drawer's line instead of "Preview: 0 working"), "ever_ran" (the map drops
#   "Preview" once any run of the project lit a role), "since" (when the step was set) and
#   "warnings": stall, off_plan, same_file, tests_dropped, perm_unanswered;
# - Step 12 part D: "archived" (each archived role with "last_ran") and "step_others" (per earlier step, the runs
#   that light no box: an archived role's, off the plan, or role not clear; never a box).
# The box shows only what goes now; "replaced" is only ever in a history entry.

HISTORY_MAX = 20             # history entries per box (the newest); "history_total" counts them all
LIVE_WINDOW_S = 2 * 3600     # with no step time, a run with no step in its name counts this long
GOING = ("working", "waiting")
_NO_BAR = {"bar": None, "bar_kind": None, "phases_done": None, "phases_total": None}
STATES4 = ("working", "waiting", "finished", "stopped", "idle", "unused")


def _new_round(out, agents, info, cur, unused):
    """M7 Step 9c (E): a new round of the current step. The loop roles are the team's roles below the top
    (never an outside helper, never a role the step does not use) with a run of a numbered round in this
    step. Once
    a run of round N (N of 2 or more, the highest round any loop role ran in this step) has started, each
    loop box with no run in round N that is not working or waiting now waits for its turn: its box gets
    "round_wait": N, and out["new_round"] is {"round": N, "waiting": [its names, in team order]} (None
    when no box waits). Nothing else on the box changes here; the page draws the waiting look.
    Round 5 (S3): a box waits only while round N is open (a run of a loop role in round N is working or
    waiting now) and only when its role is one that repeats (_repeat_roles, the plan's review loop, else
    the history); once no run of round N goes, no box waits and the boxes keep their finished look."""
    rounds, going = {}, {}
    for x in info.values():
        if x.get("role") and x.get("round") is not None and x.get("step") is not None and same_step(x["step"], cur):
            rounds.setdefault(x["role"], set()).add(x["round"])
            if (x.get("status") or ("",))[0] in GOING:
                going.setdefault(x["role"], set()).add(x["round"])
    inside = [a["name"] for a in agents if a.get("kind") != HELPER_KIND and a["name"] not in unused
              and a.get("reports_to") != TOP]
    repeat = _repeat_roles(info, agents, inside)
    loop = [n for n in inside if n in rounds]
    top = max((max(rounds[n]) for n in loop), default=0)
    open_round = any(top in going.get(n, ()) for n in loop)
    waiting = []
    for n in loop:
        box = out["boxes"][n]
        box["round_wait"] = None
        if (top >= 2 and open_round and n in repeat and top not in rounds[n]
                and box.get("state") not in GOING):
            box["round_wait"] = top
            waiting.append(n)
    out["new_round"] = {"round": top, "waiting": waiting} if waiting else None


def _role_word(said_role, agent_type):
    """M7 Step 9c (D): the role word of a run off the plan (the role its name says, else its agent type), as a
    node id holds it, or None."""
    w = str(said_role or agent_type or "").strip().lower()
    return re.sub(r"[^a-z0-9]+", "-", w).strip("-") or None


def _rec_ghost(rec):
    """A record with no start, no tool step, no name and no type (a lone stop line)."""
    return (not rec.get("starts") and not rec.get("steps") and not rec.get("description")
            and not rec.get("agent_type"))


def _rec_from_live(a, s):
    """A run record in server/runhistory.py's shape from a live-feed run, for a feed that was
    given no history (or a run the history does not have yet)."""
    ended = a.get("state") == "ended"
    cur = a.get("current") or {}
    tool = ({"tool": cur.get("tool"), "detail": cur.get("file"), "ts": a.get("last_event"), "outside": False}
            if cur.get("tool") else None)
    return {"agent": a.get("agent"), "session": s.get("session"), "project": s.get("project"),
            "description": a.get("description"), "agent_type": a.get("agent_type"),
            "parent": a.get("parent"), "depth": a.get("depth"), "workflow": a.get("workflow"),
            "first": a.get("since"), "last": a.get("last_event"),
            "starts": [a.get("since")] if a.get("started") is not False and a.get("since") else [],
            "hook": True, "stop": a.get("last_event") if ended else None,
            "stop_any": a.get("last_event") if ended else None, "steps": a.get("steps") or 0,
            "tool": tool, "models": [[a["model"], a.get("since")]] if a.get("model") else [],
            "edits": {}, "perm": None}


def _chat_from_live(s):
    """A chat record from a live-feed session (no history given)."""
    st, ts = s.get("state"), s.get("last_event")
    kind = {"waiting": "reply", "blocked": "permission_wait", "ended": "session_end"}.get(st, "tool")
    cur = s.get("current") or {}
    return {"session": s.get("session"), "project": s.get("project"), "first": s.get("since"), "last": ts,
            "main": {"kind": kind, "ts": ts}, "ended": ts if st == "ended" else None,
            "steps": s.get("steps") or 0,
            "tool": {"tool": cur.get("tool"), "detail": cur.get("file"), "ts": ts, "outside": False}
            if cur.get("tool") else None,
            "models": [[s["model"], s.get("since")]] if s.get("model") else [], "edits": {},
            "perm": ts if st == "blocked" else None, "reply": ts if st == "waiting" else None}


def _model_of(rec, first=False):
    """The run's engine as recorded: its first or last model entry (a full id when known)."""
    ms = [m for m, _ in rec.get("models") or [] if m]
    if not ms:
        return None
    return ms[0] if first else ms[-1]


def _named(model):
    return {"model": model, "model_name": model_names.screen_name(model), "model_kind": model_names.screen_kind(model)}


_OPEN = "9999-12-31T23:59:59Z"   # M7 Step 9c round 9b: the end of a run still going, later than any time


def _share(cands):
    """M7 Step 9c round 9 (docs/mockups/9c-bars/NOTE.md): the runs that share a box now, one entry each, with its
    number. cands: (start, end, tie, payload), end None while the run goes (open: later than any time), else
    until when the board showed it going (livestate.seen_until, round 9b SF-1: never its last line alone, which
    can come long before it stopped showing going). The share is the newest chain of runs that overlap in time
    (the one the runs going now are in): a run that ends while the others go stays in it, a new run joins it,
    and an end never moves back once a run stops going, so a run's number (its place in start order, "run 1" the
    first started) never changes while the box is shared. Returns the payloads with "n", in start order."""
    xs = sorted(cands, key=lambda c: (c[0] or c[1] or "", c[2]))
    chain, end = [], ""
    for c in xs:
        start = c[0] or c[1] or ""
        e = _OPEN if c[1] is None else c[1]
        if chain and start <= end:
            chain.append(c)
            end = max(end, e)
        else:
            chain, end = [c], max(e, start)
    return [dict(c[3], n=i + 1) for i, c in enumerate(chain)]


def _chat_time(ch, state, now_text, spans=None, pauses=None):
    """M7 Step 4b.1 (item H): a chat's time facts in a run's shape: how long it has gone (from its
    first line to now while it works or waits, else to its last line); no estimate (a chat has no
    usual total). M7 Step 4b.2 round 2 (item H): spans, the work spans of the chat's own runs
    (livestate.work_spans), count in its stretches too. M7 Step 4b.2.1 (PAUSED): pauses, the
    [from, to] spans of the pauses (to None for the one going now), are taken off its time."""
    ch = ch or {}
    end = now_text if state in GOING else (ch.get("ended") or ch.get("last"))
    s = livestate.seconds_between(ch.get("first"), end) if ch.get("first") and end else None
    worked = [[ch.get("first"), end, state in GOING]] if s is not None else []
    # 4b.1 round 2 (section 14.4): "main": a main session's time; a chat never finishes, so it has no
    # usual time and no time left (the page never says "no history yet" for it)
    out = {"running_s": int(round(s)) if s is not None else None, "left_s": None, "left_kind": None,
           "over_usual": False, "estimate": False, "usual_s": None, "usual_steps": None, "history": False,
           "main": True}
    # M7 Step 4b.2 (item H): a chat of 2 or more turns counts only the stretches it worked, like a woken
    # run ("worked 3 h 10 min in 14 stretches"), never "running 29 h" across a night of silence; round 2
    # (the owner's yes): its time also counts while any of its own runs work, as its working box shows
    w = livestate.chat_stretches(ch, state, now_text, spans)
    if w:
        out.update({"running_s": w["worked_s"], "stretches": w["stretches"], "worked_from": w["from"],
                    "worked_to": w["to"], "stretch_since": w["this_since"]})
        worked = w.get("spans") or worked
    if pauses and out["running_s"] is not None:
        out["running_s"] = max(0, out["running_s"] - livestate.paused_overlap(worked, pauses, now_text))
    return out


def _fam(model):
    from .runhistory import family
    return family(model)


def _same_or_none(a, b):
    return same_step(a, b) or (a is None and b is None)


def round_id(step, rnd, part=""):
    """M7 Step 10: a round's id, "<step> r<round><part>" ("8.3 r1", "9c r8b"), when step and round are
    known, else None. A step id never holds a space, so a round id is never taken for a step id."""
    if step is None or not isinstance(rnd, int) or isinstance(rnd, bool):
        return None
    return "%s r%d%s" % (step, rnd, part or "")


def continued(rec):
    """M7 Step 10: how many times a run was continued (woken again): its starts minus 1, never below 0."""
    starts = rec.get("starts")
    return max(0, len(starts) - 1) if isinstance(starts, list) else 0


def run_tokens(rec):
    """M7 Step 10c: the run's tokens so far (its newest stop line's reading), or None when no stop line carried one
    (a run from before Step 10c, or a transcript that could not be read): unknown, never 0."""
    at = [x for x in rec.get("tokens_at") or [] if isinstance(x, (list, tuple)) and len(x) == 2]
    return at[-1][1] if at else None


def stretch_tokens(rec):
    """M7 Step 10c: the tokens of each stretch the run worked (its first start, then each time it was continued), in
    order. A stretch's tokens: the run's tokens at its last stop line before the next start, less those at the end
    of the stretch before (a resumed run's transcript goes on in the same file). None for a stretch with no
    reading (a stop line from before Step 10c, or a stretch still going) and for the one after it."""
    starts = sorted(s for s in rec.get("starts") or [] if isinstance(s, str))
    at = [x for x in rec.get("tokens_at") or [] if isinstance(x, (list, tuple)) and len(x) == 2]
    out, prev = [], 0
    for i, s in enumerate(starts):
        nxt = starts[i + 1] if i + 1 < len(starts) else None
        inside = [t for ts, t in at if ts >= s and (nxt is None or ts < nxt)]
        end = inside[-1] if inside else None
        out.append(max(0, end - prev) if end is not None and prev is not None else None)
        prev = end
    return out


def cost_rising(rec):
    """M7 Step 10c (design section 4): a run continued 2 or more times whose tokens per stretch keep rising: every
    finished stretch is known and each costs more than the one before (at least two of them; the stretch still
    going is not judged). Anything unknown: False, never a guess."""
    if continued(rec) < 2:
        return False
    vals = stretch_tokens(rec)
    if vals and vals[-1] is None:
        vals = vals[:-1]
    if len(vals) < 2 or any(v is None for v in vals):
        return False
    return all(b > a for a, b in zip(vals, vals[1:]))


def _resets(rec, reason):
    """M7 Step 10c: when a usage limit resets, when its stop said so, else None."""
    h = rec.get("halt") if reason == "usage_limit" else None
    return h.get("resets") if isinstance(h, dict) else None


def _count(rec, key):
    from .runhistory import verdict_count
    return verdict_count(rec.get(key))


def _must(rec, verdict):
    """A verdict's must-fix count: 0 for a pass (a pass never carries one), the given count for a sent
    back (None when not given), None with no verdict."""
    if verdict == "pass":
        return 0
    return _count(rec, "verdict_must") if verdict == "sent_back" else None


def _reviews(x, roles, info):
    """The review facts of run x (an info entry) by each reviewer role (see _alive). "state":
    "in_review" while the reviewer's run works or waits, "pass" or "sent_back" once its verdict
    arrived, "reviewed" when it finished with no verdict (the page says "reviewed, at <time>"),
    "stopped" when it stopped without one. "next_round": the round a "sent_back" sends the work to.
    M7 Step 10: a review pairs with the delivery by time, never by an equal round number: the reviewer's
    runs of the same step that started at or after x started and before the reviewed role's next run of
    that step started (a run with no step: the reviewer's runs started after it). So a critic named
    round 4 that checks the builder's round 3 pairs with round 3. "build": x's round; "review_round":
    the reviewer's round; "round_id": the reviewer's "<step> r<round><part>"; "must" and "notes": the
    verdict's counts (None when not given, never a made-up 0; a pass's "must" is 0, since a pass never
    carries a must-fix). "next_round" after a sent back is the next whole round, also after a lettered
    part: a sent back on 8b sends the work to round 9 (a letter splits one round; the fixes are a new
    round, and the tool cannot know a part C is planned)."""
    out = []
    x_start = livestate.started(x["rec"]) or ""
    if x["step"] is not None:
        nexts = [livestate.started(z["rec"]) or "" for z in info.values()
                 if z["role"] == x["role"] and z is not x and same_step(z["step"], x["step"])
                 and (livestate.started(z["rec"]) or "") > x_start]
        until = min(nexts) if nexts else None
    for rv in roles:
        mine = [y for y in info.values() if y["role"] == rv]
        if x["step"] is not None:
            cands = [y for y in mine if same_step(y["step"], x["step"])
                     and (livestate.started(y["rec"]) or "") >= x_start
                     and (until is None or (livestate.started(y["rec"]) or "") < until)]
        else:
            cands = [y for y in mine if (livestate.started(y["rec"]) or "") >= x_start]
        if not cands:
            continue
        y = max(cands, key=lambda y: (livestate.started(y["rec"]) or "", str(y["agent"])))
        rec, st = y["rec"], y["status"][0]
        verdict = rec.get("verdict") if rec.get("verdict") in ("pass", "sent_back") else None
        if verdict:
            state = verdict
        elif st in GOING:
            state = "in_review"
        elif st == "finished":
            state = "reviewed"
        else:
            state = "stopped"
        nums = [r for r in (x["round"], y["round"]) if isinstance(r, int)]
        out.append({"reviewer": rv, "run": y["agent"], "round": x["round"], "build": x["round"],
                    "review_round": y["round"],
                    "round_id": round_id(y["step"], y["round"], y.get("part")) or y.get("loop_id"),
                    "state": state, "status": st,
                    "since": livestate.started(rec), "verdict": verdict,
                    "verdict_at": rec.get("verdict_ts") if verdict else None,
                    "must": _must(rec, verdict),
                    "notes": _count(rec, "verdict_notes") if verdict else None,
                    "reviewed_at": (rec.get("stop") if st == "finished" else rec.get("last") if st == "stopped" else None),
                    "next_round": max(nums) + 1 if verdict == "sent_back" and isinstance(x["round"], int) else None})
    return out


TREND_MAX = 6                # rounds the card's trend keeps (Step 10)


def _review_trend(info, agents, cur):
    """M7 Step 10: the must-fix count per round of the current step, in start order, the last TREND_MAX
    rounds: [{"round": 1, "part": "", "must": 14}, ...]. A round is its number and its letter ("part"),
    so 8, 8b and 8c are three rounds with their own counts. Reviewer roles are the team's agents with a
    "reviews" list. Per round, the newest run with a verdict of each reviewer role counts: a pass is 0, a
    sent back its "--must" count. A sent back with no count (an old verdict, or one sent with no numbers)
    makes the round's "must" None: an unknown count is never invented. A round with no verdict yet is
    left out. Start order: the earliest start of the round's counted reviewer runs."""
    if cur is None:
        return []
    roles = [a["name"] for a in agents if a.get("reviews")]
    per, first = {}, {}
    for rv in roles:
        best = {}
        for y in info.values():
            rnd = y["round"]
            if (y["role"] != rv or y.get("step_unclear") or not same_step(y["step"], cur)
                    or not isinstance(rnd, int) or isinstance(rnd, bool)):
                continue
            if y["rec"].get("verdict") not in ("pass", "sent_back"):
                continue
            full = (rnd, y.get("part") or "")
            key = (y["rec"].get("verdict_ts") or "", livestate.started(y["rec"]) or "", str(y["agent"]))
            if full not in best or key > best[full][0]:
                best[full] = (key, y["rec"])
        for full, (key, rec) in best.items():
            n = 0 if rec.get("verdict") == "pass" else _count(rec, "verdict_must")
            got = per.setdefault(full, {"round": full[0], "part": full[1], "must": 0})
            got["must"] = None if (n is None or got["must"] is None) else got["must"] + n
            first[full] = min(first.get(full, key[1]), key[1])
    return [per[f] for f in sorted(per, key=lambda f: (first[f], f))][-TREND_MAX:]


SUMMARY_MAX = 3              # round summaries the drawer keeps (Step 10d): the newest, then two older ones small
_NOTHING_WAITS = "Nothing right now"     # tools/now.py's "What waits for you" when nothing does
# livestate's wait words that ask the person something: a permission prompt or an open question. "reply" (a chat
# that ended its turn and waits for the next message) and "idle" ask nothing (Step 10d round 4b, B1).
ASK_WAITS = ("permission", "question")


def _round_summary(info, agents, cur, unused, boxes, now_md, since_set=None):
    """M7 Step 10d (plan: "one summary message to the person per round, when all its agents finish, with what she
    needs to do"; design section 7). The done rounds of the current step, newest round first, at most SUMMARY_MAX.

    A round is its number and its letter (8 and 8b apart), from the run names of the current step; only runs that
    started at or after the step was set (since_set, the team file's current_step_since) count, so an old run of
    the same name from before is never in its facts. A round is done when none of its runs works or waits, at
    least one finished, and one of these holds:
    - its review chain is whole: a reviewer of the team gave its verdict in it, and every role that reviews a
      reviewer with a verdict in it (the skeptic of the critic) finished a run in it too;
    - a later round of the step (a higher number, or a later letter of the same number) has started;
    - it is the step's newest round, a reviewer gave its verdict in it, and the supervisor's saved verdict
      (NOW.md's "Last verdict", a whole round number) names this step and its number and was written after
      every run of the round started (round 2 is the builder's fixes and one critic check, with no skeptic).
      A lettered part whose critic has not run yet is never closed by it.
    A role the step does not use and an outside helper are never waited for. Newest round first, so a done
    round is never dropped for an older one.

    Each: {"round", "part", "round_id", "step", "runs" (its runs), "minutes" (first start to last end), "ended",
    "checked_by" (reviewer roles with a verdict, team order), "current" (True for the step's newest round when
    no run of the step started after it ended), "todo"}. "todo" (the current one only, else []) holds only what
    asks the person something: {"kind": "now", "text"}, NOW.md's "What waits for you" when NOW.md names this
    step, was written since the round began, and something waits; {"kind": "needs", "box", "wait"}, a box
    waiting on a permission or a question (ASK_WAITS; a chat waiting for the next message is not an ask);
    {"kind": "signed_out", "box"}, a box Claude Code stopped on an expired sign-in. Empty: the page says
    "Nothing needs you"."""
    if cur is None:
        return []
    order = [a["name"] for a in agents]
    skip = set(unused) | {a["name"] for a in agents if a.get("kind") == HELPER_KIND}
    reviews = {a["name"]: [t for t in a.get("reviews") or []] for a in agents if a["name"] not in skip}
    rounds, starts = {}, []
    for x in info.values():
        r = x["round"]
        if (not x["role"] or x["role"] in skip or x.get("step_unclear") or not same_step(x["step"], cur)
                or not isinstance(r, int) or isinstance(r, bool)):
            continue
        began = livestate.started(x["rec"]) or ""
        if since_set and began < since_set:
            continue
        rounds.setdefault((r, x.get("part") or ""), []).append(x)
        starts.append(began)
    said, said_at = None, ""
    if isinstance(now_md, dict) and isinstance(now_md.get("verdict"), list) and len(now_md["verdict"]) == 2:
        if same_step(now_md["verdict"][0], cur):
            said, said_at = now_md["verdict"][1], now_md.get("at") or ""
    newest = max(rounds) if rounds else None
    done = []
    for key in sorted(rounds, reverse=True):
        rnd, part = key
        xs = rounds[key]
        if any(x["status"][0] in GOING for x in xs) or not any(x["status"][0] == "finished" for x in xs):
            continue
        judged = {x["role"] for x in xs if reviews.get(x["role"]) and x["rec"].get("verdict") in ("pass", "sent_back")}
        ran = {x["role"] for x in xs if x["status"][0] == "finished"}
        after = {b for b, ts in reviews.items() if any(a in ts for a in judged)}
        whole = bool(judged) and after <= ran
        first = min(livestate.started(x["rec"]) or "" for x in xs)
        last_start = max(livestate.started(x["rec"]) or "" for x in xs)
        saved = key == newest and bool(judged) and said == rnd and said_at >= last_start
        if not (whole or key != newest or saved):
            continue
        ended = max((x["rec"].get("stop") or x["rec"].get("last") or "") for x in xs)
        secs = livestate.seconds_between(first, ended) if first and ended else None
        done.append({"round": rnd, "part": part, "round_id": round_id(cur, rnd, part), "step": cur,
                     "runs": len(xs), "minutes": int(round(secs / 60.0)) if secs is not None else None,
                     "began": first, "ended": ended, "checked_by": [n for n in order if n in judged],
                     "current": key == newest, "todo": []})
        if len(done) == SUMMARY_MAX:
            break
    if done and done[0]["current"] and not any(s > done[0]["ended"] for s in starts):
        top = done[0]
        waits = (now_md or {}).get("waits") if isinstance(now_md, dict) else None
        if (waits and not waits.startswith(_NOTHING_WAITS) and (now_md.get("at") or "") >= top["began"]
                and same_step(step_id(now_md.get("step") or "") or now_md.get("step"), cur)):
            top["todo"].append({"kind": "now", "text": waits})
        for n in order:
            bx = boxes.get(n) or {}
            if bx.get("state") == "waiting" and bx.get("wait") in ASK_WAITS:
                top["todo"].append({"kind": "needs", "box": n, "wait": bx.get("wait")})
            elif bx.get("state") == "stopped" and bx.get("reason") == "signed_out":
                top["todo"].append({"kind": "signed_out", "box": n})
    elif done:
        done[0]["current"] = False
    for d in done:
        d.pop("began", None)
    return done


# The step's round count for the time-left estimate. Not a stop: by the ladder (2026-11-20) a
# round 2 that fails goes to the supervisor's diagnosis and a round 3, then a rollback and a rebuild with
# its own two rounds; only a failed rebuild goes to the person. So rounds past 3 happen without anyone's yes.
ROUNDS_MAX = 3


def _step_time(info, agents, cur, unused, usual_time, in_step):
    """M7 Step 4b.1 (item H): the time left for the step's loop (builder, then critic, then
    skeptic, each round), an estimate made again from the facts on every update, so it changes
    each time a run finishes. "round": the round going now (the highest round a loop role's run of
    this step names; 1 when none ran); per loop role of this step, this round's part: 0 when its run
    of this round finished, its own time left while it goes, else its usual time on this project;
    "round_left_s": the sum (None when a part has no history yet, never a made-up number);
    "rounds_after": the rounds still possible after this one (ROUNDS_MAX in all); "all_left_s":
    this round plus every round still possible, each at the loop's usual times; "no_history": the
    loop roles whose part cannot be estimated because they have no finished run on this project;
    "over_usual" (4b.1 round 2, item 1): the loop roles going now past their usual time (they have
    history, so they are never in "no_history"; their time left is not known, so the round has no
    estimate). "repeat" (round 2, item 3, the owner's yes): the roles that run again in every round, so
    "if it is sent back" counts only them."""
    # Roles are never fixed (2026-11-01): the loop is every role this step uses below the top
    # (any names, any number), in the team file's order, never a fixed list of role words
    loop = [a["name"] for a in agents if a["name"] not in unused and a.get("reports_to") != TOP]
    if not loop:
        return None
    repeat = _repeat_roles(info, agents, loop)
    mine = {n: [x for x in info.values() if x["role"] == n and in_step(x)] for n in loop}
    rounds = [x["round"] or 1 for xs in mine.values() for x in xs]
    rnd = max(rounds) if rounds else 1
    parts, missing, over = [], [], []
    for n in loop:
        # a role that repeats counts this round's runs; one that runs once (the designer of this
        # project) counts its runs of the whole step: once finished, it is done for the step
        xs = [x for x in mine[n] if (x["round"] or 1) == rnd] if n in repeat or not mine[n] else mine[n]
        go = [x for x in xs if x["status"][0] in GOING]
        if any(x["status"][0] == "finished" for x in xs):
            part = {"role": n, "status": "finished", "left_s": 0, "left_kind": "done"}
        elif go:
            t = max(go, key=lambda x: livestate.started(x["rec"]) or "")["time"]
            part = {"role": n, "status": "going", "left_s": t["left_s"], "left_kind": t["left_kind"],
                    "over_usual": t["over_usual"]}
        else:
            part = {"role": n, "status": "to_come", "left_s": usual_time.get(n),
                    "left_kind": "usual_time" if usual_time.get(n) is not None else None}
        if part["left_s"] is None and part["status"] != "finished":
            # past its usual time: it has history, the board only cannot say how long is left
            if part.get("over_usual") and usual_time.get(n) is not None:
                over.append(n)
            else:
                missing.append(n)
        parts.append(part)
    round_left = None if (missing or over) else sum(p["left_s"] for p in parts)
    after = max(0, ROUNDS_MAX - rnd)
    per_round = [usual_time.get(n) for n in loop if n in repeat]
    if round_left is None or not per_round or (after and any(v is None for v in per_round)):
        all_left = None
    else:
        all_left = round_left + after * sum(per_round)
    no_hist = missing + [n for n in loop if after and n in repeat and usual_time.get(n) is None and n not in missing]
    return {"round": rnd, "rounds_max": ROUNDS_MAX, "rounds_after": after, "loop": parts,
            "round_left_s": round_left, "all_left_s": all_left, "no_history": no_hist, "over_usual": over,
            "repeat": [n for n in loop if n in repeat], "estimate": True}


def _repeat_roles(info, agents, loop):
    """M7 Step 4b.1 round 2 (item 3, the owner's yes 2026-11-01): the roles of the loop that run again
    each round, never a fixed list and never the whole team. From the plan first: the team file's
    review loop (a role another role reviews, and every role that reviews one), since a review is
    what sends a round back. A team file with no review link: from the run history, the roles with
    a run in round 2 or later of any step."""
    inside = set(loop)
    plan = set()
    for a in agents:
        for target in a.get("reviews") or []:
            if a["name"] in inside and target in inside:
                plan.add(a["name"])
                plan.add(target)
    if plan:
        return plan
    return {x["role"] for x in info.values()
            if x["role"] in inside and isinstance(x["round"], int) and x["round"] >= 2}


def _earlier_run(x, cur, since_set, order):
    """M7 Step 8: True for a run of an earlier step than the board's: its step is read, is not the
    current one, and it started before the current step was set (a team file with no step time: its
    step comes before the current one in the plan's order). A run of another step started after the
    step was set, or one still working or waiting, is no history: it keeps the mismatch flag."""
    if x["step_unclear"] or x["step"] is None or same_step(x["step"], cur):
        return False
    # a run of another step still going is the mismatch of today, never history
    if (x.get("status") or ("",))[0] in GOING:
        return False
    if since_set:
        return (livestate.started(x["rec"]) or "") < since_set
    s, c = str(x["step"]).lower(), str(cur or "").lower()
    return s in order and c in order and order.index(s) < order.index(c)


def _earlier(mine, rows, cur, since_set, plan):
    """M7 Step 8: (earlier_steps, step_history) of one box. mine: the role's runs (info entries);
    rows: its history rows (every one, not cut). earlier_steps: per earlier step, newest first, its
    step id, runs, rounds (the highest round named, else the run count), finished and stopped runs,
    all_finished, the engine of its newest run and its newest start, the round and status of that newest
    run (last_round, last_status), the rounds run more than once (rerun) and "rows", its own history rows
    newest first (at most HISTORY_MAX; the counts come from all its runs). step_history: the newest
    earlier step's entry; None when the role has no earlier step."""
    order = list(plan.keys()) if isinstance(plan, dict) else []
    steps = {}
    for x in mine:
        if not _earlier_run(x, cur, since_set, order):
            continue
        key = str(x["step"]).lower()
        s = steps.setdefault(key, {"step": x["step"], "runs": 0, "rounds": None, "finished": 0, "stopped": 0,
                                   "last": "", "engine": None, "last_round": None, "last_status": None,
                                   "_agents": set(), "_per_round": {}})
        s["runs"] += 1
        s["_agents"].add(x["agent"])
        if isinstance(x["round"], int) and (s["rounds"] is None or x["round"] > s["rounds"]):
            s["rounds"] = x["round"]
        if isinstance(x["round"], int):
            s["_per_round"][x["round"]] = s["_per_round"].get(x["round"], 0) + 1
        if x["status"][0] == "finished":
            s["finished"] += 1
        elif x["status"][0] == "stopped":
            s["stopped"] += 1
        began = livestate.started(x["rec"]) or ""
        if began >= s["last"]:
            s["last"] = began
            m = _model_of(x["rec"])
            s["engine"] = model_names.screen_name(m) if m else None
            # round 2 (S3): the tab's mark and words follow the step's newest run of this role
            s["last_round"] = x["round"] if isinstance(x["round"], int) else None
            s["last_status"] = x["status"][0]
    out = sorted(steps.values(), key=lambda s: s["last"], reverse=True)
    first = None
    for s in out:
        if s["rounds"] is None:
            s["rounds"] = s["runs"]
        s["all_finished"] = s["finished"] == s["runs"]
        s["last"] = s["last"] or None
        # round 2 (S3): the rounds run more than once ("round 2 was run again")
        s["rerun"] = sorted(r for r, n in s["_per_round"].items() if n > 1)
        # round 2 (S2): every earlier step keeps its own rows (newest first, at most HISTORY_MAX); its
        # counts above come from all its runs
        ids_ = s["_agents"]
        s["rows"] = [r for r in rows if r.get("kind") == "run" and r.get("agent") in ids_][:HISTORY_MAX]
    if out:
        first = {k: v for k, v in out[0].items() if not k.startswith("_")}
    return [{k: v for k, v in s.items() if not k.startswith("_")} for s in out], first


def _run_row(x, now):
    """One run's history row (a box's history, an earlier step's rows, the step picker's rows): its name, step, round,
    state, times, engine, bar, verdict and counts, tokens and the files it edited. x: the run's info entry."""
    rec = x["rec"]
    row = {"kind": "run", "agent": x["agent"], "session": rec.get("session"),
           "name": rec.get("description") or rec.get("agent_type") or "sub-agent",
           "step": x["step"], "round": x["round"], "status": x["status"][0], "reason": x["status"][1],
           "wait": x["status"][2], "started": livestate.started(rec), "last": rec.get("last"),
           "stopped_at": rec.get("stop") if x["status"][0] == "finished" else
           (rec.get("last") if x["status"][0] == "stopped" else None),
           "steps": rec.get("steps") or 0, "switch": x["switch"],
           # round 3 (16d): the facts of the history's line 1 and its facts line
           "bg_since": livestate.bg_wait(rec, now) if x["status"][2] == "bg" else None,
           "bg_tests": bool(rec.get("bg_tests")) if x["status"][2] == "bg" else False,
           "bg_work": livestate.work_fact(rec, now),
           "perm": rec.get("perm") if x["status"][0] == "waiting" or x["status"][1] == "perm_unanswered" else None,
           "replaced_by": x.get("replaced_by"),
           # M7 Step 9b round 2 (S3): a name whose step cannot be read never counts for a step's chart
           "step_unclear": bool(x["step_unclear"])}
    row.update(_named(_model_of(rec)))
    row.update(x["bar"])
    row["time"] = x["time"]
    # M7 Step 4b.1: a reviewer run's own verdict (a fixed word, or None)
    row["verdict"] = rec.get("verdict") if rec.get("verdict") in ("pass", "sent_back") else None
    # M7 Step 10: its counts (a pass's must is 0; else None when not given), its round id, and how
    # often it was continued
    row["verdict_must"] = _must(rec, row["verdict"])
    row["verdict_notes"] = _count(rec, "verdict_notes") if row["verdict"] else None
    row["round_id"] = round_id(x["step"], x["round"], x.get("part")) or x.get("loop_id")
    row["continued"] = continued(rec)
    # M7 Step 10c: its tokens (None: unknown, a row from before), per stretch, rising, a usage limit's reset
    row["tokens"] = run_tokens(rec)
    row["stretch_tokens"] = stretch_tokens(rec)
    row["cost_rising"] = cost_rising(rec)
    row["resets"] = _resets(rec, row["reason"])
    # M7 Step 12 (designer r4, "Where what it did comes from"): the files this run edited inside the
    # project, as the run record keeps them (at most runhistory.EDITS_MAX), sorted; the List counts them by
    # kind and fills its "what it did" line from them. Facts only, never a file's text.
    row["edits"] = sorted(f for f in (rec.get("edits") or {}) if isinstance(f, str) and f)
    return row


def _shelf_roles(shelf):
    """The archived roles of the team view (teams.archived_row), each a dict with a name."""
    return [a for a in shelf or [] if isinstance(a, dict) and a.get("name")]


def _archived_of(x, names, plan_ids):
    """M7 Step 12 part D (round 12): the archived role a run is, or None. Only a run that lights no box and whose role
    is clear on the map (no two live boxes share its role word), and whose name says that archived role's own name
    ("researcher-old: 1 round 1"). A run named by a role word or by its agent type alone is a run off the plan, drawn
    as the map draws one, never an archived role's. names: each archived role's name, lower case, to its name."""
    if x["role"] is not None or x["how"] != "none":
        return None
    p = parse_name(x["rec"].get("description"), plan_ids)
    if not p:
        return None
    words = [p["role"]]
    if p["form"] == "old" and p["role"] in OLD_WORDS:
        words.insert(0, OLD_WORDS[p["role"]])
    for w in words:
        if w in names:
            return names[w]
    return None


def _archived_roles(shelf, info, plan):
    """M7 Step 12 part D: the team view's archived roles (teams.archived_row) for the panel's Archived roles row, each
    with "last_ran": {"step", "at"} from the project's run history (its newest run: the step its name gives, None when
    it gives none, and its start), or None when no run of it is known. A run counts for an archived role only by its
    own name (_archived_of), never a guess."""
    roles = _shelf_roles(shelf)
    if not roles:
        return []
    names = {str(a["name"]).lower(): a["name"] for a in roles}
    newest = {}
    for x in info.values():
        who = _archived_of(x, names, plan.keys())
        if not who:
            continue
        at = livestate.started(x["rec"]) or x["rec"].get("last") or ""
        if who not in newest or at > newest[who][0]:
            newest[who] = (at, x["step"])
    return [dict(a, last_ran={"step": newest[a["name"]][1], "at": newest[a["name"]][0] or None} if a["name"] in newest else None)
            for a in roles]


def _step_others(info, shelf, cur, since_set, plan, now):
    """M7 Step 12 part D (round 12): the List's step picker shows ALL the runs of an earlier step. The boxes' own
    earlier_steps hold the runs of today's roles; this gives the rest: per earlier step (_earlier_run), the runs that
    light no box, in groups, each {"step", "name", "kind", "role", "engine", "runs", "last_status", "last", "rows"}.
    kind "archived": an archived role's runs (_archived_of; name and role from the team file's archived list);
    "off_plan": runs off the plan, one group per role word as the map draws them (name: the word, else "sub-agent";
    role: the newest run's agent type); "unclear": runs whose role is not clear (two live boxes share the word).
    rows: the group's history rows (_run_row), newest first, at most HISTORY_MAX; runs counts all. Newest group first.
    Never a box: an archived role never reaches the map."""
    order = list(plan.keys()) if isinstance(plan, dict) else []
    roles = _shelf_roles(shelf)
    names = {str(a["name"]).lower(): a["name"] for a in roles}
    role_of = {a["name"]: a.get("role") for a in roles}
    groups = {}
    for x in info.values():
        if x["role"] is not None or not _earlier_run(x, cur, since_set, order):
            continue
        who = _archived_of(x, names, plan.keys())
        if who:
            kind, name = "archived", who
        else:
            kind = "unclear" if x["how"] == "unclear" else "off_plan"
            name = _role_word(x["said"], x["rec"].get("agent_type")) or "sub-agent"
        g = groups.setdefault((str(x["step"]).lower(), kind, name), {"step": x["step"], "name": name, "kind": kind,
                                                                      "role": role_of.get(who) if who else None,
                                                                      "_runs": []})
        g["_runs"].append(x)
    out = []
    for g in groups.values():
        rs = sorted(g.pop("_runs"), key=lambda x: (livestate.started(x["rec"]) or "", str(x["agent"])), reverse=True)
        top = rs[0]
        m = _model_of(top["rec"])
        g["engine"] = model_names.screen_name(m) if m else None
        if g["kind"] != "archived":
            g["role"] = top["rec"].get("agent_type") or None
        g["runs"] = len(rs)
        g["last_status"] = top["status"][0]
        g["last"] = livestate.started(top["rec"]) or None
        g["rows"] = [_run_row(x, now) for x in rs[:HISTORY_MAX]]
        out.append(g)
    out.sort(key=lambda g: g["last"] or "", reverse=True)
    return out


def _alive(out, view, agents, sessions, hist, now, tests, boss_of, plan, now_md=None):
    cur = out["current_step_id"]
    since_set = view.get("current_step_since")
    unused = set(view.get("unused") or [])
    live = {s.get("session"): s for s in sessions}
    # M7 Step 4b.2.1 (PAUSED, 2026-11-04): the pause going now (tools/pause.py wrote it into the
    # team file) and the past pauses, as [from, to] spans (to None for the one going now)
    paused_now = view.get("paused") if isinstance(view.get("paused"), dict) and view["paused"].get("since") else None
    pause_spans = [[p.get("from"), p.get("to")] for p in (view.get("pauses") or [])
                   if isinstance(p, dict) and p.get("from") and p.get("to")]
    if paused_now:
        pause_spans.append([paused_now["since"], None])
    out["paused"] = {"since": paused_now["since"], "reason": paused_now.get("reason") or ""} if paused_now else None
    recs = dict(hist.get("runs") or {})
    for s in sessions:
        for a in s.get("agents") or []:
            if a.get("agent") and a["agent"] not in recs:
                recs[a["agent"]] = _rec_from_live(a, s)
    chats_h = dict(hist.get("chats") or {})
    for s in sessions:
        if s.get("session") not in chats_h:
            chats_h[s.get("session")] = _chat_from_live(s)

    def chat_ended(sid):
        s = live.get(sid)
        if s and s.get("state") == "ended":
            return s.get("last_event")
        return (chats_h.get(sid) or {}).get("ended")

    # every run of the project, matched to a role, never a guess
    info = {}
    for aid, rec in recs.items():
        if not isinstance(rec, dict) or _rec_ghost(rec):
            continue
        role, how, p, could = _match(rec, agents, plan.keys())
        info[aid] = {"rec": rec, "agent": aid, "role": role, "how": how, "step": p["step"] if p else None,
                     "round": p["round"] if p else None, "said": p["role"] if p else None,
                     "part": round_part(rec.get("description"), plan.keys()),
                     "step_unclear": step_unclear(rec.get("description"), plan.keys()), "switch": None,
                     "loop_id": None}
    # M7 Step 10d (item 4): a round outside a step gets its own round id ("fix loop r2"), never a step's
    lps = [(aid, livestate.started(x["rec"]), loop_round(x["rec"].get("description"), plan.keys())) for aid, x in info.items()]
    for aid, rid in loop_ids([e for e in lps if e[2]]).items():
        info[aid]["loop_id"] = rid
    # M7 Step 12 part D: the archived roles, each with when it last ran and in which step (read only, never on the map)
    out["archived"] = _archived_roles(view.get("archived"), info, plan)

    # statuses: runs of one role (else of one run name) in start order; a run with no stop line is
    # "replaced" when a newer one started after its last sign of life
    # Replaced only by a newer run with the same run name: the same role, step and round
    # (supervisor's rule, 2026-10-30): a later round is never a replacement. A run whose name has no
    # step is the same run name only when its words are the same.
    # M7 Step 4b round 2: and only in the same chat (as Who is awake groups them): two chats that
    # each run "builder: 4a round 2" are two runs at once, never one replacing the other.
    now_text = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    names = {}
    for x in info.values():
        rec = x["rec"]
        if x["role"]:
            what = str(x["step"]).lower() if x["step"] is not None else " ".join(str(rec.get("description") or "").lower().split())
            key = ("role", rec.get("session"), x["role"], what, x["round"])
        else:
            key = ("name", rec.get("session"), rec.get("description") or rec.get("agent_type") or x["agent"])
        names.setdefault(key, []).append(x)
    for xs in names.values():
        xs.sort(key=lambda x: (livestate.started(x["rec"]) or "", str(x["agent"])))
        for i, x in enumerate(xs):
            last = x["rec"].get("last") or ""
            y = next((y for y in xs[i + 1:] if (livestate.started(y["rec"]) or "") >= last), None)
            newer = livestate.started(y["rec"]) if y else None
            x["status"] = livestate.run_status(x["rec"], now, newer, chat_ended(x["rec"].get("session")))
            # round 3 (16d): "replaced by round 2 at 10:07": the run that took its place
            x["replaced_by"] = [y["agent"], newer] if y and x["status"][1] == "replaced" else None
            # M7 Step 9c round 9b (SF-1): until when the board showed it going (a shared box's run numbers)
            x["seen"] = livestate.seen_until(x["rec"], x["status"], now_text, newer, chat_ended(x["rec"].get("session")))
    groups = {}
    for x in info.values():
        rec = x["rec"]
        key = ("role", x["role"]) if x["role"] else ("name", rec.get("description") or rec.get("agent_type") or x["agent"])
        groups.setdefault(key, []).append(x)
    for xs in groups.values():
        xs.sort(key=lambda x: (livestate.started(x["rec"]) or "", str(x["agent"])))
        prev = None
        for x in xs:
            # the engine switch: "started on Opus 5.5, switched to Fable 5.1 at <time>", between runs
            # of one role in one step, or inside one run
            ms = [m for m, _ in x["rec"].get("models") or []]
            if prev is not None and _same_or_none(prev["step"], x["step"]):
                a, b = _model_of(prev["rec"]), _model_of(x["rec"], first=True)
                if a and b and _fam(a) != _fam(b):
                    x["switch"] = {"from_model": a, "from_name": model_names.screen_name(a), "to_model": b,
                                   "to_name": model_names.screen_name(b), "at": livestate.started(x["rec"]),
                                   "from_agent": prev["agent"]}
            if x["switch"] is None and len(ms) >= 2:
                a, b = ms[-2], ms[-1]
                at = (x["rec"].get("models") or [])[-1][1]
                x["switch"] = {"from_model": a, "from_name": model_names.screen_name(a), "to_model": b,
                               "to_name": model_names.screen_name(b), "at": at, "from_agent": None}
            prev = x

    # the bar (M7 Step 4b, 2026-10-30): the phase marker, else steps against the role's usual
    # total (the median steps of its finished runs on this project), else none
    usual = {}
    for x in info.values():
        if x["role"] and x["status"][0] == "finished" and x["rec"].get("steps"):
            usual.setdefault(x["role"], []).append(x["rec"]["steps"])
    usual = {k: livestate.median(v) for k, v in usual.items()}
    for x in info.values():
        b = livestate.bar(x["rec"], x["status"][0], usual.get(x["role"]) if x["role"] else None)
        x["bar"] = {"bar": b[0], "bar_kind": b[1], "phases_done": b[2], "phases_total": b[3]}

    # M7 Step 4b.1 (item H, docs/M7-PLAN.md "Time estimates per agent and per step"): per run, the
    # time it has run (exact, from its first start to its stop, or to now while it goes); per role on
    # this project, its usual time and its usual step count (the medians of its finished runs;
    # None: no history yet); per run going now, the time left from its own pace (an estimate).
    for x in info.values():
        rec, st = x["rec"], x["status"][0]
        end = now_text if st in GOING else (rec.get("stop") if st == "finished" else rec.get("last"))
        s = livestate.seconds_between(livestate.started(rec), end) if end else None
        x["ran_s"] = int(round(s)) if s is not None else None
        # 4b.1 round 2 (item 4, the owner's yes): a woken run counts only the stretches it worked, and
        # the usual times below are built from those
        x["worked"] = livestate.stretches(rec, st, now_text)
        if x["worked"]:
            x["ran_s"] = x["worked"]["worked_s"]
        # M7 Step 4b.2 round 2 (item H): when it worked, for its chat's time
        x["spans"] = livestate.work_spans(rec, st, now_text)
        # M7 Step 4b.2.1 (PAUSED): paused time is not counted as worked time
        if pause_spans and x["ran_s"] is not None:
            x["ran_s"] = max(0, x["ran_s"] - livestate.paused_overlap(x["spans"], pause_spans, now_text))
    usual_time, usual_n = {}, {}
    for x in info.values():
        if x["role"] and x["status"][0] == "finished" and x["ran_s"] is not None:
            usual_time.setdefault(x["role"], []).append(x["ran_s"])
    usual_n = {k: len(v) for k, v in usual_time.items()}
    usual_time = {k: int(round(livestate.median(v))) for k, v in usual_time.items()}
    for x in info.values():
        role = x["role"]
        left, kind, over = livestate.time_left(x["rec"], x["status"][0], x["ran_s"],
                                               usual.get(role) if role else None, usual_time.get(role) if role else None)
        x["time"] = {"running_s": x["ran_s"], "left_s": left, "left_kind": kind, "over_usual": over,
                     "estimate": kind not in (None, "done"),
                     "usual_s": usual_time.get(role) if role else None,
                     "usual_steps": usual.get(role) if role else None,
                     "history": bool(role and usual_n.get(role))}
        if x["worked"]:
            # only for a run of 2 or more stretches ("worked 1 h 12 min in 3 stretches", 14.2)
            w = x["worked"]
            x["time"].update({"stretches": w["stretches"], "worked_from": w["from"], "worked_to": w["to"],
                              "stretch_since": w["this_since"]})

    by_session = {}
    for x in info.values():
        by_session.setdefault(x["rec"].get("session"), []).append(x)

    def run_spans(sid):
        """M7 Step 4b.2 round 2 (item H): the work spans of the chat's own runs."""
        return [sp for x in by_session.get(sid, []) for sp in x.get("spans") or []]

    def chat_facts(sid):
        ch = chats_h.get(sid)
        xs = by_session.get(sid, [])
        raw, raw_wait = livestate.chat_state(ch, [x["status"] for x in xs], now, (live.get(sid) or {}).get("state"),
                                             run_by={x["agent"]: x["status"] for x in xs})
        # The owner's correction (2026-10-31): a quiet chat is "quiet" ("not doing anything since"),
        # never "waiting" on them; the stall facts still read the chat's own wait
        st, wait = livestate.feed_state(raw, raw_wait)
        return {"chat_state": st, "wait": wait,
                # M7 Step 4b.1 (item B): when its open wait on the owner began
                "wait_at": livestate.chat_wait_at(ch, {x["agent"]: x["status"] for x in xs}) if st == "waiting" else None,
                # 4b.1 (item B): its last own tool step, whatever its state (a fact; the page picks
                # where it shows)
                "last_step": livestate.doing((ch or {}).get("tool")),
                "quiet_since": ((ch or {}).get("last") or (live.get(sid) or {}).get("last_event")) if st == "quiet" else None,
                # round 3 (item 1): the chat's own wait on its background command
                "bg_since": livestate.bg_wait(ch, now, "bg_reply") if wait == "bg" else None,
                "bg_tests": bool((ch or {}).get("bg_tests")) if wait == "bg" else False,
                # M7 Step 8.7: its own work through the run wrapper (what, since, count, result)
                "bg_work": livestate.work_fact(ch, now),
                "stall": livestate.stall(ch, [(x["rec"], x["status"]) for x in xs], raw, raw_wait, now),
                # round 4 (item 2): a working chat keeps its last tool step ("last step Bash, at 15:39")
                "doing": livestate.chat_doing(ch, st),
                "steps_total": (ch or {}).get("steps") or 0, "engine": _named(_model_of(ch or {})),
                # M7 Step 4b.2.1 (PAUSED): whether the chat is asking (a permission prompt or a question is
                # open: "waiting on you" stays), whether it ended its turn (its last main line is its reply),
                # and whether it is really open: in the live window and not ended (what the board knows of
                # open chats, 4b.2; never a guess)
                "asking": livestate.chat_perm_pending(ch, {x["agent"]: x["status"] for x in xs}),
                # M7 Step 12 part B (#13): the command its own open permission prompt waits on (server/asks.py)
                "ask": (ch or {}).get("perm_ask") if wait == "permission" else None,
                "turn_ended": ((ch or {}).get("main") or {}).get("kind") == "reply",
                "open": sid in live and (live.get(sid) or {}).get("state") != "ended" and not (ch or {}).get("ended")}

    def in_step(x):
        """A run that counts for the current step's box when it is not going any more."""
        if x["step_unclear"]:
            return False
        if x["step"] is not None:
            return same_step(x["step"], cur)
        st = livestate.started(x["rec"]) or ""
        if since_set:
            return st >= since_set
        return livestate.age(now, x["rec"].get("last")) <= LIVE_WINDOW_S

    def chat_in_step(sid):
        ch = chats_h.get(sid) or {}
        if sid in live:
            return True
        if since_set:
            return (ch.get("last") or "") >= since_set
        return livestate.age(now, ch.get("last")) <= LIVE_WINDOW_S

    def share_run(x, usual_steps):
        # M7 Step 9c round 9: one run of a shared box for _share: when it started, until when the board showed it
        # going (None while it goes; round 9b SF-1), and what its row on the map needs (its state, its wait, its
        # bar, its steps)
        rec, st = x["rec"], x["status"][0]
        start = livestate.started(rec)
        end = None if st in GOING else (x["seen"] or start or "")
        return (start, end, str(x["agent"]),
                dict(x["bar"], kind="run", agent=x["agent"], session=rec.get("session"), status=st, wait=x["status"][2],
                     steps_total=rec.get("steps") or 0, usual_steps=usual_steps,
                     # M7 Step 10d (carry-over 8): how often it was continued and whether its cost keeps rising, for
                     # a box's or an off-plan node's run row alike
                     continued=continued(rec), cost_rising=cost_rising(rec)))

    # runs, nodes and chats of the live window get their 4b facts
    for r in out["runs"]:
        x = info.get(r["agent"])
        st = x["status"] if x else ("working", None, None)
        r["status"], r["reason"], r["wait"] = st
        r["bg_since"] = livestate.bg_wait(x["rec"], now) if x and st[2] == "bg" else None
        r["bg_tests"] = bool(x["rec"].get("bg_tests")) if x and st[2] == "bg" else False
        r["bg_work"] = livestate.work_fact(x["rec"], now) if x else None
        r["doing"] = livestate.doing(x["rec"].get("tool")) if x and st[0] in GOING else None
        r["steps_total"] = max(r.get("steps") or 0, (x["rec"].get("steps") or 0) if x else 0)
        r["off_plan"] = None
        r.update(x["bar"] if x else _NO_BAR)
        r["time"] = x["time"] if x else None
    in_nodes = {a for m in out["nodes"] for a in m.get("agents") or []}
    for n in out["nodes"]:
        x = info.get(n["agent"])
        st = x["status"] if x else ("working", None, None)
        n["status"], n["reason"], n["wait"] = st
        n["bg_since"] = livestate.bg_wait(x["rec"], now) if x and st[2] == "bg" else None
        n["bg_tests"] = bool(x["rec"].get("bg_tests")) if x and st[2] == "bg" else False
        n["bg_work"] = livestate.work_fact(x["rec"], now) if x else None
        n["doing"] = livestate.doing(x["rec"].get("tool")) if x and st[0] in GOING else None
        n["steps_total"] = max(n.get("steps") or 0, (x["rec"].get("steps") or 0) if x else 0)
        n.update(x["bar"] if x else _NO_BAR)
        n["time"] = x["time"] if x else None
        # M7 Step 12 part B: the command its permission prompt waits on (#13), its last line in the log (#15)
        n["wait_ask"] = x["rec"].get("perm_ask") if x and st[0] == "waiting" and st[2] == "permission" else None
        n["last_seen"] = x["rec"].get("last") if x else None
        # M7 Step 10d (carry-over 8): an off-plan run's box carries its continued count, as a role's box does
        n["continued"] = continued(x["rec"]) if x else 0
        n["cost_rising"] = cost_rising(x["rec"]) if x else False
        # 9c (D): the runs of the node going at once follow the 4b run status, as a box's do
        n["now_runs"] = [i for i in n.get("now_runs") or []
                         if info.get(i.get("agent")) is None or info[i["agent"]]["status"][0] in GOING]
        n["working"] = len(n["now_runs"])
        # M7 Step 9c round 9: the node's share, as a box's (below); a run going with no 4b facts yet counts as
        # working from its first line, with no bar. Round 9b (SF-1): a run of the node that left the live window
        # (its chat, its role word, never lighting a role or in another node) stays in it, so no number moves
        if n["working"] >= 2:
            mine_n = [a for a in n.get("agents") or [] if info.get(a) is not None]
            sids_n = {info[a]["rec"].get("session") for a in mine_n} | {i.get("session") for i in n["now_runs"]}
            word = str(n["id"])[len("live-role-"):].split("--")[0] if str(n["id"]).startswith("live-role-") else None
            mine_n += [x["agent"] for x in info.values()
                       if word and x["agent"] not in in_nodes and not x["role"] and x["how"] != "unclear"
                       and x["rec"].get("session") in sids_n and _role_word(x["said"], x["rec"].get("agent_type")) == word]
            cands = [share_run(info[a], None) for a in mine_n]
            cands += [(i.get("since"), None, str(i.get("agent")),
                       dict(_NO_BAR, kind="run", agent=i.get("agent"), session=i.get("session"), status="working",
                            wait=None, steps_total=0, usual_steps=None))
                      for i in n["now_runs"] if info.get(i.get("agent")) is None]
            n["share"] = _share(cands)
        else:
            n["share"] = []
    # "started": when the chat really started (its first line in the history; "since" is its first
    # line in the 2 hour window). Two chats started in the same minute are told apart to the second.
    for c in out["chats"]:
        c["started"] = livestate.earlier((chats_h.get(c["session"]) or {}).get("first"), c.get("since"))
    minutes = {}
    for c in out["chats"]:
        minutes.setdefault(str(c.get("started") or "")[:16], []).append(c["session"])
    chat_info = {}
    for c in out["chats"]:
        f = chat_facts(c["session"])
        chat_info[c["session"]] = f
        c.update(f)
        c["same_minute"] = bool(c.get("started")) and len(minutes.get(str(c.get("started"))[:16], [])) > 1
        c["off_plan"] = []

    # which sessions light which box: the live chats' own boxes, and past the window the top role
    # above each run's role
    lit = {}
    for c in out["chats"]:
        for b in c["boxes"]:
            lit.setdefault(b, [])
            if c["session"] not in lit[b]:
                lit[b].append(c["session"])
    for x in info.values():
        b = boss_of(x["role"]) if x["role"] else None
        sid = x["rec"].get("session")
        if b and sid not in live:
            lit.setdefault(b, [])
            if sid not in lit[b]:
                lit[b].append(sid)

    warnings = {"stall": [], "off_plan": [], "same_file": [], "tests_dropped": None, "perm_unanswered": []}
    warn = {}
    keeps = {}

    def flag(box, code):
        if box:
            warn.setdefault(box, [])
            if code not in warn[box]:
                warn[box].append(code)

    # boxes
    for a in agents:
        n = a["name"]
        box = out["boxes"][n]
        mine = sorted((x for x in info.values() if x["role"] == n),
                      key=lambda x: (livestate.started(x["rec"]) or "", str(x["agent"])), reverse=True)
        sids = [sid for sid in lit.get(n, []) if chat_in_step(sid)]
        cf = {sid: (chat_info.get(sid) or chat_facts(sid)) for sid in sids}
        going = [x for x in mine if x["status"][0] in GOING]
        gchats = [sid for sid in sids if cf[sid]["chat_state"] in GOING]
        state, wait, src, csrc = None, None, None, None
        if any(x["status"][0] == "working" for x in going) or any(cf[s]["chat_state"] == "working" for s in gchats):
            state = "working"
            # round 3 (item 1): a run that really works goes before one waiting on its own command
            src = (next((x for x in going if x["status"][0] == "working" and x["status"][2] != "bg"), None)
                   or next((x for x in going if x["status"][0] == "working"), None))
            csrc = None if src else (next((s for s in gchats if cf[s]["chat_state"] == "working" and cf[s]["wait"] != "bg"), None)
                                     or next(s for s in gchats if cf[s]["chat_state"] == "working"))
            if src and src["status"][2] == "bg":
                wait = "bg"
            elif csrc and cf[csrc]["wait"] == "bg":
                wait = "bg"
        elif going or gchats:
            state = "waiting"
            waits = [x["status"][2] for x in going] + [cf[s]["wait"] for s in gchats]
            # 4b.2.1 round 2: a question (AskUserQuestion) has its own wait word, between a permission
            # and a reply (build note 12b)
            wait = next((w for w in ("permission", "question", "reply") if w in waits), "idle")
            # M7 Step 4b.1 (item B): the box shows the NEWEST open wait of the kind it names (the
            # light-up chat's question, never an older chat's reply of the night before), so its
            # since time, its steps and its engine come from the one that waits now
            opened = ([(x["rec"].get("perm") or "", 1, x["agent"], x, None) for x in going if x["status"][2] == wait] +
                      [(cf[s]["wait_at"] or "", 0, str(s), None, s) for s in gchats if cf[s]["wait"] == wait])
            if opened:
                newest = max(opened, key=lambda o: o[:3])
                src, csrc = newest[3], newest[4]
            else:
                src = going[0] if going else None
                csrc = None if src else gchats[0]
        elif any(cf[s]["chat_state"] == "quiet" for s in sids):
            # The owner's correction (2026-10-31): a box lit only by a quiet chat is "quiet": not doing
            # anything since its last line, never waiting on you
            state = "quiet"
            csrc = next(s for s in sids if cf[s]["chat_state"] == "quiet")
        else:
            done = [x for x in mine if in_step(x)]
            if done:
                src = done[0]
                state = "finished" if src["status"][0] == "finished" else "stopped"
            elif any(cf[s]["chat_state"] == "finished" for s in sids):
                state = "finished"
                csrc = next(s for s in sids if cf[s]["chat_state"] == "finished")
        if state is None:
            state = "unused" if n in unused and not sids else "idle"
        # M7 Step 4b.2.1 (PAUSED, 2026-11-04 and 2026-11-05): while the work is paused a run still
        # working stays working, "paused after this run" (real work is never hidden); a box whose open chat
        # ended its turn with nothing running reads "your turn" (waiting, paused "1", only while that chat
        # is really open: a closed chat reads "paused"); "waiting on you" stays only for a question or a
        # permission; a box not running reads "paused"; finished, stopped and grey stay as they are.
        box["paused"] = None
        if paused_now:
            if state == "working":
                box["paused"] = "after-run"
            elif state == "waiting" and csrc and not cf[csrc]["asking"]:
                if cf[csrc]["open"]:
                    box["paused"] = "1"
                else:
                    state, wait, csrc = "paused", None, None
            elif state == "quiet":
                if csrc and cf[csrc]["open"] and cf[csrc]["turn_ended"]:
                    state, wait, box["paused"] = "waiting", "reply", "1"
                else:
                    state, csrc = "paused", None
            elif state == "idle":
                state = "paused"
        box["state"], box["wait"] = state, wait
        # M7 Step 4b.1 (item A1): what keeps this box going, so a chat's "nothing is running" never
        # lands beside a box another run or chat keeps working or waiting
        keeps[n] = {"runs": [x["agent"] for x in going], "chats": list(gchats)}
        # 4b.1 (item B): since when the box waits on the owner (the newest open wait it names), and
        # the chat of that wait
        if state == "waiting" and src:
            box["wait_since"], box["wait_session"] = src["rec"].get("perm"), src["rec"].get("session")
        elif state == "waiting" and csrc:
            box["wait_since"], box["wait_session"] = cf[csrc]["wait_at"], csrc
        else:
            box["wait_since"], box["wait_session"] = None, None
        # M7 Step 12 part B (#13): while it waits on a permission prompt, the command it waits on (server/asks.py; a
        # short line read in memory, never saved), else None. #15: the shown run's last line in the log, or the
        # chat's OWN newest line (its "main"; its "last" counts its runs' lines too)
        box["wait_ask"] = None
        if state == "waiting" and wait == "permission":
            box["wait_ask"] = src["rec"].get("perm_ask") if src else cf[csrc]["ask"] if csrc else None
        box["last_seen"] = (src["rec"].get("last") if src
                            else ((chats_h.get(csrc) or {}).get("main") or {}).get("ts") if csrc else None)
        # 4b.1 (item B): the shown run's or chat's last tool step, in any state (a fact; the page
        # decides where it shows)
        box["last_step"] = (livestate.doing(src["rec"].get("tool")) if src
                            else cf[csrc]["last_step"] if csrc else None)
        box["reason"] = src["status"][1] if src and state == "stopped" else None
        # round 3 (item 1): since when, and whether the board can name it a test run
        if wait == "bg" and src:
            box["bg"] = {"since": livestate.bg_wait(src["rec"], now), "tests": bool(src["rec"].get("bg_tests"))}
        elif wait == "bg" and csrc:
            box["bg"] = {"since": cf[csrc]["bg_since"], "tests": cf[csrc]["bg_tests"]}
        else:
            box["bg"] = None
        # M7 Step 8.7: the shown run's or chat's work through the run wrapper: what runs, since when, its
        # count while it runs, and its result (or "ended without a word") for a while after
        box["work"] = (livestate.work_fact(src["rec"], now) if src
                       else cf[csrc]["bg_work"] if csrc else None)
        box["quiet_since"] = cf[csrc]["quiet_since"] if state == "quiet" and csrc else None
        # round 3 (16a): the run whose round and bar the box shows (None when a chat or nothing does)
        box["run_shown"] = src["agent"] if src else None
        box["continued"] = continued(src["rec"]) if src else 0      # M7 Step 10: of the run it shows
        # M7 Step 10c: its tokens per stretch, whether they keep rising, and when a usage limit resets
        box["stretch_tokens"] = stretch_tokens(src["rec"]) if src else []
        box["cost_rising"] = cost_rising(src["rec"]) if src else False
        box["resets"] = _resets(src["rec"], box["reason"]) if src else None
        if src:
            box["engine"] = _named(_model_of(src["rec"]))
            box["doing"] = livestate.doing(src["rec"].get("tool")) if state in GOING else None
            box["run_now"] = src["agent"] if state in GOING else None
            box["run_since"] = livestate.started(src["rec"])
        elif csrc:
            box["engine"] = cf[csrc]["engine"]
            box["doing"] = cf[csrc]["doing"] if state in GOING else None
            box["run_now"] = None
            box["run_since"] = (chats_h.get(csrc) or {}).get("first")
        else:
            box["engine"], box["doing"], box["run_now"], box["run_since"] = _named(None), None, None, None
        sw = [x["switch"] for x in mine if x["switch"] and (x["status"][0] in GOING or in_step(x))]
        box["engine_switch"] = sw[0] if sw else None
        box["steps_total"] = (src["rec"].get("steps") or 0) if src else (cf[csrc]["steps_total"] if csrc else 0)
        box.update(src["bar"] if src else _NO_BAR)
        box["usual_steps"] = usual.get(n)
        # M7 Step 4b.1 (item H): the shown run's time (a chat lighting the box: how long the chat
        # has gone), and the role's usual time and step count on this project
        box["time"] = (src["time"] if src else
                       _chat_time(chats_h.get(csrc), cf[csrc]["chat_state"], now_text, run_spans(csrc), pause_spans) if csrc else None)
        box["usual_s"] = usual_time.get(n)
        box["usual_runs"] = usual_n.get(n, 0)
        hist_rows = [_run_row(x, now) for x in mine]
        for sid in lit.get(n, []):
            ch = chats_h.get(sid) or {}
            f = cf.get(sid) or chat_info.get(sid) or chat_facts(sid)
            row = {"kind": "chat", "agent": None, "session": sid, "name": "main session", "step": None,
                   "round": None, "status": f["chat_state"], "reason": None, "wait": f["wait"],
                   "started": ch.get("first"), "last": ch.get("last"),
                   "stopped_at": ch.get("ended"), "steps": ch.get("steps") or 0, "switch": None,
                   "bg_since": f["bg_since"], "bg_tests": f["bg_tests"], "bg_work": f["bg_work"], "perm": None,
                   "replaced_by": None}
            row.update(f["engine"])
            row["time"] = _chat_time(ch, f["chat_state"], now_text, run_spans(sid), pause_spans)
            hist_rows.append(row)
        hist_rows.sort(key=lambda h: (h["started"] or ""), reverse=True)
        box["history_total"] = len(hist_rows)
        box["history"] = hist_rows[:HISTORY_MAX]
        # M7 Step 8 (keep history across a step change): the role's earlier steps, newest first, and
        # the newest one's own rows, never cut by the newest HISTORY_MAX of all its runs
        box["earlier_steps"], box["step_history"] = _earlier(mine, hist_rows, cur, since_set, plan)
        # M7 Step 4b round 2 (C2, S7): the runs going at once follow the 4b run status, never the
        # 4a "running" of the live window: a replaced, stopped or finished run is not going, and a
        # chat counts only while it works or waits itself. The box shows only what goes now.
        def still_going(item):
            if item.get("kind") == "chat":
                f = cf.get(item.get("session")) or chat_info.get(item.get("session")) or chat_facts(item.get("session"))
                return f["chat_state"] in GOING
            x = info.get(item.get("agent"))
            return x is None or x["status"][0] in GOING
        box["now_runs"] = [item for item in box.get("now_runs") or [] if still_going(item)]
        box["working"] = len(box["now_runs"])
        # M7 Step 9c round 9: while two or more go at once, every run of the share with its number, state and
        # bar (the map draws a bar per run); a chat that launched a run going here is that run, not a second one
        if box["working"] >= 2:
            own = {x["rec"].get("session") for x in going}
            cands = [share_run(x, usual.get(n)) for x in mine]
            # round 9b (S2): a run going here with no 4b facts yet counts as working from its first line, with no
            # bar (as a node's), so the share holds every run the box counts
            cands += [(i.get("since"), None, str(i.get("agent")),
                       dict(_NO_BAR, kind="run", agent=i.get("agent"), session=i.get("session"), status="working",
                            wait=None, steps_total=0, usual_steps=usual.get(n)))
                      for i in box["now_runs"] if i.get("kind") != "chat" and info.get(i.get("agent")) is None]
            for sid in sids:
                if sid in own:
                    continue
                ch, f = chats_h.get(sid) or {}, cf[sid]
                # round 9b (SF-1): until when the board showed the chat going, never its last line alone
                end = None if f["chat_state"] in GOING else livestate.chat_seen_until(
                    ch, f["chat_state"], now_text, chat_ended(sid), [x["seen"] for x in by_session.get(sid, [])])
                cands.append((ch.get("first"), end or ch.get("first") or "", "chat " + str(sid),
                              dict(_NO_BAR, kind="chat", agent=None, session=sid, status=f["chat_state"], wait=f["wait"],
                                   steps_total=f["steps_total"], usual_steps=None)))
            box["share"] = _share(cands)
        else:
            box["share"] = []

    # M7 Step 12 part D (round 12): per earlier step, the runs that light no box (an archived role's, else off the
    # plan or role not clear), for the List's step picker; never in a box, so an archived role never reaches the map
    out["step_others"] = _step_others(info, view.get("archived"), cur, since_set, plan, now)

    _new_round(out, agents, info, cur, unused)

    # round 3 (item 12): a box whose run stopped while it was asking for a permission: the board
    # never shows it waiting forever; it says the question was never answered
    for a in agents:
        box = out["boxes"][a["name"]]
        x = info.get(box.get("run_shown"))
        if box["state"] == "stopped" and x and x["status"][1] == "perm_unanswered":
            warnings["perm_unanswered"].append({"agent": x["agent"], "box": a["name"],
                                                "name": x["rec"].get("description") or x["rec"].get("agent_type") or "sub-agent",
                                                "perm": x["rec"].get("perm"), "stop": x["rec"].get("stop_any")})
            flag(a["name"], "perm_unanswered")

    # M7 Step 4b.1 (item F back end, the owner's yes 2026-11-01): each reviewed box's review facts, for
    # the run it shows: per reviewer role (a team agent whose "reviews" names this box), the reviewer's
    # newest run that started after this delivery and before the next one (Step 10: paired by time), its
    # status and since when, and its verdict, a fixed word sent with tools/verdict.py ("pass" or
    # "sent_back"; None until one arrives). With no verdict a finished review is only "reviewed",
    # with its time; "passed" is never guessed.
    reviewers = {}
    for a in agents:
        for target in a.get("reviews") or []:
            reviewers.setdefault(target, [])
            if a["name"] not in reviewers[target]:
                reviewers[target].append(a["name"])
    for a in agents:
        box = out["boxes"][a["name"]]
        x = info.get(box.get("run_shown"))
        box["review"] = _reviews(x, reviewers.get(a["name"]) or [], info) if x else []
        # M7 Step 10d (carry-over 6): every run row of a reviewed box, older ones too, says the round a sent back
        # sends it to, paired by time as above ("review_next"; None when no reviewer sent it back)
        rows = list(box.get("history") or []) + list((box.get("step_history") or {}).get("rows") or [])
        for es in box.get("earlier_steps") or []:
            rows += list((es or {}).get("rows") or [])
        nexts = {}
        for row in rows:
            if not isinstance(row, dict) or row.get("kind") != "run":
                continue
            aid = row.get("agent")
            if aid not in nexts:
                y = info.get(aid)
                facts = _reviews(y, reviewers.get(a["name"]) or [], info) if y else []
                got = [f["next_round"] for f in facts if f["state"] == "sent_back" and isinstance(f["next_round"], int)]
                nexts[aid] = max(got) if got else None
            row["review_next"] = nexts[aid]

    # warnings: waiting, but nothing is running
    for c in out["chats"]:
        # shown only when the chat took no turn after its last agent stopped (the 3f.1 case; the
        # supervisor's default while the owner decides, 2026-10-30); the chat keeps the facts either way
        if c.get("stall") and c["stall"].get("unanswered"):
            # M7 Step 4b round 2 (C4): its last run, for "Its last one, critic: 4b round 1, finished
            # at 12:09." (the run whose stop, else last line, is the newest)
            xs = by_session.get(c["session"], [])
            last_x = max(xs, key=lambda x: (x["rec"].get("stop") or x["rec"].get("last") or "")) if xs else None
            warnings["stall"].append(dict(c["stall"], session=c["session"], boxes=list(c["boxes"]),
                                          last_name=(last_x["rec"].get("description") or last_x["rec"].get("agent_type")
                                                     or "sub-agent") if last_x else None,
                                          last_status=last_x["status"][0] if last_x else None))
            # M7 Step 4b.1 (item A1, seen on Lap Club): the box gets the warning only when nothing
            # else keeps it going. A box another chat keeps working (its critic waits on a
            # permission) reads "working", so this chat's "waiting, but nothing is running" is not
            # put beside it; the warning stays on this chat's own line ("flagged" lists the boxes
            # that carry it)
            on = []
            for b in c["boxes"]:
                k = keeps.get(b) or {}
                if k.get("runs") or [s for s in k.get("chats") or [] if s != c["session"]]:
                    continue
                flag(b, "stall")
                on.append(b)
            warnings["stall"][-1]["flagged"] = on

    # off plan: a run its step did not plan (named and naming no role, or a role the step does not
    # use), since the step was set; a run of another step has the mismatch flag instead
    by_chat = {}
    for r in out["runs"]:
        if r["off_step"]:
            continue
        if since_set and r["ended"] and (r["last_event"] or "") < since_set:
            continue
        why = None
        if r["match"] == "none" and not r["role_unclear"]:
            why = "not_in_team"
        elif r["role"] and r["role"] in unused and (r["step"] is None or same_step(r["step"], cur)):
            why = "not_in_step"
        if why:
            r["off_plan"] = why
            by_chat.setdefault(r["session"], []).append({"agent": r["agent"], "name": r["name"], "why": why})
            flag(r["role"] or r.get("node") or "live-" + str(r["agent"]), "off_plan")
    for c in out["chats"]:
        c["off_plan"] = [x["name"] for x in by_chat.get(c["session"], [])]
        if c["session"] in by_chat:
            warnings["off_plan"].append({"session": c["session"], "runs": by_chat[c["session"]]})

    # two runs editing one file at the same time (each edit made while the other was going)
    parties = []
    node_by_agent = {r["agent"]: r["node"] for r in out["runs"] if r.get("node")}     # 9c (D)
    for x in info.values():
        if x["status"][0] in GOING and x["rec"].get("edits"):
            parties.append({"kind": "run", "agent": x["agent"], "session": x["rec"].get("session"),
                            "name": x["rec"].get("description") or x["rec"].get("agent_type") or "sub-agent",
                            "box": x["role"] or node_by_agent.get(x["agent"]) or "live-" + str(x["agent"]),
                            "start": livestate.started(x["rec"]) or "", "edits": x["rec"]["edits"]})
    for sid, f in chat_info.items():
        ch = chats_h.get(sid) or {}
        # a chat counts only while its own turn works (an idle chat edits nothing now)
        if f["chat_state"] == "working" and ch.get("edits"):
            boxes_of = next((c["boxes"] for c in out["chats"] if c["session"] == sid), [])
            parties.append({"kind": "chat", "agent": None, "session": sid, "name": "main session",
                            "box": boxes_of[0] if boxes_of else None, "start": ch.get("first") or "",
                            "edits": ch["edits"]})
    files, since = {}, {}
    for i, pa in enumerate(parties):
        for pb in parties[i + 1:]:
            if pa["kind"] == "chat" and pb["kind"] == "chat" and pa["session"] == pb["session"]:
                continue
            start = max(pa["start"], pb["start"])
            for fname in set(pa["edits"]) & set(pb["edits"]):
                ta, tb = pa["edits"][fname] or "", pb["edits"][fname] or ""
                gap = livestate.seconds_between(ta, tb)
                if ta >= start and tb >= start and gap is not None and gap <= livestate.SAME_FILE_S:
                    hit = files.setdefault(fname, [])
                    for pt in (pa, pb):
                        if pt not in hit:
                            hit.append(pt)
                    since[fname] = livestate.earlier(since.get(fname), min(ta, tb))
    for fname in sorted(files):
        who = [{k: pt[k] for k in ("kind", "agent", "session", "name", "box")} for pt in files[fname]]
        warnings["same_file"].append({"file": fname, "runs": who,
                                      "boxes": [w["box"] for w in who if w["box"]]})
        for w in who:
            flag(w["box"], "same_file")
    # M7 Step 4b round 2 (C4): when both runs changed each file, by file ("both changed it since
    # 17:02"; kept beside the list so each entry keeps its 4b round 1 shape)
    warnings["same_file_since"] = {fname: since.get(fname) for fname in sorted(files)}

    # tests dropped: the boxes whose runs edited a missing test's file between the two full runs
    if tests:
        hit = []
        lo, hi = tests.get("since") or "", tests.get("at") or "9999"
        for x in info.values():
            if not x["role"]:
                continue
            for fname, ts in (x["rec"].get("edits") or {}).items():
                if fname in (tests.get("files") or []) and lo <= (ts or "") <= hi and x["role"] not in hit:
                    hit.append(x["role"])
        warnings["tests_dropped"] = dict(tests, boxes=hit)
        for b in hit:
            flag(b, "tests_dropped")

    out["step_time"] = _step_time(info, agents, cur, unused, usual_time, in_step)
    out["review_trend"] = _review_trend(info, agents, cur)
    out["round_summary"] = _round_summary(info, agents, cur, unused, out["boxes"], now_md, since_set)

    for n, box in out["boxes"].items():
        box["warn"] = warn.get(n, [])
    for nd in out["nodes"]:
        nd["warn"] = warn.get(nd["id"], [])
    counts = {k: 0 for k in STATES4}
    if paused_now:
        counts["paused"] = 0                 # M7 Step 4b.2.1 (PAUSED): only while the work is paused
    helper_names = {a["name"] for a in agents if a.get("kind") == HELPER_KIND}
    for n, box in out["boxes"].items():
        # 9c round 5 (S1, S2): an outside helper counts only while it waits on you (the page's countIds); a
        # watching helper is never "working"
        if n in helper_names and box["state"] != "waiting":
            continue
        counts[box["state"]] = counts.get(box["state"], 0) + 1
    counts["not_in_plan"] = sum(1 for nd in out["nodes"] if not nd.get("role_unclear"))
    counts["role_unclear"] = sum(1 for nd in out["nodes"] if nd.get("role_unclear"))
    # M7 Step 4b.2.1 round 2 (build note 12b, 2026-11-07): the waiting boxes by what they wait for,
    # so the page counts "needs your approval to run a command", "is asking you a question" and "waiting
    # for your reply" each on its own (counts["waiting"] stays their sum, and counts keeps its keys)
    out["wait_counts"] = {kind: sum(1 for box in out["boxes"].values() if box["state"] == "waiting" and box.get("wait") == kind)
                          for kind in ("permission", "question", "reply")}
    # M7 Step 4b.2 (item G): the project's chats waiting on the owner that no box shows waiting (another
    # open chat, or a second chat behind a box another chat keeps working): the card counts them, so the
    # Team block names them ("1 other chat waiting on you"); kept beside the counts, which count boxes
    shown = {box.get("wait_session") for box in out["boxes"].values() if box.get("state") == "waiting"}
    out["other_waiting"] = sum(1 for c in out["chats"] if c.get("chat_state") == "waiting" and c["session"] not in shown)
    # 4b.2.1 round 2: the same chats by what they wait for (the page names each kind in its own words)
    out["other_waiting_kinds"] = {kind: sum(1 for c in out["chats"] if c.get("chat_state") == "waiting"
                                            and c["session"] not in shown and c.get("wait") == kind)
                                  for kind in ("permission", "question", "reply")}
    out["counts"] = counts
    out["ever_ran"] = any(x["role"] for x in info.values()) or any(c["boxes"] for c in out["chats"])
    out["since"] = since_set
    out["history_known"] = bool(hist)
    out["warnings"] = warnings
