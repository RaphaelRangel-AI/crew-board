"""data/schedule.yaml: time blocks that put a project on a day ("Stamp App, Tuesday morning").

Facts only: a block is a project id, a day, a time window and an optional short note (at
most 6 words) that must pass redact() and the planner scrubber; a note that fails is left
out and counted. The file is the user's; the board only reads it.

Every value is read as TEXT from the YAML nodes (no date or number guessing), so "14:00"
and 14:00 mean the same and an impossible date cannot crash the file. A bad block is
skipped on its own with {line, problem}; a file that cannot be used at all keeps the last
good blocks on screen, like projects.yaml.

Format:
    version: 1
    blocks:
      - project: stamp-app
        day: tuesday            # monday..sunday, weekdays, daily, or YYYY-MM-DD
        when: morning           # morning, afternoon, evening; or start: and end:
        note: review            # optional, at most 6 words
"""

import datetime as dt
import re
from pathlib import Path

import yaml

from . import activity, planner, projects
from .words import say               # Step 13e: problems in the language the board is built in

hook = activity.hook
MAX_BLOCKS = 60
NOTE_WORDS = 6
PAST_KEEP_DAYS = 7
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
WHEN = {"morning": ("09:00", "12:00"), "afternoon": ("13:00", "17:00"), "evening": ("19:00", "22:00")}
KNOWN_KEYS = {"project", "day", "when", "start", "end", "note"}
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _text(node):
    """A scalar node's text, or None for anything else (lists, mappings)."""
    if isinstance(node, yaml.ScalarNode):
        v = node.value
        return None if node.tag == "tag:yaml.org,2002:null" else str(v).strip()
    return None


def _time(v):
    m = _TIME.match(v or "")
    return "%02d:%02d" % (int(m.group(1)), int(m.group(2))) if m else None


def _short(v, n=24):
    """A value quoted back in a problem message: redacted and short."""
    return hook.redact(str(v))[:n]


def _note(raw):
    """(note or None, dropped?)"""
    if raw is None or raw == "":
        return None, False
    red = hook.redact(raw)
    s = planner.scrub(raw, lenient_words=True) if red == raw else None
    if not s or s != " ".join(raw.split()) or len(s.split()) > NOTE_WORDS:
        return None, True
    return s, False


def check_block(fields, project_ids, today):
    """(block or None, problem or None, note_dropped). fields: key -> text."""
    pid = fields.get("project")
    if not pid:
        return None, say("sch.needsProject", field="project:"), False
    if pid not in project_ids:
        return None, say("sch.notInYaml", id=_short(pid)), False
    day = (fields.get("day") or "").lower()
    if not day:
        return None, say("sch.needsDay"), False
    if day not in WEEKDAYS and day not in ("weekdays", "daily"):
        try:
            d = dt.date.fromisoformat(day)
        except ValueError:
            return None, say("sch.badDay", day=_short(fields.get("day"))), False
        if (today - d).days > PAST_KEEP_DAYS:
            return None, say("sch.datePassed"), False
        day = d.isoformat()
    when = (fields.get("when") or "").lower()
    has_times = fields.get("start") is not None or fields.get("end") is not None
    if when and has_times:
        return None, say("sch.notBoth"), False
    if when:
        if when not in WHEN:
            return None, say("sch.badWhen", when=_short(fields.get("when"))), False
        start, end = WHEN[when]
    elif has_times:
        start, end = _time(fields.get("start")), _time(fields.get("end"))
        if not start:
            return None, say("sch.badStart", start=_short(fields.get("start"))), False
        if not end:
            return None, say("sch.badEnd", end=_short(fields.get("end"))), False
        if end <= start:
            return None, say("sch.endBeforeStart", end=end, start=start), False
    else:
        return None, say("sch.giveTimes"), False
    note, dropped = _note(fields.get("note"))
    return {"project": pid, "day": day, "start": start, "end": end, "note": note}, None, dropped


class ScheduleError(Exception):
    def __init__(self, line, problem):
        super().__init__(problem)
        self.line = line
        self.problem = problem


def parse(text, project_ids, today):
    """(blocks, problems). Raises ScheduleError when the file as a whole is unusable.
    Each problem: {line, problem, kind: "block" (skipped) or "note" (note left out)}."""
    if not text.strip():
        return [], []
    try:
        root = yaml.compose(text, Loader=projects._NoDatesLoader)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        raise ScheduleError(mark.line + 1 if mark else None, say("sch.badYaml"))
    if root is None:
        return [], []
    blocks_node = None
    if isinstance(root, yaml.MappingNode):
        for k, v in root.value:
            if _text(k) == "blocks":
                blocks_node = v
    if (isinstance(blocks_node, yaml.ScalarNode) and blocks_node.tag == "tag:yaml.org,2002:null"):
        return [], []                                 # "blocks:" with nothing after it
    if not isinstance(blocks_node, yaml.SequenceNode):
        line = blocks_node.start_mark.line + 1 if blocks_node is not None else 1
        raise ScheduleError(line, say("sch.noBlocks"))
    ids = set(project_ids)
    blocks, problems = [], []
    for i, item in enumerate(blocks_node.value):
        line = item.start_mark.line + 1
        if i >= MAX_BLOCKS:
            problems.append({"line": line, "kind": "block",
                             "problem": say("sch.tooMany", n=MAX_BLOCKS)})
            break
        if not isinstance(item, yaml.MappingNode):
            problems.append({"line": line, "kind": "block",
                             "problem": say("sch.blockShape", project="project:", day="day:")})
            continue
        fields = {}
        for k, v in item.value:
            key = _text(k)
            if key in KNOWN_KEYS:
                fields[key] = _text(v)
        block, problem, dropped = check_block(fields, ids, today)
        if problem:
            problems.append({"line": line, "kind": "block", "problem": problem})
            continue
        if dropped:
            problems.append({"line": line, "kind": "note",
                             "problem": say("sch.noteLeftOut", n=NOTE_WORDS)})
        block["line"] = line
        blocks.append(block)
    return blocks, problems


def applies(block, date):
    day = block["day"]
    if day == "daily":
        return True
    if day == "weekdays":
        return date.weekday() < 5
    if day in WEEKDAYS:
        return WEEKDAYS.index(day) == date.weekday()
    return day == date.isoformat()


def blocks_for(blocks, date):
    """The blocks that apply to one local date, sorted by start time."""
    return sorted((b for b in blocks if applies(b, date)), key=lambda b: (b["start"], b["end"], b["project"]))


def week_of(date):
    """The local Monday to Sunday that holds date."""
    monday = date - dt.timedelta(days=date.weekday())
    return [monday + dt.timedelta(days=i) for i in range(7)]


class Store:
    """Reads schedule.yaml, remembers the last good blocks for a broken file."""

    def __init__(self, path):
        self.path = Path(path)
        self.last_good = None

    def mtime(self):
        try:
            return self.path.stat().st_mtime_ns
        except OSError:
            return None

    def read(self, project_ids, today):
        """{has_file, blocks, problems, showing_last_good}"""
        if not self.path.exists():
            self.last_good = []
            return {"has_file": False, "blocks": [], "problems": [], "showing_last_good": False}
        try:
            text = self.path.read_text(encoding="utf-8")
            blocks, problems = parse(text, project_ids, today)
        except ScheduleError as exc:
            kept = self.last_good is not None
            return {"has_file": True, "blocks": list(self.last_good or []), "showing_last_good": kept,
                    "problems": [{"line": exc.line, "kind": "file", "problem": exc.problem}]}
        except (OSError, UnicodeDecodeError) as exc:
            kept = self.last_good is not None
            return {"has_file": True, "blocks": list(self.last_good or []), "showing_last_good": kept,
                    "problems": [{"line": None, "kind": "file",
                                  "problem": say("sch.unopened", error=type(exc).__name__)}]}
        self.last_good = blocks
        return {"has_file": True, "blocks": blocks, "problems": problems, "showing_last_good": False}
