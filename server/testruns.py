"""Unit test run records and the "tests dropped" warning (M7 Step 4b).

Records (tests/run_unit.py writes them; this module only reads):
- data/test-runs/last-unit.json: the last full run (config.TEST_RUN_FILE, as before);
- data/test-runs/last-unit-partial.json: the last partial run (never read for a warning);
- data/test-runs/older/*.json: every earlier record, moved there by the runner before a new run
  writes its own (never deleted, never written over).
"The last full run" is last-unit.json; "the full run before" is the newest complete full record
in older/, by its "started" time. A record counts only when it is complete ("complete": true).

Tests dropped (2026-10-28): a test that was in an earlier complete full run and is not
in the newest complete full run is missing, unless the owner said yes to its going. Their yes is
recorded in data/test-runs/approved-drops.json (proposed; the board only reads it):
    {"approved": [{"test": "test_teams.RunRecord.test_x", "date": "2026-10-30",
                   "note": "renamed, the owner's yes in the 4b chat"}]}
A missing test that comes back clears by itself; an approved one is listed apart, never warned.
"""

import json
from pathlib import Path

RECORD = "last-unit.json"
OLDER = "older"
APPROVED = "approved-drops.json"
MAX_RECORDS = 400            # older records read at most (the newest by name)


def read(path):
    """The record as a dict, or None when it cannot be read or has no tests table."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or not isinstance(rec.get("tests"), dict):
        return None
    return rec


def _complete_full(rec):
    return isinstance(rec, dict) and rec.get("complete") is True and rec.get("full") is not False


def key(folder):
    """A cheap key that changes when a record is added, moved or rewritten."""
    folder = Path(folder)
    out = []
    for p in [folder / RECORD, folder / APPROVED] + _older_files(folder):
        try:
            st = p.stat()
            out.append((p.name, st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((p.name, None, None))
    return tuple(out)


def _older_files(folder):
    try:
        files = sorted(p for p in (Path(folder) / OLDER).glob("*.json") if p.is_file())
    except OSError:
        return []
    return files[-MAX_RECORDS:]


def full_records(folder):
    """[(path, record)] of every complete full record (last-unit.json and older/), newest
    first by "started" (then by file name)."""
    folder = Path(folder)
    out = []
    for p in [folder / RECORD] + _older_files(folder):
        rec = read(p)
        if _complete_full(rec):
            out.append((p, rec))
    out.sort(key=lambda pr: (str(pr[1].get("started") or ""), pr[0].name), reverse=True)
    return out


def last_full(folder):
    """(path, record) of the last full run, last-unit.json, whatever its state; (path, None)
    when it cannot be read."""
    p = Path(folder) / RECORD
    return p, read(p)


def previous_full(folder):
    """(path, record) of the newest complete full record in older/, or (None, None)."""
    recs = [(p, r) for p, r in full_records(folder) if p.parent.name == OLDER]
    return recs[0] if recs else (None, None)


def approved(folder):
    """{test id: entry} of the tests the owner said yes to dropping."""
    try:
        with open(Path(folder) / APPROVED, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    for item in (d.get("approved") if isinstance(d, dict) else None) or []:
        if isinstance(item, dict) and isinstance(item.get("test"), str) and item["test"].strip():
            out[item["test"].strip()] = {k: item.get(k) for k in ("test", "date", "note") if k in item}
    return out


def test_file(test_id, root=None):
    """tests/test_teams.py for "test_teams.RunRecord.test_x"; None for an id with no module.
    root, the project folder: when given, the pointer is kept only when that file is there, so
    a copy without the tests folder never names a file it does not have."""
    mod = str(test_id or "").split(".", 1)[0]
    if not mod:
        return None
    rel = "tests/%s.py" % mod
    if root is not None:
        try:
            if not (Path(root) / rel).is_file():
                return None
        except OSError:
            return None
    return rel


def dropped(folder, root=None):
    """The "tests dropped" facts, or None when nothing is missing (or fewer than two complete
    full runs are recorded). {"from": tests in the full run before the newest, "to": tests in the
    newest, "missing": [test ids], "approved": [test ids missing with the owner's yes],
    "since": the full run before's start, "at": the newest run's end, "run": the newest run's
    start, "files": the test files of the missing tests (with root, the project folder, only the
    files that are there; see test_file)}."""
    recs = full_records(folder)
    if len(recs) < 2:
        return None
    newest = recs[0][1]
    before = recs[1][1]
    now_names = set(newest["tests"])
    known = set()
    for _, rec in recs[1:]:
        known |= set(rec["tests"])
    gone = sorted(known - now_names)
    yes = approved(folder)
    missing = [t for t in gone if t not in yes]
    if not missing:
        return None
    files = []
    for t in missing:
        f = test_file(t, root)
        if f and f not in files:
            files.append(f)
    return {"from": len(before["tests"]), "to": len(newest["tests"]), "missing": missing,
            "approved": [t for t in gone if t in yes], "since": before.get("started"),
            "at": newest.get("finished") or newest.get("started"), "run": newest.get("started"),
            "files": files}
