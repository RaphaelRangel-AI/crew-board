"""Crew Board: Claude Code hook logger.

Claude Code runs this script on every hook event it is registered for and passes the
event as JSON on stdin. The script appends one line to data/activity.jsonl, under a file
lock (two at most: a sub-agent's tool call may first record the run's meta once, see
build_meta_line). It never contacts the server; the server tails the file.

The run tree (M7 Step 4a): agent_start, agent_stop and agent_meta lines carry "parent" (the
parent run's id, None for a run the main chat launched) and "depth" (spawnDepth) once the
run's meta file could be read, and a workflow agent's also "workflow" (its workflow run id).
The workflow phase name is never stored (facts only, no titles; the owner, 2026-10-29).

Rules this file keeps:
- Standard library only, so it starts fast and needs no installs.
- Never prints to stdout (Claude Code reads a hook's stdout) and always exits 0.
- Facts only: never stores prompt or reply text,
  commands, commit messages, titles or cwd. Only kinds, times, ids, project, the encoded
  name of the folder Claude was started in, model, counts and short file paths.
- The few strings that remain (file paths, short agent descriptions) also pass through
  redact() as a second layer.

The pure helpers at the top (make_id, map_project, summarize_turn and friends) are also
loaded by server/activity.py, which the backfill uses, so the hook and the backfill build
identical ids.

Which project a line gets (M7 Step 8.8, line_project): the project's own id file at the
chat's own folder (the folder it was opened in) or above it, then a placement remembered in
data/placements.json, both read through server/placing.py (loaded by its path, never a
copy), then map_project (the launch folder, then the working folder). Any trouble in the
first two gives map_project's answer; nothing new is stored. The file a tool call edits
never names the project here: the server places the whole chat by its files when it reads
the log, and one line stamped here would switch that off.
"""

import hashlib
import json
import ntpath
import os
import re
import sys

sys.dont_write_bytecode = True        # never leave __pycache__ folders behind
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

TEXT_CAP = 300
TAIL_BYTES = 64 * 1024
FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------- shared helpers

def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_ts(ts):
    """Session files write 2030-01-02T14:04:44.980Z; keep second precision for the log."""
    if not ts or not isinstance(ts, str):
        return None
    return ts[:19] + "Z" if len(ts) >= 19 else ts


# ---------------------------------------------------------------- redaction
#
# Best effort: masks what LOOKS like a credential. Performance rule: input is always cut to
# a bounded window first (cap: 2x the cap, redact: REDACT_LIMIT), every repeated name part
# is bounded ({0,40}), and the long-run check is one linear pass with a Python function,
# so no input can make a hook call slow.

MASK = "[REDACTED]"
REDACT_LIMIT = 4000
_SECRET_WORDS = (r"(?:key|keys|token|passw(?:or)?d|pwd|secret|credentials?|senha|apikey|"
                 r"cookie|sig|signature)")
# The name must END with the secret word, so "Keyboard:" or "session:" in prose survive.
_SECRET_NAME = r"(?<![A-Za-z0-9_.\-])[A-Za-z0-9_.\-]{0,40}?" + _SECRET_WORDS + r"(?![A-Za-z])"
# A bare value stops at brackets, so "[REDACTED]}" is never eaten on a second pass.
_VALUE = r"(?:\"[^\"]{0,500}\"|'[^']{0,500}'|[^\s,;&\"'(){}\[\]<>]{1,500})"
_NAME_HINT = re.compile(r"KEY|TOKEN|SECRET|PASS|PWD|AUTH|CRED|SIG", re.I)
_REDACTIONS = [
    # user:password@ inside URLs (first, so the e-mail rule cannot half-match it).
    (re.compile(r"(?i)\b([a-z][a-z0-9+.\-]{0,20}://)[^\s/@:]{1,200}:[^\s/@]{1,200}@"),
     r"\1" + MASK + "@"),
    # E-mail addresses and IPv4 addresses (accounts and hosts are never shown).
    (re.compile(r"(?<![\w.+\-])[\w.+\-]{1,64}@[A-Za-z0-9\-]{1,63}(?:\.[A-Za-z0-9\-]{1,63}){1,5}"), MASK),
    (re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"), MASK),
    # Known token shapes.
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}"), MASK),
    (re.compile(r"\b(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"), MASK),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), MASK),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"), MASK),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}"), MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}(?:\.[A-Za-z0-9_\-]+){0,2}"), MASK),
    # Authorization headers, and Bearer or Basic anywhere.
    (re.compile(r"(?i)\b(authorization[\"']?\s*[:=]\s*[\"']?)(bearer|basic|token)\s+[^\s\"',;]{4,500}"),
     r"\1\2 " + MASK),
    (re.compile(r"(?i)\b(bearer|basic)\s+(?!\[REDACTED\])[A-Za-z0-9_\-.=+/~]{8,500}"), r"\1 " + MASK),
    # user:password@ inside URLs.
    (re.compile(r"(?i)\b([a-z][a-z0-9+.\-]{0,20}://)[^\s/@:]{1,200}:[^\s/@]{1,200}@"),
     r"\1" + MASK + "@"),
    # curl -u user:password (quoted or bare).
    (re.compile(r"(?<!\S)(-u|--user)(\s+|=)([\"'])([^\"':\s]{1,100}):[^\"']{1,200}\3"),
     r"\1\2\3\4:" + MASK + r"\3"),
    (re.compile(r"(?<!\S)(-u|--user)(\s+|=)([^\s:\"']{1,100}):[^\s\"']{1,200}"),
     r"\1\2\3:" + MASK),
    # name=value, name: value, "name": "value" where the name smells secret.
    (re.compile(r"(?i)([\"']?" + _SECRET_NAME + r"[\"']?\s*[=:]\s*)" + _VALUE), r"\1" + MASK),
    # Prose: "password is X", "senha e X", "pwd: X". Bare "pass" only as "pass=X": in ordinary
    # prose "the final pass is done" and "my pass: all green" are common.
    (re.compile(r"(?i)\b((?:password|passwd|senha|pwd)(?:\s+(?:is|e|\u00e9)\s+|\s*[:=]\s*)"
                r"|pass\s*=\s*)(?!\[REDACTED\])" + _VALUE), r"\1" + MASK),
]
_ASSIGN = re.compile(r"(?<![A-Za-z0-9_$.\-])((?:export\s+|set\s+|\$env:)?([A-Za-z_][A-Za-z0-9_]{0,40})=)"
                     r"(?!\[REDACTED\])(" + _VALUE + r")")
_PEM_BEGIN = re.compile(r"-----BEGIN [A-Z0-9 ]{1,40}-----")
_PEM_END = re.compile(r"-----END [A-Z0-9 ]{1,40}-----")
_RUN = re.compile(r"[A-Za-z0-9_\-+/=.]{20,}")
_PIECES = re.compile(r"[-_./]")
_HEX = re.compile(r"[0-9a-fA-F]+")
_JSON_ESC = re.compile(r"\\u([0-9a-fA-F]{4})|\\([\"/])")


def _has_mixed_piece(run, n=16):
    for piece in _PIECES.split(run):
        if len(piece) >= n and any(c.isdigit() for c in piece) and any(c.isalpha() for c in piece):
            return True
    return False


def _pathlike(run):
    """docs/reports/report-2.md, a/b/c, file.name.ext: separators, no '+' or '=', short
    word pieces only."""
    if "+" in run or "=" in run or not ("/" in run or "." in run):
        return False
    return all(len(seg) <= 80 for seg in run.split("/")) and not _has_mixed_piece(run)


def _token_like(value):
    v = value.strip("\"'")
    if len(v) < 16 or not re.fullmatch(r"[A-Za-z0-9+/=_\-.]+", v):
        return False
    if _HEX.fullmatch(v) and len(v) in (40, 64):
        return False
    if _pathlike(v):
        return False
    return _has_mixed_piece(v) or v.endswith("=") or (
        any(c.isupper() for c in v) and any(c.islower() for c in v) and len(v) >= 24)


def _mask_assign(m):
    name, value = m.group(2), m.group(3)
    if _NAME_HINT.search(name) or _token_like(value):
        return m.group(1) + MASK
    return m.group(0)


def _mask_run(m):
    """One pass over every 20+ run of token characters. Keeps commit SHAs and sha256
    (pure hex of 40 or 64), UUIDs and paths; masks the rest when it looks random."""
    run = m.group(0)
    text = m.string
    s, e = m.start(), m.end()
    if _HEX.fullmatch(run) and len(run) in (40, 64):
        return run
    core = run.strip(".")
    touching = text[max(0, s - len(MASK)):s] == MASK or text[e:e + len(MASK)] == MASK
    b64 = re.sub(r"[^A-Za-z0-9+/=]", "", core)
    if touching and len(b64) >= 20 and not _pathlike(core):
        return MASK          # the rest of a key that an earlier rule cut in half
    if core.endswith("=") and len(b64.rstrip("=")) >= 20:
        return MASK          # base64 padding
    if "/" in run:
        # A path or URL: mask only the pieces that look random, keep the rest readable.
        return "/".join(MASK if _seg_token(seg) else seg for seg in run.split("/"))
    return MASK if _seg_token(run) else run


def _case_switches(s):
    return sum(1 for a, b in zip(s, s[1:]) if a.isalpha() and b.isalpha() and a.isupper() != b.isupper())


def _seg_token(seg):
    """Random-looking piece: 16+ characters mixing letters and digits, or 20+ letters and
    digits flipping case at least 4 times (base64 with no digits)."""
    if _HEX.fullmatch(seg) and len(seg) in (40, 64):
        return False
    if _has_mixed_piece(seg):
        return True
    for piece in re.split(r"[+=\-_.]", seg):
        if len(piece) >= 20 and piece.isalnum() and _case_switches(piece) >= 4:
            return True
    return False


def _mask_pem(text):
    out, pos = [], 0
    while True:
        b = _PEM_BEGIN.search(text, pos)
        if not b:
            out.append(text[pos:])
            return "".join(out)
        end = _PEM_END.search(text, b.end())
        out.append(text[pos:b.end()] + " " + MASK + " ")
        if not end:
            return "".join(out)
        out.append(end.group(0))
        pos = end.end()


def _window(text, limit):
    """Cut text to limit characters. When it was cut, the last whitespace piece is dropped
    (it may be half a secret); an unbroken run is replaced by the mask."""
    if len(text) <= limit:
        return text, False
    head = text[:limit]
    cut = max(head.rfind(" "), head.rfind("\n"), head.rfind("\t"))
    head = head[:cut] if cut > 0 else MASK
    return head + " ...", True


def _decode(text):
    if "%" in text:
        try:
            from urllib.parse import unquote
            text = unquote(text, errors="replace")
        except Exception:
            pass
    if "\\" in text:
        text = _JSON_ESC.sub(lambda m: chr(int(m.group(1), 16)) if m.group(1) else m.group(2), text)
    return text


def redact(text):
    """Mask anything that looks like a credential. Best effort, not a guarantee.
    Used by cap(), so every text field the hook or the backfill writes passes here."""
    if not text:
        return text
    if not isinstance(text, str):
        text = str(text)
    text, _ = _window(text, REDACT_LIMIT)
    text = _decode(text)
    if "-----BEGIN" in text:
        text = _mask_pem(text)
    for pat, repl in _REDACTIONS:
        text = pat.sub(repl, text)
    text = _ASSIGN.sub(_mask_assign, text)
    return _RUN.sub(_mask_run, text)


def cap(text, n=TEXT_CAP):
    """Bounded, redacted, single-line text. The raw input is cut to 2x the cap BEFORE any
    other work, so a huge paste costs the same as a short one."""
    if text is None:
        return None
    if not isinstance(text, str):
        text = str(text)
    text, _ = _window(text, 2 * n)
    text = redact(" ".join(text.split()))
    return text if len(text) <= n else text[: n - 3] + "..."


def make_id(session, kind, anchor):
    """Dedupe id shared by hook and backfill: session id, kind and an anchor that both
    sides can see (prompt id, last assistant message uuid, agent id)."""
    raw = "%s|%s|%s" % (session or "", kind, anchor or "")
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def norm_path(p):
    """A path as a comparable key: one Unicode form (composed), back slashes, no trailing
    slash, case folded. So a folder written with a composed accent and the same folder
    written with a decomposed one match, and so do two spellings that differ only in case."""
    if not p:
        return ""
    return unicodedata.normalize("NFC", str(p)).replace("/", "\\").rstrip("\\").casefold()


def encode_dir(path):
    """Claude Code names a session folder after the launch folder with every character
    that is not a basic letter or digit turned into '-'. A character outside the basic
    plane (an emoji) counts as two there, so it gives two dashes. The path is taken as
    written, never normalized: the launch name was made from the folder as written."""
    return "".join(c if c.isascii() and c.isalnum() else "-" * (2 if ord(c) > 0xFFFF else 1)
                   for c in str(path or "")).lower()


def _forms(text):
    """text as written and in its two Unicode forms (composed and decomposed). A set, so
    plain basic text is tried once."""
    text = str(text or "")
    return {text, unicodedata.normalize("NFC", text), unicodedata.normalize("NFD", text)}


def text_path(v):
    """v as text when it is a path (text, or a path object such as the backfill's), else None.
    A transcript path that is a number, a list or anything else is treated as missing, so the
    event's own line is never lost (and a number is never opened as a file handle)."""
    if isinstance(v, os.PathLike):
        v = os.fspath(v)
    return v if isinstance(v, str) and v else None


def launch_of(transcript_path):
    """Encoded launch folder of a session from its transcript path. A workspace opened
    inside ~/.claude/projects/<encoded> is treated as <encoded> itself."""
    transcript_path = text_path(transcript_path)
    if not transcript_path:
        return None
    p = Path(transcript_path)
    name = p.parent.name
    if name == "subagents":
        name = p.parent.parent.parent.name
    low = name.lower()
    marker = "-claude-projects-"
    if marker in low:
        low = low.split(marker, 1)[1]
    return low or None


def _map_cwd(cwd, project_map):
    c = norm_path(cwd)
    if c.startswith("\\") and len(c) > 2 and c[2] == "\\":
        c = c[1] + ":" + c[2:]          # /c/Users/... from Git Bash
    if not c:
        return "unassigned"
    best, best_len = "unassigned", -1
    for entry in project_map or []:
        for folder in entry.get("folders") or []:
            f = norm_path(folder)
            if f and (c == f or c.startswith(f + "\\")) and len(f) > best_len:
                best, best_len = entry.get("id") or "unassigned", len(f)
    return best


def _map_launch(launch, project_map):
    """(project id, exact) for a launch name. Each board folder is tried as written and in
    its two Unicode forms; the longest match wins. exact: the launch name IS the folder's
    name, not only a name that starts with it."""
    if not launch:
        return "unassigned", False
    best, best_len, exact = "unassigned", -1, False
    for entry in project_map or []:
        for folder in entry.get("folders") or []:
            for form in _forms(str(folder).rstrip("\\/")):
                f = encode_dir(form)
                if f and (launch == f or launch.startswith(f + "-")) and len(f) > best_len:
                    best, best_len, exact = entry.get("id") or "unassigned", len(f), launch == f
    return best, exact


def _trim(path):
    """path without the slash at its end. A root keeps its slash ("C:\\", "/"): the launch
    name of a chat opened in a drive's root is made from the root as written ("c--")."""
    path = str(path or "")
    drive, tail = ntpath.splitdrive(path)
    return drive + (tail.rstrip("\\/") or tail[:1])


def _is_launch_folder(cwd, launch):
    """True when cwd is the folder the chat was opened in: its name, in any of the three
    forms, encodes to the launch name."""
    if not cwd or not launch:
        return False
    return any(encode_dir(_trim(form)) == launch for form in _forms(cwd))


def own_folder(cwd, launch):
    """The chat's own folder (the folder it was opened in), found from the working folder
    with text only, no disk: the nearest folder at cwd or above it whose name, in any of
    the three forms, encodes to the launch name. None when there is none: the chat moved
    out of the folder it was opened in. With no launch name the working folder is all there
    is, so cwd itself.
    Twin names are accepted: two folders whose names give one launch name ("a b" and "a-b",
    or one letter with two different accents) cannot be told apart from the name, so a chat
    that moved from one twin into the other takes the twin for its own folder."""
    if not cwd:
        return None
    if not launch:
        return cwd
    for form in [cwd] + sorted(_forms(cwd) - {cwd}):
        p = _trim(form)
        while p:
            if encode_dir(p) == launch:
                return p
            up = _trim(p[:max(p.rfind("\\"), p.rfind("/")) + 1])
            if up == p:
                break
            p = up
    return None


def _drive_type(root):
    """What Windows calls the drive of root ("C:\\"): 3 a fixed local disk, 4 a network
    drive, 2 a removable one, 1 no such drive. Read from the PC's own drive table: no disk
    and no network is touched."""
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))


def walkable(folder):
    """True when folder and the folders above it may be opened to look for an id file. Asked
    before every such walk: a network folder that does not answer would hold the hook for
    many seconds. Never walked: a path that starts with two slashes of either kind (a
    network share), and a drive letter Windows does not call a fixed local disk. Text and
    the drive table only. Any trouble here means no walk."""
    try:
        s = str(folder or "").replace("/", "\\")
        if not s or s.startswith("\\\\"):
            return False
        if s[1:2] == ":":
            return _drive_type(s[:2] + "\\") == 3
        return True
    except Exception:
        return False


def map_project(cwd, project_map, launch=None):
    """Project id for an event. The launch folder (where the session was opened) wins,
    because cwd drifts while Claude changes directories. Fall back to cwd, longest folder
    prefix, case-insensitive, on a folder boundary.
    One case where the launch name does not win: it only starts with the project's folder
    name (every accented letter and every space is a dash there, so a folder "Caf" looks
    like the start of a longer name with an accented letter after it) while cwd is still
    the launch folder itself and does not sit inside that project's folder. Then cwd
    decides."""
    pid, exact = _map_launch(launch, project_map)
    if pid != "unassigned" and not exact and _is_launch_folder(cwd, launch):
        own = [e for e in project_map or [] if (e.get("id") or "unassigned") == pid]
        if _map_cwd(cwd, own) == "unassigned":
            pid = "unassigned"
    if pid == "unassigned":
        pid = _map_cwd(cwd, project_map)
    return pid


def load_project_map(data_dir):
    """Prefer the JSON map the scanner writes (stdlib, fast). Fall back to projects.yaml
    when PyYAML is importable. Return [] when neither works."""
    data_dir = Path(data_dir)
    try:
        with open(data_dir / "project-map.json", "r", encoding="utf-8") as f:
            return json.load(f).get("projects") or []
    except Exception:
        pass
    try:
        import yaml  # noqa: only used when the JSON map is missing
        with open(data_dir / "projects.yaml", "r", encoding="utf-8") as f:
            doc = yaml.safe_load(f) or {}
        return [{"id": p.get("id"), "folders": p.get("folders") or []}
                for p in doc.get("projects") or [] if isinstance(p, dict)]
    except Exception:
        return []


_PLACING = []                         # [the module, or None] once it was looked for


def placing():
    """server/placing.py, loaded by its path (the one file the server uses too, never a
    copy), or None when it cannot be loaded. Once per run."""
    if not _PLACING:
        mod = None
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("cos_placing", HERE.parent / "server" / "placing.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except Exception:
            mod = None
        _PLACING.append(mod)
    return _PLACING[0]


def placed(ev, project_map, launch, log_path=None):
    """What the project's id file or a remembered placement says about this event: a project
    id, "unassigned" for a chat left out by hand, or None when they say nothing. The same
    lookup the server does when it reads the log (server/placing.py, Resolver.resolve), in
    its order, on the chat's own folder (own_folder: the folder it was opened in, never the
    folder it works in now, which drifts):
    1. the id file at the chat's own folder or above it, when it names a board project (case
       ignored) and neither a project's own folder nor a placed folder sits deeper there;
       only when that folder may be walked (walkable);
    2. the chat's own entry in data/placements.json (left out, or its project);
    3. the deepest placed folder that holds the chat's own folder, unless a project's own
       folder sits deeper.
    A chat that moved out of the folder it was opened in has no own folder here: 1 and 3 are
    skipped, so the launch name decides (map_project), as it did before this lookup.
    log_path: the log; data/placements.json is read next to it (no log path, no placements)."""
    P = placing()
    if P is None:
        return None
    ids, own_folders = {}, {}
    for entry in project_map or []:
        pid = entry.get("id")
        if isinstance(pid, str) and pid:
            pid = ids.setdefault(pid.lower(), pid)
            own_folders.setdefault(pid, []).extend(entry.get("folders") or [])
    own = own_folder(text_path(ev.get("cwd")), launch)
    doc = P.load(Path(log_path).parent) if log_path is not None else P.empty()
    own_d = P.own_folder_project(own, own_folders)[1] if own else 0
    pl, pl_d = P.placed_project(own, doc) if own else (None, 0)
    pl = ids.get(str(pl).lower()) if pl else None
    if not pl:
        pl_d = 0
    if own and walkable(own):
        home = os.environ.get("COS_HOME") or str(Path.home())
        got, holder = P.find_id(own, home)
        if got and got.lower() in ids and P._depth(P._key(holder)) >= max(pl_d, own_d):
            return ids[got.lower()]
    session = ev.get("session_id")
    chat = doc["chats"].get(session) if isinstance(session, str) else None
    if isinstance(chat, dict) and chat.get("left_out") is True:
        return "unassigned"
    if isinstance(chat, dict) and isinstance(chat.get("project"), str) and chat["project"].lower() in ids:
        return ids[chat["project"].lower()]
    if pl and pl_d >= own_d:
        return pl
    return None


def line_project(ev, project_map, launch, log_path=None):
    """The project one event's line is stored under: the id file or a remembered placement
    (placed), else map_project (the launch folder, then the working folder). Any trouble in
    the first part gives map_project's answer, never an error. Every line of one event gets
    the same answer; the file a tool call edits is never asked."""
    try:
        pid = placed(ev, project_map, launch, log_path)
    except Exception:
        pid = None
    return pid or map_project(ev.get("cwd"), project_map, launch)


def content_blocks(msg):
    c = (msg or {}).get("content")
    if isinstance(c, str):
        return [{"type": "text", "text": c}]
    return c if isinstance(c, list) else []


def is_prompt_line(d):
    """A user line that opens a turn: not a tool result, not meta, not a sidechain."""
    if d.get("type") != "user" or d.get("isMeta") or d.get("isSidechain"):
        return False
    blocks = content_blocks(d.get("message"))
    if not blocks:
        return False
    return not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in blocks)


def prompt_text(d):
    parts = [b.get("text", "") for b in content_blocks(d.get("message"))
             if isinstance(b, dict) and b.get("type") == "text"]
    return "\n".join(p for p in parts if p)


def is_human_prompt(d):
    if not is_prompt_line(d):
        return False
    origin = d.get("origin")
    if isinstance(origin, dict) and origin.get("kind"):
        return origin.get("kind") == "human"
    text = prompt_text(d).lstrip()
    return bool(text) and not text.startswith("<")


def project_folders(project_map, pid):
    for entry in project_map or []:
        if entry.get("id") == pid:
            return entry.get("folders") or []
    return []


def short_path(fp, folders=()):
    """A file as a fact: the path relative to the project folder when it is inside one,
    else the base name only. Never a full outside path. Redacted as a second layer."""
    if not fp:
        return None
    raw = str(fp).replace("\\", "/")
    low = raw.lower().rstrip("/")
    for folder in folders or ():
        f = str(folder).replace("\\", "/").rstrip("/")
        if f and low.startswith(f.lower() + "/"):
            return redact(raw[len(f) + 1:])[:200]
    return redact(raw.rsplit("/", 1)[-1])[:120]


def inside(fp, folders=()):
    """True when the file is inside one of the project's folders (short_path then gives its
    path relative to that folder)."""
    low = str(fp or "").replace("\\", "/").lower().rstrip("/")
    for folder in folders or ():
        f = str(folder).replace("\\", "/").rstrip("/").lower()
        if f and low.startswith(f + "/"):
            return True
    return False


# The phase marker (M7 Step 4b): exactly one command, "python tools/phase.py 3 7" (any python,
# py, a quoted or full path to tools/phase.py, nothing chained after it). Only the two numbers
# are kept; the command itself is never stored.
# M7 Step 4b round 2 (S2): the forms agents really type are accepted too, still as one whole
# command: an optional leading 'cd <folder> &&' (or ';'), environment assignments
# ('PYTHONDONTWRITEBYTECODE=1'), interpreter flags ('-I', '-B', '-u'), an absolute or relative path
# to tools/phase.py. Outside the one '&&' or ';' after the cd, no shell mark at all (&, |, ;, $,
# backtick, <, >, a bracket or a line break), and nothing may follow the two numbers.
_QUOTED = r"""(?:"[^"\r\n]{1,260}"|'[^'\r\n]{1,260}')"""
# M7 Step 4b round 3 (item 8): a bare word may hold a bash escaped space or bracket ("My\ Shop",
# "\(old\)"), as a bash path to a folder with spaces does.
_BARE = r"""(?:\\[ ()]|[^\s"'])"""
_PATHCH = r"""(?:\\[ ()]|[^"\s])"""
_CD = r"(?P<cd>\s*cd(?:\s+/d)?\s+(?:" + _QUOTED + "|" + _BARE + r"{1,260}?)\s*(?:&&|;))?"
_ENV = r"(?:[A-Za-z_][A-Za-z0-9_]{0,40}=(?:" + _QUOTED + "|" + _BARE + r"{0,100})\s+){0,6}"
# round 3 (item 8): "py -3" and "py -3.12" too
_PY = (r"""(?:"(?:[^"]{0,200}[/\\])?python[w]?3?(?:\.exe)?"|(?:""" + _PATHCH + r"""{0,200}[/\\])?python[w]?3?(?:\.exe)?"""
       r"""|py(?:\s+-3(?:\.[0-9]{1,2})?)?)""")
# round 3 (item 8): "-X utf8" and "-W ignore" (a flag with one word after it) too
_FLAGS = r"(?:\s+(?:-[BEIOPRSqsu]{1,4}|-[XW]\s*[A-Za-z0-9_.:=\-]{1,60}))*"
_SCRIPT = (r"""(?:"(?:[^"]{0,200}[/\\])?tools[/\\]phase\.py"|(?:""" + _PATHCH + r"""{0,200}[/\\])?tools[/\\]phase\.py)""")
_PHASE_CMD = re.compile(_CD + r"\s*" + _ENV + _PY + _FLAGS + r"\s+" + _SCRIPT + r"\s+(?P<done>[0-9]{1,2})\s+(?P<total>[0-9]{1,2})\s*", re.I)
_SHELL_MARK = re.compile(r"[&|;$`<>(){}\r\n]")
_ESCAPED = re.compile(r"\\[ ()]")
_QUOTED_PART = re.compile(r""""[^"\r\n]*"|'[^'\r\n]*'""")


def _calm(text):
    """The text with the brackets that are only part of a path taken out (round 3, item 8): an
    escaped space or bracket ("My\\ \\(old\\)"), and a bracket inside quotes ("C:/Program Files
    (x86)"). Every other shell mark stays, inside quotes too ("$(...)", "a;b")."""
    text = _ESCAPED.sub("_", text)
    return _QUOTED_PART.sub(lambda m: m.group(0).replace("(", "_").replace(")", "_"), text)


def phase_mark(command):
    """(done, total) when command is the phase marker with 1 <= done <= total <= 99, else None."""
    if not isinstance(command, str) or len(command) > 400:
        return None
    # round 3 (item 8): a line break (or spaces) at the very end is not a second command
    command = command.rstrip(" \t\r\n")
    m = _PHASE_CMD.fullmatch(command)
    if not m:
        return None
    cd = m.group("cd") or ""
    if _SHELL_MARK.search(_calm(cd.rstrip().rstrip("&;"))) or _SHELL_MARK.search(_calm(command[len(cd):])):
        return None
    done, total = int(m.group("done")), int(m.group("total"))
    return (done, total) if 1 <= done <= total <= 99 else None


# M7 Step 4b.1 (the owner's yes, 2026-11-01): the review verdict, "python tools/verdict.py pass" or
# "python tools/verdict.py sent-back", in the same whole-command forms as the phase marker. Only the
# fixed word ("pass" or "sent_back") is kept; the command itself is never stored.
# M7 Step 10: with its counts, "pass --notes 2" or "sent-back --must 1 --notes 3" (0 to 99, any order,
# each once). Only the two numbers are kept. "pass --must N" (N above 0) and "sent-back --must 0" are
# refused by the tool, so they are no verdict here either. A plain "sent-back" (no --must) still is.
_VSCRIPT = (r"""(?:"(?:[^"]{0,200}[/\\])?tools[/\\]verdict\.py"|(?:""" + _PATHCH + r"""{0,200}[/\\])?tools[/\\]verdict\.py)""")
_VERDICT_CMD = re.compile(_CD + r"\s*" + _ENV + _PY + _FLAGS + r"\s+" + _VSCRIPT + r"\s+(?P<word>pass|sent[-_]back)"
                          + r"(?P<opts>(?:\s+--(?:must|notes)\s+[0-9]{1,2}){0,2})\s*", re.I)
_VERDICT_OPT = re.compile(r"--(must|notes)\s+([0-9]{1,2})", re.I)


def _verdict_parts(command):
    """(word, {"must": n, "notes": n} with only the counts given) when command is the verdict command,
    else None."""
    if not isinstance(command, str) or len(command) > 400:
        return None
    command = command.rstrip(" \t\r\n")
    m = _VERDICT_CMD.fullmatch(command)
    if not m:
        return None
    cd = m.group("cd") or ""
    if _SHELL_MARK.search(_calm(cd.rstrip().rstrip("&;"))) or _SHELL_MARK.search(_calm(command[len(cd):])):
        return None
    word = "pass" if m.group("word").lower() == "pass" else "sent_back"
    counts = {}
    for key, val in _VERDICT_OPT.findall(m.group("opts") or ""):
        key = key.lower()
        if key in counts:
            return None                      # the same count twice: the tool refuses it
        counts[key] = int(val)
    if word == "pass" and counts.get("must", 0) > 0:
        return None                          # a pass has no must-fix items: the tool refuses it
    if word == "sent_back" and counts.get("must") == 0:
        return None                          # a sent back needs at least one must-fix: the tool refuses it
    return word, counts


def verdict_mark(command):
    """ "pass" or "sent_back" when command is the verdict command, else None."""
    got = _verdict_parts(command)
    return got[0] if got else None


def verdict_counts(command):
    """{"must": n, "notes": n} with only the counts the verdict command gives (an empty dict for the
    plain word), or None when command is not the verdict command."""
    got = _verdict_parts(command)
    return dict(got[1]) if got else None


# M7 Step 4b round 3 (item 1): the test runners the board can name ("waiting: its own test run").
# Only whether the command is one of them is kept, never the command.
# Round 4 (item 4): the runner word counts only as a whole command token: it starts at the start,
# after a space, a path separator, a quote or a chain sign (& ; | or an opening bracket), and it ends
# at the end, a space, a quote, a chain sign, a redirect (< >) or a colon ("npm run test:unit").
# So "cat notes/pytest-ideas.md" or "echo unittest-notes" is never a test run; "grep pytest file.txt" still reads as one (a search word
# the board cannot tell from the runner without reading the command's meaning).
# M7 Step 4b.1 (item A7, 4b open item 7): a colon ends the runner word only in the npm form, and only
# before a script name ("npm run test:unit"); after any other runner word, or before a space, it is
# the end of a word in an argument ("echo pytest: ideas" is never a test run).
_TOKEN_START = r"(?:^|(?<=[\s/\\&;|\"'(]))"
_TOKEN_END = r"(?=$|[\s&;|\"')<>])"
_SCRIPT_END = r"(?=$|[\s&;|\"')<>]|:[A-Za-z0-9_.\-])"
TEST_RUNNER = re.compile(r"(?i)" + _TOKEN_START
                         + r"(?:(?:run_tests\.cmd|run_unit\.py|run_e2e\.py|-m\s+unittest|pytest"
                         + r"|(?:go|cargo)\s+test)" + _TOKEN_END
                         + r"|(?:npm|pnpm|yarn)\s+(?:run\s+)?test" + _SCRIPT_END + r")")


def is_test_runner(command):
    return isinstance(command, str) and len(command) <= 4000 and bool(TEST_RUNNER.search(command))


def tool_facts(name, inp, folders=()):
    """Facts about one tool call. Never the command, pattern, URL, query or any input
    body: only a file path (relative or base name), a sub-agent type or a skill name.
    M7 Step 4b: a file outside the project's folders (only its base name is kept) also gets
    "outside": true, so two runs writing scratch files of the same name in their own folders
    are never taken for two runs editing one file."""
    if not isinstance(inp, dict):
        return {}
    for key in ("file_path", "notebook_path"):
        if inp.get(key):
            out = {"file": short_path(inp[key], folders)}
            if not inside(inp[key], folders):
                out["outside"] = True
            return out
    if name in ("Bash", "PowerShell"):
        got = phase_mark(inp.get("command"))
        out = {"phase": list(got)} if got else {}
        # M7 Step 4b.1: the review verdict, a fixed word only; Step 10: and its counts, numbers only
        got = _verdict_parts(inp.get("command"))
        if got:
            out["verdict"] = got[0]
            for key in ("must", "notes"):
                if key in got[1]:
                    out["verdict_" + key] = got[1][key]
        # M7 Step 4b round 3 (item 1): a command started in the background is a plain fact,
        # "bg": true, never its text; "bg_tests": true when it is a test runner (TEST_RUNNER).
        if inp.get("run_in_background") is True:
            out["bg"] = True
            if is_test_runner(inp.get("command")):
                out["bg_tests"] = True
        return out
    if name in ("Agent", "Task") and inp.get("subagent_type"):
        return {"subagent_type": redact(str(inp["subagent_type"]))[:40]}
    if name == "Skill" and inp.get("skill"):
        return {"skill": redact(str(inp["skill"]))[:60]}
    return {}


def make_label(files=0, commits=0, tools=0):
    """A card label built from counts only, never from text."""
    parts = []
    if files:
        parts.append("%d file%s edited" % (files, "" if files == 1 else "s"))
    if commits:
        parts.append("%d commit%s" % (commits, "" if commits == 1 else "s"))
    if tools:
        parts.append("%d tool call%s" % (tools, "" if tools == 1 else "s"))
    return ", ".join(parts) or "reply"


def summarize_turn(lines):
    """Given the parsed transcript lines of one turn (everything after the prompt line),
    return the reply FACTS, or None when the turn has no assistant line yet. Text is only
    measured (text_chars), never kept. files holds raw paths; callers shorten them."""
    last = None
    model = None
    text_chars = 0
    tools, files, commits = {}, [], 0
    for d in lines:
        if d.get("type") != "assistant":
            continue
        last = d
        msg = d.get("message") or {}
        m = msg.get("model")
        if m and m != "<synthetic>":
            model = m
        for b in content_blocks(msg):
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                text_chars += len(b.get("text") or "")
            elif b.get("type") == "tool_use":
                name = b.get("name") or "?"
                tools[name] = tools.get(name, 0) + 1
                inp = b.get("input") or {}
                if name in FILE_TOOLS:
                    fp = inp.get("file_path") or inp.get("notebook_path")
                    if fp and fp not in files:
                        files.append(fp)
                if name in ("Bash", "PowerShell"):
                    if "git commit" in str(inp.get("command") or ""):
                        commits += 1
    if last is None:
        return None
    return {
        "anchor": last.get("uuid"),
        "ts": norm_ts(last.get("timestamp")),
        "model": model,
        "files": files,
        "commits": commits,
        "tools": tools,
        "text_chars": text_chars,
    }


def reply_facts(facts, folders=()):
    """The stored part of a reply or agent_stop: counts, model, short file paths, label."""
    files = []
    for fp in facts.get("files", []):
        sp = short_path(fp, folders)
        if sp and sp not in files:
            files.append(sp)
    tools = facts.get("tools", {})
    return {
        "model": facts.get("model"),
        "files": files,
        "commits": facts.get("commits", 0),
        "tools": tools,
        "text_chars": facts.get("text_chars", 0),
        "label": make_label(len(files), facts.get("commits", 0), sum(tools.values())),
    }


def short_description(desc, limit=60):
    """Sub-agent descriptions come from meta.json. Kept only when short, and redacted;
    otherwise None (the agent type alone is stored)."""
    if not desc or not isinstance(desc, str):
        return None
    desc = " ".join(desc.split())
    if len(desc) > limit:
        return None
    return redact(desc)


def tail_lines(path, nbytes=TAIL_BYTES):
    """Parsed JSON objects from the last nbytes of a JSONL file. The first partial line and
    any torn or unparsable line are skipped."""
    out = []
    if not text_path(path):
        return out                    # not a path (a number would open a file handle)
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = max(0, size - nbytes)
            f.seek(start)
            chunk = f.read()
    except Exception:
        return out
    raw_lines = chunk.split(b"\n")
    if start > 0 and raw_lines:
        raw_lines = raw_lines[1:]
    for raw in raw_lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def last_turn(lines):
    """The lines after the last prompt line (the current turn)."""
    start = 0
    for i, d in enumerate(lines):
        if is_prompt_line(d):
            start = i + 1
    return lines[start:]


# A run id, a parent run id or a workflow run id: letters, digits, "_" and "-" only, so it is
# safe inside a file name and holds no text.
_RUN_ID = re.compile(r"[A-Za-z0-9_\-]{1,64}")
WORKFLOW_RUNS_MAX = 200         # workflow run folders looked at per call (newest names last)


def run_id(v):
    """v when it is a plain run id, else None."""
    return v if isinstance(v, str) and _RUN_ID.fullmatch(v) else None


def _meta_dirs(transcript_path, session_id):
    out = []
    for d in (Path(transcript_path).parent / str(session_id) / "subagents",
              Path(transcript_path).with_suffix("") / "subagents"):
        if str(d) not in [str(x) for x in out]:
            out.append(d)
    return out


def read_meta(transcript_path, session_id, agent_id):
    """Sub-agent meta.json lives at <session dir>/<session id>/subagents/agent-<id>.meta.json.
    A workflow agent's lives one level down, in subagents/workflows/<workflow run>/; its facts
    then also carry "workflowRun", the name of that folder. {} when there is none (Claude Code
    writes the file a moment after SubagentStart)."""
    transcript_path = text_path(transcript_path)
    if not transcript_path or not run_id(agent_id):
        return {}
    name = "agent-%s.meta.json" % agent_id
    dirs = _meta_dirs(transcript_path, session_id)
    for d in dirs:
        try:
            with open(d / name, "r", encoding="utf-8") as f:
                return clean_meta(json.load(f))
        except Exception:
            continue
    for d in dirs:
        try:
            runs = sorted(p.name for p in (d / "workflows").iterdir())
        except Exception:
            continue
        for run in reversed(runs[-WORKFLOW_RUNS_MAX:]):
            try:
                with open(d / "workflows" / run / name, "r", encoding="utf-8") as f:
                    meta = clean_meta(json.load(f))
            except Exception:
                continue
            if meta:
                meta["workflowRun"] = run_id(run)
            return meta
    return {}


def short_value(v, n=60):
    """A short plain string from a scalar, else None (lists and objects are dropped)."""
    if isinstance(v, bool) or v is None or not isinstance(v, (str, int, float)):
        return None
    return cap(str(v), n) or None


def _depth(v):
    """spawnDepth as a whole number from 0 to 99, else None."""
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 99:
        return None
    return v


def clean_meta(d):
    """Only the facts we use from meta.json: three short strings (agentType, description,
    model), and the run's place in the tree (M7 Step 4a): parentAgentId (a run id, missing for a
    run launched by the main chat) and spawnDepth (1 for a run the main chat launched). A
    workflow agent's workflowPhase is a title and is never kept (2026-10-29). Anything
    that is not a JSON object (a list, a number) gives empty facts, never an error."""
    if not isinstance(d, dict):
        return {}
    desc = d.get("description")
    return {"agentType": short_value(d.get("agentType")),
            "description": desc if isinstance(desc, str) else None,
            "model": short_value(d.get("model")),
            "parentAgentId": run_id(d.get("parentAgentId")),
            "spawnDepth": _depth(d.get("spawnDepth"))}


def tree_facts(meta):
    """The run's place in the tree, as stored on a line (M7 Step 4a), or {} when no meta was
    read. parent: the parent run's id, or None for a run the main chat launched (level 1, and
    every workflow agent); depth: spawnDepth. A workflow agent also gets workflow (its workflow
    run folder, an id); its phase name is never stored. The keys are there only when the meta
    file was read, so a reader can tell "launched by the main chat" (parent None) from "not
    known yet" (no key)."""
    if not meta:
        return {}
    out = {"parent": meta.get("parentAgentId"), "depth": meta.get("spawnDepth")}
    if meta.get("workflowRun"):
        out["workflow"] = meta.get("workflowRun")
    return out


def meta_logged(log_path, agent, nbytes=TAIL_BYTES):
    """True when the tail of the log already holds this run's place in the tree: an
    agent_start, agent_meta or agent_stop line of the run with a "depth" key. A byte search,
    no JSON parse, so it stays fast on every tool call. A line beyond the tail is not seen; the
    agent_meta line written again then has the same id and the reader keeps one."""
    return run_logged(log_path, agent, nbytes)[0]


NOTICES_MAX = 99


def _is_notice(d):
    origin = d.get("origin")
    return isinstance(origin, dict) and origin.get("kind") == "task-notification"


NOTICE_TAIL_BYTES = 2 * 1024 * 1024   # how far back a SubagentStop looks for notices of its turn


NOTICE_SCAN_MAX_BYTES = 32 * 1024 * 1024   # M7 Step 4b.2 (item I.2): the farthest back a turn's opening is looked for


def _opens_turn(d):
    return d.get("type") == "user" and isinstance(d.get("origin"), dict)


def origin_lines(path, nbytes=NOTICE_TAIL_BYTES, max_bytes=NOTICE_SCAN_MAX_BYTES):
    """The transcript's lines that carry an origin (a wake, a message, a queued notice), parsed, from
    its last nbytes: a byte search first, so only those few lines are parsed (a turn can be megabytes
    of tool output). None when there is no transcript or it cannot be read.
    M7 Step 4b.2 (item I.2): when the last nbytes hold no line that opens a turn (a user line with an
    origin) and the file goes further back, the turn began earlier: the look goes back 4 times as far
    each time, up to max_bytes. If the turn's opening is still not found before the file's start,
    None (the count is not known, so the stop line carries none and the board keeps its rule before),
    never a count that misses the notice that woke the run."""
    while True:
        got = _origin_chunk(path, nbytes)
        if got is None:
            return None
        lines, whole = got
        if whole or any(_opens_turn(d) for d in lines):
            return lines
        if nbytes >= max_bytes:
            return None
        nbytes = min(max_bytes, nbytes * 4)


def _origin_chunk(path, nbytes):
    """(origin lines of the last nbytes, True when that is the whole file), or None."""
    if not text_path(path):
        return None
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = max(0, size - nbytes)
            f.seek(start)
            chunk = f.read()
    except Exception:
        return None
    raw_lines = chunk.split(b"\n")
    if start > 0 and raw_lines:
        raw_lines = raw_lines[1:]
    out = []
    for raw in raw_lines:
        # M7 Step 4b.2.1 round 2 (option c, the owner's yes): the lines of a tool result Claude Code moved to
        # the background are kept too (turn_moved counts them); they carry no origin, so turn_notices
        # never sees them
        if b'"origin"' not in raw and MOVED_NEEDLE not in raw:
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out, start == 0


def turn_notices(lines):
    """M7 Step 4b.1 round 3 (item 7): the number of the run's own background command notices in its
    turn now ending (lines: origin_lines of its transcript). The turn opens at its last user line with an
    origin (a wake: by a notice, or by a message; the first turn has none, so the whole tail). Counted: that
    wake when it is a notice (one per own notice when the line joins several; the SubagentStart hook can
    run before Claude Code writes it, so it is counted here, at the stop), then every queued notice that
    reached the run while it worked (an attachment whose origin is a task notification). Counted only:
    no text, no id is kept."""
    start = max([i for i, d in enumerate(lines) if d.get("type") == "user" and isinstance(d.get("origin"), dict)] or [-1])
    n = 0
    if start >= 0 and _is_notice(lines[start]):
        own = lines[start].get("joinedNoticeOwn")
        n += sum(1 for x in own if x is True) if isinstance(own, list) else 1
    for d in lines[start + 1:]:
        a = d.get("attachment")
        if d.get("type") == "attachment" and isinstance(a, dict) and _is_notice(a):
            n += 1
    return min(n, NOTICES_MAX)


MOVED_TEXT = "Command was moved to the background"
MOVED_NEEDLE = MOVED_TEXT.encode("ascii")


def _moved_block(b):
    """True for a tool_result block whose text STARTS with Claude Code's own notice that it moved a
    foreground command to the background (a result that merely quotes those words, say a file read,
    does not start with them)."""
    if not isinstance(b, dict) or b.get("type") != "tool_result":
        return False
    c = b.get("content")
    if isinstance(c, list):
        c = next((x.get("text") for x in c if isinstance(x, dict) and x.get("type") == "text"), None)
    return isinstance(c, str) and c.lstrip().startswith(MOVED_TEXT)


def turn_moved(lines, fallback_ts=None):
    """M7 Step 4b.2.1 round 2 (option c, 2026-11-07): the times of the run's (or chat's) foreground
    commands that Claude Code MOVED to the background in the turn now ending (lines: origin_lines of its
    transcript), each as the time of the tool result that said so. The hook counts a background start
    only when a command was launched in the background (PreToolUse, "bg": true); a moved command had no
    such start, but its end notice was still counted as an end, so the 5b round 5 critic read "finished"
    while its tests still ran. Counted here, at the stop, so the server can match the later end to it.
    The turn opens as in turn_notices (its last user line with an origin; none: the whole tail). Times
    only: no text, no id, no command is kept. A result with no time gets fallback_ts (the stop's)."""
    start = max([i for i, d in enumerate(lines) if _opens_turn(d)] or [-1])
    out = []
    for d in lines[start + 1:]:
        if d.get("type") != "user":
            continue
        n = sum(1 for b in content_blocks(d.get("message")) if _moved_block(b))
        if n:
            ts = norm_ts(d.get("timestamp")) or fallback_ts
            if isinstance(ts, str):
                out.extend([ts] * n)
    return out[:NOTICES_MAX]


START_TAIL_BYTES = 1024 * 1024    # how far back a SubagentStart looks for the run's own start


def start_logged(log_path, agent, nbytes=START_TAIL_BYTES):
    """True when the log's tail already holds an agent_start line of this run: the agent was
    resumed (M7 Step 4b, 4a open item 6). A byte search, no JSON parse, only at SubagentStart
    (rare); False when the log cannot be read."""
    if not log_path or not run_id(agent):
        return False
    needle = ('"agent": %s' % json.dumps(agent)).encode("ascii", "backslashreplace")
    try:
        with open(log_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - nbytes))
            chunk = f.read()
    except Exception:
        return False
    for raw in chunk.split(b"\n"):
        if needle in raw and b'"kind": "agent_start"' in raw:
            return True
    return False


def run_logged(log_path, agent, nbytes=TAIL_BYTES):
    """(tree, model) for one run, from one read of the log's tail: tree as meta_logged says
    it; model is True when a line of the run already carries a full model id ("model":
    "claude-..."), round 3, N2. A byte search, no JSON parse. (False, False) when the log
    cannot be read."""
    needle = ('"agent": %s' % json.dumps(agent)).encode("ascii", "backslashreplace")
    try:
        with open(log_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - nbytes))
            chunk = f.read()
    except Exception:
        return False, False
    tree = model = False
    for raw in chunk.split(b"\n"):
        if needle not in raw:
            continue
        if b'"depth": ' in raw and (
                b'"kind": "agent_meta"' in raw or b'"kind": "agent_start"' in raw
                or b'"kind": "agent_stop"' in raw):
            tree = True
        if b'"model": "claude-' in raw:
            model = True
    return tree, model


# A full model id as a transcript's assistant line names it ("claude-fable-5-1"): letters,
# digits, "." and "-" only, at most 60 characters. "<synthetic>" and aliases never match.
_MODEL_ID = re.compile(r"claude-[a-z0-9][a-z0-9.\-]{0,52}")


def run_transcript(transcript_path, session_id, agent_id):
    """The run's own transcript, agent-<id>.jsonl, next to its meta file: in the session's
    subagents folder, or for a workflow agent in subagents/workflows/<workflow run>/. None
    when it is not there (round 3, N2)."""
    transcript_path = text_path(transcript_path)
    if not transcript_path or not run_id(agent_id):
        return None
    name = "agent-%s.jsonl" % agent_id
    dirs = _meta_dirs(transcript_path, session_id)
    for d in dirs:
        if (d / name).is_file():
            return d / name
    for d in dirs:
        try:
            runs = sorted(p.name for p in (d / "workflows").iterdir())
        except Exception:
            continue
        for run in reversed(runs[-WORKFLOW_RUNS_MAX:]):
            if run_id(run) and (d / "workflows" / run / name).is_file():
                return d / "workflows" / run / name
    return None


def run_model(path, nbytes=TAIL_BYTES):
    """The full model id of the newest assistant line in the last nbytes of a run's
    transcript ("claude-fable-5-1"), or None when none can be read yet. Never an alias and
    never a guess (round 3, N2)."""
    for d in reversed(tail_lines(path, nbytes)):
        if d.get("type") != "assistant":
            continue
        msg = d.get("message")
        m = msg.get("model") if isinstance(msg, dict) else None
        if isinstance(m, str) and _MODEL_ID.fullmatch(m):
            return m
    return None


def build_meta_line(ev, project_map, log_path, model=None, checked=False):
    """The agent_meta line (M7 Step 4a), or None. At SubagentStart Claude Code has not written
    the run's meta file yet, so the start line has no name and no parent. The first later tool
    call of that run that can read the file records them once, on this small line: agent_type,
    description (capped and redacted), model, and the tree facts. Only for a sub-agent's
    PreToolUse whose place in the tree is not in the log yet (checked=True: the caller looked).
    model: the run's full id read from its own transcript (round 3, N2); only when there is
    none does the line carry the meta file's word (an alias such as "fable", or nothing),
    which the reader never lets replace a full id."""
    if ev.get("hook_event_name") != "PreToolUse":
        return None
    agent = run_id(ev.get("agent_id"))
    if not agent or (not checked and meta_logged(log_path, agent)):
        return None
    session = ev.get("session_id")
    meta = read_meta(ev.get("transcript_path"), session, agent)
    if not meta:
        return None
    launch = launch_of(ev.get("transcript_path"))
    line = {"ts": now_iso(), "source": "hook", "session": session,
            "project": line_project(ev, project_map, launch, log_path), "launch": redact(launch),
            "kind": "agent_meta", "agent": agent, "agent_type": meta.get("agentType"),
            "description": short_description(meta.get("description")),
            "model": model or meta.get("model")}
    line.update(tree_facts(meta))
    line_id = make_id(session, "agent_meta", agent)
    return dict([("id", line_id)] + list(line.items()))


def first_step_facts(ev, project_map, log_path):
    """(agent_meta line or None, full model id or None) for one tool call of a sub-agent (M7
    Step 4a). One read of the log's tail says what the run still lacks. Its place in the tree:
    the agent_meta line (build_meta_line). Its full model id (round 3, N2): while a run goes,
    the meta file only gives an alias ("fable"), so the run's own transcript is read, its tail
    only, for the newest assistant line's model ("claude-fable-5-1"). The id goes on the
    agent_meta line when one is written now, else the caller puts it on the tool line. Once a
    line of the run carries a full id, the transcript is not read again. A transcript that
    cannot be read gives None: nothing is guessed, and the tool line is always kept."""
    if ev.get("hook_event_name") != "PreToolUse":
        return None, None
    agent = run_id(ev.get("agent_id"))
    if not agent:
        return None, None
    tree, has_model = run_logged(log_path, agent)
    full = None
    if not has_model:
        own = text_path(ev.get("agent_transcript_path")) or run_transcript(
            ev.get("transcript_path"), ev.get("session_id"), agent)
        full = run_model(own) if own else None
    meta_line = None if tree else build_meta_line(ev, project_map, log_path, model=full, checked=True)
    return meta_line, full


def prompt_hash(text):
    """Last-resort prompt anchor, also used by the backfill when promptId is missing."""
    return hashlib.sha1((cap(text) or "").encode("utf-8", "surrogatepass")).hexdigest()


def prompt_id_from_transcript(transcript_path, text):
    """When stdin has no prompt_id, find the promptId of the newest transcript prompt line
    with the same text. Returns None when that line is not written yet."""
    transcript_path = text_path(transcript_path)
    if not transcript_path:
        return None
    want = cap(text)
    for d in reversed(tail_lines(transcript_path)):
        if is_prompt_line(d) and d.get("promptId") and cap(prompt_text(d)) == want:
            return d["promptId"]
    return None


# ---------------------------------------------------------------- cost and stop cause (M7 Step 10c)
#
# Facts only, from the run's own transcript; no text is kept. Tokens: an assistant reply carries
# message.usage (input_tokens, cache_creation_input_tokens, cache_read_input_tokens, output_tokens). One
# reply is written as several lines (one per content block) that repeat its usage, so a reply counts once,
# by its message id, each of its four counts at its largest value among those lines (output_tokens can grow
# from one line to the next: 16, then 159). Claude Code's own error lines ("model": "<synthetic>",
# "isApiErrorMessage": true) carry zero usage and are skipped. The stop cause: the newest assistant line of
# the newest turn (the walk back stops at the turn's prompt line) is such an error line for a usage limit
# ("error": "rate_limit", "apiError": "usage_limit_reached", the reset time in
# apiErrorParams.rate_limit_info.resetsAt, seconds since 1970) or for an expired sign-in ("error":
# "authentication_failed"). Only the fixed words "usage_limit" and "signed_out" and a time are kept.

USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
TOKEN_SCAN_MAX_BYTES = 64 * 1024 * 1024    # a larger transcript is not read: its tokens stay unknown
RESET_MIN, RESET_MAX = 946684800, 4102444800    # 2000 to 2100: any other number is not a reset time


def lines_tokens(lines):
    """The tokens of parsed transcript lines: the four usage counts of every reply, each reply once (by its
    message id, else its request id), each count at its largest value among the reply's lines. None (unknown,
    never 0) when no line is a reply with a usage."""
    total, per, found = 0, {}, False
    for d in lines or []:
        msg = d.get("message") if isinstance(d, dict) and d.get("type") == "assistant" else None
        if not isinstance(msg, dict) or msg.get("model") == "<synthetic>" or d.get("isApiErrorMessage"):
            continue
        usage = msg.get("usage")
        if not isinstance(usage, dict):
            continue
        parts = [v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0
                 for v in (usage.get(k) for k in USAGE_KEYS)]
        key = msg.get("id") or d.get("requestId")
        if isinstance(key, str):
            old = per.get(key)
            per[key] = parts if old is None else [max(a, b) for a, b in zip(old, parts)]
        else:
            total += sum(parts)
        found = True
    return total + sum(sum(p) for p in per.values()) if found else None


def transcript_tokens(path, upto=None, max_bytes=TOKEN_SCAN_MAX_BYTES):
    """The tokens a run's transcript holds so far (its first upto bytes when given), as lines_tokens counts
    them. None (unknown, never 0) when the file cannot be read, is larger than max_bytes, or holds no reply
    with a usage. A torn or cut line is skipped."""
    if not text_path(path):
        return None
    try:
        size = os.path.getsize(path)
        n = size if upto is None else max(0, min(int(upto), size))
        if n > max_bytes:
            return None
        with open(path, "rb") as f:
            chunk = f.read(n)
    except Exception:
        return None
    lines = []
    for raw in chunk.split(b"\n"):
        if b'"usage"' not in raw or b'"assistant"' not in raw:
            continue
        try:
            lines.append(json.loads(raw))
        except Exception:
            continue
    return lines_tokens(lines)


def _reset_time(d):
    """The ISO time a usage limit resets, from its error line, or None."""
    params = d.get("apiErrorParams")
    for src in ((params or {}).get("rate_limit_info") if isinstance(params, dict) else None, d.get("quotaLimits")):
        v = src.get("resetsAt") if isinstance(src, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) and RESET_MIN <= v <= RESET_MAX:
            return datetime.fromtimestamp(int(v), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def opens_turn(d):
    """A user line that opens a turn (is_prompt_line), a sub-agent's own included: all its lines are
    sidechain lines."""
    return isinstance(d, dict) and is_prompt_line(dict(d, isSidechain=False))


def turn_halt(lines):
    """{"halt": "usage_limit", "resets": time or None} or {"halt": "signed_out"} when the newest assistant
    line of the newest turn in lines is Claude Code's error line for a usage limit or an expired sign-in;
    else {}. The walk back stops at the turn's prompt line, so a resumed stretch with no reply yet never
    takes an older stop."""
    for d in reversed(lines or []):
        if opens_turn(d):
            return {}
        if not isinstance(d, dict) or d.get("type") != "assistant":
            continue
        if d.get("isApiErrorMessage") is not True:
            return {}
        if d.get("error") == "rate_limit" and d.get("apiError") == "usage_limit_reached":
            return {"halt": "usage_limit", "resets": _reset_time(d)}
        if d.get("error") == "authentication_failed":
            return {"halt": "signed_out"}
        return {}
    return {}


# ---------------------------------------------------------------- event to line

def build_line(ev, project_map, log_path=None):
    """Turn one hook event into one activity line of FACTS, or None when nothing should be
    logged. Rule: no prompt text, reply text, command,
    commit message, notification message, title or cwd is ever stored.
    log_path (M7 Step 4b): the log, so a resumed agent's start (its start line is already
    there) gets an id of its own instead of the first start's id, which the reader would drop
    as a copy; that drop made a resumed agent read "finished" until its next tool step."""
    name = ev.get("hook_event_name")
    session = ev.get("session_id")
    ts = now_iso()
    launch = launch_of(ev.get("transcript_path"))
    project = line_project(ev, project_map, launch, log_path)
    folders = project_folders(project_map, project)
    base = {
        "ts": ts,
        "source": "hook",
        "session": session,
        "project": project,
        "launch": redact(launch),
    }
    agent = ev.get("agent_id")

    if name == "SessionStart":
        model = ev.get("model")
        if isinstance(model, dict):
            model = model.get("id") or model.get("display_name")
        line = dict(base, kind="session_start", start_source=ev.get("source"),
                    model=redact(model) if isinstance(model, str) else None)
        anchor = "%s:%s" % (ev.get("source"), ts)

    elif name == "UserPromptSubmit":
        text = ev.get("prompt") or ""
        # The text is only used to find the shared anchor and measured; it is not stored.
        anchor = (ev.get("prompt_id")
                  or prompt_id_from_transcript(ev.get("transcript_path"), text)
                  or prompt_hash(text))
        line = dict(base, kind="prompt", chars=len(text))

    elif name == "PreToolUse":
        tool = ev.get("tool_name")
        line = dict(base, kind="tool", agent=agent, tool=tool)
        line.update(tool_facts(tool, ev.get("tool_input"), folders))
        anchor = ev.get("tool_use_id") or "%s:%s:%s" % (ts, tool, agent)

    elif name == "Stop":
        if ev.get("stop_hook_active"):
            return None
        facts = summarize_turn(last_turn(tail_lines(ev.get("transcript_path")))) or {}
        line = dict(base, kind="reply", **reply_facts(facts, folders))
        # M7 Step 4b.2.1 round 2 (option c): the chat's own commands moved to the background in this turn,
        # by time, so the server knows the chat still waits on them; any trouble reading: no field
        try:
            seen = origin_lines(ev.get("transcript_path"))
            moved = turn_moved(seen, ts) if seen is not None else []
            if moved:
                line["bg_moved"] = moved
        except Exception:
            pass
        anchor = facts.get("anchor") or "stop:%s" % ts

    elif name == "SubagentStart":
        meta = read_meta(ev.get("transcript_path"), session, agent)
        line = dict(base, kind="agent_start", agent=agent,
                    agent_type=short_value(ev.get("agent_type")) or meta.get("agentType"),
                    description=short_description(meta.get("description")),
                    model=meta.get("model"), **tree_facts(meta))
        anchor = agent
        try:
            if log_path is not None and start_logged(log_path, agent):
                anchor = "%s:start:%s" % (agent, ts)      # a resumed agent: its own start line
        except Exception:
            anchor = agent                                # the line is kept either way

    elif name == "SubagentStop":
        meta = read_meta(ev.get("transcript_path"), session, agent)
        tail = tail_lines(ev.get("agent_transcript_path"))
        facts = summarize_turn(tail) or {}
        rf = reply_facts(facts, folders)
        rf["model"] = rf["model"] or meta.get("model")
        rf.update(tree_facts(meta))
        # M7 Step 10c: why it stopped (a usage limit, a sign-out) and its tokens so far (unknown: no field)
        rf.update(turn_halt(tail))
        tokens = transcript_tokens(ev.get("agent_transcript_path"))
        if tokens is not None:
            rf["tokens"] = tokens
        line = dict(base, kind="agent_stop", agent=agent,
                    agent_type=short_value(ev.get("agent_type")) or meta.get("agentType"),
                    description=short_description(meta.get("description")), **rf)
        # M7 Step 4b.1 round 3 (item 7): how many of its own background commands ended in this turn (the
        # notice that woke it, and those that reached it while it worked): a count only, 0 included,
        # written whenever its transcript could be read
        try:
            seen = origin_lines(ev.get("agent_transcript_path"))
            if seen is not None:
                line["bg_ends"] = turn_notices(seen)
                # M7 Step 4b.2.1 round 2 (option c, 2026-11-07): the run's own foreground commands
                # Claude Code moved to the background in this turn, by time (starts the PreToolUse hook
                # could not count), so the server matches their later ends to them; any trouble: no field
                moved = turn_moved(seen, ts)
                if moved:
                    line["bg_moved"] = moved
        except Exception:
            pass
        anchor = "%s:%s" % (agent, facts.get("anchor") or ts)

    elif name == "SessionEnd":
        line = dict(base, kind="session_end", reason=ev.get("reason"))
        anchor = "end:%s" % ts

    elif name == "Notification":
        if ev.get("notification_type") != "permission_prompt":
            return None
        line = dict(base, kind="permission_wait", agent=agent)
        anchor = "perm:%s" % ts

    else:
        return None

    line["id"] = make_id(session, line["kind"], anchor)
    # Put id first so the file reads naturally.
    return dict([("id", line["id"])] + [(k, v) for k, v in line.items() if k != "id"])


# ---------------------------------------------------------------- side effects

def data_dir():
    return Path(os.environ.get("COS_DATA_DIR") or (HERE.parent / "data"))


def dump_line(line):
    """One JSON line, pure ASCII. ensure_ascii escapes everything, including a lone
    surrogate, so encoding can never fail and lose the line."""
    return json.dumps(line, ensure_ascii=True) + "\n"


# 20 ms between tries, up to 150 tries (a 3 s ceiling; the hook's own timeout is 5 s). Too
# few tries lets many parallel writers fall through to an unlocked write, so the limit is
# generous. An unlocked write is only the last resort.
LOCK_TRIES = 150
LOCK_WAIT_S = 0.02


def _try_lock(fh):
    """Lock byte 0 of the sidecar lock file. Windows: msvcrt; elsewhere: fcntl."""
    try:
        import msvcrt
    except ImportError:
        import fcntl
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False
    try:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        return True
    except OSError:
        return False


def _unlock(fh):
    try:
        import msvcrt
    except ImportError:
        import fcntl
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return
    fh.seek(0)
    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


def locked_append(path, payload, tries=None, wait=None, under_lock=None):
    """Append text under a lock on <file>.lock. Windows append is not atomic between
    processes (parallel writers can lose lines). If the lock cannot be had after
    the retries, the text is still written: a rare torn line beats a lost one.
    under_lock (optional) is called once the lock is held; a text it returns replaces the
    payload (None keeps it, and an error in it keeps it too). Returns True when the lock was
    held."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = payload.encode("ascii", "backslashreplace")
    tries = LOCK_TRIES if tries is None else tries
    wait = LOCK_WAIT_S if wait is None else wait
    # The log is opened only once the lock is held, so while the server rotates the log
    # (under the same lock) no writer holds it open and the move succeeds at once.
    with open(path.with_name(path.name + ".lock"), "a+b") as lk:
        got = False
        for _ in range(tries):
            got = _try_lock(lk)
            if got:
                break
            time.sleep(wait)
        try:
            if got and under_lock is not None:
                try:
                    now = under_lock()
                except Exception:
                    now = None
                if isinstance(now, str):
                    data = now.encode("ascii", "backslashreplace")
            with open(path, "ab") as f:
                f.seek(0, os.SEEK_END)
                f.write(data)
                f.flush()
        finally:
            if got:
                _unlock(lk)
    return got


def append_line(path, line):
    return locked_append(path, dump_line(line))


def log_error(ddir, exc):
    try:
        ddir.mkdir(parents=True, exist_ok=True)
        with open(ddir / "hook-errors.log", "a", encoding="utf-8") as f:
            f.write("%s %s: %s\n" % (now_iso(), type(exc).__name__, exc))
    except Exception:
        pass


def main():
    if os.environ.get("COS_SILENT") == "1":
        return
    ddir = data_dir()
    try:
        raw = sys.stdin.buffer.read()
        ev = json.loads(raw.decode("utf-8", errors="replace") or "{}")
        if not isinstance(ev, dict):
            return
        pmap = load_project_map(ddir)
        log = ddir / "activity.jsonl"
        line = build_line(ev, pmap, log)
        if line is None:
            return
        try:
            meta_line, full = first_step_facts(ev, pmap, log)
        except Exception as exc:          # the tool line is never lost for the extra facts
            meta_line, full = None, None
            log_error(ddir, exc)
        if meta_line is not None:
            # One locked append for both lines, the run's meta first. Parallel tool calls of a
            # run's first turn all saw no meta line before the lock; under the lock the log is
            # checked again, so only the first of them writes it (round 2, D4). A tool line
            # written alone then carries the full model id it read (round 3, N2).
            text = dump_line(line)
            alone = dump_line(dict(line, model=full)) if full else text
            agent = meta_line.get("agent")
            locked_append(log, dump_line(meta_line) + text,
                          under_lock=lambda: alone if meta_logged(log, agent) else None)
        else:
            if full:
                line["model"] = full      # the run's full model id (round 3, N2)
            append_line(log, line)
        # No server poke: the server tails activity.jsonl itself. A poke to a dead or
        # stale server would slow every hook call.
    except Exception as exc:
        log_error(ddir, exc)


if __name__ == "__main__":
    main()
    sys.exit(0)
