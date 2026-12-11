"""Logon backfill: read Claude Code session files on disk and add any reply, prompt and
sub-agent line the hook missed (crash, killed window, hook not installed yet).

Session files are opened read-only. Progress is kept as byte offsets in
data/backfill-state.json, so a large file is read once and then only its new tail.

Usage:  python -m server.backfill            (writes data/activity.jsonl)
        python -m server.backfill --dry-run  (reads, counts, writes nothing)
"""

import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

from . import activity, config

hook = activity.hook


def _line(kind, session, anchor, ts, cwd, project_map, launch=None, **fields):
    """Facts only, same shape as the hook writes: cwd is used for mapping, not stored."""
    out = {
        "id": hook.make_id(session, kind, anchor),
        "ts": ts,
        "source": "backfill",
        "kind": kind,
        "session": session,
        "project": hook.map_project(cwd, project_map, launch),
        "launch": hook.redact(launch),
    }
    out.update(fields)
    return out


def _folders(cwd, project_map, launch):
    return hook.project_folders(project_map, hook.map_project(cwd, project_map, launch))


def load_state(path=None):
    path = Path(path or config.BACKFILL_STATE_FILE)
    try:
        with open(path, "r", encoding="utf-8") as f:
            st = json.load(f)
            st.setdefault("files", {})
            return st
    except Exception:
        return {"files": {}}


def save_state(state, path=None):
    path = Path(path or config.BACKFILL_STATE_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, path)


def list_files(root):
    """Main session files and sub-agent files. The same session can sit in two launch
    folders (a session resumed from another folder). Files under the most specific
    (longest) launch folder come first, so their copy of a duplicate line wins the
    dedupe over the home-folder copy."""
    root = Path(root)

    def key(p, depth):
        launch = p.parents[depth].name
        return (-len(launch), launch.lower(), str(p))
    mains = sorted(root.glob("*/*.jsonl"), key=lambda p: key(p, 0))
    agents = sorted(root.glob("*/*/subagents/agent-*.jsonl"), key=lambda p: key(p, 2))
    return mains, agents


def read_complete_lines(path, offset, limit):
    """Return [(start_offset, obj_or_None)] for complete lines from offset, at most limit
    bytes, plus the offset just past the last complete line and whether EOF was reached."""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(offset)
        chunk = f.read(min(limit, max(0, size - offset)))
    end_cut = chunk.rfind(b"\n")
    if end_cut < 0:
        return [], offset, offset + len(chunk) >= size
    chunk = chunk[: end_cut + 1]
    out, pos = [], offset
    for raw in chunk.split(b"\n")[:-1]:
        start = pos
        pos += len(raw) + 1
        s = raw.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except Exception:
            obj = None
        out.append((start, obj if isinstance(obj, dict) else None))
    return out, pos, pos >= size


def _is_boundary(d):
    if not d or d.get("isSidechain"):
        return False
    return hook.is_prompt_line(d) or (d.get("type") == "system"
                                      and d.get("subtype") == "stop_hook_summary")


def _has_boundary(items, offset):
    return any(start > offset and _is_boundary(d) for start, d in items)


def _close_turn(turn, session, cwd, project_map, emit, launch):
    facts = hook.summarize_turn(turn)
    if not facts or not facts.get("anchor"):
        return
    emit(_line("reply", session, facts["anchor"], facts["ts"], cwd, project_map, launch,
               **hook.reply_facts(facts, _folders(cwd, project_map, launch))))


def process_main(path, fstate, project_map, budget, now, emit):
    offset = fstate.get("offset", 0)
    # Read at least up to the next turn boundary, so a turn bigger than the budget is
    # never cut in half (that would give it the wrong anchor). The budget is soft.
    limit = max(int(budget), 4096)
    while True:
        items, end, at_eof = read_complete_lines(path, offset, limit)
        if at_eof or _has_boundary(items, offset):
            break
        limit *= 2
    idle = (now - path.stat().st_mtime) > config.IDLE_CLOSE_S
    session = fstate.get("session") or path.stem
    cwd = fstate.get("cwd")
    launch = hook.launch_of(path)
    turn, turn_start = [], offset
    for start, d in items:
        if d is None:
            continue
        session = d.get("sessionId") or session
        if d.get("cwd"):
            cwd = d["cwd"]
        t = d.get("type")
        if d.get("isSidechain"):
            continue
        if t == "system" and d.get("subtype") == "stop_hook_summary":
            # Written right after Stop hooks ran: the turn is over even when no new
            # prompt follows (background task replies, stop hook continuations).
            _close_turn(turn, session, cwd, project_map, emit, launch)
            turn, turn_start = [], start   # re-reading this line later closes an empty turn
            continue
        if hook.is_prompt_line(d):
            _close_turn(turn, session, cwd, project_map, emit, launch)
            turn, turn_start = [], start
            if hook.is_human_prompt(d):
                raw_text = hook.prompt_text(d)   # measured and hashed, never stored
                anchor = d.get("promptId") or hook.prompt_hash(raw_text)
                emit(_line("prompt", session, anchor, hook.norm_ts(d.get("timestamp")),
                           d.get("cwd") or cwd, project_map, launch, chars=len(raw_text)))
            continue
        if t == "assistant":
            turn.append(d)
    # The last turn may still be streaming. Close it only when the file is idle.
    if at_eof and idle:
        _close_turn(turn, session, cwd, project_map, emit, launch)
        new_offset = end
    else:
        new_offset = turn_start
    fstate.update(offset=new_offset, session=session, cwd=cwd)
    fstate.pop("title", None)
    return end - offset


def process_agent(path, fstate, project_map, budget, now, emit):
    agent = path.stem[len("agent-"):]
    meta = {}
    try:
        with open(path.with_name(path.stem + ".meta.json"), "r", encoding="utf-8") as f:
            meta = hook.clean_meta(json.load(f))
    except Exception:
        pass
    launch = hook.launch_of(path)
    size = path.stat().st_size
    idle = (now - path.stat().st_mtime) > config.IDLE_CLOSE_S
    read = 0
    if not fstate.get("started"):
        items, _, _ = read_complete_lines(path, 0, 256 * 1024)
        first = next((d for _, d in items if d and d.get("timestamp")), None)
        if first:
            session = first.get("sessionId") or path.parent.parent.name
            # M7 Step 4b (4a open item 7): the run's full model id from its own transcript, the
            # first assistant line's ("claude-fable-5-1"); the meta file's alias ("fable") only
            # when the transcript names none yet.
            model = next((m for m in ((d.get("message") or {}).get("model") if isinstance(d.get("message"), dict)
                                      else None for _, d in items if d and d.get("type") == "assistant")
                          if isinstance(m, str) and hook._MODEL_ID.fullmatch(m)), None)
            emit(_line("agent_start", session, agent, hook.norm_ts(first.get("timestamp")),
                       first.get("cwd"), project_map, launch, agent=agent,
                       agent_type=meta.get("agentType"),
                       description=hook.short_description(meta.get("description")),
                       model=model or meta.get("model"), **hook.tree_facts(meta)))
            fstate.update(started=True, session=session, cwd=first.get("cwd"))
    offset = fstate.get("offset", 0)
    if idle and size > offset and budget > 0:
        items, end, at_eof = read_complete_lines(path, offset, size - offset)
        read = end - offset
        lines = [d for _, d in items if d]
        facts = hook.summarize_turn(lines)
        session = fstate.get("session") or path.parent.parent.name
        cwd = next((d.get("cwd") for d in reversed(lines) if d.get("cwd")), fstate.get("cwd"))
        if facts and facts.get("anchor"):
            rf = hook.reply_facts(facts, _folders(cwd, project_map, launch))
            rf["model"] = rf["model"] or meta.get("model")
            rf.update(hook.tree_facts(meta))
            # M7 Step 10c: why it stopped (a usage limit, a sign-out; the hook gets no stop line for those)
            # and its tokens up to here (unknown: no field), as the hook writes them. Round 3b: a pass from byte 0
            # counts the lines it already read (the record is read once); a later pass needs the lines before
            # its offset too (a reply's largest counts), so it reads the record from byte 0 up to here
            rf.update(hook.turn_halt(lines))
            if offset == 0:
                tokens = hook.lines_tokens(lines) if end <= hook.TOKEN_SCAN_MAX_BYTES else None
            else:
                tokens = hook.transcript_tokens(path, upto=end)
            if tokens is not None:
                rf["tokens"] = tokens
            emit(_line("agent_stop", session, "%s:%s" % (agent, facts["anchor"]), facts["ts"],
                       cwd, project_map, launch, agent=agent, agent_type=meta.get("agentType"),
                       description=hook.short_description(meta.get("description")), **rf))
        fstate["offset"] = end
    return read


def run(root=None, data_dir=None, project_map=None, dry_run=False, now=None):
    root = Path(root or config.CLAUDE_PROJECTS)
    data_dir = Path(data_dir or config.DATA_DIR)
    activity_path = data_dir / "activity.jsonl"
    state_path = data_dir / "backfill-state.json"
    if project_map is None:
        project_map = hook.load_project_map(data_dir)
    now = now or time.time()
    state = load_state(state_path)
    emitted = []
    stats = Counter()
    budget = config.BACKFILL_MAX_BYTES_PER_PASS
    mains, agents = list_files(root)

    for kind, files in (("main", mains), ("agent", agents)):
        for path in files:
            key = str(path)
            try:
                st = path.stat()
                fstate = state["files"].setdefault(key, {})
                unchanged = (fstate.get("size") == st.st_size and fstate.get("mtime") == st.st_mtime)
                done = fstate.get("offset", 0) >= st.st_size and (kind == "main" or fstate.get("started"))
                stats["files_seen"] += 1
                if unchanged and done:
                    continue
                if budget <= 0:
                    stats["files_deferred"] += 1
                    continue
                if kind == "main":
                    n = process_main(path, fstate, project_map, budget, now, emitted.append)
                else:
                    n = process_agent(path, fstate, project_map, budget, now, emitted.append)
                budget -= n
                stats["bytes_read"] += n
                stats["files_read"] += 1
                fstate.update(size=st.st_size, mtime=st.st_mtime)
            except Exception as exc:
                stats["errors"] += 1
                state["last_error"] = "%s: %s: %s" % (key, type(exc).__name__, exc)

    stats["emitted"] = len(emitted)
    if dry_run:
        stats["written"] = 0
    else:
        stats["written"] = activity.append_lines(emitted, activity_path)
        state["last_run"] = hook.now_iso()
        save_state(state, state_path)
    return dict(stats), emitted


def main(argv):
    """--dry-run: one pass, nothing written. --all: repeat passes until every file is
    caught up (the first ever run on a big history needs several 50 MB passes)."""
    dry = "--dry-run" in argv
    kinds, projects, passes = Counter(), Counter(), 0
    total = Counter()
    while True:
        stats, emitted = run(dry_run=dry)
        passes += 1
        total.update(stats)
        kinds.update(e["kind"] for e in emitted)
        projects.update(e["project"] for e in emitted)
        if dry or "--all" not in argv or not stats.get("files_deferred") or passes >= 100:
            break
    print(json.dumps({"passes": passes, "totals": total, "kinds_emitted": kinds,
                      "projects_emitted": projects}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
