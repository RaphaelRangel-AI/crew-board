"""Every project has its own id, so its chats always find it (M7 Step 8.1).

The id file. A project's own folder holds one small hidden text file, ID_FILE, written only by setup
and by the starter (tools/starter.py), never by the board at runtime. Its text is one comment line
and the project's id, nothing else (no name, no path, no personal data):

    # Crew Board project id. Chats opened in this folder or below it find their card by it.
    lantern-notes

Which project a chat counts on, in this order (docs/M7-STEP8.1-DESIGN.md section 3):
1. the id file: the chat's own folder and the folders above it (the nearest id file wins; an id
   that names no board project is passed over);
2. a remembered placement (data/placements.json): a chat placed by hand, or a folder placed by hand
   (that folder and the folders inside it);
3. the folder name: a board project's own folder (projects.yaml) that holds the chat's folder; the
   project the log line already carries (activity.read_lines maps it from the launch folder, then
   the working folder, as the hook does);
4. only when the chat's own folder says nothing (the home folder, the Desktop, a drive, or no match
   above): the id file near the files the chat edited (2026-11-18: the chat's own folder wins).
On the chat's own path the DEEPEST match wins (round 2, skeptic N1 and N2): a project's own folder,
found by its id file or by its name, that sits inside a placed folder or below another project's id
file keeps its own chats; placing Documents or a "Work" folder never takes over the projects inside
it. At the same depth the order above decides. A chat left unplaced after all of this is listed in
the "chats I couldn't place" tray (unplaced()).

The log never holds a chat's folder (the hook stores no cwd), so the board reads it back from the
chat's own session file under ~/.claude/projects: the first "cwd" there is the folder the chat was
opened in. Only that value and the paths of edited files are read; never a prompt or a reply.

The id file part (read_id, find_id, shared_kind, write_id) is stdlib only, so the hook can load this
file and use the same lookup at the swap; only encode_dir borrows the hook's own recipe.
It writes one file, data/placements.json (save), and id files only through write_id, which only
setup and the starter call.
"""

import datetime as dt
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path, PureWindowsPath

ID_FILE = ".crew-board-id"
ID_HEAD = "# Crew Board project id. Chats opened in this folder or below it find their card by it."
ID_MAX_BYTES = 512
PROJECT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,79}")          # fullmatch
SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]{3,79}")              # fullmatch
NAME = "placements.json"
QUIET_DAYS = 7                       # a chat quiet this long leaves the tray by itself
SHARED_NAMES = ("desktop", "downloads")
CWD_SCAN_BYTES = 1024 * 1024         # how far into a session file its first "cwd" is looked for
ID_CACHE_S = 30.0                    # an id file added or moved shows within this many seconds
EMPTY_KINDS = ("session_start", "session_end")   # a chat with only these never did anything
MISS_FIRST_S = 2.0                   # a chat whose folder was not found is looked for again after
MISS_RETRY_S = 60.0                  # this, doubling up to MISS_RETRY_S (a new chat's file comes late)
UP_MAX = 64                          # folders walked up at most (a loop guard)


def utc_now(now=None):
    return (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ the id file

def id_text(pid):
    return "%s\n%s\n" % (ID_HEAD, pid)


def read_id(folder):
    """The project id in folder's id file, or None (no file, unreadable, or no valid id in it)."""
    try:
        with open(os.path.join(str(folder), ID_FILE), "rb") as f:
            raw = f.read(ID_MAX_BYTES)
    except OSError:
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        return line if PROJECT_ID.fullmatch(line) else None
    return None


def _hide(path):
    """Mark the file hidden on Windows (a dot name hides it elsewhere). Best effort."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attrs != -1 and attrs != 0xFFFFFFFF:
            ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs | 0x2)
    except Exception:
        pass


def write_id(folder, pid):
    """Give folder its id file. Never overwrites: returns "written", "same" (it already holds pid),
    "other" (it holds another id: left as it is), "no folder" or "not written" (a write error)."""
    if not (isinstance(pid, str) and PROJECT_ID.fullmatch(pid)):
        return "not written"
    folder = Path(folder)
    if not folder.is_dir():
        return "no folder"
    target = folder / ID_FILE
    if target.exists():
        have = read_id(folder)
        return "same" if have == pid else "other"
    try:
        with open(target, "x", encoding="utf-8", newline="\n") as f:
            f.write(id_text(pid))
    except FileExistsError:
        return "same" if read_id(folder) == pid else "other"
    except OSError:
        return "not written"
    _hide(target)
    return "written"


def _key(path):
    """A folder as a comparable key: back slashes, no trailing slash, lower case."""
    return str(path).replace("/", "\\").rstrip("\\").lower()


_WIN_DESKTOP = []                    # [answer] once read: the registry is read once per run


def windows_desktop():
    """The Desktop Windows keeps for whoever runs this, from the User Shell Folders value in the
    registry (read only; it follows OneDrive and a localized name such as "Área de Trabalho"), or
    None (not Windows, or it cannot be read: then only the home folder's Desktop counts). Round 2,
    skeptic N3."""
    if sys.platform != "win32":
        return None
    if not _WIN_DESKTOP:
        got = None
        try:
            import winreg
            key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                raw, _ = winreg.QueryValueEx(k, "Desktop")
            if isinstance(raw, str) and raw.strip():
                got = winreg.ExpandEnvironmentStrings(raw.strip())
        except Exception:
            got = None
        _WIN_DESKTOP.append(got)
    return _WIN_DESKTOP[0]


def shared_kind(folder, home):
    """"home", "root", "desktop" or "downloads" for a folder that holds many unrelated chats (a
    placement there moves only the one chat, and an id file there is never trusted), else None.
    The Desktop is the home folder's Desktop and the one Windows names (windows_desktop: a
    localized or OneDrive Desktop counts too)."""
    f, h = _key(folder), _key(home)
    if not f:
        return None
    if f == h:
        return "home"
    if re.fullmatch(r"[a-z]:", f) or f in ("", "\\"):
        return "root"
    desk = windows_desktop()
    if desk and f == _key(desk):
        return "desktop"
    p = PureWindowsPath(str(folder).replace("/", "\\"))
    if p.name.lower() in SHARED_NAMES and (f.startswith(h + "\\") or not h):
        return p.name.lower()
    return None


def find_id(start, home, cache=None):
    """(project id, folder that holds it) from the nearest id file at start or above it, or
    (None, None). Shared folders (shared_kind) are passed over. cache: {folder key: id or None}."""
    if not start:
        return None, None
    cache = {} if cache is None else cache
    p = Path(str(start))
    for _ in range(UP_MAX):
        k = _key(p)
        if k in cache:
            got = cache[k]
        else:
            got = None if shared_kind(p, home) else read_id(p)
            cache[k] = got
        if got:
            return got, str(p)
        if p.parent == p:
            break
        p = p.parent
    return None, None


# ------------------------------------------------------------------ placements (data/ only)

def path(data_dir):
    return Path(data_dir) / NAME


def empty():
    return {"version": 1, "folders": [], "chats": {}, "forgotten": []}


class PlacementsError(Exception):
    pass


def load(data_dir, strict=False):
    """data/placements.json as a dict. Missing: empty. Broken: empty, or PlacementsError when strict
    (the tray then says it could not read the list)."""
    try:
        d = json.loads(path(data_dir).read_bytes().decode("utf-8-sig"))
    except FileNotFoundError:
        return empty()
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        if strict:
            raise PlacementsError(type(exc).__name__)
        return empty()
    if not isinstance(d, dict):
        if strict:
            raise PlacementsError("not a mapping")
        return empty()
    out = empty()
    for part in ("folders", "forgotten"):
        out[part] = [e for e in d.get(part) or [] if isinstance(e, dict) and isinstance(e.get("folder"), str)
                     and isinstance(e.get("project"), str)]
    chats = d.get("chats")
    if isinstance(chats, dict):
        out["chats"] = {k: v for k, v in chats.items() if isinstance(k, str) and isinstance(v, dict)}
    return out


def save(doc, data_dir):
    """A temporary file, then one swap; the file is never absent."""
    p = path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=1, ensure_ascii=False)
        f.write("\n")
    for i in range(20):
        try:
            os.replace(tmp, p)
            return p
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.05)


def mtime(data_dir):
    try:
        return path(data_dir).stat().st_mtime_ns
    except OSError:
        return None


def folder_id(folder):
    """A short stable id for a remembered folder, so the page never needs the folder's path."""
    return hashlib.sha1(_key(folder).encode("utf-8")).hexdigest()[:12]


def _holds(outer, inner):
    """True when folder key inner is outer or sits inside it."""
    return bool(outer) and (inner == outer or inner.startswith(outer + "\\"))


def _depth(k):
    return k.count("\\") + 1 if k else 0


def placed_project(folder, doc):
    """(project, depth) a remembered folder placement gives folder (that folder or one above it; the
    deepest wins), or (None, 0)."""
    k = _key(folder or "")
    best, best_d = None, 0
    for e in doc.get("folders") or []:
        f = _key(e["folder"])
        if _holds(f, k) and _depth(f) > best_d:
            best, best_d = e["project"], _depth(f)
    return best, best_d


def own_folder_project(folder, folders):
    """(project, depth) of the board project whose own folder (projects.yaml) is folder or holds it,
    the deepest wins, or (None, 0). folders: {project id: [folder, ...]}."""
    k = _key(folder or "")
    best, best_d = None, 0
    for pid, fs in (folders or {}).items():
        for f in fs or ():
            f = _key(f)
            if _holds(f, k) and _depth(f) > best_d:
                best, best_d = pid, _depth(f)
    return best, best_d


def projects_inside(folder, folders):
    """How many board projects have their own folder strictly inside folder."""
    k = _key(folder or "")
    if not k:
        return 0
    return sum(1 for fs in (folders or {}).values() if any(_key(f).startswith(k + "\\") for f in fs or ()))


def display_path(folder, home):
    """(words, is_home) for a folder as the page writes it: from the home folder on "Home\\..."; the
    home folder itself "Home folder"; elsewhere the full path. Never the user folder's name."""
    if not folder:
        return None, False
    raw = str(folder).replace("/", "\\").rstrip("\\") or "\\"
    if _key(raw) == _key(home):
        return "Home folder", True
    h = str(home).replace("/", "\\").rstrip("\\")
    if h and _key(raw).startswith(_key(h) + "\\"):
        return "Home\\" + raw[len(h) + 1:], False
    if re.fullmatch(r"[A-Za-z]:", raw):
        raw += "\\"
    return raw, False


def placed_on_card(doc, pid, home):
    """The remembered folders of one project, for its panel: [{id, path, home, placed_at}]."""
    out = []
    for e in doc.get("folders") or []:
        if e.get("project") != pid:
            continue
        words, is_home = display_path(e["folder"], home)
        out.append({"id": folder_id(e["folder"]), "path": words, "home": is_home,
                    "placed_at": e.get("placed_at") if isinstance(e.get("placed_at"), str) else None})
    return out


# ------------------------------------------------------------------ a chat's folder, from its session file

def _transcript(claude_projects, launch, session, names=None):
    """The chat's session file, or None. The log keeps the launch folder name in small letters, so on
    a case-sensitive disk the folder is found by names ({small letters: real name}, read once by the
    caller)."""
    if not (claude_projects and isinstance(launch, str) and launch and isinstance(session, str)
            and SESSION.fullmatch(session)) or "/" in launch or "\\" in launch or launch in (".", ".."):
        return None
    root = Path(claude_projects)
    p = root / launch / (session + ".jsonl")
    if p.is_file():
        return p
    real = (names or {}).get(launch.lower())
    if real and real != launch:
        q = root / real / (session + ".jsonl")
        if q.is_file():
            return q
    return None


def first_cwd(transcript):
    """The first "cwd" in a session file (the folder the chat was opened in), or None."""
    try:
        with open(transcript, "rb") as f:
            read = 0
            for raw in f:
                read += len(raw)
                if read > CWD_SCAN_BYTES:
                    break
                if b'"cwd"' not in raw:
                    continue
                try:
                    obj = json.loads(raw)
                except ValueError:
                    continue
                cwd = obj.get("cwd") if isinstance(obj, dict) else None
                if isinstance(cwd, str) and cwd:
                    return cwd
    except OSError:
        return None
    return None


def edited_files(transcript, state):
    """Paths of the files the chat edited (file_path and notebook_path of its tool calls), read on
    from where the last call stopped. state: {"offset": int, "files": set} kept by the caller."""
    try:
        size = os.path.getsize(transcript)
    except OSError:
        return state.get("files") or set()
    files = state.setdefault("files", set())
    off = state.get("offset", 0)
    if size < off:
        off, files = 0, set()
        state["files"] = files
    if size == off:
        return files
    try:
        with open(transcript, "rb") as f:
            f.seek(off)
            chunk = f.read(size - off)
    except OSError:
        return files
    cut = chunk.rfind(b"\n")
    if cut < 0:
        return files
    for raw in chunk[:cut + 1].splitlines():
        if b'"file_path"' not in raw and b'"notebook_path"' not in raw:
            continue
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        content = ((obj.get("message") or {}).get("content")) if isinstance(obj, dict) else None
        for item in content if isinstance(content, list) else []:
            if not isinstance(item, dict) or item.get("type") != "tool_use":
                continue
            inp = item.get("input")
            for k in ("file_path", "notebook_path"):
                v = inp.get(k) if isinstance(inp, dict) else None
                if isinstance(v, str) and v:
                    files.add(v)
    state["offset"] = off + cut + 1
    return files


def encode_dir(path):
    """Claude Code's name for a launch folder: the hook's own encode_dir (hooks/cos_hook.py), so the two
    can never drift apart. Loaded only when called (the hook itself never calls this)."""
    from . import activity
    return activity.hook.encode_dir(path)


def _base(name):
    return str(name).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


# ------------------------------------------------------------------ the resolver

class Resolver:
    """Gives each chat (session) of the log its project in the order above. Kept by the server
    between builds: a chat's folder never changes, so it is read once; id files are read again
    after ID_CACHE_S."""

    def __init__(self, claude_projects, home, clock=time.time):
        self.claude_projects = claude_projects
        self.home = home
        self.clock = clock
        self._folders = {}          # session: folder (found ones are kept for good)
        self._missed = {}           # session: (when its folder was last looked for and not found, wait)
        self.project_folders = {}   # {project id: [its own folders]} from the last resolve
        self._names = (0.0, {})     # (when read, {small letters: real name}) of claude_projects
        self._transcripts = {}      # session: transcript path
        self._edits = {}            # session: edited_files state
        self._ids = {}
        self._ids_at = 0.0
        self.chats = {}             # session: {"folder", "how", "project"} from the last resolve

    def _id_cache(self):
        if self.clock() - self._ids_at > ID_CACHE_S:
            self._ids, self._ids_at = {}, self.clock()
        return self._ids

    def _launch_names(self):
        at, names = self._names
        if self.clock() - at > MISS_RETRY_S:
            names = {}
            try:
                for d in Path(self.claude_projects).iterdir():
                    names[d.name.lower()] = d.name
            except (OSError, TypeError):
                pass
            self._names = (self.clock(), names)
        return names

    def folder_of(self, session, launch):
        """The folder the chat was opened in, or None. A miss is looked for again after MISS_FIRST_S,
        then twice as long each time up to MISS_RETRY_S: a new chat's session file, and its first
        "cwd", come a moment after its first line (round 2, skeptic N7), while an old chat with no
        file costs one look a minute."""
        if self._folders.get(session):
            return self._folders[session]
        at, wait = self._missed.get(session, (None, 0.0))
        if at is not None and self.clock() - at < wait:
            return None
        t = _transcript(self.claude_projects, launch, session, self._launch_names())
        folder = first_cwd(t) if t else None
        if not folder and launch and launch == encode_dir(self.home):
            # A chat closed before its first message has no session file; its launch name still
            # says it was opened in the home folder.
            folder = str(self.home)
        if folder:
            self._folders[session] = folder
            self._missed.pop(session, None)
        else:
            self._missed[session] = (self.clock(), MISS_FIRST_S if at is None else min(MISS_RETRY_S, wait * 2))
        self._transcripts[session] = t
        return folder

    def _id_on_path(self, folder, ids, cache):
        """(project, depth) of the id file at folder or above it when it names a board project and no
        board project's own folder sits deeper on that path (the deepest match wins), else (None, 0)."""
        got, holder = find_id(folder, self.home, cache)
        if not (got and got.lower() in ids):
            return None, 0
        d = _depth(_key(holder))
        own, own_d = own_folder_project(folder, self.project_folders)
        if own and own_d > d:
            return None, 0
        return ids[got.lower()], d

    def _by_files(self, session, ids, cache):
        """The project of the id file near the files the chat edited (the same deepest rule), or None."""
        t = self._transcripts.get(session)
        if not t:
            return None
        files = edited_files(t, self._edits.setdefault(session, {}))
        for fp in sorted(files):
            pid, _ = self._id_on_path(os.path.dirname(fp), ids, cache)
            if pid:
                return pid
        return None

    def resolve(self, lines, project_ids, placements, copy=False, folders=None):
        """The lines with each chat's project set by the order above. project_ids: the board's
        project ids; folders: {project id: [its own folders]} (projects.yaml). copy=True changes
        copies, never the given dicts (the live window is shared)."""
        ids = {str(p).lower(): p for p in project_ids or ()}
        self.project_folders = {ids[str(p).lower()]: list(fs or ()) for p, fs in (folders or {}).items()
                                if str(p).lower() in ids}
        cache = self._id_cache()
        chats_doc = placements.get("chats") or {}
        by_session = {}
        for ln in lines:
            s = ln.get("session") if isinstance(ln, dict) else None
            if isinstance(s, str) and s:
                by_session.setdefault(s, []).append(ln)
        decided = {}
        for s, lns in by_session.items():
            launch = next((ln.get("launch") for ln in lns if ln.get("launch")), None)
            folder = self.folder_of(s, launch)
            pid, how = None, None
            # On the chat's own path: the id file, a placed folder, a project's own folder. The
            # deepest wins; at the same depth, that order.
            id_pid, id_d = self._id_on_path(folder, ids, cache) if folder else (None, 0)
            pl, pl_d = placed_project(folder, placements) if folder else (None, 0)
            if not (pl and pl.lower() in ids):
                pl, pl_d = None, 0
            own, own_d = own_folder_project(folder, self.project_folders) if folder else (None, 0)
            c = chats_doc.get(s)
            named = {ln.get("project") for ln in lns} - {None, "unassigned"}
            if id_pid and id_d >= max(pl_d, own_d):
                pid, how = id_pid, "id"
            elif isinstance(c, dict) and c.get("left_out") is True:
                how = "left_out"
            elif isinstance(c, dict) and isinstance(c.get("project"), str) and c["project"].lower() in ids:
                pid, how = ids[c["project"].lower()], "placed"
            elif pl and pl_d >= own_d:
                pid, how = ids[pl.lower()], "placed"
            elif own:
                # The folder name: the line keeps the project it already carries; a line the
                # launch name could not map gets the project whose own folder holds the chat.
                pid, how = (None if named else own), "name"
            elif named:
                how = "name"
            else:
                # The chat's own folder said nothing (the home folder, the Desktop, a drive, or no
                # match): only then the id file near the files it edited decides (2026-11-18).
                pid = self._by_files(s, ids, cache)
                if pid:
                    how = "files"
            decided[s] = pid
            self.chats[s] = {"folder": folder, "how": how or "none", "project": pid}
        out = []
        for ln in lines:
            pid = decided.get(ln.get("session")) if isinstance(ln, dict) else None
            if pid and ln.get("project") != pid:
                ln = dict(ln) if copy else ln
                ln["project"] = pid
            out.append(ln)
        return out


def planner_folder():
    """The planner's own starting folder: its chats are the board's own work, never a tray row."""
    return os.environ.get("COS_PLANNER_CWD") or os.path.join(tempfile.gettempdir(), "cos-planner-run")


def unplaced(lines, resolver, placements, home, now=None, quiet_days=QUIET_DAYS):
    """The tray: every chat whose lines all stayed "unassigned", not left out, with a line in the last
    quiet_days, newest first. Each: {session, path, home, gone, last, files, more, only_chat, holds}.
    only_chat names why a Place moves only this chat ("home", "root", "desktop", "downloads",
    "gone"), else None (the folder is remembered); holds: how many board projects have their own
    folder inside it (they keep their chats)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = utc_now(now - dt.timedelta(days=quiet_days))
    chats_doc = placements.get("chats") or {}
    planner = _key(planner_folder())
    by = {}
    for ln in lines:
        s = ln.get("session") if isinstance(ln, dict) else None
        if not (isinstance(s, str) and s):
            continue
        r = by.setdefault(s, {"placed": False, "last": "", "files": [], "did": False})
        if ln.get("project") not in (None, "unassigned"):
            r["placed"] = True
        if ln.get("kind") not in EMPTY_KINDS:
            r["did"] = True
        ts = ln.get("ts") if isinstance(ln.get("ts"), str) else ""
        if ts > r["last"]:
            r["last"] = ts
        for fp in ([ln.get("file")] if ln.get("file") else []) + list(ln.get("files") or []):
            if isinstance(fp, str) and fp:
                b = _base(fp)
                if b and b not in r["files"]:
                    r["files"].append(b)
    out = []
    for s, r in by.items():
        if r["placed"] or not r["did"] or r["last"] < cutoff:
            continue
        c = chats_doc.get(s)
        if isinstance(c, dict) and c.get("left_out") is True:
            continue
        info = resolver.chats.get(s) or {}
        folder = info.get("folder")
        if folder and (_key(folder) == planner or _key(folder).startswith(planner + "\\")):
            continue
        gone = not folder or not os.path.isdir(folder)
        words, is_home = display_path(folder, home) if folder else (None, False)
        kind = "gone" if gone else shared_kind(folder, home)
        # Round 2, skeptic N1: a remembered folder never takes over the projects inside it; the Place
        # menu says so when there are some.
        holds = projects_inside(folder, resolver.project_folders) if kind is None else 0
        out.append({"session": s, "path": words, "home": is_home, "gone": gone, "last": r["last"],
                    "files": r["files"][:1], "more": max(0, len(r["files"]) - 1), "only_chat": kind,
                    "holds": holds})
    out.sort(key=lambda x: x["last"], reverse=True)
    return out
