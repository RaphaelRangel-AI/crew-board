"""Crew Board local server (standard library, plus PyYAML).

Routes: GET / (the board page, plus /words.js, /lang.js, /app.js, /fullmap.js, /design.js and
/style.css; /words.js holds the page language's words, Step 13a), GET /events
(server-sent events), GET /api/board, GET /api/activity (facts only), GET /api/prefs, GET /api/version;
POST /api/rescan, /api/accept, /api/plan, /api/prefs, /api/report ({"project": id}: the
Refresh report button, M7 Step 3f) and /api/design (the design view's Save team, M7 Step 8.3: the
drawing is written into the project's team file, server/design.py).
Nothing here writes data/schedule.yaml.

Security:
- Binds 127.0.0.1 only.
- Every request must carry Host 127.0.0.1:<port> or localhost:<port> (blocks DNS
  rebinding from a web page); anything else gets 403.
- Every POST needs the X-COS-Token header. The token is random per start and written to
  data\\cos-board.json for local tools, and is put into the page the server sends.

The hook never talks to the server. A watcher thread tails data/activity.jsonl once per
second instead, so a dead or stale server can never slow Claude Code down.

Usage:  python -m server.main [--port N]
"""

import datetime as dt_mod
import json
import os
import re
import secrets
import socket
import sys

sys.dont_write_bytecode = True        # never leave __pycache__ folders behind

import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import activity, agents_live, backfill, config, plans, projects, projects_edit
from . import hookcheck
from . import teams as teams_mod
from . import teamlive
from . import bgruns, livestate, runhistory, testruns
from . import halts
from . import asks
from . import placing
from . import design as design_mod
from . import room
from . import stepchart
from . import replay as replay_mod
from . import schedule as schedule_mod
from . import starter as starter_mod
from . import summary as summary_mod
from . import words as words_mod
from .words import Said
from .version import code_version
from . import board as board_mod
from . import planner as planner_mod
from . import report as report_mod
from . import roster as roster_mod

TAIL_INTERVAL_S = 1.0
SNAPSHOT_MAX_BYTES = 8 * 1024 * 1024    # a bigger board-cache.json is not trusted
SNAPSHOT_KEYS = ("projects", "timeline", "live", "health", "generated_at", "today")
COLD_MAX_S = 600                        # the snapshot is never served longer than this
SERVER_VERSION = code_version()    # fixed at start: what this process is running


def with_code(board):
    """M7 Step 12 part B round 8: the board as sent to the page, with the code version this server runs
    ("code_version"), so an open page that loaded older code reloads itself once when the board restarts on new
    code (page/app.js checkCode). Push: it rides the board's own pushed updates; never stored (a copy)."""
    return dict(board, code_version=SERVER_VERSION) if isinstance(board, dict) else board

WINDOW_S = 2 * 3600 + 600        # live overlay keeps this much of the log
FULL_REBUILD_MIN_S = 1.0         # background rebuilds at most this often (or 2x build time)
BOARD_REFRESH_S = 15
SSE_POLL_S = 0.5
SSE_HEARTBEAT_S = 20
PAGE_DIR = config.ROOT / "page"
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/index.html": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          # The word engine (Step 13a); its words come from /words.js, served before it.
          "/lang.js": ("lang.js", "text/javascript; charset=utf-8"),
          # The full map window of a project's team (M7 Step 3c).
          "/fullmap.js": ("fullmap.js", "text/javascript; charset=utf-8"),
          # The design view, a team drawn before anything runs (M7 Step 8.3).
          "/design.js": ("design.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"),
          # The Crew Board icons and the app manifest (M7 Step 3f; the install is Step 6).
          "/favicon.svg": ("favicon.svg", "image/svg+xml"),
          "/favicon.ico": ("favicon.ico", "image/x-icon"),
          "/favicon-48.png": ("favicon-48.png", "image/png"),
          "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
          "/icon-192.png": ("icon-192.png", "image/png"),
          "/icon-512.png": ("icon-512.png", "image/png"),
          "/icon-maskable-512.png": ("icon-maskable-512.png", "image/png"),
          "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json")}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'none'")
# The saved page theme (data/ui-prefs.json). No key means "follow the system".
THEMES = ("light", "dark")
# A project id that may name a team file (data/teams/<id>.json): no path parts.
TEAM_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
# The full map's folded sets, remembered per project the way the theme is (M7 Step 3c):
# "folds" in data/ui-prefs.json is {project id: [set key, ...]}, a set key being
# "<parent agent>:<role>". Nothing is folded unless the person folded it.
FOLD_KEY = re.compile(r"[a-z][a-z0-9-]{0,59}:[^\x00-\x1f\x7f]{1,60}")
FOLDS_PER_PROJECT = 60
FOLD_PROJECTS = 60
# A team file is checked again at least this often, so evidence that went missing (a moved
# file, a lost commit) shows up even when no file the check reads has changed.
TEAM_RECHECK_S = 60


def clean_folds(v):
    """The saved folds that still have the allowed shape, {project id: [set keys]}; anything
    else is dropped (a hand edit cannot put other text in the page)."""
    if not isinstance(v, dict):
        return {}
    out = {}
    for pid, keys in v.items():
        if not (isinstance(pid, str) and len(pid) <= 80 and TEAM_ID.fullmatch(pid)):
            continue
        if not isinstance(keys, list):
            continue
        good = sorted({k for k in keys if isinstance(k, str) and FOLD_KEY.fullmatch(k)})[:FOLDS_PER_PROJECT]
        if good:
            out[pid] = good
        if len(out) >= FOLD_PROJECTS:
            break
    return out


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class State:
    def __init__(self, data_dir, claude_projects=None, home=None, git=True,
                 planner_command=None, planner_quiet_s=None, planner_interval_s=None,
                 live_stale_s=1800, refresh_s=None, rotate_bytes=None,
                 report_command=None):
        rotate_bytes = rotate_bytes or activity.ROTATE_BYTES
        # M7 Step 3c round 2 (R6): every read-change-write of data/ui-prefs.json under one lock.
        self._prefs_lock = threading.RLock()
        self._prefs_n = 0
        self.data_dir = Path(data_dir)
        self.claude_projects = claude_projects
        self.home = home
        self.git = git
        self.board_lock = threading.Lock()
        self.live_stale_s = live_stale_s
        self.refresh_s = refresh_s or BOARD_REFRESH_S
        self._board_cache = None
        self._last_good_doc = None
        self.projects_problems = []
        self.schedule = schedule_mod.Store(self.data_dir / "schedule.yaml")
        self.planner = planner_mod.Planner(
            self.data_dir, self.board, command=planner_command,
            quiet_s=planner_quiet_s if planner_quiet_s is not None else planner_mod.QUIET_S,
            min_interval_s=planner_interval_s if planner_interval_s is not None else planner_mod.MIN_INTERVAL_S)
        # M7 Step 8.4: the summary at the chosen hour (server/summary.py), facts only, planner on or off.
        self.summary = summary_mod.Summary(self.data_dir, self.board)
        # The daily report (M7 Step 3f). Tests give a fake command; the planner's fake is
        # used when only that one is given, so a test never reaches the real CLI.
        self.reporter = report_mod.Reporter(self.data_dir, self.board, self.project_doc, lines_fn=self._lines,
                                            command=report_command or planner_command)
        # Step 13e: the language of the latest page load (Accept-Language), in memory only; the reporter
        # writes each run in the server's language.
        self._seen_lang = None
        self.reporter.lang_fn = self.server_lang
        self.plan_history_path = self.data_dir / "progress-history.json"
        # M7 Step 4b: every run and chat, kept past the 2 hour live window (server/runhistory.py).
        # The full build merges what it read into it and saves data/run-history.json when it
        # changed; requests merge it with the last 2 hours of lines they already hold.
        self.history_path = self.data_dir / runhistory.NAME
        self._history = None
        self._history_text = None
        self._history_lock = threading.Lock()
        self._tests_cache = None
        self._roster_cache = None
        # Team files (M7): pid -> (key, view). See _team_view. _team_version counts the
        # times a check gave another result than before; the live stream key carries it.
        self._team_cache = {}
        self._team_version = 0
        self._team_lock = threading.Lock()
        self.clock = time.time            # tests put a fake clock here
        self.token = secrets.token_hex(16)
        self.lock = threading.Lock()
        self.hook_last_seen = None
        self.backfill_last_run = None
        self.backfill_last_error = None
        self.tail_offset = 0
        self.tail_identity = None
        self.tail_lines_seen = 0
        self.stop_event = threading.Event()
        # Lines of the last 2 hours, kept from the tail, for the live overlay (by id).
        self.window = {}
        # M7 Step 5b round 3: chats the starter linked to a project (server/starter.links), read on
        # the board's side, cached by data/starter.json's time; and the engine the board received for
        # each linked chat, from the last full build ({session: model id}); Step 10d round 4b: and each
        # project's own folder from its records (NOW.md's folder when projects.yaml gives none).
        self._links_cache = (None, {}, {}, set(), {})
        self._chat_engines = {}
        # M7 Step 8.1: each chat's project by its id file, a remembered placement, then the folder
        # name (server/placing.py). The resolver keeps each chat's folder between builds; the
        # placements are read with each build, and a broken file shows the tray's error line.
        self.resolver = placing.Resolver(claude_projects or config.CLAUDE_PROJECTS, home or config.HOME)
        # M7 Step 10c: a quiet run's transcript tail, read for a usage limit or a sign-out (server/halts.py)
        self.halt_peek = halts.Peek(self.resolver.claude_projects, self.resolver._launch_names)
        # M7 Step 12 part B (#13): the command a permission prompt waits on, read in memory only (server/asks.py)
        self.ask_reader = asks.Reader(self.resolver.claude_projects, self.resolver._launch_names, home or config.HOME)
        self._placements = placing.empty()
        self._placements_error = False
        self._place_lock = threading.Lock()
        self._rebuilding = False
        self.build_seconds = 0.0
        self.rotate_bytes = rotate_bytes
        # Cold start: the last good board snapshot is shown at once while the first full
        # build runs in the background (heavy logs take seconds).
        self.snapshot_path = self.data_dir / "board-cache.json"
        self._cold = True
        self._warming = False
        self._warm_failed = None
        self._cold_since = None
        self.rotation_error = None

    @property
    def activity_path(self):
        return self.data_dir / "activity.jsonl"

    def _lines(self):
        """The facts log with projects mapped (the report's activity facts)."""
        return self._linked(activity.read_lines(self.activity_path, projects.project_map_from(self.project_doc())))

    def _starter_links(self):
        """(links, chat roles) from data/starter.json: {session: [(since, project)]} and {project:
        session}. Read again only when the file changed."""
        m = starter_mod.mtime(self.data_dir)
        if getattr(self, "_links_cache", (None,))[0] != m or not hasattr(self, "_links_cache"):
            doc = starter_mod.load(self.data_dir)
            self._links_cache = (m, starter_mod.links(doc), starter_mod.chat_roles(doc), starter_mod.made_teams(doc),
                                 starter_mod.project_folders(doc))
        return self._links_cache[1], self._links_cache[2]

    def _made_teams(self):
        """The board projects whose small team file the starter wrote (server/starter.made_teams), read
        with the links (M7 Step 5b round 6)."""
        self._starter_links()
        return self._links_cache[3]

    def _starter_folders(self):
        """{project id: folder} of the starter's records (server/starter.project_folders), read with the links:
        where NOW.md is for a project projects.yaml gives no folder (M7 Step 10d round 4b, note 3)."""
        if getattr(self, "data_dir", None) is None:
            return {}
        self._starter_links()
        return self._links_cache[4]

    def _linked(self, lines, copy=False):
        """Each chat's project by its id file, a remembered placement, then the folder name (M7 Step
        8.1, server/placing.py); then the lines of a chat the starter linked to a project count on that
        project from the link on (M7 Step 5b round 3, item 5: a board-side link, the hook is not
        changed)."""
        lines = self._placed(lines, copy=copy)
        return starter_mod.link_lines(lines, self._starter_links()[0], copy=copy)

    def _board_ids(self):
        doc = self._last_good_doc or {}
        return [p.get("id") for p in doc.get("projects") or [] if isinstance(p, dict) and p.get("id")]

    def _board_folders(self):
        """{project id: [its own folders]} from projects.yaml, so the deepest match wins (placing)."""
        doc = self._last_good_doc or {}
        return {p["id"]: [str(f) for f in p.get("folders") or [] if f] for p in doc.get("projects") or []
                if isinstance(p, dict) and p.get("id")}

    def _read_placements(self):
        """data/placements.json; a broken file reads as empty and sets the tray's error line."""
        try:
            self._placements = placing.load(self.data_dir, strict=True)
            self._placements_error = False
        except placing.PlacementsError:
            self._placements = placing.empty()
            self._placements_error = True
        return self._placements

    def _placed(self, lines, copy=False):
        if getattr(self, "resolver", None) is None or getattr(self, "data_dir", None) is None:
            return lines
        try:
            return self.resolver.resolve(lines, self._board_ids(), self._read_placements(), copy=copy,
                                         folders=self._board_folders())
        except Exception:
            # Never a broken board: the lines keep the project the folder name gave them.
            self._placements_error = True
            return lines

    def _unplaced(self, lines):
        """The board's "unplaced" part: {chats: [...], error: bool, quiet_days} (placing.unplaced); the page
        ages a row out on the same whole-day count."""
        if getattr(self, "resolver", None) is None:
            return {"chats": [], "error": False, "quiet_days": placing.QUIET_DAYS}
        try:
            chats = placing.unplaced(lines, self.resolver, self._placements, self.resolver.home)
        except Exception:
            return {"chats": [], "error": True, "quiet_days": placing.QUIET_DAYS}
        return {"chats": chats, "error": bool(self._placements_error), "quiet_days": placing.QUIET_DAYS}

    @staticmethod
    def _unplaced_live(part, window, sessions, now):
        """The tray from the last full build, fresh to the second: a chat the last 2 hours placed
        leaves, the others get their newest time and "active" (running now), and a chat quiet for
        placing.QUIET_DAYS leaves."""
        placed, last = set(), {}
        for ln in window:
            s = ln.get("session")
            if ln.get("project") not in (None, "unassigned"):
                placed.add(s)
            ts = ln.get("ts") if isinstance(ln.get("ts"), str) else ""
            if ts > last.get(s, ""):
                last[s] = ts
        cutoff = placing.utc_now(now - dt_mod.timedelta(days=placing.QUIET_DAYS))
        chats = []
        for c in part.get("chats") or []:
            s = c.get("session")
            if s in placed:
                continue
            c = dict(c, last=max(c.get("last") or "", last.get(s, "")),
                     active=(sessions.get(s) or {}).get("state") == "running")
            if c["last"] >= cutoff:
                chats.append(c)
        chats.sort(key=lambda c: c["last"], reverse=True)
        return dict(part, chats=chats)

    def _with_ids(self, data, doc):
        """Each card with own_id (True when one of its folders holds an id file naming it; left out
        when none of its folders is there) and placed_folders (its remembered folders)."""
        if getattr(self, "resolver", None) is None:
            return data
        by_id = {p.get("id"): p for p in doc.get("projects") or [] if isinstance(p, dict)}
        for c in data.get("projects") or []:
            folders = [f for f in (by_id.get(c.get("id")) or {}).get("folders") or [] if os.path.isdir(str(f))]
            pid = str(c.get("id") or "").lower()
            if folders:
                c["own_id"] = any(str(placing.read_id(f) or "").lower() == pid for f in folders)
            c["placed_folders"] = placing.placed_on_card(self._placements, c.get("id"), self.resolver.home)
        return data

    def place(self, req):
        """Place a chat, leave it out, undo that, forget a remembered folder or bring it back (the
        tray and the project panel, M7 Step 8.1). Writes data/placements.json only."""
        if not isinstance(req, dict):
            raise ValueError(Said("srv.notJson"))
        action = req.get("action")
        if action not in ("place", "leave", "undo", "forget", "restore"):
            raise ValueError(Said("srv.placeAction"))
        with self._place_lock:
            try:
                doc = placing.load(self.data_dir, strict=True)
            except placing.PlacementsError:
                return {"ok": False, "error": Said("srv.placementsUnread")}
            now = placing.utc_now()
            if action in ("forget", "restore"):
                fid = req.get("id")
                if not (isinstance(fid, str) and re.fullmatch(r"[0-9a-f]{12}", fid)):
                    raise ValueError(Said("srv.folderId"))
                if action == "forget":
                    gone = [e for e in doc["folders"] if placing.folder_id(e["folder"]) == fid]
                    if not gone:
                        return {"ok": False, "error": Said("srv.folderNotRemembered")}
                    doc["folders"] = [e for e in doc["folders"] if placing.folder_id(e["folder"]) != fid]
                    doc["forgotten"].extend(dict(e, forgotten_at=now) for e in gone)
                else:
                    back = [e for e in doc["forgotten"] if placing.folder_id(e["folder"]) == fid]
                    if not back:
                        return {"ok": False, "error": Said("srv.folderNotForgotten")}
                    e = back[-1]
                    doc["forgotten"].remove(e)
                    if not any(placing.folder_id(x["folder"]) == fid for x in doc["folders"]):
                        doc["folders"].append({k: v for k, v in e.items() if k != "forgotten_at"})
                placing.save(doc, self.data_dir)
                return {"ok": True}
            sid = req.get("session")
            if not (isinstance(sid, str) and placing.SESSION.fullmatch(sid)):
                raise ValueError(Said("srv.sessionId"))
            if action == "undo":
                doc["chats"].pop(sid, None)
                doc["folders"] = [e for e in doc["folders"] if e.get("by_session") != sid]
                placing.save(doc, self.data_dir)
                return {"ok": True}
            info = self.resolver.chats.get(sid)
            if info is None:
                return {"ok": False, "error": Said("srv.chatNotOnBoard")}
            if action == "leave":
                doc["chats"][sid] = {"left_out": True, "at": now}
                placing.save(doc, self.data_dir)
                return {"ok": True}
            pid = req.get("project")
            ids = {str(p).lower(): p for p in self._board_ids()}
            if not (isinstance(pid, str) and pid.lower() in ids):
                raise ValueError(Said("srv.projectOnBoard"))
            pid = ids[pid.lower()]
            folder = info.get("folder")
            reason = "gone" if not folder or not os.path.isdir(folder) else placing.shared_kind(folder, self.resolver.home)
            if reason:
                doc["chats"][sid] = {"project": pid, "placed_at": now}
            else:
                doc["chats"].pop(sid, None)
                fid = placing.folder_id(folder)
                doc["folders"] = [e for e in doc["folders"] if placing.folder_id(e["folder"]) != fid]
                doc["folders"].append({"folder": folder, "project": pid, "placed_at": now, "by_session": sid})
            placing.save(doc, self.data_dir)
            return {"ok": True, "scope": "chat" if reason else "folder", "reason": reason, "project": pid}

    def project_doc(self):
        """The usable projects. A broken file keeps the last good version on screen; a bad
        project is skipped on its own. Problems go to self.projects_problems for the page."""
        path = self.data_dir / "projects.yaml"
        if not path.exists():
            # Treated like a broken file: keep showing the last good version.
            kept = self._last_good_doc is not None
            self.projects_problems = [{"line": None, "project": None, "kind": "file",
                                       "problem": words_mod.say("srv.yamlMissing"),
                                       "showing_last_good": kept}]
            return self._last_good_doc or {"projects": []}
        try:
            doc, problems = projects.load_projects_checked(path)
        except projects.ProjectsFileError as exc:
            kept = self._last_good_doc is not None
            self.projects_problems = [{"line": exc.line, "project": None, "problem": exc.problem,
                                       "kind": "file", "showing_last_good": kept}]
            return self._last_good_doc or {"projects": []}
        except (OSError, UnicodeDecodeError) as exc:
            self.projects_problems = [{"line": None, "project": None, "kind": "file",
                                       "problem": words_mod.say("srv.fileUnopened", error=type(exc).__name__),
                                       "showing_last_good": self._last_good_doc is not None}]
            return self._last_good_doc or {"projects": []}
        for p in problems:
            p["kind"] = "project"
        self.projects_problems = problems
        self._last_good_doc = doc
        return doc

    def tail_once(self):
        """Read new complete lines since the last call and note the newest hook line."""
        p = self.activity_path
        try:
            st = p.stat()
            with open(p, "rb") as f:
                first = f.read(4096)
        except OSError:
            return 0
        head = first.split(b"\n", 1)[0] if b"\n" in first else b""
        size = st.st_size
        # Rotation or rewrite: judged by file identity (file id plus the first line),
        # not only by size, so a larger or same-size replacement is also re-read.
        identity = (st.st_ino, st.st_dev, head)
        if identity != self.tail_identity or size < self.tail_offset:
            self.tail_offset = 0
            self.tail_identity = identity
            # The window is kept: after our own rotation the last 2 hours still matter. It is
            # pruned by time and de-duplicated by id, so a replaced file does no harm.
        if size == self.tail_offset:
            return 0
        with open(p, "rb") as f:
            f.seek(self.tail_offset)
            chunk = f.read(size - self.tail_offset)
        cut = chunk.rfind(b"\n")
        if cut < 0:
            return 0
        n = 0
        for raw in chunk[: cut + 1].splitlines():
            try:
                obj = json.loads(raw)
            except Exception:
                continue
            n += 1
            if not isinstance(obj, dict):
                continue
            if obj.get("source") == "hook" and agents_live.parse_ts(obj.get("ts")):
                if not self.hook_last_seen or obj["ts"] > self.hook_last_seen:
                    self.hook_last_seen = obj["ts"]
            self._window_add(obj)
        self.tail_offset += cut + 1
        self.tail_lines_seen += n
        self._window_prune()
        return n

    def _window_add(self, obj):
        """Keep lines of the last 2 hours (plus a margin) for the live overlay. Hook lines
        win over backfill lines with the same id, like activity.read_lines."""
        t = agents_live.parse_ts(obj.get("ts"))
        if t is None or not obj.get("id"):
            return
        if (agents_live.now_utc() - t).total_seconds() > WINDOW_S:
            return
        prev = self.window.get(obj["id"])
        if prev is None or (prev.get("source") != "hook" and obj.get("source") == "hook"):
            self.window[obj["id"]] = obj

    def _window_prune(self):
        now = agents_live.now_utc()
        old = [k for k, v in self.window.items()
               if (now - agents_live.parse_ts(v.get("ts"))).total_seconds() > WINDOW_S]
        for k in old:
            self.window.pop(k, None)

    def tick(self):
        """One step of the tail loop: read new lines, rotate the log when it is too big."""
        self.tail_once()
        try:
            if activity.rotate_if_needed(self.activity_path, self.rotate_bytes):
                self.tail_once()
            self.rotation_error = None
        except Exception as exc:
            self.rotation_error = activity.rotation_problem(exc, self.server_lang())

    def tail_loop(self):
        while not self.stop_event.wait(TAIL_INTERVAL_S):
            try:
                self.tick()
            except Exception:
                pass

    def _yaml_mtime(self):
        try:
            return (self.data_dir / "projects.yaml").stat().st_mtime
        except OSError:
            return None

    def _plan_mtime(self):
        try:
            return self.planner.path.stat().st_mtime
        except OSError:
            return None

    def _hard_key(self):
        """Changes that need a full rebuild right away: projects.yaml, planner, a new log, a new
        summary (M7 Step 8.4)."""
        return (self.tail_identity, self._yaml_mtime(), self._plan_mtime(), self.planner.last_error,
                self.schedule.mtime(), dt_mod.date.today(), starter_mod.mtime(self.data_dir),
                placing.mtime(self.data_dir), summary_mod.mtime(self.data_dir), self.server_lang())

    def board_key(self):
        """For the live stream: changes on a new line, a rebuild, a file change, or the
        clock tick (live states and day buckets depend on the clock). Team files are checked
        again here when they, the test run record or projects.yaml changed, or a minute has
        passed; the key moves only when a check gives another result, so a saved team file
        shows at once and an unchanged one never pushes an update."""
        built = self._board_cache["built_at"] if self._board_cache else None
        self._refresh_teams()
        # M7 Step 8.7: a new line from the run wrapper (start, count, end) pushes at once (the team version
        # stays the key's last item)
        return (self.tail_lines_seen, built, self._hard_key(), int(time.time() // self.refresh_s),
                self.reporter.key(), self._mtime_ns(Path(bgruns.path(self.data_dir))), self._team_version)

    # ---- team files (M7): data/teams/<project-id>.json, checked by server/teams.py
    @property
    def test_run_path(self):
        return self.data_dir / "test-runs" / "last-unit.json"

    @staticmethod
    def _mtime_ns(path):
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return None

    def _refresh_teams(self):
        """Check again the team file of every project whose check is due (see _team_view)."""
        doc = self._board_cache["doc"] if self._board_cache else None
        if not doc:
            return
        lang = self.server_lang()
        for p in doc.get("projects") or []:
            if isinstance(p, dict):
                self._team_view(p.get("id"), doc, lang)

    def _team_view(self, pid, doc, lang=None):
        """The team file of one project as the board shows it (teams.board_view), or None
        when the project has no team file. Checking a file runs git for each commit item
        (about 90 ms each) and looks up files and tests, so the result is kept until the
        team file, the test run record or projects.yaml changes, or the minute changes
        (TEAM_RECHECK_S), not redone on every tick."""
        if not isinstance(pid, str) or not TEAM_ID.fullmatch(pid):
            return None
        path = self.data_dir / "teams" / (pid + ".json")
        with self._team_lock:
            try:
                st = path.stat()
            except OSError:
                if self._team_cache.pop(pid, None) is not None:
                    self._team_version += 1
                return None
            # Step 13 round 6: the check's words are in the server's language (lang: read once by the caller,
            # else here), so a switch checks again
            lang = lang or self.server_lang()
            key = (st.st_mtime_ns, st.st_size, self._mtime_ns(self.test_run_path),
                   self._mtime_ns(self.data_dir / "projects.yaml"), int(self.clock() // TEAM_RECHECK_S), lang)
            hit = self._team_cache.get(pid)
            if hit and hit[0] == key:
                return hit[1]
            with words_mod.speaking(lang):
                view = teams_mod.board_view(path, projects_doc=doc, test_run_file=self.test_run_path)
            if hit is None or hit[1] != view:
                self._team_version += 1
            self._team_cache[pid] = (key, view)
            return view

    def _with_teams(self, cards, doc, plan=None):
        """Cards with "team" added for each project that has a team file; the others are
        left exactly as they are. With plan (the board's planner part), planner_held is set
        again here, because a project's facts include its team file (planner.held_back)."""
        out = []
        # (a State made without a data folder, as some tests do, has no starter links)
        has_data = getattr(self, "data_dir", None) is not None
        roles = self._starter_links()[1] if has_data else {}
        made = self._made_teams() if has_data else set()
        engines = getattr(self, "_chat_engines", None) or {}
        for c in cards:
            view = raw = self._team_view(c.get("id"), doc)
            if view is not None and c.get("id") in roles:
                # M7 Step 5b round 3 (item 6): the planning chat's box shows the engine the board
                # received for that chat, or none; never the team file's stand-in.
                view = starter_mod.with_chat_engine(view, engines.get(roles[c["id"]]) if roles[c["id"]] else None)
            if view is not None and view.get("ok") and c.get("id") in made:
                # M7 Step 5b round 6: the starter wrote this small team file for a board project that had
                # none. The planner leaves it out of its signature until it has milestones or a plan_file
                # (planner.fact_signature); the drawer keeps the project's own agents beside its boxes.
                view = dict(view, made_by_starter=True)
            # M7 Step 9b: the step chart per phase for the drawer (server/stepchart.py), worked out from the
            # checked team view before the engine and starter marks are added
            c2 = dict(c, team=view, step_charts=stepchart.charts(c.get("id"), raw)) if view is not None else c
            # M7 Step 4b.2 (item E): the bar counts the plan's steps when the team file is sound
            c2 = board_mod.team_progress(c2, view)
            if plan is not None:
                c2 = dict(c2, planner_held=planner_mod.held_back(c2, plan))
            out.append(c2)
        return out

    @staticmethod
    def _with_live_team(cards, sessions, history=None, now=None, tests=None, doc=None, own_folders=None):
        """Cards with "team_live" added for each sound team file (M7 Step 4a,
        server/teamlive.py): its roles matched to the project's live runs, every chat of the
        project on the one map, and the step mismatch flags. M7 Step 4b: with the run history
        (each project's own runs and chats), the clock, and the "tests dropped" facts, which go
        to a project whose team file names a test or whose folder holds this board's tests."""
        by_pid = {}
        for s in sessions.values():
            by_pid.setdefault(str(s.get("project") or "").lower(), []).append(s)
        hist_by = None
        if history is not None:
            hist_by = {}
            for part in ("runs", "chats"):
                for k, v in (history.get(part) or {}).items():
                    pid = str(v.get("project") or "").lower()
                    hist_by.setdefault(pid, {"runs": {}, "chats": {}})[part][k] = v
        folders = {p.get("id"): p.get("folders") or [] for p in (doc or {}).get("projects") or [] if isinstance(p, dict)}
        out = []
        for c in cards:
            t = c.get("team")
            if isinstance(t, dict) and t.get("ok"):
                pid = str(c.get("id") or "").lower()
                h = (hist_by.get(pid) or {"runs": {}, "chats": {}}) if hist_by is not None else None
                tt = tests if tests and (_names_tests(t) or _holds_board(folders.get(c.get("id")))) else None
                # M7 Step 10d: the facts of the project's NOW.md for the round summary's "What you do" (read
                # with this rebuild, no timer of its own; None when it has none), in the folder tools/now.py
                # writes it to: the first folder in projects.yaml, else the starter's record (own_folders)
                fs = [f for f in folders.get(c.get("id")) or [] if isinstance(f, str) and f.strip()]
                home = fs[0] if fs else (own_folders or {}).get(c.get("id"))
                nf = room.now_facts(home, c.get("id")) if home else None
                c = dict(c, team_live=teamlive.feed(t, by_pid.get(pid, []), history=h, now=now, tests=tt, now_md=nf))
            out.append(c)
        return out

    def _roster(self):
        if self._roster_cache is None or time.time() - self._roster_cache[0] > 60:
            self._roster_cache = (time.time(), roster_mod.Roster(self.home))
        return self._roster_cache[1]

    def _errors_mtime(self):
        try:
            return (self.data_dir / "hook-errors.log").stat().st_mtime
        except OSError:
            return None

    def _planner_status(self):
        """The planner status, with the plain reason when the user has not turned it on."""
        st = self.planner.status()
        if not st.get("connected") and not st.get("last_error") and not config.planner_enabled(self.data_dir):
            st = dict(st, reason=words_mod.say("srv.plannerOffReason"))
        return st

    def _full_build(self):
        """The whole board from the whole log. Can take seconds on a big log, so it runs
        at most every few seconds and, after the first time, in the background. Step 13e: its words are
        in the server's language, in whichever thread it runs."""
        with words_mod.speaking(self.server_lang()):
            return self._build_whole()

    def _build_whole(self):
        t0 = time.monotonic()
        seen = self.tail_lines_seen
        hard = self._hard_key()
        tick = int(time.time() // self.refresh_s)
        doc = self.project_doc()
        pmap = projects.project_map_from(doc)
        lines = self._linked(activity.read_lines(self.activity_path, pmap))
        unplaced = self._unplaced(lines)
        self._chat_engines = starter_mod.chat_engines(lines, self._starter_links()[1].values())
        ids = [p["id"] for p in doc.get("projects") or [] if isinstance(p, dict) and p.get("id")]
        sched = self.schedule.read(ids, dt_mod.date.today())
        data = board_mod.build(doc, lines, self._roster(), git=self.git, schedule=sched, health={
            "hook_last_seen": self.hook_last_seen,
            "backfill_last_run": self.backfill_last_run,
            "backfill_last_error": self.backfill_last_error,
            "projects_yaml_error": self.projects_problems,
        }, planner=self._planner_status(), stale_s=self.live_stale_s,
            hook_errors_mtime=self._errors_mtime(), starter=starter_mod.load(self.data_dir))
        data["unplaced"] = unplaced
        data["summary"] = self.summary.status()        # M7 Step 8.4: "While you were away:"
        self._with_ids(data, doc)
        try:
            history = plans.load(self.plan_history_path)
            if plans.apply(data["projects"], history):
                plans.save(self.plan_history_path, history)
        except OSError:
            pass
        runs = self._update_history(lines)
        self.build_seconds = time.monotonic() - t0
        self._save_snapshot(data)
        return {"data": data, "doc": doc, "hard": hard, "seen": seen, "tick": tick,
                "built_at": time.monotonic(), "history": runs}

    def _update_history(self, lines):
        """The run history (M7 Step 4b) with the facts of the whole log joined in, saved to
        data/run-history.json when it changed (atomic; never drops a record)."""
        try:
            fresh = runhistory.build(lines)
        except Exception:
            fresh = {"runs": {}, "chats": {}}
        with self._history_lock:
            if self._history is None:
                self._history = runhistory.load(self.history_path)
                self._history_text = runhistory.dump(self._history)
            self._history = runhistory.merge(self._history, fresh)
            self._history_text = runhistory.save(self.history_path, self._history, self._history_text)
            return self._history

    def replay(self, pid):
        """M7 Step 8.2: the steps of one project to replay (server/replay.py), read only, on demand (the
        page asks once when Replay opens; nothing polls). The history the board holds (or, before the
        first build, data/run-history.json read without moving it), joined with the last 2 hours of
        lines as the board does; nothing is written. None: no such project. {"error": ...}: the
        history could not be read."""
        doc = self._last_good_doc or self.project_doc()
        proj = next((p for p in doc.get("projects") or [] if isinstance(p, dict) and p.get("id") == pid), None)
        if proj is None:
            return None
        view = self._team_view(pid, doc)
        if not view or not view.get("ok"):
            return {"project": pid, "team": False, "steps": []}
        with self._history_lock:
            hist = self._history
        if hist is None:
            hist, ok = replay_mod.read_saved(self.history_path)
            if not ok:
                return {"error": Said("srv.historyUnread")}
        with self.board_lock:
            window = list(self.window.values())
        try:
            hist = runhistory.merge(hist, runhistory.build_live(self._linked(window, copy=True)), live=True)
        except Exception:
            pass
        lessons = replay_mod.lessons_of(replay_mod.read_log(proj, view))
        return {"project": pid, "team": True, "steps": replay_mod.build(hist, pid, view, lessons)}

    def save_design(self, req):
        """M7 Step 8.3: Save team on the design view. The drawing in req ({"project", "boxes", "base"})
        is written into data/teams/<project>.json by server/design.py, checked with the validator's
        rules first; nothing else of the file changes and no role is ever erased. A role that has ever
        run stays on the map whatever the drawing leaves out (_roles_that_ran). Answers (status, body);
        a refusal's body also says "stale" (the team changed) or "ask" (what the save would do to the
        roles that leave the drawing: it waits for a yes). The board notices the new file by itself
        (board_key) and pushes it to the open page."""
        pid = req.get("project") if isinstance(req, dict) else None
        if not (isinstance(pid, str) and len(pid) <= 80 and TEAM_ID.fullmatch(pid)):
            return 400, {"ok": False, "error": Said("srv.projectId")}
        doc = self._last_good_doc or self.project_doc()
        if not any(isinstance(p, dict) and p.get("id") == pid for p in doc.get("projects") or []):
            return 404, {"ok": False, "error": Said("srv.noSuchProject")}
        try:
            return 200, design_mod.save(self.data_dir / "teams" / (pid + ".json"), req, projects_doc=doc,
                                        test_run_file=self.test_run_path,
                                        ran=lambda agents, phases: self._roles_that_ran(pid, agents, phases))
        except design_mod.Refused as exc:
            return exc.status, dict({"ok": False, "error": exc.words, "errors": exc.errors}, **exc.more)

    def _roles_that_ran(self, pid, agents, phases):
        """M7 Step 8.3 round 2 ("keep it on the map"): the names of the team's roles that have work on the
        map: every role a run of the project is matched to, finished or running now (the history the
        board holds joined with the live window, matched as the Replay matches it, server/replay.py),
        and the supervisor's role when the project has a chat (its main session is that box). Read
        only. Raises design.Refused when the history cannot be read: nothing is saved then."""
        with self._history_lock:
            hist = self._history
        if hist is None:
            hist, ok = replay_mod.read_saved(self.history_path)
            if not ok:
                raise design_mod.Refused(503, Said("srv.designNoHistory"))
        with self.board_lock:
            window = list(self.window.values())
        try:
            hist = runhistory.merge(hist, runhistory.build_live(self._linked(window, copy=True)), live=True)
        except Exception:
            pass
        mine = runhistory.for_project(hist, pid)
        steps = [s for s in (teamlive.step_id(ph) for ph in phases) if s]
        out = set()
        for rec in mine["runs"].values():
            if isinstance(rec, dict):
                role = teamlive.match_run(rec, agents, steps)[0]
                if role:
                    out.add(role)
        if mine["chats"]:
            sup = teamlive.planned_supervisor([a for a in agents if isinstance(a, dict)])
            if sup:
                out.add(sup)
        return out

    def _tests_dropped(self):
        """server/testruns.dropped for data/test-runs, read again only when a record changed."""
        folder = self.data_dir / "test-runs"
        try:
            key = testruns.key(folder)
            if self._tests_cache and self._tests_cache[0] == key:
                return self._tests_cache[1]
            val = testruns.dropped(folder)
        except Exception:
            return None
        self._tests_cache = (key, val)
        return val

    def _save_snapshot(self, data):
        """data/board-cache.json: the last good board (facts only, as served). Step 13e: with the
        language its words were built in (snapshot_lang), so a cold start never shows the other one."""
        try:
            tmp = self.snapshot_path.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="ascii") as f:
                json.dump(dict(data, snapshot_written_at=_now(), snapshot_lang=words_mod.spoken()), f,
                          ensure_ascii=True)
            os.replace(tmp, self.snapshot_path)
        except (OSError, TypeError, ValueError):
            pass

    def _load_snapshot(self):
        """The saved board, only if it is small enough and has the expected shape; a
        corrupt or oversized file means a fresh build instead."""
        try:
            if self.snapshot_path.stat().st_size > SNAPSHOT_MAX_BYTES:
                return None
            with open(self.snapshot_path, "r", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return None
        if not isinstance(d, dict) or any(k not in d for k in SNAPSHOT_KEYS):
            return None
        if not isinstance(d["projects"], list) or not isinstance(d["timeline"], dict):
            return None
        return d

    def _warm(self):
        """First full build in the background on a cold start."""
        try:
            self.tail_once()
            cache = self._full_build()
            with self.board_lock:
                self._board_cache = cache
        except Exception as exc:
            # Not swallowed: the next request builds directly and the page says why.
            with words_mod.speaking(self.server_lang()):        # kept: said again in health (N1)
                self._warm_failed = words_mod.Kept("srv.firstBuildFailed", error=type(exc).__name__)
        finally:
            self._warming = False

    def _background_build(self, delay=0.0):
        try:
            if delay > 0 and self.stop_event.wait(delay):
                return                       # the server is stopping
            cache = self._full_build()
            with self.board_lock:
                self._board_cache = cache
        except Exception:
            pass
        finally:
            self._rebuilding = False

    def board(self):
        """The board, fast. A full rebuild happens right away only when projects.yaml, the
        planner or the log file itself changed. New log lines and the clock trigger a
        rebuild in the background, at most every max(1 s, 2 x the last build time) (a rebuild
        that comes too soon is delayed, not skipped); in the
        meantime the live part is recomputed from the last 2 hours of lines (cheap), so a
        request never waits behind a slow rebuild. Step 13e: in the server's language at each call, so an
        open live stream follows a switch made in another tab."""
        with words_mod.speaking(self.server_lang()):
            return self._board_now()

    def _board_now(self):
        if self._cold and self._board_cache is None and self._warm_failed is None:
            if self._cold_since is None:
                self._cold_since = time.monotonic()
            snap = self._load_snapshot() if time.monotonic() - self._cold_since < COLD_MAX_S else None
            # Step 13e: a snapshot built in the other language is skipped (one with none is English).
            if snap is not None and snap.pop("snapshot_lang", "en") != words_mod.spoken():
                snap = None
            if snap is not None:
                if not self._warming:
                    self._warming = True
                    threading.Thread(target=self._warm, daemon=True).start()
                # The saved board is shown at once, but never its old live sessions: the
                # live panel waits for the fresh build. Team files are read fresh.
                doc = self._last_good_doc or self.project_doc()
                snap.pop("unplaced", None)          # M7 Step 8.1: no tray until the list is read
                return self.reporter.attach(dict(snap, updating=True, projects=self._with_teams(
                    snap["projects"], doc, snap.get("planner") or {}), live={
                    "projects": [], "sessions": [], "stale_after_s": self.live_stale_s,
                    "hook": {"state": "starting", "last_seen": None, "errors": False}}))
        self._cold = False
        if self.tail_identity is None:
            self.tail_once()                 # first call: read the log once for the window
        with self.board_lock:
            cache = self._board_cache
            if cache is None or cache["hard"] != self._hard_key():
                cache = self._board_cache = self._full_build()
            else:
                stale = (self.tail_lines_seen != cache["seen"]
                         or int(time.time() // self.refresh_s) != cache["tick"])
                cap = max(FULL_REBUILD_MIN_S, 2 * self.build_seconds)
                if stale and not self._rebuilding:
                    # Too soon after the last build: the rebuild is put off until the cap has
                    # passed, not dropped, so the last line of a burst still reaches the page.
                    wait = cap - (time.monotonic() - cache["built_at"])
                    self._rebuilding = True
                    threading.Thread(target=self._background_build, args=(max(0.0, wait),),
                                     daemon=True).start()
            window = list(self.window.values())
        return self._overlay(cache, window)

    def _room_transcript(self, launch, session):
        """M7 Step 8.6: a chat's own session file, found the way the resolver finds it, or None."""
        return placing._transcript(self.resolver.claude_projects, launch, session, self.resolver._launch_names())

    def _overlay(self, cache, window):
        """Recompute live sessions, planned agents and hook status from recent lines."""
        base = cache["data"]
        now = agents_live.now_utc()
        stale_s = self.live_stale_s
        data = dict(base)
        window = self._linked(window, copy=True)      # M7 Step 5b round 3: a linked chat, live too
        sessions = agents_live.session_states(window, now, stale_s=stale_s)
        # M7 Step 4b: the run history joined with the last 2 hours of lines (fresh to the second)
        try:
            hist = runhistory.merge(cache.get("history") or {}, runhistory.build_live(window), live=True)
        except Exception:
            hist = None
        # M7 Step 8.7: work started through the run wrapper, joined to its run or chat (a copy; the saved
        # history never holds it). Any trouble with that file leaves the history as it was.
        try:
            hist = bgruns.join(hist, bgruns.fold(bgruns.read(bgruns.path(self.data_dir))),
                               lambda w: livestate.work_state(w, now) == "running")
        except Exception:
            pass
        # M7 Step 10c: a quiet run Claude Code stopped on a usage limit or a sign-out, from its transcript's tail
        # (a copy; the saved history never holds it). Any trouble leaves the history as it was.
        try:
            hist = halts.join(hist, self.halt_peek, now)
        except Exception:
            pass
        # M7 Step 12 part B (#13): what a permission prompt waits on, from the asker's own transcript (a copy, never
        # saved). Any trouble leaves the history as it was.
        try:
            hist = asks.join(hist, self.ask_reader)
        except Exception:
            pass
        names = {c["id"]: c["name"] for c in base["projects"]}
        names["unassigned"] = words_mod.say("srv.otherSessions")
        doc_by_id = {p.get("id"): p for p in cache["doc"].get("projects") or [] if isinstance(p, dict)}
        cards, planned_by = [], {}
        for c in base["projects"]:
            c2 = dict(c)
            rules = doc_by_id.get(c["id"])
            if rules is not None:
                fresh = agents_live.planned_agents(rules, sessions, window, now=now, stale_s=stale_s)
                before = {a["name"]: a for a in c.get("agents_live") or []}
                for a in fresh:
                    if a["state"] == "sleeping" and not a["last_seen"]:
                        a["last_seen"] = (before.get(a["name"]) or {}).get("last_seen")
                c2["agents_live"] = fresh
            planned_by[c["id"]] = c2.get("agents_live") or []
            cards.append(c2)
        data["projects"] = self._with_live_team(
            self._with_teams(cards, cache["doc"], base.get("planner") or {}), sessions,
            history=hist, now=now, tests=self._tests_dropped(), doc=cache["doc"], own_folders=self._starter_folders())
        # Who is awake (M7 Step 4b): each chat's state, what it waits for, the stall warning and
        # its last own tool step, facts only.
        facts = livestate.sessions_facts(hist, sessions, now) if hist is not None else {}
        live = [dict(s, name=names.get(s["project"], s["project"]), **facts.get(s["session"], {}))
                for s in sessions.values()]
        live.sort(key=lambda s: s["last_event"] or "", reverse=True)
        prior = (base.get("live") or {}).get("hook") or {}
        data["live"] = {
            "sessions": live,
            "projects": agents_live.live_projects({s["session"]: s for s in live}, names, planned_by),
            "hook": agents_live.hook_status(window, now, errors_mtime=self._errors_mtime(),
                                            prior_last=prior.get("last_seen"),
                                            configured=hookcheck.configured()),
            "stale_after_s": stale_s,
            "updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        if isinstance(base.get("unplaced"), dict):
            data["unplaced"] = self._unplaced_live(base["unplaced"], window, sessions, now)
        h = dict(base.get("health") or {})
        h["hook_last_seen"] = self.hook_last_seen
        h["rotation_error"] = self.rotation_error
        h["warm_error"] = words_mod.now(self._warm_failed)
        data["health"] = h
        # M7 Step 8.2: this server answers /api/replay (an older one does not say so, and the page then
        # shows no Replay button)
        data["replay"] = True
        # M7 Step 8.3: this server answers POST /api/design (an older one does not say so, and the page then
        # shows no Design button); the models a box can be given, as the screen names them
        data["design"] = {"models": design_mod.models()}
        # M7 Step 9b: what the board calls its owner (data/owner.json, written by setup), or None: the page
        # then says "you". Never a name in the code.
        data["owner"] = config.owner_name(self.data_dir)
        # M7 Step 8.6: the quiet "good time to /clear" line: each project's newest main chat at 60 percent of
        # a room its own session file states, with its NOW.md saved and recent (server/room.py). Rides this
        # live part; no timer of its own.
        try:
            data["room"] = room.nudges(window, doc_by_id, names, self._room_transcript, self.data_dir / "teams")
        except Exception:
            data["room"] = []
        # The daily report's parts (M7 Step 3f): the header, card lines and drawer reports.
        return self.reporter.attach(data)

    def planner_loop(self, every_s=30, planner=True):
        """Every 30 s: is the summary due (M7 Step 8.4: at the chosen hour, or at start when it was
        missed; it needs no Claude call, so it runs with the planner off too)? Then, only when the
        planner timer is on (planner True): is the planner due? Then run it in this thread."""
        while not self.stop_event.wait(every_s):
            with words_mod.speaking(self.server_lang()):
                self._planner_tick(planner)

    def _planner_tick(self, planner):
        """One 30 s tick of planner_loop, in the server's language (Step 13e)."""
        try:
            if self.summary.due():
                self.summary.write()
        except Exception as exc:          # the board must never die with the summary
            self.summary.last_error = words_mod.Kept("srv.summaryError", error=type(exc).__name__)
        if not planner:
            return
        try:
            doc = self.project_doc()
            lines = self._linked(activity.read_lines(self.activity_path, projects.project_map_from(doc)))
            if self.planner.due(lines):
                self.planner.run_once()
        except Exception as exc:          # the board must never die with the planner
            self.planner.last_error = words_mod.Kept("srv.plannerError", error=type(exc).__name__)
            return
        try:
            # The daily report's triggers (logon, a new verdict, the one-liners); each run
            # starts in its own thread.
            if config.report_enabled(self.data_dir):
                self.reporter.tick(lines)
        except Exception as exc:
            self.reporter.last_error["sonnet"] = words_mod.Kept("srv.reportError", error=type(exc).__name__)

    # ---- theme and folded sections, remembered in data/ui-prefs.json (allowlisted words, no text)
    def _prefs_path(self):
        return self.data_dir / "ui-prefs.json"

    def _read_prefs(self):
        # Under the prefs lock (round 2, R6): a read never meets this server's own swap.
        with self._prefs_lock:
            try:
                with open(self._prefs_path(), "r", encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                return {}
        return d if isinstance(d, dict) else {}

    def _write_prefs(self, drop=(), **changes):
        """data/ui-prefs.json holds only allowlisted words: the page theme and the folded sets.
        Every allowlisted key already saved is kept; anything else is dropped
        (a voice choice saved before Step 8.5 took the voice out is dropped the same way, and so
        is a name saved before Step 8.5.1 took the name out).
        Keys in drop are removed (the theme "system" removes the theme key).
        M7 Step 3c round 2 (R6): under the prefs lock; a temp file with its own name; the swap
        is tried again for a moment when Windows refuses it; an OSError that remains goes to
        the caller (the route answers an error status). A temp file that could not be swapped
        in is moved to the leftovers folder, never deleted."""
        with self._prefs_lock:
            self._write_prefs_locked(drop, changes)

    def _write_prefs_locked(self, drop, changes):
        d = self._read_prefs()
        out = {}
        if d.get("theme") in THEMES:
            out["theme"] = d["theme"]
        if d.get("lang") in words_mod.LANGS:
            out["lang"] = d["lang"]
        folds = clean_folds(d.get("folds"))
        if folds:
            out["folds"] = folds
        out.update(changes)
        if "folds" in out and not out["folds"]:
            out.pop("folds")
        for key in drop:
            out.pop(key, None)
        self._prefs_n += 1
        tmp = self._prefs_path().with_name("ui-prefs.%d.%d.%d.tmp" % (os.getpid(), threading.get_ident(), self._prefs_n))
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=True)
        err = None
        for attempt in range(8):
            try:
                os.replace(tmp, self._prefs_path())
                return
            except OSError as exc:
                err = exc
                time.sleep(0.03 * (attempt + 1))
        try:
            dest = config.leftovers_dir() / "prefs-temp"
            dest.mkdir(parents=True, exist_ok=True)
            os.replace(tmp, dest / tmp.name)
        except OSError:
            pass
        raise err

    def theme_choice(self):
        """ "light" or "dark" when one was saved, else "system" (follow the system)."""
        t = self._read_prefs().get("theme")
        return t if t in THEMES else "system"

    def set_theme_choice(self, theme):
        if theme == "system":
            self._write_prefs(drop=("theme",))
        elif theme in THEMES:
            self._write_prefs(theme=theme)
        else:
            raise ValueError(Said("srv.themeIs"))
        return self.theme_choice()

    def fold_choice(self):
        """{project id: [folded set keys]} (M7 Step 3c); {} when nothing was ever folded."""
        return clean_folds(self._read_prefs().get("folds"))

    @staticmethod
    def check_folds(req):
        """(project id, sorted set keys) from a request's folds, or ValueError."""
        if not isinstance(req, dict) or set(req) - {"project", "folded"}:
            raise ValueError('folds is {"project": <id>, "folded": [set keys]}')
        pid, keys = req.get("project"), req.get("folded")
        if not (isinstance(pid, str) and len(pid) <= 80 and TEAM_ID.fullmatch(pid)):
            raise ValueError("folds needs a project id")
        if not isinstance(keys, list) or len(keys) > FOLDS_PER_PROJECT or \
                not all(isinstance(k, str) and FOLD_KEY.fullmatch(k) for k in keys):
            raise ValueError("folded is a list of set keys like \"supervisor-web:builder\"")
        return pid, sorted(set(keys))

    def _merged_folds(self, pid, keys):
        folds = self.fold_choice()
        folds.pop(pid, None)
        if keys:
            folds[pid] = keys
        while len(folds) > FOLD_PROJECTS:            # the oldest choice goes first
            folds.pop(next(iter(folds)))
        return folds

    def set_fold_choice(self, req):
        """req is {"project": <id>, "folded": [set keys]}: that project's folded sets. An empty
        list forgets the project. Other projects keep theirs."""
        pid, keys = self.check_folds(req)
        with self._prefs_lock:
            self._write_prefs(folds=self._merged_folds(pid, keys))
        return self.fold_choice()

    def save_prefs(self, req):
        """POST /api/prefs (M7 Step 3c round 2, R6): every field of the request is checked
        first; a request with one bad field saves nothing (ValueError). Then one write under
        the prefs lock, so two requests at once never undo each other. Step 13a: "lang" ("en"
        or "pt") is the language switch's choice."""
        if not isinstance(req, dict) or not ({"theme", "folds", "lang"} & set(req)):
            raise ValueError(Said("srv.sendPrefs"))
        changes, drop = {}, ()
        if "theme" in req:
            if req["theme"] == "system":
                drop = ("theme",)
            elif req["theme"] in THEMES:
                changes["theme"] = req["theme"]
            else:
                raise ValueError(Said("srv.themeIs"))
        if "lang" in req:
            if req["lang"] not in words_mod.LANGS:
                raise ValueError(Said("srv.langIs"))
            changes["lang"] = req["lang"]
        folds = self.check_folds(req["folds"]) if "folds" in req else None
        with self._prefs_lock:
            if folds is not None:
                changes["folds"] = self._merged_folds(*folds)
            self._write_prefs(drop=drop, **changes)
        return self.prefs()

    def prefs(self):
        """The theme and the folds; "lang" only when a language was saved (nothing saved: the
        browser's language decides, page_lang)."""
        out = {"theme": self.theme_choice(), "folds": self.fold_choice()}
        lang = self.lang_choice()
        if lang:
            out["lang"] = lang
        return out

    def lang_choice(self):
        """ "en" or "pt" when the language switch saved one, else None (Step 13a)."""
        lang = self._read_prefs().get("lang")
        return lang if lang in words_mod.LANGS else None

    def page_lang(self, accept):
        """The page's language: the saved choice wins; else the browser's Accept-Language."""
        return words_mod.start_lang(self.lang_choice(), accept)

    def saw_page(self, accept):
        """Step 13e: a request's browser language (any request carrying Accept-Language), kept in
        memory for server_lang."""
        self._seen_lang = words_mod.start_lang(None, accept)

    def server_lang(self):
        """Step 13e: the language of every word the server sends (words.server_lang): the saved choice,
        else the latest request's browser language, else English."""
        return words_mod.server_lang(self.lang_choice(), self._seen_lang)

    def accept(self, pid, field):
        """Copy the planner's suggestion for one project into projects.yaml (the user's
        click). Only the next step can be accepted; the value comes from planner.json."""
        if field != "next_step":
            raise ValueError(Said("srv.acceptOnly"))
        # The same scope as the board: only an active project's entry, and only a step that
        # names no resting or done project, can be accepted.
        status = planner_mod.Scope.from_board(self.board()).restrict(self.planner.status())
        sug = (status.get("projects") or {}).get(pid) or {}
        value = sug.get("suggested_next_step")
        if not value:
            raise ValueError(Said("srv.noSuggestion"))
        value = planner_mod.scrub(value)
        if not value:
            raise ValueError(Said("srv.suggestionUnsafe"))
        copy = projects_edit.set_fields(self.data_dir / "projects.yaml", pid,
                                        {"next_step": value}, stamp_note="before-accept")
        self._board_cache = None
        return {"ok": True, "project": pid, "next_step": value, "old_version_copied_to": copy.name}

    def rescan(self):
        with self.lock:
            try:
                pmap = projects.project_map_from(self.project_doc())
                stats, _ = backfill.run(root=self.claude_projects, data_dir=self.data_dir,
                                        project_map=pmap)
                self.backfill_last_run = _now()
                self.backfill_last_error = None
                return stats
            except Exception as exc:
                self.backfill_last_error = "%s: %s" % (type(exc).__name__, exc)
                return {"error": self.backfill_last_error}


def _names_tests(team_view):
    """True when a team file names a unit test as an agent's output."""
    return any(isinstance(o, dict) and "test" in o
               for a in team_view.get("agents") or [] if isinstance(a, dict)
               for o in (a.get("output") if isinstance(a.get("output"), list) else []))


def _holds_board(folders):
    """True when one of a project's folders holds this board's own folder (its tests are the
    ones data/test-runs records)."""
    root = str(config.ROOT).replace("\\", "/").rstrip("/").lower()
    for f in folders or []:
        f = str(f).replace("\\", "/").rstrip("/").lower()
        if f and (root == f or root.startswith(f + "/")):
            return True
    return False


def mark_radio(body, attr, default, choice):
    """A switch in index.html (attr: data-theme-set or data-lang-set) with the served choice
    checked (and the only one of its group in the tab order) instead of the file's default, so
    the puck is right before any script runs."""
    for name, on in ((default, False), (choice, True)):
        marks = [(b'aria-checked="%s" tabindex="%s"' % (b"true" if x else b"false", b"0" if x else b"-1"))
                 for x in (not on, on)]
        tag = b'%s="%s" ' % (attr.encode("ascii"), name.encode("ascii"))
        body = body.replace(tag + marks[0], tag + marks[1], 1)
    return body


def make_handler(state, port_ref):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status, obj):
            # Step 13e: an error the page words by itself also carries its code and gaps (words.coded)
            body = json.dumps(words_mod.coded(obj)).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _security_headers(self):
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")

        def _static(self, name, ctype):
            try:
                body = (PAGE_DIR / name).read_bytes()
                if name == "index.html":
                    # Same-origin page gets the POST token; other sites cannot read it.
                    body = body.replace(b'name="cos-token" content=""',
                                        ('name="cos-token" content="%s"' % state.token).encode("ascii"))
                    # Step 13a: the page's language (saved, else the browser's) fills the marked
                    # words and <html lang>, and checks its radio: no English flash.
                    lang = state.page_lang(self.headers.get("Accept-Language"))
                    body = words_mod.fill_page(body, lang)
                    if lang != "en":
                        body = mark_radio(body, "data-lang-set", "en", lang)
                    # A saved theme goes into the <html> tag, so the first paint already has
                    # it: no flash and no inline script. No saved theme: CSS follows the system.
                    theme = state.theme_choice()
                    if theme in THEMES:
                        body = body.replace(words_mod.html_tag(lang).encode("ascii"),
                                            words_mod.html_tag(lang, theme).encode("ascii"), 1)
                        body = mark_radio(body, "data-theme-set", "system", theme)
            except OSError:
                return self._send(404, {"error": "not found"})
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)

        def _words_js(self):
            """Step 13a: the active language's words as a real script (no inline script, CSP holds),
            the same language index.html was served in."""
            try:
                body = words_mod.words_js(state.page_lang(self.headers.get("Accept-Language")))
            except (OSError, ValueError):
                return self._send(404, {"error": "not found"})
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)

        def _event(self, name, data):
            payload = "event: %s\ndata: %s\n\n" % (name, json.dumps(data))
            self.wfile.write(payload.encode("utf-8"))
            self.wfile.flush()

        def _events(self):
            """Server-sent events: hello with the full board, then board on every change,
            heartbeat every 20 s. Ends when the browser goes away or the server stops."""
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Connection", "keep-alive")
            self._security_headers()
            self.end_headers()
            try:
                self.wfile.write(b"retry: 2000\n\n")
                self._event("hello", with_code(state.board()))
                key, beat = state.board_key(), time.time()
                while not state.stop_event.wait(SSE_POLL_S):
                    now_key = state.board_key()
                    if now_key != key:
                        key = now_key
                        self._event("board", with_code(state.board()))
                    if time.time() - beat > SSE_HEARTBEAT_S:
                        beat = time.time()
                        self._event("heartbeat", {"ts": _now()})
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                return

        def _host_ok(self):
            port = port_ref[0]
            host = (self.headers.get("Host") or "").strip().lower()
            return host in ("127.0.0.1:%d" % port, "localhost:%d" % port)

        # Step 13e: every request speaks the server's language (words.speaking), so a reply's words follow
        # the saved choice, else the browser's. Any request from this board carrying Accept-Language
        # (page, live stream, API) teaches it, so a restart with only a reconnecting tab keeps the
        # language; a request without the header changes nothing.
        def _learn_lang(self):
            accept = (self.headers.get("Accept-Language") or "").strip()
            if accept and self._host_ok():
                state.saw_page(accept)

        def do_GET(self):
            self._learn_lang()
            with words_mod.speaking(state.server_lang()):
                return self._get()

        def do_POST(self):
            self._learn_lang()
            with words_mod.speaking(state.server_lang()):
                return self._post()

        def _get(self):
            if not self._host_ok():
                return self._send(403, {"error": "bad host"})
            url = urlparse(self.path)
            if url.path in STATIC:
                return self._static(*STATIC[url.path])
            if url.path == "/words.js":
                return self._words_js()
            if url.path == "/events":
                return self._events()
            if url.path == "/api/prefs":
                return self._send(200, state.prefs())
            if url.path == "/api/version":
                return self._send(200, {"version": SERVER_VERSION, "pid": os.getpid()})
            if url.path == "/api/board":
                return self._send(200, with_code(state.board()))
            if url.path == "/api/activity":
                since = (parse_qs(url.query).get("since") or [""])[0]
                lines = [ln for ln in activity.read_lines(state.activity_path)
                         if (ln.get("ts") or "") > since]
                return self._send(200, {"lines": lines[-500:]})
            if url.path == "/api/replay":
                # M7 Step 8.2: read only, asked once when Replay opens
                pid = (parse_qs(url.query).get("project") or [""])[0]
                if not TEAM_ID.fullmatch(pid):
                    return self._send(400, {"error": "bad project"})
                try:
                    out = state.replay(pid)
                except Exception:
                    out = {"error": Said("srv.historyUnread")}
                if out is None:
                    return self._send(404, {"error": "no such project"})
                return self._send(500 if out.get("error") else 200, out)
            return self._send(404, {"error": "not found"})

        def _post(self):
            if not self._host_ok():
                return self._send(403, {"error": "bad host"})
            if not secrets.compare_digest(self.headers.get("X-COS-Token") or "", state.token):
                return self._send(403, {"error": "bad token"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0:
                return self._send(400, {"error": "bad length"})
            url = urlparse(self.path)
            if url.path == "/api/design":
                # M7 Step 8.3 round 2: the most boxes a team holds, each with a full reason, and their base
                # are more than the other bodies; still capped, and refused in words
                if length > design_mod.BODY_MAX:
                    return self._send(413, {"ok": False, "error": Said("srv.drawingTooLarge")})
            elif length > 64 * 1024:
                return self._send(413, {"error": "too large"})
            body = self.rfile.read(length) if length else b""
            if url.path == "/api/accept":
                try:
                    req = json.loads(body.decode("utf-8") or "{}")
                    return self._send(200, state.accept(str(req.get("project") or ""),
                                                        str(req.get("field") or "")))
                except (ValueError, OSError) as exc:
                    return self._send(400, {"ok": False, "error": words_mod.text_of(exc)})
            if url.path == "/api/prefs":
                try:
                    req = json.loads(body.decode("utf-8") or "{}")
                    return self._send(200, state.save_prefs(req))
                except ValueError as exc:
                    return self._send(400, {"ok": False, "error": words_mod.text_of(exc)})
                except OSError as exc:
                    # Never a dropped connection: the page hears that nothing was saved.
                    return self._send(503, {"ok": False, "error": Said("srv.prefsUnsaved", error=type(exc).__name__)})
            if url.path == "/api/plan":
                if not config.planner_enabled(state.data_dir):
                    return self._send(200, {"ok": False, "error": Said("srv.plannerOff")})
                wait = state.planner.blocked_until()
                if wait:
                    return self._send(429, {"ok": False, "error": Said("srv.tryAt", at=wait)})
                ok = state.planner.run_once()
                state._board_cache = None
                return self._send(200, {"ok": ok, "error": state.planner.last_error})
            if url.path == "/api/report":
                # The Refresh report button: one project, now (docs/M7-STEP3F-DESIGN.md 3).
                try:
                    req = json.loads(body.decode("utf-8") or "{}")
                except ValueError:
                    req = None
                pid = req.get("project") if isinstance(req, dict) else None
                if not (isinstance(pid, str) and 0 < len(pid) <= 80):
                    return self._send(400, {"ok": False, "error": Said("srv.projectId")})
                if not config.report_enabled(state.data_dir):
                    return self._send(200, {"ok": False, "error": Said("srv.reportOff")})
                code, answer = state.reporter.refresh(pid)
                return self._send(code, answer)
            if url.path == "/api/rescan":
                return self._send(200, state.rescan())
            if url.path == "/api/placements":
                # M7 Step 8.1: the tray's Place, Leave out and Undo, the panel's Forget and its Undo.
                try:
                    req = json.loads(body.decode("utf-8") or "{}")
                    return self._send(200, state.place(req))
                except ValueError as exc:
                    return self._send(400, {"ok": False, "error": words_mod.text_of(exc)})
                except OSError as exc:
                    return self._send(503, {"ok": False, "error": Said("srv.placementUnsaved", error=type(exc).__name__)})
            if url.path == "/api/design":
                # M7 Step 8.3: Save team on the design view; a bad drawing or a bad team is refused in words.
                try:
                    req = json.loads(body.decode("utf-8") or "{}")
                except (ValueError, RecursionError):
                    return self._send(400, {"ok": False, "error": Said("srv.drawingUnread")})
                code, answer = state.save_design(req)
                return self._send(code, answer)
            return self._send(404, {"error": "not found"})

        # Anything else (PUT, DELETE, OPTIONS...) is refused by the base class with 501.

    return Handler


def write_server_info(port, token, path=None, running=True):
    """data\\cos-board.json. On shutdown it is rewritten with pid null instead of being
    removed, so a reader can always tell a stopped server from a running one."""
    path = Path(path or config.SERVER_INFO_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    info = {"port": port, "pid": os.getpid() if running else None,
            "token": token if running else None, "updated_at": _now()}
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(info, f)
    os.replace(tmp, path)


class QuietHTTPServer(ThreadingHTTPServer):
    """A browser closing a tab mid-response is normal; do not print a traceback for it.

    The port is ours alone: http.server turns SO_REUSEADDR on, and on Windows that lets a
    second process bind the same port. Here it is off, and SO_EXCLUSIVEADDRUSE is set, so a
    second server (or any other program) gets a clean "port in use" error instead."""

    allow_reuse_address = False
    # A page load asks for about 12 files at once; past the listen backlog Windows refuses them.
    request_queue_size = 64

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class Server:
    """Owns the HTTP server, the tail thread and the info file."""

    def __init__(self, port=None, data_dir=None, info_path=None, initial_rescan=True,
                 claude_projects=None, home=None, git=True, planner_command=None,
                 planner_timer=False, planner_check_s=30, planner_quiet_s=None,
                 planner_interval_s=None, live_stale_s=1800, refresh_s=None,
                 report_command=None, summary_timer=False):
        self.state = State(data_dir or config.DATA_DIR, claude_projects, home=home, git=git,
                           planner_command=planner_command, planner_quiet_s=planner_quiet_s,
                           planner_interval_s=planner_interval_s, live_stale_s=live_stale_s,
                           refresh_s=refresh_s, report_command=report_command)
        self.info_path = info_path
        port_ref = [0]
        self.httpd = QuietHTTPServer((config.HOST, port if port is not None else config.PORT),
                                         make_handler(self.state, port_ref))
        self.httpd.daemon_threads = True
        port_ref[0] = self.httpd.server_address[1]
        self.port = port_ref[0]
        write_server_info(self.port, self.state.token, info_path)
        threading.Thread(target=self.state.tail_loop, daemon=True).start()
        # The one 30 s loop: the summary (summary_timer, M7 Step 8.4) and the planner (planner_timer).
        if planner_timer or summary_timer:
            threading.Thread(target=self.state.planner_loop,
                             kwargs={"every_s": planner_check_s, "planner": bool(planner_timer)},
                             daemon=True).start()
        if initial_rescan:
            threading.Thread(target=self.state.rescan, daemon=True).start()

    def serve_forever(self):
        self.httpd.serve_forever()

    def shutdown(self):
        self.state.stop_event.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        try:
            write_server_info(self.port, None, self.info_path, running=False)
        except OSError:
            pass


def info_path_for(port):
    """data\\cos-board.json for the default port; cos-board-<port>.json otherwise, so
    a server on another port never overwrites the default server's info file."""
    if port in (None, config.PORT):
        return config.SERVER_INFO_FILE
    return config.SERVER_INFO_FILE.with_name("cos-board-%d.json" % port)


def _arg(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def planner_timer_wanted(argv):
    """The automatic planner timer runs only when setup (or the user) saved a yes, and never
    with --no-planner."""
    return "--no-planner" not in argv and config.planner_enabled(_arg(argv, "--data-dir"))


def main(argv):
    """python -m server.main [--port N] [--data-dir PATH] [--no-planner] [--no-rescan]"""
    port = int(_arg(argv, "--port", config.PORT))
    info = info_path_for(port)
    try:
        srv = Server(port, data_dir=_arg(argv, "--data-dir"), info_path=info,
                     planner_timer=planner_timer_wanted(argv), summary_timer=True,
                     initial_rescan="--no-rescan" not in argv)
    except OSError:
        # Another program (or another board server) already has the port: stop here.
        print("Port %d is already in use, so this board server did not start." % port, file=sys.stderr)
        return 2
    print("Crew Board server on http://127.0.0.1:%d" % srv.port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.state.stop_event.set()
        srv.httpd.server_close()
        write_server_info(srv.port, None, info, running=False)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
