"""Add or remove one block in data/schedule.yaml, for Claude or the user from a terminal.

"Put Stamp App on Tuesday morning" becomes:
    python -m server.schedule_edit add --project stamp-app --day tuesday --when morning
"Remove Stamp App from Tuesday" becomes:
    python -m server.schedule_edit remove --project stamp-app --day tuesday

Same safety rules as projects_edit: one lock (thread lock plus schedule.yaml.lock), the
new text goes to a unique temporary file and is parsed before it is used, the OLD version
is COPIED to the leftovers folder, a file that changed on disk since it was read is never
overwritten, and nothing is ever deleted. The project is matched by id or by name
(case does not matter) and must be unique. A note is written only when one is given, and
it must pass the same checks the board uses (at most 6 plain words).
"""

import datetime as dt
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

import yaml

from . import config, projects, projects_edit, schedule

HEADER = ("version: 1\n"
          "# One block per line group. Days: monday..sunday, weekdays, daily, or a date YYYY-MM-DD.\n"
          "# Times are local, 24 h. \"when\" is a shortcut: morning 09:00 to 12:00, afternoon 13:00\n"
          "# to 17:00, evening 19:00 to 22:00. Give either when, or start and end.\n"
          "blocks:\n")
_LOCK = threading.Lock()


class EditRefused(ValueError):
    """A clean refusal: nothing was written."""


def resolve_project(doc, name):
    """The one project id that matches name (id or display name, any case)."""
    want = str(name or "").strip().lower()
    hits = [p["id"] for p in doc.get("projects") or [] if isinstance(p, dict) and p.get("id")
            and (str(p["id"]).lower() == want or str(p.get("name") or "").strip().lower() == want)]
    if not hits:
        raise EditRefused("no project is called %s" % schedule._short(name))
    if len(set(hits)) > 1:
        raise EditRefused("more than one project matches %s; use its id" % schedule._short(name))
    return hits[0]


def _lock(path, tries=200, wait=0.025):
    fh = open(path.with_name(path.name + ".lock"), "a+b")
    for _ in range(tries):
        if projects_edit.hook._try_lock(fh):
            return fh
        time.sleep(wait)
    fh.close()
    raise EditRefused("schedule.yaml is busy with another save; please try again")


def _q(v):
    return '"%s"' % v


def _block_text(b, indent):
    lines = ["%s- project: %s" % (indent, b["project"]), "%s  day: %s" % (indent, b["day"])]
    if b.get("when"):
        lines.append("%s  when: %s" % (indent, b["when"]))
    else:
        lines.append("%s  start: %s" % (indent, _q(b["start"])))
        lines.append("%s  end: %s" % (indent, _q(b["end"])))
    if b.get("note"):
        lines.append("%s  note: %s" % (indent, _q(b["note"])))
    return "\n".join(lines) + "\n"


def _blocks_node(text):
    root = yaml.compose(text, Loader=projects._NoDatesLoader) if text.strip() else None
    if root is None:
        return None, None
    if not isinstance(root, yaml.MappingNode):
        raise EditRefused("schedule.yaml is not in the expected shape; fix it by hand first")
    for k, v in root.value:
        if schedule._text(k) == "blocks":
            return k, v
    return None, None


def add_text(text, block):
    if not text.strip():
        return HEADER + _block_text(block, "  ")
    key, node = _blocks_node(text)
    lines = text.splitlines(keepends=True)
    if key is None:
        return text + ("" if text.endswith("\n") else "\n") + "blocks:\n" + _block_text(block, "  ")
    if isinstance(node, yaml.ScalarNode) and node.tag == "tag:yaml.org,2002:null" or \
            isinstance(node, yaml.SequenceNode) and node.flow_style and not node.value:
        i = key.start_mark.line
        lines[i] = re.sub(r"blocks:.*", "blocks:", lines[i].rstrip("\r\n")) + "\n"
        lines.insert(i + 1, _block_text(block, "  "))
        return "".join(lines)
    if not isinstance(node, yaml.SequenceNode) or node.flow_style:
        raise EditRefused("schedule.yaml must have a blocks list written one block per group")
    first = lines[node.value[0].start_mark.line] if node.value else "  - "
    indent = re.match(r"\s*", first).group(0)
    # Insert right after the last block, before anything that follows it.
    end = node.end_mark.line if node.end_mark.column == 0 else node.end_mark.line + 1
    end = min(end, len(lines))
    if end and not lines[end - 1].endswith("\n"):
        lines[end - 1] += "\n"
    lines.insert(end, _block_text(block, indent))
    return "".join(lines)


def remove_text(text, pid, day=None):
    """(new text, how many blocks were removed)."""
    key, node = _blocks_node(text)
    if not isinstance(node, yaml.SequenceNode) or node.flow_style:
        return text, 0
    lines = text.splitlines(keepends=True)
    cut = []
    for i, item in enumerate(node.value):
        if not isinstance(item, yaml.MappingNode):
            continue
        f = {schedule._text(k): schedule._text(v) for k, v in item.value}
        if f.get("project") != pid or (day and (f.get("day") or "").lower() != day.lower()):
            continue
        start = item.start_mark.line
        if i + 1 < len(node.value):
            stop = node.value[i + 1].start_mark.line
        else:
            stop = item.end_mark.line if item.end_mark.column == 0 else item.end_mark.line + 1
        cut.append((start, stop))
    for start, stop in reversed(cut):
        del lines[start:stop]
    return "".join(lines), len(cut)


def _write(path, new_text, before, label):
    fd, tmp_name = tempfile.mkstemp(prefix=".schedule-edit-", suffix=".yaml", dir=str(path.parent))
    tmp = Path(tmp_name)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(new_text)
    copy = None
    if path.exists():
        dest_dir = projects_edit.leftovers_dir() / "schedule-yaml-versions"
        dest_dir.mkdir(parents=True, exist_ok=True)
        copy = dest_dir / ("schedule-yaml-%s-%s.yaml" % (label, dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")))
        copy.write_bytes(path.read_bytes())
    now = _stat(path)
    if now != before:
        projects_edit._park(tmp, "rejected-schedule-edit")
        raise EditRefused("schedule.yaml changed while saving; nothing was written, please try again")
    for n in range(100):
        try:
            os.replace(tmp, path)
            return copy
        except PermissionError:
            if n == 99:
                projects_edit._park(tmp, "rejected-schedule-edit")
                raise EditRefused("schedule.yaml is open in another program; nothing was written")
            time.sleep(0.02)


def _stat(path):
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def add(path, projects_path, project, day, when=None, start=None, end=None, note=None, today=None):
    """Append one block. Returns (block, copy of the old version or None)."""
    path, today = Path(path), today or dt.date.today()
    doc, _ = projects.load_projects_checked(projects_path)
    pid = resolve_project(doc, project)
    fields = {"project": pid, "day": day, "when": when, "start": start, "end": end, "note": note}
    block, problem, dropped = schedule.check_block(fields, {pid}, today)
    if problem:
        raise EditRefused(problem)
    if dropped:
        raise EditRefused("the note must be at most %d plain words, with no names, links or secrets"
                          % schedule.NOTE_WORDS)
    out = dict(block, when=when.lower() if when else None)
    with _LOCK:
        lk = _lock(path)
        try:
            before = _stat(path)
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            new_text = add_text(text, out)
            ids = [p["id"] for p in doc.get("projects") or [] if isinstance(p, dict) and p.get("id")]
            try:
                blocks, problems = schedule.parse(new_text, ids, today)
            except schedule.ScheduleError as exc:
                raise EditRefused("the change would break schedule.yaml (%s), so nothing was written" % exc.problem)
            old_blocks = []
            if text.strip():
                try:
                    old_blocks, _ = schedule.parse(text, ids, today)
                except schedule.ScheduleError:
                    old_blocks = []
            if len(blocks) != len(old_blocks) + 1:
                raise EditRefused("the new block could not be read back, so nothing was written")
            return block, _write(path, new_text, before, "before-add")
        finally:
            lk.close()


def remove(path, projects_path, project, day=None):
    """Remove the blocks of one project (on one day if given). Returns (count, copy)."""
    path = Path(path)
    doc, _ = projects.load_projects_checked(projects_path)
    pid = resolve_project(doc, project)
    with _LOCK:
        lk = _lock(path)
        try:
            if not path.exists():
                return 0, None
            before = _stat(path)
            new_text, n = remove_text(path.read_text(encoding="utf-8"), pid, day)
            if not n:
                return 0, None
            return n, _write(path, new_text, before, "before-remove")
        finally:
            lk.close()


def _arg(argv, name):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None


def main(argv):
    data = Path(_arg(argv, "--data-dir") or config.DATA_DIR)
    path, ppath = data / "schedule.yaml", data / "projects.yaml"
    try:
        if argv and argv[0] == "add":
            block, _ = add(path, ppath, _arg(argv, "--project"), _arg(argv, "--day"), when=_arg(argv, "--when"),
                           start=_arg(argv, "--start"), end=_arg(argv, "--end"), note=_arg(argv, "--note"))
            print("Added: %s on %s, %s to %s." % (block["project"], block["day"], block["start"], block["end"]))
            return 0
        if argv and argv[0] == "remove":
            n, _ = remove(path, ppath, _arg(argv, "--project"), _arg(argv, "--day"))
            print("Removed %d block%s." % (n, "" if n == 1 else "s"))
            return 0
    except (EditRefused, projects.ProjectsFileError, OSError) as exc:
        print("Not changed: %s" % exc, file=sys.stderr)
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
