"""NOW.md and the log (M7 Step 8.6, 2026-11-18): every Crew Board project runs in ONE chat, and
these two files in the project's own folder are that chat's memory.

- NOW.md: about 20 lines, rewritten each time (atomic): where we are, what is next, what waits for the
  person. Mechanical facts only, from files the project already keeps: the team file (the step, the
  plan's steps, the plan file's name) and the log's own headings (the last verdict). Never chat text
  (a verdict's note goes to the log only), never personal data, never secrets.
- The log (the team file's log_file, else LOG.md): grows by one dated entry (a "## " heading) at every
  verdict and at every step start. It is searched when needed and never read whole.

After a /clear or a shrink the chat reads MAP.md first when the folder has one (NOW.md's list then starts
with it), then NOW.md and the newest 3 log entries, and opens other files only when a job needs them. pickup()
reads exactly those two files (the log from its end, a chunk at a time), so the cost is the same on
day 1 and day 100.

When they are written: at go and at every "next" (tools/starter.py calls start()), at every verdict (the
chat runs the verdict command below), and just before Claude Code shrinks a full chat (hooks/now_hook.py
calls write_now(), NOW.md only).

    python tools/now.py verdict --project <id> --step <id> --round <n> pass|sent-back [--note "<one line>"]
        [--rung fix|diagnose|rollback|rebuild-failed]
    python tools/now.py write --project <id>

The rung goes with a sent back only, and says what comes next, since a round number cannot tell it: fix
(the default: fix what was found, then check it again), diagnose (sent back again: look for the cause
before trying again), rollback (the step starts over from its beginning), rebuild-failed (it started over
and was sent back again: the only rung that waits for the person). It is kept in the log entry as its own
line ("- Rung: rollback."), so a later rewrite of NOW.md says the same.
    python tools/now.py read --project <id>

A person's own NOW.md or LOG.md is never written to: Crew Board's files carry a mark line, and a file
without it makes ours NOW-<project id>.md (or LOG-<project id>.md).

NOW.md and the log always agree: at a verdict or a step start NOW.md is written first (already counting
the new entry), then the entry is added. A NOW.md that cannot be written stops the entry too, so a retry
never adds a second one; an entry that cannot be added after NOW.md was written is said as exactly that.
"""

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from server import config, projects, room, starter, teamlive, teams  # noqa: E402

NEWEST = 3                       # entries read after a clear
NOTE_MAX = 600                   # a verdict's note: one line
CHUNK = 64 * 1024                # the log is read from its end, this much at a time
TRIES, WAIT = 40, 0.025          # a file busy for a moment (another writer, an editor, OneDrive): about 1 s
WORDS = {"pass": "passed", "passed": "passed", "sent-back": "sent back", "sent_back": "sent back"}
WHY = {"go": "at go", "start": "at the start of a step", "verdict": "at a verdict",
       "shrink": "just before Claude Code shrank the chat", "ask": "on request"}
ENTRY = re.compile(r"^## Step (\S+) (?:verdict, round (\d+): (passed|sent back)|started) "
                   r"\((\d{4}-\d\d-\d\d \d\d:\d\d)\)[ \t]*$")
_SECTION = re.compile(r"^## (.+?)\s*$")
RUNGS = ("fix", "diagnose", "rollback", "rebuild-failed")
_RUNG = re.compile(r"^- Rung: (fix|diagnose|rollback|rebuild-failed)\.[ \t\r]*$", re.M)


class Refused(Exception):
    """Nothing was written; the message says why."""


class HalfSaved(Refused):
    """NOW.md was rewritten but the log entry was not added; the message says exactly that."""


def data_dir():
    return Path(os.environ.get("COS_DATA_DIR") or config.DATA_DIR)


def stamp(now=None):
    """Local time as "YYYY-MM-DD HH:MM" (no percent format)."""
    return (now or dt.datetime.now()).isoformat(timespec="minutes").replace("T", " ")


def mark(kind, pid):
    return "%s Written by Crew Board; %s -->" % (
        room.mark_head(kind, pid), "rewritten each time, the log keeps the history." if kind == "now"
        else "newest entries at the end. Search it; never read it whole.")


def head_of(path):
    """The start of a file as text, or None when there is no file. A file busy for a moment (another
    writer swapping it, an editor, OneDrive) is read again for about a second; still busy, Refused: it is
    never taken for a person's own file, so no second NOW-<id>.md is made beside it."""
    for n in range(TRIES):
        try:
            with open(path, "rb") as f:
                return f.read(4096).decode("utf-8", "replace")
        except FileNotFoundError:
            return None
        except OSError:
            if n == TRIES - 1:
                raise Refused("%s is open in another program; try again in a moment." % Path(path).name)
            time.sleep(WAIT)


def own_file(folder, base, pid):
    """NOW.md or LOG.md in the folder, or NOW-<id>.md (then -2, -3) when the file there is the person's
    own (no mark line, or a folder of that name): theirs is never written to."""
    want = room.mark_head(base.lower(), pid)
    for name in room.file_names(base, pid):
        p = Path(folder) / name
        if p.is_dir():
            continue
        head = head_of(p)
        if head is None or want in head:
            return p
    raise Refused("No free name for %s in %s." % (base, folder))


# ------------------------------------------------------------------ the project's facts

def read_team(pid, data=None):
    p = Path(data or data_dir()) / "teams" / (pid + ".json")
    try:
        return json.loads(p.read_bytes().decode("utf-8-sig"))
    except FileNotFoundError:
        raise Refused("Project %s has no team file." % pid)
    except (OSError, ValueError, UnicodeDecodeError):
        raise Refused("The team file of %s cannot be read; run tools/validate_team.py on it." % pid)


def project_entry(pid, data=None):
    p = Path(data or data_dir()) / "projects.yaml"
    try:
        doc = projects.load_projects_checked(p)[0]
    except (projects.ProjectsFileError, OSError, UnicodeDecodeError):
        return {}
    return next((x for x in doc.get("projects") or [] if isinstance(x, dict) and x.get("id") == pid), {})


def project_folder(pid, data=None):
    """The project's own folder: its first folder in projects.yaml, else the starter's record."""
    raw = [f for f in project_entry(pid, data).get("folders") or [] if isinstance(f, str) and f.strip()]
    if raw:
        return Path(raw[0])
    try:
        doc = starter.load(Path(data or data_dir()))
    except Exception:
        doc = {}
    own = starter.project_folders(doc).get(pid)
    if own:
        return Path(own)
    raise Refused("Project %s has no folder on the board." % pid)


def log_path(pid, folder, team):
    """The team file's log_file (inside the folder), else Crew Board's own LOG.md."""
    rel = team.get("log_file")
    if teams.md_path_ok(rel):
        return Path(folder) / rel.strip()
    return own_file(folder, "LOG", pid)


def newest_entries(path, n=NEWEST):
    """The newest n entries of a log, oldest first: each is the text from a line starting with "## " up
    to the next one. Read from the file's end a chunk at a time, so a long log is never read whole."""
    try:
        f = open(path, "rb")
    except OSError:
        return []
    with f:
        size = os.fstat(f.fileno()).st_size
        want, got = CHUNK, b""
        while True:
            start = max(0, size - want)
            f.seek(start)
            got = f.read(size - start)
            text = got.decode("utf-8", "replace")
            if start > 0:
                cut = text.find("\n")
                text = text[cut + 1:] if cut >= 0 else ""
            lines = text.splitlines()
            heads = [i for i, ln in enumerate(lines) if ln.startswith("## ")]
            if len(heads) > n or start == 0:
                break
            want *= 2
    heads = heads[-n:]
    out = []
    for k, i in enumerate(heads):
        end = heads[k + 1] if k + 1 < len(heads) else len(lines)
        out.append("\n".join(lines[i:end]).rstrip() + "\n")
    return out


def parse_entry(entry):
    """(kind, step id, round, word, time, rung) of an entry this tool wrote, or None. rung: a sent back's
    "- Rung: <word>." line, else None (every entry written before Step 10 reads as None)."""
    m = ENTRY.match((entry or "").split("\n", 1)[0])
    if not m:
        return None
    step, rnd, word, when = m.groups()
    r = _RUNG.search(entry) if word == "sent back" else None
    return ("verdict" if word else "start", step, int(rnd) if rnd else None, word, when, r.group(1) if r else None)


def following_step(team, current):
    phases = [p for p in team.get("phases") or [] if isinstance(p, str)]
    done = {m.get("title") for m in team.get("milestones") or [] if isinstance(m, dict) and m.get("done")}
    if current not in phases:
        return None
    return next((p for p in phases[phases.index(current) + 1:] if p not in done), None)


def next_and_waits(team, newest):
    """(what is next, what waits for the person) from the step and the newest entry this tool wrote."""
    cur = team.get("current_step") or ""
    cid = teamlive.step_id(cur) or cur
    last = next((e for e in (parse_entry(x) for x in reversed(newest)) if e), None)
    idle = "Nothing right now: the team is working."
    if not cur:
        return "No step is set yet: say \"next step\" to start one.", "Your word on the first step."
    if last is None or not teamlive.same_step(last[1], cid) or last[0] == "start":
        return "Step %s round 1: the team works on it." % cid, idle
    _, _, rnd, word, _, rung = last
    if word == "passed":
        after = following_step(team, cur)
        then = ("then \"next step\" starts %s." % after) if after else "it is the plan's last step."
        return "Your check of Step %s; %s" % (cid, then), "Your check of Step %s." % cid
    # Step 17: what happened and what is next, in plain words; no role, no order of work. A round number
    # cannot tell a rung (rounds past 3 are often parts, a fresh start has its own rounds), so only the
    # verdict's rung says it; none given is a plain fix round. Only rebuild-failed waits for the person.
    if rung == "diagnose":
        return ("Step %s: sent back again; look for the cause before trying again." % cid), idle
    if rung == "rollback":
        return ("Step %s: it starts over from the beginning of the step." % cid), idle
    if rung == "rebuild-failed":
        return ("Step %s: the work is stopped until you decide." % cid,
                "Your call on Step %s: it started over and was sent back again, so the plan needs your decision."
                % cid)
    return ("Step %s round %d: fix what was found, then check it again." % (cid, (rnd or 1) + 1)), idle


def now_text(pid, name, team, newest, log_name, why, now=None, has_map=False):
    """NOW.md's lines (about 20): facts from the team file and the log's headings only. Step 17: HAS_MAP
    (the project's folder has a MAP.md) puts "Read MAP.md first." at the top of the after-/clear list."""
    cur = team.get("current_step") or "none set yet"
    since = str(team.get("current_step_since") or "")[:10]
    ms = [m for m in team.get("milestones") or [] if isinstance(m, dict)]
    done = sum(1 for m in ms if m.get("done"))
    last = next((e for e in (parse_entry(x) for x in reversed(newest)) if e and e[0] == "verdict"), None)
    verdict = ("Step %s round %d, %s (%s)" % (last[1], last[2], last[3], last[4])) if last else \
        "none in the newest %d log entries" % NEWEST
    nxt, waits = next_and_waits(team, newest)
    plan = team.get("plan_file") or "PLAN.md"
    heads = [e.split("\n", 1)[0][3:].strip() for e in newest]
    lines = ["# NOW: %s" % name, mark("now", pid), "Written %s, %s." % (stamp(now), WHY.get(why, why)), "",
             "## Where we are",
             "- Step: " + cur + ((" (since %s)" % since) if since else ""),
             "- Last verdict: %s" % verdict,
             "- Steps done: %d of %d" % (done, len(ms)),
             "- Plan: %s (search it for a step; never read it whole)" % plan, "",
             "## What is next", "- %s" % nxt, "",
             "## What waits for you", "- %s" % waits, "",
             "## After a /clear or a shrink"] + (["- Read MAP.md first."] if has_map else []) + [
             "- Read this file and the newest %d entries of %s (each entry starts with \"## \"); open other "
             "files only when a job needs them." % (NEWEST, log_name),
             "- Older entries: search %s for a word; never read it whole." % log_name,
             "- The newest entries now:"]
    lines += ["  - %s" % h for h in heads] or ["  - none yet"]
    return lines


def _eol(path):
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 4096))
            return "\r\n" if b"\r\n" in f.read() else "\n"
    except OSError:
        return "\n"


def _rel(path, folder):
    try:
        return Path(path).relative_to(folder).as_posix()
    except ValueError:
        return Path(path).name


def _park(tmp):
    """A temp file that could not be swapped in is moved to the leftovers folder (never deleted, never
    left in the person's folder)."""
    if not tmp.exists():
        return
    try:
        dest = config.leftovers_dir() / "now-temp"
        dest.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp), str(dest / tmp.name))
    except OSError:
        pass


def _swap(target, text):
    """Write text to target atomically: this writer's own temp file beside it, then one swap. A swap
    refused for a moment is tried again for about a second; refused for good (a read-only or locked
    NOW.md), the temp file goes to the leftovers folder and Refused says so. Any other error moves the
    temp file the same way and is raised."""
    tmp = target.with_name("%s.%d-%s.crew-tmp" % (target.name, os.getpid(), uuid.uuid4().hex[:8]))
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        for n in range(TRIES):
            try:
                os.replace(tmp, target)
                return
            except PermissionError:
                if n == TRIES - 1:
                    raise
                time.sleep(WAIT)
    except PermissionError:
        _park(tmp)
        raise Refused("%s cannot be rewritten: it is read-only or open in another program." % target.name)
    except OSError:
        _park(tmp)
        raise


def write_now(pid, why="ask", folder=None, data=None, now=None, team=None, log=None, extra=None):
    """Rewrite NOW.md (atomic) from the team file and the log's newest entries. extra: an entry about to
    be added to the log (record() writes NOW.md first, so it already counts it). Returns its path."""
    team = team if team is not None else read_team(pid, data)
    folder = Path(folder) if folder else project_folder(pid, data)
    if not folder.is_dir():
        raise Refused("The folder of %s is not there: %s" % (pid, folder))
    log = log if log is not None else log_path(pid, folder, team)
    name = project_entry(pid, data).get("name") or pid
    newest = newest_entries(log)
    if extra:
        newest = (newest + [extra])[-NEWEST:]
    lines = now_text(pid, name, team, newest, _rel(log, folder), why, now, (folder / "MAP.md").is_file())
    target = own_file(folder, "NOW", pid)
    head = head_of(target)
    eol = "\r\n" if head and "\r\n" in head else "\n"
    _swap(target, eol.join(lines) + eol)
    return target


def append_entry(log, pid, heading, body, name):
    """One dated entry at the end of the log (made with its title and mark line when it is new)."""
    if not log.exists():
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "w", encoding="utf-8", newline="") as f:
            f.write("# %s: log\n%s\n" % (name, mark("log", pid)))
    eol = _eol(log)
    with open(log, "rb") as f:
        f.seek(max(0, os.fstat(f.fileno()).st_size - 1))
        ends = f.read() in (b"\n", b"")
    text = ("" if ends else eol) + eol + eol.join([heading, ""] + body) + eol
    with open(log, "a", encoding="utf-8", newline="") as f:
        f.write(text)
    return log


def clean_note(note):
    """A verdict's note: one line, no long dash, secrets masked (the hook's own redaction)."""
    if note is None or not str(note).strip():
        return None
    problem = starter.text_problem(note, NOTE_MAX)
    if problem:
        raise Refused("The note cannot be used: %s." % problem)
    from server import activity
    return activity.hook.redact(" ".join(note.split()))


def record(pid, kind, step=None, rnd=None, word=None, note=None, folder=None, data=None, now=None, rung=None):
    """NOW.md (already counting the new entry), then one log entry. kind "go" or "start" (go and next: the
    team file's current step) or "verdict" (step, round and word given; rung, one of RUNGS, only with a
    sent back). Returns (NOW.md path, log path). NOW.md not written: Refused or OSError, and no entry.
    NOW.md written but the entry not added: HalfSaved, which says so; running it again adds the entry
    once."""
    team = read_team(pid, data)
    folder = Path(folder) if folder else project_folder(pid, data)
    if not folder.is_dir():
        raise Refused("The folder of %s is not there: %s" % (pid, folder))
    name = project_entry(pid, data).get("name") or pid
    cur = team.get("current_step") or ""
    note = clean_note(note)
    if kind in ("go", "start"):
        sid = teamlive.step_id(cur)
        if sid is None:
            raise Refused("The team file has no current step with an id.")
        heading = "## Step %s started (%s)" % (sid, stamp(now))
        body = ["- Step: %s." % cur]
    else:
        phase = teamlive.phase_for(team.get("phases") or [], step)
        if phase is None:
            raise Refused("%s is not in the plan." % step)
        w = WORDS.get(str(word or "").strip().lower())
        if w is None:
            raise Refused("The verdict is pass or sent-back.")
        try:
            rnd = int(rnd)
        except (TypeError, ValueError):
            raise Refused("The round is a whole number, like 1.")
        if rnd < 1:
            raise Refused("The round is a whole number, like 1.")
        if rung is not None:
            rung = str(rung).strip().lower().replace("_", "-")
            if rung not in RUNGS:
                raise Refused("The rung is fix, diagnose, rollback or rebuild-failed.")
            if w != "sent back":
                raise Refused("A rung goes with a sent back only.")
        heading = "## Step %s verdict, round %d: %s (%s)" % (teamlive.step_id(phase) or step, rnd, w, stamp(now))
        body = ["- Step: %s." % phase] + (["- Rung: %s." % rung] if rung else [])
    if note:
        body.append("- Note: %s" % note)
    log = log_path(pid, folder, team)
    now_p = write_now(pid, kind if kind in ("go", "start") else "verdict", folder=folder, data=data, now=now,
                      team=team, log=log, extra="\n".join([heading, ""] + body) + "\n")
    try:
        append_entry(log, pid, heading, body, name)
    except OSError as exc:
        raise HalfSaved("%s was rewritten, but the entry was not added to %s: %s" % (now_p.name, log.name, exc))
    return now_p, log


# ------------------------------------------------------------------ after a clear

def pickup(now_path, log):
    """What a chat reads after a /clear or a shrink: NOW.md and the newest entries of the log, and no
    other file. {"now": text, "entries": [text, ...]}."""
    with open(now_path, "r", encoding="utf-8") as f:
        text = f.read()
    return {"now": text, "entries": newest_entries(log)}


def where_we_are(now, entries):
    """Rebuilds where the project stands from NOW.md's text and the newest entries alone:
    {"step", "last_verdict", "next", "waits", "newest"}."""
    sections, cur = {}, None
    for ln in now.splitlines():
        m = _SECTION.match(ln)
        if m:
            cur = sections.setdefault(m.group(1), [])
        elif cur is not None and ln.startswith("- "):
            cur.append(ln[2:])
    where = {k.split(": ", 1)[0]: k.split(": ", 1)[1] for k in sections.get("Where we are", []) if ": " in k}
    return {"step": where.get("Step"), "last_verdict": where.get("Last verdict"),
            "next": (sections.get("What is next") or [None])[0],
            "waits": (sections.get("What waits for you") or [None])[0],
            "newest": [e.split("\n", 1)[0][3:].strip() for e in entries]}


# ------------------------------------------------------------------ the command

def main(argv, out=None):
    out = out or sys.stdout
    ap = argparse.ArgumentParser(prog="now.py", description="NOW.md and the log (M7 Step 8.6).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("verdict")
    p.add_argument("word")
    p.add_argument("--project", required=True)
    p.add_argument("--step", required=True)
    p.add_argument("--round", required=True)
    p.add_argument("--note")
    p.add_argument("--rung")
    for name in ("write", "read"):
        sub.add_parser(name).add_argument("--project", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "verdict":
            now_p, log = record(args.project, "verdict", args.step, args.round, args.word, args.note,
                                rung=args.rung)
            print("Memory saved: %s rewritten, one entry added to %s." % (now_p.name, log.name), file=out)
        elif args.cmd == "write":
            print("Memory saved: %s rewritten." % write_now(args.project, "ask").name, file=out)
        else:
            team = read_team(args.project)
            folder = project_folder(args.project)
            now_p = own_file(folder, "NOW", args.project)
            if not now_p.is_file():
                print("No NOW.md yet for %s: it is written at go and at every verdict." % args.project, file=out)
                return 1
            got = pickup(now_p, log_path(args.project, folder, team))
            print(got["now"].rstrip(), file=out)
            for e in got["entries"]:
                print("\n" + e.rstrip(), file=out)
    except HalfSaved as exc:
        print("Memory partly saved: %s. Run the same command again: it adds the entry once." % exc, file=out)
        return 1
    except (Refused, OSError) as exc:
        print("Nothing was written: %s" % exc, file=out)
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    sys.exit(main(sys.argv[1:]))
