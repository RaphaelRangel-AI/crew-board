<!-- crew-board: start {project}. Written by /crew-board; your own rules go outside this block. -->
## Crew Board: {name}

This project uses Crew Board. The plan is in {plan_file} and the team in Crew Board's team file.
{lang}
- Crew Board keeps this project's memory in NOW.md and the log (LOG.md, or the log the team file names): the planning chat goes on across every step and round from them, and any chat opened here picks up from them.
- Read MAP.md first, when this folder has one: one page that says where everything is and what is done. Open only the files a job needs. After a /clear or a shrink too, MAP.md comes first.
- After a /clear or a shrink: read NOW.md and the newest 3 entries of the log (from its end; each entry starts with "## ") after MAP.md; open other files only when a job needs them. Never read the whole log; search it for a word when an old entry is needed.
{scribe}
- When a piece of work is finished or a decision is made, save the memory first: Crew Board's tools/now.py verdict rewrites NOW.md and adds one dated entry to the log. Go and "next step" add their own entry.
- A chat opened here for the first time reads this file, {plan_file} and the team file first, says where the project stands, and goes on from there; it never starts the plan over. "/crew-board start" in this folder links the chat to the project on the board.
- Before agents run, the step is set in the plan (say "next step" in the chat).
- Every agent is launched under its plan name: "<role>: <step> round <n>", for example "builder: 1 round 1".
{roles}
<!-- crew-board: end {project} -->
