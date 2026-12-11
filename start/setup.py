"""First-time setup for Crew Board on a new Windows PC (setup.cmd runs this).

The language is asked first, English or Portuguese (M7 Step 8; setup.cmd asks it and passes
--lang), and every question and the summary at the end come in that language. Each step says
what it will do and asks yes or no before it changes anything:
1. Check Python 3.12 or newer.
2. Install the packages in requirements.txt with pip, quietly.
3. Ask where your projects are: it shows how many
   project folders it found there, lists the folders without a project marker and lets you
   add them. Then data/ (your private folder, never shipped) gets that project list, or an
   empty one. Nobody else's data is copied.
4. Ask whether the planner may use your Claude plan, and save that choice plus the Python
   to start the board with in data/local-settings.json.
5. Write the Claude Code hook entries for THIS folder and THIS Python, show them, and add
   them to ~/.claude/settings.json (a backup copy is made first).
6. Write the Windows logon task for the current user and register it.
7. Start the board and open it.

Step 5 also offers the /crew-board command (M7 Step 5b): the crew-board skill is copied into
<home>/.claude/skills, asked first (Step 17: it is the only skill setup installs; skills already on
the PC are never touched or removed). A skill of the same name that is already there is never
overwritten: setup says so and keeps it. One
exception: Crew Board's own earlier crew-board copy (it holds the crew-board-home.json that setup
wrote) is refreshed, so a moved or updated Crew Board is found again; the old copy is moved to the
leftovers folder first, never deleted. The crew-board copy gets that home file (where Crew Board
lives and its Python) at install time, on the person's own PC.

Flags:
  --dry-run   show every step and what it would change, change nothing at all
  --lang=en or --lang=pt   the language; without it setup asks first (setup.cmd always passes it)
  --yes       answer yes to every question (for scripted installs; not used by setup.cmd). An AI
              helper never uses it for a person: the person answers each question.
  --memory-saver  only the memory saver (M7 Step 8.6): shows the one PreCompact entry that would go
              into ~/.claude/settings.json and asks first (a backup copy is made first); just before
              Claude Code shrinks a full chat, it rewrites the project's NOW.md.
  --uninstall remove Crew Board's part from this PC, each part asked first: its hook entries in
              ~/.claude/settings.json (a backup copy is made first), the logon task, and the
              running board. The skills, your projects and this folder stay where they are.
              With --dry-run it shows what it would remove and changes nothing.

COS_HOME (a fake home folder) and COS_DATA_DIR are honoured, so a test run never touches
the real ~/.claude/settings.json. They do NOT keep the logon task step away from the real
Task Scheduler: only --dry-run does that (it never runs schtasks at all).
"""

import datetime as dt
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True        # never leave __pycache__ folders behind
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MIN_PY = (3, 12)
LANGS = ("en", "pt")
YES_WORDS = {"y", "yes", "s", "sim"}             # either language's yes is understood
NO_WORDS = {"n", "no", "nao", "não"}
LIST_MAX = 30                                    # folders listed by name before "and N more"
# A Portuguese Windows shows the home folders by their Portuguese names in Explorer while the real
# folders keep the English ones; OneDrive makes its backed-up folders in the Windows language. A
# typed first part is also tried as the other name (M7 Step 8).
SHOWN_NAMES = {
    "documentos": "Documents", "documents": "Documentos",
    "área de trabalho": "Desktop", "area de trabalho": "Desktop", "desktop": "Área de Trabalho",
    "imagens": "Pictures", "pictures": "Imagens",
    "músicas": "Music", "musicas": "Music", "music": "Músicas",
    "vídeos": "Videos", "videos": "Vídeos",
}
# The home folder's own folders, in English and as a Portuguese Windows or OneDrive names them:
# never offered as projects, wherever setup looks (M7 Step 8).
HOME_FOLDERS = {
    "3d objects", "contacts", "desktop", "documents", "downloads", "favorites", "links", "music",
    "onedrive", "pictures", "saved games", "searches", "videos", "my music", "my pictures", "my videos",
    "área de trabalho", "area de trabalho", "documentos", "imagens", "músicas", "musicas", "vídeos",
    "contatos", "favoritos", "jogos salvos", "pesquisas", "objetos 3d",
}
NONE_WORDS = {"none", "no", "n", "nenhuma", "nenhum", "não", "nao"}   # Enter, in words, at the numbers question
TASK_NAME = "Crew Board logon"
HOOK_EVENTS = (
    # (event, has matcher, async)
    ("UserPromptSubmit", False, False),
    ("PreToolUse", True, True),
    ("Stop", False, False),
    ("SubagentStart", True, False),
    ("SubagentStop", True, False),
    ("SessionStart", False, False),
    ("SessionEnd", False, False),
    ("Notification", True, False),
)
MARK = "cos_hook.py"
# M7 Step 8.6: the memory saver, on Claude Code's PreCompact event. Its own entry is known by its whole
# command, the shape now_hook_command() writes (any Python, any install folder, so a moved one is still
# found), never by a piece of it: a person's "know_hook.py" or "snow_hook.py" is theirs.
NOW_COMMAND = re.compile(r'"[^"]+" "[^"]*/hooks/now_hook\.py"')
# M7 Step 9a: the team greeter, on Claude Code's SessionStart event (beside the live updates' own
# SessionStart line). Known by its whole command, like the memory saver.
JOIN_COMMAND = re.compile(r'"[^"]+" "[^"]*/hooks/join_hook\.py"')
# M7 Step 5b: the /crew-board command. Step 17: the only skill setup installs; any other skill already
# on the PC (an earlier install's included) is never touched or removed.
SKILLS = ("crew-board",)
# Written into the installed crew-board skill only (never in this folder's copy): where Crew Board
# lives on this PC and the Python that runs its tool, so /crew-board finds it from any folder.
HOME_FILE = "crew-board-home.json"
HOME_ABOUT = "Written by Crew Board's setup: where Crew Board lives on this computer."
EMPTY_PROJECTS = """# Your projects. The board shows one card per project.
# See data/projects.example.yaml for every field, or run
#   python -m server.projects
# to draft this file from the project folders on your Desktop and in your home folder.
version: 1
defaults:
  stale_after_days: 14
projects: []
candidates: []
"""


def written_by_setup(skill_dir):
    """True when an installed crew-board skill is Crew Board's own copy: it holds the home file that
    setup writes (M7 Step 5b round 2). A crew-board skill without it is the person's own and is kept."""
    try:
        d = json.loads((Path(skill_dir) / HOME_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return False
    return isinstance(d, dict) and d.get("about") == HOME_ABOUT


def pythonw_path():
    """The pythonw.exe next to the Python running setup (no console window), forward slashes."""
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe")
    return (quiet if quiet.exists() else exe).as_posix()


def _no_window():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def hook_python(python=None):
    """The real python.exe the hook runs with: a full absolute path in forward slashes.
    Claude Code runs hook commands through Git Bash on Windows, and Bash expands neither
    Windows variables nor backslashes, so the command names the file itself. Inside a
    virtual environment the base Python is used; a pythonw.exe is swapped for the
    python.exe next to it (the hook reads stdin and needs no window either way)."""
    exe = Path(python or getattr(sys, "_base_executable", None) or sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        exe = exe.with_name("python.exe")
    return exe.absolute().as_posix()


def hook_command(root=ROOT, python=None):
    """'"<python.exe>" "<folder>/hooks/cos_hook.py"', both full paths with forward slashes."""
    script = Path(root).absolute().joinpath("hooks", "cos_hook.py").as_posix()
    return '"%s" "%s"' % (hook_python(python), script)


def hook_snippet(root=ROOT, python=None):
    """The hooks block for THIS install folder and THIS Python. M7 Step 9a: SessionStart's entry holds a
    second command after the live updates' one, the team greeter (hooks/join_hook.py), so a new chat in
    a board project is handed its step and its team; it comes with the same yes."""
    cmd = hook_command(root, python)
    hooks = {}
    for event, matcher, is_async in HOOK_EVENTS:
        h = {"type": "command", "command": cmd, "timeout": 5}
        if is_async:
            h["async"] = True
        entry = {"matcher": ""} if matcher else {}
        entry["hooks"] = [h]
        if event == "SessionStart":
            entry["hooks"].append({"type": "command", "command": join_hook_command(root, python), "timeout": 5})
        hooks[event] = [entry]
    return {"hooks": hooks}


def now_hook_command(root=ROOT, python=None):
    """'"<python.exe>" "<folder>/hooks/now_hook.py"', both full paths with forward slashes."""
    script = Path(root).absolute().joinpath("hooks", "now_hook.py").as_posix()
    return '"%s" "%s"' % (hook_python(python), script)


def now_hook_snippet(root=ROOT, python=None):
    """M7 Step 8.6: the memory saver's one entry, for THIS install folder and THIS Python: on PreCompact
    (an empty matcher: a shrink Claude Code starts on its own and a /compact alike)."""
    h = {"type": "command", "command": now_hook_command(root, python), "timeout": 10}
    return {"hooks": {"PreCompact": [{"matcher": "", "hooks": [h]}]}}


def join_hook_command(root=ROOT, python=None):
    """'"<python.exe>" "<folder>/hooks/join_hook.py"', both full paths with forward slashes."""
    script = Path(root).absolute().joinpath("hooks", "join_hook.py").as_posix()
    return '"%s" "%s"' % (hook_python(python), script)


def _hook_items(entries):
    """(entry, hook) for every hook dict inside one event's list of entries."""
    for e in entries:
        if isinstance(e, dict):
            for h in e.get("hooks") or []:
                if isinstance(h, dict):
                    yield e, h


def _kind(cmd):
    """Which of Crew Board's hooks a command runs: "live" (cos_hook.py), "now" (the memory saver),
    "join" (the team greeter, M7 Step 9a), or None for a hook that is not ours."""
    cmd = str(cmd or "")
    if MARK in cmd:
        return "live"
    if NOW_COMMAND.fullmatch(cmd.strip()):
        return "now"
    if JOIN_COMMAND.fullmatch(cmd.strip()):
        return "join"
    return None


def _is_ours(h):
    return _kind(h.get("command", "")) is not None


def _stale(h, want):
    """True for our hook of the same kind as want that points somewhere else (a moved folder or
    another Python). One event can hold two of ours (SessionStart: the live updates and the team
    greeter), so a hook of another kind is never taken for an old copy."""
    return _kind(h.get("command", "")) == _kind(want) and h.get("command") != want


def stale_events(settings, snippet):
    """Events that hold one of our commands, of the snippet's kind, which is not exactly the one for
    THIS folder and THIS Python (the folder or the Python was moved or changed since the last setup)."""
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    if not isinstance(hooks, dict):
        return []
    out = []
    for event, entries in snippet["hooks"].items():
        wants = [w.get("command") for _, w in _hook_items(entries)]
        current = hooks.get(event)
        if isinstance(current, list) and any(_stale(h, want) for want in wants for _, h in _hook_items(current)):
            out.append(event)
    return out


def merge_hooks(settings, snippet):
    """(new settings dict, events changed). Keeps every hook that is not ours. For each event:
    our exact command already there means no change; our command of the same kind that points
    somewhere else (the folder was moved) is replaced by the new one; otherwise ours is added."""
    doc = json.loads(json.dumps(settings)) if settings else {}
    if not isinstance(doc, dict):
        raise ValueError("settings.json is not a JSON object")
    hooks = doc.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError('"hooks" in settings.json is not an object')
    added = []
    for event, entries in snippet["hooks"].items():
        current = hooks.setdefault(event, [])
        if not isinstance(current, list):
            raise ValueError('"hooks.%s" in settings.json is not a list' % event)
        # M7 Step 9a: one entry can hold more than one of our commands (SessionStart: the live updates and
        # the team greeter); each is looked for on its own, and only the missing ones are added.
        changed = False
        for entry in entries:
            missing = []
            for want_h in entry["hooks"]:
                want = want_h["command"]
                stale = [(e, h) for e, h in _hook_items(current) if _stale(h, want)]
                have = any(h.get("command") == want for _, h in _hook_items(current))
                if have and not stale:
                    continue
                emptied = []
                for e, h in stale:
                    e["hooks"] = [x for x in e["hooks"] if x is not h]
                    if not e["hooks"]:
                        emptied.append(e)
                current[:] = [e for e in current if not any(e is x for x in emptied)]
                if not have:
                    missing.append(want_h)
                changed = True
            if missing:
                current.append(json.loads(json.dumps(dict(entry, hooks=missing))))
        if changed:
            added.append(event)
    return doc, added


def unmerge_hooks(settings):
    """(new settings dict, events changed) with every hook that runs a cos_hook.py (or the memory saver,
    now_hook.py, or the team greeter, join_hook.py) taken out. Every
    other hook stays exactly as it is; an entry or an event is dropped only when ours was all it
    held."""
    doc = json.loads(json.dumps(settings)) if settings else {}
    if not isinstance(doc, dict):
        raise ValueError("settings.json is not a JSON object")
    hooks = doc.get("hooks")
    if hooks is None:
        return doc, []
    if not isinstance(hooks, dict):
        raise ValueError('"hooks" in settings.json is not an object')
    removed = []
    for event in list(hooks):
        entries = hooks[event]
        if not isinstance(entries, list):
            continue
        ours = [(e, h) for e, h in _hook_items(entries) if _is_ours(h)]
        if not ours:
            continue
        keep = []
        for e in entries:
            if isinstance(e, dict) and isinstance(e.get("hooks"), list) and any(e is x for x, _ in ours):
                e["hooks"] = [h for h in e["hooks"] if not (isinstance(h, dict) and _is_ours(h))]
                if not e["hooks"]:
                    continue
            keep.append(e)
        if keep:
            hooks[event] = keep
        else:
            del hooks[event]
        removed.append(event)
    if not hooks:
        del doc["hooks"]
    return doc, removed


def _stop_board(port):
    """Stop OUR running board server on this port (the launcher's own safety checks); True when
    one was stopped, False when none was running, None when one answers but is not safe to stop."""
    from start import launch
    pid = launch.our_pid(port)
    if not pid or not launch.answering(port):
        return False
    _, server_pid = launch.running_identity(port)
    if not launch.safe_to_stop(pid, server_pid):
        return None
    launch.stop_old(pid, port)
    return True


def clean(text):
    """One typed answer, tidied: no byte order mark (a pasted or piped answer can start with
    one, M7 Step 8) and no spaces around it."""
    return (text or "").replace("﻿", "").strip()


def _dir(path):
    """path, resolved, when it is a folder; else None."""
    try:
        return path.resolve() if path.is_dir() else None
    except OSError:
        return None


def pick_language(inp=input, out=print):
    """Asked first of all (M7 Step 8): English or Portuguese. Enter, or no answer at all, is English."""
    out("")
    out("  1  English")
    out("  2  Português (Brasil)")
    while True:
        try:
            a = clean(inp("Language / Idioma (1 / 2): ")).lower()
        except EOFError:
            return "en"
        if a in ("", "1", "en", "english", "inglês", "ingles"):
            return "en"
        if a in ("2", "pt", "pt-br", "português", "portugues"):
            return "pt"
        out("Type 1 or 2. / Digite 1 ou 2.")


class Setup:

    def __init__(self, dry_run=False, assume_yes=False, inp=input, out=print, run=None, stop_board=None, lang="en"):
        from server import config
        self.config = config
        self.dry = dry_run
        self.yes = assume_yes
        self.inp = inp
        self.out = out
        self.lang = lang if lang in LANGS else "en"
        self.data = Path(config.DATA_DIR)
        self.home = Path(config.HOME)
        self.settings = self.home / ".claude" / "settings.json"
        # Stand-ins for tests (M7 Step 5b, --uninstall): the program runner and the board stopper.
        self.run_program = run or subprocess.run
        self.stop_board = stop_board or (lambda: _stop_board(self.config.PORT))
        self.summary = []                         # one plain line per step, said at the end
        # M7 Step 8.1, the self-test (step 8): stand-ins for tests. fetch_json(path) reads the running
        # board, send_event(event) pipes one event into the hook, sleep and clock wait and tell time.
        self.fetch_json = self._fetch_json
        self.send_event = self._send_event
        self.sleep = time.sleep
        self.clock = time.monotonic
        self.board_started = False
        self.self_test_result = None              # "passed", "not passed" or "not run"

    # -- helpers ----------------------------------------------------------------------
    def say(self, text=""):
        self.out(text)

    def tx(self, en, pt):
        """The text in the language chosen at the start."""
        return pt if self.lang == "pt" else en

    def note(self, en, pt):
        """One line for the summary at the end."""
        self.summary.append(self.tx(en, pt))

    def ask(self, question, default=False, hint=True):
        """A yes or no question. One answer per question: anything but one yes or no word is
        refused and the question asked again. No answer at all (closed input) is a no. hint=False:
        the question already says "(y/n)" itself (the self-test's "Try again? (y/n)")."""
        if self.dry:
            self.say(self.tx("   [dry run] would ask: %s  (answered no, nothing changed)",
                             "   [simulação] perguntaria: %s  (resposta não, nada mudou)") % question)
            return False
        if self.yes:
            self.say("   %s %s (--yes)" % (question, self.tx("yes", "sim")))
            return True
        shown = self.tx("Y/n" if default else "y/n", "S/n" if default else "s/n")
        prompt = "   %s [%s] " % (question, shown) if hint else "   %s " % question
        while True:
            try:
                a = clean(self.inp(prompt)).lower()
            except EOFError:
                return False                       # nobody is there to answer: that is a no
            if a in YES_WORDS:
                return True
            if a in NO_WORDS:
                return False
            if a == "":
                return default
            self.say(self.tx("   Please answer with one word: y for yes or n for no.",
                             "   Responda com uma palavra só: s para sim ou n para não."))

    def ask_text(self, question):
        """A question answered in words. Enter, or no answer at all, gives ""."""
        if self.dry:
            self.say(self.tx("   [dry run] would ask: %s  (left empty, nothing changed)",
                             "   [simulação] perguntaria: %s  (sem resposta, nada mudou)") % question)
            return ""
        if self.yes:
            self.say("   %s (--yes: %s)" % (question, self.tx("left empty", "sem resposta")))
            return ""
        try:
            return clean(self.inp("   %s " % question))
        except EOFError:
            return ""

    def save_settings(self, updates):
        """Merge updates into data/local-settings.json (only after the user said so)."""
        path = self.data / self.config.LOCAL_SETTINGS_NAME
        current = self.config.local_settings(self.data)
        current.update(updates)
        self.data.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(current, f, indent=2)
            f.write("\n")
        os.replace(tmp, path)
        return path

    # -- steps ------------------------------------------------------------------------
    def check_python(self):
        self.say(self.tx("Step 1 of 8: Python", "Passo 1 de 8: Python"))
        v = sys.version_info
        if v < MIN_PY:
            self.say(self.tx("   This is Python %d.%d. Crew Board needs %d.%d or newer.",
                             "   Este é o Python %d.%d. O Crew Board precisa do %d.%d ou mais novo.")
                     % (v[0], v[1], *MIN_PY))
            self.say(self.tx("   Install it from https://www.python.org/downloads/ and run setup.cmd again.",
                             "   Instale pelo site https://www.python.org/downloads/ e rode o setup.cmd de novo."))
            return False
        self.say(self.tx("   Python %d.%d.%d at %s: OK", "   Python %d.%d.%d em %s: OK")
                 % (v[0], v[1], v[2], sys.executable))
        return True

    def install_packages(self):
        self.say(self.tx("\nStep 2 of 8: a free add-on for Python", "\nPasso 2 de 8: um complemento gratuito para o Python"))
        if importlib.util.find_spec("yaml") is not None:
            self.say(self.tx("   PyYAML is already installed: OK",
                             "   O PyYAML já está instalado: OK"))
            self.note("Add-on for Python: already there.", "Complemento do Python: já estava lá.")
            return True
        self.say(self.tx("   Missing: PyYAML. It reads your project list. It comes from pypi.org,",
                         "   Falta: PyYAML. Ele lê sua lista de projetos. Ele vem do pypi.org,"))
        self.say(self.tx("   Python's official download site.",
                         "   o site oficial de downloads do Python."))
        if self.dry:
            self.ask(self.tx("Install it now?", "Instalar agora?"))     # prints the dry-run line, changes nothing
            return True
        if not self.ask(self.tx("Install it now?", "Instalar agora?")):
            self.say(self.tx("   Skipped. The board needs PyYAML to start.",
                             "   Pulado. O quadro precisa do PyYAML para abrir."))
            self.note("Add-on for Python: skipped.", "Complemento do Python: pulado.")
            return False
        self.say(self.tx("   Installing. This takes a minute.", "   Instalando. Leva um minuto."))
        # Quiet (M7 Step 8): no progress lines, no "not on PATH" warning for pip's own little
        # programs and no "a newer pip exists" notice. A real error still shows.
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                            "--no-warn-script-location", "-r", str(ROOT / "requirements.txt")], creationflags=0)
        if r.returncode != 0:
            self.say(self.tx("   The install did not finish (code %d). The message above says why; run setup.cmd again.",
                             "   A instalação não terminou (código %d). A mensagem acima diz o motivo; rode o setup.cmd de novo.")
                     % r.returncode)
            return False
        self.say(self.tx("   Installed.", "   Instalado."))
        self.note("Add-on for Python: installed.", "Complemento do Python: instalado.")
        return True

    def _folder(self, text):
        """The folder a typed answer names, or None. Quotes around it (Copy as path adds them)
        are dropped. A name without a drive is looked for in the home folder, then in OneDrive
        (M7 Step 8): first as typed, then with its first part swapped between the name Explorer
        shows and the real one (Documentos and Documents, Área de Trabalho and Desktop...). A bare
        name is also looked for in Documents and the Desktop, each also in OneDrive."""
        text = os.path.expandvars(text.strip().strip('"').strip("'").strip())
        if not text:
            return None
        p = Path(text).expanduser()
        if p.is_absolute():
            try:
                rel = p.relative_to(self.home)
            except ValueError:
                return _dir(p)
            if not rel.parts:
                return _dir(p)
        else:
            rel = p
            if not rel.parts:
                return _dir(self.home)
        tries = []
        for base in (self.home, self.home / "OneDrive"):
            tries.append(base / rel)
        swapped = SHOWN_NAMES.get(rel.parts[0].lower())
        if swapped:
            for base in (self.home, self.home / "OneDrive"):
                tries.append(base.joinpath(swapped, *rel.parts[1:]))
        if len(rel.parts) == 1 and not p.is_absolute():
            for base in (self.home, self.home / "OneDrive"):
                for place in ("Documents", "Documentos", "Desktop", "Área de Trabalho"):
                    tries.append(base / place / rel)
        for t in tries:
            found = _dir(t)
            if found is not None:
                return found
        return None

    def ask_projects_folder(self):
        """(roots, typed) once the person said the projects are elsewhere: the folder they type, or
        on Enter the usual places again (typed False)."""
        self.say(self.tx("   Where are your projects? Type the folder that holds them, for example",
                         "   Onde estão seus projetos? Digite a pasta onde eles ficam, por exemplo"))
        self.say("   %s" % (self.home / "Documents" / self.tx("Projects", "Projetos")))
        self.say(self.tx("   Press Enter to stay with the places above.", "   Aperte Enter para ficar com os lugares acima."))
        while True:
            answer = self.ask_text(self.tx("Folder:", "Pasta:"))
            if answer == "":
                return None, False
            folder = self._folder(answer)
            if folder is not None:
                return [folder], True
            self.say(self.tx("   I could not find the folder %s. Check the name and type it again, or press Enter.",
                             "   Não achei a pasta %s. Confira o nome e digite de novo, ou aperte Enter.") % answer)

    def ask_numbers(self, count):
        """Which of the numbered folders to add: [] for none (Enter), else 0-based indexes."""
        question = self.tx("Type the numbers of the ones that are projects too (for example: 1 3), "
                           "or press Enter for none:",
                           "Digite os números das que também são projetos (por exemplo: 1 3), "
                           "ou aperte Enter para nenhuma:")
        while True:
            answer = self.ask_text(question).lower()
            if answer == "" or answer in NONE_WORDS:
                return []
            if answer in ("all", "todas", "todos"):
                return list(range(count))
            parts = answer.replace(",", " ").replace(";", " ").split()
            if parts and all(p.isdigit() and 1 <= int(p) <= count for p in parts):
                return sorted({int(p) - 1 for p in parts})
            if count == 1:
                self.say(self.tx("   Type 1, or press Enter.", "   Digite 1, ou aperte Enter."))
            else:
                self.say(self.tx("   Type numbers from 1 to %d with spaces between them, or press Enter.",
                                 "   Digite números de 1 a %d com espaços entre eles, ou aperte Enter.") % count)

    def _is_a_project(self, projects, folder):
        """True when the typed folder itself carries a project marker. The home folder and its
        own folders (Documents, the Desktop...) never count: a home folder holds .claude."""
        home = _dir(self.home) or self.home
        if folder == home or (folder.parent in (home, home / "OneDrive") and folder.name.lower() in HOME_FOLDERS):
            return False
        return any(projects._exists(folder / m) for m in projects.MARKERS)

    def look(self, projects, roots, typed):
        """Say where setup looked and what it found: (project folders, folders without a marker).
        The home folder's own folders (Documents, Music, Downloads...) are never offered."""
        marked, unmarked = projects.look_in(roots, self.home)
        unmarked = [f for f in unmarked if Path(f).name.lower() not in HOME_FOLDERS]
        if not typed:
            unmarked = [f for f in unmarked if Path(f).parent != self.home]
        found = sorted(marked)
        self.say(self.tx("   Looked in: %s", "   Procurei em: %s") % ", ".join(str(p) for p in roots))
        if not found:
            self.say(self.tx("   I found no folder with a CLAUDE.md, a .git or a similar file there.",
                             "   Não achei ali nenhuma pasta com um CLAUDE.md, um .git ou arquivo parecido."))
        elif len(found) == 1:
            self.say(self.tx("   I found 1 project folder (it has a CLAUDE.md, a .git or a similar file):",
                             "   Achei 1 pasta de projeto (ela tem um CLAUDE.md, um .git ou arquivo parecido):"))
        else:
            self.say(self.tx("   I found %d project folders (each has a CLAUDE.md, a .git or a similar file):",
                             "   Achei %d pastas de projeto (cada uma tem um CLAUDE.md, um .git ou arquivo parecido):")
                     % len(found))
        for f in found[:LIST_MAX]:
            self.say("     %s" % Path(f).name)
        if len(found) > LIST_MAX:
            self.say(self.tx("     and %d more", "     e mais %d") % (len(found) - LIST_MAX))
        return found, unmarked

    def make_data(self):
        """Step 3 (M7 Step 8): the project list. Asked first; then setup shows what the
        usual places hold and asks whether the projects are there, else where they are; then the
        folders without a marker are listed and the person picks which ones are projects too."""
        self.say(self.tx("\nStep 3 of 8: your projects", "\nPasso 3 de 8: seus projetos"))
        projects_file = self.data / "projects.yaml"
        if projects_file.exists():
            self.say(self.tx("   Your project list (data\\projects.yaml) is already there: kept as it is.",
                             "   Sua lista de projetos (data\\projects.yaml) já existe: mantida como está."))
            self.note("Projects: your list was kept.", "Projetos: sua lista foi mantida.")
            return True
        self.say(self.tx("   The board shows one card per project. Everything it writes stays in %s;",
                         "   O quadro mostra um cartão por projeto. Tudo o que ele escreve fica em %s;") % self.data)
        self.say(self.tx("   nothing from anyone else is copied. Only folder names are looked at here.",
                         "   nada de outra pessoa é copiado. Aqui eu só olho os nomes das pastas."))
        if not self.ask(self.tx("Make your project list now?", "Montar sua lista de projetos agora?")):
            self.say(self.tx("   Skipped. The board starts without project cards; run setup.cmd again any time.",
                             "   Pulado. O quadro abre sem cartões de projeto; rode o setup.cmd de novo quando quiser."))
            self.note("Projects: skipped.", "Projetos: pulados.")
            return True
        from server import projects
        roots, typed = self.config.scan_roots(self.home, self.data), False
        found, unmarked = self.look(projects, roots, typed)
        picked = []
        if found:
            question = self.tx("Are your projects there? (n: you type where they are)",
                               "Seus projetos estão aí? (n: você digita onde eles estão)")
        else:
            question = self.tx("Keep these places anyway? (n: you type where your projects are)",
                               "Ficar com esses lugares mesmo assim? (n: você digita onde estão seus projetos)")
        if not self.ask(question, default=True):
            folder, typed = self.ask_projects_folder()
            if typed and self._is_a_project(projects, folder[0]):
                # The folder of the one project itself (M7 Step 8): it is added, its own subfolders
                # are parts of it and are not offered, and the usual places stay the ones looked in.
                self.say(self.tx("   This folder is a project itself: added.", "   Esta pasta já é um projeto: adicionada."))
                picked = [] if str(folder[0]) in found else [str(folder[0])]
                unmarked, typed = [], False
            elif typed:
                roots = folder
                found, unmarked = self.look(projects, roots, typed)
        if unmarked:
            shown = unmarked[:LIST_MAX]
            self.say(self.tx("   These folders have no such file yet. Some of them may be projects too:",
                             "   Estas pastas ainda não têm esse arquivo. Algumas podem ser projetos também:"))
            for i, f in enumerate(shown, 1):
                self.say("     %d. %s" % (i, Path(f).name))
            if len(unmarked) > LIST_MAX:
                self.say(self.tx("     (and %d more; add them later in data\\projects.yaml)",
                                 "     (e mais %d; dá para pôr depois em data\\projects.yaml)") % (len(unmarked) - LIST_MAX))
            picked = [shown[i] for i in self.ask_numbers(len(shown))]
        total = len(found) + len(picked)
        self.data.mkdir(parents=True, exist_ok=True)
        if total == 0:
            with open(projects_file, "w", encoding="utf-8", newline="\n") as f:
                f.write(EMPTY_PROJECTS)
            self.say(self.tx("   No projects yet: wrote an empty project list (data\\projects.yaml).",
                             "   Nenhum projeto ainda: lista de projetos vazia criada (data\\projects.yaml)."))
            self.note("Projects: an empty list.", "Projetos: uma lista vazia.")
            return True
        if typed:
            self.save_settings({"scan_roots": [str(p) for p in roots]})
        target, warnings = projects.write_draft(data_dir=self.data, home=self.home, extra_folders=picked)
        self.say(self.tx("   Done. Your project list is saved in %s. Change it any time; the board picks changes up by itself.",
                         "   Pronto. Sua lista de projetos está em %s. Mude quando quiser; o quadro vê as mudanças sozinho.")
                 % target)
        for w in warnings:
            self.say(self.tx("   note: %s", "   aviso: %s") % w)
        self.note("Projects on the board: %d." % total, "Projetos no quadro: %d." % total)
        return True

    def choose_planner(self):
        self.say(self.tx("\nStep 4 of 8: the planner, and which Python starts the board",
                         "\nPasso 4 de 8: o planejador, e qual Python abre o quadro"))
        self.say(self.tx("   The planner sends plain facts to Claude (project names, phases, next steps,",
                         "   O planejador manda fatos simples para o Claude (nomes de projetos, fases, próximos passos,"))
        self.say(self.tx("   milestone titles, deadlines, counts, and up to 5 recently edited file names per",
                         "   títulos de marcos, prazos, contagens e até 5 nomes de arquivos editados há pouco por"))
        self.say(self.tx("   project; never what you typed or what Claude answered) through your own Claude",
                         "   projeto; nunca o que você digitou nem o que o Claude respondeu) pelo seu próprio login"))
        self.say(self.tx("   Code login, and turns them into a few sentences for today.",
                         "   do Claude Code, e transforma isso em algumas frases para o seu dia."))
        saved = self.config.local_settings(self.data).get("planner")
        if saved is True or saved is False:
            self.say(self.tx("   Your saved answer is: planner %s. Enter keeps it.",
                             "   Sua resposta salva é: planejador %s. Enter mantém.")
                     % (self.tx("on", "ligado") if saved else self.tx("off", "desligado")))
        self.say(self.tx("   The daily report is separate and stays off: it would send the new lines of each",
                         "   O relatório diário é outra coisa e fica desligado: ele mandaria as linhas novas do plano"))
        self.say(self.tx("   project's plan and log files to Claude. To turn it on, write \"report\": true in",
                         "   e do registro de cada projeto para o Claude. Para ligar, escreva \"report\": true em"))
        self.say(self.tx("   data\\local-settings.json (it needs the planner on too).",
                         "   data\\local-settings.json (precisa do planejador ligado também)."))
        on = self.ask(self.tx("The planner uses your Claude plan about once every 10 quiet minutes, "
                              "at most 24 times a day. Turn it on?",
                              "O planejador usa o seu plano do Claude mais ou menos a cada 10 minutos sem atividade, "
                              "no máximo 24 vezes por dia. Ligar?"), default=saved is not False)
        self.ask_summary_hour()                 # M7 Step 8.4: the summary's hour, inside this step
        python = pythonw_path()
        if self.dry:
            self.say(self.tx("   [dry run] would save planner and python=%s to data\\local-settings.json",
                             "   [simulação] salvaria o planejador e python=%s em data\\local-settings.json") % python)
            return True
        path = self.save_settings({"planner": bool(on), "python": python})
        self.say(self.tx("   Planner %s. Saved, with the Python to start the board (%s), in %s.",
                         "   Planejador %s. Salvo, com o Python que abre o quadro (%s), em %s.")
                 % (self.tx("on", "ligado") if on else self.tx("off", "desligado"), python, path))
        self.note("Planner: %s." % ("on" if on else "off"), "Planejador: %s." % ("ligado" if on else "desligado"))
        return True

    def ask_summary_hour(self):
        """M7 Step 8.4, part of Step 4 (no step of its own): the hour of the summary, saved as
        "summary_hour" in data/local-settings.json. Enter keeps the saved hour (06:00 when none was
        saved); a time that is not one is asked again once, then the saved hour stays. A dry run
        says what it would save. Returns the hour."""
        raw = self.config.local_settings(self.data).get("summary_hour")
        saved = self.config.summary_hour(self.data)
        self.say(self.tx("   At that hour the board writes a short summary of the steps finished while you were away.",
                         "   Nessa hora o quadro escreve um resumo curto dos passos que terminaram enquanto você estava fora."))
        if self.config.parse_hour(raw):
            self.say(self.tx("   Your saved hour is %s. Enter keeps it.", "   Seu horário salvo é %s. Enter mantém.") % saved)
        else:
            self.say(self.tx("   Enter keeps %s.", "   Enter mantém %s.") % saved)
        question = self.tx("What time do you want your summary? (24 hours, for example 06:00 or 18:30)",
                           "A que horas você quer o seu resumo? (24 horas, por exemplo 06:00 ou 18:30)")
        hour = saved
        for attempt in (1, 2):
            answer = self.ask_text(question)
            if not answer:
                break
            got = self.config.parse_hour(answer)
            if got:
                hour = got
                break
            if attempt == 1:
                self.say(self.tx("   Please type a time like 06:00 or 18:30.",
                                 "   Digite um horário como 06:00 ou 18:30."))
            else:
                self.say(self.tx("   That is not a time either, so the hour stays %s.",
                                 "   Isso também não é um horário, então fica %s.") % saved)
        if self.dry:
            self.say(self.tx("   [dry run] would save summary_hour=%s to data\\local-settings.json",
                             "   [simulação] salvaria summary_hour=%s em data\\local-settings.json") % hour)
            return hour
        path = self.save_settings({"summary_hour": hour})
        self.say(self.tx("   Summary at %s. Saved in %s.", "   Resumo às %s. Salvo em %s.") % (hour, path))
        self.note("Summary at %s." % hour, "Resumo às %s." % hour)
        return hour

    def install_hooks(self):
        self.say(self.tx("\nStep 5 of 8: live updates from Claude Code", "\nPasso 5 de 8: novidades ao vivo do Claude Code"))
        snippet = hook_snippet()
        text = json.dumps(snippet, indent=2)
        self.say(self.tx("   Claude Code runs a small script of Crew Board's after each message, tool use and reply.",
                         "   O Claude Code roda um pequeno programa do Crew Board depois de cada mensagem, ação e resposta."))
        self.say(self.tx("   It writes one line of facts (never your words) to data\\activity.jsonl, and the board",
                         "   Ele escreve uma linha de fatos (nunca suas palavras) em data\\activity.jsonl, e o quadro"))
        self.say(self.tx("   shows it at once. And when a chat starts in a project on the board, it hands that chat",
                         "   mostra na hora. E quando um chat começa num projeto do quadro, ele passa a esse chat"))
        self.say(self.tx("   its current step and its team, so the chat works with the team without being asked.",
                         "   o passo atual e a equipe, e o chat trabalha com a equipe sem ninguém pedir."))
        self.say(self.tx("   These lines would be added to %s,",
                         "   Estas linhas seriam acrescentadas a %s,") % self.settings)
        self.say(self.tx("   Claude Code's own settings file (you do not need to read them):\n",
                         "   o arquivo de configurações do próprio Claude Code (não precisa ler):\n"))
        self.say("\n".join("     " + line for line in text.splitlines()))
        if not self.dry:
            self.data.mkdir(parents=True, exist_ok=True)
            with open(self.data / "hook-settings.snippet.json", "w", encoding="utf-8", newline="\n") as f:
                f.write(text + "\n")
            self.say(self.tx("\n   (Also saved to data\\hook-settings.snippet.json, to add by hand if you prefer.)",
                             "\n   (Também salvas em data\\hook-settings.snippet.json, para pôr à mão se preferir.)"))
        current = {}
        if self.settings.exists():
            try:
                current = json.loads(self.settings.read_text(encoding="utf-8-sig") or "{}")
            except (OSError, ValueError) as exc:
                self.say(self.tx("   Your settings.json could not be read as plain JSON (%s).",
                                 "   Não deu para ler o seu settings.json como JSON simples (%s).") % type(exc).__name__)
                self.say(self.tx("   Nothing was changed. Add the lines above by hand.",
                                 "   Nada foi mudado. Acrescente as linhas acima à mão."))
                self.note("Live updates: not added (settings.json unreadable).",
                          "Novidades ao vivo: não acrescentadas (settings.json ilegível).")
                return True
        try:
            merged, added = merge_hooks(current, snippet)
        except ValueError as exc:
            self.say(self.tx("   %s. Nothing was changed. Add the lines above by hand.",
                             "   %s. Nada foi mudado. Acrescente as linhas acima à mão.") % exc)
            self.note("Live updates: not added.", "Novidades ao vivo: não acrescentadas.")
            return True
        if not added:
            self.say(self.tx("   They are already in your settings: nothing to add.",
                             "   Elas já estão nas suas configurações: nada a acrescentar."))
            self.note("Live updates: already on.", "Novidades ao vivo: já estavam ligadas.")
            return True
        self.say(self.tx("   %d of 8 events get the new line; everything you already have there stays.",
                         "   %d de 8 eventos ganham a linha nova; tudo o que você já tem lá continua.") % len(added))
        old = stale_events(current, snippet)
        if old:
            self.say(self.tx("   %d of them replace an older line that points at another folder or Python",
                             "   %d delas trocam uma linha antiga que aponta para outra pasta ou outro Python") % len(old))
            self.say(self.tx("   (was this folder moved?). Only lines that mention cos_hook.py or join_hook.py are replaced.",
                             "   (esta pasta mudou de lugar?). Só as linhas que citam cos_hook.py ou join_hook.py são trocadas."))
        if not self.ask(self.tx("Add them to %s now (a backup copy is made first)?",
                                "Acrescentar em %s agora (uma cópia de segurança é feita antes)?") % self.settings):
            self.say(self.tx("   Skipped. The board still works; it refreshes from Claude's own files instead.",
                             "   Pulado. O quadro funciona assim mesmo; ele se atualiza pelos arquivos do próprio Claude."))
            self.note("Live updates: skipped.", "Novidades ao vivo: puladas.")
            return True
        self.write_settings(merged)
        self.say(self.tx("   Added. New Claude Code chats pick it up.", "   Acrescentado. Os próximos chats do Claude Code já vão usar."))
        self.note("Live updates: on.", "Novidades ao vivo: ligadas.")
        return True

    def write_settings(self, merged):
        """Claude Code's settings file, written whole (atomic), a backup copy of the old one made first."""
        self.settings.parent.mkdir(parents=True, exist_ok=True)
        if self.settings.exists():
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = self.settings.with_name("settings.backup-%s.json" % stamp)
            shutil.copy2(str(self.settings), str(backup))
            self.say(self.tx("   Backup: %s", "   Cópia de segurança: %s") % backup)
        tmp = self.settings.with_name("settings.json.cos-tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(merged, f, indent=2)
            f.write("\n")
        os.replace(tmp, self.settings)

    def install_memory_saver(self):
        """M7 Step 8.6 (setup.py --memory-saver): Crew Board's memory saver on Claude Code's PreCompact
        event. Just before Claude Code shrinks a full chat, it rewrites the project's NOW.md. The entry is
        shown in full and asked first; a backup copy is made first; every entry already there stays."""
        self.say(self.tx("\nThe memory saver: NOW.md rewritten just before Claude Code shrinks a full chat",
                         "\nO guarda da memória: o NOW.md reescrito logo antes de o Claude Code encolher um chat cheio"))
        snippet = now_hook_snippet()
        self.say(self.tx("   When a chat gets full, Claude Code shrinks it on its own. Just before that, a small script",
                         "   Quando um chat enche, o Claude Code o encolhe sozinho. Logo antes, um pequeno programa"))
        self.say(self.tx("   of Crew Board's rewrites the project's NOW.md, so the chat picks up from it. It reads no",
                         "   do Crew Board reescreve o NOW.md do projeto, e o chat continua dali. Ele não lê"))
        self.say(self.tx("   chat text. These lines would be added to %s:\n",
                         "   texto do chat. Estas linhas seriam acrescentadas a %s:\n") % self.settings)
        self.say("\n".join("     " + line for line in json.dumps(snippet, indent=2).splitlines()))
        current = {}
        if self.settings.exists():
            try:
                current = json.loads(self.settings.read_text(encoding="utf-8-sig") or "{}")
            except (OSError, ValueError) as exc:
                self.say(self.tx("   Your settings.json could not be read as plain JSON (%s). Nothing was changed.",
                                 "   Não deu para ler o seu settings.json como JSON simples (%s). Nada foi mudado.")
                         % type(exc).__name__)
                self.note("Memory saver: not added (settings.json unreadable).",
                          "Guarda da memória: não acrescentado (settings.json ilegível).")
                return True
        try:
            merged, added = merge_hooks(current, snippet)
        except ValueError as exc:
            self.say(self.tx("   %s. Nothing was changed.", "   %s. Nada foi mudado.") % exc)
            self.note("Memory saver: not added.", "Guarda da memória: não acrescentado.")
            return True
        if not added:
            self.say(self.tx("   It is already in your settings: nothing to add.",
                             "   Ele já está nas suas configurações: nada a acrescentar."))
            self.note("Memory saver: already on.", "Guarda da memória: já estava ligado.")
            return True
        self.say(self.tx("   Everything you already have there stays.", "   Tudo o que você já tem lá continua."))
        if not self.ask(self.tx("Add it to %s now (a backup copy is made first)?",
                                "Acrescentar em %s agora (uma cópia de segurança é feita antes)?") % self.settings):
            self.say(self.tx("   Skipped. NOW.md is still written at every verdict.",
                             "   Pulado. O NOW.md continua sendo escrito a cada veredito."))
            self.note("Memory saver: skipped.", "Guarda da memória: pulado.")
            return True
        self.write_settings(merged)
        self.say(self.tx("   Added. New Claude Code chats pick it up.", "   Acrescentado. Os próximos chats do Claude Code já vão usar."))
        self.note("Memory saver: on.", "Guarda da memória: ligado.")
        return True

    def install_skills(self):
        """Step 5, part 2 (M7 Step 5b): the /crew-board command, so it works in any folder."""
        self.say(self.tx("\nStep 5 of 8, part 2: the /crew-board command (start a project from any Claude chat)",
                         "\nPasso 5 de 8, parte 2: o comando /crew-board (comece um projeto de qualquer chat do Claude)"))
        target = self.home / ".claude" / "skills"
        self.say(self.tx("   /crew-board plans a new project with you in any Claude chat and puts its team on the",
                         "   O /crew-board planeja um projeto novo com você em qualquer chat do Claude e põe a equipe"))
        self.say(self.tx("   board. It would be copied into %s:",
                         "   no quadro. Ele seria copiado para %s:") % target)
        todo, refresh = [], []
        for name in SKILLS:
            src, dst = ROOT / "skills" / name, target / name
            if not (src / "SKILL.md").is_file():
                self.say(self.tx("   %s: missing from this folder (skills\\%s), skipped.",
                                 "   %s: não está nesta pasta (skills\\%s), pulado.") % (name, name))
                continue
            if dst.exists():
                if name == "crew-board" and written_by_setup(dst):
                    # Crew Board's own earlier copy (it holds the home file setup wrote): refreshed, so
                    # a moved or updated Crew Board is found again. The old copy is moved, never deleted.
                    refresh.append(name)
                    todo.append(name)
                    self.say(self.tx("   %s: Crew Board's own earlier copy; it would be refreshed (the old copy is moved",
                                     "   %s: a cópia anterior do próprio Crew Board; ela seria atualizada (a cópia antiga vai") % name)
                    self.say(self.tx("   to the leftovers folder first, never deleted).",
                                     "   antes para a pasta de sobras, nunca é apagada)."))
                    continue
                self.say(self.tx("   %s: you already have a skill with this name; yours is kept, not overwritten.",
                                 "   %s: você já tem uma habilidade com este nome; a sua fica, não é substituída.") % name)
                continue
            todo.append(name)
            self.say("   %s" % name)
        if not todo:
            self.say(self.tx("   Nothing to add.", "   Nada a acrescentar."))
            self.note("/crew-board: already there.", "/crew-board: já estava lá.")
            return True
        question = (self.tx("Add and refresh them now?", "Acrescentar e atualizar agora?") if refresh
                    else self.tx("Add it now?", "Acrescentá-la agora?"))
        if self.dry:
            self.ask(question)                    # prints the dry-run line, changes nothing
            return True
        if not self.ask(question):
            self.say(self.tx("   Skipped. Run setup.cmd again any time to add them.",
                             "   Pulado. Rode o setup.cmd de novo quando quiser acrescentar."))
            self.note("/crew-board: skipped.", "/crew-board: pulado.")
            return True
        for name in todo:
            dst = target / name
            if name in refresh:
                stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                old = Path(self.config.leftovers_dir()) / "skills" / ("%s-%s" % (name, stamp))
                old.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(old))
                self.say(self.tx("   The old copy of %s was moved to %s", "   A cópia antiga de %s foi movida para %s")
                         % (name, old))
            shutil.copytree(str(ROOT / "skills" / name), str(dst), ignore=shutil.ignore_patterns("__pycache__"))
            if name == "crew-board":
                home_file = dst / HOME_FILE
                with open(home_file, "w", encoding="utf-8", newline="\n") as f:
                    json.dump({"folder": ROOT.as_posix(), "python": hook_python(),
                               "written": dt.date.today().isoformat(), "about": HOME_ABOUT}, f, indent=2)
                    f.write("\n")
        self.say(self.tx("   %s. Type /crew-board help in a new Claude chat to see the commands.",
                         "   %s. Digite /crew-board help num chat novo do Claude para ver os comandos.") % (
            self.tx("Added and refreshed", "Acrescentado e atualizado") if refresh else self.tx("Added", "Acrescentado")))
        self.note("/crew-board: added.", "/crew-board: acrescentado.")
        return True

    # -- uninstall (M7 Step 5b) ---------------------------------------------------------
    def remove_hooks(self):
        self.say(self.tx("Part 1 of 3: the live updates, Crew Board's lines in Claude Code's settings",
                         "Parte 1 de 3: as novidades ao vivo, as linhas do Crew Board nas configurações do Claude Code"))
        if not self.settings.exists():
            self.say(self.tx("   %s does not exist: nothing to remove.", "   %s não existe: nada a tirar.") % self.settings)
            return True
        try:
            current = json.loads(self.settings.read_text(encoding="utf-8-sig") or "{}")
            new, removed = unmerge_hooks(current)
        except (OSError, ValueError) as exc:
            self.say(self.tx("   Your settings.json could not be read as plain JSON (%s). Nothing was changed;",
                             "   Não deu para ler o seu settings.json como JSON simples (%s). Nada foi mudado;")
                     % type(exc).__name__)
            self.say(self.tx("   remove the lines that mention cos_hook.py, join_hook.py or now_hook.py by hand.",
                             "   tire à mão as linhas que citam cos_hook.py, join_hook.py ou now_hook.py."))
            return True
        if not removed:
            self.say(self.tx("   No Crew Board lines in %s: nothing to remove.",
                             "   Nenhuma linha do Crew Board em %s: nada a tirar.") % self.settings)
            return True
        live = [e for e in removed if e != "PreCompact"]
        if live:
            self.say(self.tx("   %d of 8 events hold a Crew Board line (it mentions cos_hook.py): %s.",
                             "   %d de 8 eventos têm uma linha do Crew Board (ela cita cos_hook.py): %s.")
                     % (len(live), ", ".join(live)))
        if any(_kind(h.get("command")) == "join" for e in (current.get("hooks") or {}).values()
               if isinstance(e, list) for _, h in _hook_items(e)):
            self.say(self.tx("   SessionStart also holds the team greeter (it mentions join_hook.py).",
                             "   SessionStart também tem o recepcionista da equipe (ele cita join_hook.py)."))
        if "PreCompact" in removed:
            self.say(self.tx("   PreCompact holds the memory saver (it mentions now_hook.py).",
                             "   PreCompact tem o guarda da memória (ele cita now_hook.py)."))
        self.say(self.tx("   Every other setting stays as it is.", "   Todas as outras configurações ficam como estão."))
        if not self.ask(self.tx("Remove them from %s now (a backup copy is made first)?",
                                "Tirar de %s agora (uma cópia de segurança é feita antes)?") % self.settings):
            if not self.dry:
                self.say(self.tx("   Kept. The board still gets the live updates.",
                                 "   Mantidas. O quadro continua recebendo as novidades ao vivo."))
            return True
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = self.settings.with_name("settings.backup-%s.json" % stamp)
        shutil.copy2(str(self.settings), str(backup))
        self.say(self.tx("   Backup: %s", "   Cópia de segurança: %s") % backup)
        tmp = self.settings.with_name("settings.json.cos-tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(new, f, indent=2)
            f.write("\n")
        os.replace(tmp, self.settings)
        self.say(self.tx("   Removed. New Claude Code chats no longer write to the board.",
                         "   Tirado. Os chats novos do Claude Code não escrevem mais no quadro."))
        return True

    def remove_task(self):
        self.say(self.tx("\nPart 2 of 3: the logon task \"%s\"", "\nParte 2 de 3: a tarefa que abre o quadro quando você entra no Windows, \"%s\"")
                 % TASK_NAME)
        if sys.platform != "win32":
            self.say(self.tx("   Not Windows: there is no logon task.", "   Não é Windows: não há tarefa de inicialização."))
            return True
        if self.dry:
            self.ask(self.tx("Remove the logon task, if it is registered?",
                             "Tirar a tarefa que abre o quadro quando você entra no Windows, se ela existir?"))
            return True
        q = self.run_program(["schtasks", "/Query", "/TN", TASK_NAME], capture_output=True, creationflags=_no_window())
        if q.returncode != 0:
            self.say(self.tx("   No logon task is registered: nothing to remove.",
                             "   Nenhuma tarefa de inicialização encontrada: nada a tirar."))
            return True
        if not self.ask(self.tx("Remove the logon task, so the board no longer opens when you log on?",
                                "Tirar a tarefa, para o quadro não abrir mais quando você entra no Windows?")):
            self.say(self.tx("   Kept. The board still opens when you log on.",
                             "   Mantida. O quadro continua abrindo quando você entra no Windows."))
            return True
        r = self.run_program(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], capture_output=True, text=True,
                             creationflags=_no_window())
        if r.returncode != 0:
            self.say(self.tx("   Task Scheduler said: %s", "   O Agendador de Tarefas disse: %s")
                     % ((r.stderr or r.stdout or "").strip()))
            self.say(self.tx("   Remove it by hand: Task Scheduler, Task Scheduler Library, \"%s\".",
                             "   Tire à mão: Agendador de Tarefas, Biblioteca do Agendador de Tarefas, \"%s\".") % TASK_NAME)
        else:
            self.say(self.tx("   Removed.", "   Tirada."))
        return True

    def stop_running_board(self):
        self.say(self.tx("\nPart 3 of 3: the board, if it is running", "\nParte 3 de 3: o quadro, se estiver aberto"))
        if not self.ask(self.tx("Stop the board now, if it is running?", "Fechar o quadro agora, se estiver aberto?")):
            if not self.dry:
                self.say(self.tx("   Left as it is.", "   Deixado como está."))
            return True
        got = self.stop_board()
        if got is True:
            self.say(self.tx("   Stopped.", "   Fechado."))
        elif got is False:
            self.say(self.tx("   The board was not running.", "   O quadro não estava aberto."))
        else:
            self.say(self.tx("   A board answers, but it cannot be told apart from another program, so it was left "
                             "running. Close it yourself.",
                             "   Um quadro responde, mas não dá para ter certeza de que é o nosso, então ficou aberto. "
                             "Feche você mesmo."))
        return True

    def uninstall(self):
        if self.dry:
            self.say(self.tx("DRY RUN: every part is shown, nothing is removed, written or stopped.\n",
                             "SIMULAÇÃO: cada parte é mostrada, nada é tirado, escrito ou fechado.\n"))
        self.say(self.tx("Removing Crew Board's part from this computer, each part asked first.",
                         "Tirando a parte do Crew Board deste computador, cada parte perguntada antes."))
        self.say(self.tx("Your projects, Crew Board's own folder and the installed skills stay where they are.\n",
                         "Seus projetos, a pasta do Crew Board e as habilidades instaladas ficam onde estão.\n"))
        for part in (self.remove_hooks, self.remove_task, self.stop_running_board):
            part()
        target = self.home / ".claude" / "skills"
        kept = [n for n in SKILLS if (target / n).exists()]
        if kept:
            self.say(self.tx("\nThe /crew-board skill stays in %s. /crew-board still plans a project there; it says once",
                             "\nA habilidade /crew-board fica em %s. O /crew-board continua planejando projetos lá; ele avisa uma vez")
                     % target)
            self.say(self.tx("that the board is not there.", "que o quadro não está lá."))
        self.say(self.tx("\nDone.", "\nPronto."))
        return 0

    def _task_points_here(self):
        """True unless the registered task clearly runs a launch.py from another folder."""
        r = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME, "/XML"], capture_output=True,
                           creationflags=_no_window())
        raw = r.stdout or b""
        if r.returncode != 0 or not raw:
            return True
        text = None
        for enc in ("utf-16", "utf-8", "mbcs"):
            try:
                text = raw.decode(enc)
                if "launch.py" in text:
                    break
            except (UnicodeError, LookupError):
                continue
        if not text or "launch.py" not in text:
            return True
        return str(ROOT / "start" / "launch.py") in text

    def register_task(self):
        self.say(self.tx("\nStep 6 of 8: open the board by itself when you log on to Windows",
                         "\nPasso 6 de 8: abrir o quadro sozinho quando você entra no Windows"))
        if sys.platform != "win32":
            self.say(self.tx("   Not Windows: skipped. Start the board with: python start/launch.py",
                             "   Não é Windows: pulado. Abra o quadro com: python start/launch.py"))
            return True
        from start import make_task_xml
        user = make_task_xml.current_user()
        target = self.data / "Crew-Board-logon.xml"
        self.say(self.tx("   A Task Scheduler task for %s: 30 seconds after you log on it runs",
                         "   Uma tarefa do Agendador de Tarefas para %s: 30 segundos depois que você entra no Windows, ela abre") % user)
        self.say(self.tx("   start\\launch.py with pythonw (no window). It only starts the board.",
                         "   start\\launch.py com o pythonw (sem janela). Ela só abre o quadro."))
        if not self.dry:
            self.data.mkdir(parents=True, exist_ok=True)
            make_task_xml.write(target)
            self.say(self.tx("   The task file: %s", "   O arquivo da tarefa: %s") % target)
        query = ["schtasks", "/Query", "/TN", TASK_NAME]
        create = ["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(target)]
        exists = False
        if not self.dry:
            exists = subprocess.run(query, capture_output=True, creationflags=_no_window()).returncode == 0
        stale = False
        if exists:
            stale = not self._task_points_here()
            self.say(self.tx("   A task named \"%s\" is already registered.",
                             "   Uma tarefa chamada \"%s\" já está registrada.") % TASK_NAME)
            if stale:
                self.say(self.tx("   It points at another folder or Python than this one (was this folder moved?).",
                                 "   Ela aponta para outra pasta ou outro Python (esta pasta mudou de lugar?)."))
            if not self.ask(self.tx("Replace it with this one?", "Trocar por esta?"), default=stale):
                self.say(self.tx("   Kept the existing task.", "   A tarefa que já existia foi mantida."))
                self.note("Opens at logon: the task you had stays.", "Abre ao entrar no Windows: a tarefa que existia fica.")
                return True
            create.append("/F")
        elif not self.ask(self.tx("Register it now?", "Criar essa tarefa agora?")):
            self.say(self.tx("   Skipped. You can import %s in Task Scheduler later.",
                             "   Pulado. Dá para importar %s no Agendador de Tarefas depois.") % target.name)
            self.note("Opens at logon: skipped.", "Abre ao entrar no Windows: pulado.")
            return True
        r = subprocess.run(create, capture_output=True, text=True, creationflags=_no_window())
        if r.returncode != 0:
            self.say(self.tx("   Task Scheduler said: %s", "   O Agendador de Tarefas disse: %s") % (r.stderr or r.stdout).strip())
            self.say(self.tx("   Nothing else changed. You can import %s in Task Scheduler by hand.",
                             "   Nada mais mudou. Dá para importar %s no Agendador de Tarefas à mão.") % target)
            self.note("Opens at logon: not registered.", "Abre ao entrar no Windows: não registrado.")
        else:
            self.say(self.tx("   Registered. To remove it: Task Scheduler, Task Scheduler Library, right-click "
                             "\"%s\", Delete.",
                             "   Registrada. Para tirar: Agendador de Tarefas, Biblioteca do Agendador de Tarefas, "
                             "botão direito em \"%s\", Excluir.") % TASK_NAME)
            self.note("Opens at logon: yes.", "Abre ao entrar no Windows: sim.")
        return True

    def ask_owner(self):
        """M7 Step 9b: what the board calls the person, asked once and saved in data/owner.json; the
        default is the first word of this computer account's name. A name already saved is kept and
        never asked again. Enter takes the default; with no default and no answer nothing is saved and
        the board says "you"."""
        saved = self.config.owner_name(self.data)
        if saved:
            self.say(self.tx("   The board calls you %s: kept.", "   O quadro chama você de %s: mantido.") % saved)
            return
        default = self.config.account_name()
        hint = default or self.tx("no name, the board says \"you\"", "sem nome, o quadro diz \"você\"")
        question = self.tx("What should the board call you? (Enter: %s)", "Como o quadro deve chamar você? (Enter: %s)") % hint
        while True:
            typed = self.ask_text(question)
            if self.dry:
                return
            if not typed or self.config.clean_owner_name(typed):
                break
            self.say(self.tx("   That cannot be a name here: up to %d characters, no email address.",
                             "   Isso não serve de nome aqui: até %d caracteres, sem endereço de email.") % self.config.OWNER_MAX)
        try:
            name = self.config.save_owner_name(typed or default, self.data)
        except OSError:
            # 9b round 2: a data folder that cannot be written gives one plain line, never a Python error
            self.say(self.tx("   The name could not be saved (the data folder cannot be written): the board says "
                             "\"you\". Run setup.cmd again to add one.",
                             "   Não deu para salvar o nome (a pasta de dados não aceita gravação): o quadro diz "
                             "\"você\". Rode o setup.cmd de novo para pôr um."))
            return
        if name:
            self.say(self.tx("   Saved: the board calls you %s.", "   Salvo: o quadro chama você de %s.") % name)
            self.note("Name: the board calls you %s." % name, "Nome: o quadro chama você de %s." % name)
        else:
            self.say(self.tx("   No name saved: the board says \"you\". Run setup.cmd again to add one.",
                             "   Nenhum nome salvo: o quadro diz \"você\". Rode o setup.cmd de novo para pôr um."))

    def start_board(self):
        self.say(self.tx("\nStep 7 of 8: start the board", "\nPasso 7 de 8: abrir o quadro"))
        self.ask_owner()
        if not self.ask(self.tx("Start the board and open it now?", "Abrir o quadro agora?")):
            self.say(self.tx("   Skipped. Double-click start\\start_board.cmd whenever you want it.",
                             "   Pulado. Clique duas vezes em start\\start_board.cmd quando quiser."))
            self.note("Board: not started yet.", "Quadro: ainda não aberto.")
            return True
        subprocess.Popen([pythonw_path(), str(ROOT / "start" / "launch.py")], cwd=str(ROOT),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, creationflags=_no_window())
        self.board_started = True
        self.say(self.tx("   Starting. It opens at http://127.0.0.1:%d/ in a few seconds.",
                         "   Abrindo. Ele aparece em http://127.0.0.1:%d/ em alguns segundos.") % self.config.PORT)
        self.note("Board: started at http://127.0.0.1:%d/." % self.config.PORT,
                  "Quadro: aberto em http://127.0.0.1:%d/." % self.config.PORT)
        return True

    # -- step 3, part 3 (M7 Step 8.1): each project folder's own id file ----------------------
    def write_ids(self):
        """Each board project's own folder gets its small hidden id file (server/placing.ID_FILE), so
        its chats find its card even when the folder is renamed or a chat is opened above it. Asked
        first; an id file already there is never overwritten; never the home folder, a drive or the
        Desktop itself (placing.shared_kind)."""
        projects_file = self.data / "projects.yaml"
        if not projects_file.exists():
            return True
        from server import placing, projects
        try:
            doc, _ = projects.load_projects_checked(projects_file)
        except Exception:
            return True
        todo = []
        for p in doc.get("projects") or []:
            if not (isinstance(p, dict) and isinstance(p.get("id"), str)):
                continue
            for f in p.get("folders") or []:
                if Path(str(f)).is_dir() and not placing.shared_kind(f, self.home) and placing.read_id(f) != p["id"]:
                    todo.append((p["id"], str(f)))
        if not todo:
            return True
        self.say(self.tx("   Each project folder can hold a small hidden file, %s, with only the project's id in it.",
                         "   Cada pasta de projeto pode ter um arquivo pequeno e oculto, %s, só com o id do projeto.")
                 % placing.ID_FILE)
        self.say(self.tx("   Its chats then find its card even if the folder is renamed. Nothing else in the folder changes.",
                         "   Assim as conversas dela acham o cartão mesmo se a pasta mudar de nome. Nada mais muda na pasta."))
        if not self.ask(self.tx("Add it to your %d project folders?", "Pôr esse arquivo nas suas %d pastas de projeto?")
                        % len(todo), default=True):
            self.say(self.tx("   Skipped. Chats are found by the folder name; run setup.cmd again any time.",
                             "   Pulado. As conversas são achadas pelo nome da pasta; rode o setup.cmd de novo quando quiser."))
            self.note("Project id files: skipped.", "Arquivos de id dos projetos: pulados.")
            return True
        made = kept = 0
        for pid, folder in todo:
            got = placing.write_id(folder, pid)
            if got == "written":
                made += 1
            elif got == "other":
                kept += 1
                self.say(self.tx("   %s already holds another project's id file: left as it is.",
                                 "   %s já tem o arquivo de id de outro projeto: deixado como está.") % Path(folder).name)
            elif got != "same":
                self.say(self.tx("   %s: the id file could not be written; its chats are found by the folder name.",
                                 "   %s: o arquivo de id não pôde ser escrito; as conversas são achadas pelo nome da pasta.")
                         % Path(folder).name)
        self.say(self.tx("   Done: %d id files written.", "   Pronto: %d arquivos de id escritos.") % made)
        self.note("Project id files: %d written." % made, "Arquivos de id dos projetos: %d escritos." % made)
        return True

    # -- step 8 (M7 Step 8.1): the self-test, as docs/M7-STEP8.1-DESIGN.md section 6 draws it -----------
    def _fetch_json(self, path):
        """GET path from the running board, as JSON; None when the board does not answer."""
        import urllib.request
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (self.config.PORT, path), timeout=5) as r:
                return json.loads(r.read().decode("utf-8"))
        except (OSError, ValueError):
            return None

    def _send_event(self, event):
        """Pipe one event into the hook, as Claude Code does; True when the hook took it."""
        env = dict(os.environ, COS_DATA_DIR=str(self.data))
        try:
            r = subprocess.run([hook_python(), str(ROOT / "hooks" / "cos_hook.py")], input=json.dumps(event).encode("utf-8"),
                               capture_output=True, timeout=30, env=env, creationflags=_no_window())
        except (OSError, subprocess.SubprocessError):
            return False
        return r.returncode == 0

    def _test_project(self):
        """(id, name, folder) of the first board project whose folder is there, or None."""
        from server import placing, projects
        try:
            doc, _ = projects.load_projects_checked(self.data / "projects.yaml")
        except Exception:
            return None
        for p in doc.get("projects") or []:
            if not (isinstance(p, dict) and isinstance(p.get("id"), str)):
                continue
            for f in p.get("folders") or []:
                if Path(str(f)).is_dir() and not placing.shared_kind(f, self.home):
                    return p["id"], str(p.get("name") or p["id"]), str(f)
        return None

    def _wait(self, seconds, check):
        """check() every 2 seconds until it gives something, for at most seconds."""
        end = self.clock() + seconds
        while True:
            got = check()
            if got is not None or self.clock() >= end:
                return got
            self.sleep(2)

    def _try_again(self):
        if self.yes or self.dry:
            return False                      # nobody there to open a window: never a loop
        return self.ask(self.tx("Try again? (y/n)", "Tentar de novo? (s/n)"), hint=False)

    def _part1(self, pid, folder):
        """Setup's own event goes through the hook; the board must list it."""
        sid = "crew-board-self-test-%s" % os.urandom(4).hex()
        since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 5))
        if self._wait(30, lambda: True if self.fetch_json("/api/version") else None) is None:
            return False
        self.send_event({"hook_event_name": "SessionEnd", "session_id": sid, "cwd": folder, "reason": "other"})

        def seen():
            got = self.fetch_json("/api/activity?since=%s" % since)
            lines = (got or {}).get("lines") or []
            return True if any(ln.get("session") == sid for ln in lines if isinstance(ln, dict)) else None
        return self._wait(20, seen) is True

    PLACE_GRACE_S = 30      # a new chat still unplaced is read again this long (the board looks again
                            # for its folder after 2, 4, 8 and 16 seconds: placing.Resolver.folder_of)

    def _part2(self, pid):
        """A real chat: the first new chat the board shows within 2 minutes, and its project. A new chat
        the board shows unplaced is read again for up to PLACE_GRACE_S (inside the 2 minutes) before it
        is judged: its session file, and the folder in it, come a moment after its first line (round 2,
        skeptic N7). Bounded: the same 2-second reads, never past the 2 minutes."""
        board = self.fetch_json("/api/board") or {}
        before = {s.get("session") for s in (board.get("live") or {}).get("sessions") or [] if isinstance(s, dict)}
        seen = {}

        def fresh():
            b = self.fetch_json("/api/board") or {}
            for s in (b.get("live") or {}).get("sessions") or []:
                if isinstance(s, dict) and s.get("session") not in before \
                        and not str(s.get("session") or "").startswith("crew-board-self-test-"):
                    if str(s.get("project") or "unassigned") != "unassigned":
                        return s
                    seen["chat"] = s
                    at = seen.setdefault("at", self.clock())
                    if self.clock() - at >= self.PLACE_GRACE_S:
                        return s
            return None
        got = self._wait(120, fresh)
        return got if got is not None else seen.get("chat")

    def self_test(self):
        self.say(self.tx("\nStep 8 of 8: self-test", "\nPasso 8 de 8: autoteste"))
        if self.dry:
            self.say(self.tx("   [dry run] would send one test event and wait for a chat on its card.",
                             "   [simulação] mandaria um evento de teste e esperaria uma conversa no cartão."))
            return True
        target = self._test_project() if self.board_started else None
        if target is None:
            if not self.board_started:
                self.say(self.tx("   Skipped: the board is not running (step 7 was skipped).",
                                 "   Pulado: o quadro não está aberto (o passo 7 foi pulado)."))
            else:
                self.say(self.tx("   Skipped: no project on the board has a folder yet.",
                                 "   Pulado: nenhum projeto do quadro tem pasta ainda."))
            self.say(self.tx("   Start the board, then open a Claude Code window in a",
                             "   Abra o quadro e depois uma janela do Claude Code na pasta"))
            self.say(self.tx("   project folder: its chat shows on that project's card.",
                             "   de um projeto: a conversa aparece no cartão dele."))
            self.self_test_result = "not run"
            self.note("Self-test: not run.", "Autoteste: não rodou.")
            return True
        pid, name, folder = target
        self.say(self.tx("   Part 1 of 2: the board can see events", "   Parte 1 de 2: o quadro vê eventos"))
        while not self._part1(pid, folder):
            self.say(self.tx("   [x] The board did not see setup's own test event.",
                             "   [x] O quadro não viu o evento de teste da instalação."))
            self.say(self.tx("       Check that the board opened at http://127.0.0.1:%d/, then answer.",
                             "       Confira se o quadro abriu em http://127.0.0.1:%d/ e responda.") % self.config.PORT)
            if not self._try_again():
                return self._not_passed()
        self.say(self.tx("   [ok] The board saw setup's own test event.",
                         "   [ok] O quadro viu o evento de teste da instalação."))
        self.say(self.tx("   Part 2 of 2: a real chat lands on its card",
                         "   Parte 2 de 2: uma conversa de verdade chega ao cartão"))
        for line in self.tx(("   Open a new Claude Code window in the %s" % name, "   folder and send it one message."),
                            ("   Abra uma nova janela do Claude Code na pasta de", "   %s e mande uma mensagem." % name)):
            self.say(line)
        while True:
            self.say(self.tx("   Waiting up to 2 minutes ...", "   Esperando até 2 minutos ..."))
            s = self._part2(pid)
            if s is not None and str(s.get("project") or "").lower() == pid.lower():
                self.say(self.tx("   [ok] Your chat landed on %s at %s.", "   [ok] Sua conversa chegou em %s às %s.")
                         % (name, time.strftime("%H:%M")))
                self.self_test_result = "passed"
                self.note("Self-test: passed. Chats land on their cards.",
                          "Autoteste: passou. As conversas chegam aos cartões.")
                return True
            if s is None:
                self.say(self.tx("   [x] No chat from %s reached the board.",
                                 "   [x] Nenhuma conversa de %s chegou ao quadro.") % name)
                self.say(self.tx("       Close every Claude Code window, open one in the",
                                 "       Feche todas as janelas do Claude Code, abra uma na"))
                self.say(self.tx("       %s folder, send one message, then answer.",
                                 "       pasta de %s, mande uma mensagem e responda.") % name)
            else:
                other = s.get("name") if s.get("project") not in (None, "unassigned") else None
                other = other or self.tx("\"chats I couldn't place\"", "\"conversas que não consegui colocar\"")
                self.say(self.tx("   [x] Your chat landed on %s, not on %s.",
                                 "   [x] Sua conversa chegou em %s, não em %s.") % (other, name))
                for line in self.tx(("       Check that the window was opened in the %s" % name, "       folder, then answer."),
                                    ("       Confira se a janela foi aberta na pasta de", "       %s e responda." % name)):
                    self.say(line)
            if not self._try_again():
                return self._not_passed()

    def _not_passed(self):
        self.self_test_result = "not passed"
        self.note("Self-test: not passed. Until it passes, new chats wait\n   in \"chats I couldn't place\" on the board.",
                  "Autoteste: não passou. Até passar, conversas novas\n   esperam em \"conversas que não consegui colocar\".")
        return True

    def run(self):
        if self.dry:
            self.say(self.tx("DRY RUN: every step is shown, nothing is installed, written or registered.\n",
                             "SIMULAÇÃO: cada passo é mostrado, nada é instalado, escrito ou registrado.\n"))
        if not self.check_python():
            return 1
        if not self.install_packages():
            return 1
        for step in (self.make_data, self.write_ids, self.choose_planner, self.install_hooks,
                     self.install_skills, self.register_task, self.start_board, self.self_test):
            if not step():
                return 1
        self.say(self.tx("\nSummary:", "\nResumo:"))
        if self.dry:
            self.say(self.tx("   Dry run: nothing was changed.", "   Simulação: nada foi mudado."))
        else:
            for line in self.summary:
                self.say("   %s" % line)
        # M7 Step 8.1: the plain "Done." only after the self-test passed.
        if self.self_test_result == "not passed":
            self.say(self.tx("\nDone, but the self-test did not pass.", "\nPronto, mas o autoteste não passou."))
        elif self.self_test_result == "not run":
            self.say(self.tx("\nDone, but the self-test did not run.", "\nPronto, mas o autoteste não rodou."))
        else:
            self.say(self.tx("\nDone.", "\nPronto."))
        return 0


def main(argv, inp=input, out=print):
    """--lang=en or --lang=pt (setup.cmd passes the one it asked); without it the language is
    asked here first, before anything else (--yes takes English). Ctrl+C ends setup with one
    plain line, never a Python error (M7 Step 8)."""
    lang = next((a.split("=", 1)[1].lower() for a in argv if a.startswith("--lang=")), None)
    try:
        if lang not in LANGS:
            lang = "en" if "--yes" in argv else pick_language(inp, out)
        s = Setup(dry_run="--dry-run" in argv, assume_yes="--yes" in argv, inp=inp, out=out, lang=lang)
        if "--uninstall" in argv:
            return s.uninstall()
        if "--memory-saver" in argv:
            s.install_memory_saver()
            for line in s.summary:
                out("   " + line)
            return 0
        return s.run()
    except KeyboardInterrupt:
        en = "Setup stopped. Nothing more was changed; run setup.cmd again any time."
        pt = "Setup interrompido. Nada mais foi mudado; rode o setup.cmd de novo quando quiser."
        out("")
        out({"en": en, "pt": pt}.get(lang) or en + " / " + pt)
        return 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")      # an odd character in a path never stops setup
        except (AttributeError, ValueError):
            pass
    sys.exit(main(sys.argv[1:]))
