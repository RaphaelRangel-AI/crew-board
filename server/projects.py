"""Project scanner: load projects.yaml, read git state and phase files, and write a first
draft of projects.yaml from what is on disk.

Safety rules:
- Besides projects.yaml and the optional data/scanner-hints.yaml, the only files this module
  opens are Markdown (.md) phase files, the evidence file a hint names for a deadline, and
  session .jsonl files. Never .txt, .env, .json or anything else. It also runs git (read only).
- It never enters folders named secrets, .env, venv, node_modules, .git, AppData or
  __pycache__, nor any extra folder name listed under "skip_dirs" in
  data/local-settings.json.
- It never overwrites an existing projects.yaml; it writes projects.draft.yaml instead.

Usage:  python -m server.projects          (writes the draft and data/project-map.json)
"""

import datetime as dt
import json
import os
import re
import subprocess
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

import yaml

from . import activity, config, proctools
from .words import say              # Step 13e: problems in the language the board is built in

hook = activity.hook

SKIP_DIRS = {"secrets", ".env", "venv", ".venv", "node_modules", ".git", "appdata", "__pycache__"}


def skip_names():
    """SKIP_DIRS plus the "skip_dirs" names of data/local-settings.json (lower case)."""
    return SKIP_DIRS | config.skip_dirs()
MARKERS = [".git", "CLAUDE.md", ".claude", "package.json", "pyproject.toml"]
PHASE_LINES = 60


class UnsafeRead(Exception):
    pass


def is_skipped(path, base=None):
    """True when a folder BELOW base is named secrets, venv, node_modules, AppData and so
    on. Parent folders of base are not judged, so a project that itself lives under an
    AppData or venv path still works. Without base only the last name is judged."""
    path = Path(path)
    if base is not None:
        try:
            parts = path.relative_to(Path(base)).parts
        except ValueError:
            parts = path.parts
    else:
        parts = (path.name,)
    names = skip_names()
    return any(part.lower() in names for part in parts)


def safe_read_md(path, max_lines=PHASE_LINES, base=None):
    """The one place that opens project files. Markdown only, never inside a skipped
    folder below base (the project folder)."""
    path = Path(path)
    if path.suffix.lower() != ".md" or is_skipped(path, base if base is not None else path.parent):
        raise UnsafeRead(str(path))
    lines = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f):
            if i >= max_lines:
                break
            lines.append(line.rstrip("\n"))
    return lines


def _isdir(p):
    try:
        return p.is_dir()
    except OSError:
        return False


def _exists(p):
    try:
        return p.exists()
    except OSError:
        return False


def candidate_folders(home=None, data_dir=None):
    """Folders one level under the scan roots (config.scan_roots: data/local-settings.json
    "scan_roots", default the Desktop and the home folder) that carry a project marker.
    The Desktop itself is never listed as a project. Only existence checks, nothing is opened."""
    return look_in(config.scan_roots(home, data_dir), home)[0]


def look_in(roots, home=None):
    """(marked, unmarked) for the folders one level under roots: marked maps each folder that
    carries a project marker to its markers, unmarked lists the other folders (setup offers them,
    M7 Step 8). Hidden and skipped folders and the Desktop itself are never listed, nor are
    junctions or folders Windows marks hidden or system ("My Music" in Documents). Only
    existence checks, nothing is opened."""
    desktop = Path(home or config.HOME) / "Desktop"
    marked, unmarked = {}, []
    for root in roots:
        if Path(root).name.lower() in skip_names():
            continue
        for child in _children(root):
            if child.name.startswith(".") or is_skipped(child, root) or child == desktop or _windows_hidden(child):
                continue
            marks = [m for m in MARKERS if _exists(child / m)]
            if marks:
                marked[str(child)] = marks
            elif str(child) not in unmarked:
                unmarked.append(str(child))
    return marked, unmarked


HIDDEN_OR_SYSTEM = 0x2 | 0x4          # FILE_ATTRIBUTE_HIDDEN, FILE_ATTRIBUTE_SYSTEM


def _windows_hidden(path):
    """True for a junction or a folder Windows marks hidden or system."""
    try:
        if path.is_junction():
            return True
        return bool(getattr(os.lstat(path), "st_file_attributes", 0) & HIDDEN_OR_SYSTEM)
    except (OSError, AttributeError):
        return False


def _children(root):
    try:
        return sorted(p for p in Path(root).iterdir() if _isdir(p) and not is_skipped(p, root))
    except OSError:
        return []


def session_index(root=None):
    """One record per main session file: encoded launch folder, first cwd, mtime.
    Reads at most the first 64 KB of each .jsonl file."""
    root = Path(root or config.CLAUDE_PROJECTS)
    out = []
    for path in sorted(root.glob("*/*.jsonl")):
        try:
            with open(path, "rb") as f:
                head = f.read(64 * 1024)
            mtime = path.stat().st_mtime
        except OSError:
            continue
        cwd = None
        for raw in head.split(b"\n")[:-1]:
            try:
                d = json.loads(raw)
            except Exception:
                continue
            if isinstance(d, dict) and d.get("cwd"):
                cwd = d["cwd"]
                break
        out.append({"launch": hook.launch_of(path), "cwd": cwd, "mtime": mtime})
    return out


def git_state(repo):
    repo = Path(repo)
    if not _exists(repo / ".git"):
        return None
    try:
        branch = subprocess.run(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
                                capture_output=True, text=True, timeout=10,
                                creationflags=proctools.NO_WINDOW).stdout.strip()
        log = subprocess.run(["git", "-C", str(repo), "log", "--since=14.days",
                              "--format=%ct"],
                             capture_output=True, text=True, timeout=10,
                             encoding="utf-8", errors="replace",
                             creationflags=proctools.NO_WINDOW).stdout.splitlines()
    except Exception:
        return None
    stamps = [int(row) for row in log if row.strip().isdigit()]       # commit times only, no subjects
    week_ago = dt.datetime.now().timestamp() - 7 * 86400
    return {
        "branch": branch,
        "commits_7d": sum(1 for t in stamps if t >= week_ago),
        "commits_14d": len(stamps),
        "last_commit_ts": max(stamps) if stamps else None,
    }


def _date_str(v):
    if v is None or v == "":
        return None
    if isinstance(v, (dt.date, dt.datetime)):
        return v.strftime("%Y-%m-%d")
    return str(v)


def _deadline(hint, folder, warnings):
    """Keep a deadline only when the named Markdown file states it."""
    deadline = _date_str(hint.get("deadline"))
    if not deadline:
        return None
    ev = hint.get("deadline_evidence") or {}
    if not ev.get("file") or not ev.get("contains"):
        warnings.append("%s: deadline dropped, no evidence file named" % hint["id"])
        return None
    try:
        text = "\n".join(safe_read_md(Path(folder) / ev["file"], max_lines=100000, base=folder))
    except (OSError, UnsafeRead):
        warnings.append("%s: deadline dropped, evidence file unreadable" % hint["id"])
        return None
    if ev["contains"].lower() not in text.lower():
        warnings.append("%s: deadline dropped, evidence text not found" % hint["id"])
        return None
    return deadline


def _guess_phase(folder, phase_files):
    """First 'Status:', 'Phase:' or 'Updated:' style line in the phase files, else unknown."""
    pat = re.compile(r"^\W*(phase|status|stage|updated)\W*[:\-]\s*(.+)$", re.I)
    for rel in phase_files:
        try:
            for line in safe_read_md(Path(folder) / rel, base=folder):
                m = pat.match(line)
                if m:
                    return hook.cap(m.group(2).strip(" *"), 80)
        except (OSError, UnsafeRead):
            continue
    return "unknown"


def build_draft(hints, home=None, claude_projects=None, data_dir=None):
    """Return (draft_doc, warnings). Pure apart from existence checks, .md reads and git."""
    warnings = []
    sessions_all = session_index(claude_projects)
    projects = []
    covered = []
    for hint in hints.get("projects") or []:
        folders = [f for f in hint.get("folders") or [] if _isdir(Path(f))]
        missing = [f for f in hint.get("folders") or [] if f not in folders]
        for f in missing:
            warnings.append("%s: folder not found, dropped: %s" % (hint["id"], f))
        if not folders:
            warnings.append("%s: no folder exists, project skipped" % hint["id"])
            continue
        main = folders[0]
        phase_files = [p for p in hint.get("phase_files") or []
                       if p.lower().endswith(".md") and not is_skipped(Path(main) / p, main)
                       and _exists(Path(main) / p)]
        for p in hint.get("phase_files") or []:
            if p not in phase_files:
                warnings.append("%s: phase file not found or not .md, dropped: %s" % (hint["id"], p))
        repo = hint.get("repo") or next((f for f in folders if _exists(Path(f) / ".git")), None)
        git = git_state(repo) if repo else None
        pmap = [{"id": hint["id"], "folders": folders}]
        sessions = [x for x in sessions_all
                    if hook.map_project(x["cwd"], pmap, x["launch"]) == hint["id"]]
        evidence = []
        if git:
            evidence.append("git %s, %d commits in 7 days" % (git["branch"], git["commits_7d"]))
        if sessions:
            last = max(x["mtime"] for x in sessions)
            evidence.append("%d Claude sessions, last %s" % (
                len(sessions), dt.datetime.fromtimestamp(last).strftime("%Y-%m-%d")))
        marks = [m for m in MARKERS if _exists(Path(main) / m)]
        if marks:
            evidence.append("markers: " + ", ".join(marks))
        milestones = []
        for m in hint.get("milestones") or []:
            milestones.append({"title": m.get("title"), "done": _date_str(m.get("done")),
                               "due": _date_str(m.get("due"))})
        proj = {
            "id": hint["id"],
            "name": hint.get("name") or card_name(main),
            "tag": hint.get("tag") or "personal",
            "folders": folders,
            "repo": repo,
            "phase": hint.get("phase") or _guess_phase(main, phase_files),
            "phase_files": phase_files,
            "deadline": _deadline(hint, main, warnings),
            "next_step": hint.get("next_step") or "",
            "progress": "auto",
            "milestones": milestones,
            "schedule": hint.get("schedule") or "",
            "uses": hint.get("uses") or {},
            "planned_agents": hint.get("planned_agents") or [{"name": "lead", "match": {"main_session": True}}],
            "evidence": evidence,
        }
        projects.append(proj)
        covered.append({"id": hint["id"], "folders": folders})

    # Folders that look like projects but are not in the hints: listed for the user, not
    # added as projects.
    candidates = []
    for folder, marks in sorted(candidate_folders(home, data_dir).items()):
        if hook.map_project(folder, covered) != "unassigned":
            continue
        if any(hook.norm_path(c["folders"][0]).startswith(hook.norm_path(folder) + "\\")
               for c in covered):
            continue
        candidates.append({"folder": folder, "evidence": "markers: " + ", ".join(marks)})
    home_launch = hook.encode_dir(str(home or config.HOME))
    orphan = defaultdict(int)
    for x in sessions_all:
        if x["launch"] != home_launch and \
                hook.map_project(x["cwd"], covered, x["launch"]) == "unassigned":
            orphan[x["launch"]] += 1
    for launch, n in sorted(orphan.items()):
        candidates.append({"session_folder": launch, "evidence": "%d Claude sessions" % n})
    doc = {
        "version": 1,
        "defaults": {"stale_after_days": 14},
        "projects": projects,
        "candidates": candidates,
    }
    return doc, warnings


HEADER = """# Crew Board: projects (first draft written by the scanner on {date}).
# You own this file. Correct names, phases, next steps and deadlines freely.
# Deadlines are optional: null means "No deadline yet". The scanner only filled a
# deadline that a project file states.
# "evidence" lines are what the scanner saw on disk; they are informational.
# "candidates" are folders that look like projects but are not on the board. To add one,
# copy it into "projects" with an id, name and tag.
"""


def dump_yaml(doc):
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=100,
                          default_flow_style=False)


class _NoDatesLoader(yaml.SafeLoader):
    """SafeLoader that keeps dates as plain strings. A real-looking but impossible date
    (2030-02-31) then cannot crash the whole file; each project is checked on its own."""


_NoDatesLoader.yaml_implicit_resolvers = {
    k: [(tag, rx) for tag, rx in v if tag != "tag:yaml.org,2002:timestamp"]
    for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def load_projects(path=None):
    path = Path(path or config.PROJECTS_FILE)
    with open(path, "r", encoding="utf-8") as f:
        return yaml.load(f, Loader=_NoDatesLoader) or {}


class ProjectsFileError(Exception):
    def __init__(self, line, problem):
        super().__init__("line %s: %s" % (line, problem))
        self.line = line
        self.problem = problem


def _bad_date(value):
    """The value as the problem shows it when it is not a real date, else None."""
    if value is None or value == "":
        return None
    try:
        dt.date.fromisoformat(str(value))
        return None
    except ValueError:
        return hook.redact(str(value))[:40]


def _check_project(p):
    """A problem that makes an entry unusable as a card (no id, not a mapping), or None."""
    if not isinstance(p, dict):
        return say("prj.notAProject")
    if not p.get("id") or not isinstance(p.get("id"), str):
        return say("prj.noId")
    return None


def _repair_project(p):
    """(project with bad fields dropped, warnings). The card still shows."""
    p = dict(p)
    warnings = []
    bad = _bad_date(p.get("deadline"))
    if bad:
        warnings.append(say("prj.badDeadline", value=bad))
        p["deadline"] = None
    ms = p.get("milestones")
    if ms is not None and not isinstance(ms, list):
        warnings.append(say("prj.milestonesList"))
        p["milestones"] = []
    else:
        kept = []
        for m in ms or []:
            if not isinstance(m, dict):
                warnings.append(say("prj.milestoneShape", title="title:", done="done:"))
                continue
            m = dict(m)
            for key in ("done", "due"):
                bad = _bad_date(m.get(key))
                if bad:
                    warnings.append(say("prj.badMilestoneDate", field=key, value=bad))
                    m[key] = None
            kept.append(m)
        if ms is not None:
            p["milestones"] = kept
    if p.get("folders") is not None and not isinstance(p.get("folders"), list):
        warnings.append(say("prj.foldersList"))
        p["folders"] = []
    return p, warnings


PROGRESS_SOURCES = ("manual", "milestones", "scan")


def progress_warning(p):
    """A bad progress value is a warning, not a reason to hide the project: the card then
    falls back to auto. Returns the plain-words warning or None."""
    prog = p.get("progress")
    if prog in (None, "auto"):
        return None
    if isinstance(prog, bool) or not isinstance(prog, (int, float)):
        return say("prj.progressNotNumber", value=hook.redact(str(prog))[:20])
    if not 0 <= prog <= 100:
        return say("prj.progressOutside", value=prog)
    return None


def load_projects_checked(path=None):
    """(doc with only the usable projects, problems). Raises ProjectsFileError when the
    file cannot be read as YAML at all. Each problem: {line, project, problem}."""
    path = Path(path or config.PROJECTS_FILE)
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        raise ProjectsFileError(1, say("prj.empty"))
    try:
        doc = yaml.load(text, Loader=_NoDatesLoader) or {}
        root = yaml.compose(text, Loader=_NoDatesLoader)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        line = mark.line + 1 if mark else None
        raise ProjectsFileError(line, getattr(exc, "problem", None) or say("prj.badYaml"))
    if not isinstance(doc, dict):
        raise ProjectsFileError(1, say("prj.startWith"))
    lines = []
    if root is not None and isinstance(root, yaml.MappingNode):
        for k, v in root.value:
            if getattr(k, "value", None) == "projects" and isinstance(v, yaml.SequenceNode):
                lines = [item.start_mark.line + 1 for item in v.value]
    if "projects" not in doc:
        raise ProjectsFileError(1, say("prj.noList"))
    raw = doc.get("projects") or []
    if not isinstance(raw, list):
        raise ProjectsFileError(None, say("prj.notList"))
    good, problems = [], []
    for i, p in enumerate(raw):
        problem = _check_project(p)
        name = (p.get("name") or p.get("id")) if isinstance(p, dict) else None
        where = {"line": lines[i] if i < len(lines) else None,
                 "project": hook.redact(str(name))[:60] if name else None}
        if problem:
            problems.append(dict(where, problem=problem, hidden=True))
            continue
        p, repairs = _repair_project(p)
        for w in repairs:
            problems.append(dict(where, problem=w, hidden=False))
        warning = progress_warning(p)
        if warning:
            problems.append(dict(where, problem=warning, hidden=False))
            p = dict(p, progress="auto")
        src = p.get("progress_source")
        if src is not None and str(src).strip().lower() not in PROGRESS_SOURCES:
            problems.append(dict(where, hidden=False, problem=say("prj.badSource", value=hook.redact(str(src))[:20])))
            p = {k: v for k, v in p.items() if k != "progress_source"}
        good.append(p)
    out = dict(doc)
    out["projects"] = good
    return out, problems


def project_map_from(doc):
    return [{"id": p.get("id"), "folders": [str(f) for f in p.get("folders") or []]}
            for p in doc.get("projects") or [] if isinstance(p, dict) and p.get("id")]


def write_project_map(doc, data_dir=None):
    data_dir = Path(data_dir or config.DATA_DIR)
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "project-map.json"
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"projects": project_map_from(doc)}, f, indent=1)
    os.replace(tmp, path)
    return path


def auto_hints(home=None, data_dir=None, extra_folders=()):
    """Hints for a new user with no data/scanner-hints.yaml: every folder under the scan
    roots that carries a project marker becomes one project (id from the folder name), and so
    does each of extra_folders (folders without a marker the person chose in setup, M7 Step 8)."""
    found = candidate_folders(home, data_dir)
    return {"projects": add_folder_hints([], sorted(found.items()) + [(f, []) for f in extra_folders])}


def card_name(folder):
    """A card's name read from its folder's name (Step 8 part C): dashes and underscores become
    spaces, and a name typed all in small letters gets a capital on each word ("meia-xicara"
    gives "Meia Xicara", "cafe_clube" gives "Cafe Clube"). A name with capitals of its own
    ("Café Clube", "BlueFern") keeps them; accents always stay."""
    raw = Path(folder).name
    name = " ".join(re.sub(r"[-_]+", " ", raw).split())
    if not name:
        return raw
    if name == name.lower():
        name = " ".join(w[:1].upper() + w[1:] for w in name.split())
    return name


# Letters that carry no separate accent mark, so NFKD cannot split them: spelled out by hand
# (sharp s, ae, oe, slashed o, stroked d, l and h, thorn, eth, dotless i), never dropped.
PLAIN_LETTERS = str.maketrans({
    "ß": "ss", "ẞ": "ss", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe",
    "ø": "o", "Ø": "o", "đ": "d", "Đ": "d", "ł": "l", "Ł": "l",
    "ħ": "h", "Ħ": "h", "þ": "th", "Þ": "th", "ð": "d", "Ð": "d",
    "ı": "i"})


def plain_slug(v):
    """Small plain letters and digits joined by dashes, accents dropped cleanly (Step 8 part C):
    "Café Clube" gives "cafe-clube", "Smørrebrød" "smorrebrod"; "" when nothing is left. The one
    rule for ids made from names (teams.slug) and from folder names (add_folder_hints), and for
    the name lookup of report --once."""
    s = unicodedata.normalize("NFKD", str(v or "").translate(PLAIN_LETTERS))
    s = s.encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def add_folder_hints(hints, folders):
    """hints (a list of project hints) plus one hint per (folder, markers) pair whose folder no
    hint names yet; ids come from the folder names and never repeat one already used."""
    out = list(hints)
    used = {h.get("id") for h in out}
    taken = {str(f) for h in out for f in h.get("folders") or []}
    for folder, marks in folders:
        folder = str(folder)
        if folder in taken:
            continue
        taken.add(folder)
        base = plain_slug(Path(folder).name) or "project"
        pid, n = base, 1
        while pid in used:
            n += 1
            pid = "%s-%d" % (base, n)
        used.add(pid)
        out.append({"id": pid, "name": card_name(folder), "folders": [folder],
                    "phase_files": [m for m in marks if m.endswith(".md") and m != "CLAUDE.md"]})
    return out


def write_draft(data_dir=None, home=None, claude_projects=None, hints_path=None, extra_folders=()):
    """Write projects.yaml when absent, else projects.draft.yaml. Refresh project-map.json
    from the live projects.yaml. extra_folders: folders without a project marker that the
    person chose in setup; each becomes a project too. Returns (path_written, warnings)."""
    data_dir = Path(data_dir or config.DATA_DIR)
    hints_path = Path(hints_path or (data_dir / "scanner-hints.yaml"))
    if hints_path.exists():
        with open(hints_path, "r", encoding="utf-8") as f:
            hints = yaml.safe_load(f) or {}
        if extra_folders:
            hints["projects"] = add_folder_hints(hints.get("projects") or [], [(f, []) for f in extra_folders])
    else:
        hints = auto_hints(home, data_dir, extra_folders)
    doc, warnings = build_draft(hints, home=home, claude_projects=claude_projects, data_dir=data_dir)
    live = data_dir / "projects.yaml"
    target = live if not live.exists() else data_dir / "projects.draft.yaml"
    data_dir.mkdir(parents=True, exist_ok=True)
    text = HEADER.format(date=dt.date.today().isoformat()) + dump_yaml(doc)
    tmp = target.with_suffix(".yaml.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, target)
    write_project_map(load_projects(live), data_dir)
    return target, warnings


def main(argv):
    target, warnings = write_draft()
    print("wrote", target)
    for w in warnings:
        print("warning:", w)


if __name__ == "__main__":
    main(sys.argv[1:])
