"""One-time mover (M7): shows what would move from data/projects.yaml into one team file
per project, data/teams/<project-id>.json. DRY RUN ONLY: it reads projects.yaml and
writes nothing.

Usage:
    python tools/move_to_teams.py [--json]

For each project it prints the draft team file it would write (progress, progress_note as
status_line, milestones, planned_agents as agents), what it cannot carry over (the
"match" rules of planned_agents, progress_source, and every other projects.yaml field,
which stays there), and the validator's errors on the draft, checked in memory. Those
errors are labeled "draft for data/teams/<id>.json": their line numbers are lines of the
draft (shown in full with --json), not of a file on disk. planned_agents have no purpose, why or model, so every draft
fails until a person fills those in; the errors are shown as they are.

--json also prints each draft in full. There is no --apply yet: writing the team files and
trimming projects.yaml is a later step, and it backs up projects.yaml to the leftovers
folder first. COS_DATA_DIR points the mover at another data folder (the tests use copies).
"""

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import board, config, projects, teams  # noqa: E402  (needs ROOT on sys.path)

ROLE_WORDS = ("builder", "critic", "skeptic", "designer", "overseer")
# The projects.yaml fields that move into the team file (progress_source is listed as lost
# on its own). Every other field of a project stays in projects.yaml and is listed under
# "cannot carry over".
MOVED = ("id", "progress", "progress_note", "progress_source", "milestones", "planned_agents")
STAYS_NOTE = {"phase": "copied as the only phase, and also stays",
              "status": "used for progress, and also stays"}


def _date(v):
    return projects._date_str(v)


def draft_for(p, today):
    """(draft team file as a dict, notes, lost): notes say what was guessed or left empty,
    lost lists what the team file has no place for."""
    notes, lost = [], []
    pid = p.get("id")
    phase = str(p.get("phase") or "").strip()
    if phase and phase.lower() != "unknown":
        phases = [phase]
        notes.append("phases: the one phase line of projects.yaml, as the only phase")
    else:
        phases = []
        notes.append("phases: projects.yaml has no known phase, so phases is left empty")
    status_line = str(p.get("progress_note") or "").strip()
    if not status_line:
        notes.append("status_line: no progress_note in projects.yaml, left empty")
    ms = [m for m in p.get("milestones") or [] if isinstance(m, dict)]
    milestones = [{"title": m.get("title"), "done": _date(m.get("done")), "due": _date(m.get("due"))}
                  for m in ms]
    done_n = sum(1 for m in milestones if m["done"])
    progress, source = board.progress_of(p, done_n, len(milestones))
    if progress is None:
        notes.append("progress: %s with nothing to count, left empty" % _q(p.get("progress")))
    elif source == "milestones":
        notes.append("progress: %d, counted from %d of %d milestones, as the board shows it"
                     % (progress, done_n, len(milestones)))
    if p.get("progress_source") is not None:
        lost.append("progress_source %s (a team file has progress_tag instead)"
                    % _q(p.get("progress_source")))
    agents = []
    planned = [a for a in p.get("planned_agents") or [] if isinstance(a, dict)]
    lead = next((a.get("name") for a in planned
                 if isinstance(a.get("match"), dict) and a["match"].get("main_session")), None)
    for a in planned:
        name = a.get("name")
        match = a.get("match")
        is_lead = name == lead
        role = "overseer" if is_lead else (str(name).lower() if str(name).lower() in ROLE_WORDS else "")
        agents.append({
            "name": name,
            "role": role,
            "model": "",
            "purpose": "",
            "why": "",
            "phase": phases[0] if phases else "",
            "reports_to": teams.TOP if (is_lead or not lead) else lead,
            "reviews": [],
            "hands_off_to": [],
            "output": [],
        })
        if match is not None:
            lost.append("planned agent %s: match %s" % (_q(name), json.dumps(match, sort_keys=True)))
    notes_for = dict(STAYS_NOTE) if phases else {k: v for k, v in STAYS_NOTE.items() if k != "phase"}
    stays = ["%s (%s)" % (k, notes_for[k]) if k in notes_for else k for k in p if k not in MOVED]
    if stays:
        lost.append("fields that stay in projects.yaml (a team file has no place for them): "
                    + ", ".join(stays))
    if lead:
        notes.append("agents: %s (the main session) is the top; the others report to it" % _q(lead))
    draft = {
        "project": pid,
        "phases": phases,
        "status_line": status_line,
        "progress": progress,
        "progress_tag": "done" if source == "done" else "estimate",
        "updated": today,
        "milestones": milestones,
        "agents": agents,
    }
    return draft, notes, lost


def _q(v):
    return json.dumps(v, ensure_ascii=False)


def report(doc, today, show_json=False, out=print):
    """Print the dry run for every project. Returns (projects, drafts with errors)."""
    plist = [p for p in doc.get("projects") or [] if isinstance(p, dict) and p.get("id")]
    failing = 0
    out("DRY RUN: nothing is written. Source: %s" % teams.display_path(config.PROJECTS_FILE))
    out("")
    for p in plist:
        pid = p["id"]
        target = Path(config.TEAMS_DIR) / ("%s.json" % pid)
        draft, notes, lost = draft_for(p, today)
        text = json.dumps(draft, indent=2, ensure_ascii=False) + "\n"
        path_shown = teams.display_path(target)
        # The draft's line numbers are lines of the draft, not of a file on disk.
        label = "draft for " + path_shown
        errors = teams.validate_text(text, label, pid, projects_doc=doc)
        exists = " (a team file already exists there; it would not be replaced)" if target.exists() else ""
        out("== %s (%s) -> %s, draft only%s" % (pid, p.get("name") or pid, path_shown, exists))
        out("  progress: %s, %s" % (draft["progress"] if draft["progress"] is not None else "none",
                                    draft["progress_tag"]))
        out("  status_line: %s" % (_q(draft["status_line"]) if draft["status_line"] else "none"))
        out("  phases: %s" % (", ".join(_q(x) for x in draft["phases"]) or "none"))
        out("  milestones: %s" % (", ".join(_q(m["title"]) for m in draft["milestones"]) or "none"))
        out("  agents: %s" % (", ".join(_q(a["name"]) for a in draft["agents"]) or "none"))
        for n in notes:
            out("  note: %s" % n)
        out("  cannot carry over:%s" % ("" if lost else " nothing"))
        for x in lost:
            out("    - %s" % x)
        if show_json:
            out("  draft:")
            for ln in text.rstrip("\n").split("\n"):
                out("    " + ln)
        if errors:
            failing += 1
            out("  validator on the draft: %d %s" % (len(errors), "error" if len(errors) == 1 else "errors"))
            for e in errors:
                for ln in teams.format_error(e).split("\n"):
                    out("    " + ln)
        else:
            out("  validator on the draft: clean")
        out("")
    out("%d projects, %d drafts with validator errors. Nothing was written." % (len(plist), failing))
    return len(plist), failing


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Dry run of the one-time move into team files.")
    ap.add_argument("--json", action="store_true", help="also print each draft in full")
    ap.add_argument("--apply", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.apply:
        print("--apply is not available in this step. Nothing was written.")
        return 2
    try:
        doc = projects.load_projects(config.PROJECTS_FILE)
    except Exception as exc:                    # missing file or broken YAML
        print("Cannot read %s: %s" % (teams.display_path(config.PROJECTS_FILE), exc.__class__.__name__))
        return 1
    report(doc, dt.date.today().isoformat(), show_json=args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
