"""Print the last full unit test run, the full run before it, and the tests missing from the
last one (M7 Step 4b). Read only: it never changes or moves a file.

Usage:
    python tools/test_runs.py

The last full run is data/test-runs/last-unit.json; the full run before it is the newest
complete full record in data/test-runs/older/ (tests/run_unit.py moves each record there
before a new run writes its own). COS_DATA_DIR moves data/. Exit code 0 when no test is
missing, 1 when one is (or when the last full run is not complete).
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import config, testruns  # noqa: E402  (needs ROOT on sys.path first)


def describe(path, rec):
    if rec is None:
        return "%s: cannot be read" % path.as_posix()
    state = "complete" if rec.get("complete") is True else "NOT complete (a run is going, or one stopped halfway)"
    return "%s: started %s, %s, %d tests, %s" % (
        path.as_posix(), rec.get("started") or "at an unknown time", state, len(rec.get("tests") or {}),
        "passed" if rec.get("passed") else "not passed")


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    folder = Path(config.TEST_RUN_FILE).parent
    path, rec = testruns.last_full(folder)
    print("Last full run: " + (describe(path, rec) if path.exists() else "none recorded"))
    ppath, prec = testruns.previous_full(folder)
    print("Full run before: " + (describe(ppath, prec) if ppath else "none recorded"))
    drop = testruns.dropped(folder)
    if drop:
        print("Tests missing (%d to %d): %s" % (drop["from"], drop["to"], ", ".join(drop["missing"])))
    else:
        print("Tests missing: none")
    if drop and drop["approved"]:
        print("Missing with the owner's yes: " + ", ".join(drop["approved"]))
    return 1 if drop or not (rec and rec.get("complete") is True) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
