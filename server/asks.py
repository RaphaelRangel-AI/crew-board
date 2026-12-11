"""M7 Step 12 part B (#13): the command a permission prompt waits on, so the box says "waiting for: <command>".

Why: the supervisor chat is told "agent X is waiting for Bash" and never which command. The hook gets no agent id and
no command with a permission prompt (server/runhistory.py), and the log keeps facts, never a command's text
(BLUEPRINT.md 2.2, the owner's rule). So, as the summarizer does (BLUEPRINT.md, "Information only"), the text is read
TRANSIENTLY: for a run or a chat that waits on a permission prompt right now, the newest lines of its own transcript
(Claude Code's file) are read into memory for the tool call that has no result yet, shortened to one line (ASK_MAX
characters, an ellipsis at the end), the home folder as "~", passed through the hook's redact() and then through this
file's own masks for whole commands (a password after a flag, an env value, a header value, a secret in an address),
so a secret reads [REDACTED]. Nothing is written to data/: the record it changes is a copy (as server/halts.py's join),
and the saved run history never holds it. The line is gone once the call has its result (it ran, or it was denied),
or the box no longer waits on a permission.

Push or poll: no new timer. This runs inside the board's own rebuild of the live view, only for what waits on a
permission prompt, and a transcript is read again only when its size or time changed (cached).
"""

import functools
import os
import re

from . import halts, livestate, placing

hook = halts.hook

ASK_MAX = 60                 # one line on the box: about 60 characters, an ellipsis at the end
TAIL_BYTES = 256 * 1024      # a tool call's line can be long (a Write's content): the tail must hold it whole
RAW_MAX = 2000               # the raw text is cut to this before any other work
READ_TRIES = 3               # a read that got nothing from a file with something in it is tried again this often
ELLIPSIS = "…"
MASK = hook.MASK
NOT_ASKS = ("Agent", "Task")  # a chat waiting on its own runs: the prompt is a run's, never this call's
# Claude Code's own tools that never ask for a yes: a waiting call of these is never the one asking
INTERNAL = frozenset(("TaskOutput", "BashOutput", "KillShell", "KillBash", "TodoWrite", "TaskCreate", "TaskUpdate",
                      "TaskList", "TaskGet", "TaskStop", "ToolSearch", "ListAgents", "SendMessage",
                      "SubagentHandback", "AskUserQuestion"))

# Control and direction characters (ESC, NUL, the C1 range, the bidi marks and overrides): never on screen
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
# Kept whole through redact (it masks every IPv4 address and every name@host): the board's own address, the ssh git user
_KEEP = re.compile(r"(?i)(?<![\w.])(?:127\.0\.0\.1|localhost)(?![\w.])"
                   r"|(?<![\w.+\-])git@[A-Za-z0-9\-]{1,63}(?:\.[A-Za-z0-9\-]{1,63}){1,5}")
_KEPT = re.compile(r"\x01(\d{1,3})\x02")
_MASKS = re.compile(re.escape(MASK))

# ---- masks for whole commands, after redact() (the live hook's redact stays as it is) ----
_SW = r"(?:password|passwd|pwd|pass|token|secret|key|apikey|senha|credentials?|auth)"
_START = r"(?<![^\s\"'(])"                     # a word's start: after a space, a quote, a bracket, or the start
_ARG = r"(?:\"[^\"]{0,500}\"?|'[^']{0,500}'?|[^\s\"']{1,500})"
_NOT_MASK = r"(?!\[REDACTED\])"
_FLAG_NAME = re.compile(r"(?i)-{1,2}[A-Za-z0-9_\-]{0,40}?" + _SW + r"(?![A-Za-z0-9])")
# --password hunter2, -Password:hunter2, --api-token=x: a flag whose name ends in a secret word
_FLAG_SECRET = re.compile(r"(?i)" + _START + r"(-{1,2}[A-Za-z0-9_\-]{0,40}?" + _SW + r")(?![A-Za-z0-9])"
                          r"(\s*[=:]\s*|\s+)" + _NOT_MASK + _ARG)
# -p hunter2, -P hunter2 (spaced), -phunter2 (glued): masking a harmless -p value is the safe direction
_P_SPACED = re.compile(_START + r"(-[pP])(\s+)" + _NOT_MASK + _ARG)
_P_GLUED = re.compile(_START + r"-([pP])(\"[^\"]{0,500}\"?|'[^']{0,500}'?|[^\s\"']\S{0,499})")
_P_WORDS = frozenset(("path", "pattern", "print", "print0", "printf", "prune", "perm", "pe", "pi", "pie", "passthru",
                      "property", "port", "prefix", "parent", "profile", "process", "preview", "pretty", "proxy",
                      "patch", "push", "pull", "porcelain", "parallel", "plain", "pthread", "pipe", "pid", "platform"))
_PS_PARAM = re.compile(r"[a-z]+(?:[A-Z][a-z]+)*")   # -Path, -PassThru: a PowerShell parameter's name, not a value
# -ubob:hunter2 (glued; spaced and = are redact's)
_U_GLUED = re.compile(_START + r"(-u)" + _NOT_MASK + r"([^\s:\"']{1,100}):" + _NOT_MASK + r"[^\s\"']{1,200}")
# openssl's pass:hunter2
_PASS_ARG = re.compile(_START + r"(pass:)" + _NOT_MASK + r"[^\s\"']{1,500}")
# NAME=value prefixes of a command (and env, export, set): every value, the name tells nothing about the value.
# M7 Step 12 part C: the value ends at a space, the end, or a separator glued to it (FOO=hunter2;run,
# export FOO=hunter2; run, A=x&&b, (B=x)), so a glued ; never lets a value through. A harmless setting kept
# whole before redact (\x01n\x02, _KEEP_ENV below) still counts as a prefix, so CI=true FOO=hunter2 masks FOO.
_ENV_LEAD = re.compile(r"(?:^|(?<=[;&|(`]))(\s*(?:(?:env|export|set)\s+)?)"
                       r"((?:(?:\x01\d{1,3}\x02|[A-Za-z_][A-Za-z0-9_]{0,60}=(?:\"[^\"]{0,500}\"|'[^']{0,500}'|"
                       r"[^\s;&|)\"']{0,500}))(?:\s+|$|(?=[;&|)`])))+)")
_ENV_ONE = re.compile(r"([A-Za-z_][A-Za-z0-9_]{0,60})(=)(\"[^\"]{0,500}\"|'[^']{0,500}'|[^\s;&|)\"']{0,500})")
# A few common harmless settings stay readable, but only with a plain value of their own kind (a small number,
# on or off, a mode, a locale); anything else is masked: when unsure, the safe direction wins.
_HARMLESS_ENV = frozenset(("PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED", "PYTHONUTF8", "PYTHONIOENCODING",
                           "PYTHONHASHSEED", "NODE_ENV", "CI", "DEBUG", "FORCE_COLOR", "NO_COLOR", "LANG", "LC_ALL",
                           "TERM", "TZ", "GIT_PAGER", "PAGER"))
_HARMLESS_VALUES = (r"[0-9]{1,2}|true|false|yes|no|on|off|production|development|test|utf-?8|"
                    r"[a-z]{2}_[a-z]{2}(?:\.utf-?8)?|c|posix|xterm(?:-256color)?|dumb|cat|less|utc")
_HARMLESS_VALUE = re.compile(r"(?i)(?:" + _HARMLESS_VALUES + r")")
# the same, kept whole through the hook's redact (which masks a long capital word like PYTHONDONTWRITEBYTECODE=1)
_KEEP_ENV = re.compile(r"(?i)(?<![\w.$\-])(?:" + "|".join(sorted(_HARMLESS_ENV)) + r")=(?:" + _HARMLESS_VALUES +
                       r")(?![\w.\-:/\\])")
# NAME=value anywhere when the name holds a secret word (MY_SENHA=x)
_NAMED = re.compile(r"(?<![A-Za-z0-9_$.\-])([A-Za-z_][A-Za-z0-9_]{0,60})(=)" + _NOT_MASK + _ARG)
_SW_IN = re.compile(_SW, re.I)
# $env:GH = "abcd1234": a PowerShell env value, any name
_PS_ENV = re.compile(r"(?i)(\$env:[A-Za-z_][A-Za-z0-9_]{0,60}\s*=\s*)" + _NOT_MASK +
                     r"(?:\"[^\"]{0,500}\"?|'[^']{0,500}'?|[^\s;|)\"']{1,500})")
# -H "X-Auth: abc123", --header=X-Key:abc: the header's value
_HEADER_Q = re.compile(_START + r"(-H|--header)(\s+|=)([\"'])([^\"':]{1,60}):\s*([^\"']{0,500})\3")
_HEADER = re.compile(_START + r"(-H|--header)(\s+|=)([^\s\"':]{1,60}):(\S{1,500})")
# ?code=hunter2&state=1: a query value whose name ends in a secret word
_QUERY = re.compile(r"(?i)([?&;][A-Za-z0-9_.\-]{0,40}?(?:code|token|key|secret|password|passwd|pwd|sig|signature|auth)=)"
                    + _NOT_MASK + r"[^&#\s\"']{1,500}")
# ConvertTo-SecureString "hunter2" (its flags in any order before it), and "hunter2" | ConvertTo-SecureString
_SECURE = re.compile(r"(?i)(ConvertTo-SecureString(?:\s+-(?!String\b)[A-Za-z]+)*\s+(?:-String\s+)?)" + _NOT_MASK +
                     r"(?:\"[^\"]{0,500}\"?|'[^']{0,500}'?|[^\s|;)]{1,500})")
_SECURE_PIPE = re.compile(r"(?i)(?:\"[^\"]{0,500}\"|'[^']{0,500}')(\s*\|\s*ConvertTo-SecureString)")


def _p_glued(m):
    token = m.group(0)
    letter, rest = m.group(1), m.group(2)
    if rest.startswith(MASK) or _FLAG_NAME.match(token):
        return token                      # masked already, or a secret flag's own name (-pwd, -password)
    if (letter + rest).lower() in _P_WORDS or (letter == "P" and _PS_PARAM.fullmatch(rest)):
        return token                      # a flag of its own (-path, -print, -PassThru)
    if rest[0] in "=:":
        return "-" + letter + rest[0] + MASK
    return "-" + letter + MASK


def _env_one(v):
    name, value = v.group(1), v.group(3)
    if not value or value == MASK or (name.upper() in _HARMLESS_ENV and _HARMLESS_VALUE.fullmatch(value)):
        return v.group(0)
    return name + v.group(2) + MASK


def _env_lead(m):
    return m.group(1) + _ENV_ONE.sub(_env_one, m.group(2))


def _named(m):
    return m.group(1) + m.group(2) + MASK if _SW_IN.search(m.group(1)) else m.group(0)


def _header_q(m):
    value = m.group(5).strip()
    if not value or value == MASK:
        return m.group(0)
    return "%s%s%s%s: %s%s" % (m.group(1), m.group(2), m.group(3), m.group(4), MASK, m.group(3))


def _header(m):
    return m.group(0) if m.group(4) == MASK else "%s%s%s:%s" % (m.group(1), m.group(2), m.group(3), MASK)


def mask_command(text):
    """text (already through redact) with the secrets of a whole command masked as well: the value after a flag whose
    name ends in a secret word, after -p or -P, user:pass after -u, NAME=value env prefixes and $env: values, a secret
    named NAME=value, header values, secret query values and the string given to ConvertTo-SecureString."""
    text = _FLAG_SECRET.sub(lambda m: m.group(1) + m.group(2) + MASK, text)
    text = _P_SPACED.sub(lambda m: m.group(1) + m.group(2) + MASK, text)
    text = _P_GLUED.sub(_p_glued, text)
    text = _U_GLUED.sub(lambda m: m.group(1) + m.group(2) + ":" + MASK, text)
    text = _PASS_ARG.sub(lambda m: m.group(1) + MASK, text)
    text = _ENV_LEAD.sub(_env_lead, text)
    text = _NAMED.sub(_named, text)
    text = _PS_ENV.sub(lambda m: m.group(1) + MASK, text)
    text = _HEADER_Q.sub(_header_q, text)
    text = _HEADER.sub(_header, text)
    text = _QUERY.sub(lambda m: m.group(1) + MASK, text)
    text = _SECURE.sub(lambda m: m.group(1) + MASK, text)
    return _SECURE_PIPE.sub(lambda m: MASK + m.group(1), text)


def _short_name(path):
    """The home folder's 8.3 short name on Windows (C:\\Users\\LONGNA~1), else None. One system call, cached."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(520)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(path).replace("/", "\\"), buf, 520)
        return buf.value if 0 < n < 520 else None
    except Exception:
        return None


@functools.lru_cache(maxsize=8)
def _home_re(home):
    """One pattern for the home folder in every written form: any slash, doubled or mixed (C:\\\\Users\\\\x,
    C:/Users\\x), any case, the /c/Users/x and /mnt/c/Users/x forms, and its 8.3 short name."""
    forms = []
    for h in (home, _short_name(home)):
        parts = [p for p in re.split(r"[\\/]+", str(h or "").strip()) if p]
        if not parts:
            continue
        m = re.fullmatch(r"([A-Za-z]):", parts[0])
        if m:
            head, rest = r"(?<![A-Za-z0-9])(?:%s:|[\\/]+(?:mnt[\\/]+)?%s)" % (m.group(1), m.group(1)), parts[1:]
        else:
            head, rest = "", parts
        if not rest:
            continue                      # a bare drive is never the home folder
        forms.append(head + "".join(r"[\\/]+" + re.escape(p) for p in rest))
    if not forms:
        return None
    # the folder name ends there: not "Kimberly" for "Kim" (a dot only when a name goes on after it)
    return re.compile("(?:%s)(?![A-Za-z0-9_\\-]|\\.[A-Za-z0-9])" % "|".join(sorted(set(forms), key=len, reverse=True)),
                      re.I)


def home_tilde(text, home):
    """text with the home folder as "~", in any of the forms _home_re knows (followed by a slash, a quote, a space,
    ; ) : a backtick, or the end)."""
    if not home:
        return text
    pat = _home_re(str(home))
    return pat.sub("~", text) if pat else text


def _clean(text):
    return " ".join(_CONTROL.sub(" ", text).split())


def _cut(text):
    """At most ASK_MAX characters with an ellipsis; a mask is kept whole or dropped whole, never cut."""
    if len(text) <= ASK_MAX:
        return text
    end = ASK_MAX - 1
    for m in _MASKS.finditer(text):
        if m.start() >= end:
            break
        if m.end() > end:
            end = m.start()
            break
    return text[:end].rstrip() + ELLIPSIS


def ask_line(name, inp, home=None):
    """One short line for a tool call that waits on a yes: a shell call's command, a file tool's name and file, a
    web fetch's address, else the tool's name. None when there is nothing to say."""
    name = str(name or "").strip()
    inp = inp if isinstance(inp, dict) else {}
    if name in ("Bash", "PowerShell"):
        text = inp.get("command")
    elif name in hook.FILE_TOOLS or name == "Read":
        fp = inp.get("file_path") or inp.get("notebook_path")
        text = "%s %s" % (name, fp) if isinstance(fp, str) and fp else name
    elif name == "WebFetch" and isinstance(inp.get("url"), str):
        text = "WebFetch %s" % inp["url"]
    else:
        text = name
    if not isinstance(text, str):
        return None
    # percent and \u codes decoded FIRST, so the home folder and a secret are seen as they will read
    text = _clean(hook._decode(text[:RAW_MAX]))
    if not text:
        return None
    text = home_tilde(text, home)
    kept = []

    def keep(m):
        kept.append(m.group(0))
        return "\x01%d\x02" % (len(kept) - 1)
    text = _KEEP.sub(keep, text)
    text = _KEEP_ENV.sub(keep, text)
    text = mask_command(hook.redact(text) or "")
    text = _KEPT.sub(lambda m: kept[int(m.group(1))] if int(m.group(1)) < len(kept) else "", text)
    text = _clean(text)                   # redact decodes again: what it decoded is cleaned too
    return _cut(text) if text else None


def _blocks(d):
    msg = d.get("message")
    c = msg.get("content") if isinstance(msg, dict) else None
    return [b for b in c if isinstance(b, dict)] if isinstance(c, list) else []


def pending_call(lines, tool=None):
    """(name, input) of the tool call that waits, within the newest turn (a person's prompt ends the search), else
    None. Only calls after the agent's last answered call count (the answered call's own message, its parallel calls,
    is read to its start; older lines are not). Claude Code's own tools (INTERNAL) never count. With tool (the
    permission prompt's tool, from the log), the newest waiting call of that tool, else none; without it, the newest."""
    answered = set()
    waiting = []
    closed = False
    for d in reversed(lines or []):
        if not isinstance(d, dict):
            continue
        kind = d.get("type")
        if kind == "user":
            if closed or (isinstance(d.get("message"), dict) and hook.is_human_prompt(d)):
                break
            for b in _blocks(d):
                if b.get("type") == "tool_result" and isinstance(b.get("tool_use_id"), str):
                    answered.add(b["tool_use_id"])
            continue
        if kind != "assistant":
            continue
        for b in reversed(_blocks(d)):
            name = b.get("name")
            if b.get("type") != "tool_use" or not isinstance(name, str):
                continue
            bid = b.get("id")
            if isinstance(bid, str) and bid in answered:
                closed = True
                continue
            if name not in INTERNAL:
                waiting.append((name, b.get("input")))
    if tool:
        return next((w for w in waiting if w[0] == tool), None)
    return waiting[0] if waiting else None


def run_waits(rec):
    """True when the run waits on a permission prompt now (livestate.run_status's own test, a question excluded)."""
    return (isinstance(rec, dict) and bool(rec.get("perm")) and rec["perm"] >= (livestate.active(rec) or "")
            and rec.get("perm_kind") != "question" and not livestate.stopped(rec) and not livestate.halted(rec))


def chat_waits(chat):
    """True when the chat's own permission prompt is open and the board gave it to the chat alone (a prompt two runs
    could have asked stays without a command: the chat's newest call is not the one asking)."""
    return (isinstance(chat, dict) and chat.get("perm_kind") != "question" and not chat.get("perm_runs")
            and livestate.chat_perm_pending(chat))


class Reader:
    """Reads the waiting call of a run (its transcript as server/halts.py finds it) or a chat (its session file)."""

    def __init__(self, claude_projects, names=None, home=None):
        self.runs = halts.Peek(claude_projects, names)
        self.root = claude_projects
        self.names = names or (lambda: {})
        self.home = home
        self.cache = {}              # path: ((size, mtime, tool), the line or None, failed reads of that version)

    def _line(self, p, tool=None):
        """The waiting line of one transcript. Any error stays inside this file's read: an odd line gives None, kept
        for that file version; a read that got nothing from a file with something in it is tried again on the next
        rebuilds (READ_TRIES), and again once the file changes."""
        if p is None:
            return None
        try:
            st = p.stat()
        except (OSError, ValueError):
            return None
        tool = tool if isinstance(tool, str) else None
        key = (st.st_size, st.st_mtime, tool)
        hit = self.cache.get(str(p))
        same = hit is not None and hit[0] == key
        if same and (hit[2] == 0 or hit[2] >= READ_TRIES):
            return hit[1]
        try:
            rows = hook.tail_lines(p, TAIL_BYTES)
        except Exception:
            rows = []
        if not rows and st.st_size > 0:
            self.cache[str(p)] = (key, None, (hit[2] if same else 0) + 1)
            return None
        try:
            got = pending_call(rows, tool)
            line = ask_line(got[0], got[1], self.home) if got and got[0] not in NOT_ASKS else None
        except Exception:
            line = None
        self.cache[str(p)] = (key, line, 0)
        return line

    def run_ask(self, aid, rec):
        try:
            p = self.runs.path(dict(rec, agent=aid))
        except Exception:
            return None
        return self._line(p, rec.get("perm_tool"))

    def chat_ask(self, sid, chat):
        try:
            p = placing._transcript(self.root, chat.get("launch"), sid, self.names())
        except Exception:
            return None
        return self._line(p, chat.get("perm_tool"))


def join(hist, reader):
    """hist with a copy of each run and chat waiting on a permission prompt given "perm_ask" (its waiting command's
    short line), when its transcript shows it."""
    if not isinstance(hist, dict) or reader is None:
        return hist
    runs, chats = hist.get("runs") or {}, hist.get("chats") or {}
    out_r, out_c = None, None
    for aid, rec in runs.items():
        if run_waits(rec):
            a = reader.run_ask(aid, rec)
            if a:
                out_r = out_r if out_r is not None else dict(runs)
                out_r[aid] = dict(rec, perm_ask=a)
    for sid, ch in chats.items():
        if chat_waits(ch):
            a = reader.chat_ask(sid, ch)
            if a:
                out_c = out_c if out_c is not None else dict(chats)
                out_c[sid] = dict(ch, perm_ask=a)
    if out_r is None and out_c is None:
        return hist
    return dict(hist, runs=out_r if out_r is not None else runs, chats=out_c if out_c is not None else chats)
