Leia em português: [README.pt-BR.md](README.pt-BR.md)

# Crew Board

A small board in your browser that shows your day as someone who works with Claude Code:
your projects with progress bars and milestones, what to do today and tomorrow, what moved
in the last two days and the last week, and which Claude sessions and sub-agents are
working right now. It reads facts about your work (counts, file names, times) and shows
them back. It never shows what you typed or what Claude answered.

It runs on your own PC, at `http://127.0.0.1:8765/`. It only listens on your own PC, so
other computers cannot reach it.

## What it does

- **A live map of your agents.** Every Claude Code chat and sub-agent you launch gets a box on its
  project's map. The box lights up while it works and shows its step and its own progress bar;
  lines show who launched whom.
- **Every project at a glance.** Each project's card has its steps, progress bar and milestones,
  what to do today and tomorrow, and what moved in the last two days and the last week.
- **A starter that plans with you.** `/crew-board start` plans a new project, or brings in one you
  already started, in a real conversation. It offers research, and works out with you which agents
  you want, of any kind; only the ones you say yes to reach the board.
- **MAP.md, so chats spend fewer tokens.** Every project gets a one-page map of its folder. Each
  chat reads that page first instead of searching the whole project, so it finds its way with far
  fewer tokens. The scribe keeps the page short.
- **Memory that survives /clear.** NOW.md and the log let a new chat pick up exactly where the last
  one stopped, from one short file instead of the whole history.
- **A step chart.** For each step, a small table of your agents: what each one does and why.
- **Warnings that matter.** The board tells you when an agent runs that is not on the map, when two
  runs edit the same file, and when something waits for you.
- **English and Brazilian Portuguese**, chosen at setup.
- **Private.** It reads facts about your work, never what you typed, and nothing leaves your PC.

## What you need

- Windows 10 or 11 (the board itself is plain Python and also runs elsewhere, but setup,
  the logon task and the no-window start are made for Windows)
- Python 3.12 or newer from https://www.python.org/downloads/ (no Python yet? `setup.cmd`
  offers to install it for you with winget, for your user only, and asks first)
- Claude Code, if you want the live view of your sessions and the planner suggestions
- Microsoft Edge or any modern browser (it works at phone width too)

## Install

1. Download or clone this folder anywhere you like, for example your Desktop.
2. Double-click `setup.cmd`.

Setup first asks your language (English or Portuguese); every question after that comes in
it. It explains each step and asks yes or no before it changes anything outside your own
`data\` folder:

1. Checks your Python. If none is found, it offers to install Python with winget for your
   user only, and installs nothing without your yes.
2. Installs the one package in `requirements.txt` (PyYAML) quietly with pip, which
   downloads it from pypi.org.
3. Asks where your projects are (Enter
   means your Desktop, also one kept in OneDrive, and your home folder). It shows how many
   project folders it found there (they hold a CLAUDE.md file, a .git folder, a
   package.json or similar), lists the folders without one so you can add those too, and
   writes your project list to your private `data\` folder. Edit `data\projects.yaml` any
   time afterwards.
4. Asks whether the planner may use your Claude plan (see below; pressing Enter means
   yes; if nobody answers, for example when the input is closed, the answer is no), and
   saves that answer and the Python to start the board with in `data\local-settings.json`.
5. Shows the Claude Code hook entries for this folder and this Python, and adds them to
   `~/.claude/settings.json` if you say yes. A backup copy of that file is made first.
   If an older entry for this app points at another folder (you moved it), it is replaced.
6. Writes a Windows logon task for your account and registers it if you say yes, so the
   board opens by itself 30 seconds after you log on.
7. Starts the board and opens it.

Setup also saves its answers, the hook entries (`data\hook-settings.snippet.json`) and the
logon task file inside `data\` without asking again; nothing outside `data\` changes
without your yes.

Want to see everything first? Run `setup.cmd --dry-run`: it shows every step and changes
nothing at all. (`setup.cmd --yes` answers yes to every question; it is for scripted
installs.)

**For AI helpers (Claude or any other) running setup for someone:** show the person every
question setup asks, word for word, and type only the answer they give. Never answer for
them, and never use `--yes` on their behalf.

After setup, double-click `start\start_board.cmd` whenever you want the board. See
[docs/RUN.md](docs/RUN.md) for daily use. Some tips on the page say "Tell Claude ...": that
means ask Claude Code in a chat opened in this folder (point it at docs/RUN.md), or edit the
file named in the tip by hand.

## Starting a project

At setup's step 5 you can also add the `/crew-board` command to Claude Code (asked first). It
copies one skill, `crew-board`, into your own `~/.claude/skills` folder; the other skills you have
are never touched. A skill you already have with the same name is kept, never overwritten. The one exception is Crew Board's own earlier copy of
`crew-board` (setup knows it by the `crew-board-home.json` file it wrote inside it): running setup
again refreshes it, so a moved or updated Crew Board is found again, and the old copy is moved to
the leftovers folder first, never deleted. Then type `/crew-board start` in any Claude chat.

- **Tutorial or skip.** It first asks whether you want the tutorial. The first time, the tutorial
  is recommended: Claude explains each thing while it happens, and why people work this way. Once
  you have planned a project with it, it offers to go straight to planning first. Type `skip` at
  any point to turn the explanations off.
- **New or existing.** Right after the welcome it asks: "Start a new project, or bring in one
  you've already started?" At that moment a new card appears on the board: "Planning, stage 1 of
  6".
- **A new project.** It asks the project's name and makes the project's folder itself, inside the
  folder the chat runs in, named after the project ("I've already created your project folder,
  <name>, so everything we talk about is stored there."). A name that is taken gets a number
  ("Sunday Suppers 2"); nothing already there is touched. When the chat runs inside another
  project's folder, the new folder goes on your Desktop instead, so the new project never reads
  the other one's `CLAUDE.md`; Claude tells you where it made it.
- **A project you already started.** It asks where its folder is (or offers the folder the chat
  is in). It never makes a folder for it and never overwrites a file: if a `PLAN.md` is already
  there, the new plan gets its own name, `PLAN-<project>.md`. Then it offers a reader: "Shall I
  send a reader through your project? Watch it light up on the board." On yes, exactly one reader
  appears on the map, reads the whole project to the end and hands back a short summary (and says
  what it could not read, if anything). Claude then tells you what is already done ("You already
  built X and Y. I count about 4 steps done. Did I get that right?"); on your yes those steps go
  into the plan marked done, the next steps you agree come after them, and go starts the first
  new step, never step 1. On no to the reader, nothing appears. A folder that sits inside another
  project is never refused: Claude warns you in one line and asks first.
- **A project already on the board.** Open a chat in its folder (or say its name: its exact name
  opens it; anything else, or a yes to "Would you like me to look at all the projects you have so
  far?", lists your projects and asks "Which one?"; it never guesses). It is
  never planned over again and never turned back into a planning card: its step, its card and its
  roles stay as they are. Claude links the chat to it, reads its `CLAUDE.md`, plan and team file
  first, tells you where it stands ("You're on Step 4, an agent is working", only from what the
  board shows), offers the reader and suggests next steps. Its team stays as it is; only roles you
  say yes to are added. A project on the board that has no team map yet gets a small one on your
  first yes: you, the chat and that one box (the reader, a researcher or a role), so you can watch
  it light up too; its card, its step and its bar stay exactly as they were. A second chat, or the
  same chat after `/clear`, picks up the same way.
- **One name, one card.** A new project with the name of a project already on the board stops and
  asks first ("Is this that project, or a new one?"); two cards never share one name.
- **The chat and the board.** Once the project has its name, the chat you are in is linked to it,
  so its agents light up on that project's map right away, even when you opened the chat on the
  Desktop. Claude tells you to open a chat in the project's folder next time. The map shows the
  chat's own engine only when the board receives it from the chat; otherwise it shows none.
- **Plan and research.** Claude asks one question at a time until it understands your idea, then
  offers to research a part of it (never forced). You choose how many researchers, and the engine
  and effort each one runs on: a better engine and a higher effort give better results, and use
  more of your Claude plan. Your researchers appear on the project's map and light up while they
  work.
- **The team.** You pick any agents you like, with any names: Claude asks "Which agents do you
  want on your board?" and, if you're not sure, works it out with you for your project. There is
  no fixed recipe. Nothing appears on the board until you say yes: you agree to one role, you get
  one box. The map starts with only you and the chat itself.
- **Your own rules.** Crew Board has no rules of its own. If you want rules for your agents, write
  them in your project's `CLAUDE.md`, outside the Crew Board block; every chat reads that file.
- **Go.** When you say go, Claude saves the plan (`PLAN.md`, or the other name it told you), the
  team for the board, and the project's own short Crew Board note in your project's `CLAUDE.md`,
  and launches the first step's agents.
- **Language.** Talk to it in your own language ("talk to me in Portuguese" works at any point);
  the plan is written in it too. The board itself speaks English and Portuguese:
  it follows your browser's language until you pick one with its Language switch.
- **Next step.** Say "next step" in the chat. Claude asks whether to change or add anything first,
  and whether to keep or archive the roles the last step did not use (archived roles leave the
  map but stay in the team file, dated).

| Command | What it does | Why it is there |
|---|---|---|
| `/crew-board start` | The guided start, tutorial or skip | For a first project: it explains each step while you do it |
| `/crew-board new` | Straight to "Tell us about your project." | For people who have done it before |
| `/crew-board help` | This list and why each one exists | So you never have to remember them |

Planning works well on Sonnet 5.5: type /model sonnet before /crew-board start. (The starter never
changes the engine itself; the chat runs on the one you chose.)

What the starter writes: in Crew Board's own `data\` folder, the planning record
(`data\starter.json`, which also links the chat to the project by the chat's session id), your
project's line in `data\projects.yaml`, the project map the hook reads (`data\project-map.json`) and
its team file in `data\teams\`. Outside it, only in your project's own folder: for a new project,
the folder itself (made as soon as you name the project, without a separate question, because a
new project always gets one); the researchers' findings in a `research` folder (when you say yes
to research); the plan (when you say go); the project's own Crew Board note in `CLAUDE.md` (at go,
and again when the team changes); `MAP.md` (at go, only when the folder has none; see "The map").
In your home folder or on the Desktop it only ever makes a new project's
own folder; it never writes a file there, and never replaces a file that is there. It finds the
Desktop Windows names for you, so a Desktop moved to OneDrive or with a name in your language
("Área de Trabalho") is found too. A file that cannot be written is never skipped silently: Claude
tells you which one and why. Without the board running, `/crew-board` still plans with you and
says once that the board is not there.

**Uninstall.** Run `setup.cmd --uninstall` (add `--dry-run` to see it first). It asks before each
part: it removes the board's entries from `~/.claude/settings.json` (a backup copy first), the
logon task, and stops the board. The skills, your projects and this folder stay where they are.

## The map

At go, Crew Board writes `MAP.md` into your project's folder (only when there is none; one that is
there is never touched). It is one page that says where everything is: a row per folder, what it
holds and what to read there, which Claude fills in with you. Every chat reads it first, also after
a /clear. When a job is finished, Claude charts one line under Done with the scribe
(`tools/scribe.py`); past 15 lines, the oldest move to `HISTORY.md`, so the map stays one page. Any
folder can get its own `CONTRACT.md` (what it holds, what must stay), if you like. It is a help,
not a rule: change it any time.

## What it reads, writes and sends

Its job is to read and show back. Nothing more.

**Reads (never changes):**
- Each project's git repository, through git: the branch name and the times of recent
  commits (never the commit messages). Apart from the agent description files below and,
  only when you switch the daily report on, each project's plan and log files (see "Daily
  report" below), the board never opens anything else in a project folder.
- When it drafts your project list (setup, and `python -B -m server.projects`): which folders
  exist under your scan roots and hold a marker (a CLAUDE.md file, a .git folder, a
  package.json and so on; it only checks that they exist). If you wrote
  `data\scanner-hints.yaml`, it also reads the first lines of the Markdown files that file
  names as phase files, and the whole file it names as deadline evidence. It never opens
  .txt, .env, .json or similar files there, and it never edits, moves or creates anything in
  a project folder. (The board itself never does. The one thing that ever writes in a project
  folder is the `/crew-board` command, in your chat: see "Writes outside `data\`, only in a
  /crew-board chat" below.)
- Claude Code's own session files in `~/.claude/projects`. From them it keeps counts,
  times, file names, model names, tool names, skill names, sub-agent types and short
  descriptions, session ids, the length of each prompt and the encoded path of the folder
  each session was started in (it contains your Windows user name). It does not keep what
  you typed or what Claude answered. (`data\backfill-state.json` remembers the full path of
  each session file it has read and the working folder of each session; it stays in `data\`.)
- The first lines of your skill and agent description files (`~/.claude/skills`,
  `~/.claude/agents` and each project's `.claude\agents`), to list them on each project's
  roster.
- `~/.claude/settings.json`, only to tell you whether the hook is installed.
- Only when the daily report is on: in each project folder (and its `docs` folder) the
  newest plan file (`PLAN.md`, or a .md file with PLAN in its name, such as `M7-PLAN.md`)
  and the newest log file (a .md file with LOG in its name, such as `M7-LOG.md`), or the two
  files the project's team file names. Nothing else in the folder, and never changed.

**Writes inside its own `data\` folder:** the activity log and its archive, caches and
logs (the board cache, `server.log`, `hook-errors.log`, `summarizer.log`), the plan and the
planner's state, the daily report and its state (`report.json`, `report-state.json`: the
cleaned report lines, times, counts and short fingerprints of the lines already read, never
the text that was read), progress history, the project map, your page
preferences and settings, lock files and the server's port, pid and
access token (`cos-board.json`). When you press "Use as next step" on a card, it also
changes that project in `data\projects.yaml`, after copying the old file to
`data\leftovers\`. Before it edits `schedule.yaml` it copies that file there too (nothing
is deleted). The start scripts, setup and the hook
do not leave `__pycache__` folders behind (if you start the server yourself, use
`python -B -m server.main`). In your browser, the page remembers one display choice
(whether to show every agent) in local storage. The `/crew-board` command's tool writes its
planning record (`data\starter.json`: the plan's stage, the project's name and folder, and the
session id of the chat that started it, which links that chat to the project), the new project's
line in `data\projects.yaml` (its name and folder, until you say go), the project map the hook
reads (`data\project-map.json`) and its team file in `data\teams\`, each old version copied to the
leftovers folder first. To show the planning chat's engine it reads only that chat's own lines in
the activity log above. A project brought in that is already on the board keeps its line, its
step and its card as they are. Its team stays as it is; only roles you say yes to are added (the
old team file copied to the leftovers folder first); one with no team file gets a small new one on
your first yes, and its card stays as it was. To say who is working on such a project, the tool
asks only the board named in `data\cos-board.json` (the running board's own info file), read only.

**Writes outside `data\`, only in a /crew-board chat:**
- A new project's own folder: the starter makes it when you name the project, inside the folder
  the chat runs in, without a separate question (a new project always gets a folder of its own; a
  taken name gets a number, nothing already there is touched). It is never made inside another
  project's folder (one on the board, or one with a `CLAUDE.md`, there or above it), because that
  project's rules would be read by the new project's chats: then it goes on your Desktop, and
  Claude tells you where. A project you bring in gets no new
  folder: its own folder is used, and nothing in it is overwritten.
- At go, after your yes: the plan (`PLAN.md`, or `PLAN-<project>.md` when a `PLAN.md` is already
  there) and the project's own Crew Board note block in that folder's `CLAUDE.md` (everything else
  in that file, another project's block included, stays as it is; the old version is copied to the
  leftovers folder first). The block is rewritten when that project's team changes. The
  researchers you agree to write their findings into a `research` folder there.
- At go, also `MAP.md`, the project's one page, only when that folder has none (one that is there
  is never touched). When a job is finished, the scribe adds one line to its Done list; past 15
  lines, the oldest are added to the end of `HISTORY.md` there (started when there is none; one
  that is there is only added to, never rewritten).
- Never a file in your home folder or the Desktop itself (only a new project's own folder is
  made there). A file that cannot be written is never skipped silently: Claude tells you which one
  and why.

**Writes outside `data\`, only when the planner is on:**
- `cos-planner-run` in the Windows temp folder: an empty starting folder, outside this
  folder, that holds none of your data. Only the `claude` command starts there (so it
  finds no project instructions above it). Your project facts go in as the prompt, the
  answer comes back directly, and the plan is saved to `data\planner.json`. Claude Code
  may put its own small files in that starting folder.
- The Claude Code command line it runs may also create a small folder of its own under
  `~/.claude/projects` for those runs (Claude Code does that, not this app).

**Sends over the internet:**
1. **Planner:** plain facts go to Claude (the Haiku model, `claude-haiku-5-5`) through your
   own Claude Code command line (`claude`), which you are already signed in to. Only the
   active projects are sent (not done, and worked on within the resting limit, 14 days by
   default); resting and done projects are left out, and any planner sentence that names
   one is dropped. For each active project: its id, name,
   tag, phase, next step, deadline and days left, progress and how it was measured, whether
   it is done or resting, milestone titles and dates, the time of its last activity, counts
   of this week's work, the first 5 file paths (relative to the project folder) edited this
   week, today's date, and short activity labels such as "2 files edited, 1 commit". Never what you typed or what Claude answered. The phase, next step
   and milestone titles are words you wrote in `data\projects.yaml`. It uses your Claude
   plan about once every 10 quiet minutes, at most 24 times a day. Setup asks whether to
   turn it on. It is off until you say yes (or write `"planner": true` in
   `data\local-settings.json`); set `"planner": false` to stop it. Either change needs a
   restart of the board.
2. **Daily report:** off until you write `"report": true` in `data\local-settings.json` (the
   planner must be on too; setup does not turn it on). When it is on, it reads only each
   project's plan and log Markdown files, and sends to Claude, through your own Claude Code
   command line: the project's name, the lines of its log that are new since the last
   report, its plan's list of what comes next (at most 6000 characters per project), activity
   facts (how many sessions and agent runs since the last report, and when the last one
   was), the rows of the last report, and, for the short lines, the other projects' current
   lines. Before anything is sent, file paths are cut to their file name, host names become
   "a host", keys and other secrets are masked, your Windows user name becomes "the owner",
   and a line that still holds an e-mail address, a link, a phone number or a credential is
   left out. Never what you typed or what Claude answered. Claude writes a short line per
   project (Haiku, `claude-haiku-5-5`, at most 24 runs a day) and the full report (Sonnet,
   `claude-sonnet-5-5`, at most 6 runs a day); set `"report_haiku_cap"` or
   `"report_sonnet_cap"` to any whole number from 0 to 100 to change a limit.
   Only the cleaned result is saved, in `data\report.json`; the text that was sent is not
   kept. Set `"report": false` (or leave it out) to stop it.
3. **Setup only, if you say yes:** pip downloads PyYAML from pypi.org.

Date and time come from your PC's clock, not from the internet.

**One-time changes, only when you say yes in setup:** the hook entries in
`~/.claude/settings.json` (backup first), the Windows logon task, and the `crew-board` skill of
the `/crew-board` command copied into `~/.claude/skills` (a skill of yours with the same name is
kept, and your other skills are never touched; the
`crew-board` copy gets a `crew-board-home.json` file saying where Crew Board lives on your PC).
To undo the board's part, run `setup.cmd --uninstall` (add `--dry-run` to see it first): it
asks before each part, removes the entries that mention `cos_hook.py` (a backup copy of
`settings.json` first), removes the task "Crew Board logon" and stops the board. The skills stay where they are; they are yours to
keep or move. Do this before you delete or move this folder: Claude Code would keep trying to
run a hook script that is gone. (If you only moved the folder, run `setup.cmd` again: it
replaces the old entries and refreshes Crew Board's own `crew-board` copy.)

## Settings for your PC

Optional, in `data\local-settings.json` (this file stays on your PC):

```json
{
  "leftovers": "D:\\Old files\\Crew Board",
  "scan_roots": ["~/Desktop", "~", "~/Work/Clients/*"]
}
```

- `leftovers`: where replaced files are moved or copied. Default
  `data\leftovers`.
- `scan_roots`: where setup and `python -B -m server.projects` look for project folders.
  Default your Desktop (and the one in OneDrive, if you have it) and your home folder. A
  path ending in `/*` also searches each of its subfolders. `~` means your home folder.
- `skip_dirs`: extra folder names the project scan never enters, for example
  `["old backups"]`.
- `planner`: `true` or `false` (setup asks; without an answer it is off).
- `python`: the `pythonw.exe` that starts the board (setup saves it).

`data\scanner-hints.yaml` is an optional file you can write for `python -B -m server.projects`:
per project an `id`, `name`, `tag`, `folders`, `phase_files`, and a `deadline` that is only
used when a `deadline_evidence` names a file and a phrase that really is in it.

## License

PolyForm Strict License 1.0.0, see [LICENSE](LICENSE). Free to use; no changes and no
selling. See [NOTICE](NOTICE).

Made by Raphael Rangel.
