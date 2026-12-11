# Running the board

First time on this PC? Double-click `setup.cmd` in this folder (see README.md).

## Start it (one double-click)

Double-click `start\start_board.cmd` in this folder.

It starts the board in the background (no window stays open) and opens it in Edge as its
own app window, at this address:

```
http://127.0.0.1:8765/
```

Running it again is safe: if the board is already running it only opens the window. If
Edge is not installed, your default browser opens instead. After an update, it notices
that the running board is an older version, stops it and starts the new one. If another
program uses port 8765, a small message box says so.

To stop the board: open Task Manager, find "pythonw.exe" running `server.main`, and end it.
(Or, in a terminal in this folder, type `python -B -m server.main` to run it in the open and
press Ctrl+C when you are done.)

## Open it by itself when you log on

`setup.cmd` offers to register a Windows logon task for your account. If you said no then,
or you moved this folder, run `setup.cmd` again: after a yes it adds what is missing and
replaces a hook entry or logon task that still points at the old folder. The planner
question (step 4) is asked again and shows your saved answer; pressing Enter keeps it. Before you delete or move this folder for good, run
`setup.cmd --uninstall` (add `--dry-run` to see it first): it removes the hook entries that
mention `cos_hook.py` from `~/.claude/settings.json` (a backup copy first), the logon task and
the running board, each asked first (see the README). Otherwise Claude Code will keep trying to
run a script that is gone.

To do it by hand instead: `python start\make_task_xml.py` writes
`data\Crew-Board-logon.xml` for your account. Then:

1. Press the Windows key, type **Task Scheduler**, and open it.
2. On the right, click **Import Task...**.
3. Pick `data\Crew-Board-logon.xml` in this folder.
4. A window shows the task. Check the **General** tab says it runs as you, then click
   **OK**.
5. Done. 30 seconds after you log on, the board opens by itself.

To remove it later: in Task Scheduler, click **Task Scheduler Library**, find
**Crew Board logon**, right-click it, and choose **Delete**. (That removes only the
scheduled task, not the board.)

## What you are looking at

- The board only reads facts from your work log (`data\activity.jsonl`) and your project
  list (`data\projects.yaml`): counts, file names, times and milestones. It never shows
  what you typed in Claude or what Claude answered, and it masks anything that looks like a
  password, key or e-mail address (a best-effort check, not a guarantee). The one thing
  the page can change is a project's next step, with the "Use as next step" button; the
  old `projects.yaml` is copied to `data\leftovers` first. It also remembers your theme
  and folded sections in `data\ui-prefs.json`.
- It updates by itself. When Claude finishes a reply, the board changes within a few
  seconds when the hook is installed (setup step 5).
- Right after a start it may say "Updating" for a few seconds: it shows the board saved
  last time while it builds the fresh one.
- The work log is moved to `data\archive` when it passes 20 MB (moved, never deleted);
  the board still reads the last two weeks across the move.
- The top of the page has four lanes: Do today, If you have more time, Can wait, Later.
  They come from deadlines, overdue milestones and time blocks; with none of those they
  sort by recent work and the line under them says so.
- Click a project card (or a lane chip) to open its drawer: More detail (Start, Finish,
  Add, Why and the facts), Roster, Agents and Milestones. Press Escape to close it. The
  More row at the bottom opens History, Milestones and Roster for all projects.
- "Show all" under Who is awake opens every session, sub-agent, model and tool.
- To change projects, phases, next steps or deadlines, edit `data\projects.yaml` (the
  example `data\projects.example.yaml` shows the main fields). The board picks the change up
  within about 15 seconds.
- To draft the project list again from your folders, run `python -B -m server.projects`. If
  `data\projects.yaml` exists it is never overwritten: the draft goes to
  `data\projects.draft.yaml`. It also writes `data\project-map.json`.
  Which folders it looks in is set by `scan_roots` in `data\local-settings.json` (see
  README.md).

## Time blocks (data\schedule.yaml)

Optional. Put a project on a day and the block shows under Today's blocks and moves the
project into Do today (today) or If you have more time (later this week). Run these in a
terminal in this folder, or ask Claude Code to run them for you:

```
python -B -m server.schedule_edit add --project stamp-app --day tuesday --when morning
python -B -m server.schedule_edit remove --project stamp-app --day tuesday
```

Days: monday to sunday, weekdays, daily, or a date like 2030-01-15. Times: when morning
(09:00 to 12:00), afternoon (13:00 to 17:00), evening (19:00 to 22:00), or --start 14:00
--end 17:00. An optional --note of at most 6 plain words. The old file is copied to the
leftovers folder before every change. You can also edit the file by hand (see
`data\schedule.example.yaml`); a line the board cannot use is skipped and listed under
"schedule.yaml: N lines skipped". The page never writes this file.
