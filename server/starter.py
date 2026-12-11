"""The project starter's record (M7 Step 5b): data/starter.json, written only by tools/starter.py
(the hands of the /crew-board skill), read by the board.

One planning record per project, from the new or existing choice on (docs/M7-STEP5B-DESIGN.md,
section 3, and docs/M7-PLAN.md "New or existing, after round 2"):
    started   UTC time the card popped in, for its age ("just now", "6 min ago")
    stage     1 to 6 (STAGES)
    name      the project name, or "" ("(no name yet)" on the card)
    now       short plain words for the card's status line, at most 48 characters, or ""
    agreed    the role names the person said yes to for the build team (stages 5 and 6)
    done      true at "go": the record ends and the card is a normal card
plus what the tool needs: project (the project id once named), folder (the project's own folder),
plan_file, rules ("on" or "off"), and the link (round 3, item 5): session (the id of the chat that
started it), linked_at (UTC time the project was named and the chat tied to it) and engine (the
chat's engine as the board received it, or None).
A record with link_only true (round 4, decided 2026-11-05) only links a chat to a project already on
the board (a second chat, a chat after /clear, or a project brought in that was on the board): it
is never a planning card, and the project's step, card and roles stay as they are (open_records).
Its session counts on that project's map like any other link. Round 5: made_team true on a link means
its chat wrote that project's small team file (the project had none), so its supervisor box shows the
engine received for that chat, never the stand-in (and, round 6, made_teams); held true marks a record begun in a board
project's folder, which draws no card until a new project is named (no_card).
The file also remembers "finished_one" (a project was carried through the starter to "go"), so
the next /crew-board start offers "straight to planning" first.

The link is read on the board's side (no change to the hook): from linked_at on, every line of that
chat's session (its own and its agents') counts on the project's map, wherever the chat was opened
(links, link_lines). Two chats on one Desktop each have their own session, so only the linked one
lights the project. The chat's role on the map (the supervisor) shows the engine the board received
for that chat, or none: never the team file's stand-in (with_chat_engine).

Nothing here writes a file except save(), and only tools/starter.py calls it.
"""

import datetime as dt
import json
import os
import re
import time
from pathlib import Path

from . import config, model_names
from .words import say

NAME = "starter.json"
CHAT_ROLE = "supervisor"           # the role this chat plays on its project's map (layouts.json)
# A Claude Code session id: letters, digits and dashes (a uuid today). Always used with fullmatch.
SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-]{7,63}")
STAGES = ("Welcome", "Understanding your idea", "Research", "Planning together", "The team", "Rules and go")
NOW_MAX = 48
NAME_MAX = 60
DASHES = (chr(0x2013), chr(0x2014))
KEY = re.compile(r"new-[0-9]{8}-[0-9]{6}(?:-[0-9]{1,3})?")          # fullmatch
LINK_KEY = re.compile(r"link-[0-9]{8}-[0-9]{6}(?:-[0-9]{1,3})?")     # fullmatch; a replanning link (M7 Step 9b)
SLUG = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")                  # fullmatch
TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def path(data_dir=None):
    return Path(data_dir or config.DATA_DIR) / NAME


def empty():
    return {"version": 1, "finished_one": False, "projects": {}}


def load(data_dir=None):
    """The record as a dict; a missing or broken file reads as empty (nothing started yet)."""
    try:
        d = json.loads(path(data_dir).read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return empty()
    if not isinstance(d, dict):
        return empty()
    out = empty()
    out["finished_one"] = d.get("finished_one") is True
    recs = d.get("projects")
    if isinstance(recs, dict):
        out["projects"] = {k: v for k, v in recs.items() if isinstance(k, str) and isinstance(v, dict)}
    return out


def save(doc, data_dir=None):
    """Write the record (a temporary file, then one swap; the file is never absent)."""
    p = path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
        f.write("\n")
    for i in range(20):
        try:
            os.replace(tmp, p)
            return p
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.05)


def mtime(data_dir=None):
    try:
        return path(data_dir).stat().st_mtime_ns
    except OSError:
        return None


def text_problem(text, limit):
    """Why a card text cannot be used (too long, a line break, a dash), or None."""
    if not isinstance(text, str):
        return "it is not text"
    if len(text) > limit:
        return "it is %d characters; keep it to at most %d" % (len(text), limit)
    if "\n" in text or "\r" in text:
        return "it holds a line break; keep it to one line"
    if any(d in text for d in DASHES):
        return "it holds a long dash; use a comma or a colon instead"
    return None


def _clean(text, limit):
    if not isinstance(text, str):
        return ""
    t = " ".join(text.split())
    for d in DASHES:
        t = t.replace(d, ",")
    return t[:limit]


def card_id(key, rec):
    """The id the card has on the board: the project id once named, else the record's key."""
    pid = rec.get("project")
    return pid if isinstance(pid, str) and SLUG.fullmatch(pid) else key


def card_part(key, rec):
    """What the page needs to draw the planning card, from one open record."""
    try:
        stage = int(rec.get("stage") or 1)
    except (TypeError, ValueError):
        stage = 1
    stage = max(1, min(len(STAGES), stage))
    started = rec.get("started") if isinstance(rec.get("started"), str) and TIME.fullmatch(rec["started"]) else None
    agreed = [x for x in rec.get("agreed") or [] if isinstance(x, str)] if isinstance(rec.get("agreed"), list) else []
    # Step 13e: the card says the stage in the board's language (STAGES stays the tools' English words)
    return {"key": key, "stage": stage, "stages": len(STAGES), "stage_name": say("starter.stage%d" % stage),
            "name": _clean(rec.get("name"), NAME_MAX), "now": _clean(rec.get("now"), NOW_MAX),
            "agreed": agreed, "started": started, **({"replanning": True} if replanning(rec) else {})}


def open_records(doc):
    """{card id: card part} for every record that has not reached "go"."""
    out = {}
    for key, rec in (doc or {}).get("projects", {}).items():
        if not isinstance(rec, dict) or rec.get("done") is True:
            continue
        if not (KEY.fullmatch(key) or (replanning(rec) and LINK_KEY.fullmatch(key))):
            continue
        if no_card(rec):
            continue           # round 4: a project already on the board is never a planning card
        out[card_id(key, rec)] = card_part(key, rec)
    return out


def is_link(rec):
    """A record that only links a chat to a project already on the board (round 4, item 1: "link_only"),
    or a round 3 record that brought in such a project ("adopted"): never a planning card."""
    return bool(rec.get("link_only") or rec.get("adopted"))


def replanning(rec):
    """M7 Step 9b: a link to a project already on the board that the person chose to plan again
    ("replan"): its own card shows the planning stages ("Replanning, stage N of 6") until go."""
    return bool(is_link(rec) and rec.get("replanning") is True and rec.get("project"))


def no_card(rec):
    """A record that draws no planning card: a link (is_link) that is not replanning, or one begun in
    the folder of a project already on the board and not named yet ("held", round 5): it becomes a
    link, or a NEW project's card once a new project is named."""
    return (is_link(rec) and not replanning(rec)) or bool(rec.get("held") and not rec.get("project"))


def hint(doc):
    """The quiet "New project?" line: shown until the first project is started with the starter,
    then gone for good (decided 2026-11-04)."""
    recs = (doc or {}).get("projects") or {}
    return not any(isinstance(r, dict) and not no_card(r) for r in recs.values())


def utc_now(now=None):
    return (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ the chat linked to its project

def links(doc):
    """{session id: [(since, project id), ...] oldest first} from every record (planning or gone to
    "go") that tied a chat to a project. Odd values are left out, never guessed."""
    out = {}
    for rec in (doc or {}).get("projects", {}).values():
        if not isinstance(rec, dict):
            continue
        sid, pid, since = rec.get("session"), rec.get("project"), rec.get("linked_at")
        if (isinstance(sid, str) and SESSION.fullmatch(sid) and isinstance(pid, str) and SLUG.fullmatch(pid)
                and isinstance(since, str) and TIME.fullmatch(since)):
            out.setdefault(sid, []).append((since, pid))
    for v in out.values():
        v.sort()
    return out


def link_lines(lines, linked, copy=False):
    """The lines with the project of a linked chat's lines set to its project, from the moment of the
    link on (a line before it keeps its own project). copy=True changes copies, never the given
    dicts (the live window is shared)."""
    if not linked:
        return lines
    out = []
    for ln in lines:
        ls = linked.get(ln.get("session")) if isinstance(ln, dict) else None
        if ls:
            ts = ln.get("ts") if isinstance(ln.get("ts"), str) else ""
            pid = None
            for since, p in ls:
                if ts >= since:
                    pid = p
            if pid and ln.get("project") != pid:
                ln = dict(ln) if copy else ln
                ln["project"] = pid
        out.append(ln)
    return out


def chat_roles(doc):
    """{project id: session id, or None when the chat gave no id} for every project the starter
    planned and whose team file it wrote: that team file's supervisor model is only a stand-in, so the
    board shows the engine received for the chat, or none (decided 2026-11-05: the stand-in never
    shows). A project brought in whose own team file was kept ("kept_team") is left as it is. The
    newest record of a project wins."""
    out = {}
    for rec in (doc or {}).get("projects", {}).values():
        if not isinstance(rec, dict) or rec.get("kept_team") or (is_link(rec) and not rec.get("made_team")):
            # a link only record: a second chat's engine is an after-launch item. Round 5, item 1: a
            # link whose chat made the project's small team file ("made_team") wrote a stand-in too.
            continue
        pid, sid = rec.get("project"), rec.get("session")
        if not (isinstance(pid, str) and SLUG.fullmatch(pid)):
            continue
        sid = sid if isinstance(sid, str) and SESSION.fullmatch(sid) else None
        when = rec.get("linked_at") if isinstance(rec.get("linked_at"), str) else (rec.get("started") or "")
        if pid not in out or str(when) >= out[pid][0]:
            out[pid] = (str(when), sid)
    return {pid: sid for pid, (when, sid) in out.items()}


def made_teams(doc):
    """The ids of the board projects whose small team file the starter wrote (a link record with
    made_team, round 5, item 1): the project had no team file before. Round 6 (the owner's yes, 2026-11-05):
    the planner leaves that small team out of its signature until it has milestones or a plan_file
    (server/planner.fact_signature), and the drawer keeps the project's own agents beside it."""
    out = set()
    for rec in (doc or {}).get("projects", {}).values():
        if isinstance(rec, dict) and is_link(rec) and rec.get("made_team"):
            pid = rec.get("project")
            if isinstance(pid, str) and SLUG.fullmatch(pid):
                out.add(pid)
    return out


def project_folders(doc):
    """{project id: folder} from the records that name both (the first record of a project wins): the project's
    own folder when projects.yaml lists none. tools/now.py writes NOW.md there and the board reads it there
    (M7 Step 10d round 4b, note 3)."""
    out = {}
    for rec in (doc or {}).get("projects", {}).values():
        if isinstance(rec, dict) and isinstance(rec.get("project"), str) and isinstance(rec.get("folder"), str) \
                and rec["folder"].strip():
            out.setdefault(rec["project"], rec["folder"])
    return out


def chat_engines(lines, sessions):
    """{session id: the newest model id on that chat's own lines (never an agent's)} for the given
    sessions: what the board received; a session with none is left out."""
    want = {s for s in sessions or () if isinstance(s, str) and SESSION.fullmatch(s)}
    out = {}
    if not want:
        return out
    newest = {}
    for ln in lines:
        sid = ln.get("session")
        if sid not in want or ln.get("agent"):
            continue
        m, ts = ln.get("model"), ln.get("ts") if isinstance(ln.get("ts"), str) else ""
        if isinstance(m, str) and model_names.display_name(m) and ts >= newest.get(sid, ""):
            newest[sid] = ts
            out[sid] = re.sub(r"-[0-9]{8}$", "", m)
    return out


def with_chat_engine(view, model, role=CHAT_ROLE):
    """A team view whose chat role shows the engine the board received for the chat (model), or no
    engine at all (model None): never the team file's stand-in. The view is not changed; a new one
    is returned."""
    if not isinstance(view, dict) or not view.get("ok"):
        return view
    agents = []
    for a in view.get("agents") or []:
        if isinstance(a, dict) and a.get("name") == role:
            a = dict(a, model=model, plan_model=model,
                     plan_model_name=model_names.screen_name(model) if model else None,
                     plan_model_kind=model_names.screen_kind(model))
        agents.append(a)
    return dict(view, agents=agents)
