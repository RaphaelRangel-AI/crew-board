"""Review verdict (M7 Step 4b.1, the owner's yes, 2026-11-01; counts in Step 10): a reviewer (a critic, a
skeptic) runs it once at the end of its review, with its real counts, for example

    python tools/verdict.py pass
    python tools/verdict.py pass --notes 2
    python tools/verdict.py sent-back --must 1 --notes 3

A must-fix stops the work from working or breaks a rule; a note is polish for later. Counts are whole
numbers 0 to 99, in any order, each at most once. A pass has no must-fix items, so "pass --must N" with N
above 0 is refused; a sent back needs at least one, so "sent-back --must 0" is refused too. A plain
"sent-back" with no --must is allowed (the count is unknown).

It writes nothing itself and needs nothing from this project: the Crew Board hook sees this one
command on the reviewer's Bash tool step and records only the fixed word ("pass" or "sent_back") and
the two counts on the reviewer's run (never the command text or anything else). Until a verdict
arrives the board says only that the work was reviewed, at what time; it never guesses "passed". It
prints one plain line. Exit code 0, or 1 when the command is not one of the forms above.
"""

import sys

WORDS = {"pass": "pass", "sent-back": "sent_back", "sent_back": "sent_back"}
COUNTS = ("must", "notes")
PASS_MUST = "A pass has no must-fix items: use sent-back --must N"
SENT_BACK_NONE = "A sent back needs at least one must-fix: use pass --notes N"


def parse_full(argv):
    """(word, {"must": n, "notes": n} with only the counts given, error) for argv. word is "pass" or
    "sent_back", or None with error set: a plain usage error (None), the pass-with-must refusal or the
    sent-back-with-must-0 refusal."""
    if not argv:
        return None, {}, None
    word = WORDS.get(str(argv[0]).strip().lower())
    if word is None:
        return None, {}, None
    counts, rest = {}, list(argv[1:])
    while rest:
        if len(rest) < 2:
            return None, {}, None
        flag, val = str(rest[0]).strip().lower(), str(rest[1]).strip()
        rest = rest[2:]
        if not flag.startswith("--") or flag[2:] not in COUNTS or flag[2:] in counts:
            return None, {}, None
        if not (val.isdigit() and val.isascii() and len(val) <= 2):
            return None, {}, None
        counts[flag[2:]] = int(val)
    if word == "pass" and counts.get("must", 0) > 0:
        return None, {}, PASS_MUST
    if word == "sent_back" and counts.get("must") == 0:
        return None, {}, SENT_BACK_NONE
    return word, counts, None


def parse(argv):
    """ "pass" or "sent_back", or None when argv is not one of the verdict forms."""
    return parse_full(argv)[0]


def main(argv):
    word, counts, err = parse_full(argv)
    if word is None:
        print(err or ("Give the review's verdict: python tools/verdict.py pass, python tools/verdict.py pass --notes 2, "
                      "or python tools/verdict.py sent-back --must 1 --notes 3"))
        return 1
    said = "pass" if word == "pass" else "sent back"
    parts = []
    if "must" in counts:
        parts.append("%d must fix" % counts["must"])
    if "notes" in counts:
        parts.append("%d note%s" % (counts["notes"], "" if counts["notes"] == 1 else "s"))
    print("Verdict recorded: %s%s." % (said, (", " + ", ".join(parts)) if parts else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
