"""Publishing gate: refuses a folder (or a git push) that would leak private data.

Usage:
    python tools/gate.py [FOLDER] [--words FILE] [--pre-push]

FOLDER defaults to the folder this script lives in (the repo). What is checked:
- not a git repo yet: every file in the folder;
- a git repo: every file git would publish (tracked, plus new files that .gitignore does
  not exclude), so ignored local files such as tests/out do not count;
- with --pre-push: every file of every commit that is not on a remote yet, exactly as it
  was committed, plus the e-mail of each of those commits.

It blocks when:
- a file is a work log, audio, picture, video or log file (.jsonl .log .mp3 .wav .m4a .ogg
  .flac .png .jpg .jpeg .gif .webp .bmp .mp4 .mov .webm). The one exception: the five page
  icons in BUILTIN_ICONS (or the list a caller passes) ship when each matches its listed
  SHA-256 byte for byte and holds only IHDR, PLTE, IDAT, IEND and tRNS chunks. A changed icon
  needs its new hash both in BUILTIN_ICONS here and in publish/allowed-icons.json;
- a file sits under data/ other than data/projects.example.yaml and
  data/schedule.example.yaml (data/ is your private folder);
- a file contains something shaped like a real key or secret: an Anthropic key, a Google
  API key, a GitHub token, an AWS access key, a Slack token, a private key block, or a
  password written out after an equals sign;
- a file name or file text contains a word from the optional word list (one word or phrase
  per line, case does not matter, # starts a comment). A space, hyphen or underscore in an
  entry matches any of the three or nothing, so "Space Game" also catches space-game and
  spacegame. "word:" before an entry matches whole words only ("word:Anvil" does not catch
  "anvils"); "re:" before an entry is a regular expression. The list is read from --words, or
  from .gate-words.txt in FOLDER when it exists. Put your own name variants, e-mail,
  phone, private project names and home folder path in it. Never commit that file
  (.gitignore keeps it out);
- (--pre-push) a commit's author or committer e-mail is not a GitHub noreply address, or
  is still the USERNAME placeholder.

Install as a git pre-push hook (inside the repo), file .git/hooks/pre-push:
    #!/bin/sh
    exec python tools/gate.py --pre-push

Exit code 0 when clean, 1 when anything is found (the push is then stopped).
"""

import hashlib
import os
import re
import subprocess
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
BLOCKED_SUFFIXES = {".jsonl", ".log", ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".png", ".jpg", ".jpeg",
                    ".gif", ".webp", ".bmp", ".mp4", ".mov", ".webm"}
DATA_ALLOWED = {"data/projects.example.yaml", "data/schedule.example.yaml"}
SKIP_DIRS = {".git", "__pycache__"}
# The one narrow way a picture ships (M7 Step 6): a .png whose relative path AND SHA-256 are on
# a list, and that holds only the chunks in PNG_ALLOWED_CHUNKS. publish/gate.py passes its
# private publish/allowed-icons.json (read fail closed, so a broken list passes {} and blocks
# every picture). Run alone (no list passed, for example the pre-push hook), this file uses
# BUILTIN_ICONS below: the same five icons, byte for byte. A changed icon needs its new hash in
# BOTH places; a test checks that the two lists are equal. Every other picture, and every
# other blocked suffix, stays blocked.
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_ALLOWED_CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS"}
PNG_TEXT_CHUNKS = {b"tEXt", b"zTXt", b"iTXt", b"eXIf"}
BUILTIN_ICONS = {
    "page/apple-touch-icon.png": "bed07596b7b7fb5f8e7dbcbcfe25f2f790563f9e65dd04d973124ff52b2a14a3",
    "page/favicon-48.png": "ef09d4aa4a6e43aa780e6d4e792ee18fe8b246438a30ddacd9737a43b6f5fd7b",
    "page/icon-192.png": "e5f3a3fb5bc93e0b74cbd7ecfc45ae36a660c7e4343a69421fa1e507a85e6059",
    "page/icon-512.png": "229fe16ef2e265c5391bbffcbf508356f7a7eaed45d861b5422ac5fdd22fa7ce",
    "page/icon-maskable-512.png": "4abdfc5a2f15c567d249ad3ec8d95a1a2644f38fdec7d3c7fc4f63b40a7c5a4b",
}
# Shapes of real secrets. The prefixes are split so this file does not trip itself.
SECRET_SHAPES = [
    ("Anthropic key", re.compile(r"\b" + "sk-" + r"ant-[A-Za-z0-9_\-]{20,}")),
    ("Google API key", re.compile(r"\b" + "AI" + r"za[0-9A-Za-z_\-]{35}")),
    ("GitHub token", re.compile(r"\b" + "gh" + r"[pousr]_[A-Za-z0-9]{36,}")),
    ("AWS access key", re.compile(r"\b" + "AK" + r"IA[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\b" + "xo" + r"x[baprs]-[0-9A-Za-z-]{10,}")),
    ("GitHub fine-grained token", re.compile(r"\b" + "github" + r"_pat_[A-Za-z0-9_]{20,}")),
    ("private key block", re.compile("-----" + r"BEGIN [A-Z0-9 ]*PRIVATE KEY-----\s*[A-Za-z0-9+/=\r\n]{40,}")),
    ("password value", re.compile(r"(?i)\b" + "pass" + r"word\s*=\s*[^\s\"'+*%{}()\[\],;]{4,}")),
]
NOREPLY = re.compile(r"^[^@\s]+@users\.noreply\.github\.com$", re.I)
PLACEHOLDER = "USERNAME@"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


SEPARATORS = " -_"


def _flexible(word):
    """Regex text for word where a space, hyphen or underscore matches any of them or none."""
    return "".join(r"[ _\-]?" if ch in SEPARATORS else re.escape(ch) for ch in word)


def _matcher(entry):
    """re: a regular expression; word: whole words only; else the flexible phrase."""
    if entry.startswith("re:"):
        return re.compile(entry[3:], re.I)
    if entry.startswith("word:"):
        return re.compile(r"(?<![A-Za-z0-9])" + _flexible(entry[5:]) + r"(?![A-Za-z0-9])", re.I)
    return re.compile(_flexible(entry), re.I)


def load_words(path):
    words = []
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError:
        return words
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            words.append(line)
    return words


def _git(root, *args, text=True):
    r = subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True, text=text,
                       timeout=60, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError("git %s: %s" % (" ".join(args), (r.stderr or b"").strip() if not text
                                           else r.stderr.strip()))
    return r.stdout


def is_repo(root):
    return (Path(root) / ".git").exists()


def entries(root, pre_push=False):
    """(relative posix path, function returning the bytes) for every file to check."""
    root = Path(root)
    if not is_repo(root):
        out = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                p = Path(dirpath) / name
                out.append((p.relative_to(root).as_posix(), p.read_bytes))
        return out
    if not pre_push:
        names = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")
        return [(n, (root / n).read_bytes) for n in sorted(set(names)) if n and (root / n).is_file()]
    # Every blob of every commit that is not on a remote yet.
    commits = _git(root, "rev-list", "--all", "--not", "--remotes").split()
    seen, out = set(), []
    for c in commits:
        for row in _git(root, "ls-tree", "-r", "-z", c).split("\0"):
            if not row:
                continue
            meta, _, name = row.partition("\t")
            parts = meta.split()
            if len(parts) != 3 or parts[1] != "blob" or (name, parts[2]) in seen:
                continue
            seen.add((name, parts[2]))
            out.append((name, (lambda sha=parts[2]: _git(root, "cat-file", "blob", sha, text=False))))
    return out


def png_problem(data):
    """None when data is a whole, well-formed PNG (signature, IHDR first, every chunk's CRC
    right, IEND last with nothing after it) that holds only IHDR, PLTE, IDAT, IEND and tRNS
    chunks; otherwise the reason in plain words. Any other chunk (text, metadata, colour
    profile, time, private) is refused. Anything that is not such a PNG has a reason."""
    if not isinstance(data, (bytes, bytearray)) or not data.startswith(PNG_SIGNATURE):
        return "it is not a PNG picture"
    pos, first = len(PNG_SIGNATURE), True
    while True:
        if pos + 8 > len(data):
            return "the picture ends before its last chunk"
        length = int.from_bytes(data[pos:pos + 4], "big")
        kind = bytes(data[pos + 4:pos + 8])
        if length > 0x7FFFFFFF or not all(65 <= b <= 90 or 97 <= b <= 122 for b in kind):
            return "the picture has a broken chunk"
        end = pos + 8 + length + 4
        if end > len(data):
            return "the picture ends inside a chunk"
        body = data[pos + 8:pos + 8 + length]
        if zlib.crc32(kind + body) & 0xFFFFFFFF != int.from_bytes(data[end - 4:end], "big"):
            return "the picture has a chunk with a wrong checksum"
        if first and kind != b"IHDR":
            return "the picture does not start with its header chunk"
        first = False
        if kind in PNG_TEXT_CHUNKS:
            return "the picture holds a %s text or metadata chunk" % kind.decode("ascii")
        if kind not in PNG_ALLOWED_CHUNKS:
            return "the picture holds a chunk of type %s, which is never published" % kind.decode("ascii")
        pos = end
        if kind == b"IEND":
            return None if pos == len(data) else "the picture has bytes after its end"


def picture_problem(rel, data, allowed_pictures):
    """None when the .png at rel may ship: rel is on allowed_pictures ({relative posix path:
    SHA-256 hex}), data has exactly that SHA-256, and png_problem(data) finds nothing.
    Otherwise the reason. Only .png can ever pass; a missing or empty list passes nothing."""
    if Path(rel).suffix.lower() != ".png" or not isinstance(allowed_pictures, dict):
        return "file type %s is never published" % Path(rel).suffix.lower()
    want = allowed_pictures.get(rel)
    if not isinstance(want, str) or not re.fullmatch(r"[0-9a-f]{64}", want.lower()):
        return "file type .png is never published (only the listed icons may ship)"
    if hashlib.sha256(bytes(data)).hexdigest() != want.lower():
        return "this .png is not the listed icon (its SHA-256 differs)"
    why = png_problem(data)
    return None if why is None else "this .png may not ship: %s" % why


def scan(root, words=(), pre_push=False, items=None, allowed_pictures=None):
    """A list of (relative path, problem) for every reason to refuse the folder.
    allowed_pictures: {relative posix path: SHA-256 hex} of the .png icons that may ship (see
    picture_problem). None (nothing passed, the public gate run alone) uses BUILTIN_ICONS; an
    explicitly passed empty list blocks every picture."""
    if allowed_pictures is None:
        allowed_pictures = BUILTIN_ICONS
    problems = []
    matchers = [(w, _matcher(w)) for w in words if w.strip()]
    try:
        items = entries(root, pre_push) if items is None else items
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return [("(files)", "could not list the files to check (%s)" % exc)]
    for rel, read in items:
        suffix = Path(rel).suffix.lower()
        if suffix in BLOCKED_SUFFIXES:
            why = "file type %s is never published" % suffix
            if suffix == ".png" and allowed_pictures and rel in allowed_pictures:
                try:
                    why = picture_problem(rel, read(), allowed_pictures)
                except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                    why = "could not be read (%s)" % type(exc).__name__
            if why is not None:
                problems.append((rel, why))
        if rel.lower().startswith("data/") and rel not in DATA_ALLOWED:
            problems.append((rel, "only the two example files may ship from data/"))
        for w, rx in matchers:
            if rx.search(rel):
                problems.append((rel, "file name contains a word from the private list: %s" % _hint(w)))
        try:
            text = read().decode("utf-8", errors="replace")
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            problems.append((rel, "could not be read (%s)" % type(exc).__name__))
            continue
        for w, rx in matchers:
            m = rx.search(text)
            if m:
                line = text[:m.start()].count("\n") + 1
                problems.append((rel, "line %d contains a word from the private list: %s" % (line, _hint(w))))
        for label, rx in SECRET_SHAPES:
            m = rx.search(text)
            if m:
                line = text[:m.start()].count("\n") + 1
                problems.append((rel, "line %d looks like a %s" % (line, label)))
    return problems


def _hint(word):
    """Name the word without printing all of it (the output may be shared)."""
    return word[:2] + "*" * max(1, len(word) - 2)


def commit_problems(root):
    """Author and committer e-mails of every commit that is not on a remote yet."""
    try:
        out = _git(root, "log", "--all", "--format=%H %ae %ce", "--not", "--remotes")
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return [("git", "could not read the commits (%s)" % exc)]
    problems = []
    for row in out.splitlines():
        parts = row.split()
        if len(parts) != 3:
            problems.append((row[:10] or "git", "a commit has an empty or odd e-mail"))
            continue
        sha, author, committer = parts
        for who, email in (("author", author), ("committer", committer)):
            if email.upper().startswith(PLACEHOLDER):
                problems.append((sha[:10], "%s e-mail is still the USERNAME placeholder; set your GitHub "
                                           "noreply address first" % who))
            elif not NOREPLY.match(email):
                problems.append((sha[:10], "%s e-mail is not a GitHub noreply address" % who))
    return problems


def main(argv):
    words_file = None
    rest = list(argv)
    if "--words" in rest:
        i = rest.index("--words")
        words_file = rest[i + 1] if i + 1 < len(rest) else None
        del rest[i:i + 2]
    pre_push = "--pre-push" in rest
    args = [a for a in rest if not a.startswith("--")]
    root = Path(args[0]).resolve() if args else HERE
    if words_file is None and (root / ".gate-words.txt").exists():
        words_file = root / ".gate-words.txt"
    words = load_words(words_file) if words_file else []
    try:
        items = entries(root, pre_push)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print("GATE: BLOCKED. Could not list the files to check (%s)." % exc)
        return 1
    problems = scan(root, words, pre_push, items)
    if pre_push:
        problems += commit_problems(root)
    if problems:
        print("GATE: BLOCKED. %d problem(s) in %s (%d files, %d private words checked):"
              % (len(problems), root, len(items), len(words)))
        for rel, why in problems:
            print("  %s: %s" % (rel, why))
        return 1
    print("GATE: PASSED. %d files in %s checked, %d private words, nothing found." % (len(items), root, len(words)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
