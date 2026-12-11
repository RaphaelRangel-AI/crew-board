"""Small, careful edits to data/projects.yaml that keep the user's comments and layout.

Only simple top-level keys of one project are set (next_step, progress, progress_source,
progress_note, status, deadline; and, only for the project starter before "go", name and folders).
Safety, in order:
- one lock for the whole edit: a thread lock in this process plus a lock file
  (projects.yaml.lock) for other processes;
- the live file is never moved or deleted: the new text goes to a unique temporary file,
  the OLD version is COPIED to the leftovers folder, then a single os.replace swaps it in;
- if projects.yaml changed on disk since it was read, nothing is written and a plain
  message says so;
- the result is re-read and checked before it replaces the live file.
Inline comments on a replaced line (key: value  # comment) are kept.
"""

import datetime as dt
import json
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path

from . import activity, config, projects
from .words import Said             # Step 13e: a refusal the board shows carries its word list key

hook = activity.hook
EDITABLE = {"next_step", "progress", "progress_source", "progress_note", "status", "deadline"}
_LOCK = threading.Lock()


class EditRefused(ValueError):
    """A clean refusal: nothing was written."""


def leftovers_dir():
    """data/leftovers by default; see config.leftovers_dir for the settings."""
    return config.leftovers_dir()


def _yaml_value(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        # A JSON list of strings is a valid YAML flow list (M7 Step 5b: a project's folders).
        return json.dumps([str(x) for x in v], ensure_ascii=True)
    # A JSON string is a valid YAML double-quoted scalar; ASCII escapes keep it safe.
    return json.dumps(str(v), ensure_ascii=True)


def _comment_of(rest):
    """The inline comment after a YAML value ("  # ..."), or "" if there is none."""
    quote = None
    for i, ch in enumerate(rest):
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "\"'" and (i == 0 or rest[i - 1] in " :"):
            quote = ch
        elif ch == "#" and (i == 0 or rest[i - 1] in " \t"):
            return "  " + rest[i:].strip()
    return ""


def _items(lines):
    """[(start, end, item_indent, key_indent, id)] for each item of the projects: list.
    The id may sit on the dash line or on any later key line of the item."""
    try:
        top = next(i for i, l in enumerate(lines) if re.match(r"^projects:\s*(#.*)?$", l))
    except StopIteration:
        return []
    items, cur = [], None
    item_indent = None
    i = top + 1
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        indent = len(line) - len(line.lstrip())
        if item_indent is None:
            if not stripped.startswith("-"):
                break
            item_indent = indent
        if indent < item_indent or (indent == item_indent and not stripped.startswith("-")):
            break                                   # the next top-level key: list ended
        if indent == item_indent and stripped.startswith("-"):
            if cur:
                items.append(cur)
            after = stripped[1:]
            key_indent = indent + 1 + (len(after) - len(after.lstrip()))
            cur = [i, None, item_indent, key_indent, None]
            m = re.match(r"^-\s+id:\s*['\"]?([^'\"#\s]+)", stripped)
            if m:
                cur[4] = m.group(1)
        elif cur and cur[4] is None and indent == cur[3]:
            m = re.match(r"^id:\s*['\"]?([^'\"#\s]+)", stripped)
            if m:
                cur[4] = m.group(1)
        i += 1
    if cur:
        items.append(cur)
    out = []
    for n, it in enumerate(items):
        end = items[n + 1][0] if n + 1 < len(items) else i
        out.append((it[0], end, it[2], it[3], it[4]))
    return out


def _apply(text, pid, fields):
    lines = text.split("\n")
    block = next((it for it in _items(lines) if it[4] == pid), None)
    if block is None:
        raise EditRefused(Said("pe.notInYaml", id=pid))
    start, end, item_indent, ind, _ = block
    pad = " " * ind
    for key, value in fields.items():
        val = _yaml_value(value)
        found = None
        for i in range(start, end):
            line = lines[i]
            body = line[ind:] if i != start else line[item_indent:].lstrip("-").lstrip()
            prefix_ok = (i == start) or line.startswith(pad) and not line[ind:ind + 1].isspace()
            if prefix_ok and re.match(r"^%s:(\s|$)" % re.escape(key), body):
                found = i
                break
        if found is not None:
            line = lines[found]
            m = re.match(r"^(\s*-?\s*%s:)(.*)$" % re.escape(key), line)
            head, rest = m.group(1), m.group(2)
            new_line = "%s %s%s" % (head, val, _comment_of(rest.strip()))
            # A folded or multi-line value that followed the key goes with it.
            j = found + 1
            while j < end and lines[j].strip() and (len(lines[j]) - len(lines[j].lstrip())) > ind \
                    and not lines[j].strip().startswith("#"):
                j += 1
            lines[found:j] = [new_line]
            end -= (j - found - 1)
        else:
            at = start + 1
            for i in range(start, end):
                if re.search(r"(^|\s|-)name:", lines[i]) and (i == start or lines[i].startswith(pad)):
                    at = i + 1
                    break
            lines.insert(at, "%s%s: %s" % (pad, key, val))
            end += 1
    return "\n".join(lines)


def _file_lock(path, tries=200, wait=0.025):
    """Cross-process lock on <projects.yaml>.lock, released by closing the handle."""
    fh = open(path.with_name(path.name + ".lock"), "a+b")
    for _ in range(tries):
        if hook._try_lock(fh):
            return fh
        time.sleep(wait)
    fh.close()
    raise EditRefused(Said("pe.busy"))


def _stat(path):
    st = path.stat()
    return (st.st_mtime_ns, st.st_size)


def set_fields(path, pid, fields, stamp_note=""):
    """Set keys of one project. Returns the path of the COPY of the old version.
    Raises EditRefused (nothing written) when it cannot be done safely."""
    bad = set(fields) - EDITABLE
    if bad:
        raise EditRefused(Said("pe.cannotEdit", fields=", ".join(sorted(bad))))
    return _set_fields(path, pid, fields, stamp_note)


# M7 Step 5b (the project starter): before "go" the person may rename the project, or give it the
# folder they first said no to. Only these two keys, only through tools/starter.py, with the same
# safety as set_fields. A folder is only ever added to a project that has none.
STARTER_EDITABLE = {"name", "folders"}


def set_starter_fields(path, pid, fields):
    """Set the name and/or the folders of a project the starter added. Returns the path of the COPY
    of the old version. Raises EditRefused (nothing written) when it cannot be done safely."""
    bad = set(fields) - STARTER_EDITABLE
    if bad:
        raise EditRefused(Said("pe.cannotEdit", fields=", ".join(sorted(bad))))
    if "name" in fields and not (isinstance(fields["name"], str) and fields["name"].strip()):
        raise EditRefused(Said("pe.needsName"))
    if "folders" in fields:
        if not (isinstance(fields["folders"], list) and all(isinstance(f, str) and f for f in fields["folders"])):
            raise EditRefused(Said("pe.foldersList"))
        try:
            doc, _ = projects.load_projects_checked(Path(path))
        except (projects.ProjectsFileError, OSError) as exc:
            raise EditRefused(Said("pe.fixFirstChanged", error=exc))
        have = next((p for p in doc.get("projects") or [] if p.get("id") == pid), None)
        if have is not None and have.get("folders"):
            raise EditRefused(Said("pe.hasFolder", id=pid))
    return _set_fields(path, pid, fields, "starter")


def _set_fields(path, pid, fields, stamp_note=""):
    path = Path(path)
    with _LOCK:
        lk = _file_lock(path)
        try:
            if not path.exists():
                raise EditRefused(Said("pe.missing"))
            before = _stat(path)
            text = path.read_text(encoding="utf-8")
            new_text = _apply(text, pid, fields)
            fd, tmp_name = tempfile.mkstemp(prefix=".projects-edit-", suffix=".yaml", dir=str(path.parent))
            tmp = Path(tmp_name)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(new_text)
            try:
                doc, _ = projects.load_projects_checked(tmp)
            except projects.ProjectsFileError as exc:
                _park(tmp, "rejected-edit")
                raise EditRefused(Said("pe.wouldBreak", error=exc))
            if not any(p.get("id") == pid for p in doc.get("projects") or []):
                _park(tmp, "rejected-edit")
                raise EditRefused(Said("pe.wouldHide", id=pid))
            copy = _copy_old(path, "projects-yaml" + (("-" + stamp_note) if stamp_note else ""))
            if _stat(path) != before:
                _park(tmp, "rejected-edit")
                raise EditRefused(Said("pe.changedWhileSaving"))
            _replace(tmp, path)
            return copy
        finally:
            lk.close()


# M7 Step 5b (the project starter): a new project is added at the end of the projects: list,
# with the same safety as set_fields. A missing projects.yaml is started from this text.
NEW_FILE = """# Your projects. The board shows one card per project.
version: 1
defaults:
  stale_after_days: 14
projects: []
candidates: []
"""
NEW_KEYS = ("id", "name", "tag", "folders", "phase", "next_step")


def _add_text(text, entry):
    """projects.yaml text with entry added as the last item of the projects: list."""
    import yaml
    lines = text.split("\n")
    top = next((i for i, l in enumerate(lines) if re.match(r"^projects:\s*(\[\s*\])?\s*(#.*)?$", l)), None)
    if top is None:
        raise EditRefused(Said("pe.noList"))
    m = re.match(r"^projects:\s*\[\s*\]\s*(#.*)?$", lines[top])
    if m:
        lines[top] = "projects:" + (("  " + m.group(1)) if m.group(1) else "")
    items = _items(lines)
    indent = items[0][2] if items else 0
    block = yaml.safe_dump([entry], sort_keys=False, allow_unicode=False, default_flow_style=False, width=1000)
    new = [(" " * indent) + ln for ln in block.rstrip("\n").split("\n")]
    at = top + 1
    if items:
        at = items[-1][1]
        while at > items[-1][0] + 1 and not lines[at - 1].strip():
            at -= 1                        # keep blank lines after the new item, not before it
    lines[at:at] = new
    return "\n".join(lines)


def add_project(path, entry):
    """Add one project (a dict with NEW_KEYS only, "id" and "name" required) at the end of the
    projects: list. Returns the path of the COPY of the old version (None when the file was new).
    Raises EditRefused (nothing written) when the id is taken or the result would not load."""
    bad = set(entry) - set(NEW_KEYS)
    if bad:
        raise EditRefused(Said("pe.cannotSet", fields=", ".join(sorted(bad))))
    pid = entry.get("id")
    if not isinstance(pid, str) or not pid.strip() or not entry.get("name"):
        raise EditRefused(Said("pe.needsIdName"))
    path = Path(path)
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        lk = _file_lock(path)
        try:
            fresh = not path.exists()
            before = None if fresh else _stat(path)
            text = NEW_FILE if fresh else path.read_text(encoding="utf-8")
            if not fresh:
                try:
                    doc, _ = projects.load_projects_checked(path)
                except projects.ProjectsFileError as exc:
                    raise EditRefused(Said("pe.fixFirstAdded", error=exc))
                if any(p.get("id") == pid for p in doc.get("projects") or []):
                    raise EditRefused(Said("pe.already", id=pid))
            new_text = _add_text(text, entry)
            fd, tmp_name = tempfile.mkstemp(prefix=".projects-edit-", suffix=".yaml", dir=str(path.parent))
            tmp = Path(tmp_name)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(new_text)
            try:
                doc, _ = projects.load_projects_checked(tmp)
            except projects.ProjectsFileError as exc:
                _park(tmp, "rejected-edit")
                raise EditRefused(Said("pe.wouldBreak", error=exc))
            if not any(p.get("id") == pid for p in doc.get("projects") or []):
                _park(tmp, "rejected-edit")
                raise EditRefused(Said("pe.wouldNotShow"))
            copy = None
            if not fresh:
                copy = _copy_old(path, "projects-yaml-new-project")
                if _stat(path) != before:
                    _park(tmp, "rejected-edit")
                    raise EditRefused(Said("pe.changedWhileSaving"))
            _replace(tmp, path)
            return copy
        finally:
            lk.close()


def _replace(tmp, path, tries=100, wait=0.02):
    """os.replace with a short retry: on Windows a reader holding the file open for a
    moment makes the swap fail with PermissionError. The live file is never absent."""
    for n in range(tries):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if n == tries - 1:
                _park(tmp, "rejected-edit")
                raise EditRefused(Said("pe.openElsewhere"))
            time.sleep(wait)


def _copy_old(path, label):
    dest_dir = leftovers_dir() / "projects-yaml-versions"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = dest_dir / ("%s-%s.yaml" % (label, stamp))
    shutil.copy2(str(path), str(dest))
    return dest


def _park(path, label):
    """Move a temporary or rejected file into the leftovers folder. Never deletes."""
    dest_dir = leftovers_dir() / "projects-yaml-versions"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = dest_dir / ("%s-%s%s" % (label, stamp, Path(path).suffix or ".yaml"))
    shutil.move(str(path), str(dest))
    return dest
