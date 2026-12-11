"""Roster: skills and agents read from their Markdown files on disk.

Facts only: from each file we keep the name and a short description, and both pass
through redact(). Only the YAML front matter at the top of a .md file is read (at most 40
lines). Nothing else is opened.
"""

import os
import re
from pathlib import Path

import yaml

from . import activity, config

hook = activity.hook
DESC_CAP = 160
# The whole description, for the agent box "What it is for" (M7 Step 3e); lists keep
# the short one.
FULL_DESC_CAP = 600
CRITIC_WORDS = re.compile(r"critic|skeptic|review|audit", re.I)
ROLE_WORDS = (("critic", re.compile(r"critic", re.I)), ("skeptic", re.compile(r"skeptic", re.I)),
              ("builder", re.compile(r"builder", re.I)), ("scout", re.compile(r"scout", re.I)),
              ("auditor", re.compile(r"audit", re.I)))


def front_matter(path, max_lines=40):
    """Name and description from the front matter of a .md file, or {}."""
    path = Path(path)
    if path.suffix.lower() != ".md":
        return {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            first = f.readline()
            if first.strip() != "---":
                return {}
            block = []
            for _ in range(max_lines):
                line = f.readline()
                if not line or line.strip() == "---":
                    break
                block.append(line)
        doc = yaml.safe_load("".join(block)) or {}
    except Exception:
        return {}
    if not isinstance(doc, dict):
        return {}
    return {"name": doc.get("name"), "description": doc.get("description")}


def _entry(path, fallback_name, source):
    fm = front_matter(path)
    name = str(fm.get("name") or fallback_name)[:60]
    raw = fm.get("description")
    desc = hook.cap(str(raw), DESC_CAP) if raw else ""
    full = hook.cap(str(raw), FULL_DESC_CAP) if raw else ""
    is_critic = bool(CRITIC_WORDS.search(name)) or bool(CRITIC_WORDS.search(desc[:60]))
    kind = next((k for k, pat in ROLE_WORDS if pat.search(name)), "agent")
    return {"name": hook.redact(name), "description": desc, "description_full": full,
            "source": source, "critic": is_critic, "kind": kind}


def global_skills(home=None):
    root = Path(home or config.HOME) / ".claude" / "skills"
    out = []
    try:
        dirs = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        return out
    for d in dirs:
        f = d / "SKILL.md"
        if f.exists():
            out.append(_entry(f, d.name, "user"))
    return out


def agents_in(folder, source):
    root = Path(folder) / ".claude" / "agents"
    try:
        files = sorted(root.glob("*.md"))
    except OSError:
        return []
    return [_entry(f, f.stem, source) for f in files]


def global_agents(home=None):
    return agents_in(Path(home or config.HOME), "user")


class Roster:
    """Built once per board rebuild; files are tiny, mtimes keep it cheap enough."""

    def __init__(self, home=None):
        self.home = home
        self.skills = global_skills(home)
        self.agents = global_agents(home)
        self._skill_by_name = {s["name"]: s for s in self.skills}

    def totals(self):
        return {"skills": len(self.skills), "agents": len(self.agents),
                "critics": sum(1 for a in self.agents if a["critic"])
                + sum(1 for s in self.skills if s["critic"])}

    def for_project(self, project, seen_skills=()):
        folders = [str(f) for f in project.get("folders") or []]
        uses = project.get("uses") or {}
        agents = []
        for f in folders:
            agents.extend(agents_in(f, "project"))
        names = {a["name"] for a in agents}
        for name in uses.get("agents") or []:
            if name not in names:
                hit = next((a for a in self.agents if a["name"] == name), None)
                agents.append(hit or {"name": hook.redact(str(name))[:60], "description": "",
                                      "description_full": "",
                                      "source": "projects.yaml",
                                      "critic": bool(CRITIC_WORDS.search(str(name))),
                                      "kind": next((k for k, p in ROLE_WORDS if p.search(str(name))), "agent")})
                names.add(name)
        skill_names = list(uses.get("skills") or [])
        for s in seen_skills:
            if s not in skill_names:
                skill_names.append(s)
        skills = []
        for name in skill_names:
            s = self._skill_by_name.get(name)
            skills.append(s or {"name": hook.redact(str(name))[:60], "description": "",
                                "source": "unknown", "critic": False, "kind": "skill"})
        repos = []
        for r in [project.get("repo")] + folders:
            if r and r not in repos and os.path.isdir(os.path.join(str(r), ".git")):
                repos.append(r)
        return {
            "agents": [a for a in agents if not a["critic"]],
            "critics": [a for a in agents if a["critic"]]
            + [s for s in skills if s["critic"]],
            "skills": [s for s in skills if not s["critic"]],
            "repos": [Path(r).name for r in repos],
            "schedule": hook.cap(project.get("schedule") or "", 200),
            "planned_agents": [p.get("name") for p in project.get("planned_agents") or []
                               if isinstance(p, dict)],
        }
