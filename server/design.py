"""The design view's Save (M7 Step 8.3, docs/M7-STEP8.3-DESIGN.md): the drawing a person made on the
board becomes the project's team file, data/teams/<project-id>.json, the same file tools/plan_step.py
and the starter write, checked with the same rules as tools/validate_team.py (teams.validate_text).

A drawing is a list of boxes. Each box is {"name", "model", "why", "up", "hands", "checks"} and, for a
box that is not in the file yet, "role" (the name as the person typed it):
  name    the agent name, a slug (the live map shows this same name)
  model   a model id ("claude-sonnet-5-5"); the file keeps the full form
  why     the reason, one sentence
  up      who it reports to: another box, or the owner
  hands   the boxes it hands work to (solid lines)
  checks  the boxes it checks (dashed lines)
With the boxes comes "base": the same facts of every agent as the page read them when the drawing
started. When the file's agents no longer match it, somebody else changed the team in between and
nothing is written (the drawing would undo their change); the answer says "stale", and the page then
loads the team as it is now.

With them may come "left": the gap hints the person left aside ("Leave it"), [{"box", "kind"}]; they
are saved with the team in its "set_aside" key (teams.SET_ASIDE_FIELD) and come back when the design
view opens again. A hint of a box that is no longer on the map is dropped.

Never reset (2026-11-15; "keep it on the map", 2026-11-21): a save changes only the agents
list, "archived", "set_aside" and "updated". Every other key of the file stays exactly as it is (phases, the current
step and its time, milestones, pauses, the plan and log files, the status line, progress, the groups
and their titles). A box that was saved keeps its name, role, purpose, phase and output. A role the
drawing leaves out:
  - stays on the map, as it was, when it has ever run (finished or running now): its runs stay on the
    map, the card and the Replay. A role whose phase is not the current step is the file's "unused"
    state, which the live map draws grey;
  - stays on the map as well when a group's title needs it (the group's supervisor, or the roles
    under it when nobody else would be left there): a title is never dropped;
  - and a saved box whose boss stays on the map this way keeps that boss: the drawing could not show
    that line (the boss is not in it), so it is not read as "reports to somebody else". The chat's own
    box (the supervisor) so keeps the work of the roles under it;
  - else (it never ran) moves to "archived" as it was, dated, with the step it was last on (the file's
    own shape for a role taken off the map, M7 Step 5b). A box with an archived role's name brings that
    role back.
Before anything is written the answer names each of these roles and what happens to it ("ask"), and
the save goes on only when the request agrees to exactly that list ("agreed"). The old file is checked
with the validator's rules before the drawing is laid on it (a broken file takes no drawing), lost()
checks the new one against it, and the old file is copied to the leftovers folder (team-file-versions)
before the new one takes its place. Nothing is written when anything is wrong.
"""

import datetime as dt
import json
import threading
from collections import Counter
from pathlib import Path

from . import config, model_names, starter, teamfile, teamlive, teams
from .words import Kept, Said, say  # Step 13e: each refusal carries its word list key, the page words it

BOX_MAX = 200                   # boxes in one drawing
WHY_MAX = 300                   # characters in a box's reason
ROLE_MAX = 60                   # characters in a new box's role (the name as typed)
BODY_MAX = 1024 * 1024          # bytes in one save: BOX_MAX boxes with full reasons, and their base, fit
CHANGED = Said("dsv.changed")
ASK = Said("dsv.ask")
KEPT = ("name", "role", "purpose", "phase", "output")      # what a saved box never loses or changes
_LOCK = threading.Lock()        # one save at a time


class Refused(Exception):
    """Nothing is written. words is one plain sentence for the page; errors lists every problem; more
    is added to the answer as it is ("stale": the team changed; "ask": what the save would do)."""

    def __init__(self, status, words, errors=None, more=None):
        Exception.__init__(self, words)
        self.status = status
        self.words = words
        self.errors = list(errors or [words])
        self.more = dict(more or {})


def models():
    """The models a box can be given, as the screen names them: [{"id", "name"}], the board's named
    engines (server/model_names.py)."""
    return [{"id": k, "name": v} for k, v in model_names.ENGINES.items()]


def _one_line(v):
    return " ".join(v.split()) if isinstance(v, str) else ""


def _sound(v):
    """False for text that cannot be saved as UTF-8 (half of a character pair)."""
    try:
        v.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _links(box, key, name, names, errors):
    """The names one box points at (key is "hands" or "checks"), each once; an error says which kind of
    line it is (dsv.self.hands, dsv.notBox.checks...)."""
    v = box.get(key)
    out = []
    if v is None:
        return out
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        errors.append(Said("dsv.linesUnread", name=name))
        return out
    for x in v:
        if x == name:
            errors.append(Said("dsv.self." + key, name=name))
        elif x not in names:
            errors.append(Said("dsv.notBox." + key, name=name, to=_one_line(x) if _sound(x) else "?"))
        elif x not in out:
            out.append(x)
    return out


def read_design(req):
    """The boxes of a drawing, cleaned: a list of {"name", "role", "model", "why", "up", "hands",
    "checks"}. Raises Refused(400) with every problem found, in plain words."""
    boxes = req.get("boxes") if isinstance(req, dict) else None
    if not isinstance(boxes, list) or not all(isinstance(b, dict) for b in boxes):
        raise Refused(400, Said("dsv.unread"))
    if len(boxes) > BOX_MAX:
        raise Refused(400, Said("dsv.tooMany", n=len(boxes), max=BOX_MAX))
    errors, names = [], []
    for i, b in enumerate(boxes, 1):
        name = b.get("name")
        if not isinstance(name, str) or not name:
            errors.append(Said("dsv.noName", i=i))
            continue
        if name == teams.TOP:
            errors.append(Said("dsv.ownerName", name=name))
            continue
        problem = teams.name_problem(name)
        if problem:
            errors.append(Said("dsv.badName", name=name[:teams.NAME_MAX] if _sound(name) else "?", problem=problem))
            continue
        if name in names:
            errors.append(Said("dsv.twoNamed", name=name))
            continue
        names.append(name)
    if errors:
        raise Refused(400, errors[0], errors)
    out = []
    for b in boxes:
        name = b["name"]
        model = b.get("model")
        if not isinstance(model, str) or not model.strip():
            errors.append(Said("dsv.noModel", name=name))
            model = ""
        why = _one_line(b.get("why"))
        if not why:
            errors.append(Said("dsv.noReason", name=name))
        elif len(why) > WHY_MAX:
            errors.append(Said("dsv.longReason", name=name, max=WHY_MAX))
        role = _one_line(b.get("role"))[:ROLE_MAX] or name
        if not _sound(why) or not _sound(role) or not _sound(model):
            errors.append(Said("dsv.broken", name=name))
        up = b.get("up")
        if up == name:
            errors.append(Said("dsv.self.up", name=name))
        elif up != teams.TOP and up not in names:
            errors.append(Said("dsv.notBox.up", name=name, to=(_one_line(up) if _sound(_one_line(up)) else "?") or "nobody"))
        out.append({"name": name, "role": role, "model": model.strip(), "why": why, "up": up,
                    "hands": _links(b, "hands", name, names, errors),
                    "checks": _links(b, "checks", name, names, errors)})
    if errors:
        raise Refused(400, errors[0], errors)
    return out


def read_left(req):
    """The gap hints left aside, cleaned: [{"box", "kind"}], each pair once. Raises Refused(400)."""
    left = req.get("left") if isinstance(req, dict) else None
    if left is None:
        return []
    out = []
    if not isinstance(left, list) or len(left) > BOX_MAX * len(teams.SET_ASIDE_KINDS):
        raise Refused(400, Said("dsv.hintsUnread"))
    for x in left:
        if not isinstance(x, dict) or not isinstance(x.get("box"), str) or x.get("kind") not in teams.SET_ASIDE_KINDS:
            raise Refused(400, Said("dsv.hintsUnread"))
        item = {"box": x["box"], "kind": x["kind"]}
        if item not in out:
            out.append(item)
    return out


def facts(agent):
    """What a drawing holds of one agent of the file, the shape of a "base" item."""
    return {"name": agent.get("name"), "model": model_names.plan_id(agent.get("model")), "why": agent.get("why"),
            "up": agent.get("reports_to"), "hands": list(agent.get("hands_off_to") or []),
            "checks": list(agent.get("reviews") or [])}


def changed_since(doc, base):
    """True when the file's agents are not the ones the drawing started from."""
    if not isinstance(base, list):
        return True
    now = [facts(a) for a in doc.get("agents") or [] if isinstance(a, dict)]
    then = [{k: b.get(k) for k in ("name", "model", "why", "up", "hands", "checks")} if isinstance(b, dict) else None
            for b in base]
    return now != then


def _rows(doc):
    """The facts of every agent of a team file, each with its "role": what the page draws from. M7 Step 9c
    round 5 (B1, S4): an outside helper's row also says "kind": "helper" (no other row changes), so the
    design view never offers it as a boss, a checker or a hand-off."""
    rows = []
    for a in _named(doc.get("agents")):
        row = dict(facts(a), role=a.get("role"))
        if teams.is_helper(a):
            row[teams.KIND_FIELD] = teams.HELPER
        rows.append(row)
    return rows


def _stale(doc):
    """The refusal for a team somebody else changed, with the team as it is now (None when the file
    cannot be read any more), so the page can load it and go on from there."""
    ok = isinstance(doc, dict)
    return Refused(409, CHANGED, more={"stale": True, "team": _rows(doc) if ok else None,
                                       "left": [x for x in doc.get(teams.SET_ASIDE_FIELD) or [] if isinstance(x, dict)] if ok else []})


def _purpose(box):
    """A new box's purpose, in the board's language at save time (Step 13 round 8b); saved data keeps it."""
    if box["checks"]:
        return say("dsv.purposeChecks", names=", ".join(box["checks"]))
    if box["hands"]:
        return say("dsv.purposeHands", role=box["role"], names=", ".join(box["hands"]))
    return say("dsv.purposeDo", role=box["role"])


def _takes_a_drawing(doc):
    if not isinstance(doc, dict) or not isinstance(doc.get("agents"), list) \
            or not isinstance(doc.get("phases"), list) or not doc["phases"]:
        raise Refused(409, Said("dsv.noPhases"))


def _named(items):
    """The entries of a list of roles that are objects with a text name."""
    return [x for x in items if isinstance(x, dict) and isinstance(x.get("name"), str)] if isinstance(items, list) else []


def _group_said(key, sup, g):
    """The two group refusals, for a group with a title or one without."""
    title = g.get("title")
    if isinstance(title, str) and title:
        return Said(key + ".titled", sup=sup, title=title)
    return Said(key + ".untitled", sup=sup)


def merge(doc, boxes, today=None, ran=(), hints=None):
    """The new team file as a dict (doc is not changed), and what happens to each role that leaves the
    drawing or comes back to it, in the file's order: [{"name", "what": "stays", "because": "ran"},
    {"name", "what": "stays", "because": "group", "group": its title}, {"name", "what": "archived"},
    {"name", "what": "back", "since": the date it was archived}]. ran: the names of the roles that have
    ever run (they are never taken off the map). hints: the gap hints left aside (None: as the file has
    them); those of a role that is no longer on the map are dropped. Raises Refused."""
    _takes_a_drawing(doc)
    today = today or dt.date.today().isoformat()
    new = json.loads(json.dumps(doc))
    old = _named(new["agents"])
    by = {a["name"]: a for a in old}
    shelf = [x for x in new[teams.ARCHIVED_FIELD] if isinstance(x, dict)] \
        if isinstance(new.get(teams.ARCHIVED_FIELD), list) else []
    shelved = {x["name"]: x for x in _named(shelf)}
    step = new.get(teams.STEP_FIELD)
    phase = step if step in new["phases"] else new["phases"][-1]
    drawn = {b["name"]: b for b in boxes}
    errors, back = [], []

    def agent_of(box, was):
        name = box["name"]
        if was is not None:
            agent = dict(was)
        elif name in shelved:
            agent = teamfile.from_archive(shelved[name])
            agent["phase"] = phase
            back.append(name)
        else:
            agent = {"name": name, "role": box["role"], "purpose": _purpose(box), "phase": phase, "output": []}
        if model_names.plan_id(agent.get("model")) != box["model"]:
            if box["model"] not in model_names.ENGINES:
                errors.append(Said("dsv.unknownModel", name=name, model=box["model"]))
            agent["model"] = model_names.full_name(box["model"])
        agent["why"] = box["why"]
        agent["reports_to"] = up_of(box)
        agent["reviews"] = box["checks"]
        agent["hands_off_to"] = box["hands"]
        for key, empty in (("role", name), ("purpose", _purpose(box)), ("output", [])):
            agent.setdefault(key, empty)
        # a box that was in the file keeps every key it had; a new one gets the fields in the card's order
        return agent if was is not None else {k: agent[k] for k in teams.AGENT_FIELDS if k in agent}

    # the roles the drawing leaves out: one that ran stays on the map, and so does one a group's title needs
    left = [a for a in old if a["name"] not in drawn]
    ran = set(ran or ())
    stays = {a["name"]: "ran" for a in left if a["name"] in ran}
    held = {}
    groups = [g for g in new[teams.GROUPS_FIELD] if isinstance(g, dict)] \
        if isinstance(new.get(teams.GROUPS_FIELD), list) else []
    for g in groups:
        sup = g.get("supervisor")
        if sup in by and sup not in drawn and sup not in stays:
            stays[sup] = "group"
            held[sup] = g

    def boss(a):
        """Who a role that stays reports to: its own boss while that one is on the map, else the next
        one up, else the owner."""
        up, seen = a.get("reports_to"), set()
        while up != teams.TOP and up not in drawn and up not in stays:
            if up in seen or up not in by:
                return teams.TOP
            seen.add(up)
            up = by[up].get("reports_to")
        return up

    def up_of(box):
        """Who a drawn box reports to: as drawn, but a saved box whose boss left the drawing and stays on
        the map keeps that boss (the drawing has no box to draw that line to)."""
        was = by.get(box["name"])
        return was["reports_to"] if was is not None and was.get("reports_to") in stays else box["up"]

    def under(sup):
        return [n for n, b in drawn.items() if up_of(b) == sup] + \
               [a["name"] for a in left if a["name"] in stays and boss(a) == sup]

    for g in groups:
        sup = g.get("supervisor")
        if sup not in by:
            continue
        if sup in drawn and up_of(drawn[sup]) != teams.TOP:
            errors.append(_group_said("dsv.heads", sup, g))
            continue
        if not under(sup):
            for a in left:
                if a["name"] not in stays and a.get("reports_to") == sup:
                    stays[a["name"]] = "group"
                    held[a["name"]] = g
        if not under(sup):
            errors.append(_group_said("dsv.nobodyUnder", sup, g))

    on_map = set(drawn) | set(stays)
    agents, happens = [], []
    for a in old:
        name = a["name"]
        if name in drawn:
            agents.append(agent_of(drawn[name], a))
        elif name in stays:
            keep = dict(a)                      # as it was; only a line to a role that left is taken off
            keep["reports_to"] = boss(a)
            for key in ("reviews", "hands_off_to"):
                if isinstance(keep.get(key), list):
                    keep[key] = [x for x in keep[key] if x in on_map]
            agents.append(keep)
            item = {"name": name, "what": "stays", "because": stays[name]}
            if stays[name] == "group":
                item["group"] = held[name].get("title") if isinstance(held[name].get("title"), str) else ""
            happens.append(item)
        else:
            shelf.append(teamfile.archive_item(a, today, str(step or a.get("phase") or "")))
            happens.append({"name": name, "what": "archived"})
    agents.extend(agent_of(b, None) for b in boxes if b["name"] not in by)
    if errors:
        raise Refused(400, errors[0], errors)
    if old and not agents:
        raise Refused(400, Said("dsv.noBoxes"))
    happens.extend({"name": n, "what": "back", "since": str(shelved[n].get("archived_on") or "")} for n in back)
    shelf = [x for x in shelf if x.get("name") not in back]
    new["agents"] = agents
    if shelf or teams.ARCHIVED_FIELD in new:
        new[teams.ARCHIVED_FIELD] = shelf
    aside = hints if hints is not None else [x for x in new.get(teams.SET_ASIDE_FIELD) or [] if isinstance(x, dict)]
    aside = [x for x in aside if x.get("box") in on_map]
    if aside or teams.SET_ASIDE_FIELD in new:
        new[teams.SET_ASIDE_FIELD] = aside
    if "updated" in new:
        new["updated"] = today
    return new, happens


def _role_key(x):
    """One entry of "agents" or "archived" as lost() counts it: its name, or its whole text when it has
    no name (so an entry that is not a role is still counted)."""
    return x["name"] if isinstance(x, dict) and isinstance(x.get("name"), str) else json.dumps(x, sort_keys=True)


def lost(doc, new):
    """Never reset, checked on every save: what the old file held that the new one does not. [] is the
    only answer that lets a save go on.
    - every top level key but the four a save may change ("agents", "archived", "set_aside",
      "updated"), the groups and their titles among them, with its value as it was;
    - every entry of "agents" and "archived", counted: two entries are still two, and an entry that is
      not a role is still there;
    - what is in them: a role still on the map keeps every key it had and its name, role, purpose,
      phase and output; a role that goes to the archive goes as it was; an archived role stays as it
      was, or comes back with every agent field it had."""
    out = [k for k in doc if k not in ("agents", teams.ARCHIVED_FIELD, teams.SET_ASIDE_FIELD, "updated")
           and (k not in new or new[k] != doc[k])]

    def rows(d, key):
        return d[key] if isinstance(d.get(key), list) else ([] if d.get(key) is None else [d[key]])

    was = Counter(_role_key(x) for x in rows(doc, "agents") + rows(doc, teams.ARCHIVED_FIELD))
    now = Counter(_role_key(x) for x in rows(new, "agents") + rows(new, teams.ARCHIVED_FIELD))
    short = [k for k in was if now[k] < was[k]]
    out.extend(short)
    on_map = {x["name"]: x for x in _named(rows(new, "agents"))}
    shelf = {x["name"]: x for x in _named(rows(new, teams.ARCHIVED_FIELD))}
    for a in _named(rows(doc, "agents")):
        name = a["name"]
        if name in short:
            continue
        if name in on_map:
            n = on_map[name]
            out.extend("%s: %s" % (name, k) for k in a if k not in n or (k in KEPT and n[k] != a[k]))
        elif name in shelf:
            out.extend("%s: %s" % (name, k) for k in a if k not in shelf[name] or shelf[name][k] != a[k])
    for x in _named(rows(doc, teams.ARCHIVED_FIELD)):
        name = x["name"]
        if name in short:
            continue
        if name in shelf:
            if shelf[name] != x:
                out.append(Kept("dsv.archivedFields", name=name))
        elif name in on_map:
            n = on_map[name]
            out.extend("%s: %s" % (name, k) for k in teams.AGENT_FIELDS
                       if k in x and (k not in n or (k in ("name", "role", "purpose", "output") and n[k] != x[k])))
    return out


def _now(path):
    """The team file as it is now, or None when it cannot be read."""
    try:
        return json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError, RecursionError):
        return None


def _run_going(test_run_file):
    try:
        with open(Path(test_run_file or config.TEST_RUN_FILE), "r", encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(rec, dict) and rec.get("complete") is False


def _has_test_items(doc):
    return any(isinstance(o, dict) and "test" in o
               for a in doc.get("agents") or [] if isinstance(a, dict)
               for o in (a.get("output") if isinstance(a.get("output"), list) else []))


def new_team(pid, projects_doc=None, today=None):
    """M7 Step 8.3.1: the team file a project with none gets from its first drawing, before the drawing
    is laid on it (as the starter's small team, tools/starter.py _small_team, without its supervisor:
    the drawing says who is on it). The card stays as it was: its one phase is the card's own step
    when that names one, else dsv.newPhase; the status line is the card's own phase words when they fit, else
    dsv.onBoard. Both are said in the board's language at save time (Step 13 round 8b) and stay as saved."""
    entry = next((p for p in (projects_doc or {}).get("projects") or []
                  if isinstance(p, dict) and p.get("id") == pid), {})
    own = " ".join(entry.get("phase").split()) if isinstance(entry.get("phase"), str) else ""
    usable = bool(own) and own.lower() != "unknown" and starter.text_problem(own, 120) is None
    phase = own if usable and teamlive.step_id(own) else say("dsv.newPhase")
    name = entry.get("name") if isinstance(entry.get("name"), str) and entry.get("name").strip() else pid
    status = own if usable and starter.text_problem(own, teams.STATUS_MAX) is None else say("dsv.onBoard", name=name)
    return {"project": pid, "phases": [phase], "current_step": phase, "current_step_since": starter.utc_now(),
            "status_line": status, "progress": 0, "progress_tag": "estimate",
            "updated": today or dt.date.today().isoformat(), "agents": []}


def save(path, req, projects_doc=None, test_run_file=None, today=None, leftovers=None, ran=None):
    """Write the drawing in req into the team file at path. ran: the names of the roles that have ever
    run, or a function (the file's agents, its phases) that gives them; they stay on the map whatever
    the drawing leaves out. Returns {"ok": True, "changed", "agents", "stays", "archived", "back",
    "team"}: the names on the map, what happened to each role that left the drawing or came back, and
    the facts of every agent as saved (the base of the page's next save, each with its "role").
    Raises Refused: 400 a bad drawing or a team the validator refuses; 404 no team file; 409 the team
    file is broken, the team changed ("stale"), the save needs a yes first ("ask"), or a test run is
    going; 503 the disk said no. M7 Step 8.3.1: a project with no team file gets one (new_team) with
    the drawing laid on it; it is never written over a file that appeared in the meantime."""
    path = Path(path)
    with _LOCK:
        try:
            raw = path.read_bytes().decode("utf-8-sig")
        except FileNotFoundError:
            raw = None                      # no team file yet: the first drawing makes it
        except (OSError, UnicodeDecodeError):
            raise Refused(404, Said("dsv.noReadableFile"))
        fresh = raw is None
        if fresh:
            doc = new_team(path.stem, projects_doc, today)
        else:
            try:
                doc = json.loads(raw)
            except (ValueError, RecursionError):
                raise Refused(409, Said("dsv.badJson"))
        boxes = read_design(req)
        if fresh and not boxes:             # an empty drawing makes no team file
            raise Refused(404, Said("dsv.noFileYet"))
        left = read_left(req) if req.get("left") is not None else None      # None: as the file has them
        _takes_a_drawing(doc)
        # a file the validator refuses takes no drawing: laid on a broken file, a drawing could drop
        # what the file holds twice or in a shape nobody reads (the lookups of outputs are not asked)
        broken = [] if fresh else teams.validate_text(raw, teams.display_path(path), path.stem, projects_doc,
                                                      test_run_file, check_outputs=False)
        if broken:
            words = [p["reason"] for p in broken]
            raise Refused(409, Said("dsv.fileProblem", problem=words[0]), words)
        if changed_since(doc, req.get("base")):
            raise _stale(doc)
        new, happens = merge(doc, boxes, today, ran(doc["agents"], doc["phases"]) if callable(ran) else ran, left)
        missing = lost(doc, new)
        if missing:
            raise Refused(500, Said("dsv.wouldDrop", what=", ".join(missing)))
        text = json.dumps(new, indent=2, ensure_ascii=False) + "\n"
        answer = {"ok": True, "changed": text != raw, "agents": [a["name"] for a in new["agents"]],
                  "team": _rows(new), "left": new.get(teams.SET_ASIDE_FIELD) or []}
        for what in ("stays", "archived", "back"):
            answer[what] = [h["name"] for h in happens if h["what"] == what]
        if text == raw:
            return answer
        if _has_test_items(new) and _run_going(test_run_file):
            raise Refused(409, Said("dsv.testRun"))
        problems = teams.validate_text(text, teams.display_path(path), path.stem, projects_doc, test_run_file)
        if problems:
            words = [p["reason"] for p in problems]
            raise Refused(400, words[0], words)
        if happens and req.get("agreed") != happens:
            raise Refused(409, ASK, more={"ask": happens})
        if (path.exists() if fresh else not teamfile.still_as_read(path, raw)):
            raise _stale(_now(path))            # somebody saved it while this save was being checked
        if not fresh:
            try:
                with open(path, "r+b"):         # can it be written at all? Asked before anything is put on the disk
                    pass
                teamfile.keep_old_copy(path, leftovers)
            except OSError as exc:
                raise Refused(503, Said("dsv.unwritten", error=type(exc).__name__))
        tmp = path.with_name(path.name + ".design.tmp")
        try:
            if fresh:                           # a new install may have no teams folder yet: made here, one level
                path.parent.mkdir(exist_ok=True)    # only, inside the data folder that holds it (never its parents)
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            if fresh and path.exists():         # made by somebody else a moment ago: never written over
                teamfile.set_aside(tmp, leftovers)
                raise _stale(_now(path))
            teamfile.replace_file(tmp, path)
        except (OSError, ValueError) as exc:
            teamfile.set_aside(tmp, leftovers)   # never left beside the team files, never deleted
            raise Refused(503, Said("dsv.unwritten", error=type(exc).__name__))
        return answer
