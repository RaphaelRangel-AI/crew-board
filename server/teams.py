"""Team files (M7): data/teams/<project-id>.json, one per project. The format is in
docs/TEAM-MAP-SPEC.md, section "Data".

validate_file(path) and validate_text(text, ...) return a list of errors. Each error is a
dict {path, line, text, reason}: the file, the line number of the offending key or value,
the text of that line, and the reason in plain words. format_error() prints it as

    data/teams/my-project.json:42:       "reports_to": "critc",
      reports_to names "critc", which is not an agent in this file.

Python's json module gives no positions, so this module has a small parser that keeps
the line of every key and value. Syntax errors come from the json module itself (it
reports their line), so the small parser only ever sees valid JSON.

Output items are checked for real: a commit must resolve in the project's repo (git
cat-file, read only, no network), a file must exist, and a test id must be in the last
recorded unit test run (data/test-runs/last-unit.json, written by tests/run_unit.py).
Nothing here writes a file.
"""

import datetime as dt
import difflib
import json
import re
import subprocess
from bisect import bisect_left
from json.decoder import scanstring
from pathlib import Path

import yaml

from . import config, model_names, proctools, projects, teamlive, words

TOP_FIELDS = ("project", "phases", "status_line", "progress", "progress_tag", "updated",
              "milestones", "agents")
TOP_OPTIONAL = {"milestones"}
# Optional too (M7 Step 3f): which files the daily report reads as the project's plan and
# log, relative to the project's first folder in projects.yaml. Without them the report finds
# them by name (server/report.py, project_files).
REPORT_FIELDS = ("plan_file", "log_file")
# Optional too (M7 Step 3c): "groups" only gives the full map's frames their titles, a list
# of {"supervisor": <an agent under owner with agents under it>, "title": <at most 40
# characters, may be empty>}. Who is in a group always comes from reports_to.
GROUPS_FIELD = "groups"
GROUP_FIELDS = ("supervisor", "title")
GROUP_TITLE_MAX = 40
# Optional too (M7 Step 4a): the plan's current step, one of the phases, written by step setup
# (tools/plan_step.py). A role whose phase is another one is "not used in this step".
STEP_FIELD = "current_step"
# Optional too (M7 Step 4b): when step setup set the current step, a UTC time written as
# "2026-10-29T23:41:07Z". A run that ended before it was in step while it ran, so the board
# never flags it as running another step (the stale flag of 4b's step setup).
STEP_SINCE_FIELD = "current_step_since"
STEP_SINCE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")   # fullmatch
# Optional too (M7 Step 5b, the project starter): "archived" keeps the roles a step change took off
# the map (2026-11-04: archived means off the map, kept and dated, never erased): each item
# is the agent as it was, plus "archived_on" (the date) and "archived_after" (the step it was last
# used in).
ARCHIVED_FIELD = "archived"
ARCHIVE_EXTRA = ("archived_on", "archived_after")
# Optional too (M7 Step 8.3, 2026-11-21): "set_aside", the design view's gap hints a person looked
# at and left ("Leave it"): [{"box": <an agent on the map>, "kind": <one of SET_ASIDE_KINDS>}], each pair
# once. Written by the board's Save (server/design.py); a file without it is a team with nothing left aside.
SET_ASIDE_FIELD = "set_aside"
SET_ASIDE_KINDS = ("nocheck", "same", "noline")
# Optional too (M7 Step 4b.2.1, PAUSED, 2026-11-04): "paused" is written by tools/pause.py when
# the work is paused on purpose: {"since": <UTC time like current_step_since>, "reason": <a few
# words>}; it is removed when the work resumes, and the pause goes into "pauses", the list of past
# pauses ({"from", "to", "reason"}, newest last), so paused time is never counted as worked time.
PAUSED_FIELD = "paused"
PAUSES_FIELD = "pauses"
PAUSE_FIELDS = ("since", "reason")
PAUSE_SPAN_FIELDS = ("from", "to", "reason")
PAUSE_REASON_MAX = 120
PAUSES_KEEP = 40
# Optional too (M7 Step 10d, design section 6): "stops", the review loops stopped on purpose, written by
# tools/stophere.py: [{"step": <step id>, "round": <the last round, "3" or "8b">, "by": <who stopped it>, "at": <UTC
# time>, "why", "open" (what was still open), "went" (where it went)}], newest last, one per step and round (a
# second stop of the same loop replaces the first). A file without it is a team with no loop stopped.
STOPS_FIELD = "stops"
STOP_FIELDS = ("step", "round", "by", "at", "why", "open", "went")
STOP_TEXT_MAX = 200
STOPS_KEEP = 40
STOP_ROUND = re.compile(r"[0-9]{1,3}[a-z]?")
STOP_STEP = re.compile(r"[0-9A-Za-z](?:[0-9A-Za-z.\-]*[0-9A-Za-z])?")
# The order of an agent's fields is also the order on its card. The validator does not
# enforce the order in the file (JSON objects have none); the board sets it.
AGENT_FIELDS = ("name", "role", "model", "purpose", "why", "phase", "reports_to", "reviews",
                "hands_off_to", "output")
# M7 Step 9c (C): an agent may say what kind of box it is; the one kind today is an outside helper
# ("kind": "helper"), drawn in the Helpers lane, never counted off plan. A file without it loads as before.
KIND_FIELD = "kind"
HELPER = "helper"
AGENT_KINDS = (HELPER,)
MILESTONE_FIELDS = ("title", "done", "due")
OUTPUT_KINDS = ("commit", "file", "test")
PROGRESS_TAGS = ("estimate", "done")
TOP = "owner"                 # reports_to value of the agents at the top (one or more)
STATUS_MAX = 200                # characters in status_line
LINE_TEXT_MAX = 200             # characters of a line shown in an error
HASH = re.compile(r"[0-9a-fA-F]{4,64}")
# An agent name is a slug: lowercase a to z, 0 to 9 and single hyphens, starting with a
# letter, 2 to 60 characters, like critic-biome2-visuals. Step 4 matches names through
# subagent descriptions, so "Critic", "the critic" and "critic " must not pass as names.
# HASH, NAME and DATE are always used with fullmatch: "$" also matches before a final line
# break, so "critic" plus a line break would pass.
NAME = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
NAME_MIN, NAME_MAX = 2, 60
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")   # fullmatch; [0-9], since \d takes other digits
GIT_TIMEOUT_S = 10


def name_rule():
    """The name rule in English, for tools/starter.py (the team checks below say it in the board's language).
    Said when the refusal is built, never kept from import (round 6b, N4), so a word list that was half
    written at import time cannot leave a key in the starter's refusal."""
    return words.w("tck.name.rule", "en", min=NAME_MIN, max=NAME_MAX)


def _t(key, /, **gaps):
    """A check message (Step 13 round 6): the word list's sentence in the language this thread speaks
    (English outside words.speaking), kept with its key and gaps (words.Kept), so a part built from other
    parts is said in one language all through."""
    return words.Kept(key, **gaps)


# The JSON samples the check messages show, the same in every language (data, not words).
STOP_ITEM_LIKE = '{"step": "10", "round": "3", "by": "supervisor", "at": "2026-11-25T21:40:00Z", "why": "...", "open": "...", "went": "..."}'
STOPS_LIKE = "[" + STOP_ITEM_LIKE + "]"
PAUSED_LIKE = '{"since": "2026-11-04T22:40:00Z", "reason": "for the night"}'
PAUSES_LIKE = "[" + '{"from": "2026-11-04T22:40:00Z", "to": "2026-11-05T08:10:00Z", "reason": "for the night"}' + "]"
PAUSE_ITEM_LIKE = '{"from": "...", "to": "...", "reason": "..."}'
ARCHIVED_ITEM_LIKE = '{"name": "researcher", "archived_on": "2026-11-04"}'
SET_ASIDE_ITEM_LIKE = '{"box": "writer", "kind": "nocheck"}'
GROUP_ITEM_LIKE = '{"supervisor": "supervisor-web", "title": "web shop"}'
MILESTONES_LIKE = '{"title", "done", "due"}'
MILESTONE_ITEM_LIKE = '{"title": "...", "done": null, "due": null}'
NAMES_LIKE = '["critic"]'
OUTPUT_LIKE = "[" + '{"file": "docs/NOTE.md"}' + "]"
EMPTY_LIST = "[]"


# ------------------------------------------------------------------ position parser

class Node:
    """One JSON value with the line it starts on. value is the plain Python value (as
    json.loads gives it). Objects also have fields: key -> (key line, Node), the last
    occurrence of each key, as json.loads keeps it, and dupes: [(key, key line)] for every
    earlier occurrence of a repeated key. Arrays also have items: [Node]."""

    __slots__ = ("value", "line", "fields", "dupes", "items")

    def __init__(self, value, line):
        self.value = value
        self.line = line
        self.fields = None
        self.dupes = None
        self.items = None


_WS = re.compile(r"[ \t\n\r]*")
_DECODER = json.JSONDecoder()


class _Parser:
    def __init__(self, text):
        self.s = text
        self.newlines = [m.start() for m in re.finditer("\n", text)]

    def line(self, i):
        """1-based line of character i: the newlines before it, plus one."""
        return bisect_left(self.newlines, i) + 1

    def ws(self, i):
        return _WS.match(self.s, i).end()

    def parse(self):
        node, end = self.value(0)
        if self.ws(end) != len(self.s):
            raise ValueError("extra text after the JSON value")
        return node

    def value(self, i):
        s = self.s
        i = self.ws(i)
        line = self.line(i)
        ch = s[i]
        if ch == "{":
            node = Node({}, line)
            node.fields, node.dupes = {}, []
            i = self.ws(i + 1)
            if s[i] == "}":
                return node, i + 1
            while True:
                i = self.ws(i)
                if s[i] != '"':
                    raise ValueError("a key must be a string")
                key_line = self.line(i)
                key, i = scanstring(s, i + 1)
                i = self.ws(i)
                if s[i] != ":":
                    raise ValueError("missing colon")
                child, i = self.value(i + 1)
                if key in node.fields:
                    old_line = node.fields[key][0]
                    node.dupes.append((key, old_line))
                node.fields[key] = (key_line, child)
                node.value[key] = child.value
                i = self.ws(i)
                if s[i] == ",":
                    i += 1
                    continue
                if s[i] == "}":
                    return node, i + 1
                raise ValueError("expected , or }")
        if ch == "[":
            node = Node([], line)
            node.items = []
            i = self.ws(i + 1)
            if s[i] == "]":
                return node, i + 1
            while True:
                child, i = self.value(i)
                node.items.append(child)
                node.value.append(child.value)
                i = self.ws(i)
                if s[i] == ",":
                    i += 1
                    continue
                if s[i] == "]":
                    return node, i + 1
                raise ValueError("expected , or ]")
        # A string, number, true, false or null: the json module's own scanner.
        val, end = _DECODER.raw_decode(s, i)
        return Node(val, line), end


def parse(text):
    """The Node tree of a JSON text. Raises json.JSONDecodeError (with .lineno) when the
    text is not valid JSON."""
    json.loads(text)                    # the syntax check, with the json module's line
    return _Parser(text).parse()


# The json module's messages, and the word list key that says each in plain words (Step 13 round 6).
_SYNTAX_WORDS = [
    ("Expecting ',' delimiter", "tck.json.comma"),
    ("Expecting ':' delimiter", "tck.json.colon"),
    ("Expecting property name enclosed in double quotes", "tck.json.keyQuotes"),
    ("Illegal trailing comma", "tck.json.trailing"),
    ("Expecting value", "tck.json.value"),
    ("Extra data", "tck.json.extra"),
    ("Unterminated string", "tck.json.unterminated"),
    ("Invalid control character", "tck.json.control"),
    ("Invalid \\escape", "tck.json.escape"),
    (None, "tck.json.uEscape"),         # None: the json module's message is this key's English word, as before
]


_STR = re.compile(r'"(?:[^"\\\n]|\\.)*"')
_LIT = re.compile(r"[-+.0-9A-Za-z]+")
MAX_DEPTH = 32                  # a team file needs 4 levels of [ and {


def _line_at(text, i):
    return text.count("\n", 0, i) + 1


def _tokens(text, stop):
    """The JSON tokens before position stop, as (kind, start, end), and the containers
    still open there, as (bracket, start). kind is one of { } [ ] : , str lit. Tolerant:
    it never raises, so it also works on broken text."""
    toks, stack = [], []
    i = 0
    while True:
        i = _WS.match(text, i).end()
        if i >= stop or i >= len(text):
            return toks, stack
        ch = text[i]
        if ch == '"':
            m = _STR.match(text, i)
            j = m.end() if m else (text.find("\n", i) if "\n" in text[i:] else len(text))
            toks.append(("str", i, j))
        elif ch in "{[":
            stack.append((ch, i))
            toks.append((ch, i, i + 1))
            j = i + 1
        elif ch in "}]":
            if stack:
                stack.pop()
            toks.append((ch, i, i + 1))
            j = i + 1
        elif ch in ":,":
            toks.append((ch, i, i + 1))
            j = i + 1
        else:
            m = _LIT.match(text, i)
            j = m.end() if m and m.end() > i else i + 1
            toks.append(("lit", i, j))
        i = max(j, i + 1)


def too_deep(text):
    """(line, reason) when [ and { nest deeper than MAX_DEPTH, else None. Checked before
    the json module runs, so a very deep file never ends in a Python recursion error."""
    depth = 0
    for kind, start, _ in _tokens(text, len(text))[0]:
        if kind in ("{", "["):
            depth += 1
            if depth > MAX_DEPTH:
                return _line_at(text, start), _t("tck.json.tooDeepAt", list="[", obj="{", max=MAX_DEPTH)
        elif kind in ("}", "]"):
            depth = max(0, depth - 1)
    return None


def _key_follows(text, pos):
    """True when a text value at pos is followed by a colon, so it is a key."""
    m = _STR.match(text, pos)
    return bool(m) and text[_WS.match(text, m.end()).end():][:1] == ":"


def _unclosed(text, toks, stack, msg, pos):
    """(line, reason) when the error at pos comes from a [ or { that was never closed or
    from a comma, else None. The line is the one that needs the edit, and the reason says
    the edit: adding the advice to that line makes this error go away."""
    if not toks or not stack:
        return None
    ahead = text[pos:pos + 1]
    kind, start, end = toks[-1]
    line = _line_at(text, start)
    opener, at = stack[-1]
    close = "]" if opener == "[" else "}"
    head = {"opener": opener, "line": _line_at(text, at)}
    same = "\n" not in text[end:pos]

    def add(token):
        if same:
            column = end - (text.rfind("\n", 0, end) + 1) + 1
            return line, _t("tck.json.addAfter", token=token, what=text[start:end][:40], col=column, **head)
        return line, _t("tck.json.addEnd", token=token, **head)

    def before_comma(where):
        return _line_at(text, where), _t("tck.json.addBeforeComma", token=close, **head)

    def replace_comma():
        return line, _t("tck.json.replaceComma", token=close, **head)

    if msg.startswith("Expecting ',' delimiter"):
        if opener == "[" and ahead == ":" and len(toks) >= 2:
            # The list took a key ("output") as one of its items: it was never closed.
            k2, s2, e2 = toks[-2]
            if k2 == ",":
                return before_comma(s2)
            if k2 == "[":
                line = _line_at(text, s2)
                return line, _t("tck.json.addEnd", token="],", **head)
            return None
        if opener == "[" and ahead == '"' and _key_follows(text, pos):
            return add("],")
        if ahead in ("}", "]") and ahead != close:
            return add(close)
        if ahead == "":
            return add(close)
        if opener == "{" and ahead == "{":
            return add("},")
        return None
    if kind in ("[", "{") and (msg.startswith("Expecting value") or
                               msg.startswith("Expecting property name")):
        # The last token is the opener itself: an empty [ or { left open, as in
        # "output": [ followed by }, or "reviews": [, followed by the next key.
        if ahead in ("}", "]", "") and ahead != close:
            return add(close)
        if ahead == ",":
            return before_comma(pos)
        return None
    if kind == "," and (msg.startswith("Expecting property name") or
                        msg.startswith("Illegal trailing comma") or
                        msg.startswith("Expecting value")):
        if ahead == close:
            return line, _t("tck.json.commaBeforeClose", close=ahead)
        if opener == "{" and ahead in ("{", "["):
            return before_comma(start)
        if ahead in ("}", "]", ""):
            return replace_comma()
    return None


def syntax_error(text, exc):
    """(line, reason) for a json.JSONDecodeError, in plain words. A missing comma, a
    comma before } or ], and a [ or { that is never closed are reported on the line that
    needs the edit (often the line before the place where the json module noticed it),
    with the edit to make."""
    msg = exc.msg
    key = next((k for start, k in _SYNTAX_WORDS if msg.startswith(start or words.w(k, "en"))), None)
    reason = _t(key) if key else msg            # a message the list does not know: the json module's own
    line = exc.lineno
    toks, stack = _tokens(text, exc.pos)
    found = _unclosed(text, toks, stack, msg, exc.pos)
    if found:
        line, reason = found
    elif msg.startswith("Expecting ',' delimiter") and toks:
        kind, start, end = toks[-1]
        line = _line_at(text, start)
        if "\n" in text[end:exc.pos]:
            reason = _t("tck.json.commaEnd")
        else:
            reason = _t("tck.json.commaAfter", what=text[start:end][:40])
    return line, _t("tck.json.notValid", reason=reason)


# ------------------------------------------------------------------ inputs

def display_path(path):
    """A path as errors show it: relative to the project folder when inside it, forward
    slashes either way."""
    p = Path(path)
    try:
        return p.resolve().relative_to(config.ROOT).as_posix()
    except (ValueError, OSError):
        return p.as_posix()


RUN_TESTS_CMD = "tests/run_tests.cmd"


def run_tests_cmd(root=None):
    """"tests/run_tests.cmd" when that file is in the project folder (root, config.ROOT when
    None), else None: a copy without the tests folder never names a file it does not have."""
    try:
        found = (Path(root or config.ROOT) / RUN_TESTS_CMD).is_file()
    except OSError:
        found = False
    return RUN_TESTS_CMD if found else None


def load_test_run(path=None, root=None):
    """(record, problem). record is the dict tests/run_unit.py wrote, or None with a
    plain-words problem. The problem names tests/run_tests.cmd only when the project folder
    (root, config.ROOT when None) has it."""
    path = Path(path or config.TEST_RUN_FILE)
    cmd = run_tests_cmd(root)
    try:
        with open(path, "r", encoding="utf-8") as f:
            rec = json.load(f)
    except FileNotFoundError:
        return None, _t("tck.run.noneRun", cmd=cmd) if cmd else _t("tck.run.none")
    except (OSError, ValueError):
        return None, _t("tck.run.unread", path=display_path(path))
    if not isinstance(rec, dict) or not isinstance(rec.get("tests"), dict):
        return None, _t("tck.run.noList", path=display_path(path))
    if "complete" not in rec:
        return None, _t("tck.run.olderAgain", cmd=cmd) if cmd else _t("tck.run.older")
    if rec.get("complete") is not True:
        # The runner marks the record incomplete before the tests start and complete at
        # the end, so a run stopped halfway never leaves an old "pass" behind.
        started = rec.get("started") or _t("tck.run.unknownTime")
        return None, (_t("tck.run.unfinishedAgain", started=started, cmd=cmd) if cmd
                      else _t("tck.run.unfinished", started=started))
    return rec, None


def _load_projects(projects_doc):
    """(list of project dicts, problem or None)."""
    if projects_doc is None:
        try:
            projects_doc = projects.load_projects(config.PROJECTS_FILE)
        except (OSError, yaml.YAMLError):
            return [], _t("tck.projectsUnread")
    raw = projects_doc.get("projects") if isinstance(projects_doc, dict) else None
    return [p for p in raw or [] if isinstance(p, dict)], None


# ------------------------------------------------------------------ the checker

def _q(v):
    """A value as a message shows it: "text" in double quotes, anything else as JSON. A
    character that cannot be seen (a zero-width space) is shown as \\u200b."""
    try:
        text = json.dumps(v, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(v)
    return "".join(c if c.isprintable() else "\\u%04x" % ord(c) for c in text)


def _kind(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return _t("tck.kind.bool")
    if isinstance(v, (int, float)):
        return _t("tck.kind.number")
    if isinstance(v, str):
        return _t("tck.kind.text")
    if isinstance(v, list):
        return _t("tck.kind.list")
    return _t("tck.kind.object")


def _did_you_mean(word, choices):
    hit = difflib.get_close_matches(str(word), list(choices), n=1, cutoff=0.6)
    return _t("tck.didYouMean", hit=hit[0]) if hit else ""


def _show_char(c):
    """One character as a message shows it: "_" when it can be seen, U+200B when not."""
    if c.isprintable() and not c.isspace() and ord(c) < 128:
        return '"%s"' % c
    return "U+%04X" % ord(c)


def name_problem(v):
    """What is wrong with an agent name, in plain words, or None when it is a valid slug."""
    if NAME_MIN <= len(v) <= NAME_MAX and NAME.fullmatch(v):
        return None
    if len(v) < NAME_MIN:
        return _t("tck.name.short", min=NAME_MIN)
    if len(v) > NAME_MAX:
        return _t("tck.name.long", count=len(v), max=NAME_MAX)
    if any(c.isspace() for c in v):
        return _t("tck.name.space")
    if any(c.isupper() for c in v):
        return _t("tck.name.capital")
    bad = next((c for c in v if c not in "abcdefghijklmnopqrstuvwxyz0123456789-"), None)
    if bad is not None:
        return _t("tck.name.char", char=_show_char(bad))
    if not v[0].isalpha():
        return _t("tck.name.letterFirst")
    if "--" in v:
        return _t("tck.name.twoHyphens")
    return _t("tck.name.endHyphen")


def slug(v):
    """The slug form of a name (a project's id from its name, the "for example" in an error), or
    None. Accents drop cleanly (projects.plain_slug, the one rule for ids from names and folder
    names): "Meia Xícara" gives "meia-xicara", "Smørrebrød" "smorrebrod"."""
    s = projects.plain_slug(v)
    if s and not s[0].isalpha():
        s = "agent-" + s
    s = s[:NAME_MAX].rstrip("-")
    return s if len(s) >= NAME_MIN and NAME.fullmatch(s) else None


def _name_advice(v):
    """'Use lowercase ..., for example "the-critic".'"""
    example = slug(v) or "critic-biome2-visuals"
    if example == TOP:
        example = "critic-biome2-visuals"
    return _t("tck.name.advice", min=NAME_MIN, max=NAME_MAX, example=example)


def md_path_ok(rel):
    """A plan_file or log_file value: a relative .md path with no "..", no drive and no
    empty part, so it can only name a file inside the project folder."""
    if not isinstance(rel, str) or not rel.strip():
        return False
    r = rel.strip().replace("\\", "/")
    parts = r.split("/")
    return (not r.startswith("/") and ":" not in r and ".." not in parts and all(parts)
            and r.lower().endswith(".md"))


def _real_time(v):
    """True for a real time written as YYYY-MM-DDTHH:MM:SSZ."""
    try:
        dt.datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ")
        return True
    except (TypeError, ValueError):
        return False


def _real_date(v):
    if not isinstance(v, str) or not DATE.fullmatch(v):
        return False
    try:
        dt.date.fromisoformat(v)
        return True
    except ValueError:
        return False


class _Check:
    def __init__(self, label, text, project_id, projects_list, projects_problem,
                 test_run_file, check_outputs):
        self.label = label
        self.lines = text.split("\n")
        self.project_id = project_id
        self.projects_list = projects_list
        self.projects_problem = projects_problem
        self.test_run_file = test_run_file
        self.check_outputs = check_outputs
        self.errors = []
        self.agent_names = {}
        self._run = None
        self._run_problem = None
        self._run_loaded = False

    def add(self, line, reason):
        line = max(1, min(int(line or 1), len(self.lines)))
        text = self.lines[line - 1].rstrip("\r")
        if len(text) > LINE_TEXT_MAX:
            text = text[:LINE_TEXT_MAX] + " ..."
        self.errors.append({"path": self.label, "line": line, "text": text, "reason": reason})

    # -- helpers --

    def dupes(self, node, where):
        for key, line in node.dupes or []:
            self.add(line, _t("tck.dupe", key=key, where=where))

    def unknown(self, node, known, what):
        for key, (line, _) in node.fields.items():
            if key not in known:
                self.add(line, _t("tck.notAField", key=key, what=what, hint=_did_you_mean(key, known)))

    def text_field(self, node, key, who, empty_reason=None):
        """The value of a required non-empty text field, or None (error already added). empty_reason: a
        function giving the message for an empty value (made only when it is empty)."""
        line, child = node.fields[key]
        if not isinstance(child.value, str):
            self.add(child.line, _t("tck.mustBeText", who=who, key=key, kind=_kind(child.value)))
            return None
        if not child.value.strip():
            self.add(child.line, empty_reason() if empty_reason else _t("tck.isEmpty", who=who, key=key))
            return None
        return child.value

    # -- the file --

    def run(self, root):
        if not isinstance(root.value, dict):
            self.add(root.line, _t("tck.notObject"))
            return
        self.dupes(root, _t("tck.where.top"))
        self.unknown(root, TOP_FIELDS + REPORT_FIELDS + (GROUPS_FIELD, STEP_FIELD, STEP_SINCE_FIELD,
                                                          ARCHIVED_FIELD, PAUSED_FIELD, PAUSES_FIELD,
                                                          SET_ASIDE_FIELD, STOPS_FIELD), _t("tck.of.teamFile"))
        for key in TOP_FIELDS:
            if key not in root.fields and key not in TOP_OPTIONAL:
                self.add(1, _t("tck.noField", key=key))
        f = root.fields
        project = self.check_project(f["project"]) if "project" in f else None
        if project is None:
            # Without the right project there is no repo or folder to look in: one error
            # (above) says so, and the outputs are not checked, instead of one error each.
            self.check_outputs = False
        phases = self.check_phases(f["phases"]) if "phases" in f else None
        if STEP_FIELD in f:
            self.check_current_step(f[STEP_FIELD], phases)
        if STEP_SINCE_FIELD in f:
            self.check_step_since(f[STEP_SINCE_FIELD], STEP_FIELD in f)
        if "status_line" in f:
            self.check_status(f["status_line"])
        progress = self.check_progress(f["progress"]) if "progress" in f else None
        if "progress_tag" in f:
            self.check_tag(f["progress_tag"], progress)
        if "updated" in f:
            _, n = f["updated"]
            if not _real_date(n.value):
                self.add(n.line, _t("tck.updatedDate", value=_q(n.value)))
        if "milestones" in f:
            self.check_milestones(f["milestones"])
        for key in REPORT_FIELDS:
            if key in f:
                self.check_md_path(key, f[key], project)
        boss = self.check_agents(f["agents"], phases, project) if "agents" in f else None
        if GROUPS_FIELD in f:
            self.check_groups(f[GROUPS_FIELD], boss)
        names = self.agent_names if "agents" in f else None
        if ARCHIVED_FIELD in f:
            self.check_archived(f[ARCHIVED_FIELD], names)
        if SET_ASIDE_FIELD in f:
            self.check_set_aside(f[SET_ASIDE_FIELD], names)
        if PAUSED_FIELD in f:
            self.check_paused(f[PAUSED_FIELD])
        if PAUSES_FIELD in f:
            self.check_pauses(f[PAUSES_FIELD])
        if STOPS_FIELD in f:
            self.check_stops(f[STOPS_FIELD])

    def check_stops(self, entry):
        """stops (M7 Step 10d): the review loops stopped on purpose, each {"step", "round", "by", "at", "why",
        "open", "went"}, written by tools/stophere.py."""
        _, n = entry
        if not isinstance(n.value, list):
            self.add(n.line, _t("tck.stops.list", like=STOPS_LIKE, kind=_kind(n.value)))
            return
        for i, item in enumerate(n.items, 1):
            what = _t("tck.what.stopsItem", i=i)
            if not isinstance(item.value, dict):
                self.add(item.line, _t("tck.stops.object", what=what))
                continue
            self.dupes(item, _t("tck.where.in", what=what))
            self.unknown(item, STOP_FIELDS, _t("tck.of.stop"))
            for key in STOP_FIELDS:
                if key not in item.fields:
                    self.add(item.line, _t("tck.stops.missing", what=what, key=key))
            if "at" in item.fields:
                self._pause_time(item, what, "at")
            for key, rx, like in (("step", STOP_STEP, '"10"'), ("round", STOP_ROUND, _t("tck.stops.roundLike"))):
                if key in item.fields:
                    child = item.fields[key][1]
                    if not isinstance(child.value, str) or not rx.fullmatch(child.value):
                        self.add(child.line, _t("tck.stops.like", what=what, key=key, like=like, value=_q(child.value)))
            for key in ("by", "why", "open", "went"):
                if key in item.fields:
                    child = item.fields[key][1]
                    v = child.value
                    if not isinstance(v, str) or not v.strip():
                        self.add(child.line, _t("tck.stops.words", what=what, key=key, kind=_kind(v)))
                    elif "\n" in v or "\r" in v or len(v) > STOP_TEXT_MAX:
                        self.add(child.line, _t("tck.stops.oneLine", what=what, key=key, max=STOP_TEXT_MAX))

    def _pause_time(self, node, what, key):
        """One UTC time field of a pause, like current_step_since; None (error added) when wrong."""
        line, child = node.fields[key]
        v = child.value
        if not isinstance(v, str) or not STEP_SINCE.fullmatch(v) or not _real_time(v):
            self.add(child.line, _t("tck.pause.time", what=what, key=key, value=_q(v)))
            return None
        return v

    def _pause_reason(self, node, what):
        if "reason" not in node.fields:
            return
        _, child = node.fields["reason"]
        v = child.value
        if not isinstance(v, str):
            self.add(child.line, _t("tck.pause.reasonWords", what=what, kind=_kind(v)))
        elif "\n" in v or "\r" in v or len(v) > PAUSE_REASON_MAX:
            self.add(child.line, _t("tck.pause.reasonLine", what=what, max=PAUSE_REASON_MAX))

    def check_paused(self, entry):
        """paused (M7 Step 4b.2.1): {"since": <UTC time>, "reason": <a few words>}, written by
        tools/pause.py on; gone when the work resumed."""
        _, n = entry
        if not isinstance(n.value, dict):
            self.add(n.line, _t("tck.paused.object", like=PAUSED_LIKE, kind=_kind(n.value)))
            return
        self.dupes(n, _t("tck.where.in", what=PAUSED_FIELD))
        self.unknown(n, PAUSE_FIELDS, PAUSED_FIELD)
        for key in PAUSE_FIELDS:
            if key not in n.fields:
                self.add(n.line, _t("tck.paused.missing", key=key))
        if "since" in n.fields:
            self._pause_time(n, "paused", "since")
        self._pause_reason(n, "paused")

    def check_pauses(self, entry):
        """pauses (M7 Step 4b.2.1): the past pauses, each {"from", "to", "reason"}, from before to."""
        _, n = entry
        if not isinstance(n.value, list):
            self.add(n.line, _t("tck.pauses.list", like=PAUSES_LIKE, kind=_kind(n.value)))
            return
        for i, item in enumerate(n.items, 1):
            what = _t("tck.what.pausesItem", i=i)
            if not isinstance(item.value, dict):
                self.add(item.line, _t("tck.objectLike", what=what, like=PAUSE_ITEM_LIKE))
                continue
            self.dupes(item, _t("tck.where.in", what=what))
            self.unknown(item, PAUSE_SPAN_FIELDS, _t("tck.of.pastPause"))
            for key in ("from", "to"):
                if key not in item.fields:
                    self.add(item.line, _t("tck.hasNo", what=what, key=key))
            a = self._pause_time(item, what, "from") if "from" in item.fields else None
            b = self._pause_time(item, what, "to") if "to" in item.fields else None
            if a and b and b < a:
                self.add(item.fields["to"][1].line, _t("tck.pauses.order", what=what, end=_q(b), start=_q(a)))
            self._pause_reason(item, what)

    def check_archived(self, entry, names):
        """archived (M7 Step 5b): roles taken off the map, kept and dated. Each item is an object
        with at least a valid "name" (not also an agent of this file) and "archived_on", a real
        date; the other keys are the agent fields it had, and "archived_after", the step."""
        _, n = entry
        if not isinstance(n.value, list):
            self.add(n.line, _t("tck.archived.list", like="[" + ARCHIVED_ITEM_LIKE + "]", kind=_kind(n.value)))
            return
        seen = {}
        for i, item in enumerate(n.items, 1):
            what = _t("tck.what.archivedRole", i=i)
            if not isinstance(item.value, dict):
                self.add(item.line, _t("tck.objectLike", what=what, like=ARCHIVED_ITEM_LIKE))
                continue
            self.dupes(item, _t("tck.where.in", what=what))
            self.unknown(item, AGENT_FIELDS + (KIND_FIELD,) + ARCHIVE_EXTRA, _t("tck.of.archivedRole"))
            anchor = item.fields["name"][0] if "name" in item.fields else item.line
            for key in ("name", "archived_on"):
                if key not in item.fields:
                    self.add(anchor, _t("tck.hasNo", what=what, key=key))
            if "name" in item.fields:
                _, nn = item.fields["name"]
                v = nn.value
                problem = name_problem(v) if isinstance(v, str) else _t("tck.archived.notText")
                if problem:
                    self.add(nn.line, _t("tck.archived.badName", what=what, value=_q(v), problem=problem))
                elif names is not None and v in names:
                    self.add(nn.line, _t("tck.archived.onMap", what=what, value=_q(v)))
                elif v in seen:
                    self.add(nn.line, _t("tck.archived.twice", what=what, value=_q(v), line=seen[v]))
                else:
                    seen[v] = nn.line
            if "archived_on" in item.fields:
                _, d = item.fields["archived_on"]
                if not _real_date(d.value):
                    self.add(d.line, _t("tck.archived.date", what=what, value=_q(d.value)))
            if "archived_after" in item.fields:
                _, a = item.fields["archived_after"]
                if not isinstance(a.value, str) or not a.value.strip():
                    self.add(a.line, _t("tck.archived.after", what=what))

    def check_set_aside(self, entry, names):
        """set_aside (M7 Step 8.3): the gap hints left aside in the design view. A list of objects, each
        with "box" (an agent on the map) and "kind" (one of SET_ASIDE_KINDS), each pair once."""
        _, n = entry
        if not isinstance(n.value, list):
            self.add(n.line, _t("tck.listLike", field=SET_ASIDE_FIELD, like="[" + SET_ASIDE_ITEM_LIKE + "]",
                                kind=_kind(n.value)))
            return
        seen = set()
        for i, item in enumerate(n.items, 1):
            what = _t("tck.what.setAsideItem", i=i)
            if not isinstance(item.value, dict):
                self.add(item.line, _t("tck.objectLike", what=what, like=SET_ASIDE_ITEM_LIKE))
                continue
            self.dupes(item, _t("tck.where.in", what=what))
            self.unknown(item, ("box", "kind"), _t("tck.of.setAsideItem"))
            box = item.value.get("box")
            kind = item.value.get("kind")
            if not isinstance(box, str) or (names is not None and box not in names):
                self.add(item.line, _t("tck.setAside.box", what=what, value=_q(box)))
            if not isinstance(kind, str) or kind not in SET_ASIDE_KINDS:
                self.add(item.line, _t("tck.setAside.kind", what=what, value=_q(kind), kinds=", ".join(SET_ASIDE_KINDS)))
            elif isinstance(box, str):
                if (box, kind) in seen:
                    self.add(item.line, _t("tck.setAside.twice", what=what, value=_q(box), kind=kind))
                seen.add((box, kind))

    def check_groups(self, entry, boss):
        """groups (M7 Step 3c): each item names a supervisor, an agent that reports to owner
        and has at least one agent under it, at most once, and a title of at most 40
        characters (may be empty). boss is {agent name: its reports_to}, or None when the
        agents could not be read (then the names are not checked)."""
        _, n = entry
        if not isinstance(n.value, list):
            self.add(n.line, _t("tck.listLike", field=GROUPS_FIELD, like="[" + GROUP_ITEM_LIKE + "]",
                                kind=_kind(n.value)))
            return
        under = set((boss or {}).values())
        seen = {}
        for i, item in enumerate(n.items, 1):
            what = _t("tck.what.group", i=i)
            if not isinstance(item.value, dict):
                self.add(item.line, _t("tck.objectLike", what=what, like=GROUP_ITEM_LIKE))
                continue
            self.dupes(item, _t("tck.where.in", what=what))
            self.unknown(item, GROUP_FIELDS, _t("tck.of.group"))
            # A missing key is reported on the supervisor line, the line that says which group
            # it is (the object's first line when there is no supervisor).
            anchor = item.fields["supervisor"][0] if "supervisor" in item.fields else item.line
            for key in GROUP_FIELDS:
                if key not in item.fields:
                    self.add(anchor, _t("tck.group.noTitle" if key == "title" else "tck.group.noSupervisor",
                                        what=what, key=key))
            if "supervisor" in item.fields:
                _, sv = item.fields["supervisor"]
                v = sv.value
                if not isinstance(v, str) or not v.strip():
                    self.add(sv.line, _t("tck.group.supText", what=what))
                elif v in seen:
                    self.add(sv.line, _t("tck.group.supTwice", what=what, value=_q(v), line=seen[v]))
                elif boss is not None and v not in boss:
                    self.add(sv.line, _t("tck.group.supUnknown", what=what, value=_q(v),
                                         hint=_did_you_mean(v, list(boss))))
                elif boss is not None and boss[v] != TOP:
                    self.add(sv.line, _t("tck.group.supNotTop", what=what, value=_q(v), boss=_q(boss[v]), top=TOP))
                elif boss is not None and v not in under:
                    self.add(sv.line, _t("tck.group.supAlone", what=what, value=_q(v)))
                if isinstance(v, str) and v.strip() and v not in seen:
                    seen[v] = sv.line
            if "title" in item.fields:
                _, tv = item.fields["title"]
                t = tv.value
                if not isinstance(t, str):
                    self.add(tv.line, _t("tck.group.titleText", what=what, kind=_kind(t)))
                elif "\n" in t or "\r" in t:
                    self.add(tv.line, _t("tck.group.titleLine", what=what))
                elif len(t) > GROUP_TITLE_MAX:
                    self.add(tv.line, _t("tck.group.titleLong", what=what, count=len(t), max=GROUP_TITLE_MAX))

    def check_project(self, entry):
        _, n = entry
        if not isinstance(n.value, str) or not n.value.strip():
            # field names and the example id are holes (Step 13 round 8c): code, never a word to say again
            self.add(n.line, _t("tck.project.text", field="project", example='"my-project"'))
            return None
        if self.project_id is not None and n.value != self.project_id:
            self.add(n.line, _t("tck.project.mismatch", field="project", value=_q(n.value), id=self.project_id))
            return None
        if self.projects_problem:
            self.add(n.line, _t("tck.project.problem", problem=self.projects_problem))
            return None
        hit = next((p for p in self.projects_list if p.get("id") == n.value), None)
        if hit is None:
            self.add(n.line, _t("tck.project.unknown", field="project", value=_q(n.value)))
        return hit

    def check_phases(self, entry):
        _, n = entry
        if not isinstance(n.value, list):
            # the two example names are kept holes (N1, round 6b): said again in another language, all one language
            self.add(n.line, _t("tck.phases.list", open="[", a=_t("tck.phases.example", i=1),
                                b=_t("tck.phases.example", i=2), close="]", kind=_kind(n.value)))
            return None
        if not n.items:
            self.add(n.line, _t("tck.phases.empty"))
            return None
        seen, good = {}, []
        for item in n.items:
            if not isinstance(item.value, str) or not item.value.strip():
                self.add(item.line, _t("tck.phases.item"))
                continue
            if item.value in seen:
                self.add(item.line, _t("tck.phases.twice", value=_q(item.value), line=seen[item.value]))
                continue
            seen[item.value] = item.line
            good.append(item.value)
        return good

    def check_current_step(self, entry, phases):
        """current_step (M7 Step 4a): one of the phases, written as the whole phase name."""
        _, n = entry
        v = n.value
        if not isinstance(v, str) or not v.strip():
            self.add(n.line, _t("tck.step.text", field="current_step", value=_q(v)))
            return
        if phases is not None and v not in phases:
            shown = ", ".join(_q(p) for p in phases[:8]) + (", ..." if len(phases) > 8 else "")
            self.add(n.line, _t("tck.step.notIn", field="current_step", phases="phases", value=_q(v), shown=shown,
                                hint=_did_you_mean(v, phases)))

    def check_step_since(self, entry, has_step):
        """current_step_since (M7 Step 4b): a real UTC time like "2026-10-29T23:41:07Z", and only
        beside a current_step."""
        _, n = entry
        v = n.value
        if not isinstance(v, str) or not STEP_SINCE.fullmatch(v) or not _real_time(v):
            self.add(n.line, _t("tck.since.time", field="current_step_since", value=_q(v)))
            return
        if not has_step:
            self.add(n.line, _t("tck.since.noStep", field="current_step_since", step="current_step",
                                tool="tools/plan_step.py"))

    def check_status(self, entry):
        _, n = entry
        v = n.value
        if not isinstance(v, str):
            self.add(n.line, _t("tck.status.text", kind=_kind(v)))
        elif not v.strip():
            self.add(n.line, _t("tck.status.empty"))
        elif "\n" in v or "\r" in v:
            self.add(n.line, _t("tck.status.line"))
        elif len(v) > STATUS_MAX:
            self.add(n.line, _t("tck.status.long", count=len(v), max=STATUS_MAX))

    def check_progress(self, entry):
        _, n = entry
        v = n.value
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100:
            self.add(n.line, _t("tck.progress", value=_q(v)))
            return None
        return v

    def check_tag(self, entry, progress):
        _, n = entry
        v = n.value
        if v not in PROGRESS_TAGS:
            self.add(n.line, _t("tck.tag.bad", field="progress_tag", estimate='"estimate"', done='"done"', value=_q(v),
                                hint=_did_you_mean(v, PROGRESS_TAGS) if isinstance(v, str) else ""))
        elif v == "done" and progress is not None and progress != 100:
            self.add(n.line, _t("tck.tag.done", field="progress_tag", progress="progress", done='"done"',
                                estimate='"estimate"', value="%d" % progress))

    def check_md_path(self, key, entry, project):
        """plan_file or log_file: a .md file inside the project folder, written relative to
        it. It must exist, when the project is known (read only, like the output checks)."""
        _, n = entry
        v = n.value
        if not isinstance(v, str) or not v.strip():
            self.add(n.line, _t("tck.md.text", key=key, value=_q(v)))
            return
        if not md_path_ok(v):
            self.add(n.line, _t("tck.md.inside", key=key, value=_q(v)))
            return
        if project is None or not self.check_outputs:
            return
        folders = [f for f in project.get("folders") or [] if isinstance(f, str) and f.strip()]
        if not folders:
            self.add(n.line, _t("tck.md.noFolder", key=key, value=_q(v)))
            return
        p = Path(folders[0]) / v.strip()
        try:
            found = p.is_file()
        except OSError:
            found = False
        if not found:
            self.add(n.line, _t("tck.md.missing", key=key, value=_q(v), path=p.as_posix()))

    def check_milestones(self, entry):
        _, n = entry
        if not isinstance(n.value, list):
            self.add(n.line, _t("tck.milestones.list", like=MILESTONES_LIKE, kind=_kind(n.value)))
            return
        for i, item in enumerate(n.items, 1):
            what = _t("tck.what.milestone", i=i)
            if not isinstance(item.value, dict):
                self.add(item.line, _t("tck.objectLike", what=what, like=MILESTONE_ITEM_LIKE))
                continue
            self.dupes(item, _t("tck.where.in", what=what))
            self.unknown(item, MILESTONE_FIELDS, _t("tck.of.milestone"))
            if "title" not in item.fields:
                self.add(item.line, _t("tck.hasNo", what=what, key="title"))
            else:
                self.text_field(item, "title", _t("tck.who.space", what=what))
            for key in ("done", "due"):
                if key in item.fields:
                    _, d = item.fields[key]
                    if d.value is not None and not _real_date(d.value):
                        self.add(d.line, _t("tck.milestone.date", what=what, key=key, value=_q(d.value)))

    # -- agents --

    def check_agents(self, entry, phases, project):
        key_line, n = entry
        if not isinstance(n.value, list):
            self.add(n.line, _t("tck.agents.list", kind=_kind(n.value)))
            return None
        agents = []                     # (node, name or None, label, anchor line)
        for i, item in enumerate(n.items, 1):
            if not isinstance(item.value, dict):
                self.add(item.line, _t("tck.agent.object", what=_t("tck.what.agentNumber", i=i)))
                continue
            name_entry = item.fields.get("name")
            name = name_entry[1].value if name_entry else None
            name = name if isinstance(name, str) and name.strip() else None
            label = _t("tck.what.agentNamed", name=_q(name)) if name else _t("tck.what.agentNumber", i=i)
            # A missing field has no line of its own: point at the agent's name, the line
            # that says which agent it is (the object's first line only when there is no name).
            anchor = name_entry[0] if name_entry else item.line
            agents.append((item, name, label, anchor))
        names = {}
        for item, name, label, anchor in agents:
            self.dupes(item, _t("tck.where.in", what=label))
            self.unknown(item, AGENT_FIELDS + (KIND_FIELD,), _t("tck.of.agent"))
            for key in AGENT_FIELDS:
                if key not in item.fields:
                    self.add(anchor, _t("tck.agent.noField", what=label, key=key))
            if "name" in item.fields:
                _, nn = item.fields["name"]
                if self.text_field(item, "name", "") is not None:
                    problem = name_problem(nn.value)
                    if nn.value.strip().lower() == TOP:
                        # Step 13e: no owner name in code; the name is the file's own value
                        self.add(nn.line, _t("tck.topName", name=_q(nn.value)))
                    elif problem:
                        self.add(nn.line, _t("tck.name.invalid", value=_q(nn.value), problem=problem,
                                             advice=_name_advice(nn.value)))
                        names.setdefault(nn.value, nn.line)
                    elif nn.value in names:
                        self.add(nn.line, _t("tck.name.used", value=_q(nn.value), line=names[nn.value]))
                    else:
                        names[nn.value] = nn.line
        self.agent_names = names
        for item, name, label, anchor in agents:
            self.check_agent(item, name, label, names, phases, project)
        self.check_helpers(key_line, agents)
        self.check_top(key_line, agents)
        boss = {}
        for item, name, label, anchor in agents:
            entry = item.fields.get("reports_to")
            if name and entry and isinstance(entry[1].value, str):
                boss[name] = entry[1].value
        return boss

    def check_agent(self, item, name, label, names, phases, project):
        f = item.fields
        who = _t("tck.who.colon", what=label)
        if "role" in f:
            self.text_field(item, "role", who, lambda: _t("tck.role.empty", what=label))
        if "model" in f:
            model = self.text_field(item, "model", who, lambda: _t("tck.model.empty", what=label,
                                                                   example=model_names.FULL_EXAMPLE))
            problem = model_names.team_file_problem(model) if model is not None else None
            if problem:
                self.add(f["model"][1].line, _t("tck.model.problem", who=who, value=_q(model), problem=problem))
        if "purpose" in f:
            self.text_field(item, "purpose", who, lambda: _t("tck.purpose.empty", what=label))
        if "why" in f:
            self.text_field(item, "why", who, lambda: _t("tck.why.empty", what=label))
        if "phase" in f:
            phase = self.text_field(item, "phase", who)
            if phase is not None and phases is not None and phase not in phases:
                shown = ", ".join(_q(p) for p in phases[:8]) + (", ..." if len(phases) > 8 else "")
                self.add(f["phase"][1].line, _t("tck.phase.notIn", value=_q(phase), shown=shown,
                                                hint=_did_you_mean(phase, phases)))
        if "reports_to" in f:
            _, n = f["reports_to"]
            if not isinstance(n.value, str) or not n.value.strip():
                self.add(n.line, _t("tck.reportsTo.text", who=who, top=TOP))
            else:
                self.check_name(n, "reports_to", name, names, allow_top=True)
        for key in ("reviews", "hands_off_to"):
            if key not in f:
                continue
            _, n = f[key]
            if not isinstance(n.value, list):
                self.add(n.line, _t("tck.links.list", who=who, key=key, like=NAMES_LIKE, empty=EMPTY_LIST))
                continue
            seen = {}
            for el in n.items:
                if not isinstance(el.value, str) or not el.value.strip():
                    self.add(el.line, _t("tck.links.text", who=who, key=key))
                    continue
                if el.value in seen:
                    self.add(el.line, _t("tck.links.twice", who=who, key=key, value=_q(el.value), line=seen[el.value]))
                    continue
                seen[el.value] = el.line
                self.check_name(el, key, name, names, allow_top=False)
        if "output" in f:
            self.check_output(f["output"][1], who, project)
        if KIND_FIELD in f:
            _, n = f[KIND_FIELD]
            if n.value not in AGENT_KINDS:
                self.add(n.line, _t("tck.kind.bad", who=who, helper=HELPER))

    def check_helpers(self, key_line, agents):
        """M7 Step 9c round 5 (B1, S4): an outside helper sits under a head of the team, nothing sits under it,
        and its only line is the dotted line from its head: it hands to nobody, reviews nobody, and nobody
        hands to it or reviews it. A team of helpers only has no head for them."""
        def is_kind(item):
            entry = item.fields.get(KIND_FIELD)
            return bool(entry) and entry[1].value == HELPER
        helpers = {name for item, name, label, anchor in agents if name and is_kind(item)}
        if not helpers:
            return
        if all(is_kind(item) for item, name, label, anchor in agents):
            self.add(key_line, _t("tck.helper.all"))
        for item, name, label, anchor in agents:
            f = item.fields
            up = f.get("reports_to")
            if is_kind(item):
                if up and up[1].value == TOP:
                    self.add(f[KIND_FIELD][1].line, _t("tck.helper.top", what=label, top=TOP))
                for key in ("hands_off_to", "reviews"):
                    entry = f.get(key)
                    if entry and isinstance(entry[1].value, list) and entry[1].value:
                        self.add(entry[1].line, _t("tck.helper.lines", what=label, key=key))
            if up and isinstance(up[1].value, str) and up[1].value in helpers and up[1].value != name:
                self.add(up[1].line, _t("tck.helper.under", what=label, value=_q(up[1].value)))
            if is_kind(item):
                continue
            for key in ("hands_off_to", "reviews"):
                entry = f.get(key)
                if not entry or not isinstance(entry[1].value, list):
                    continue
                for el in entry[1].items:
                    if isinstance(el.value, str) and el.value in helpers:
                        self.add(el.line, _t("tck.helper.linked", what=label, key=key, value=_q(el.value)))

    def check_name(self, n, key, own, names, allow_top):
        v = n.value
        # The top of the map is the file's own id (TOP), a value in these sentences, never a word of them
        def top_hint():
            return _t("tck.link.lowerCase", top=TOP) if allow_top else _t("tck.link.onlyReportsTo", top=TOP)
        if own is not None and v == own:
            self.add(n.line, _t("tck.link.self", key=key, value=_q(v)))
        elif allow_top and v == TOP:
            return
        elif v.strip().lower() == TOP and name_problem(v):
            self.add(n.line, _t("tck.link.invalidTop", key=key, value=_q(v), problem=name_problem(v), hint=top_hint()))
        elif name_problem(v) and v not in names:
            self.add(n.line, _t("tck.link.invalid", key=key, value=_q(v), problem=name_problem(v),
                                advice=_name_advice(v)))
        elif v not in names:
            hint = _did_you_mean(v, list(names) + ([TOP] if allow_top else []))
            if v.strip().lower() == TOP:
                hint = top_hint()
            self.add(n.line, _t("tck.link.unknown", key=key, value=_q(v), hint=hint))

    def check_top(self, key_line, agents):
        tops = []
        chain = {}
        for item, name, label, anchor in agents:
            entry = item.fields.get("reports_to")
            if not entry or not isinstance(entry[1].value, str):
                continue
            if entry[1].value == TOP:
                tops.append((label, entry[1].line))
            if name:
                chain[name] = (entry[1].value, entry[1].line)
        # M7 Step 3c (2026-10-28): several agents may sit directly under owner;
        # at least one must. M7 Step 5b (2026-11-04, the board is never premade): a team
        # file with no agent at all is the owner alone, a project that starts empty; it passes.
        if not tops and agents:
            self.add(key_line, _t("tck.top.none", top=TOP))
        # A circle of reports_to (a reports to b, b reports to a) never reaches the top.
        reported = set()
        for start in chain:
            path, cur = [], start
            while cur in chain and cur not in path:
                path.append(cur)
                cur = chain[cur][0]
            if cur in path:
                loop = path[path.index(cur):]
                if not reported & set(loop):
                    reported |= set(loop)
                    first = loop[0]
                    self.add(chain[first][1], _t("tck.top.circle", loop=", ".join(loop + [first]), top=TOP))

    # -- output --

    def check_output(self, n, who, project):
        if not isinstance(n.value, list):
            self.add(n.line, _t("tck.output.list", who=who, like=OUTPUT_LIKE, empty=EMPTY_LIST))
            return
        for el in n.items:
            if not isinstance(el.value, dict):
                self.add(el.line, _t("tck.output.object", who=who))
                continue
            self.dupes(el, _t("tck.where.outputItem"))
            bad = [k for k in el.fields if k not in OUTPUT_KINDS]
            for k in bad:
                self.add(el.fields[k][0], _t("tck.output.kind", who=who, key=k, hint=_did_you_mean(k, OUTPUT_KINDS)))
            kinds = [k for k in el.fields if k in OUTPUT_KINDS]
            if bad:
                continue
            if len(kinds) != 1:
                # On the second key when there are two or more, else on the item itself.
                line = el.fields[kinds[1]][0] if len(kinds) > 1 else el.line
                self.add(line, _t("tck.output.one", who=who,
                                  has=_t("tck.output.none") if not kinds else ", ".join(kinds)))
                continue
            kind = kinds[0]
            v = el.fields[kind][1]
            if not isinstance(v.value, str) or not v.value.strip():
                self.add(v.line, _t("tck.output.text", who=who, key=kind))
                continue
            if self.check_outputs:
                reason = getattr(self, "out_" + kind)(v.value, project)
                if reason:
                    self.add(v.line, _t("tck.said", who=who, reason=reason))

    def out_commit(self, value, project):
        if not HASH.fullmatch(value):
            return _t("tck.commit.hash", value=_q(value))
        if project is None:
            return _t("tck.commit.noProject", value=_q(value))
        repo = project.get("repo")
        if not repo:
            return _t("tck.commit.noRepo", value=_q(value), project=_q(project.get("id")))
        repo = Path(str(repo))
        if not (repo / ".git").exists():
            return _t("tck.commit.notGit", value=_q(value), path=repo.as_posix())
        try:
            proc = subprocess.run(["git", "-C", str(repo), "cat-file", "-e", value + "^{commit}"],
                                  capture_output=True, timeout=GIT_TIMEOUT_S,
                                  creationflags=proctools.NO_WINDOW)
        except FileNotFoundError:
            return _t("tck.commit.noGit", value=_q(value))
        except (OSError, subprocess.TimeoutExpired):
            return _t("tck.commit.noAnswer", value=_q(value))
        if proc.returncode != 0:
            return _t("tck.commit.notIn", value=_q(value), path=repo.as_posix())
        return None

    def out_file(self, value, project):
        p = Path(value)
        if not p.is_absolute():
            base = None
            if project is not None:
                folders = project.get("folders") or []
                base = project.get("repo") or (folders[0] if folders else None)
            if not base:
                return _t("tck.file.relative", value=_q(value))
            p = Path(str(base)) / p
        try:
            found = p.exists()
        except OSError:
            found = False
        if not found:
            return _t("tck.file.missing", value=_q(value), path=p.as_posix())
        return None

    def out_test(self, value, project):
        if not self._run_loaded:
            self._run, self._run_problem = load_test_run(self.test_run_file)
            self._run_loaded = True
        if self._run is None:
            return _t("tck.test.unchecked", value=_q(value), problem=self._run_problem)
        outcome = self._run["tests"].get(value)
        if outcome is None:
            return _t("tck.test.notIn", value=_q(value), finished=self._run.get("finished") or _t("tck.test.dateUnknown"),
                      count="%d" % len(self._run["tests"]))
        if outcome != "pass":
            return _t("tck.test.failed", value=_q(value), outcome=outcome)
        return None


# ------------------------------------------------------------------ entry points

def line_exempt(agent):
    """M7 Step 9c (A): may this agent's box have no line? The top roles may (the owner's line reaches them).
    This is the one place for that exemption: 9c section C adds helpers here (their dotted line to the
    supervisor is drawn by the map, never a hand-off)."""
    return agent.get("reports_to") == TOP or is_helper(agent)


def is_helper(agent):
    """M7 Step 9c (C): is this agent an outside helper ("kind": "helper")?"""
    return isinstance(agent, dict) and agent.get(KIND_FIELD) == HELPER


def no_line_agents(agents):
    """M7 Step 9c (A): the names of the agents with no line in or out: no hands_off_to, no reviews,
    named in nobody's hands_off_to or reviews, and not under a worker (round 2, S5: the map draws a
    launch line from a worker to each box under it), the line_exempt ones left out, in file order."""
    agents = [a for a in agents if isinstance(a, dict)] if isinstance(agents, list) else []
    named = set()
    for a in agents:
        for key in ("hands_off_to", "reviews"):
            v = a.get(key)
            if isinstance(v, list):
                named.update(x for x in v if isinstance(x, str))
    names = {a.get("name") for a in agents if isinstance(a.get("name"), str)}
    tops = {a.get("name") for a in agents if line_exempt(a)}
    out = []
    for a in agents:
        n = a.get("name")
        if not isinstance(n, str) or not n.strip() or line_exempt(a) or n in named:
            continue
        if a.get("hands_off_to") or a.get("reviews"):
            continue
        up = a.get("reports_to")
        if up in names and up not in tops and up != n:
            continue                                   # under a worker: its launch line is drawn
        out.append(n)
    return out


def no_line_reason(name, head):
    """The no-line problem in words: the agent and the head whose hands_off_to it should join (round 2,
    N5: the head by its name, never "the" in front)."""
    if isinstance(head, str) and head.strip() and head != TOP:
        return _t("tck.noLine.head", name=_q(name), head=head)
    return _t("tck.noLine.itsHead", name=_q(name))


def validate_text(text, label, project_id=None, projects_doc=None, test_run_file=None,
                  check_outputs=True, need_lines=False):
    """Errors for the team file text. label is the path shown in errors; project_id is the
    id the file name gives (None skips that match). projects_doc is projects.yaml as a dict
    (None reads config.PROJECTS_FILE); test_run_file is the run record (None means
    config.TEST_RUN_FILE). check_outputs=False skips the commit, file and test lookups.
    need_lines=True (M7 Step 9c: tools/validate_team.py and the starter's write) also refuses a box
    with no line (no_line_errors); the board draws such a map and shows the problem as a warning."""
    if text.startswith("\ufeff"):
        text = text[1:]
    chk = _Check(label, text, None, [], None, None, False)
    deep = too_deep(text)
    if deep:
        chk.add(*deep)
        return chk.errors
    try:
        root = parse(text)
    except json.JSONDecodeError as exc:
        chk.add(*syntax_error(text, exc))
        return chk.errors
    except RecursionError:
        chk.add(1, _t("tck.json.tooDeep", list="[", obj="{"))
        return chk.errors
    except (ValueError, IndexError):
        chk.add(1, _t("tck.json.unread"))
        return chk.errors
    plist, problem = _load_projects(projects_doc)
    chk = _Check(label, text, project_id, plist, problem, test_run_file, check_outputs)
    chk.run(root)
    if need_lines:
        chk.errors.extend(no_line_errors(text, chk))
    chk.errors.sort(key=lambda e: e["line"])
    return chk.errors


def no_line_errors(text, chk):
    """M7 Step 9c (A): one error per box with no line, on its name's line (chk: the _Check that read the
    file, for its agent_names and its line texts). Nothing when the agents list cannot be read."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    agents = data.get("agents") if isinstance(data, dict) else None
    if not isinstance(agents, list):
        return []
    heads = {a.get("name"): a.get("reports_to") for a in agents if isinstance(a, dict)}
    mine = _Check(chk.label, text, None, [], None, None, False)
    mine.agent_names = chk.agent_names
    for n in no_line_agents(agents):
        mine.add(chk.agent_names.get(n, 1), no_line_reason(n, heads.get(n)))
    return mine.errors


def validate_file(path, projects_doc=None, test_run_file=None, check_outputs=True, need_lines=False):
    """Errors for one team file on disk. The project id is the file name without .json.
    The name is the one on disk (Windows ignores case, so MY-PROJECT.JSON opens
    my-project.json; errors and the id use my-project)."""
    path = Path(path)
    try:
        path = path.resolve()
    except OSError:
        pass
    label = display_path(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return [{"path": label, "line": 1, "text": "",
                 "reason": _t("tck.file.unopened", error=exc.strerror)}]
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [{"path": label, "line": 1, "text": "",
                 "reason": _t("tck.file.notUtf8")}]
    return validate_text(text, label, path.stem, projects_doc, test_run_file, check_outputs, need_lines)


def board_view(path, projects_doc=None, test_run_file=None):
    """What the board shows for one team file (M7 Step 3b): the team when the file is sound,
    else its errors, never both. Sound: {"file", "ok": True, "phases", "status_line",
    "progress", "progress_tag", "updated", "milestones", "agents"}, each agent with the
    AGENT_FIELDS in card order. Not sound: {"file", "ok": False, "errors": [...]}, each
    error as validate_file returns it (path, line, text, reason)."""
    path = Path(path)
    errors = validate_file(path, projects_doc=projects_doc, test_run_file=test_run_file)
    try:
        label = display_path(path.resolve())
    except OSError:
        label = display_path(path)
    if errors:
        return {"file": label, "ok": False, "errors": errors}
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
        agents = [{k: a.get(k) for k in AGENT_FIELDS} for a in data["agents"]]
        # M7 Step 9c (C): an outside helper says so; every other agent stays as it was
        for a, src in zip(agents, data["agents"]):
            if is_helper(src):
                a[KIND_FIELD] = HELPER
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        # Saved again between the check and this read: the next update checks it again.
        return {"file": label, "ok": False, "errors": [{
            "path": label, "line": 1, "text": "",
            "reason": _t("tck.file.changed")}]}
    out = {"file": label, "ok": True}
    for k in TOP_FIELDS + REPORT_FIELDS:
        if k not in ("project", "agents"):
            out[k] = data.get(k)
    # The planned model as the screen names it (M7 Step 3c): the id part of the team file's
    # model, and its one-form name. Round 2: "model" carries the bare id too; the file's full
    # form ("<id> (<name>)") stays in the team file only, never in what the page gets.
    for a in agents:
        pid = model_names.plan_id(a.get("model"))
        a["model"] = pid
        a["plan_model"] = pid
        a["plan_model_name"] = model_names.screen_name(pid)
        a["plan_model_kind"] = model_names.screen_kind(pid)
    out["agents"] = agents
    out[GROUPS_FIELD] = data.get(GROUPS_FIELD) or []
    # M7 Step 9c (A): a box with no line is refused by the checker, but a file saved before 9c keeps its
    # map: the board draws it and shows each such box as a warning ({"name", "reason"})
    heads = {a.get("name"): a.get("reports_to") for a in agents}
    out["no_line"] = [{"name": n, "reason": no_line_reason(n, heads.get(n))} for n in no_line_agents(agents)]
    # M7 Step 8.3: the gap hints left aside in the design view, for the design view only
    out[SET_ASIDE_FIELD] = data.get(SET_ASIDE_FIELD) or []
    # M7 Step 4a: the plan's current step, its id ("4a"), and the roles it does not use (their
    # phase is another one), which the map greys out in place.
    cur = data.get(STEP_FIELD) or None
    out[STEP_FIELD] = cur
    out["current_step_id"] = teamlive.step_id(cur) if cur else None
    # 9c (C): an outside helper is never "not used in this step": it watches whatever step runs
    out["unused"] = [a["name"] for a in agents if cur and a.get("phase") != cur and not is_helper(a)]
    # M7 Step 4b: when step setup set it (None when the file does not say).
    since = data.get(STEP_SINCE_FIELD)
    out[STEP_SINCE_FIELD] = since if cur and isinstance(since, str) and STEP_SINCE.fullmatch(since) else None
    # M7 Step 4b.2.1 (PAUSED): the pause going now (None when the work is not paused) and the past
    # pauses, as the file holds them (the validator passed them, so each time is sound)
    p = data.get(PAUSED_FIELD)
    out[PAUSED_FIELD] = {"since": p.get("since"), "reason": p.get("reason") or ""} if isinstance(p, dict) and p.get("since") else None
    out[PAUSES_FIELD] = [{"from": x.get("from"), "to": x.get("to"), "reason": x.get("reason") or ""}
                         for x in (data.get(PAUSES_FIELD) or []) if isinstance(x, dict) and x.get("from") and x.get("to")]
    # M7 Step 10d: the review loops stopped on purpose (tools/stophere.py), as the file holds them
    out[STOPS_FIELD] = [{k: x.get(k) for k in STOP_FIELDS} for x in (data.get(STOPS_FIELD) or [])
                        if isinstance(x, dict) and x.get("step") and x.get("round")]
    # M7 Step 12 part D: each phase's step id, in the plan's order (None for a phase with no id), so the List's step
    # picker matches a step to its runs the way the server does (teamlive.step_id); and the roles a step change took
    # off the map (the "archived" list the validator passed), read only, with the engine as the screen names it.
    # They never come back to the map from here: bringing one back stays a chat action.
    out["phase_ids"] = [teamlive.step_id(ph) for ph in (out.get("phases") or [])]
    out[ARCHIVED_FIELD] = [archived_row(x) for x in (data.get(ARCHIVED_FIELD) or []) if isinstance(x, dict) and x.get("name")]
    return out


def archived_row(item):
    """M7 Step 12 part D: one archived role as the board shows it: {"name", "role", "model" (the plan id),
    "model_name", "model_kind", "archived_on", "archived_after"}; nothing else of the role leaves the file."""
    pid = model_names.plan_id(item.get("model"))
    return {"name": item.get("name"), "role": item.get("role") or "", "model": pid,
            "model_name": model_names.screen_name(pid), "model_kind": model_names.screen_kind(pid),
            "archived_on": item.get("archived_on") or None, "archived_after": item.get("archived_after") or None}


def team_files(folder=None):
    """Every *.json in data/teams, sorted. [] when the folder does not exist."""
    folder = Path(folder or config.TEAMS_DIR)
    try:
        return sorted(p for p in folder.glob("*.json") if p.is_file())
    except OSError:
        return []


def format_error(e):
    """The two printed lines: path:line: text, then the reason."""
    return "%s:%d: %s\n  %s" % (e["path"], e["line"], e["text"], e["reason"])
