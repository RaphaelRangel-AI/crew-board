"""Read and append data/activity.jsonl, and rotate it into data/archive.

The id recipe and project mapping live in hooks/cos_hook.py (stdlib only) and are loaded
from there, so the hook and the server can never drift apart.

Rotation: when activity.jsonl passes 20 MB it is MOVED to
data/archive/activity-YYYY-MM-DD-HHMMSS.jsonl (never deleted), under the same lock file the
hook uses for appends, so no line is lost; the hook's next append starts a new file.
Readers and the de-duplication look across the boundary: read_lines and existing_ids
include archives touched in the last ARCHIVE_DAYS days.
"""

import datetime as dt
import importlib.util
import json
import os
import time
from pathlib import Path

from . import config, words

_HOOK_PATH = config.ROOT / "hooks" / "cos_hook.py"
_spec = importlib.util.spec_from_file_location("cos_hook", _HOOK_PATH)
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)

make_id = hook.make_id
map_project = hook.map_project
cap = hook.cap

ROTATE_BYTES = 20 * 1024 * 1024
ARCHIVE_DAYS = 14
_ID_CACHE = {}


def archive_dir(path):
    return Path(path).parent / "archive"


def all_archives(path):
    d = archive_dir(path)
    if not d.is_dir():
        return []
    return sorted(d.glob("activity-*.jsonl"))


_NEWEST_CACHE = {}


def newest_ts(p):
    """The newest line time in an archive (its last complete line), cached. Archives are
    chosen by what is IN them, not by file dates, which a copy or a touch can change."""
    try:
        st = p.stat()
    except OSError:
        return ""
    key = (str(p), st.st_size, st.st_mtime_ns)
    if key in _NEWEST_CACHE:
        return _NEWEST_CACHE[key]
    newest = ""
    try:
        with open(p, "rb") as f:
            f.seek(max(0, st.st_size - 65536))
            for raw in f.read().split(b"\n"):
                try:
                    ts = json.loads(raw).get("ts") or ""
                except (ValueError, AttributeError):
                    continue
                if isinstance(ts, str) and ts > newest:
                    newest = ts
    except OSError:
        return ""
    _NEWEST_CACHE[key] = newest
    return newest


def archives(path, days=ARCHIVE_DAYS):
    """Archives of this log, oldest first, whose newest line is from the last `days` days."""
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    return [p for p in all_archives(path) if newest_ts(p) >= cutoff]


def rotation_problem(exc, lang="en"):
    """Plain words for the health strip when a rotation fails, in lang (Step 13e: the server's language)."""
    if isinstance(exc, FileExistsError):
        return words.w("act.logNameTaken", lang)
    return words.w("act.logUnmoved", lang, error=type(exc).__name__)


def _open_for_read(path):
    """Open a log for reading. At the instant of a rotation the file can be missing or
    briefly locked: try once more, then treat it as empty rather than failing a build."""
    for attempt in (0, 1):
        try:
            return open(path, "rb")
        except FileNotFoundError:
            return None
        except PermissionError:
            if attempt:
                return None
            time.sleep(0.05)
    return None


def iter_raw(path=None):
    """Yield every parsable line. A torn last line (a writer mid-append) is skipped."""
    path = Path(path or config.ACTIVITY_FILE)
    f = _open_for_read(path)
    if f is None:
        return
    with f:
        for raw in f:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except Exception:
                continue
            if isinstance(obj, dict) and obj.get("id"):
                yield obj


def _ids_of(p):
    """Ids of one archive file, cached by size and mtime (archives do not change)."""
    try:
        st = p.stat()
    except OSError:
        return set()
    key = (str(p), st.st_size, st.st_mtime_ns)
    hit = _ID_CACHE.get(key)
    if hit is None:
        hit = {obj["id"] for obj in iter_raw(p)}
        _ID_CACHE[key] = hit
    return hit


def existing_ids(path=None, include_archives=True):
    """Every id already logged: the current file plus EVERY archive (ids cached per
    archive), so a backfill state reset never appends a line a second time."""
    path = Path(path or config.ACTIVITY_FILE)
    ids = {obj["id"] for obj in iter_raw(path)}
    if include_archives:
        for p in all_archives(path):
            ids |= _ids_of(p)
    return ids


def line_key(obj):
    """M7 Step 4b.1 round 3 (item 1): the key a line counts once under. Every line: its id. A start
    line: its id and its time, so an old run's wake (the same id at a later time) is kept; the same
    start written twice at one time still counts once (the hook line wins)."""
    if obj.get("kind") == "agent_start":
        return (obj.get("id"), obj.get("ts") or "")
    return obj.get("id")


def read_lines(path=None, project_map=None, include_archives=True):
    """Deduped lines ordered by ts, across recent archives and the current file. On an id
    conflict the hook line wins. When a project map is given, project is recomputed so
    edits to projects.yaml apply to old lines.
    M7 Step 4b.1 round 3 (item 1): a run woken before 2026-10-30 wrote each wake's start line with
    the id of its first start (make_id(session, "agent_start", agent)) and a later time; those
    start lines are kept, one per id and time (line_key), so the run's stretches can be timed."""
    path = Path(path or config.ACTIVITY_FILE)
    by_id = {}
    sources = (archives(path) if include_archives else []) + [path]
    for src in sources:
        for obj in iter_raw(src):
            key = line_key(obj)
            prev = by_id.get(key)
            if prev is None or (prev.get("source") != "hook" and obj.get("source") == "hook"):
                by_id[key] = obj
    lines = sorted(by_id.values(), key=lambda o: o.get("ts") or "")
    if project_map is not None:
        for obj in lines:
            # Facts-only lines carry no cwd: remap from launch, else keep the stored id.
            pid = map_project(obj.get("cwd"), project_map, obj.get("launch"))
            if pid != "unassigned" or not obj.get("project"):
                obj["project"] = pid
    return lines


def append_lines(lines, path=None):
    """Append lines whose id is not in the file or a recent archive yet. Returns how many
    were written."""
    path = Path(path or config.ACTIVITY_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    seen = existing_ids(path)
    fresh = []
    for line in lines:
        if line["id"] in seen:
            continue
        seen.add(line["id"])
        fresh.append(hook.dump_line(line))
    # Small locked batches, so a hook waiting on the same lock (hook.LOCK_TRIES tries,
    # 20 ms apart) rarely has to give up. The server is patient: up to 100 tries.
    for i in range(0, len(fresh), 100):
        hook.locked_append(path, "".join(fresh[i:i + 100]), tries=100)
    return len(fresh)


def rotate_if_needed(path=None, limit=ROTATE_BYTES, tries=200, wait=0.025):
    """Move a log over `limit` bytes into data/archive. Returns the archive path or None.
    Holds the append lock while moving, so a hook never writes into a half-moved file."""
    path = Path(path or config.ACTIVITY_FILE)
    try:
        if path.stat().st_size <= limit:
            return None
    except OSError:
        return None
    d = archive_dir(path)
    d.mkdir(parents=True, exist_ok=True)      # raises FileExistsError if a FILE has that name
    with open(path.with_name(path.name + ".lock"), "a+b") as lk:
        got = False
        for _ in range(tries):
            got = hook._try_lock(lk)
            if got:
                break
            time.sleep(wait)
        if not got:
            return None
        try:
            stamp = dt.datetime.now().strftime("%Y-%m-%d-%H%M%S")
            dest = d / ("activity-%s.jsonl" % stamp)
            n = 1
            while dest.exists():
                n += 1
                dest = d / ("activity-%s-%d.jsonl" % (stamp, n))
            # Hold the lock only briefly: a hook waits only a few seconds for it and then writes
            # without it, which is how lines get lost. If a reader has the file open, give
            # up now and try again on the next tick.
            for _ in range(5):
                try:
                    os.replace(path, dest)
                    return dest
                except PermissionError:
                    time.sleep(0.02)
            return None
        finally:
            hook._unlock(lk)
