"""Phase marker (M7 Step 4b): an agent runs it after each phase of its brief, for example

    python tools/phase.py 3 7

meaning "phase 3 of 7 done". It writes nothing itself and needs nothing from this project: the
Crew Board hook sees this one command on the agent's Bash tool step and records only the two
numbers on the agent's run (never the command text or anything else); the board's bar then shows
3 of 7. It prints one plain line. Exit code 0, or 1 when the numbers are not two whole numbers
with 1 <= done <= total <= 99.
"""

import sys

MAX = 99


def parse(argv):
    """(done, total), or None when argv is not two whole numbers 1 <= done <= total <= 99."""
    if len(argv) != 2 or not all(a.isdigit() and len(a) <= 2 for a in argv):
        return None
    done, total = int(argv[0]), int(argv[1])
    if not 1 <= done <= total <= MAX:
        return None
    return done, total


def main(argv):
    got = parse(argv)
    if got is None:
        print("Give two whole numbers, the phase just done and the number of phases, like: python tools/phase.py 3 7")
        return 1
    print("Phase %d of %d done." % got)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
