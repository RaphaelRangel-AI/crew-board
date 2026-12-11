"""Step setup (M7 Step 4a): set a team file's current step by its id, write the step's roles
and links, check the result with the same rules as tools/validate_team.py, and print what
the board will show. Nothing is written when anything is wrong.

Usage:
    python tools/plan_step.py STEP [--project ID | --team FILE] [--roles a,b,c]
                              [--hands NAME=a,b] [--reviews NAME=a,b] [--reports NAME=boss]
                              [--check]

STEP      the step id from the phase list ("4a" picks "Step 4a: the plumbing"), or a whole
          phase name. A step the plan does not list is refused with "<id> is not in the
          plan. Add it?" and nothing changes: add the phase to "phases" first (with the
          user's yes), then run this again.
--project the project id; its file is data/teams/<id>.json (COS_DATA_DIR moves data/).
          Without --project and --team, the only team file in data/teams is used.
--team    a team file anywhere.
--roles   the roles (team file agent names) this step uses; each gets the step as its phase.
          Without it, the roles whose phase already is the step are the step's roles. A role
          the step does not use keeps its phase and shows grey on the map, "not used in this
          step". A role whose phase already is the step must be in --roles when --roles is
          given (its phase cannot say "not used" while it names the step). A step no role has
          needs --roles ("No role is planned for step 4b."). Leaving out the supervisor that
          runs the step prints a warning line.
--hands, --reviews, --reports
          the links of one role, replacing what it had: "--hands builder=critic",
          "--reviews skeptic=critic", "--reports probe-child=probe"; "--hands designer="
          for no hand-offs. Each may be given more than once.
--check   check and print only; write nothing.

The old file is copied to the leftovers folder (team-file-versions) before the new one
replaces it; nothing is deleted. While a unit test run is going (its record says it has not
ended) and the team file names a test, nothing is written: "a test run is in progress; try
again when it ends". Exit code 0 when the step is set (or --check found no problem), 1 when
nothing was written.
"""

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import config, teamfile, teamlive, teams  # noqa: E402  (needs ROOT on sys.path first)


class Refused(Exception):
    """Nothing is written; the message says why, in plain words."""


def _pairs(values, flag):
    out = {}
    for v in values or []:
        if "=" not in v:
            raise Refused('%s needs NAME=names, like %s builder=critic.' % (flag, flag))
        name, rest = v.split("=", 1)
        name = name.strip()
        out[name] = [x.strip() for x in rest.split(",") if x.strip()]
    return out


def team_path(project=None, team=None):
    if team:
        return Path(team)
    folder = Path(os.environ.get("COS_DATA_DIR") or config.DATA_DIR) / "teams"
    if project:
        return folder / (project + ".json")
    found = teams.team_files(folder)
    if len(found) == 1:
        return found[0]
    if not found:
        raise Refused("No team file in %s; name one with --team." % teams.display_path(folder))
    raise Refused("%d team files in %s; name the project with --project." % (
        len(found), teams.display_path(folder)))


def utc_now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def plan(doc, step, roles=None, hands=None, reviews=None, reports=None, today=None, now=None):
    """The new team file as a dict (doc is not changed). Raises Refused.
    M7 Step 4b: "current_step_since" is the UTC time the step was set (now): written when the step
    changes, and when the file does not say it yet (then it is the first time it is recorded,
    which step setup prints). The same step again keeps the time it has."""
    if not isinstance(doc, dict) or not isinstance(doc.get("phases"), list) \
            or not isinstance(doc.get("agents"), list):
        raise Refused("The team file has no phases or agents list; fix it with tools/validate_team.py first.")
    phase = teamlive.phase_for([p for p in doc["phases"] if isinstance(p, str)], step)
    if phase is None:
        raise Refused("%s is not in the plan. Add it?" % step)
    new = json.loads(json.dumps(doc))
    agents = [a for a in new["agents"] if isinstance(a, dict)]
    by = {a.get("name"): a for a in agents}
    for flag, table in (("--roles", {r: None for r in roles or []}), ("--hands", hands or {}),
                        ("--reviews", reviews or {}), ("--reports", reports or {})):
        for name in table:
            if name not in by:
                raise Refused('%s names "%s", which is not a role in the team file. Add the agent to '
                              'the team file first (with the user\'s yes).' % (flag, name))
    if roles is not None:
        if not roles:
            raise Refused("--roles is empty; a step uses at least one role.")
        left = [a["name"] for a in agents if a.get("phase") == phase and a["name"] not in roles]
        if left:
            one = len(left) == 1
            raise Refused('%s already %s "%s" as %s phase but %s not in --roles. Add %s to --roles, '
                          'or give %s another phase in the team file first.' % (
                              ", ".join(left), "has" if one else "have", phase, "its" if one else "their",
                              "is" if one else "are", "it" if one else "them", "it" if one else "them"))
        for name in roles:
            by[name]["phase"] = phase
    elif not any(a.get("phase") == phase for a in agents):
        # Round 2, D1: without --roles the step's roles are those already on it; with none, every
        # role, the supervisor too, would read "not used in this step".
        raise Refused("No role is planned for step %s. Give the step's roles with --roles." % (
            teamlive.step_id(phase) or phase))
    for name, names in (hands or {}).items():
        by[name]["hands_off_to"] = names
    for name, names in (reviews or {}).items():
        by[name]["reviews"] = names
    for name, names in (reports or {}).items():
        if len(names) != 1:
            raise Refused('--reports %s= needs exactly one name (an agent, or "owner").' % name)
        by[name]["reports_to"] = names[0]
    since = doc.get(teams.STEP_SINCE_FIELD)
    if doc.get(teams.STEP_FIELD) != phase or not isinstance(since, str) or not teams.STEP_SINCE.fullmatch(since):
        since = now or utc_now()
    out = {}
    for k, v in new.items():
        if k in (teams.STEP_FIELD, teams.STEP_SINCE_FIELD):
            continue
        out[k] = v
        if k == "phases":
            out[teams.STEP_FIELD] = phase
            out[teams.STEP_SINCE_FIELD] = since
    if teams.STEP_FIELD not in out:
        out[teams.STEP_FIELD] = phase
        out[teams.STEP_SINCE_FIELD] = since
    if "updated" in out:
        out["updated"] = today or dt.date.today().isoformat()
    return out


def board_words(doc):
    """What the board will show for this team file, as printed lines."""
    phase = doc.get(teams.STEP_FIELD)
    agents = [a for a in doc.get("agents") or [] if isinstance(a, dict)]
    # M7 Step 9c round 5 (S5, N4): an outside helper is never a role of the step and never "not used": it has
    # its own line
    helpers = [a["name"] for a in agents if teams.is_helper(a)]
    used = [a["name"] for a in agents if a.get("phase") == phase and a["name"] not in helpers]
    unused = [a["name"] for a in agents if a.get("phase") != phase and a["name"] not in helpers]
    lines = ["Current step: %s (step %s)." % (phase, teamlive.step_id(phase) or phase),
             "Roles in this step (%d): %s." % (len(used), ", ".join(used) or "none")]
    if helpers:
        lines.append("Helpers (%d), outside the plan's hand-offs: %s." % (len(helpers), ", ".join(helpers)))
    if doc.get(teams.STEP_SINCE_FIELD):
        lines.append("Step set at %s (UTC); a run that ended before it is not flagged as another step's."
                     % doc[teams.STEP_SINCE_FIELD])
    if unused:
        lines.append('Not used in this step (%d), grey on the map: %s.' % (len(unused), ", ".join(unused)))
    else:
        lines.append("Not used in this step: none.")
    lines.append("Links:")
    for a in agents:
        bits = []
        if a.get("reports_to"):
            bits.append("reports to %s" % a["reports_to"])
        if a.get("reviews"):
            bits.append("reviews %s" % ", ".join(a["reviews"]))
        if a.get("hands_off_to"):
            bits.append("hands off to %s" % ", ".join(a["hands_off_to"]))
        tag = " (outside helper)" if a["name"] in helpers else "" if a["name"] in used else " (not used)"
        lines.append("  %s%s: %s." % (a["name"], tag, "; ".join(bits) or "no links"))
    # The example names a role a chat launches (not the one under the owner, which is the chat).
    launched = [a["name"] for a in agents if a["name"] in used and a.get("reports_to") != "owner"]
    sid = teamlive.step_id(phase) or phase
    lines.append('Runs of this step are named "<role>: %s round <n>", for example "%s: %s round 1".' % (
        sid, (launched or used or ["builder"])[0], sid))
    return lines


def _has_test_items(doc):
    return any(isinstance(o, dict) and "test" in o
               for a in doc.get("agents") or [] if isinstance(a, dict)
               for o in (a.get("output") if isinstance(a.get("output"), list) else []))


def run_in_progress(path=None):
    """The start time of a unit test run that has not ended (the record says "complete":
    false), "" when it gives none, or None when no run is going."""
    try:
        with open(Path(path or config.TEST_RUN_FILE), "r", encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None
    if isinstance(rec, dict) and rec.get("complete") is False:
        return str(rec.get("started") or "")
    return None


def supervisor_warning(doc, roles):
    """A warning line when --roles leaves out the supervisor-type role that runs the step (its
    chat lights it on the map), else None. The plan may still want it, so it only warns."""
    if roles is None:
        return None
    agents = [a for a in doc.get("agents") or [] if isinstance(a, dict) and isinstance(a.get("name"), str)]
    sup = teamlive.planned_supervisor(agents)
    if sup is None or sup in roles:
        return None
    return ('Warning: --roles leaves out "%s", the supervisor that runs the step; it will show grey, "not used '
            'in this step", until its chat launches agents. Add it to --roles if the plan still wants it.' % sup)


def _copy_old(path):
    """Copy the old team file into the leftovers folder (server/teamfile.py, the one copy of this
    code). Raises Refused with a plain sentence when that cannot be done (round 2, D3); nothing is
    written then."""
    try:
        return teamfile.keep_old_copy(path)
    except OSError as exc:
        raise Refused("Nothing was written: the old team file cannot be kept in the leftovers folder %s (%s). "
                      "Check that folder, then run this again." % (
                          teams.display_path(teamfile.copies_dir()), exc.strerror or type(exc).__name__))


# os.replace, tried again for about a second when Windows still holds the file (M7 Step 4b.1, item A10):
# the one copy of it is server/teamfile.py, shared with the board's own Save (M7 Step 8.3 round 2).
REPLACE_TRIES = teamfile.REPLACE_TRIES
REPLACE_WAIT_S = teamfile.REPLACE_WAIT_S
_replace = teamfile.replace_file


def run(argv, out=None):
    out = out or sys.stdout
    ap = argparse.ArgumentParser(prog="plan_step.py", add_help=True,
                                 description="Set a team file's current step (M7 Step 4a).")
    ap.add_argument("step")
    ap.add_argument("--project")
    ap.add_argument("--team")
    ap.add_argument("--roles")
    ap.add_argument("--hands", action="append")
    ap.add_argument("--reviews", action="append")
    ap.add_argument("--reports", action="append")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    try:
        path = team_path(args.project, args.team)
        try:
            raw = path.read_bytes().decode("utf-8-sig")
        except OSError as exc:
            raise Refused("%s cannot be read (%s)." % (teams.display_path(path), exc.strerror))
        try:
            doc = json.loads(raw)
        except ValueError:
            raise Refused("%s is not valid JSON; run tools/validate_team.py on it first." % teams.display_path(path))
        roles = [r.strip() for r in args.roles.split(",") if r.strip()] if args.roles is not None else None
        new = plan(doc, args.step, roles, _pairs(args.hands, "--hands"),
                   _pairs(args.reviews, "--reviews"), _pairs(args.reports, "--reports"))
        text = json.dumps(new, indent=2, ensure_ascii=False) + "\n"
        # A test item is checked against the last unit run; while a run is going its record is
        # marked unfinished, so say that plainly instead of one error per test item.
        started = run_in_progress() if _has_test_items(new) else None
        if started is not None:
            # tests/run_tests.cmd is named only when this copy has it (teams.run_tests_cmd).
            cmd = teams.run_tests_cmd(ROOT)
            raise Refused("Nothing was written: a test run is in progress%s; try again when it ends.%s" % (
                " (started %s)" % started if started else "",
                " If no test run is going, run %s again first." % cmd if cmd else ""))
        errors = teams.validate_text(text, teams.display_path(path), path.stem)
        if errors:
            print("Nothing was written: the new team file would have %d %s." % (
                len(errors), "problem" if len(errors) == 1 else "problems"), file=out)
            for e in errors:
                print(teams.format_error(e), file=out)
            return 1
    except Refused as exc:
        print(str(exc), file=out)
        return 1
    warn = supervisor_warning(new, roles)
    if args.check:
        print("Check only, nothing written. %s would read:" % teams.display_path(path), file=out)
    else:
        if raw != text:
            # M7 Step 8.3 round 2: the board can save a drawing into this same file; a file somebody
            # saved since this tool read it is never overwritten
            if not teamfile.still_as_read(path, raw):
                print("Nothing was written: %s changed while this ran (the board or another tool saved it). "
                      "Run this again." % teams.display_path(path), file=out)
                return 1
            try:
                kept = _copy_old(path)
            except Refused as exc:
                print(str(exc), file=out)
                return 1
            tmp = path.with_name(path.name + ".plan-step.tmp")
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            _replace(tmp, path)
            # Paths with forward slashes, like every other message (round 3, D5).
            print("Written: %s (the old file is kept in %s)." % (teams.display_path(path), teams.display_path(kept)),
                  file=out)
            if doc.get(teams.STEP_FIELD) == new.get(teams.STEP_FIELD) and not doc.get(teams.STEP_SINCE_FIELD):
                print("The file did not say when step %s was set; %s is recorded now, the first time, not the "
                      "moment the step changed." % (teamlive.step_id(new[teams.STEP_FIELD]) or new[teams.STEP_FIELD],
                                                    new[teams.STEP_SINCE_FIELD]), file=out)
        else:
            print("No change: %s already reads this way." % teams.display_path(path), file=out)
        print("The board will show:", file=out)
    for ln in board_words(new):
        print(ln, file=out)
    if warn:
        print(warn, file=out)
    return 0


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    return run(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
