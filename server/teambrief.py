"""The team in words, in one place (M7 Step 9a): which roles a chat works with, their engines, what
each does and who reviews whom, read from a project's team file (data/teams/<id>.json).

Two readers use it, so they can never drift apart: the session start hook (hooks/join_hook.py), which
hands a new chat in a board project its step and its team, and the starter's CLAUDE.md note
(tools/starter.py note_text), which lists the roles and what each one does.
Stdlib plus two small server modules; nothing is written.
"""

from . import model_names, teamlive

# Step 17: neutral, no way of working is pushed; the person's own rules live in their CLAUDE.md
SUPERVISOR_LINE = 'This project is on Crew Board. Agents you launch as "<role>: <step> round <n>" show on its map.'

# Size caps (9a round 2, skeptic S3): Claude Code keeps a hook's added context to about 10,000
# characters, so a big team never pushes the role list out of a new chat's start.
PURPOSE_MAX = 160       # characters of one role's purpose
ROLES_MAX = 20          # role lines; the rest become "and N more"
CONTEXT_MAX = 8000      # characters of the whole hook text


def _text(v):
    """One line of plain text: every run of spaces and line breaks becomes one space."""
    return " ".join(str(v or "").split())


def engine(model):
    """ "Opus 5.5 (claude-opus-5-5)" from the team file's "claude-opus-5-5 (Opus 5.5)"; any other id as
    it is written; "model not recorded" for none."""
    mid = model_names.plan_id(model)
    if not mid:
        return model_names.NOT_RECORDED
    name = model_names.display_name(mid)
    return "%s (%s)" % (name, mid) if name else mid


def agents(team):
    """The team file's agents that are real boxes (a dict with a name)."""
    return [a for a in (team or {}).get("agents") or [] if isinstance(a, dict) and _text(a.get("name"))]


def supervisor(team):
    """The name of the role this chat is (the planned supervisor), or None."""
    return teamlive.planned_supervisor(agents(team))


def step_roles(team):
    """The roles of the current step (their phase is the team's current step), the supervisor first.
    A team whose current step names no role gives every role."""
    every = agents(team)
    cur = (team or {}).get("current_step")
    sup = supervisor(team)
    mine = [a for a in every if cur and a.get("phase") == cur]
    if not mine:
        mine = every
    head = [a for a in mine if a.get("name") == sup]
    if not head:
        head = [a for a in every if a.get("name") == sup]
    return head + [a for a in mine if a.get("name") != sup]


def _cut(text, most):
    """text, or its first words up to most characters and "..." when it is longer."""
    if len(text) <= most:
        return text
    head = text[:most - 3]
    if " " in head:
        head = head[:head.rindex(" ")]
    return head.rstrip(" ,;:.") + "..."


def role_lines(team, indent=""):
    """One line per role of the step: name, role, engine and what it does (cut to PURPOSE_MAX); the
    supervisor is this chat. At most ROLES_MAX lines, then one "and N more" line."""
    sup = supervisor(team)
    roles = step_roles(team)
    out = []
    for a in roles[:ROLES_MAX]:
        full = _text(a.get("name"))
        name = _cut(full, 80)
        who = "the main chat" if full == sup else "%s, %s" % (_cut(_text(a.get("role")), 80) or "no role",
                                                              _cut(engine(a.get("model")), 80))
        does = _cut(_text(a.get("purpose")) or _text(a.get("why")) or "no purpose written", PURPOSE_MAX)
        out.append("%s- %s (%s): %s" % (indent, name, who, does))
    if len(roles) > ROLES_MAX:
        out.append("%s- and %d more, see the team file" % (indent, len(roles) - ROLES_MAX))
    return out


def review_lines(team, indent=""):
    """"critic reviews builder", one line per role of the step that reviews someone; only links whose
    both ends are roles of the step are named."""
    roles = step_roles(team)
    here = set(_text(a.get("name")) for a in roles)
    out = []
    for a in roles:
        rv = a.get("reviews")
        r = [_text(x) for x in rv if _text(x) in here] if isinstance(rv, list) else []
        if r:
            out.append("%s- %s reviews %s" % (indent, _text(a.get("name")), _and(r)))
    return out


def _and(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def note_lines(team):
    """The roles part of the project's CLAUDE.md note: the agents on the board in the current step and
    what each one does, one line per role. [] when the team has no roles yet."""
    roles = role_lines(team, "  ")
    if not roles:
        return []
    step = _text((team or {}).get("current_step"))
    return ["- The team%s: the agents on this project's board, and what each one does:" % (
        (" in " + step) if step else "")] + roles


def session_context(team, pid, name=None):
    """The text a new chat in this project is handed at its start (hooks/join_hook.py)."""
    step = _text((team or {}).get("current_step")) or "no step set yet"
    lines = ["Crew Board: this chat works in the project %s (board id %s)." % (
        '"%s"' % _text(name) if _text(name) else pid, pid),
        "Current step: %s." % step,
        SUPERVISOR_LINE,
        "The roles in this step (name, role, engine, what it does):"]
    lines += role_lines(team, "  ") or ["  - none on the map yet"]
    rev = review_lines(team, "  ")
    if rev:
        lines.append("Who reviews whom:")
        lines += rev
    tail = "The team file is data/teams/%s.json in Crew Board's folder; the plan is %s." % (
        pid, _cut(_text((team or {}).get("plan_file")), 300) or "the project's plan file")
    return _fit(lines, tail)


def _fit(lines, tail):
    """The lines and the tail line joined, kept under CONTEXT_MAX characters: lines that do not fit are
    dropped from the end and one "cut" line says so."""
    cut = "(The rest is cut to keep this short; see the team file.)"
    text = "\n".join(lines + [tail])
    if len(text) <= CONTEXT_MAX:
        return text
    keep = []
    room = CONTEXT_MAX - len(cut) - len(tail) - 2
    for line in lines:
        line = _cut(line, 1000)
        if len(line) + 1 > room:
            break
        keep.append(line)
        room -= len(line) + 1
    return "\n".join(keep + [cut, tail])
