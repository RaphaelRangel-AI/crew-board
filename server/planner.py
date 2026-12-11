"""Planner: Haiku turns FACTS into a few short plain sentences for today, tomorrow
and this week.

Facts only:
- Haiku's input is facts only, built by facts_for() from an explicit allowlist:
  projects.yaml fields (names, tags, phases, next steps, deadlines, milestones, progress),
  and per project the counts, labels and up to 5 file names from the facts log. No agent
  descriptions, no session titles, never transcript text.
- Every sentence that comes back is scrubbed (scrub()): normalised, dashes and invisible
  characters removed, redact() applied, and the whole sentence is dropped when it still
  looks like it carries an address, link, host, phone number, account or credential.
- The result goes to data/planner.json. projects.yaml only changes on the user's own click
  on "Accept", and that value is scrubbed again on the way in.

The call: see default_command(). The Claude Code CLI is found with shutil.which("claude")
(so claude.cmd works on Windows); when it is missing the planner says so plainly. It runs with COS_SILENT=1 and
CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1. It starts in an empty folder in the Windows
temp folder (run_dir(), outside the project, holding no data), so no project CLAUDE.md is
found; the facts go in as the prompt and the plan is saved to data/planner.json. Tools,
MCP servers, setting sources, skills and hooks are all off.
The model is pinned once, in MODEL.

Active projects only: the planner plans the projects the board calls awake (not done, not
resting; see active_ids()). The facts and the prompt name those ids and ask for one entry
each. After parsing, entries for any other id are dropped, and any today, tomorrow or
briefing sentence that names a resting or done project is dropped (Scope). An active
project Haiku left out gets NO invented text: the board shows its own next_step instead.
The run has a hard time limit and the whole process tree is ended (proctools.run_bounded).

Pace (Step 8 part C; the hour from Step 8.4, 2026-11-18): the planner's day run comes at
the hour chosen in setup ("summary_hour" in data/local-settings.json, 06:00 by default,
config.summary_hour), or as soon as the board starts when that hour passed with the PC off or
asleep: due once after the latest chosen hour (config.slot_start), with at least one active
project. It also runs once after a step finishes (a project already seen has more milestones
done in projects.yaml and its team file than at the last check, finished_steps()), nothing
else: new chat activity alone never starts a run.
Each run still waits for 10 quiet minutes and never comes sooner than 10 minutes after the
last one; after a failure the wait doubles (10, 20, 40 minutes and so on, capped at 6 hours)
and the same run is tried again; at most 24 calls per local day. An answer with nothing
usable after the safety check counts as that run done, not as a failure. A run with no
active project calls no Haiku and is not the day's run: the day run waits for a project to
wake.

Held back per project (M7 Step 3e): each run also saves, per project it planned, a signature
of that project's facts (fact_signature). The board shows a project's planner text only while
the plan is from today, the last run had no error, and the signature still matches
(held_back); otherwise the page falls back to the facts.
"""

import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

from . import activity, config, proctools, words
# Step 13e: the status and the errors in the server's language; words kept in memory (Kept) carry their
# key and are said again in the language of the moment by status() (words.now).
from .words import Kept, say

hook = activity.hook

QUIET_S = config.QUIET_TIMER_S          # 10 quiet minutes before a run
MIN_INTERVAL_S = config.QUIET_TIMER_S   # never more than one run per 10 minutes
BACKOFF_BASE_S = 600                    # 10 minutes after the first failure, then doubling
BACKOFF_CAP_S = 6 * 3600
DAILY_CAP = 24
TIMEOUT_S = 120
SENTENCE_CAP = 180
SUMMARY_KINDS = {"reply", "prompt", "agent_stop", "agent_start"}
# The planner's model, named once. The alias "haiku" resolved to an older Haiku on this
# CLI, so the current model is pinned by its full name.
MODEL = "claude-haiku-5-5"
NO_ACTIVE = words.w("pln.noActive", "en")     # the English words; the status says pln.noActive in the board's language

CONTRACT = """You are the planner for one person's project board.
You receive FACTS only: project names, phases, next steps, deadlines, milestones, progress
estimates, and counts of recent work (prompts, replies, files edited, commits, agent runs)
with file names. You never see conversation text.
Answer with JSON only, no prose around it, in exactly this shape:
{"today": [up to 4 short sentences], "tomorrow": [up to 3 short sentences],
 "projects": {"<project id>": {"this_week_goal": "one short sentence",
                               "suggested_next_step": "one short sentence"}},
 "briefing": "two or three short sentences for a morning summary"}
Rules: plain English, each sentence under 25 words, suggestions only, never invent facts.
Never include passwords, keys, tokens, accounts, user names, e-mail addresses, phone
numbers, web addresses, host names, IP addresses or any credential. Do not use em dashes
or en dashes.
Never state a progress percentage; the board shows it.
The facts list active_project_ids. "projects" must hold exactly one entry for EACH of
those ids and no other id. Project ids are JSON keys only: in every sentence, call a
project by its name, never by its id. Only write about those active projects: never
mention a project that is not in active_project_ids, in any sentence."""

# ------------------------------------------------------------------ the facts allowlist

TOP_KEYS = ("today", "tomorrow", "weekday", "active_project_ids", "projects", "recent_work")
PROJECT_KEYS = ("id", "name", "tag", "phase", "next_step", "deadline", "days_left",
                "progress_percent", "progress_basis", "done", "resting", "milestones",
                "last_activity", "this_week_counts", "files_touched_this_week")
MILESTONE_KEYS = ("title", "done", "due", "overdue")
COUNT_KEYS = ("prompts", "replies", "files_edited", "commits", "agents")
RECENT_KEYS = ("project", "date", "facts")


def active_ids(board):
    """The ids the planner plans, in board order: the board's own awake rule in
    server/board.py (not done, and not resting, which means not quiet for more than
    stale_after_days)."""
    return [p["id"] for p in board.get("projects") or []
            if p.get("id") and not p.get("done") and not p.get("stale")]


def facts_for(board):
    """The planner's whole input. Only the allowlisted keys above, nothing else, and only
    the active projects: resting and done projects are not sent at all."""
    active = active_ids(board)
    wanted = set(active)
    projects = []
    for p in board.get("projects") or []:
        if p.get("id") not in wanted:
            continue
        week = p.get("week") or {}
        projects.append({
            "id": p["id"], "name": p["name"], "tag": p.get("tag"),
            "phase": p.get("phase"), "next_step": p.get("next_step") or None,
            "deadline": p.get("deadline"), "days_left": p.get("days_left"),
            "progress_percent": p.get("progress"), "progress_basis": p.get("progress_source"),
            "done": p.get("done"), "resting": p.get("stale"),
            "milestones": [{"title": m["title"], "done": bool(m["done"]), "due": m["due"],
                            "overdue": m["overdue"]} for m in p.get("milestones") or []],
            "last_activity": p.get("last_activity"),
            "this_week_counts": {k: week.get(k) for k in COUNT_KEYS} if week else None,
            "files_touched_this_week": (week.get("files") or [])[:5] if week else [],
        })
    timeline = {}
    for bucket in ("today", "last_2_days", "last_week"):
        timeline[bucket] = [{"project": e["project"], "date": e["date"], "facts": e["label"]}
                            for e in (board.get("timeline") or {}).get(bucket, [])
                            if e.get("project") in wanted][:30]
    return {"today": board.get("today"), "tomorrow": board.get("tomorrow"),
            "weekday": dt.date.fromisoformat(board["today"]).strftime("%A") if board.get("today") else None,
            "active_project_ids": active, "projects": projects, "recent_work": timeline}


def prompt_text(facts):
    ids = facts.get("active_project_ids") or []
    return ("Today is %s. The active projects are exactly these %d ids: %s. Plan today and "
            "tomorrow for them only. In \"projects\", give one entry for each of these ids, with "
            "this week's goal and a next step, and no entry for any other id. Use the ids only "
            "as JSON keys: in every sentence, call each project by its name, never by its id. "
            "Do not mention any other project. Here are the facts as JSON.\n\n%s"
            % (facts.get("weekday"), len(ids), ", ".join(ids) or "(none)",
               json.dumps(facts, ensure_ascii=True)))


# ------------------------------------------------------------------ active scope

_SEP = r"[\s_\-.]*"


class _Label:
    """How a sentence names one project.
    name: every word must start with a capital letter where it is written (Title Case or
          ALL CAPS), so "the garden" or "a game project" in plain prose is not a mention, while
          "The Garden", "THE GARDEN" and "Paperkite 2.0" are. A leading "The" is optional.
          Words may be joined by spaces, "_", "-" or ".".
    id:   only the exact slug ("the-garden"), in any case."""

    def __init__(self, text, kind):
        self.text = text
        self.kind = kind
        if kind == "id":
            self.rx = re.compile(r"(?i)(?<![A-Za-z0-9_\-])" + re.escape(text) + r"(?![A-Za-z0-9_\-])")
            return
        words = re.findall(r"[A-Za-z0-9]+", text)
        lead = ""
        if len(words) > 1 and words[0].lower() == "the":
            words = words[1:]
            lead = r"(?:the" + _SEP + r")?"
        body = _SEP.join("(%s)" % re.escape(w) for w in words)
        self.rx = re.compile(r"(?i)(?<![A-Za-z0-9])" + lead + body + r"(?![A-Za-z0-9])") if words else None

    def spans(self, s):
        """(start, end) of every place that counts as a mention under the rule above."""
        if self.rx is None:
            return []
        out = []
        for m in self.rx.finditer(s):
            if self.kind == "name" and any(g[:1].isalpha() and not g[:1].isupper() for g in m.groups()):
                continue
            out.append(m.span())
        return out


class Scope:
    """Which projects a planner sentence may talk about: the active ones only.
    A sentence that names a resting or done project (its name in capitals, or its exact
    id) is about it and is dropped. Longer labels are checked first and an active label is
    blanked out before shorter ones are checked, so "Shop Two" (active) does not count as a
    mention of "Shop" (resting), while "Shop Two" (resting) is still caught before "Shop".
    dropped counts the sentences and fields this Scope dropped (a count, never the text)."""

    def __init__(self, projects, active):
        active = set(active)
        labels = []
        for p in projects or []:
            pid = p.get("id")
            if not pid:
                continue
            labels.append((len(str(pid)), pid in active, _Label(str(pid), "id"), pid))
            name = str(p.get("name") or "")
            if name:
                labels.append((len(name), pid in active, _Label(name, "name"), pid))
        labels.sort(key=lambda t: -t[0])
        self.labels = labels
        self.active = active
        self.dropped = 0

    @classmethod
    def from_board(cls, board):
        return cls(board.get("projects") or [], active_ids(board))

    def names_inactive(self, sentence):
        s = str(sentence or "")
        for _, is_active, label, _pid in self.labels:
            spans = label.spans(s)
            if spans and not is_active:
                return True
            for a, b in reversed(spans):
                s = s[:a] + " " * (b - a) + s[b:]
        return False

    def named(self, sentence):
        """The ids a sentence names, by the same rule: longer labels first, each mention
        blanked out once found, so "Shop Two" is not also a mention of "Shop"."""
        s = str(sentence or "")
        out = []
        for _, _, label, pid in self.labels:
            spans = label.spans(s)
            if spans and pid not in out:
                out.append(pid)
            for a, b in reversed(spans):
                s = s[:a] + " " * (b - a) + s[b:]
        return out

    def sentence_for(self, pid, sentences):
        """The first sentence that names this project (the drawer's Report shows one), or
        None."""
        for x in sentences or []:
            if isinstance(x, str) and pid in self.named(x):
                return x
        return None

    def keep(self, sentences):
        out = [x for x in sentences or [] if isinstance(x, str) and not self.names_inactive(x)]
        self.dropped += sum(1 for x in sentences or [] if isinstance(x, str)) - len(out)
        return out

    def keep_field(self, text):
        """One per-project sentence (goal or next step), or None when it names a resting or
        done project."""
        if text and self.names_inactive(text):
            self.dropped += 1
            return None
        return text

    def keep_text(self, text):
        parts = re.split(r"(?<=[.!?])\s+", str(text or "").strip())
        return " ".join(self.keep([x for x in parts if x]))

    def restrict(self, plan):
        """A copy of a plan (planner.json or the status dict) with only active project
        entries, and only sentences and fields that name no resting or done project."""
        out = dict(plan or {})
        projects = {}
        for pid, v in (out.get("projects") or {}).items():
            if pid not in self.active or not isinstance(v, dict):
                continue
            entry = dict(v)
            for k in ("this_week_goal", "suggested_next_step"):
                entry[k] = self.keep_field(entry.get(k))
            if entry.get("this_week_goal") or entry.get("suggested_next_step"):
                projects[pid] = entry
        out["projects"] = projects
        for k in ("today", "tomorrow"):
            out[k] = self.keep(out.get(k) or [])
        if out.get("briefing"):
            out["briefing"] = self.keep_text(out["briefing"])
        return out


# ------------------------------------------------------------------ held back per project

SIGNATURE_FIELDS = ("name", "tag", "phase", "next_step", "deadline", "progress", "progress_source",
                    "done")
TEAM_SIGNATURE_FIELDS = ("status_line", "phases", "progress", "progress_tag", "milestones", "agents")


def fact_signature(card):
    """A short signature of the facts of one project that only the user changes: its
    projects.yaml entry as the board reads it (SIGNATURE_FIELDS and the milestones' title,
    done and due) and its team file (TEAM_SIGNATURE_FIELDS, or "broken"). Counts, times and
    days left are not in it, so new work never holds a plan back; an edited fact does.
    M7 Step 5b round 6 (2026-11-05): the small team file the starter wrote for a board
    project that had none (the view's made_by_starter, set by main.State._with_teams) is left out,
    as if there were still no team file, until it has milestones or a plan_file; then it counts
    again. Its card, step and bar are the same as before it, so the planner's text stays."""
    facts = {k: card.get(k) for k in SIGNATURE_FIELDS}
    facts["milestones"] = [[m.get("title"), m.get("done"), m.get("due")]
                           for m in card.get("milestones") or [] if isinstance(m, dict)]
    team = card.get("team")
    if isinstance(team, dict):
        if team.get("ok") and team.get("made_by_starter") and not team.get("milestones") and not team.get("plan_file"):
            team = None
        else:
            team = {k: team.get(k) for k in TEAM_SIGNATURE_FIELDS} if team.get("ok") else "broken"
    facts["team"] = team
    raw = json.dumps(facts, sort_keys=True, ensure_ascii=True, default=str)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()[:16]


def finished_steps(board):
    """The finished steps on the board, per project, sorted: (project id, how many milestones
    are marked done in projects.yaml (the card's milestones) and in the readable team file,
    whether the team file is readable). Counts only, never a title (Step 8 part C round 2):
    renaming a done step changes nothing, and a count that rises for a project already seen
    with the same readable flag means a step finished, so the planner runs once more."""
    rows = []
    for p in board.get("projects") or []:
        if not isinstance(p, dict) or not p.get("id"):
            continue
        team = p.get("team")
        readable = bool(isinstance(team, dict) and team.get("ok"))
        steps = list(p.get("milestones") or [])
        if readable:
            steps += team.get("milestones") or []
        done = sum(1 for m in steps if isinstance(m, dict) and m.get("done"))
        rows.append((p["id"], done, readable))
    return sorted(rows)


def held_back(card, plan):
    """True when the planner's text for this project must not show (docs/M7-STEP3E-DESIGN.md
    1 B): there is a plan, the project is active, and the plan is stale (written before the latest
    chosen hour, M7 Step 8.4), the last
    run failed, or the project's facts changed since the run (no signature counts as changed).
    No plan at all is not "held": the page says "No planner notes yet" instead."""
    plan = plan or {}
    if not plan.get("connected") or card.get("done") or card.get("stale"):
        return False
    if plan.get("stale") or plan.get("last_error"):
        return True
    sig = (plan.get("signatures") or {}).get(card.get("id"))
    return sig is None or sig != fact_signature(card)


# ------------------------------------------------------------------ output scrubber

FILE_EXTS = {"md", "py", "js", "ts", "tsx", "jsx", "json", "yaml", "yml", "txt", "csv", "html",
             "css", "cs", "cpp", "h", "toml", "ini", "cfg", "sh", "ps1", "bat",
             "cmd", "png", "jpg", "jpeg", "gif", "svg", "mp4", "mov", "wav", "mp3", "pdf", "docx",
             "xlsx", "pptx", "zip", "log", "jsonl", "xml", "env"}
_ZERO_WIDTH = re.compile("[\u00ad\u200b-\u200f\u2060-\u2064\ufeff]")
_DASHES = re.compile("\\s*[\u2010-\u2015\u2212\ufe58\ufe63\uff0d]\\s*")
_HOST = re.compile(r"\b[\w-]+\.([A-Za-z]{2,})\b")
_LINKISH = re.compile(r"(?i)://|javascript:|mailto:|(?<![\w/])//[\w-]|\bwww\.|\blocalhost\b|"
                      r"\b(?:[\w-]+\.[\w-]+|\d{1,3}(?:\.\d{1,3}){3}):\d{2,5}\b|"
                      r"\bdot\s*(?:com|net|org|io|br|ai|dev|app|co)\b|"
                      r"[\[(]\s*(?:at|dot)\s*[\])]|\b(?:at|arroba)\b\s+\S+\s+\b(?:dot|ponto)\b")
_EMAILISH = re.compile(r"@|\uff20")
_PHONEISH = re.compile(r"\+?\d[\d ().]{8,}\d")
_LONGRUN = re.compile(r"[A-Za-z0-9_\-+/=]{24,}")
# The planner never talks about accounts or credentials at all: any sentence that does is
# dropped whole, whatever follows the word (facts only).
_CREDWORDS = re.compile(r"(?i)\b(?:pass(?:word|wd|code|phrase)?s?|senhas?|log ?ins?|sign ?ins?|"
                        r"user ?names?|usu[a\u00e1]rios?|tokens?|api ?keys?|secrets?|credentials?|"
                        r"accounts?|contas?|e-?mails?|cpf|cnpj|pins?|"
                        r"credencia(?:l|is)|chaves? (?:de )?(?:api|acesso)|chaves? secretas?)\b|"
                        r"\bthe (?:api |access |secret |verification |login |door )?(?:key|code|pin) is\b|"
                        r"\ba chave (?:de api |de acesso |secreta )?\xe9(?!\w)")


# Short human notes (schedule.yaml) may use words like "tax pass" or "account for the
# team". There a credential word is refused only NEXT TO A VALUE: "pass: x", "password is x",
# or a following word that looks like a secret (digits, symbols, or mixed case inside).
_CRED_VALUE = re.compile(
    r"(?i)\b(?:(?:token|chave)s? de (?:acesso|api)|"
    r"pass(?:word|wd|code|phrase)?|senha|log ?in|sign ?in|user ?name|usu[a\xe1]rio|token|"
    r"api ?key|secret|credential|account|conta|e-?mail|pin|cpf|cnpj|chave|credencial|credenciai)s?\b\s*"
    r"(?:(?:is|are|was|e|\xe9)\s+\S+|[:=]\s*\S+|(?=\S*[\d@#$%^&*!?]|(?-i:\S*[a-z]\S*[A-Z]))\S+)")


_SHELLY = re.compile(r"(?i)\|\s*(?:ba|z)?sh\b|\biex\b|\bcurl\b|\bwget\b|invoke-webrequest|\biwr\b|\birm\b")
_SCHEME_WORD = re.compile(r"(?i)\b(?:https?|ftp|mailto)\b")
_PHONE_CANDIDATE = re.compile(r"\+?\d[\d ().\-]{7,}\d")
_IPV6 = re.compile(r"(?i)(?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\w:])")
_SINGLE_LETTERS = re.compile(r"\b(\w) (?=\w\b)")


def _has_phone(s):
    """9 or more digits in a phone-like run; an ISO date (2030-01-02) is not a phone."""
    for c in _PHONE_CANDIDATE.findall(s):
        c = c.strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", c):
            continue
        if sum(ch.isdigit() for ch in c) >= 9:
            return True
    return False


def _has_ipv6(s):
    for m in _IPV6.findall(s):
        if "::" in m or re.search(r"(?i)[a-f]", m):
            return True
    return False


_API_KEY = re.compile(r"(?i)\bapi ?keys?\b")


def _script(ch):
    try:
        return unicodedata.name(ch).split(" ", 1)[0]
    except ValueError:
        return ""


def _mixed_script(s):
    """A word that mixes Latin letters with Cyrillic or Greek ones ("p\u0430ssword" with a
    Cyrillic a) is a look-alike trick; such a word is refused."""
    for word in re.findall(r"\w+", s):
        scripts = {_script(ch) for ch in word if ch.isalpha()}
        if "LATIN" in scripts and scripts & {"CYRILLIC", "GREEK"}:
            return True
    return False


def _unsafe(s, lenient_words=False):
    creds = _CRED_VALUE if lenient_words else _CREDWORDS
    return bool(_LINKISH.search(s) or _EMAILISH.search(s) or _has_phone(s) or _has_ipv6(s)
                or creds.search(s) or _SHELLY.search(s) or _mixed_script(s)
                or (lenient_words and _API_KEY.search(s)))


def scrub(text, lenient_words=False):
    """One safe sentence, or None when it must be dropped. lenient_words (short human notes
    only, never planner text): a credential word alone is allowed, next to a value it is not."""
    if not isinstance(text, str):
        return None
    s = html.unescape(unicodedata.normalize("NFKC", text))
    s = unicodedata.normalize("NFKC", s)
    s = _ZERO_WIDTH.sub("", s)
    s = _DASHES.sub(", ", " ".join(s.split())).strip(" ,")
    s = s[:SENTENCE_CAP * 2]
    if not s:
        return None
    red = hook.redact(s)
    if red != s or "[REDACTED]" in red:
        return None
    # "p a s s w o r d" and "h t t p s : / /" are checked with the letters joined again.
    joined = _SINGLE_LETTERS.sub(r"\1", s)
    if (_unsafe(s, lenient_words) or _unsafe(joined, lenient_words)
            or (joined != s and _SCHEME_WORD.search(joined))):
        return None
    if any(ext.lower() not in FILE_EXTS for ext in _HOST.findall(s)):
        return None
    if any(re.search(r"\d", m) and re.search(r"[A-Za-z]", m) for m in _LONGRUN.findall(s)):
        return None
    if len(s) > SENTENCE_CAP:
        s = s[:SENTENCE_CAP - 3].rsplit(" ", 1)[0] + "..."
    return s


def _scrub_list(v, limit):
    out = []
    for item in (v if isinstance(v, list) else []):
        s = scrub(item)
        if s:
            out.append(s)
        if len(out) >= limit:
            break
    return out


class NothingUsable(ValueError):
    """Haiku answered, but every sentence was dropped by the safety check."""


def parse(raw_stdout, known_ids, scope=None):
    """Parse the CLI's --output-format json envelope and Haiku's JSON inside it.
    known_ids: the ids allowed in "projects" (the active ones); every other id is dropped.
    scope: a Scope; when given, today, tomorrow and briefing sentences that name a
    resting or done project are dropped.
    Returns (planner dict, model) or raises ValueError with a plain reason."""
    try:
        env = json.loads(raw_stdout)
    except ValueError:
        raise ValueError(Kept("pln.notJson"))
    if not isinstance(env, dict):
        raise ValueError(Kept("pln.unexpected"))
    if env.get("is_error"):
        raise ValueError(Kept("pln.reportedError", error=str(env.get("subtype") or "unknown")[:40]))
    result = env.get("result")
    if not isinstance(result, str):
        raise ValueError(Kept("pln.empty"))
    start, end = result.find("{"), result.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(Kept("pln.noJson"))
    try:
        data = json.loads(result[start:end + 1])
    except ValueError:
        raise ValueError(Kept("pln.badJson"))
    if not isinstance(data, dict):
        raise ValueError(Kept("pln.notObject"))
    projects = {}
    raw_projects = data.get("projects") if isinstance(data.get("projects"), dict) else {}
    for pid, v in raw_projects.items():
        if pid not in known_ids or not isinstance(v, dict):
            continue
        goal, step = scrub(v.get("this_week_goal")), scrub(v.get("suggested_next_step"))
        if scope:
            goal, step = scope.keep_field(goal), scope.keep_field(step)
        if goal or step:
            projects[pid] = {"this_week_goal": goal, "suggested_next_step": step}
    # Scrubbed first (so a name hidden with invisible characters is seen), then the
    # sentences about resting or done projects are dropped, then the caps apply.
    keep = scope.keep if scope else (lambda xs: xs)
    spoken = re.split(r"(?<=[.!?])\s+", str(data.get("briefing") or ""))
    plan = {"today": keep(_scrub_list(data.get("today"), 50))[:4],
            "tomorrow": keep(_scrub_list(data.get("tomorrow"), 50))[:3],
            "projects": projects,
            "briefing": " ".join(keep(_scrub_list(spoken, 50))[:3])}
    # An active project Haiku left out is only listed here; nothing is written for it, so
    # no goal or step is ever invented. The board then shows that project's own next_step
    # from projects.yaml, or nothing (see board.build).
    plan["missing"] = sorted(set(known_ids) - set(projects))
    # How many sentences and fields named a resting or done project (a count only).
    plan["dropped"] = scope.dropped if scope else 0
    if not (plan["today"] or plan["tomorrow"] or plan["projects"]):
        raise NothingUsable(Kept("pln.nothingUsable"))
    model = next(iter((env.get("modelUsage") or {}).keys()), None)
    return plan, model


# ------------------------------------------------------------------ the call

def run_dir():
    return Path(os.environ.get("COS_PLANNER_CWD") or (Path(tempfile.gettempdir()) / "cos-planner-run"))


def claude_cli():
    """The Claude Code command line (claude, or claude.cmd on Windows), or None."""
    return shutil.which("claude")


# The language lines of the model contracts, shared by this module and report.py (Step 13 round 8b: out of
# the word list, which holds board words). Model prompt text, never shown; allowed by exact text in
# tests/fixtures/words-allow.json. The rest of every contract stays English: the model reads it.
PLAIN_EN = "plain English, "        # in CONTRACT and the report's Sonnet contract; Portuguese says PLAIN_PT
PLAIN_PT = "plain, "
LANG_LINE_EN = "Plain English."     # the report's Haiku line; Portuguese says LANG_LINE_PT instead
LANG_LINE_PT = "Write in Brazilian Portuguese (pt-BR), plain and short."
ESTIMATE_LINE_PT = 'After a percentage write "(estimativa)", never "(estimate)".'


def contract(lang="en"):
    """The planner's contract in the language its run writes (Step 13e). English: CONTRACT as it is.
    Portuguese: only the language line changes, as in the report's: PLAIN_EN becomes PLAIN_PT and
    LANG_LINE_PT is added at the end (the rest stays English, the model reads it)."""
    if lang != "pt":
        return CONTRACT
    return CONTRACT.replace(PLAIN_EN, PLAIN_PT) + "\n" + LANG_LINE_PT


def default_command(lang="en"):
    exe = claude_cli()
    if not exe:
        raise ValueError(Kept("pln.noCli"))
    return [exe, "-p", "--model", MODEL, "--output-format", "json",
            "--no-session-persistence", "--max-turns", "1",
            "--tools", "", "--allowedTools", "",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--setting-sources", "",
            "--settings", '{"disableAllHooks":true}',
            "--disable-slash-commands",
            "--append-system-prompt", contract(lang)]


def call_haiku(prompt, command=None, cwd=None, timeout=TIMEOUT_S, lang="en"):
    """Run the CLI with a hard limit. Returns stdout text or raises ValueError. lang: the language the
    run writes in (the default command's contract)."""
    cmd = command or default_command(lang)
    env = dict(os.environ, COS_SILENT="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    cwd = Path(cwd or run_dir())
    cwd.mkdir(parents=True, exist_ok=True)
    try:
        rc, out, err, timed_out = proctools.run_bounded(cmd, prompt.encode("utf-8"), timeout,
                                                        cwd=str(cwd), env=env)
    except FileNotFoundError:
        raise ValueError(Kept("pln.noCommand"))
    except OSError as exc:
        raise ValueError(Kept("pln.cannotStart", error=type(exc).__name__))
    if timed_out:
        raise ValueError(Kept("pln.timeout", n=int(timeout)))
    if rc not in (0, None) and not out:
        raise ValueError(Kept("pln.failed", code=rc))
    return out.decode("utf-8", errors="replace")


# ------------------------------------------------------------------ files

def load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="ascii") as f:
        json.dump(data, f, ensure_ascii=True, indent=1)
    os.replace(tmp, path)


# ------------------------------------------------------------------ the planner

class Planner:
    """Owns the quiet timer, the pace limits, one run at a time, and the status."""

    def __init__(self, data_dir, board_fn, command=None, quiet_s=QUIET_S,
                 min_interval_s=MIN_INTERVAL_S, now_fn=time.time, timeout=TIMEOUT_S,
                 daily_cap=DAILY_CAP, backoff_base_s=BACKOFF_BASE_S, backoff_cap_s=BACKOFF_CAP_S,
                 cwd=None):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "planner.json"
        self.state_path = self.data_dir / "planner-state.json"
        self.board_fn = board_fn
        self.command = command
        self.quiet_s = quiet_s
        self.min_interval_s = min_interval_s
        self.now_fn = now_fn
        self.timeout = timeout
        self.daily_cap = daily_cap
        self.backoff_base_s = backoff_base_s
        self.backoff_cap_s = backoff_cap_s
        self.cwd = cwd
        self.running = threading.Lock()
        self.note = None                 # a plain status note, for example NO_ACTIVE
        self.last_error = None
        self.last_error_at = None
        self.runs = 0
        st = load(self.state_path) or {}
        self.last_attempt = st.get("last_attempt")
        self.fail_count = int(st.get("fail_count") or 0)
        self.next_allowed = float(st.get("next_allowed") or 0)
        self.day = st.get("day")
        self.calls_today = int(st.get("calls_today") or 0)
        # The chosen hour whose day run is done: done_slot names it by date and hour ("2026-11-18T09:00",
        # M7 Step 8.4 round 3), done_day keeps its date. A state saved before done_slot has the date only.
        # Anything but text reads as "not done".
        self.done_day = st.get("done_day") if isinstance(st.get("done_day"), str) else None
        self.done_slot = st.get("done_slot") if isinstance(st.get("done_slot"), str) else None
        # {project id: [done count, team file readable]} at the last check. Anything else (the
        # list of hashes round 1 kept) reads as "no counts yet": the first check stores them.
        steps = st.get("steps_done")
        self.steps_done = {pid: [int(v[0]), bool(v[1])] for pid, v in steps.items()
                           if isinstance(v, list) and len(v) == 2} if isinstance(steps, dict) else {}

    # -- pace
    def _today(self):
        return dt.datetime.fromtimestamp(self.now_fn()).date().isoformat()

    def _calls_today(self):
        return self.calls_today if self.day == self._today() else 0

    def blocked_until(self):
        """None when a call may start now; else the local HH:MM when it may."""
        now = self.now_fn()
        waits = [self.next_allowed]
        if self.last_attempt is not None:
            waits.append(self.last_attempt + self.min_interval_s)
        if self._calls_today() >= self.daily_cap:
            tomorrow = dt.datetime.fromtimestamp(now).date() + dt.timedelta(days=1)
            waits.append(dt.datetime.combine(tomorrow, dt.time()).timestamp())
        until = max(waits)
        if until <= now:
            return None
        return dt.datetime.fromtimestamp(until).strftime("%H:%M")

    def _save_state(self):
        try:
            save(self.state_path, {"last_attempt": self.last_attempt, "fail_count": self.fail_count,
                                   "next_allowed": self.next_allowed, "day": self.day,
                                   "calls_today": self.calls_today, "done_day": self.done_day,
                                   "done_slot": self.done_slot, "steps_done": self.steps_done})
        except OSError:
            pass

    # -- decision
    def due(self, lines):
        """True when a run should start now: allowed by the pace limits, quiet for quiet_s,
        and either no day run is done since the latest chosen hour (at that hour, or at start when
        the hour was missed, with at least one active project) or a step finished since the last
        run done. Nothing else starts a
        run. The step counts are checked first, on every call, so a count that drops is
        lowered at once, even while the pace limits or a busy stretch hold the run back."""
        board = self.board_fn()
        step = self._step_finished(board)
        if self.blocked_until():
            return False
        newest = max((ln["ts"] for ln in lines if ln.get("ts")), default=None)
        if newest is not None and self.now_fn() - _epoch(newest) < self.quiet_s:
            return False
        return step or (self._day_not_run() and bool(active_ids(board)))

    def _slot(self):
        """The latest moment at the chosen hour that is not after now (local time)."""
        return config.slot_start(self.now_fn(), config.summary_hour(self.data_dir))

    def _day_not_run(self):
        """No day run since the latest chosen hour: done_slot names the hour whose run is done (date
        and hour, the same moment the stale rule uses, so an hour moved later the same day is due at
        its new time), and a plan written after that hour counts as done too. A state saved before
        done_slot existed has its date only: done when that date is the slot's date, the way it was
        read when saved; the next day run writes done_slot."""
        slot = self._slot()
        if self.done_slot is not None:
            if self.done_slot == _slot_name(slot):
                return False
        elif self.done_day == slot.date().isoformat():
            return False
        written = (load(self.path) or {}).get("written_at")
        return not (written and _epoch(written) >= slot.timestamp())

    def _step_finished(self, board):
        """True when a project seen at the last check, with the same readable team file, now
        has more steps done. A lower count is stored at once (no run), so the next step marked
        done still counts; a new project, or a team file that became readable or unreadable,
        only stores its count (no run). A project gone from the board is forgotten."""
        now_rows = {pid: [done, readable] for pid, done, readable in finished_steps(board)}
        rose = False
        changed = set(self.steps_done) - set(now_rows)
        for pid, (done, readable) in now_rows.items():
            seen = self.steps_done.get(pid)
            if seen is not None and seen[1] == readable and done > seen[0]:
                rose = True                   # kept until the run is done (_run_done)
            elif seen != [done, readable]:
                changed.add(pid)
        if changed:
            self.steps_done = {pid: v for pid, v in self.steps_done.items() if pid in now_rows}
            for pid in changed:
                if pid in now_rows:
                    self.steps_done[pid] = now_rows[pid]
            self._save_state()
        return rose

    def _run_done(self, board, now, day_run=True):
        """This run counts as done: the steps finished so far, and (unless no project was
        active, day_run False) the run of the latest chosen hour (done_slot, its date in done_day)."""
        if day_run:
            slot = self._slot()
            self.done_day = slot.date().isoformat()
            self.done_slot = _slot_name(slot)
        self.steps_done = {pid: [done, readable] for pid, done, readable in finished_steps(board)}
        self.fail_count = 0
        self.next_allowed = now + self.min_interval_s

    # -- run
    def run_once(self):
        """One planner run. Never raises; failures keep the old planner.json."""
        if not self.running.acquire(blocking=False):
            return False
        try:
            now = self.now_fn()
            today = self._today()
            if self.day != today:
                self.day, self.calls_today = today, 0
            if self.calls_today >= self.daily_cap:
                # The cap holds for every caller, not only the timer.
                self.last_error = Kept("pln.dailyLimit", n=self.daily_cap)
                self.last_error_at = _iso(now)
                return False
            board = self.board_fn()
            facts = facts_for(board)
            known = set(facts["active_project_ids"])
            self.last_attempt = now
            if not known:
                # Nothing is active: Haiku is not called and no call is counted. The status
                # says so; the old plan stays, and the board hides what it says anyway. It is
                # not the day's run: the day run comes when a project wakes (due).
                self.note = Kept("pln.noActive")
                self._run_done(board, now, day_run=False)
                self.last_error = None
                self.last_error_at = None
                self._log("skipped: no active projects, Haiku not called")
                return False
            self.note = None
            self.calls_today += 1
            self.runs += 1
            try:
                out = call_haiku(prompt_text(facts), self.command, cwd=self.cwd, timeout=self.timeout,
                                 lang=words.spoken())       # Step 13e: written in the board's language
                plan, model = parse(out, known, scope=Scope.from_board(board))
            except NothingUsable as exc:
                # Not a failure loop: this run counts as done, the old plan stays.
                self._run_done(board, now)
                self.last_error = words.text_of(exc)
                self.last_error_at = _iso(now)
                self._log("nothing usable; run done")
                return False
            except ValueError as exc:
                self.fail_count += 1
                wait = min(self.backoff_base_s * (2 ** (self.fail_count - 1)), self.backoff_cap_s)
                self.next_allowed = now + wait
                self.last_error = words.text_of(exc)
                self.last_error_at = _iso(now)
                self._log("failed: %s; next try in %d min" % (exc, wait // 60))
                return False
            dropped = plan.pop("dropped", 0)
            # What the run read, per planned project, so the board can hold back the text of
            # a project whose facts changed after this run (held_back).
            plan["signatures"] = {c["id"]: fact_signature(c) for c in board.get("projects") or []
                                  if isinstance(c, dict) and c.get("id") in known}
            plan.update(written_at=_iso(self.now_fn()), model=model)
            save(self.path, plan)
            self._run_done(board, now)
            self.last_error = None
            self.last_error_at = None
            # Ids and counts only (never model text): which active projects got no entry,
            # and how many sentences named a resting or done project and were dropped.
            self._log("ok: %d today, %d tomorrow, %d of %d active projects%s; %d dropped as off scope" % (
                len(plan["today"]), len(plan["tomorrow"]), len(plan["projects"]), len(known),
                ("; missing: " + ", ".join(plan["missing"])) if plan["missing"] else "", dropped))
            return True
        finally:
            self._save_state()
            self.running.release()

    def status(self):
        """The planner part of the board. stale: the plan was written before the latest chosen hour
        (M7 Step 8.4, the same slot as the day run), so its text is held back until the next run; hour
        is that chosen hour, for the page's words."""
        hour = config.summary_hour(self.data_dir)
        plan = load(self.path)
        # Step 13e: kept words (note, last error) said in the language of the moment.
        note, last_error = words.now(self.note), words.now(self.last_error)
        if plan is None:
            return {"connected": False, "reason": last_error or note or say("plan.notRunYet"),
                    "today": [], "tomorrow": [], "projects": {}, "briefing": "",
                    "signatures": {}, "written_at": None, "written_date": None, "stale": False,
                    "hour": hour, "last_error": last_error, "next_try": self.blocked_until()}
        written = plan.get("written_at")
        wt = _epoch(written) if written else None
        wdate = dt.datetime.fromtimestamp(wt).date().isoformat() if wt is not None else None
        out = {"connected": True, "reason": note, "last_error": last_error,
               "last_error_at": self.last_error_at, "written_date": wdate, "hour": hour,
               "stale": bool(wt is not None and wt < self._slot().timestamp()),
               "next_try": self.blocked_until()}
        for k in ("today", "tomorrow", "projects", "briefing", "signatures", "written_at", "model"):
            v = plan.get(k)
            out[k] = v if v is not None else ([] if k in ("today", "tomorrow") else
                                              {} if k in ("projects", "signatures") else "")
        return out

    def _log(self, msg):
        # Never the raw model output: only the outcome.
        try:
            with open(self.data_dir / "summarizer.log", "a", encoding="ascii", errors="replace") as f:
                f.write("%s %s\n" % (_iso(self.now_fn()), msg))
        except OSError:
            pass


def _iso(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slot_name(slot):
    """A chosen hour's moment as saved in done_slot: local date and hour, "2026-11-18T09:00"."""
    return slot.isoformat(timespec="minutes")


def _epoch(ts):
    try:
        return dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0
