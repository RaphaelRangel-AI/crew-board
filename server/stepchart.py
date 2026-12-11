"""M7 Step 9b: the step chart as data for the drawer's Phases list.

The starter prints a chart per step in the chat (tools/starter.py chart_lines): round 1 the supervisor, the
makers and the reviewers in hand-off order; round 2 the makers a reviewer reviews (they fix) and the first
reviewer (checks the fixes); no reviewer, no round 2. The drawer shows the same rounds: both take them from
tools/starter.py chart_rounds, the one copy of the rule, so the chat and the board never tell two stories. A done
step's chart keeps only the roles that really ran in it; the page sorts that out from the run feed (page/app.js
ranChart), as only the feed knows who ran.

charts(view) takes a team file as teams.board_view gives it and returns
{phase title: chart or None}; a chart is {"id", "carried", "rounds": [{"n", "rows": [{"role", "what", "why",
"kind"}]}]}. None means no chart yet: a step that is done and never had roles of its own, or a team with no
role to chart. The result is kept per team view (the same view object, unchanged), so a live update never
works it out again. Anything that goes wrong gives no charts, never an error on the board.
"""

import threading

_CACHE = {}                     # project id -> (view object, charts)
_LOCK = threading.Lock()
_CACHE_MAX = 64


def _tool():
    from tools import starter as tool          # noqa: PLC0415 (the starter imports server modules itself)
    return tool


def _chart(tool, team, title, done):
    carried, rounds = tool.chart_rounds(team, title)
    if not any(r["kind"] != "supervisor" for rd in rounds for r in rd["rows"]):
        return None
    if carried and done:
        return None
    return {"id": tool.teamlive.step_id(title), "carried": bool(carried), "rounds": rounds}


def build(view):
    """{phase title: chart or None} for a sound team view; {} otherwise."""
    if not isinstance(view, dict) or not view.get("ok"):
        return {}
    try:
        tool = _tool()
        done = {m.get("title") for m in view.get("milestones") or [] if isinstance(m, dict) and m.get("done")}
        return {t: _chart(tool, view, t, t in done) for t in view.get("phases") or [] if isinstance(t, str)}
    except Exception:
        return {}


def charts(pid, view):
    """build(view), kept while the project's team view is the same object."""
    with _LOCK:
        hit = _CACHE.get(pid)
        if hit is not None and hit[0] is view:
            return hit[1]
    out = build(view)
    with _LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[pid] = (view, out)
    return out
