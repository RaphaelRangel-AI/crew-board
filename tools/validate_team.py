"""Checks team files (data/teams/<project-id>.json) against the rules in
docs/TEAM-MAP-SPEC.md. Read only: it never changes a file.

Usage:
    python tools/validate_team.py [FILE or FOLDER ...]

No argument: every .json file in data/teams (COS_DATA_DIR moves that folder). A folder:
every .json file in it. A file that does not end in .json is reported as an error. Errors
show the file name as it is on disk. Each error
prints the file, the line number, the text of that line, and the reason:

    data/teams/my-project.json:42:       "reports_to": "critc",
      reports_to names "critc", which is not an agent in this file.

Exit code 0 when every file is clean, 1 when anything is wrong.

The words are English, or Brazilian Portuguese when the board's saved language is pt
(data/ui-prefs.json "lang", read only; Step 13).
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import config, teams, words  # noqa: E402  (needs ROOT on sys.path first)


def board_lang(data=None):
    """The board's saved language ("pt" or "en"); English when none is saved or the file cannot be read.
    data: the board's data folder (tools/starter.py passes its own, Step 13 round 8c); else config.DATA_DIR."""
    try:
        saved = json.loads((Path(data or config.DATA_DIR) / "ui-prefs.json").read_text(encoding="utf-8")).get("lang")
    except (OSError, ValueError, AttributeError):
        saved = None
    return words.server_lang(saved)


def summary(path):
    """ "5 agents, 12 outputs checked" for a clean file."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        agents = doc.get("agents") or []
        outs = sum(len(a.get("output") or []) for a in agents)
    except (OSError, ValueError, AttributeError):
        return ""
    return words.say("vt.summary", agents=words.Kept("vt.agents", n=len(agents)), n=outs)


def main(argv):
    with words.speaking(board_lang()):
        return check(argv)


def check(argv):
    # UTF-8 whatever the console's code page (Step 13 round 6b): a chat reads the output as UTF-8, and the
    # Portuguese words carry accents. A character that cannot be written prints a ? instead of stopping.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if any(a in ("-h", "--help") for a in argv):
        print(__doc__.strip())
        return 0
    files, bad, total, not_json = [], 0, 0, 0
    if not argv:
        files = teams.team_files()
        if not files:
            print(words.say("vt.noFiles", path=teams.display_path(config.TEAMS_DIR)))
            return 0
    for arg in argv:
        p = Path(arg)
        if p.is_dir():
            found = teams.team_files(p)
            if not found:
                print(words.say("vt.noJsonIn", path=teams.display_path(p)))
            files += found
        elif p.suffix.lower() != ".json":
            bad += 1
            total += 1
            not_json += 1
            print(words.say("vt.notJson", path=teams.display_path(p)))
        else:
            files.append(p)
    for path in files:
        errors = teams.validate_file(path, need_lines=True)      # M7 Step 9c: a box with no line is refused
        if not errors:
            print(words.say("vt.clean", path=teams.display_path(path.resolve()), summary=summary(path)))
            continue
        bad += 1
        total += len(errors)
        for e in errors:
            print(teams.format_error(e))
    if bad:
        checked = len(files) + not_json
        print(words.say("vt.inFiles", errors=words.say("vt.errors", n=total), bad=bad, n=checked))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
