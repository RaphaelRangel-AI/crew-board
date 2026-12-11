"""Paths and constants. Every path can be overridden by an environment variable so
tests can point the code at temp folders and never touch real data.

Per-install settings live in data/local-settings.json (never shipped, data/ is
gitignored). Keys, all optional:
    "leftovers":  folder where replaced files are MOVED (default
                  data/leftovers). The COS_LEFTOVERS environment variable wins over it.
    "snapshots":  folder where tools/snapshot.py keeps the whole-project copies (default
                  Safety/<this project's folder name>/snapshots under the home folder). The
                  COS_SNAPSHOTS environment variable wins over it.
    "scan_roots": folders whose subfolders are checked for projects (default the
                  Desktop and the home folder). A root ending in "/*" (or "\\*") also adds
                  each of its subfolders as a root. "~" means the home folder.
    "skip_dirs":  extra folder names the project scanner never enters.
    "planner":    true turns the planner (Claude summaries) on. Setup asks; default off.
    "report":     true turns the daily report (M7 Step 3f) on. Default off: the report
                  sends the new lines of each project's plan and log files to Claude, so it
                  runs only after a yes here, and only while "planner" is true as well.
    "report_haiku_cap", "report_sonnet_cap": report runs a day for the one-liners
                  (Haiku, default 24) and the full report (Sonnet, default 6); a whole
                  number from 0 to 100.
    "python":     the pythonw.exe that setup ran with; the start scripts use it.
"""

import datetime as dt
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("COS_HOME", str(Path.home())))

DATA_DIR = Path(os.environ.get("COS_DATA_DIR", str(ROOT / "data")))
CLAUDE_PROJECTS = Path(os.environ.get("COS_CLAUDE_PROJECTS", str(HOME / ".claude" / "projects")))

ACTIVITY_FILE = DATA_DIR / "activity.jsonl"
PROJECTS_FILE = DATA_DIR / "projects.yaml"
PROJECTS_DRAFT_FILE = DATA_DIR / "projects.draft.yaml"
PROJECT_MAP_FILE = DATA_DIR / "project-map.json"
HINTS_FILE = DATA_DIR / "scanner-hints.yaml"
BACKFILL_STATE_FILE = DATA_DIR / "backfill-state.json"
BOARD_FILE = DATA_DIR / "board.json"
LOCAL_SETTINGS_NAME = "local-settings.json"
# One team file per project (M7): data/teams/<project-id>.json. See docs/TEAM-MAP-SPEC.md.
TEAMS_DIR = DATA_DIR / "teams"
# The last unit test run, written by tests/run_unit.py (the runner, never a test). The
# team validator looks up "test" output items in it.
TEST_RUN_FILE = DATA_DIR / "test-runs" / "last-unit.json"

HOST = "127.0.0.1"
PORT = int(os.environ.get("COS_PORT", "8765"))
# Port, pid and token of the running server. Kept inside data/ (the app writes nowhere
# else at runtime); the launcher's lock file sits next to it.
SERVER_INFO_FILE = Path(os.environ.get("COS_INFO_FILE") or (DATA_DIR / "cos-board.json"))

QUIET_TIMER_S = 600
STALE_S = 1800
# A session or sub-agent file untouched this long is treated as finished by the backfill,
# so its last open turn is emitted.
IDLE_CLOSE_S = 600
BACKFILL_MAX_BYTES_PER_PASS = 50 * 1024 * 1024
TEXT_CAP = 300


_SETTINGS_CACHE = {}


def local_settings(data_dir=None):
    """data/local-settings.json as a dict, or {} when it is missing or broken.
    Re-read whenever the file changes, so an edit needs no restart."""
    path = Path(data_dir or DATA_DIR) / LOCAL_SETTINGS_NAME
    try:
        st = path.stat()
    except OSError:
        return {}
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key in _SETTINGS_CACHE:
        return dict(_SETTINGS_CACHE[key])
    try:
        with open(path, "rb") as f:
            d = json.loads(f.read().decode("utf-8-sig"))
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    _SETTINGS_CACHE.clear()
    _SETTINGS_CACHE[key] = d
    return dict(d)


def skip_dirs(data_dir=None):
    """Extra folder names the project scanner never enters ("skip_dirs"), lower case."""
    raw = local_settings(data_dir).get("skip_dirs")
    if not isinstance(raw, list):
        return set()
    return {str(x).strip().lower() for x in raw if isinstance(x, str) and x.strip()}


def planner_enabled(data_dir=None):
    """The "planner" setting. It is on only when setup saved a yes (or the user wrote
    "planner": true): without that answer the app never calls Claude."""
    return local_settings(data_dir).get("planner") is True


SUMMARY_HOUR_DEFAULT = "06:00"


def parse_hour(text):
    """A 24-hour time typed by a person ("6", "06", "6:00", "06:00", "18:30") as "HH:MM", or None
    when it is not one (M7 Step 8.4)."""
    t = str(text or "").strip()
    hh, sep, mm = t.partition(":")
    if not sep:
        mm = "00"
    digits = set("0123456789")                     # ASCII only: str.isdigit takes other scripts too
    if not (hh and set(hh) <= digits and mm and set(mm) <= digits and 1 <= len(hh) <= 2 and len(mm) == 2):
        return None
    h, m = int(hh), int(mm)
    if h > 23 or m > 59:
        return None
    return "%02d:%02d" % (h, m)


def summary_hour(data_dir=None):
    """The hour of the summary ("summary_hour" in data/local-settings.json, M7 Step 8.4) as "HH:MM";
    the default 06:00 when it is missing or not a time."""
    return parse_hour(local_settings(data_dir).get("summary_hour")) or SUMMARY_HOUR_DEFAULT


# M7 Step 9b: what the board calls its owner. Setup asks it once ("What should the board call you?") and
# writes data/owner.json; a run of setup again keeps it. Never a name written in the code: with none
# saved the page says "you".
OWNER_FILE_NAME = "owner.json"
OWNER_MAX = 40


def clean_owner_name(text):
    """A name as the board shows it: spaces tidied, at most OWNER_MAX characters, or None when it is
    empty, too long, holds a control character or looks like an email address (never stored)."""
    t = " ".join(str(text or "").split())
    if not t or len(t) > OWNER_MAX or "@" in t or any(ord(c) < 32 or ord(c) == 127 for c in t):
        return None
    return t


def owner_name(data_dir=None):
    """The saved owner name from data/owner.json ({"name": ...}), or None when there is none."""
    try:
        with open(Path(data_dir or DATA_DIR) / OWNER_FILE_NAME, "rb") as f:
            d = json.loads(f.read().decode("utf-8-sig"))
    except (OSError, ValueError):
        return None
    name = d.get("name") if isinstance(d, dict) else None
    return clean_owner_name(name) if isinstance(name, str) else None


def save_owner_name(name, data_dir=None):
    """Write data/owner.json with the name (atomic). Returns the name saved, or None when it is not
    one (nothing written then)."""
    name = clean_owner_name(name)
    if name is None:
        return None
    folder = Path(data_dir or DATA_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / OWNER_FILE_NAME
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"name": name}, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)
    return name


def account_name():
    """The first word of this computer account's display name (Windows: the full name the account
    shows), else of its login name; None when neither is known or it looks like an email address."""
    full = None
    if os.name == "nt":
        try:
            import ctypes
            size = ctypes.c_ulong(0)
            fn = ctypes.windll.secur32.GetUserNameExW
            fn(3, None, ctypes.byref(size))                     # 3: NameDisplay, the account's full name
            if size.value:
                buf = ctypes.create_unicode_buffer(size.value + 1)
                if fn(3, buf, ctypes.byref(size)):
                    full = buf.value
        except Exception:
            full = None
    if not clean_owner_name(full):
        try:
            import getpass
            full = getpass.getuser()
        except Exception:
            full = None
    name = clean_owner_name(full)
    return clean_owner_name(name.split(" ")[0]) if name else None


def slot_start(now_epoch, hour):
    """The latest moment at the chosen hour ("HH:MM", local time) that is not after now_epoch: the
    summary and the planner's day run are due once after it."""
    h, m = (int(x) for x in hour.split(":"))
    now = dt.datetime.fromtimestamp(now_epoch)
    at = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if at > now:
        at -= dt.timedelta(days=1)
    return at


def report_enabled(data_dir=None):
    """The daily report (server/report.py). Off unless "report": true: it sends plan and log
    lines of each project to Claude, so a copy of the board never does that without a yes.
    It calls Claude like the planner, so "planner": true is needed too."""
    s = local_settings(data_dir)
    return s.get("planner") is True and s.get("report") is True


REPORT_CAP_MAX = 100


def report_cap(key, default, data_dir=None):
    """A daily cap of the report ("report_haiku_cap" or "report_sonnet_cap"): a whole number
    from 0 to REPORT_CAP_MAX, else the default."""
    v = local_settings(data_dir).get(key)
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= REPORT_CAP_MAX:
        return default
    return v


def pythonw(data_dir=None):
    """The pythonw.exe that setup recorded ("python"), when it still exists, else None."""
    raw = local_settings(data_dir).get("python")
    if isinstance(raw, str) and raw.strip() and Path(raw.strip()).is_file():
        return Path(raw.strip())
    return None


def _expand(raw, home):
    raw = os.path.expandvars(str(raw).strip())
    if raw == "~" or raw.startswith("~/") or raw.startswith("~\\"):
        raw = str(home) + raw[1:]
    p = Path(raw)
    return p if p.is_absolute() else Path(home) / p


def leftovers_dir():
    """Where replaced files are MOVED (never deleted): COS_LEFTOVERS, else the
    "leftovers" key of data/local-settings.json, else data/leftovers."""
    env = os.environ.get("COS_LEFTOVERS")
    if env:
        return Path(env)
    v = local_settings().get("leftovers")
    if isinstance(v, str) and v.strip():
        return _expand(v, HOME)
    return Path(DATA_DIR) / "leftovers"


def snapshots_dir():
    """Where tools/snapshot.py keeps the whole-project copies (M7 Step 8.3.0): COS_SNAPSHOTS,
    else the "snapshots" key of data/local-settings.json, else
    Safety/<this project's folder name>/snapshots under the home folder."""
    env = os.environ.get("COS_SNAPSHOTS")
    if env:
        return Path(env)
    v = local_settings().get("snapshots")
    if isinstance(v, str) and v.strip():
        return _expand(v, HOME)
    return Path(HOME) / "Safety" / ROOT.name / "snapshots"


def scan_roots(home=None, data_dir=None):
    """The folders whose subfolders the project scanner looks at (only existence checks,
    nothing is opened). Default: the Desktop (also the one in OneDrive, which OneDrive names
    in the Windows language, so "Área de Trabalho" on a Portuguese Windows) and the home folder."""
    home = Path(home or HOME)
    raw = local_settings(data_dir).get("scan_roots")
    if not isinstance(raw, list) or not raw:
        synced = [home / "OneDrive" / name for name in ("Desktop", "Área de Trabalho")]
        return [home / "Desktop"] + [p for p in synced if p.is_dir()] + [home]
    roots = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            continue
        text = item.strip()
        expand_children = text.endswith("\\*") or text.endswith("/*")
        base = _expand(text[:-2] if expand_children else text, home)
        if base not in roots:
            roots.append(base)
        if expand_children:
            try:
                kids = sorted(p for p in base.iterdir() if p.is_dir())
            except OSError:
                kids = []
            for k in kids:
                if k not in roots:
                    roots.append(k)
    return roots
