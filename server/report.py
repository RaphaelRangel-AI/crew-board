"""The daily report (M7 Step 3f): Claude's own read of each project, in three places.

- Card line and header sentence: claude-haiku-5-5 writes one line per project (at most 64
  characters: what just happened, then what is next, in the project's own words) and one
  header sentence (at most 120 characters, at most three project names, no percentages).
  Trigger: the project's plan or log file changed (time or size) and has then been quiet for
  10 minutes (config.QUIET_TIMER_S). One batched call covers every due project.
- Drawer Report: claude-sonnet-5-5 writes four rows per project: Done since last time (up to
  3 points), Now (1), Next phase (1), You need to (up to 2); each point at most 100
  characters. Triggers: a new heading with "verdict" in it in the log, then the quiet timer
  (not every log change); the first board start of the day (logon: only the projects whose
  inputs changed since their last report); and the Refresh report button (that one project).
  One batched call per trigger.

Which files are a project's plan and log: project_files(). The token rule: each run reads
only what changed since that engine's last run (gather): the new log lines, the plan's next
list (a section found by its heading, no model), and activity facts (sessions, agent runs,
last move; never prompt or chat text), capped per project (INPUT_CAP). Never the whole plan
or log. Nothing changed: no run is spent, the report says so (checked_at).

Rules kept: project files are only read. No chat text is read or stored. The model reads the
text once; its output is scrubbed (planner.scrub) before it is saved; the input text is never
saved (the markers hold short hashes, times and sizes only). Every percentage gets
"(estimate)" from the server when the model left it out. Dashes become commas (scrub). Next
phase comes only from the plan's next list: with no plan file, or no next list in it, the
server writes that row itself, never the model.

The call is the planner's locked down command (no tools, no MCP servers, no setting sources,
no hooks, no slash commands, no session saved, one turn), in the planner's empty folder
outside the project. Pace as the planner: at most one automatic run per engine every 10
minutes; after a failure the wait doubles from 10 minutes up to 6 hours; daily caps of 24
(Haiku) and 6 (Sonnet), settable in data/local-settings.json, hold for every caller. Refresh
skips the wait, never the cap. When a run count or a pace stamp cannot be saved, that engine
counts as at the limit for the rest of the day (in memory, no call is made without a saved
count) and the failure is logged (M7 3f.1).

State: data/report.json (the scrubbed lines, header and reports) and data/report-state.json
(pace, markers). Inside one board process one lock covers every load, change and save of
both, so two runs never undo each other. The --once command is a separate process without
that lock: it refuses while the report is off (unless --even-if-off), and it is meant for a
moment when the board is not writing a report itself.

For the supervisor, one real run per engine (it counts against the daily cap; it refuses
while "report" is not true in data/local-settings.json, unless --even-if-off is given):
    python -m server.report --once haiku [--project ID] [--even-if-off]
    python -m server.report --once sonnet --project ID [--even-if-off]
"""

import datetime as dt
import getpass
import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

from . import config, planner, proctools, projects, teams, words
from .words import Said              # Step 13e: a refusal the page shows carries its word list key

sys.dont_write_bytecode = True

ENGINES = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5"}
WHO = {"haiku": "Haiku", "sonnet": "Sonnet"}
DEFAULT_CAPS = {"haiku": 24, "sonnet": 6}
CAP_KEYS = {"haiku": "report_haiku_cap", "sonnet": "report_sonnet_cap"}
QUIET_S = config.QUIET_TIMER_S
MIN_INTERVAL_S = config.QUIET_TIMER_S
BACKOFF_BASE_S = planner.BACKOFF_BASE_S
BACKOFF_CAP_S = planner.BACKOFF_CAP_S
TIMEOUTS = {"haiku": 120, "sonnet": 300}
LINE_MAX = 64
HEADER_MAX = 120
HEADER_NAMES_MAX = 3
POINT_MAX = 100
DONE_MAX, YOU_MAX = 3, 2
# The input per project, in characters (about 6000 characters is about 1500 tokens). Each
# run spends the user's own Claude usage, so a batch of eight projects stays near 12000
# tokens of input, while one finished step's log entry plus the plan's next list still fit.
# Past the cap the new lines that do not fit are left out and count as read after the run:
# the report says what is new now, never a backlog (see render_groups and gather).
INPUT_CAP = 6000
NEXT_CAP = 2000           # the plan's next list, at most
# The share of INPUT_CAP the next list may take in the model's input, in JSON characters (M7
# Step 4a, 2026-10-29): a long plan line keeps its first part, cut at a clause or a
# word, so it never crowds the log's new lines out. A shorter list is sent whole (cap_next).
NEXT_SHARE = 1500
# Lines added to a section already reported: its newest lines, at most this. A new section
# (new heading): its first lines, at most this in the first share out, then whatever budget
# is left (render_groups).
SECTION_CAP = 1500
MAX_BATCH = 8             # projects in one call
READ_MAX = 4 * 1024 * 1024  # a plan or log bigger than this is read from its end only
KEYS_MAX = 3000           # line keys kept per log and engine; older lines count as seen
ACTIVITY_DAYS = 7         # before the first report, activity facts cover the last 7 days
KINDS = planner.SUMMARY_KINDS
LOG_NAME = "summarizer.log"

CONTRACT_HAIKU = """You write the short status lines of one person's project board.
You receive, per project: its name, the NEW lines of its own log file since its last line
(only what changed), the next list from its own plan file (or null), activity facts
(counts and times only) and its last line. You never see conversation text.
Answer with JSON only, no prose around it, in exactly this shape:
{"lines": {"<project id>": "one line"}, "header": "one sentence"}
Each line: at most 64 characters; what just happened, then what is next. Use the
project's own words for its steps and phases (for example "M7 step 3e" or "Sprint 2"),
taken from its log and plan; never invent a step or a phase.
The header: one sentence of at most 120 characters, the summary of all the lines (the
lines of the other projects are given too); it names at most three projects.
No percentages in the lines or the header. Plain English.
Never include passwords, keys, tokens, accounts, user names, e-mail addresses, phone
numbers, web addresses, host names, IP addresses or any credential. Do not use em dashes
or en dashes. Project ids are JSON keys only: in the header, call a project by its name."""

CONTRACT_SONNET = """You write the project report on one person's project board.
You receive, per project: its name; the NEW lines of its own log file since the last report
(only what changed); the next list from its own plan file (or null when there is none);
activity facts since the last report (counts and times only); and the last report's rows.
You never see conversation text.
Answer with JSON only, no prose around it, in exactly this shape:
{"reports": {"<project id>": {"done": [up to 3 points], "now": "one point",
                              "next": "one point", "you": [up to 2 points]}}}
done: what was done since the last report, from the new log lines (from the activity
facts when there is no log). now: what is happening now. next: the next phase, taken ONLY
from the given next list, in the plan's own words; never invent a phase; when next_list is
null write "". you: what the person needs to do, [] when nothing.
Each point at most 100 characters, plain English, straight to the point, in the project's
own words for its steps and phases. A percentage is always an estimate: write
"(estimate)" after it.
Never include passwords, keys, tokens, accounts, user names, e-mail addresses, phone
numbers, web addresses, host names, IP addresses or any credential. Do not use em dashes
or en dashes. Use only the given project ids as keys."""


def contract(engine, lang="en"):
    """The engine's contract in the language its run writes (Step 13e). English: the contract as it is.
    Portuguese: only the language line changes, to planner.LANG_LINE_PT (the language lines both contracts
    share, round 8b; the rest stays English, the model reads it): Haiku's line planner.LANG_LINE_EN is
    swapped for it; in Sonnet's, planner.PLAIN_EN becomes planner.PLAIN_PT and the line is added at the end,
    with planner.ESTIMATE_LINE_PT (its percentages are tagged "(estimativa)"; Haiku writes none)."""
    text = CONTRACT_HAIKU if engine == "haiku" else CONTRACT_SONNET
    if lang != "pt":
        return text
    line = planner.LANG_LINE_PT
    if engine == "haiku":
        return text.replace(planner.LANG_LINE_EN, line)
    return (text.replace(planner.PLAIN_EN, planner.PLAIN_PT) + "\n" + line
            + " " + planner.ESTIMATE_LINE_PT)


# ------------------------------------------------------------------ small helpers

def _h(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]


def iso(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(ts):
    try:
        return dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _cut(text, n):
    """At most n characters, ending at a whole line (or a whole word inside one long line)."""
    if len(text) <= n:
        return text
    cut = text[:n]
    if "\n" in cut:
        return cut.rsplit("\n", 1)[0]
    return cut.rsplit(" ", 1)[0] if " " in cut else cut


# ------------------------------------------------------------------ which files

# A plan is PLAN.md or a file whose name holds PLAN as a word (M7-PLAN, BUILD-PLAN,
# PLAN-2026-10-17); a log holds LOG or CHANGELOG as a word (M7-LOG, SESSION-LOG, WIN-LOG),
# so CATALOG or BLOG are not logs. Looked for in the project folder and its docs folder.
_PLAN_NAME = re.compile(r"(?i)(?:^|[-_. ])plan(?:[-_. ]|$)")
_LOG_NAME = re.compile(r"(?i)(?:^|[-_. ])(?:change)?log(?:[-_. ]|$)")


# A team file's plan_file or log_file: the validator's own rule (a .md path inside the
# project folder).
safe_rel = teams.md_path_ok


def _candidates(folder, rx):
    out = []
    for d in (folder, folder / "docs"):
        try:
            items = list(d.iterdir())
        except OSError:
            continue
        for p in items:
            try:
                if p.suffix.lower() == ".md" and rx.search(p.stem) and p.is_file():
                    out.append(p)
            except OSError:
                continue
    return out


def _newest(paths):
    best, key = None, None
    for p in paths:
        try:
            k = (p.stat().st_mtime_ns, p.name)
        except OSError:
            continue
        if key is None or k > key:
            best, key = p, k
    return best


def _own_fields(team):
    """M7 Step 5b round 5 (the owner's yes, 2026-11-05): a team view that is not ok (for example while
    a test run is incomplete, so its test items cannot be checked) still names the team file it came
    from ("file"); its own plan_file and log_file are read from that file, and pass the same safe path
    check in project_files. {} when there is no such file or it cannot be read."""
    label = team.get("file") if isinstance(team, dict) else None
    if not isinstance(label, str) or not label.strip():
        return {}
    p = Path(label)
    if not p.is_absolute():
        p = config.ROOT / p
    try:
        data = json.loads(p.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: data.get(k) for k in ("plan_file", "log_file")}


def project_files(project, team=None):
    """{"folder", "plan", "log"} for one projects.yaml entry: Paths, or None.
    The team file may name them ("plan_file", "log_file", relative to the project's first
    folder); else the convention: plan = PLAN.md or *PLAN*.md, log = *LOG*.md, at the root of
    a project folder or in its docs folder, the newest when there are several. The folders are
    tried in their projects.yaml order; the first one that has a match wins."""
    raw = [f for f in (project.get("folders") or []) if isinstance(f, str) and f.strip()]
    first = Path(raw[0]) if raw else None
    folders = [Path(f) for f in raw if Path(f).is_dir()]
    out = {"folder": first, "plan": None, "log": None}
    t = team if isinstance(team, dict) and team.get("ok") else _own_fields(team)
    for kind, rx, key in (("plan", _PLAN_NAME, "plan_file"), ("log", _LOG_NAME, "log_file")):
        hit = None
        if first is not None and safe_rel(t.get(key)):
            p = first / t[key].strip()
            hit = p if p.is_file() else None
        if hit is None:
            for f in folders:
                hit = _newest(_candidates(f, rx))
                if hit:
                    break
        out[kind] = hit
    return out


def rel_name(path, folder):
    if path is None:
        return None
    try:
        return path.relative_to(folder).as_posix() if folder else path.name
    except ValueError:
        return path.name


def _identity(path):
    try:
        st = path.stat()
        return [st.st_mtime_ns, st.st_size]
    except (OSError, AttributeError):
        return None


def read_text(path):
    """The file's text (read only), or None. A very big file is read from its end, starting
    at its first heading there, so the cut never makes a half line look new."""
    if path is None:
        return None
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            cut = size > READ_MAX
            if cut:
                f.seek(size - READ_MAX)
            raw = f.read(READ_MAX)
    except OSError:
        return None
    text = raw.decode("utf-8", errors="replace")
    if cut:
        m = re.search(r"(?m)^ {0,3}#{1,6}[ \t]", text)
        text = text[m.start():] if m else text.split("\n", 1)[-1]
    return text

# ------------------------------------------------------------------ markdown, without a model

_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(```|~~~)")


def parse_md(text):
    """[(level, heading, [lines])]. The text before the first heading is level 0 with heading
    "". A line that looks like a heading inside a code fence is text."""
    secs = [(0, "", [])]
    fence = False
    for raw in (text or "").splitlines():
        if _FENCE.match(raw):
            fence = not fence
            secs[-1][2].append(raw)
            continue
        m = None if fence else _HEADING.match(raw)
        if m:
            secs.append((len(m.group(1)), m.group(2).strip(), []))
        else:
            secs[-1][2].append(raw)
    return secs


def known_keys(keys, seen, capped=False):
    """The keys that count as seen: the marker's, and when the marker was capped (it kept
    only its newest keys) every key before the first one it remembers."""
    floor = set()
    if capped and seen:
        first = next((i for i, k in enumerate(keys) if k in seen), None)
        floor = set(keys[:first]) if first is not None else set(keys)
    return set(seen) | floor


def log_delta(secs, seen, capped=False):
    """What is new in a log since the marker seen (a set of keys).
    A key is a short hash of a heading together with the first non blank line under it (and,
    for the same heading and first line seen again, how many came before), or of one non blank
    line together with its heading's key. So a second "Verdict" with other words under it is
    its own, a new section inserted near the top leaves the old ones as they were, text added
    anywhere is found, and the marker keeps no text. capped: the marker kept only its newest keys, so every line
    before the first remembered one counts as seen.
    Returns (groups, keys, verdicts): groups are (level, heading, heading key, [(key, line)])
    with only the new lines, in file order; keys are every key of the file now, in file order;
    verdicts are the keys of the new headings with "verdict" in them (any case)."""
    rows, keys, count = [], [], {}
    for level, head, lines in secs:
        hk, tag = None, ""
        if head:
            first = next((x.strip() for x in lines if x.strip()), "")
            n = count.get((head, first), 0)
            count[(head, first)] = n + 1
            tag = "%s\n%s#%d" % (head, first, n)
            hk = _h("#" + tag)
            keys.append(hk)
        items = []
        for ln in lines:
            t = ln.strip()
            if t:
                k = _h(tag + "\n" + t)
                keys.append(k)
                items.append((k, t))
        rows.append((level, head, hk, items))
    known = known_keys(keys, seen, capped)
    groups, verdicts = [], []
    for level, head, hk, items in rows:
        head_new = bool(hk) and hk not in known
        if head_new and "verdict" in head.lower():
            verdicts.append(hk)
        fresh = [(k, t) for k, t in items if k not in known]
        if head_new or fresh:
            groups.append((level, head, hk, fresh))
    return groups, keys, verdicts

def _title(level, head):
    return ("#" * max(level, 1) + " " + head) if head else ""


# Sizes in the render are what the text takes in the model's JSON input (M7 3f.1): an accented
# letter is 6 characters there (a backslash u escape), a newline 2, so the budget holds for
# every language.
NL = 2
GAP = 2 * NL                       # the blank line between two sections
PRIO_CAP = SECTION_CAP // 2        # the guaranteed start of an entry and of its verdict
VERDICT_WORDS = ("verdict", "veredito", "veredicto")


def _jlen(t):
    """The length of t inside a JSON string (ensure_ascii), without the quotes."""
    return len(json.dumps(t, ensure_ascii=True)) - 2


_CLAUSE = re.compile(r"[,;:)](?= )|\s\(")
NEXT_MORE = " ..."


def cap_next(text, room=NEXT_SHARE):
    """The plan's next list as the model gets it: whole when it takes at most room JSON
    characters; else its first part: whole lines while they fit, then the start of the next
    line, cut after a clause (a comma, semicolon, colon or closing bracket) when one ends in
    the room, else at a word, and " ..." to say it goes on."""
    if text is None or _jlen(text) <= room:
        return text
    room -= _jlen(NEXT_MORE)
    out, used = [], 0
    for ln in text.split("\n"):
        sep = NL if out else 0
        if used + sep + _jlen(ln) <= room:
            out.append(ln)
            used += sep + _jlen(ln)
            continue
        part = _jcut(ln, room - used - sep)
        ends = [m.start() + (1 if m.group(0)[0] in ",;:)" else 0) for m in _CLAUSE.finditer(part)]
        ends = [e for e in ends if e >= len(part) // 2]
        if ends and len(part) < len(ln):
            part = part[:ends[-1]]
        part = part.rstrip(" ,;:")
        if part:
            out.append(part)
        break
    return "\n".join(out) + NEXT_MORE


def _jcut(t, room):
    """The start of one long line, cut at a word, at most room JSON characters."""
    c = _cut(t, room)
    while c and _jlen(c) > room:
        c = _cut(c, len(c) - max(1, _jlen(c) - room))
    return c


def _take(items, room, first=True):
    """Whole lines from the start (first) or the end of items, at most room JSON characters
    in all (each line with the newline before it); one very long line alone gives its start
    (cut at a word) when room is over 80. Returns (chosen in file order, size, whole)."""
    seq = items if first else items[::-1]
    chosen, size = [], 0
    for k, t in seq:
        cost = _jlen(t) + NL
        if size + cost > room:
            if not chosen and room > 80:
                cut = _jcut(t, room - NL)
                if cut:
                    chosen.append((k, cut))
                    size = _jlen(cut) + NL
            return (chosen if first else chosen[::-1]), size, False
        chosen.append((k, t))
        size += cost
    return (chosen if first else chosen[::-1]), size, True


def _units(groups, new_heads):
    """The groups cut into units, in file order: [(is_new, [group indexes])]. A section
    already reported (its heading seen, or the text before the first heading) is a unit of
    its own. A new section is one unit together with the new sections right after it that sit
    under it (deeper headings), so a new log entry travels with its verdict and its found
    lists. New sections side by side (two new entries, or subsections added under an old
    heading) are units of their own, the newest sent first."""
    units = []
    for i, (level, head, hk, items) in enumerate(groups):
        new = bool(hk) and hk in new_heads
        if new and units and units[-1][0] and level > groups[units[-1][1][0]][0]:
            units[-1][1].append(i)
        else:
            units.append((new, [i]))
    return units


def _water(want, avail):
    """Shares of avail, as even as the wants allow (water filling)."""
    share, left = [0] * len(want), avail
    order = sorted(range(len(want)), key=lambda i: want[i])
    for n, i in enumerate(order):
        share[i] = max(0, min(want[i], left // (len(order) - n)))
        left -= share[i]
    return share


def _fill(sections, room):
    """A new unit's lines inside room JSON characters. Each section keeps its FIRST lines:
    1. the entry's own start (its first section) and every verdict section's start come first,
       up to PRIO_CAP each, so many rounds in between never push the verdict out;
    2. then every section gets an even share (water filling), up to SECTION_CAP each;
    3. what is left goes on with the lines that follow: the entry and its verdicts first,
       then the other sections in file order; a section that got no line yet may still get in.
    sections: [(title, items)]. Returns ([(section index, chosen)], used, whole), or None when
    nothing fits. A section that holds none of its lines is left out (not whole)."""
    n = len(sections)
    over = [_jlen(t) + GAP for t, _ in sections]          # its title and the gap before the next
    sizes = [sum(_jlen(t) + NL for _, t in items) for _, items in sections]
    prio = [0] + [i for i in range(1, n) if any(w in sections[i][0].lower() for w in VERDICT_WORDS)]
    share = [0] * n
    avail = room - sum(over[i] for i in prio)
    if avail <= 0:
        return None
    for i, s in zip(prio, _water([min(sizes[i], PRIO_CAP) for i in prio], avail)):
        share[i] = s
    rest = [i for i in range(n) if i not in prio]
    avail2 = avail - sum(share) - sum(over[i] for i in rest)
    if avail2 > 0:
        more = _water([max(0, min(sizes[i], SECTION_CAP) - share[i]) for i in range(n)], avail2)
        share = [a + b for a, b in zip(share, more)]
    picks = [list(_take(items, share[i])) for i, (_, items) in enumerate(sections)]
    inside = [bool(picks[i][0]) or not sections[i][1] for i in range(n)]
    left = room - sum(over[i] + picks[i][1] for i in range(n) if inside[i])
    for i in prio + rest:
        if left <= 0:
            break
        if picks[i][2]:
            continue
        extra = 0 if inside[i] else over[i]
        if left - extra <= 0:
            continue
        got = list(_take(sections[i][1], picks[i][1] + left - extra))
        if not got[0]:
            continue
        left -= got[1] - picks[i][1] + extra
        picks[i], inside[i] = got, True
    out, used, whole = [], 0, True
    for i in range(n):
        chosen, size, full = picks[i]
        if not inside[i]:
            whole = False
            continue
        whole = whole and full
        out.append((i, chosen))
        used += over[i] + size
    if not out:
        return None
    return out, used, whole


def render_groups(groups, budget, new_heads=()):
    """The new lines as text of at most budget JSON characters (what the text takes inside the
    model's JSON input), and the keys of what was sent. What does not fit is not sent, and
    after the run it counts as read (gather). new_heads: the heading keys new since the last
    run. Two passes, each from the end of the file back:
    1. New entries first (a new heading with the new sections under it, see _units), the
       newest first, until one does not fit whole. Each keeps its FIRST lines: the "What it
       proves" line and the verdict get in before the rest is shared out (_fill). SECTION_CAP
       is only the first share of a section; a long new section may use the budget left over,
       from its start (M7 3f.1, the owner's option a).
    2. Then, with what is left, sections already reported that gained lines (added at their
       end, as a running list grows): the newest new lines, at most SECTION_CAP each, as
       before 3f.1, until one does not fit whole. So an old list that grew never pushes a new
       entry out, and never spends more than one section's share."""
    new_heads = set(new_heads or ())
    units = _units(groups, new_heads)
    blocks, used, sent = {}, 0, []
    for n in reversed(range(len(units))):
        is_new, idx = units[n]
        if not is_new:
            continue
        secs = [(_title(groups[i][0], groups[i][1]), groups[i][3]) for i in idx]
        got = _fill(secs, budget - used)
        if got is None:
            break
        picked, size, whole = got
        parts = []
        for j, chosen in picked:
            hk = groups[idx[j]][2]
            parts.append("\n".join(([secs[j][0]] if secs[j][0] else []) + [t for _, t in chosen]))
            sent += ([hk] if hk else []) + [k for k, _ in chosen]
        blocks[n] = "\n\n".join(parts)
        used += size
        if not whole:
            break
    for n in reversed(range(len(units))):
        is_new, idx = units[n]
        if is_new:
            continue
        level, head, hk, items = groups[idx[0]]
        title = _title(level, head)
        room = min(SECTION_CAP, budget - used - GAP) - (_jlen(title) if title else 0)
        if room <= 0:
            break
        chosen, size, whole = _take(items, room, first=False)
        if items and not chosen:
            break
        blocks[n] = "\n".join(([title] if title else []) + [t for _, t in chosen])
        used += _jlen(blocks[n]) + GAP
        sent += ([hk] if hk else []) + [k for k, _ in chosen]
        if not whole:
            break
    return "\n\n".join(blocks[n] for n in sorted(blocks)), sent


NEXT_HEADINGS = ("freeze line", "what comes next", "up next", "next", "order", "roadmap",
                 "phases", "waves", "steps", "milestones", "backlog", "to ?do")


# A line or heading the plan marks as done: a tick, [x], struck through, (done) or DONE.
_DONE = re.compile("\u2705|\u2714|\u2611|\\[[xX]\\]|~~[^~]+~~|\\((?i:done)\\)|\\bDONE\\b")


def next_list(secs):
    """The plan's next list as text: the matched heading and what is under it, without blank
    lines and without what the plan marks as done (a done subsection goes whole), at most
    NEXT_CAP characters. None when no heading matches."""
    for pat in NEXT_HEADINGS:
        rx = re.compile(r"(?i)\b" + pat + r"\b")
        for i, (level, head, lines) in enumerate(secs):
            if not level or not rx.search(head):
                continue
            parts = ["#" * level + " " + head] + [x for x in lines if not _DONE.search(x)]
            skip = None
            for lv2, h2, l2 in secs[i + 1:]:
                if lv2 <= level:
                    break
                if skip is not None and lv2 > skip:
                    continue
                skip = None
                if _DONE.search(h2):
                    skip = lv2
                    continue
                parts.append("#" * lv2 + " " + h2)
                parts.extend(x for x in l2 if not _DONE.search(x))
            text = "\n".join(x.rstrip() for x in parts if x.strip())
            return _cut(text, NEXT_CAP)
    return None


_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{3,}")


# A freeze line's labelled lines (M7 Step 3c, R7): "Next: 3c (...), 4 (...)" and "Done: 3d, 3e".
_NEXT_LABEL = re.compile(r"(?i)^(?:[-*+]\s+)?(?:\*\*)?next(?:\*\*)?\s*:\s*(.*)$")
_DONE_LABEL = re.compile(r"(?i)^(?:[-*+]\s+)?(?:\*\*)?done(?:\*\*)?\s*:")
_LABEL = re.compile(r"^(?:[-*+]\s+)?[A-Za-z][A-Za-z ]{0,30}:\s")


def _next_label(rows):
    """The text of a "Next:" line with the lines it runs on to (a list wrapped over several
    lines), up to a blank line, a heading, another "Label:" line or the end of its sentence.
    None when the list has no "Next:" line."""
    for i, x in enumerate(rows):
        m = _NEXT_LABEL.match(x.strip())
        if not m:
            continue
        parts = [m.group(1).strip()]
        for y in rows[i + 1:]:
            t = y.strip()
            if parts[-1].endswith(".") or not t or t.startswith(("#", "|")) or _LABEL.match(t):
                break
            parts.append(t)
        text = re.sub(r"[*_`]+", "", " ".join(p for p in parts if p)).strip()
        return text.rstrip(".") or None
    return None


def next_first(nxt):
    """The first line of the next list that is not a heading, a table header or rule, or a
    lead in ending in ":", as plain words: checkboxes, bullets, row numbers, table bars and
    marks taken off; a table row reads "first cell: the other cells". None when there is none.
    M7 Step 3c (R7): a freeze line's "Next:" list wins (with the lines it wraps onto); a
    "Done:" line is never the next step. Round 3: a bullet's indented continuation lines are
    part of it; a lead-in sentence is skipped only when a list follows it directly."""
    rows = [x for x in (nxt or "").splitlines() if x.strip()]
    labelled = _next_label(rows)
    if labelled:
        return labelled
    for t in _plain_rows(rows):
        return t
    return None


_BULLET = re.compile(r"^(?:[-*+]|\d+[.)]|\[[ xX]\])\s+")


def _logical_rows(rows):
    """Rows with a bullet's indented continuation lines joined onto it (a bullet that wraps
    onto a second line is one item, never two)."""
    out = []
    for x in rows:
        t = x.strip()
        if out and x[:1] in (" ", "\t") and not _BULLET.match(t) and _BULLET.match(out[-1].strip()):
            out[-1] = out[-1].rstrip() + " " + t
        else:
            out.append(x)
    return out


def _plain_rows(rows):
    rows = _logical_rows(rows)
    for i, x in enumerate(rows):
        if _DONE_LABEL.match(x.strip()):
            continue
        t0 = x.strip()
        after = [y.strip() for y in rows[i + 1:] if not _DONE_LABEL.match(y.strip())][:1]
        if not _BULLET.match(t0) and not t0.startswith(("#", "|")) and after and _BULLET.match(after[0]):
            continue                              # a lead-in sentence right before its list ("Done:" lines between)
        t = x.strip()
        if t.startswith("#") or _TABLE_RULE.match(t):
            continue
        if t.startswith("|"):
            if i + 1 < len(rows) and _TABLE_RULE.match(rows[i + 1].strip()):
                continue                          # a table's header row
            cells = [c.strip() for c in t.strip("|").split("|") if c.strip()]
            if cells and re.fullmatch(r"\d+[.)]?", cells[0]):
                cells = cells[1:]                 # the row number
            if not cells:
                continue
            t = cells[0] + (": " + ", ".join(cells[1:]) if len(cells) > 1 else "")
        t = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", t)
        t = re.sub(r"^\[[ xX]\]\s*", "", t)
        t = re.sub(r"[*_`]+", "", t).strip()
        if not t or t.endswith(":"):
            continue
        yield t

_STEP_KW = re.compile(r"(?i)\b(step|wave|phase|milestone|stage|passo|etapa|fase|onda|marco)s?\s+"
                      r"([0-9][0-9a-z.]*|[a-z])\b")
# Step 13e: a Portuguese step word guards like the English one it stands for ("Passo 9" is "Step 9").
_KW_EN = {"passo": "step", "etapa": "step", "fase": "phase", "onda": "wave", "marco": "milestone"}
# After a Portuguese step word these single letters are words, never ids ("passo a passo").
_PT_LETTER_WORDS = {"a", "e", "o"}
# A bare id is the whole dotted id: "3f.1" is one id, never "3f" with ".1" left over (3f.1).
_BARE_NUM = re.compile(r"(?i)(?<![0-9a-z.])\d+[a-z]{1,3}(?:\.\d+[a-z]{0,3})*(?![0-9a-z])")
_BARE_M = re.compile(r"(?i)(?<![0-9a-z])m\d+(?![0-9a-z])")
# Dates and times are never ids (M7 3f.1): "2026-10-25" holds no "Step 25" and no "Wave 10".
_DATES = re.compile(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?Z?)?"
                    r"|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}:\d{2}(?::\d{2})?")
# In a plan's next list, a bare number in front of its bracket is a step of the list:
# "4 (live status), 5 (output on the card)". Nowhere else is a plain number an id.
_LISTED_NUM = re.compile(r"(?<![0-9a-zA-Z.])(\d+)(?=\s*\()")
# A number with one of these after it is a size, time or order, not a step id.
UNITS = {"k", "h", "d", "px", "x", "am", "pm", "st", "nd", "rd", "th", "s", "m", "ms", "kb", "mb", "gb",
         "fps", "p", "min", "hr", "hrs"}


def step_ids(text, style=None):
    """The step ids text names: the id after step, wave, phase, milestone or stage, and a bare
    id (3f, M7) only in the style its plan uses (style from id_style). Units are never ids."""
    return {i for _, i in named_ids(text, style)}


def _is_unit(i):
    """4k, 24h, 3D, 64px, 2x, 10am, 2nd: a number with a unit, not a step id."""
    m = re.fullmatch(r"\d+([a-z]+)", i)
    return bool(m) and m.group(1) in UNITS


def id_style(ref):
    """Which bare ids the plan itself writes: "numletter" (3f) and "m" (M7)."""
    style = set()
    if any(not _is_unit(m.group(0).lower()) for m in _BARE_NUM.finditer(ref or "")):
        style.add("numletter")
    if _BARE_M.search(ref or ""):
        style.add("m")
    return style



def named_ids(text, style=None, listed=False):
    """The ids text names, as (keyword, id) pairs: ("step", "3c") for "Step 3c", ("", "3c")
    for a bare 3c in the plan's style (id_style), ("", "m7") for M7. Dates and times are taken
    out first. listed: text is a plan reference, where "4 (live status)" also names ("", "4")."""
    t = _DATES.sub(" ", text or "")
    out = set()
    for m in _STEP_KW.finditer(t):
        i = m.group(2).lower().rstrip(".")
        kw = m.group(1).lower()
        if kw in _KW_EN and i in _PT_LETTER_WORDS:
            continue
        if not _is_unit(i):
            out.add((_KW_EN.get(kw, kw), i))
    style = style or set()
    if "numletter" in style:
        out |= {("", m.group(0).lower()) for m in _BARE_NUM.finditer(t) if not _is_unit(m.group(0).lower())}
    if "m" in style:
        out |= {("", m.group(0).lower()) for m in _BARE_M.finditer(t)}
    if listed:
        out |= {("", m.group(1)) for m in _LISTED_NUM.finditer(t)}
    return out


def ids_named(text, ref, style=None):
    """True when every id text names is named as an id in ref (M7 3f.1). ref is plan_ref(plan)
    (the plan's next list and its headings), or the new log lines when there is no plan.
    "Step 3c" passes when ref has "Step 3c" or a bare 3c; a bare 3c passes when ref names 3c
    either way. Never on a number that is part of a date, a time or a size, and never on a
    word that only looks the same ("Phase 3" is not "Step 3"). style: which bare ids count
    (id_style); by default the style of ref itself."""
    style = id_style(ref) if style is None else set(style)
    have = named_ids(ref, style, listed=True)
    bare = {i for _, i in have}
    # The text's bare numbers in front of a bracket count too (3f.1 round 3): "9 (launch the
    # store)" is judged like "Step 9 (launch the store)".
    for kw, i in named_ids(text, style, listed=True):
        if kw and (kw, i) not in have and ("", i) not in have:
            return False
        if not kw and i not in bare:
            return False
    return True


def plan_ref(plan_text):
    """What a Next phase may name (M7 3f.1): the plan's next list (next_list, as the model
    gets it before cleaning) and every heading of the plan, any level. An id written only in
    the plan's body text ("Step 9: launch the store" in a note) is not a phase of the plan."""
    secs = parse_md(plan_text or "")
    heads = [h for level, h, _ in secs if level]
    return "\n".join([next_list(secs) or ""] + heads)


# ------------------------------------------------------------------ activity facts

def activity_facts(lines, pid, since, card):
    """Facts only, from the activity log: sessions and agent runs since the last run, and the
    project's last move. Never prompt or chat text (the log holds none)."""
    # M7 Step 4b.2 (item I.3): runs by agent id; a woken run's second start line is the same run
    sessions, agents, last = set(), set(), None
    for ln in lines or []:
        if ln.get("project") != pid or ln.get("kind") not in KINDS:
            continue
        ts = ln.get("ts") or ""
        if since and ts <= since:
            continue
        if ln.get("session"):
            sessions.add(ln["session"])
        if ln.get("kind") == "agent_start":
            a = ln.get("agent")
            agents.add(("agent", a) if isinstance(a, str) and a else ("line", ln.get("id") or ts))
        if not last or ts > last:
            last = ts
    return {"since": since, "sessions_since": len(sessions), "agent_runs_since": len(agents),
            "last_move": (card or {}).get("last_activity"), "days_quiet": (card or {}).get("days_quiet")}


# ------------------------------------------------------------------ one project's input

def gather(engine, card, project, lines, marker, last, now):
    """Everything one run needs for one project. Reads the plan and log files (read only);
    the text lives only in the returned dict, which is never saved. Every line goes through
    clean_in first (secrets, paths and the user name out; risky lines left out).
    marker: this engine's last marker for the project ({} before its first run).
    last: the last output (the line for Haiku, the report rows for Sonnet), or None.
    Returns a dict: input (what the model sees), keys and capped (the next marker: what was
    seen before plus what this run sends), next_hash, basis, files, ident (the files' time and
    size), verdicts (keys of new verdict headings), changed."""
    files = project_files(project, card.get("team"))
    folder = files["folder"]
    log_text, plan_text = read_text(files["log"]), read_text(files["plan"])
    first_run = "log_keys" not in marker
    seen = set(marker.get("log_keys") or [])
    new_heads = set()
    if log_text is not None:
        log_secs = parse_md(log_text)
        groups, keys, verdicts = log_delta(log_secs, seen, bool(marker.get("capped")))
        known = known_keys(keys, seen, bool(marker.get("capped")))
        # The log's title (its one shallowest heading, "# M7 log") is never sent as the start
        # of a new entry: everything sits under it, so before the first run the whole file
        # would be one entry. Its own lines go as a section of their own.
        levels = [lv for lv, h, _ in log_secs if lv]
        title = min(levels) if levels and levels.count(min(levels)) == 1 else None
        new_heads = {hk for lv, _, hk, _ in groups if hk and hk not in known and lv != title}
    else:
        groups, keys, verdicts = [], [], []
    dropped = []
    clean_groups = []
    for level, head, hk, items in groups:
        kept = []
        for k, t in items:
            c = clean_in(t)
            if c:
                kept.append((k, c))
            else:
                dropped.append(k)                 # never sent, and never offered again
        clean_groups.append((level, clean_in(head) or "", hk, kept))
    nxt = next_list(parse_md(plan_text)) if plan_text is not None else None
    if nxt:
        nxt = "\n".join(c for c in (clean_in(x) for x in nxt.splitlines()) if c) or None
    next_hash = _h(nxt) if nxt else None
    since = marker.get("at") or iso(now - ACTIVITY_DAYS * 86400)
    facts = activity_facts(lines, card["id"], since, card)
    basis = ("both" if files["plan"] and files["log"] else "log" if files["log"]
             else "plan" if files["plan"] else "activity")
    # The hash above is of the whole list, so a change past the cut still counts; the model
    # gets the list's first part only when it is long (cap_next, NEXT_SHARE).
    entry = {"id": card["id"], "name": card.get("name") or card["id"], "new_log_lines": "",
             "next_list": cap_next(nxt), "activity": facts}
    if engine == "haiku":
        entry["last_line"] = last
    else:
        entry["last_report"] = last
    budget = INPUT_CAP - len(json.dumps(entry, ensure_ascii=True))
    text, sent = "", []
    for _ in range(4):
        if budget <= 0 or not clean_groups:
            break
        text, sent = render_groups(clean_groups, budget, new_heads)
        over = len(json.dumps(dict(entry, new_log_lines=text), ensure_ascii=True)) - INPUT_CAP
        if over <= 0:
            break
        budget -= over + 50
        text, sent = "", []
    entry["new_log_lines"] = text or None
    # The next marker, saved only after a successful run: what was seen before, what this run
    # sends, the lines left out as unsafe, and, once any line was sent, every other line of
    # this delta too (the ones that did not fit: the tail of a long new entry, the older
    # entries); the report reads what is new now, not a backlog. Before the first run the
    # whole file is the starting point and only its newest entries are sent.
    if first_run:
        new_keys = list(keys)
    else:
        took = seen | set(sent) | set(dropped)
        if marker.get("capped") and seen:
            first = next((i for i, k in enumerate(keys) if k in seen), len(keys))
            took |= set(keys[:first])
        heads = {hk for _, _, hk, _ in clean_groups if hk}
        if set(sent) - heads:
            took |= set(keys)
        new_keys = [k for k in keys if k in took]
    capped = bool(marker.get("capped"))
    if len(new_keys) > KEYS_MAX:
        new_keys, capped = new_keys[-KEYS_MAX:], True
    pending = any(items for _, _, _, items in clean_groups) or any(
        hk and hk not in set(sent) for _, _, hk, _ in clean_groups)
    changed = pending or next_hash != marker.get("next_hash") or facts["sessions_since"] > 0
    # The ids a Next phase or a line may name: only those in the plan's next list and its
    # headings (plan_ref), or in the new log lines when there is no plan (ref_text, kept in
    # memory for this run only). Which bare ids count (3f, M7) follows the whole plan's style,
    # so a bare id the plan uses only in its body is still checked.
    if plan_text is not None:
        ref, style = plan_ref(plan_text), sorted(id_style(plan_text))
    else:
        ref = text or ""
        style = sorted(id_style(ref))
    return {"input": entry, "keys": new_keys, "capped": capped, "next_hash": next_hash, "basis": basis,
            "verdicts": verdicts, "changed": changed, "has_new_log": pending, "ref_text": ref,
            "ref_style": style,
            "ident": {"plan": _identity(files["plan"]), "log": _identity(files["log"])},
            "files": {"plan": rel_name(files["plan"], folder), "log": rel_name(files["log"], folder)}}

def prompt_text(engine, entries, others=None, now=None):
    day = dt.datetime.fromtimestamp(now or time.time()).strftime("%A %d %B %Y")
    ids = [e["id"] for e in entries]
    body = {"projects": entries}
    if engine == "haiku":
        body["other_lines"] = others or []
        ask = ("Write one line for each of these %d project ids: %s, and the header sentence. "
               "Here is the input as JSON." % (len(ids), ", ".join(ids)))
    else:
        ask = ("Write one report for each of these %d project ids: %s. Here is the input as JSON."
               % (len(ids), ", ".join(ids)))
    return "Today is %s. %s\n\n%s" % (day, ask, json.dumps(body, ensure_ascii=True))


# ------------------------------------------------------------------ output rules

_PCT = re.compile(r"(?i)\d+(?:[.,]\d+)?\s*(?:%|percent\b|per\s*cent\b|pct\b|por\s*cento\b)")


# Any one after a percentage: already tagged ("estimad" is "estimado", "estimada").
ESTIMATE_WORDS = ("estimate", "estimativa", "estimad")


def with_estimate(s, lang="en"):
    """Every percentage says it is an estimate: " (estimate)" (in Portuguese " (estimativa)", the word
    list's rsv.estimateTag) goes right after each one, unless "estimate", "estimativa" or "estimad..."
    follows it within about 15 characters. After a closing bracket right behind the number, the tag goes
    after the bracket. A language other than en or pt (None) is English."""
    tag = " " + words.w("rsv.estimateTag", lang if lang in words.LANGS else "en")
    out, last = [], 0
    for m in _PCT.finditer(s):
        end = m.end()
        if any(w in s[end:end + 15 + len(w)].lower() for w in ESTIMATE_WORDS):
            continue
        if s[end:end + 1] == ")":
            end += 1
        out.append(s[last:end] + tag)
        last = end
    return "".join(out) + s[last:]

def fit(s, cap):
    """s when it fits; else the part before its last comma or semicolon inside the cap (when
    that keeps at least half); else None (left out, never cut mid sentence)."""
    if len(s) <= cap:
        return s
    head = s[:cap]
    i = max(head.rfind("; "), head.rfind(", "))
    if i >= cap // 2:
        return head[:i].rstrip(" ,;")
    return None


# A path on this PC (a drive, a network share, a home folder) in what the model wrote.
_PATHISH = re.compile(r"(?i)(?<![a-z0-9])[a-z]:[\\/]|\\\\[\w.$-]+|/users/|/home/|~[\\/]")
# The same, in the model's input: a path becomes its last part.
# The same, in the model's input: the whole path, through folder names with spaces, becomes
# its file name (its last part).
_INPATH = re.compile(r"(?:(?<![A-Za-z0-9/\\])[A-Za-z]:[\\/]|\\\\|~[\\/]|(?<![A-Za-z0-9])/(?:[A-Za-z]/|mnt/[A-Za-z]/)?(?:Users|home)/)"
                     r"(?:[^\\/\n:|<>\"*?`]*[\\/])*[^\s\\/|<>\"`()\[\]]*")
# A host name in the model's input ("db01.internal.example.net"), as planner.scrub finds them:
# a dotted name whose end is not a file type. It becomes "a host".
_HOSTNAME = re.compile(r"(?<![\w.-])[\w-]+(?:\.[\w-]+)*\.([A-Za-z]{2,})(?![\w-])")
# Account names that say nothing about a person; they are never treated as the user name.
GENERIC_NAMES = {"user", "admin", "administrator", "owner", "guest", "default", "public", "home", "pc"}
_NAMES = None


def user_names():
    """The PC's user names (Windows user, login and home folder name), lower case, 3 or more
    letters, and not a generic account name (GENERIC_NAMES). They never reach the model and
    never show in what it writes."""
    global _NAMES
    if _NAMES is None:
        names = {os.environ.get("USERNAME"), os.environ.get("USER"), Path.home().name}
        try:
            names.add(getpass.getuser())
        except (OSError, KeyError, ImportError):
            pass
        _NAMES = {n.lower() for n in names if isinstance(n, str) and len(n.strip()) >= 3
                  and n.strip().lower() not in GENERIC_NAMES}
    return _NAMES


def _name_rx(n):
    return re.compile(r"(?i)(?<![A-Za-z0-9])" + re.escape(n) + r"(?![A-Za-z0-9])")


def private(s):
    """True when an output sentence holds a path on this PC or the user name."""
    return bool(_PATHISH.search(s)) or any(_name_rx(n).search(s) for n in user_names())


def clean_in(t):
    """One line of a plan or log before the model reads it: secrets masked (the hook's
    redact), each path cut to its file name, host names made "a host", the user name made
    "the owner", and the whole line left out (None) when it still looks like it carries a
    link, an e-mail address, a phone number or a credential (planner._unsafe)."""
    if not isinstance(t, str) or not t.strip():
        return None
    s = planner.hook.redact(t)
    s = _INPATH.sub(lambda m: re.split(r"[\\/]", m.group(0).rstrip("\\/"))[-1] or "a folder", s)
    s = _HOSTNAME.sub(lambda m: m.group(0) if m.group(1).lower() in planner.FILE_EXTS else "a host", s)
    for n in user_names():
        s = _name_rx(n).sub("the owner", s)
    if planner._unsafe(s, lenient_words=True):
        return None
    return s


def finish(text, cap, lang="en"):
    """One model sentence made safe: scrubbed (planner.scrub: dashes, links, accounts and
    the like), left out when it holds a path on this PC or the user name, "(estimate)" added
    to a percentage, then the length cap. None when dropped."""
    if isinstance(text, list):
        text = next((x for x in text if isinstance(x, str) and x.strip()), None)
    # lenient_words: a word like "pass", "token" or "account" alone is fine ("PASS after round
    # 3", "the token rule"); next to a value it is not. Every other check of scrub stays.
    s = planner.scrub(text, lenient_words=True) if isinstance(text, str) else None
    if not s or private(s):
        return None
    s = with_estimate(s, lang)
    return fit(s, cap)

def finish_list(items, cap, limit, lang="en"):
    out = []
    for x in (items if isinstance(items, list) else [items] if isinstance(items, str) else []):
        s = finish(x, cap, lang)
        if s and s not in out:
            out.append(s)
        if len(out) >= limit:
            break
    return out


def clean_header(text, cards, active, lang="en"):
    """The header sentence, or None: at most HEADER_MAX characters, no percentage at all ("50%",
    "50 por cento"), at most three projects named, and none that is resting or done. lang: the run's."""
    s = finish(text, HEADER_MAX, lang)
    if not s or _PCT.search(s):
        return None
    scope = planner.Scope(cards, active)
    if scope.names_inactive(s) or len(scope.named(s)) > HEADER_NAMES_MAX:
        return None
    return s


def _short_day(ts, lang="en"):
    t = epoch(ts)
    if not t:
        return None
    return words.day_month(dt.datetime.fromtimestamp(t), lang)


def server_next(listed, lang="en"):
    """The Next phase row the server writes: the next list's first open line, scrubbed, at
    most POINT_MAX characters, quiet. None when the list has no such line. lang: the report's
    (its estimate tag)."""
    first = next_first(listed)
    s = planner.scrub(first, lenient_words=True) if first else None
    if not s or private(s):
        return None
    s = with_estimate(s, lang)
    s = closed(fit(s, POINT_MAX) or _cut(s, POINT_MAX), POINT_MAX)
    return {"points": [s], "quiet": True} if s else None


_OPENERS = {"(": ")", "[": "]", "{": "}"}


def closed(s, cap):
    """s with no bracket left open (M7 3f.1): cut at its last comma or semicolon outside every
    bracket ("3d (model names), 3e (calm), 3f (daily report, Haiku" becomes "3d (model names),
    3e (calm)"); with no such comma, the open brackets are closed at the end, inside cap."""
    def scan(t):
        stack, cut = [], None
        for i, ch in enumerate(t):
            if ch in _OPENERS:
                stack.append(_OPENERS[ch])
            elif stack and ch == stack[-1]:
                stack.pop()
            elif not stack and ch in ",;" and t[:i].strip():
                cut = i
        return "".join(reversed(stack)), cut
    tail, cut = scan(s or "")
    if not tail:
        return s
    if cut is not None:
        return s[:cut].rstrip(" ,;")
    t = s.rstrip(" ,;([{")
    while t:
        tail = scan(t)[0]
        if len(t) + len(tail) <= cap:
            return t + tail
        t = _cut(t, len(t) - 1).rstrip(" ,;([{")
    return None


def clean_line(text, ref, style=None, lang="en"):
    """A one-liner, or None. Its part after "next" (or after a semicolon or "then") may name
    only steps of the plan's next list or headings (ref, see plan_ref; the new log lines when
    there is no plan). style: as ids_named. lang: the run's language (with_estimate)."""
    line = finish(text, LINE_MAX, lang)
    if not line:
        return None
    parts = re.split(r"(?i)\bnext\b|;|\bthen\b|\bpr[o\xf3]xim[oa]s?\b|\bdepois\b|\ba seguir\b", line, maxsplit=1)
    if len(parts) > 1 and not ids_named(parts[1], ref, style):
        return None
    return line


def clean_report(v, g, card, lang="en"):
    """The four rows for one project from the model's answer, or None when it is not usable
    (no Now). Rows the server writes itself carry quiet: the Next phase without a plan or a
    next list, or when the model's names a step the list does not (server_next), and "Nothing
    from you right now". lang: the run's language, for the rows the server writes (Step 13e)."""
    if not isinstance(v, dict):
        return None
    lang = lang if lang in words.LANGS else "en"
    name = card.get("name") or card.get("id")
    now = finish(v.get("now"), POINT_MAX, lang)
    if not now:
        return None
    done = finish_list(v.get("done"), POINT_MAX, DONE_MAX, lang)
    you = finish_list(v.get("you"), POINT_MAX, YOU_MAX, lang)
    listed = g["input"]["next_list"]
    if g["files"]["plan"] is None:
        nxt = {"points": [words.w("rsv.noPlan", lang)], "quiet": True, "hint": words.w("rsv.hintPlan", lang, name=name)}
    elif listed is None:
        nxt = {"points": [words.w("rsv.noNextList", lang)], "quiet": True,
               "hint": words.w("rsv.hintNext", lang, name=name)}
    else:
        point = finish(v.get("next"), POINT_MAX, lang)
        # fit() may have cut the model's line inside a bracket: never shown open (3f.1).
        point = closed(point, POINT_MAX) if point else None
        if point and ids_named(point, g.get("ref_text", listed), g.get("ref_style")):
            nxt = {"points": [point], "quiet": False}
        else:
            # Missing, or it names a step the plan's next list does not: the board writes the
            # list's first open line itself, quiet (never an invented phase).
            nxt = server_next(listed, lang)
            if nxt is None:
                return None
    if done:
        done_row = {"points": done, "quiet": False}
    elif g["basis"] == "activity":
        day = _short_day(card.get("last_activity"), lang)
        done_row = {"points": [words.w("rsv.noActivityLast", lang, day=day) if day else words.w("rsv.noActivity", lang)],
                    "quiet": True}
    else:
        done_row = {"points": [words.w("rsv.nothingNew", lang)], "quiet": True}
    you_row = {"points": you, "quiet": False} if you else {"points": [words.w("rsv.nothingFromYou", lang)], "quiet": True}
    return {"done": done_row, "now": {"points": [now], "quiet": False}, "next": nxt, "you": you_row}


# ------------------------------------------------------------------ the call

def run_dir():
    return planner.run_dir()


def command_for(engine, lang="en"):
    """The planner's locked down command (planner.default_command) with this engine's model
    and contract (in lang's language line, contract())."""
    exe = planner.claude_cli()
    if not exe:
        raise ValueError("the Claude Code command line (claude) was not found on this PC")
    return [exe, "-p", "--model", ENGINES[engine], "--output-format", "json",
            "--no-session-persistence", "--max-turns", "1",
            "--tools", "", "--allowedTools", "",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--setting-sources", "",
            "--settings", '{"disableAllHooks":true}',
            "--disable-slash-commands",
            "--append-system-prompt", contract(engine, lang)]


def call(engine, prompt, command=None, cwd=None, timeout=None, lang="en"):
    """Run the CLI with a hard limit (the whole process tree is ended). Returns stdout text or
    raises ValueError with a plain reason. A test command gets "--model <name>" added, so a
    fake can tell the engines apart. lang: the language the answer is written in (contract())."""
    cmd = (list(command) + ["--model", ENGINES[engine]]) if command else command_for(engine, lang)
    env = dict(os.environ, COS_SILENT="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    cwd = Path(cwd or run_dir())
    cwd.mkdir(parents=True, exist_ok=True)
    limit = timeout or TIMEOUTS[engine]
    try:
        rc, out, err, timed_out = proctools.run_bounded(cmd, prompt.encode("utf-8"), limit,
                                                        cwd=str(cwd), env=env)
    except FileNotFoundError:
        raise ValueError("the claude command was not found on this PC")
    except OSError as exc:
        raise ValueError("the claude command could not start (%s)" % type(exc).__name__)
    if timed_out:
        raise ValueError("%s did not answer within %d seconds" % (WHO[engine], limit))
    if rc not in (0, None) and not out:
        raise ValueError("the claude command failed (exit %d)" % rc)
    return out.decode("utf-8", errors="replace")


def parse_answer(engine, raw):
    """The JSON object inside the CLI's --output-format json envelope, and the model name."""
    who = WHO[engine]
    try:
        env = json.loads(raw)
    except ValueError:
        raise ValueError("the claude command did not return JSON")
    if not isinstance(env, dict):
        raise ValueError("the claude command returned something unexpected")
    if env.get("is_error"):
        raise ValueError("%s reported an error (%s)" % (who, str(env.get("subtype") or "unknown")[:40]))
    result = env.get("result")
    if not isinstance(result, str):
        raise ValueError("%s's answer was empty" % who)
    start, end = result.find("{"), result.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("%s's answer had no JSON in it" % who)
    try:
        data = json.loads(result[start:end + 1])
    except ValueError:
        raise ValueError("%s's answer was not valid JSON" % who)
    if not isinstance(data, dict):
        raise ValueError("%s's answer was not a JSON object" % who)
    model = next(iter((env.get("modelUsage") or {}).keys()), None)
    return data, model


# ------------------------------------------------------------------ files

def load(path):
    """A JSON object from path, or None. A UTF-8 byte order mark (left by a hand edit in some
    editors) is accepted (3f.1 round 3)."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def save(path, data):
    planner.save(path, data)


# ------------------------------------------------------------------ the reporter

class Reporter:
    """Owns the report's triggers, pace and caps, one run per engine at a time, and what the
    board shows (attach)."""

    def __init__(self, data_dir, board_fn, doc_fn, lines_fn=None, command=None, now_fn=time.time,
                 quiet_s=QUIET_S, min_interval_s=MIN_INTERVAL_S, caps=None, timeouts=None, cwd=None,
                 backoff_base_s=BACKOFF_BASE_S, backoff_cap_s=BACKOFF_CAP_S):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "report.json"
        self.state_path = self.data_dir / "report-state.json"
        self.board_fn = board_fn
        self.doc_fn = doc_fn
        self.lines_fn = lines_fn or (lambda: [])
        self.command = command
        self.now_fn = now_fn
        self.quiet_s = quiet_s
        self.min_interval_s = min_interval_s
        self.fixed_caps = dict(caps or {})
        self.timeouts = dict(timeouts or {})
        self.cwd = cwd
        self.backoff_base_s = backoff_base_s
        self.backoff_cap_s = backoff_cap_s
        self.locks = {"haiku": threading.Lock(), "sonnet": threading.Lock()}
        # One lock around every load, change and save of report.json and report-state.json,
        # so two runs at once never undo each other's counts or markers.
        self.state_lock = threading.RLock()
        self.running = {"haiku": set(), "sonnet": set()}
        self.version = 0
        self.last_error = {"haiku": None, "sonnet": None}
        # Step 13e: the language a run writes in (main.State hands in its server_lang); English by default
        self.lang_fn = lambda: "en"
        # M7 3f.1: when report-state.json cannot be saved (Windows refusing the file), the
        # count and the pace stamp on disk fall behind. In memory then: the day the save
        # failed (that engine counts as at the limit for the rest of that day) and the time of
        # the last call (the 10 minute pace holds without the file).
        self.blocked_day = {"haiku": None, "sonnet": None}
        self.last_call = {"haiku": None, "sonnet": None}
        self.sleep_fn = time.sleep
        self._cache = {}
        self._verdicts = {}
        self._tick_noted = set()
        st = self.load_state()
        # Logon: the first board start of the day writes the report for the projects whose
        # inputs changed since their last report (tick). A day already started is not one.
        self.logon_pending = st.get("last_start_day") != self.today()

    # -- files
    def _cached(self, path):
        try:
            s = path.stat()
            key = (s.st_mtime_ns, s.st_size)
        except OSError:
            return {}
        hit = self._cache.get(path)
        if hit and hit[0] == key:
            return hit[1]
        d = load(path)
        if d is None:
            # The file is there but could not be read this moment (a save swapping it, or a
            # program holding it): the last good value, and nothing cached for this version,
            # so the next read tries again (M7 3f.1; the page never shows "No report yet" for
            # a report that exists).
            return hit[1] if hit else {}
        self._cache[path] = (key, d)
        return d

    @staticmethod
    def _shape_out(d):
        for k in ("lines", "reports"):
            if not isinstance(d.get(k), dict):
                d[k] = {}
        return d

    @staticmethod
    def _shape_state(d):
        if not isinstance(d.get("projects"), dict):
            d["projects"] = {}
        if not isinstance(d.get("calls"), dict):
            d["calls"] = {}
        return d

    def load_out(self):
        return self._shape_out(load(self.path) or {})

    def load_state(self):
        """The state for showing and choosing (an unreadable file reads as empty). Every load
        that feeds a save uses strict_state instead."""
        return self._shape_state(load(self.state_path) or {})

    def _strict(self, path):
        """(data, None) when read; a file that is not there is {} (a first run); a UTF-8 byte
        order mark is accepted. (None, reason) when the file is there but cannot be read (a
        program holding it), after the same short retries as _save (M7 3f.1: an unreadable
        state never turns into an empty one, which would reset the counts and the markers).
        A file that reads but does not parse (empty after a power cut, cut short, a JSON list)
        is not retried: it is set aside and the report starts fresh (_set_aside)."""
        err = None
        for attempt in range(8):
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    return d, None
                return self._set_aside(path, "not a JSON object")
            except FileNotFoundError:
                if path == self.state_path and self._broken_today():
                    return self._capped_day(), None
                return {}, None
            except OSError as exc:
                err = type(exc).__name__
            except ValueError:
                return self._set_aside(path, "not valid JSON")
            if attempt < 7:
                self.sleep_fn(0.05 * (attempt + 1))
        return None, err

    @staticmethod
    def _move(src, dst):
        """Moves src to dst, never deleting: a rename, else (another drive) shutil.move, which
        copies and then takes the original away only once the copy is made."""
        try:
            src.rename(dst)
        except OSError:
            import shutil
            shutil.move(str(src), str(dst))

    def _aside_target(self, path, stamp):
        """Where a broken copy goes (M7 Step 3c, the owner approved): the leftovers folder
        (config.leftovers_dir, subfolder report-broken), which the owner empties; data/
        is never cleaned up. Beside the file in data/ only when the leftovers folder cannot
        be made."""
        base = path.name[:-len(".json")] if path.name.endswith(".json") else path.name
        folder = config.leftovers_dir() / "report-broken"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            folder = path.parent
        target, n = folder / ("%s.broken-%s.json" % (base, stamp)), 1
        while target.exists():
            n += 1
            target = folder / ("%s.broken-%s-%d.json" % (base, stamp, n))
        return target

    def _aside_marker(self):
        """report-state.aside.json in this board's own data folder: the day a broken
        report-state.json was last set aside (M7 Step 3c round 3)."""
        return self.state_path.with_name("report-state.aside.json")

    def _mark_aside(self):
        """Notes in the data folder that a broken state is set aside today, before the move, so
        a later "no state file" that same day starts at the caps. Best effort: a refused write
        leaves the in-memory stop (blocked_day) to guard this run."""
        try:
            save(self._aside_marker(), {"day": self.today()})
        except OSError:
            pass

    def _broken_today(self):
        """True when a broken report-state.json was set aside today by this board: its marker
        in the data folder says today, or a broken copy dated today sits beside the file. Only
        this board's own data folder is read, never the shared leftovers folder, so a test and
        the real board never see each other's copies (M7 Step 3c round 3). With no state file
        now, today's count is unknown, never 0."""
        mark = load(self._aside_marker())
        if mark and mark.get("day") == self.today():
            return True
        stamp = dt.datetime.fromtimestamp(self.now_fn()).strftime("%Y%m%d")
        try:
            return any(self.state_path.parent.glob("report-state.broken-%s-*.json" % stamp))
        except OSError:
            return False

    def _capped_day(self):
        """A state for today with every engine at its cap: no run today, runs again after
        midnight. Saved when it can be; read as such either way."""
        today = self.today()
        fresh = {"day": today, "calls": {e: self.cap(e) for e in ENGINES}, "projects": {}, "last_start_day": today}
        if self._save(self.state_path, fresh):
            self._log("report-state.json was missing after a broken one was set aside today, and a capped "
                      "one could not be saved; no report runs today")
        return json.loads(json.dumps(fresh))

    def _set_aside(self, path, why):
        """A report file that does not parse: MOVED (never deleted) to the leftovers folder
        (M7 Step 3c; _aside_target), as report-state.broken-<date-time>.json or
        report.broken-<date-time>.json, and logged as a failure with the new name only. Then a
        fresh file: report.json empty (the page says "No report yet"); report-state.json with
        today's runs at their caps, so no run happens today and the normal runs come back after
        midnight (the page's promise).
        When the fresh report-state.json cannot be saved either (M7 Step 3c, the 3f.1 open item
        1), the day's cap must not be lost: the broken file is moved back, so the next read
        finds it again instead of no file (which would count from 0), and both engines stop
        for the rest of the day in memory (blocked_day), also if the move back fails.
        Returns (fresh data, None), or (None, reason) when the move or the save failed."""
        with self.state_lock:
            try:                                  # another thread may have set it aside already
                with open(path, "r", encoding="utf-8-sig") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    return d, None
            except FileNotFoundError:
                pass
            except (OSError, ValueError):
                pass
            stamp = dt.datetime.fromtimestamp(self.now_fn()).strftime("%Y%m%d-%H%M%S")
            target = self._aside_target(path, stamp)
            moved = False
            if path == self.state_path:
                self._mark_aside()
            if path.exists():
                try:
                    self._move(path, target)
                    moved = True
                except OSError as exc:
                    return None, "%s, and it could not be set aside (%s)" % (why, type(exc).__name__)
            where = "the leftovers folder" if target.parent != path.parent else "the data folder"
            if path == self.state_path:
                today = self.today()
                fresh = {"day": today, "calls": {e: self.cap(e) for e in ENGINES}, "projects": {},
                         "last_start_day": today}
                after = "started fresh; no report runs today, they come back after midnight"
            else:
                fresh = {"lines": {}, "reports": {}, "header": None}
                after = "started fresh with no report"
            err = self._save(path, fresh)
            back = ""
            if err and path == self.state_path:
                # Never a missing state after a broken one: put it back, and stop both engines.
                for e in ENGINES:
                    self.blocked_day[e] = self.today()
                back = "; no report runs today"
                if moved and not path.exists():
                    try:
                        self._move(target, path)
                        back = "; the broken file was put back and no report runs today"
                    except OSError as exc:
                        back = "; the broken file could not be put back (%s) and no report runs today" % (
                            type(exc).__name__)
            self._log("%s failed: it could not be read (%s); set aside as %s in %s; %s"
                      % (path.name, why, target.name, where,
                         after if not err else "and a fresh file could not be saved (%s)%s" % (err, back)))
            if err:
                return None, "%s, and a fresh file could not be saved (%s)" % (why, err)
            return json.loads(json.dumps(fresh)), None

    def strict_state(self):
        d, err = self._strict(self.state_path)
        return (self._shape_state(d), None) if d is not None else (None, err)

    def strict_out(self):
        d, err = self._strict(self.path)
        return (self._shape_out(d), None) if d is not None else (None, err)

    def _read_both(self, engine, trigger=""):
        """report-state.json and report.json read strictly, for a run that will save them.
        (st, out, None), or (None, None, reason) when one cannot be read: then nothing is
        saved, and the engine stops for the day, logged as a failure (_unreadable)."""
        st, err = self.strict_state()
        if st is None:
            return None, None, self._unreadable(engine, "report-state.json", err, trigger)
        out, err = self.strict_out()
        if out is None:
            return None, None, self._unreadable(engine, "report.json", err, trigger)
        return st, out, None

    def _save(self, path, data):
        """Saves with a few short retries: on Windows the swap of the new file can be refused
        for a moment while another program has the old one open, and a lost save would lose a
        count or a marker. Returns None when saved, else the error's name (PermissionError):
        the callers that save a count or a pace stamp then stop the engine for the day
        (_blocked)."""
        err = None
        for attempt in range(8):
            try:
                save(path, data)
                err = None
                break
            except OSError as exc:
                err = type(exc).__name__
                if attempt < 7:
                    self.sleep_fn(0.05 * (attempt + 1))
        self.version += 1
        return err

    def _blocked(self, engine, what, err, trigger="", verb="save"):
        """A count, a pace stamp or a run's result could not be saved, or the state could not
        be read before a save: no more runs of this engine today, in memory (at_cap), and the
        failure goes to summarizer.log."""
        self.blocked_day[engine] = self.today()
        self.last_error[engine] = ("the report could not %s %s (%s); no more %s runs today"
                                   % (verb, what, err, WHO[engine]))
        self._log("%s%s failed: %s could not be %s (%s); no more %s runs today"
                  % (engine, (" " + trigger) if trigger else "", what, "read" if verb == "read" else "saved",
                     err, WHO[engine]))

    def _unreadable(self, engine, which, err, trigger=""):
        self._blocked(engine, which, err, trigger, verb="read")
        return self.last_error[engine]

    def key(self):
        """For the board's live stream: moves on every change the page would show."""
        return (self.version, _identity(self.path), _identity(self.state_path))

    # -- pace
    def today(self):
        return dt.datetime.fromtimestamp(self.now_fn()).date().isoformat()

    def cap(self, engine):
        if engine in self.fixed_caps:
            return self.fixed_caps[engine]
        return config.report_cap(CAP_KEYS[engine], DEFAULT_CAPS[engine], self.data_dir)

    def used(self, st, engine):
        return int((st.get("calls") or {}).get(engine) or 0) if st.get("day") == self.today() else 0

    def blocked(self, engine):
        """True for the rest of a day on which a count or pace stamp could not be saved."""
        return self.blocked_day.get(engine) == self.today()

    def at_cap(self, st, engine):
        return self.blocked(engine) or self.used(st, engine) >= self.cap(engine)

    def waiting(self, st, engine):
        """True while the automatic pace says wait (10 minutes between runs, or the backoff
        after a failure). Refresh does not wait. The last call's time is also kept in memory,
        so the pace holds when the state file could not be saved."""
        p = st.get(engine) or {}
        now = self.now_fn()
        if float(p.get("next_allowed") or 0) > now:
            return True
        mem = self.last_call.get(engine)
        if mem is not None and now - mem < self.min_interval_s:
            return True
        last = p.get("last_attempt")
        return last is not None and now - float(last) < self.min_interval_s

    def _count_call(self, engine, trigger="", automatic=False):
        """Counts one call against the cap, all under the state lock: reads the state strictly,
        checks the cap again (and the pace, for an automatic run) on what it read, adds one
        and saves. None when the call may go ahead. Otherwise no call is made, and the answer
        says why: "limit" (the cap is used), "wait" (an automatic run came too soon), "read"
        or "save" (the state could not be read or the count not saved: the engine is at the
        limit for the rest of the day, _blocked)."""
        with self.state_lock:
            st, err = self.strict_state()
            if st is None:
                self._unreadable(engine, "report-state.json", err, trigger)
                return "read"
            if self.at_cap(st, engine):
                if not self.blocked(engine):
                    self.last_error[engine] = "the daily limit of %d %s runs is reached" % (
                        self.cap(engine), "report" if engine == "sonnet" else "one-liner")
                return "limit"
            if automatic and self.waiting(st, engine):
                return "wait"
            today = self.today()
            if st.get("day") != today:
                st["day"], st["calls"] = today, {}
            st["calls"][engine] = int(st["calls"].get(engine) or 0) + 1
            self.last_call[engine] = self.now_fn()
            st.setdefault(engine, {})["last_attempt"] = self.last_call[engine]
            err = self._save(self.state_path, st)
        if err:
            self._blocked(engine, "the run count", err, trigger)
            return "save"
        return None

    def _failed(self, engine, reason, failed=(), now=None):
        """A failed call: the wait doubles; the projects in failed get failed_at. When the
        state cannot be read or saved, the engine stops for the day (_blocked)."""
        with self.state_lock:
            st, err = self.strict_state()
            if st is None:
                self._unreadable(engine, "report-state.json", err)
                return self.backoff_base_s
            p = st.setdefault(engine, {})
            p["fail_count"] = int(p.get("fail_count") or 0) + 1
            wait = min(self.backoff_base_s * (2 ** (p["fail_count"] - 1)), self.backoff_cap_s)
            p["next_allowed"] = self.now_fn() + wait
            for pid in failed:
                st["projects"].setdefault(pid, {})["failed_at"] = iso(now or self.now_fn())
            err = self._save(self.state_path, st)
        self.last_error[engine] = reason
        if err:
            self._blocked(engine, "the wait after a failure", err)
        return wait

    def _save_run(self, engine, trigger, out, st, failed=()):
        """The end of a run that had an answer: report.json first, then report-state.json (the
        markers and the pace stamp). None when both were saved, else the reason, already
        logged as a failure. When report.json cannot be saved the markers are not saved
        either (the same lines stay new) and the run counts as failed (_failed)."""
        err = self._save(self.path, out)
        if err:
            reason = "the report could not be saved (%s)" % err
            wait = self._failed(engine, reason, failed=failed)
            self._log("%s%s failed: report.json could not be saved (%s); next automatic try in %d min"
                      % (engine, (" " + trigger) if trigger else "", err, wait // 60))
            return reason
        err = self._save(self.state_path, st)
        if err:
            self._blocked(engine, "the markers and the pace", err, trigger)
            return self.last_error[engine]
        return None

    def _ok(self, st, engine):
        p = st.setdefault(engine, {})
        p["fail_count"] = 0
        p["next_allowed"] = self.now_fn() + self.min_interval_s
        self.last_error[engine] = None

    # -- the board's parts
    def _context(self, board=None, doc=None):
        board = board if board is not None else self.board_fn()
        doc = doc if doc is not None else self.doc_fn()
        cards = {c["id"]: c for c in board.get("projects") or [] if isinstance(c, dict) and c.get("id")}
        entries = {p["id"]: p for p in (doc or {}).get("projects") or [] if isinstance(p, dict) and p.get("id")}
        return board, cards, entries

    def _gather(self, engine, pid, cards, entries, st, out, lines):
        card, project = cards.get(pid), entries.get(pid)
        if card is None or project is None:
            return None
        marker = ((st["projects"].get(pid) or {}).get(engine)) or {}
        if engine == "haiku":
            last = ((out["lines"].get(pid) or {}).get("text"))
        else:
            rows = (out["reports"].get(pid) or {}).get("rows") or {}
            last = {k: (rows.get(k) or {}).get("points") for k in ("now", "next", "you")} if rows else None
        return gather(engine, card, project, lines, marker, last, self.now_fn())

    # -- triggers
    def tick(self, lines=None):
        """The automatic triggers, checked every 30 s by the board (main.State.planner_loop):
        logon once a day, then a new verdict, then the one-liners. A run starts in its own
        thread, so the board never waits for a model."""
        lines = lines if lines is not None else self.lines_fn()
        started = []
        if self.logon_pending:
            if self._start("sonnet", self._logon, lines):
                started.append("logon")
            return started
        st, err = self.strict_state()
        if st is None:
            # Unreadable now (a program holds it): the next tick tries again. Said in the log
            # once a day per cause, not every 30 seconds (3f.1 round 3).
            key = (self.today(), err)
            if key not in self._tick_noted:
                self._tick_noted.add(key)
                self._log("haiku failed: report-state.json could not be read (%s); the automatic "
                          "report runs wait until it can be read" % err)
            return started
        board, cards, entries = self._context()
        active = planner.active_ids(board)
        if not self.at_cap(st, "sonnet") and not self.waiting(st, "sonnet") and not self.locks["sonnet"].locked():
            due = self.verdict_due(active, cards, entries, st, lines)
            trigger = "verdict"
            if not due:
                due, trigger = self.plan_due(active, cards, entries, st), "plan"
            if due and self._start("sonnet", self._run_sonnet_auto, due, trigger, lines):
                started.append(trigger)
        if not self.at_cap(st, "haiku") and not self.waiting(st, "haiku") and not self.locks["haiku"].locked():
            due = self.haiku_due(active, cards, entries, st)
            if due and self._start("haiku", self._run_haiku_auto, due, lines):
                started.append("haiku")
        return started

    def _start(self, engine, fn, *args):
        if not self.locks[engine].acquire(blocking=False):
            return False

        def body():
            # fn owns the lock from here and always releases it (its finally).
            try:
                fn(*args, locked=True)
            except Exception as exc:                 # the board must never die with a report
                self.last_error[engine] = "report error (%s)" % type(exc).__name__
        threading.Thread(target=body, daemon=True).start()
        return True

    def _run_haiku_auto(self, pids, lines=None, locked=False):
        """A one-liner run the triggers started: the pace is checked again with the count."""
        return self.run_haiku(pids, lines, locked=locked, automatic=True)

    def _run_sonnet_auto(self, pids, trigger, lines=None, locked=False):
        """A verdict or plan run the triggers started: the pace is checked again too."""
        return self.run_sonnet(pids, trigger, lines, locked=locked, automatic=True)

    def _quiet(self, g):
        """The project's plan and log files have not changed for quiet_s."""
        times = [x[0] / 1e9 for x in g["ident"].values() if x]
        return not times or self.now_fn() - max(times) >= self.quiet_s

    def verdict_due(self, active, cards, entries, st, lines):
        """Active projects with a new verdict heading in the log since their last report, now
        quiet. A verdict a run already tried (its answer was not usable) does not fire again;
        its lines are still read by the next report. The check is kept per log time and size,
        so an unchanged log is not read again every 30 seconds."""
        out = self.load_out()
        due = []
        for pid in active:
            card, project = cards.get(pid), entries.get(pid)
            if card is None or project is None:
                continue
            ps = st["projects"].get(pid) or {}
            files = project_files(project, card.get("team"))
            log_id, plan_id = _identity(files["log"]), _identity(files["plan"])
            if not log_id:
                continue
            tried = tuple(ps.get("tried_verdicts") or ())
            marker = ps.get("sonnet") or {}
            key = (tuple(log_id), tuple(plan_id or ()), marker.get("at"), len(marker.get("log_keys") or ()),
                   marker.get("next_hash"), tried)
            hit = self._verdicts.get(pid)
            if hit and hit[0] == key:
                fresh, changed_at = hit[1], hit[2]
            else:
                g = self._gather("sonnet", pid, cards, entries, st, out, [])
                fresh = [k for k in (g["verdicts"] if g else []) if k not in set(tried)]
                changed_at = max([x[0] / 1e9 for x in g["ident"].values() if x] or [0]) if g else 0
                self._verdicts[pid] = (key, fresh, changed_at)
            if fresh and self.now_fn() - changed_at >= self.quiet_s:
                due.append(pid)
        return due[:MAX_BATCH]

    def plan_due(self, active, cards, entries, st):
        """Active projects whose plan's next list changed since their last report (its hash
        against the Sonnet marker), quiet now. A list a run already tried (tried_next) does
        not fire again. A project with no report yet waits for logon or Refresh."""
        out = self.load_out()
        due = []
        for pid in active:
            card, project = cards.get(pid), entries.get(pid)
            ps = st["projects"].get(pid) or {}
            marker = ps.get("sonnet") or {}
            if card is None or project is None or "at" not in marker:
                continue
            plan_id = _identity(project_files(project, card.get("team"))["plan"])
            if not plan_id or self.now_fn() - plan_id[0] / 1e9 < self.quiet_s:
                continue
            key = ("plan", tuple(plan_id), marker.get("next_hash"), ps.get("tried_next"))
            hit = self._verdicts.get(("plan", pid))
            if hit and hit[0] == key:
                fresh = hit[1]
            else:
                g = self._gather("sonnet", pid, cards, entries, st, out, [])
                h = g["next_hash"] if g else None
                fresh = bool(h) and h != marker.get("next_hash") and h != ps.get("tried_next")
                self._verdicts[("plan", pid)] = (key, fresh)
            if fresh:
                due.append(pid)
        return due[:MAX_BATCH]

    def haiku_due(self, active, cards, entries, st):
        """Active projects whose plan or log changed (time or size) since the last line and are
        quiet now. A change that brings no new log line and no other next list is noted here,
        so it never costs a run."""
        due, noted = [], None
        for pid in active:
            card, project = cards.get(pid), entries.get(pid)
            if card is None or project is None:
                continue
            files = project_files(project, card.get("team"))
            ident = {"plan": _identity(files["plan"]), "log": _identity(files["log"])}
            if not ident["plan"] and not ident["log"]:
                continue
            marker = (st["projects"].get(pid) or {}).get("haiku") or {}
            if marker.get("files") == ident:
                continue
            times = [x[0] / 1e9 for x in ident.values() if x]
            if self.now_fn() - max(times) < self.quiet_s:
                continue
            due.append(pid)
        if due:
            out = self.load_out()
            keep = []
            for pid in due:
                g = self._gather("haiku", pid, cards, entries, st, out, [])
                if g is None:
                    continue
                if g["has_new_log"] or g["next_hash"] != ((st["projects"].get(pid) or {}).get("haiku") or {}).get("next_hash"):
                    keep.append(pid)
                else:
                    noted = noted or {}
                    noted[pid] = g["ident"]
            if noted:
                with self.state_lock:
                    fresh, _ = self.strict_state()
                    if fresh is not None:          # unreadable: nothing saved, noted next tick
                        for pid, ident in noted.items():
                            fresh["projects"].setdefault(pid, {}).setdefault("haiku", {})["files"] = ident
                        self._save(self.state_path, fresh)
            due = keep
        return due[:MAX_BATCH]

    def _logon(self, lines, locked=False):
        """First board start of the day: one Sonnet run for the active projects whose inputs
        changed since their last report (or that have none yet); the others are marked as
        checked, so their Report says nothing changed. No run when the cap is used."""
        handed = False
        try:
            st = self.load_state()
            out = self.load_out()
            board, cards, entries = self._context()
            due, unchanged, now = [], [], iso(self.now_fn())
            for pid in planner.active_ids(board):
                g = self._gather("sonnet", pid, cards, entries, st, out, lines)
                if g is None:
                    continue
                if pid not in out["reports"] or g["changed"]:
                    due.append(pid)
                else:
                    unchanged.append(pid)
            with self.state_lock:
                st, err = self.strict_state()
                if st is None:
                    # Never an empty state saved over an unreadable one (it would lose the
                    # counts and the markers): Sonnet stops for the day, logged as a failure.
                    self.logon_pending = False
                    self._unreadable("sonnet", "report-state.json", err, "logon")
                    return {"ok": False, "limit": True}
                for pid in unchanged:
                    st["projects"].setdefault(pid, {})["checked_at"] = now
                st["last_start_day"] = self.today()
                self._save(self.state_path, st)
            self.logon_pending = False
            self._log("logon: %d due, %d unchanged" % (len(due), len(planner.active_ids(board)) - len(due)))
            if due and not self.at_cap(st, "sonnet"):
                handed = True
                return self.run_sonnet(due[:MAX_BATCH], "logon", lines, locked=locked)
            return {"ok": True, "ran": False}
        finally:
            if locked and not handed:
                self.locks["sonnet"].release()

    def refresh(self, pid, lines=None, background=True):
        """The Refresh report button: one project, now. Nothing changed since its report: no
        run, the report says so. Returns (http status, answer)."""
        lines = lines if lines is not None else self.lines_fn()
        board, cards, entries = self._context()
        if pid not in cards or pid not in entries:
            return 400, {"ok": False, "error": Said("rsv.noSuchProject")}
        if not self.locks["sonnet"].acquire(blocking=False):
            return 409, {"ok": False, "busy": True, "error": Said("rsv.busyNow")}
        handed = False
        try:
            st, err = self.strict_state()
            if st is None:
                self._unreadable("sonnet", "report-state.json", err, "refresh")
            if st is None or self.at_cap(st, "sonnet"):
                why = (self.last_error["sonnet"] if self.blocked("sonnet") and self.last_error["sonnet"]
                       else Said("rsv.runsUsed", n=self.cap("sonnet")))
                return 429, {"ok": False, "limit": True, "error": why}
            out = self.load_out()
            g = self._gather("sonnet", pid, cards, entries, st, out, lines)
            if pid in out["reports"] and not g["changed"]:
                with self.state_lock:
                    st, err = self.strict_state()
                    if st is not None:             # unreadable: the check is not saved
                        p = st["projects"].setdefault(pid, {})
                        p["checked_at"] = iso(self.now_fn())
                        p.pop("failed_at", None)
                        self._save(self.state_path, st)
                self._log("refresh %s: nothing changed, no run" % pid)
                return 200, {"ok": True, "unchanged": True}
            self.running["sonnet"] = {pid}
            self.version += 1
            if not background:
                handed = True
                r = self.run_sonnet([pid], "refresh", lines, locked=True)
                return 200, dict(r, running=False)
            threading.Thread(target=self._refresh_body, args=(pid, lines), daemon=True).start()
            handed = True
            return 200, {"ok": True, "running": True}
        finally:
            if not handed:
                self.locks["sonnet"].release()

    def _refresh_body(self, pid, lines):
        try:
            self.run_sonnet([pid], "refresh", lines, locked=True)   # releases the lock itself
        except Exception as exc:
            self.last_error["sonnet"] = "report error (%s)" % type(exc).__name__

    # -- runs
    def run_sonnet(self, pids, trigger, lines=None, locked=False, automatic=False):
        """One batched Sonnet run for these projects. Never raises on a model problem; a
        failure keeps every old report and marks these projects failed (state g). locked: the
        caller holds the Sonnet lock already; it is released here either way. automatic (a
        verdict or plan run the triggers started): the 10 minute pace is checked again with
        the count; Refresh, the logon run and the --once command are not paced."""
        if not locked and not self.locks["sonnet"].acquire(blocking=False):
            return {"ok": False, "busy": True}
        try:
            lines = lines if lines is not None else self.lines_fn()
            board, cards, entries = self._context()
            st, out, problem = self._read_both("sonnet", trigger)
            if problem:
                return {"ok": False, "limit": True}
            if self.at_cap(st, "sonnet"):
                if not self.blocked("sonnet"):          # else last_error says why already
                    self.last_error["sonnet"] = "the daily limit of %d report runs is reached" % self.cap("sonnet")
                return {"ok": False, "limit": True}
            inputs = {}
            for pid in pids:
                g = self._gather("sonnet", pid, cards, entries, st, out, lines)
                if g is not None:
                    inputs[pid] = g
                if len(inputs) >= MAX_BATCH:
                    break
            if not inputs:
                return {"ok": False, "error": "no such project"}
            self.running["sonnet"] = set(inputs)
            why = self._count_call("sonnet", trigger, automatic=automatic)
            if why:                                           # no call: see _count_call
                return {"ok": False, "waiting": True} if why == "wait" else {"ok": False, "limit": True}
            now = self.now_fn()
            lang = self.lang_fn()                    # Step 13e: the report is written in the board's language
            try:
                raw = call("sonnet", prompt_text("sonnet", [g["input"] for g in inputs.values()], now=now),
                           self.command, cwd=self.cwd, timeout=self.timeouts.get("sonnet"), lang=lang)
                data, model = parse_answer("sonnet", raw)
            except ValueError as exc:
                wait = self._failed("sonnet", str(exc), failed=list(inputs), now=now)
                self._log("sonnet %s failed: %s; next automatic try in %d min" % (trigger, exc, wait // 60))
                return {"ok": False, "error": str(exc)}
            answers = data.get("reports") if isinstance(data.get("reports"), dict) else {}
            done, bad = [], []
            with self.state_lock:
                st, out, problem = self._read_both("sonnet", trigger)
                for pid, g in (inputs.items() if not problem else ()):
                    rows = clean_report(answers.get(pid), g, cards[pid], lang)
                    p = st["projects"].setdefault(pid, {})
                    if rows is None:
                        p["failed_at"] = iso(now)
                        # This verdict and this next list do not start another run by
                        # themselves (the cap is small); their lines stay new for the next report.
                        p["tried_verdicts"] = sorted(set(p.get("tried_verdicts") or []) | set(g["verdicts"]))
                        p["tried_next"] = g["next_hash"]
                        bad.append(pid)
                        continue
                    out["reports"][pid] = {"rows": rows, "at": iso(now), "basis": g["basis"], "model": model,
                                           "files": g["files"], "lang": lang}
                    p["sonnet"] = {"log_keys": g["keys"], "capped": g["capped"], "next_hash": g["next_hash"],
                                   "at": iso(now)}
                    for k in ("failed_at", "checked_at", "tried_verdicts", "tried_next"):
                        p.pop(k, None)
                    done.append(pid)
                if not problem:
                    self._ok(st, "sonnet")
                    problem = self._save_run("sonnet", trigger, out, st, failed=list(inputs))
            if problem:
                return {"ok": False, "error": problem}
            if not done:
                self.last_error["sonnet"] = "Sonnet's answer had nothing usable after the safety check"
            # Ids and counts only, never model text.
            self._log("sonnet %s ok: %d of %d projects%s" % (trigger, len(done), len(inputs),
                                                            ("; unusable: " + ", ".join(bad)) if bad else ""))
            return {"ok": bool(done), "projects": done, "unusable": bad, "model": model}
        finally:
            self.running["sonnet"] = set()
            self.version += 1
            self.locks["sonnet"].release()

    def run_haiku(self, pids, lines=None, locked=False, force=False, automatic=False):
        """One batched Haiku run: a line for each of these projects and the header sentence.
        force (the --once command only): run even when nothing new is in the files.
        automatic (the triggers): the 10 minute pace is checked again with the count."""
        if not locked and not self.locks["haiku"].acquire(blocking=False):
            return {"ok": False, "busy": True}
        try:
            lines = lines if lines is not None else self.lines_fn()
            board, cards, entries = self._context()
            st, out, problem = self._read_both("haiku")
            if problem:
                return {"ok": False, "limit": True}
            if self.at_cap(st, "haiku"):
                if not self.blocked("haiku"):          # else last_error says why already
                    self.last_error["haiku"] = "the daily limit of %d one-liner runs is reached" % self.cap("haiku")
                return {"ok": False, "limit": True}
            inputs = {}
            for pid in pids:
                g = self._gather("haiku", pid, cards, entries, st, out, lines)
                if g is None or not (force or g["changed"]):
                    continue
                inputs[pid] = g
                if len(inputs) >= MAX_BATCH:
                    break
            if not inputs:
                return {"ok": False, "error": "nothing new"}
            active = planner.active_ids(board)
            others = [{"name": cards[x].get("name"), "line": (out["lines"].get(x) or {}).get("text")}
                      for x in active if x not in inputs and x in cards and (out["lines"].get(x) or {}).get("text")]
            self.running["haiku"] = set(inputs)
            why = self._count_call("haiku", automatic=automatic)
            if why:                                           # no call: see _count_call
                return {"ok": False, "waiting": True} if why == "wait" else {"ok": False, "limit": True}
            now = self.now_fn()
            lang = self.lang_fn()                    # Step 13e: the lines are written in the board's language
            try:
                raw = call("haiku", prompt_text("haiku", [g["input"] for g in inputs.values()], others, now=now),
                           self.command, cwd=self.cwd, timeout=self.timeouts.get("haiku"), lang=lang)
                data, model = parse_answer("haiku", raw)
            except ValueError as exc:
                wait = self._failed("haiku", str(exc))
                self._log("haiku failed: %s; next try in %d min" % (exc, wait // 60))
                return {"ok": False, "error": str(exc)}
            answers = data.get("lines") if isinstance(data.get("lines"), dict) else {}
            got, bad = [], []
            header = clean_header(data.get("header"), list(cards.values()), active, lang)
            with self.state_lock:
                st, out, problem = self._read_both("haiku")
                for pid, g in (inputs.items() if not problem else ()):
                    line = clean_line(answers.get(pid), g["ref_text"], g.get("ref_style"), lang)
                    if line:
                        out["lines"][pid] = {"text": line, "at": iso(now), "lang": lang}
                        got.append(pid)
                    else:
                        bad.append(pid)
                    # Covered either way, like the planner's "nothing usable": the same input
                    # is not sent again.
                    st["projects"].setdefault(pid, {})["haiku"] = {
                        "log_keys": g["keys"], "capped": g["capped"], "next_hash": g["next_hash"],
                        "at": iso(now), "files": g["ident"]}
                if not problem:
                    out["header"] = {"text": header, "at": iso(now), "lang": lang} if header else None
                    self._ok(st, "haiku")
                    problem = self._save_run("haiku", "", out, st)
            if problem:
                return {"ok": False, "error": problem}
            self._log("haiku ok: %d of %d lines, header %s%s" % (
                len(got), len(inputs), "kept" if header else "left out",
                ("; unusable: " + ", ".join(bad)) if bad else ""))
            return {"ok": bool(got or header), "projects": got, "unusable": bad, "header": bool(header),
                    "model": model}
        finally:
            self.running["haiku"] = set()
            self.version += 1
            self.locks["haiku"].release()

    # -- what the page reads
    def attach(self, data):
        """Adds data["report"] and each card's "report" (a copy of the board dict). Reads only
        the two state files (cached by time and size): no model, no project file."""
        out = self._cached(self.path)
        st = self._cached(self.state_path)
        cards = data.get("projects") or []
        active = planner.active_ids(data)
        lines = out.get("lines") if isinstance(out.get("lines"), dict) else {}
        reports = out.get("reports") if isinstance(out.get("reports"), dict) else {}
        projects = st.get("projects") if isinstance(st.get("projects"), dict) else {}
        head = out.get("header") if isinstance(out.get("header"), dict) else {}
        header = head.get("text") if isinstance(head.get("text"), str) else None
        if header and clean_header(header, cards, active, head.get("lang")) != header:
            header = None                 # it names a project that is resting or done by now
        used = self.used(st, "sonnet")
        data["report"] = {"enabled": config.report_enabled(self.data_dir), "header": header,
                          "header_at": head.get("at") if header else None,
                          "sonnet_cap": self.cap("sonnet"), "sonnet_used": used,
                          # A count that could not be saved shows as the daily limit (state e).
                          "limit": used >= self.cap("sonnet") or self.blocked("sonnet"),
                          "haiku_cap": self.cap("haiku"), "haiku_used": self.used(st, "haiku")}
        new = []
        for c in cards:
            pid = c.get("id")
            ln = lines.get(pid) if isinstance(lines.get(pid), dict) else {}
            rep = reports.get(pid) if isinstance(reports.get(pid), dict) else {}
            ps = projects.get(pid) if isinstance(projects.get(pid), dict) else {}
            new.append(dict(c, report={
                "line": ln.get("text") if isinstance(ln.get("text"), str) else None,
                "line_at": ln.get("at"),
                "rows": rep.get("rows") if isinstance(rep.get("rows"), dict) else None,
                "at": rep.get("at"), "basis": rep.get("basis"),
                # Step 13e: the language the report was written in (a report from before 13e: English)
                "lang": rep.get("lang") if rep.get("lang") in words.LANGS else ("en" if rep else None),
                "checked_at": ps.get("checked_at"), "failed_at": ps.get("failed_at"),
                "running": pid in self.running["sonnet"]}))
        data["projects"] = new
        return data

    def _log(self, msg):
        # Never model text and never input text: outcomes, ids and counts only.
        try:
            with open(self.data_dir / LOG_NAME, "a", encoding="ascii", errors="replace") as f:
                f.write("%s report %s\n" % (iso(self.now_fn()), msg))
        except OSError:
            pass


# ------------------------------------------------------------------ the --once command

def _slug(s):
    return projects.plain_slug(s)          # accents drop cleanly: "cafe clube" finds Café Clube


def find_id(board, wanted):
    """A project id from an id or a name ("crew-board" finds Crew Board), or None."""
    w = _slug(wanted)
    for c in board.get("projects") or []:
        if c.get("id") == wanted or _slug(c.get("id")) == w or _slug(c.get("name")) == w:
            return c.get("id")
    return None


def main(argv):
    """python -m server.report --once haiku|sonnet [--project ID] [--data-dir PATH] [--even-if-off]
    One real run on this PC's own data (it counts against the daily cap). It refuses while the
    report is off, unless --even-if-off is given. Prints the outcome and the saved, scrubbed
    result."""
    from . import main as main_mod

    def arg(name):
        return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None
    engine = arg("--once")
    if engine not in ENGINES:
        print("usage: python -m server.report --once haiku|sonnet [--project ID] [--data-dir PATH] [--even-if-off]")
        return 2
    data_dir = Path(arg("--data-dir") or config.DATA_DIR)
    if not config.report_enabled(data_dir) and "--even-if-off" not in argv:
        print('The report is off ("report": true and "planner": true are not both in '
              'data/local-settings.json). Nothing was sent. Add --even-if-off to run it once anyway.')
        return 2
    st = main_mod.State(data_dir)
    st._cold = False
    board = st.board()
    rep = st.reporter
    wanted = arg("--project")
    if wanted:
        pid = find_id(board, wanted)
        if pid is None:
            print("There is no project %r on the board." % wanted)
            return 2
        pids = [pid]
    elif engine == "sonnet":
        print("A Sonnet run needs --project ID.")
        return 2
    else:
        pids = planner.active_ids(board)
    s = rep.load_state()
    print("%s (%s): %d of %d runs used today." % (WHO[engine], ENGINES[engine], rep.used(s, engine), rep.cap(engine)))
    lines = st.reporter.lines_fn()
    if engine == "haiku":
        r = rep.run_haiku(pids, lines, force=True)
    else:
        r = rep.run_sonnet(pids, "once", lines)
    print("Outcome: %s" % json.dumps(r, ensure_ascii=True))
    if rep.last_error[engine]:
        print("Problem: %s" % rep.last_error[engine])
    out = rep.load_out()
    for pid in pids:
        files = None
        if engine == "haiku":
            print("%s line: %s" % (pid, (out["lines"].get(pid) or {}).get("text")))
        else:
            got = out["reports"].get(pid) or {}
            files = got.get("files")
            for k, label in (("done", "Done since last time"), ("now", "Now"), ("next", "Next phase"),
                             ("you", "You need to")):
                row = (got.get("rows") or {}).get(k) or {}
                print("%s %s: %s%s" % (pid, label, " | ".join(row.get("points") or []),
                                       (" (Tell Claude: %s)" % row["hint"]) if row.get("hint") else ""))
            print("%s basis: %s, files: %s" % (pid, got.get("basis"), json.dumps(files)))
    if engine == "haiku":
        print("header: %s" % ((out.get("header") or {}).get("text")))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
