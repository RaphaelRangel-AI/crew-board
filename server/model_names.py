"""Model names, in one place: a Claude model id and the name people read.

On screen (M7 Step 3c, 2026-10-28) a model is named once, one form, everywhere:
screen_name("claude-opus-5-5") gives "Opus 5.5". Only the engines in ENGINES get a name; a
new engine gets one only by adding a row there. Any other id is shown exactly as recorded
("claude-opus-5", "opus", "claude-haiku-4-5-20251001"), nothing added and nothing guessed, and
no id at all reads "model not recorded". The id itself stays in the data (team files, the log).

The team file keeps its 3d form, "claude-opus-5-5 (Opus 5.5)": full_name() writes it and the
validator (server/teams.py) checks a team file's model against it; plan_id() takes the id part
back out of it, for the planned model the board shows.
"""

import re

from . import words

# The named engines. Nothing else gets a name on screen.
ENGINES = {
    "claude-opus-5-5": "Opus 5.5",
    "claude-sonnet-5-5": "Sonnet 5.5",
    "claude-haiku-5-5": "Haiku 5.5",
    "claude-fable-5-1": "Fable 5.1",
    "claude-fable-5-2": "Fable 5.2",      # 9c round 8 (2026-11-24)
}
NOT_RECORDED = "model not recorded"

ALIASES = ("opus", "sonnet", "haiku", "fable")

# claude-<family>-<major>-<minor>, and in the hook log sometimes a release date after it
# (claude-haiku-4-5-20251001). Always used with fullmatch. [0-9], since \d takes other digits.
_ID = re.compile(r"claude-([a-z]+)-([0-9]+)-([0-9]{1,2})(-[0-9]{8})?")

# The form a team file must use: the id (no date), a space, the name in brackets.
FULL_RULE = "claude-<family>-<major>-<minor> (<Family> <major>.<minor>)"
FULL_EXAMPLE = "claude-opus-5-5 (Opus 5.5)"
_FULL = re.compile(r"(claude-[a-z]+-[0-9]+-[0-9]{1,2}) \(([^()]*)\)")


def _missing(model_id):
    return model_id is None or (isinstance(model_id, str) and not model_id.strip())


def screen_name(model_id):
    """The one form the screen shows: "Opus 5.5" for a named engine, any other id exactly as
    recorded, "model not recorded" for None or empty text."""
    if _missing(model_id):
        return NOT_RECORDED
    return ENGINES.get(model_id, str(model_id))


def screen_kind(model_id):
    """ "named" (an engine in ENGINES: text weight 600), "raw" (an id shown as recorded: mono
    400, so it reads as an id) or "none" (no id)."""
    if _missing(model_id):
        return "none"
    return "named" if model_id in ENGINES else "raw"


def plan_id(team_model):
    """The id part of a team file's model, "claude-opus-5-5" from "claude-opus-5-5 (Opus
    5.5)"; the text as it is when it has no name in brackets; None when there is no text."""
    if not isinstance(team_model, str) or not team_model.strip():
        return None
    full = _FULL.fullmatch(team_model)
    return full.group(1) if full else team_model


def display_name(model_id):
    """ "Opus 5.5" for "claude-opus-5-5", or None when the id has another shape."""
    m = _ID.fullmatch(model_id) if isinstance(model_id, str) else None
    if not m:
        return None
    return "%s %s.%s" % (m.group(1).capitalize(), m.group(2), m.group(3))


NO_VERSION = "version not recorded"


def full_name(model_id):
    """ "claude-opus-5-5 (Opus 5.5)" for a readable id, "opus (version not recorded)" for a
    bare alias, anything else as it is. For the team file and the validator's messages only;
    the screen uses screen_name."""
    if isinstance(model_id, str) and model_id.strip().lower() in ALIASES:
        return "%s (%s)" % (model_id.strip().lower(), NO_VERSION)
    name = display_name(model_id)
    return "%s (%s)" % (model_id, name) if name else model_id


def team_file_problem(value):
    """What is wrong with a team file's model, as the end of a sentence that starts with
    'model "<value>" ', or None when it is the full form with the id and the name agreeing.
    value is non-empty text. The words are the word list's (Step 13 round 6b), kept with their
    key (words.Kept), so the team check holding them says them in its own language."""
    full = _FULL.fullmatch(value)
    if full:
        model_id, name = full.groups()
        want = display_name(model_id)
        if name == want:
            return None
        return words.Kept("tck.model.wrongName", id=model_id, want=want, full=full_name(model_id))
    if value.strip().lower() in ALIASES:
        return words.Kept("tck.model.alias", rule=FULL_RULE, example=FULL_EXAMPLE)
    bare = _ID.fullmatch(value.strip())
    if bare and not bare.group(4):
        return words.Kept("tck.model.idAlone", full=full_name(value.strip()))
    return words.Kept("tck.model.notFull", rule=FULL_RULE, example=FULL_EXAMPLE)
