"""The scribe: chart one finished job onto a Crew Board project's MAP.md.

Usage:
  python tools/scribe.py <project_folder> "<what was built, what it does, what must stay>"

MAP.md is the project's one page: where everything is (Areas), where it stands (NOW.md, which Crew
Board writes) and what is done (Done). Crew Board's go writes it once, only when the folder has none;
after that it is the person's own page. A help, never a rule.

Run the scribe when a job is finished. It reads nothing but MAP.md (and HISTORY.md when lines move).
It writes the note at the top of the Done section of MAP.md (newest first): the heading "## Done",
or one that starts with "## Done (". It keeps that section short: anything past the newest KEEP
entries moves to the end of HISTORY.md, with the indented notes under them, so the map stays one
page. HISTORY.md is only ever added to, and is written before MAP.md: when either file cannot be
read or written, the scribe says so in one line and changes nothing. MAP.md keeps its own line ends.
"""
import re
import sys
import time
from pathlib import Path

KEEP = 15
HEAD = "## Done"
HIST_TITLE = "# History (moved off MAP.md by the scribe)"
DATED = re.compile(r"^- \d{4}-\d{2}-\d{2}: ")


class Stop(Exception):
    """One plain line for the person; nothing was charted and nothing was changed."""


def say(text, err=False):
    """Print one line, even when the console cannot show a character of it (a folder name outside
    the PC's code page): the line is then printed with those characters replaced, never a crash."""
    stream = sys.stderr if err else sys.stdout
    try:
        print(text, file=stream)
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "ascii"
        print(text.encode(enc, "replace").decode(enc, "replace"), file=stream)


def read_utf8(path, what):
    """The file's text and its own line end ("\\r\\n" or "\\n"); Stop when it cannot be read or is not
    plain UTF-8 text."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise Stop("%s cannot be read (%s)." % (what, exc.strerror or type(exc).__name__))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Stop("%s is not plain UTF-8 text, so it was left as it is." % what)
    return text, ("\r\n" if "\r\n" in text else "\n")


def is_done_head(line):
    return line.rstrip() == HEAD or line.startswith(HEAD + " (")


def chart(root, note):
    """Chart NOTE on ROOT's MAP.md. Returns (map_file, moved line count); raises Stop with nothing changed."""
    map_file = root / "MAP.md"
    if not map_file.is_file():
        raise Stop("no MAP.md in %s." % root)
    text, nl = read_utf8(map_file, "MAP.md")
    entry = f"- {time.strftime('%Y-%m-%d')}: {note}"

    lines = text.splitlines()
    # the Done heading: exactly "## Done", or one that starts with "## Done (" like "## Done (newest first)"
    heads = [k for k, l in enumerate(lines) if is_done_head(l)]
    if not heads:
        lines += ["", HEAD, ""]
        heads = [len(lines) - 2]
    i = heads[0] + 1
    # the Done section runs until the next "## " heading or the end of the file
    j = i
    while j < len(lines) and not lines[j].startswith("## "):
        j += 1

    # Only the scribe's own dated entries are counted and moved; every other line
    # in the section (sub-bullets, notes, ### headings) stays exactly where it is.
    section = lines[i:j]
    while section and not section[0].strip():
        section.pop(0)
    section.insert(0, entry)
    while section and not section[-1].strip():
        section.pop()  # no blank lines pile up at the end of the section
    dated = [k for k, l in enumerate(section) if DATED.match(l)]
    move = set()
    for k in dated[KEEP:]:
        move.add(k)
        # indented lines right under a moved entry are its notes: they move with it
        n = k + 1
        while n < len(section) and section[n][:1] in (" ", "\t") and section[n].strip():
            move.add(n)
            n += 1
    old = [section[k] for k in sorted(move)]
    section = [l for k, l in enumerate(section) if k not in move]
    new_lines = lines[:i] + [""] + section + ([""] if j < len(lines) else []) + lines[j:]
    new_map = nl.join(new_lines).rstrip() + nl

    # Both texts are ready. MAP.md must be writable before anything is written.
    try:
        with open(map_file, "r+b"):
            pass
    except OSError as exc:
        raise Stop("MAP.md cannot be written (%s)." % (exc.strerror or type(exc).__name__))

    hist, hist_size = root / "HISTORY.md", None
    if old:
        add, hist_nl = "", "\n"
        if hist.exists():
            prev, hist_nl = read_utf8(hist, "HISTORY.md")
            hist_size = len(prev.encode("utf-8"))
            if not prev.strip():
                add = HIST_TITLE + hist_nl
            elif not prev.endswith(("\n", "\r")):
                add = hist_nl
        else:
            add = HIST_TITLE + hist_nl
        add += hist_nl.join(old) + hist_nl
        try:
            with open(hist, "a", encoding="utf-8", newline="") as f:      # only ever added to
                f.write(add)
        except OSError as exc:
            raise Stop("HISTORY.md cannot be written (%s)." % (exc.strerror or type(exc).__name__))

    try:
        with open(map_file, "w", encoding="utf-8", newline="") as f:      # its own line ends, as read
            f.write(new_map)
    except OSError as exc:
        if old:
            # MAP.md kept its lines, so HISTORY.md goes back to what it was (a new one is left empty)
            try:
                with open(hist, "r+b") as f:
                    f.truncate(hist_size or 0)
            except OSError:
                pass
        raise Stop("MAP.md cannot be written (%s)." % (exc.strerror or type(exc).__name__))
    return map_file, len(old)


def main() -> int:
    if len(sys.argv) < 3 or not sys.argv[2].strip():
        say(__doc__)
        return 2
    root = Path(sys.argv[1])
    note = " ".join(sys.argv[2].split())
    try:
        map_file, moved = chart(root, note)
    except Stop as exc:
        say("scribe: %s Nothing was charted." % exc, err=True)
        return 1
    say(f"scribe: charted on {map_file}" + (f", moved {moved} to HISTORY.md" if moved else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
