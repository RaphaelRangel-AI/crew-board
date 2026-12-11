"""What every writer of a team file does, in one place (M7 Step 8.3 round 2): tools/plan_step.py,
tools/pause.py, the starter (tools/starter.py) and the design view's Save (server/design.py) all keep
the old file, replace it and archive a role with these functions, so the four cannot drift apart.

- keep_old_copy: the file as it is, copied into the leftovers folder (team-file-versions), never deleted.
- replace_file: os.replace, tried again for about a second when Windows still holds the file.
- still_as_read: is the file still the one the writer read? A writer asks this right before it writes,
  so a file somebody else saved in between is not overwritten.
- archive_item, from_archive: the file's own shape for a role taken off the map and brought back
  (M7 Step 5b).
"""

import datetime as dt
import os
import shutil
import time
from pathlib import Path

from . import config, teams

REPLACE_TRIES = 10
REPLACE_WAIT_S = 0.1
COPIES = "team-file-versions"       # in the leftovers folder: each team file as it was before a write
NOT_SAVED = "team-file-not-saved"   # in the leftovers folder: a new team file that could not take its place


def stamp(now=None):
    """The moment as a file name part: 20261121-081502-123456."""
    n = now or dt.datetime.now()
    return "{:04d}{:02d}{:02d}-{:02d}{:02d}{:02d}-{:06d}".format(n.year, n.month, n.day, n.hour, n.minute, n.second,
                                                                 n.microsecond)


def copies_dir(leftovers=None):
    """Where the old versions of team files are kept."""
    return Path(leftovers or config.leftovers_dir()) / COPIES


def keep_old_copy(path, leftovers=None):
    """Copy the team file at path, as it is, into the leftovers folder; the copy's path. Raises OSError
    when the copy cannot be made: the writer then writes nothing."""
    path = Path(path)
    dest_dir = copies_dir(leftovers)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / ("%s-%s.json" % (path.stem, stamp()))
    shutil.copy2(str(path), str(dest))
    return dest


def replace_file(tmp, path, tries=REPLACE_TRIES, wait_s=REPLACE_WAIT_S, replace=os.replace):
    """os.replace, tried again for about a second when Windows refuses it because another program
    (a virus scanner, a search indexer) still has the file just written open (M7 Step 4b.1, item
    A10: the Likely cause of the one-time failure of a test that runs this tool twice). Any other
    error, or the last refusal, is raised as before."""
    for i in range(tries):
        try:
            replace(tmp, path)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(wait_s)


def set_aside(tmp, leftovers=None):
    """A new team file that could not take its place is moved into the leftovers folder (never deleted,
    never left beside the team files); its new path, or None when there was none or it would not move."""
    tmp = Path(tmp)
    try:
        if not tmp.exists():
            return None
        dest_dir = Path(leftovers or config.leftovers_dir()) / NOT_SAVED
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / ("%s-%s.json" % (tmp.name.split(".")[0], stamp()))
        shutil.move(str(tmp), str(dest))
        return dest
    except OSError:
        return None


def still_as_read(path, raw):
    """True when the file at path still holds raw, the text its writer read (decoded as utf-8-sig).
    False when somebody else saved it in between, or it cannot be read any more."""
    try:
        return Path(path).read_bytes().decode("utf-8-sig") == raw
    except (OSError, UnicodeDecodeError):
        return False


def archive_item(agent, today, after):
    """A role taken off the map, as the file keeps it: every field it had, the date, and the step it
    was last on."""
    return dict(agent, archived_on=today, archived_after=after)


def from_archive(item):
    """An archived role back on the map: the agent fields it had, without the archive's own two."""
    return {k: item[k] for k in teams.AGENT_FIELDS if k in item}
