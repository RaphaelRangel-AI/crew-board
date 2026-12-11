"""PAUSED (M7 Step 4b.2.1, 2026-11-04): when the work is paused for the night, the board must
say so and never show paused work as working. The supervisor runs this tool; it writes the pause
into the team file, which the board reads.

Usage:
    python tools/pause.py on "for the night" [--project ID | --team FILE] [--check]
    python tools/pause.py off [--project ID | --team FILE] [--check]

on REASON  writes "paused": {"since": <UTC time now>, "reason": REASON} into the team file. The board
           then reads "Paused by you since HH:MM" on the card, "paused" on every box not running,
           "working, paused after this run" on a run still working, and "your turn" on a box whose
           open chat ended its turn. Refused when the file is already paused.
off        takes "paused" out and keeps the pause in "pauses" ({"from", "to", "reason"}, the newest
           40), so the paused time is never counted as worked time. Refused when it is not paused.
--project  the project id; its file is data/teams/<id>.json (COS_DATA_DIR moves data/). Without
           --project and --team, the only team file in data/teams is used.
--team     a team file anywhere.
--check    check and print only; write nothing.

The old file is copied to the leftovers folder (team-file-versions) before the new one replaces
it, as tools/plan_step.py does; nothing is deleted. Exit code 0 when written (or --check found no
problem), 1 when nothing was written."""

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from server import teamfile, teams  # noqa: E402
import plan_step  # noqa: E402  (team_path, _copy_old, _replace, Refused, utc_now)

Refused = plan_step.Refused


def _parse(ts):
    return dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def local_clock(ts):
    """A UTC time as the local clock reads it, "22:40"."""
    try:
        return _parse(ts).astimezone().strftime("%H:%M")
    except ValueError:
        return ts


def duration(a, b):
    try:
        s = int((_parse(b) - _parse(a)).total_seconds())
    except ValueError:
        return "?"
    if s < 60:
        return "under a minute"
    h, m = divmod(s // 60, 60)
    return ("%d h %d min" % (h, m) if h and m else "%d h" % h if h else "%d min" % m)


def pause(doc, reason, now=None):
    """The team file with the pause on (doc is not changed). Raises Refused."""
    if not isinstance(doc, dict) or not isinstance(doc.get("agents"), list):
        raise Refused("The team file has no agents list; fix it with tools/validate_team.py first.")
    cur = doc.get(teams.PAUSED_FIELD)
    if isinstance(cur, dict) and cur.get("since"):
        raise Refused("Nothing was written: the work is already paused since %s (%s). Run tools/pause.py off to resume it first."
                      % (local_clock(cur["since"]), cur.get("reason") or "no reason given"))
    reason = " ".join(str(reason or "").split())
    if not reason:
        raise Refused('Nothing was written: say why, like: python tools/pause.py on "for the night".')
    if len(reason) > teams.PAUSE_REASON_MAX:
        raise Refused("Nothing was written: the reason is %d characters; keep it to %d." % (len(reason), teams.PAUSE_REASON_MAX))
    new = json.loads(json.dumps(doc))
    new[teams.PAUSED_FIELD] = {"since": now or plan_step.utc_now(), "reason": reason}
    return new


def resume(doc, now=None):
    """The team file with the pause off and kept in pauses (doc is not changed). Raises Refused."""
    if not isinstance(doc, dict) or not isinstance(doc.get("agents"), list):
        raise Refused("The team file has no agents list; fix it with tools/validate_team.py first.")
    cur = doc.get(teams.PAUSED_FIELD)
    if not (isinstance(cur, dict) and cur.get("since")):
        raise Refused("Nothing was written: the work is not paused.")
    new = json.loads(json.dumps(doc))
    now = now or plan_step.utc_now()
    span = {"from": cur["since"], "to": max(cur["since"], now), "reason": cur.get("reason") or ""}
    past = [x for x in (new.get(teams.PAUSES_FIELD) or []) if isinstance(x, dict)]
    past.append(span)
    new[teams.PAUSES_FIELD] = past[-teams.PAUSES_KEEP:]
    del new[teams.PAUSED_FIELD]
    return new


def words(new, mode):
    p = new.get(teams.PAUSED_FIELD)
    if mode == "on":
        return ["Paused by you since %s (%s)." % (local_clock(p["since"]), p["reason"]),
                "The board reads: the card \"Paused by you since %s\"; every box not running \"paused\"; a run still "
                "working \"working, paused after this run\"; a box whose open chat ended its turn \"your turn\"." % local_clock(p["since"])]
    last = (new.get(teams.PAUSES_FIELD) or [])[-1]
    return ["Resumed. The pause lasted %s (since %s, %s); that time is not counted as worked."
            % (duration(last["from"], last["to"]), local_clock(last["from"]), last["reason"] or "no reason given")]


def run(argv, out=None):
    out = out or sys.stdout
    ap = argparse.ArgumentParser(prog="pause.py", add_help=True, description="Pause or resume the work on the board (M7 Step 4b.2.1).")
    ap.add_argument("mode", choices=("on", "off"))
    ap.add_argument("reason", nargs="?")
    ap.add_argument("--project")
    ap.add_argument("--team")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    try:
        path = plan_step.team_path(args.project, args.team)
        try:
            raw = path.read_bytes().decode("utf-8-sig")
        except OSError as exc:
            raise Refused("%s cannot be read (%s)." % (teams.display_path(path), exc.strerror))
        try:
            doc = json.loads(raw)
        except ValueError:
            raise Refused("%s is not valid JSON; run tools/validate_team.py on it first." % teams.display_path(path))
        if args.mode == "off" and args.reason:
            raise Refused("Nothing was written: off takes no reason.")
        new = pause(doc, args.reason) if args.mode == "on" else resume(doc)
        text = json.dumps(new, indent=2, ensure_ascii=False) + "\n"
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
    if args.check:
        print("Check only, nothing written. %s would read:" % teams.display_path(path), file=out)
    else:
        # M7 Step 8.3 round 2: a file somebody saved since this tool read it is never overwritten
        if not teamfile.still_as_read(path, raw):
            print("Nothing was written: %s changed while this ran (the board or another tool saved it). "
                  "Run this again." % teams.display_path(path), file=out)
            return 1
        try:
            kept = plan_step._copy_old(path)
        except Refused as exc:
            print(str(exc), file=out)
            return 1
        tmp = path.with_name(path.name + ".pause.tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        plan_step._replace(tmp, path)
        print("Written: %s (the old file is kept in %s)." % (teams.display_path(path), teams.display_path(kept)), file=out)
    for ln in words(new, args.mode):
        print(ln, file=out)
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
