#!/usr/bin/env python3
"""Which agent fills each role ktkit dispatches -- the project's, the user's, or ours.

A repository can define its own agents under `.claude/agents/*.md`: roles that
preload the project's skills, know which paths are whose, and have their output
checked by the project's hooks. A user can keep roles for every repository under
`~/.claude/agents/`. Left alone, ktkit dispatches the same generic agents in
every repository and none of that is used. This script reads both rosters and
answers one question per dispatch: for this slot, which agent?

ktkit names **slots**, never agents, because the same role is called
`backend-implementer` in one repository and `be-implementer` in the next:

  resolver-business  a question about what the system SHOULD do      read-only
  resolver-code      a question about what the code DOES             read-only
  explorer           a wide scan of one subsystem                    read-only
  worker             builds one task, chosen per task by its paths   Edit+Write+Bash
  reviewer           reviews a finished task (tier R2)               read-only
  spec-gate          signs a spec off before planning, if the project has one
  critic             challenges a ruling or an artifact, independently   read-only
  bulk-editor        a mechanical edit across many files             Edit+Write+Bash
  translator         translates a document into a file               Write
  conflict-resolver  resolves the hunks of a merge conflict          Edit+Write
  pr-writer          drafts a pull request title and body            read-only
  phase              runs a chain phase skill (01, 03, 04, 07)       Edit+Write+Bash+Skill+Agent
                     -- a map file only, never matched automatically; `phase-01`,
                     `phase-03`, `phase-04`, `phase-07` override it for one phase

The ladder, first match wins: `--off`, then a hand-written map file, then the
automatic match, then the slot's default -- which is exactly what ran before
this script existed. The automatic match ranks every usable agent:

  strong project > strong user > weak project > weak user > slot default

*Strong* means the description states the slot's role in its own words, or --
for a task with paths -- names a path or a layer that covers every file of it.
*Weak* means the role came from the agent's name only, or the agent covers any
path because it names none. A nearer scope wins only between equals; a strong
match one scope further out beats a weak one close by. Equal candidates at the
top rank are the lead's to pick, from frontmatter only.

Project agents are read from every `.claude/agents/` between the working
directory and the repository root; the nearest file wins a duplicate name.
User agents are read from `~/.claude/agents/`, unless CLAUDE_CONFIG_DIR points
elsewhere -- where Claude Code keeps user agents then is not documented, so that
scope is skipped and said so. A project agent shadows a user agent of the same
name, as it does in Claude Code itself. An agent of another plugin is used only
when a map file names it as `<plugin>:<agent>`, and only if that file exists.

The automatic match reads frontmatter only -- `name`, `description`, `tools`,
`model`, `effort` -- and treats `tools` as a hard filter: an agent that cannot
write is never given a writing slot, and an agent that can write is never handed
a read-only slot. Three cases are never mapped automatically, and every one is
reported, because an agent ignored in silence reads to the user as an agent in
use:

  S1  frontmatter declares no `tools` -- the harness then grants every tool, so
      nothing says whether the agent writes code or only reads
  S2  the description matches no slot ktkit uses, or the role it matches
      conflicts with the tools it declares
  S3  the body runs `git commit`, `git push`, `gh pr ...` or creates a branch --
      the chain commits each task itself and never creates a branch

A map file names an agent for a slot outright and is the way to use an agent the
automatic match skipped. It is still refused when declared tools contradict the
slot: a read-only agent given the worker slot would fail on its first edit. Its
key `scopes: project` (or `project, user`) limits which rosters take part.

Usage
    agents.py scan        --repo <dir> [--base <chain-dir>] [--map <file>] [--off] [--cwd <dir>]
    agents.py report      --base <chain-dir>
    agents.py resolve     --slot <slot> [--base <chain-dir> | --repo <dir>]
                          [--paths <a,b>] [--map <file>] [--json] [--record --key <id>] [--choose <agent>]
    agents.py match       --task "<one line>" [--paths <a,b>] --needs read|write
                          [--base <chain-dir> | --repo <dir>]
    agents.py pick        --base <chain-dir> --slot <slot> --agent <name> --reason <text> [--key <id>]
    agents.py check-reply --slot <slot>  < reply

Exit status
    0  ok -- resolve printed `<agent>\\t<source>`; check-reply found the format
    1  resolve: the slot has no agent and no default (spec-gate: skip it);
       check-reply: the reply is not in the slot's format
    2  unusable arguments, or no chain directory where one is required
    3  resolve: several agents fit equally -- the lead picks from agents.md

Without --base or --repo, resolve and match scan the git root of the working
directory. `--record --key` appends the decision to the run's
`agents-resolved.jsonl`, or to `<repo>/.claude/claude/agents-resolved.jsonl`
when there is no run; an AMBIGUOUS answer prints each candidate's description,
and `--choose <agent>` (or `pick --key` in a chain) records the lead's choice.

Stdlib only, Python 3.9. Writes only `<chain-dir>/agents.json`, `agents.md`,
`agents-resolved.jsonl`, and `<repo>/.claude/claude/agents-resolved.jsonl`.
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import time

SLOTS = ("resolver-business", "resolver-code", "explorer", "worker", "reviewer", "spec-gate",
         "critic", "bulk-editor", "translator", "conflict-resolver", "pr-writer", "phase")
READ_ONLY_SLOTS = ("resolver-business", "resolver-code", "explorer", "reviewer", "spec-gate",
                   "critic", "pr-writer")
WRITE_SLOTS = ("worker", "bulk-editor", "translator", "conflict-resolver", "phase")
# A map file may give one chain phase its own agent; without the key the phase uses `phase`.
PHASE_KEYS = ("phase-01", "phase-03", "phase-04", "phase-07")

# What each slot dispatched before this script existed. `reviewer` names a skill,
# not an agent: superpowers:requesting-code-review dispatches its own reviewer.
DEFAULTS = {
    "resolver-business": "ktkit:escalation-resolver",
    "resolver-code": "ktkit:escalation-resolver",
    "explorer": "Explore",
    "worker": "general-purpose",
    "reviewer": "superpowers:requesting-code-review",
    "spec-gate": None,
    "critic": "general-purpose",
    "bulk-editor": "general-purpose",
    "translator": "general-purpose",
    "conflict-resolver": "general-purpose",
    "pr-writer": "general-purpose",
    "phase": "general-purpose",
}

# The tools a writing slot needs; a read-only slot needs no Edit/Write.
SLOT_TOOLS = {
    "worker": ("Edit", "Write", "Bash"),
    "bulk-editor": ("Edit", "Write", "Bash"),
    "translator": ("Write",),
    "conflict-resolver": ("Edit", "Write"),
    # A phase skill writes its artifact, runs scripts, is invoked with the Skill tool and
    # dispatches its own resolvers and explorers.
    "phase": ("Edit", "Write", "Bash", "Skill", "Agent"),
}
# Claude Code's subagent tool was called `Task` before `Agent`; an agent file may still say so.
TOOL_ALIASES = {"Agent": ("Agent", "Task")}

# Agents a map file may name although no file under .claude/agents/ defines them.
BUILTIN = {
    "general-purpose": "write", "Explore": "read", "Plan": "read",
    "ktkit:escalation-resolver": "read", "superpowers:requesting-code-review": "read",
}

WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
WORKER_TOOLS = SLOT_TOOLS["worker"]

ROLE_TERMS = {
    "review": r"\breview(?:s|er|ers|ing)?\b|\baudit(?:s|or|ing)?\b",
    "business": r"\bbusiness\b|\brequirements?\b|\bacceptance\b|\bdomain\b",
    "explore": r"\bexplor(?:e|er|es|ing|ation)\b",
    "implement": r"\bimplement(?:s|er|ers|ing|ation)?\b|\bbuilds?\b|\bdevelop(?:s|er|ers)?\b",
    "test": r"\btests?\b|\btesting\b",
    "critic": r"\bcritic\b|\bcritique\b|\bdevil'?s advocate\b|\badversarial\b|\bred[- ]team(?:er|ing)?\b"
              r"|\bcounter-?arguments?\b|\bsteel-?man\b",
    "conflict": r"\bmerge conflicts?\b|\bconflict resolution\b|\bresolv(?:e|es|ing) (?:merge )?conflicts?\b",
    "translate": r"\btranslat(?:e|es|or|ors|ion|ions|ing)\b|\blocali[sz](?:e|es|ation)\b|\bi18n\b",
    "pr": r"\bpull requests?\b|\bPR (?:descriptions?|bod(?:y|ies)|titles?|write-?ups?)\b|\brelease notes\b",
    "bulk": r"\bbulk\b|\bcodemods?\b|\bmass[- ](?:edits?|renames?|changes?)\b|\bmechanical (?:edits?|changes?)\b",
}
NAME_TERMS = {
    "review": r"review", "business": r"analyst|business", "explore": r"explor",
    "implement": r"implement|develop|\bdev\b|engineer", "test": r"test",
    "critic": r"critic|challenger|red-?team|devil", "conflict": r"conflict",
    "translate": r"translat|i18n|locali", "pr": r"pr-?writer|pull-?request|release-?notes",
    "bulk": r"bulk|codemod",
}
# Torn between two roles, the earlier one wins. The roles of 6.9.0 are scored
# first and on their own: an agent any of them fits keeps the role it had in
# 6.9.0, and only an agent none of them fits is offered one of the new roles.
OLD_ROLES = ("review", "business", "implement", "test", "explore")
NEW_ROLES = ("critic", "conflict", "translate", "pr", "bulk")
ROLE_ORDER = OLD_ROLES + NEW_ROLES
ROLE_SLOT = {"review": "reviewer", "business": "resolver-business",
             "explore": "explorer", "implement": "worker", "critic": "critic",
             "conflict": "conflict-resolver", "translate": "translator",
             "pr": "pr-writer", "bulk": "bulk-editor"}

LAYER_WORDS = ("backend", "frontend", "infrastructure", "infra", "terraform", "workflows",
               "docker", "mobile", "database", "migrations", "functions")
TEST_SEGMENT = re.compile(r"\A(?:tests?|specs?|__tests__|e2e|tests-e2e|testing)\Z", re.I)
TEST_FILE = re.compile(r"(?:\btest|_test\.|\.test\.|\.spec\.|tests?\.)", re.I)

NEGATED = re.compile(r"\b(?:never|not|no|don't|do not|must not|cannot|avoid)\b|⛔", re.I)
RISKY = re.compile(r"\bgit\s+(?:commit|push|checkout\s+-b|switch\s+-c|branch\s+[\w./-]+)"
                   r"|\bgh\s+pr\s+(?:create|merge|edit)\b")
GATE = re.compile(r"\b(?:mandatory\s+)?gate\b|\bsign-?off\b", re.I)

REPLY = {
    "resolver-business": re.compile(r"\A(?:RESOLVED|UNRESOLVED|EXTERNAL):"),
    "resolver-code": re.compile(r"\A(?:RESOLVED|UNRESOLVED|EXTERNAL):"),
    "spec-gate": re.compile(r"\A(?:APPROVE|REJECT|NEEDS-HUMAN)\b"),
}

JSON_NAME = "agents.json"
MD_NAME = "agents.md"
RESOLVED_NAME = "agents-resolved.jsonl"
MAP_DEFAULT = os.path.join(".claude", "claude", "chain", "agents.map.yml")
PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

STRONG, WEAK = 2, 1
SCOPE_RANK = {"project": 2, "user": 1}


# ---------------------------------------------------------------- parsing

def frontmatter(text):
    """The frontmatter as a dict of raw strings or lists, and the body after it."""
    if not text.startswith("---"):
        return None, text
    end = re.search(r"^---\s*$", text[3:], re.M)
    if not end:
        return None, text
    head = text[3:3 + end.start()]
    body = text[3 + end.end():]
    out, key = {}, None
    for line in head.splitlines():
        m = re.match(r"^([A-Za-z][\w-]*):\s*(.*)$", line)
        if m:
            key, val = m.group(1), m.group(2).strip()
            out[key] = val if val else []
            continue
        m = re.match(r"^\s+-\s*(.+)$", line)
        if m and key and isinstance(out.get(key), list):
            out[key].append(m.group(1).strip().strip("\"'"))
        elif key and isinstance(out.get(key), str) and line.strip():
            out[key] = (out[key] + " " + line.strip()).strip()
    return out, body


def as_list(value):
    """`[A, B]`, `A, B` and a YAML block list all mean the same list."""
    if value is None:
        return None
    if isinstance(value, list):
        return [v for v in value if v]
    v = value.strip()
    if v.startswith("[") and v.endswith("]"):
        v = v[1:-1]
    items = [p.strip().strip("\"'") for p in v.split(",")]
    return [p for p in items if p]


def unquote(value):
    if isinstance(value, str):
        return value.strip().strip("\"'")
    return value


def positive(description):
    """The description without its "Does not ..." / "Never ..." sentences.

    A role's description says what it refuses as often as what it does, and
    "does not answer business questions" must not count as a business role.
    """
    parts = re.split(r"(?<=[.;])\s+", description)
    return " ".join(p for p in parts
                    if not re.match(r"\s*(?:does not|do not|never|not|no)\b", p, re.I))


def role_of(name, description):
    """(role, strength): the role, and whether the description states it itself."""
    text = positive(description).lower()
    for group in (OLD_ROLES, NEW_ROLES):
        score, said = {}, {}
        for role in group:
            said[role] = len(re.findall(ROLE_TERMS[role], text, re.I))
            score[role] = said[role]
            if re.search(NAME_TERMS[role], name.lower()):
                score[role] += 2
        best = max(score.values())
        if best == 0:
            continue
        for role in group:
            if score[role] == best:
                return role, STRONG if said[role] else WEAK
    return None, None


def path_hints(description):
    out = []
    for tok in re.findall(r"[\w.@-]*/[\w./*@-]*", description):
        tok = tok.strip(".,;:)(`'\"").replace("**", "").replace("*", "").lstrip("./")
        segs = [x for x in tok.split("/") if x]
        # "AC/RED tests" and "RED/GREEN evidence" are labels, not paths.
        if not segs or all(x.upper() == x for x in segs):
            continue
        if "://" not in tok and not tok.startswith("/"):
            tok = tok.rstrip("/") + "/"
            if tok not in out:
                out.append(tok)
    return out


def layers(name, description):
    text = (name + " " + positive(description)).lower()
    return [w for w in LAYER_WORDS if re.search(r"\b%s\b" % w, text)]


def said_layers(description):
    """Layer words the description itself states -- a strong signal; one from the name alone is weak."""
    text = positive(description).lower()
    return [w for w in LAYER_WORDS if re.search(r"\b%s\b" % w, text)]


def risky_lines(body):
    """[(the matched command, the line cut to 120 characters)] for every line that runs one."""
    out = []
    for line in body.splitlines():
        m = RISKY.search(line)
        if m and not NEGATED.search(line):
            out.append((m.group(0), line.strip()[:120]))
    return out


def read_agent(path):
    raw = io.open(path, encoding="utf-8", errors="replace").read()
    fm, body = frontmatter(raw)
    if not fm or not unquote(fm.get("name")):
        return None
    name = unquote(fm["name"])
    description = unquote(fm.get("description") or "")
    if isinstance(description, list):
        description = " ".join(description)
    tools = as_list(fm.get("tools")) if "tools" in fm else None
    denied = as_list(fm.get("disallowedTools")) or []
    if tools is not None:
        tools = [x for x in tools if x not in denied]
    memory = unquote(fm.get("memory")) if isinstance(fm.get("memory"), str) else None
    model = unquote(fm.get("model")) or "inherit"
    effort = unquote(fm.get("effort")) or None
    # A `memory` scope gives the agent Read, Write and Edit on its memory directory
    # (docs: sub-agents), so it can write even when `tools` lists none of them.
    write = None if tools is None else (any(x in WRITE_TOOLS for x in tools) or bool(memory))
    role, strength = role_of(name, description)
    return {
        "name": name,
        "file": path,
        "sha": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16],
        "description": description,
        "tools": tools,
        "model": model,
        "effort": effort if isinstance(effort, str) else None,
        "write": write,
        "worker_tools": tools is not None and all(t in tools for t in WORKER_TOOLS),
        "memory": memory,
        "role": role,
        "strength": strength,
        "gate": bool(GATE.search(positive(description))),
        "path_hints": path_hints(description),
        "layers": layers(name, description),
        "said_layers": said_layers(description),
        "risky": risky_lines(body),
    }


def read_dir(d):
    out = []
    for root, _dirs, files in os.walk(d):
        for f in sorted(files):
            if f.endswith(".md"):
                a = read_agent(os.path.join(root, f))
                if a:
                    out.append(a)
    return out


def project_dirs(repo, cwd=None):
    """Every `.claude/agents/` from the working directory up to the repository root, nearest first."""
    repo = os.path.abspath(repo)
    here = os.path.abspath(cwd) if cwd else repo
    if os.path.commonpath([here, repo]) != repo:
        here = repo
    out = []
    while True:
        out.append(os.path.join(here, ".claude", "agents"))
        if here == repo:
            break
        parent = os.path.dirname(here)
        if parent == here:
            break
        here = parent
    return out


def roster(repo, cwd=None):
    """Project agents, or None when no `.claude/agents/` exists on the way to the root."""
    found, seen, shadowed, any_dir = [], {}, [], False
    for d in project_dirs(repo, cwd):
        if not os.path.isdir(d):
            continue
        any_dir = True
        for a in read_dir(d):
            a["file"] = os.path.relpath(a["file"], repo)
            a["scope"] = "project"
            if a["name"] in seen:
                shadowed.append({"name": a["name"], "file": a["file"], "by": seen[a["name"]]})
                continue
            seen[a["name"]] = a["file"]
            found.append(a)
    if not any_dir:
        return None, []
    return sorted(found, key=lambda a: a["name"]), shadowed


def user_dir():
    """(directory, reason it is skipped or None)."""
    home = os.path.join(os.path.expanduser("~"), ".claude")
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    if config and os.path.realpath(os.path.expanduser(config)) != os.path.realpath(home):
        return None, ("CLAUDE_CONFIG_DIR=%s — Claude Code không ghi rõ agent user nằm đâu khi biến này được "
                      "set, nên bỏ qua agent global" % config)
    return os.path.join(home, "agents"), None


def user_roster():
    d, reason = user_dir()
    if d is None:
        return [], reason
    if not os.path.isdir(d):
        return [], None
    out = []
    for a in read_dir(d):
        a["file"] = os.path.join("~", ".claude", "agents", os.path.relpath(a["file"], d))
        a["scope"] = "user"
        out.append(a)
    return sorted(out, key=lambda a: a["name"]), None


def read_map(path):
    """A two-level YAML subset: `slot: agent`, `scopes: a, b`, and under `worker:` `prefix: agent`."""
    out = {"worker": {}}
    if not path or not os.path.isfile(path):
        return None
    current = None
    for line in io.open(path, encoding="utf-8"):
        line = line.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        m = re.match(r"^([\w-]+):\s*(.*)$", line)
        if m:
            current = m.group(1)
            if m.group(2):
                out[current] = unquote(m.group(2))
            continue
        m = re.match(r"^\s+(\S+?):\s*(\S+)\s*$", line)
        if m and current == "worker":
            out["worker"][unquote(m.group(1)).lstrip("./")] = unquote(m.group(2))
    return out


def map_scopes(mapping):
    """The scopes a map file allows; both when it says nothing."""
    if not mapping or not isinstance(mapping.get("scopes"), str):
        return ("project", "user")
    items = [s.strip().lower() for s in mapping["scopes"].split(",") if s.strip()]
    return tuple(s for s in items if s in ("project", "user")) or ("project",)


def enabled_plugins(repo):
    """{"<plugin>@<market>": bool} merged from the settings files, the narrowest scope last."""
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    out = {}
    for path in (os.path.join(config, "settings.json"),
                 os.path.join(repo or ".", ".claude", "settings.json"),
                 os.path.join(repo or ".", ".claude", "settings.local.json")):
        try:
            data = json.load(io.open(path, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        ep = data.get("enabledPlugins") if isinstance(data, dict) else None
        if isinstance(ep, dict):
            out.update({k: bool(v) for k, v in ep.items()})
    return out


def plugin_agent(name, repo=None):
    """The agent file of `<plugin>:<agent>` in an enabled installed plugin (or this one), or None."""
    plugin, _sep, agent = name.partition(":")
    if not agent:
        return None
    dirs = []
    if plugin == "ktkit":
        dirs.append(os.path.join(PLUGIN_ROOT, "agents"))
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    try:
        installed = json.load(io.open(os.path.join(config, "plugins", "installed_plugins.json"), encoding="utf-8"))
    except (OSError, ValueError):
        installed = {}
    registry = installed.get("plugins") if isinstance(installed, dict) else None
    enabled = enabled_plugins(repo)
    for key, entries in (registry if isinstance(registry, dict) else {}).items():
        if key.split("@", 1)[0] != plugin or enabled.get(key) is False:
            continue
        here = os.path.realpath(repo) if repo else None
        mine, general = [], []
        for e in entries if isinstance(entries, list) else [entries]:
            if not isinstance(e, dict) or not isinstance(e.get("installPath"), str):
                continue
            project = e.get("projectPath")
            if e.get("scope") in ("project", "local") and project:
                if here and os.path.realpath(project) == here:
                    mine.append(os.path.join(e["installPath"], "agents"))
                continue                      # installed for another project: not available here
            general.append(os.path.join(e["installPath"], "agents"))
        dirs.extend(mine + general)
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for a in read_dir(d):
            if a["name"] == agent:
                a["name"] = name
                a["scope"] = "plugin"
                return a
    return None


# ---------------------------------------------------------------- matching

def kind_of(agent_name, agents, plugins=None, repo=None):
    """'read', 'write' or None (tools undeclared) for an agent a map names; 'missing' if none."""
    for a in agents:
        if a["name"] == agent_name:
            if a["tools"] is None:
                return None
            return "write" if a["write"] else "read"
    if agent_name in BUILTIN:
        return BUILTIN[agent_name]
    if ":" in agent_name:
        a = plugin_agent(agent_name, repo)
        if a is not None:
            if plugins is not None:
                plugins[agent_name] = a
            if a["tools"] is None:
                return None
            return "write" if a["write"] else "read"
    return "missing"


def why_skipped(a):
    """Why the automatic match did not use this agent, or None when it did."""
    if a["tools"] is None:
        return ("S1", "frontmatter không khai `tools` — không biết agent ghi code hay chỉ đọc",
                "thêm `tools: [...]` vào %s, hoặc khai agent trong agents.map.yml" % a["file"])
    if a["risky"]:
        return ("S3", "body có lệnh `%s` — chain tự commit từng task, không tạo branch"
                % a["risky"][0][0],
                "gỡ lệnh đó khỏi %s, hoặc khai trong agents.map.yml nếu chấp nhận rủi ro" % a["file"])
    role = a["role"]
    if role is None:
        return ("S2", "description không khớp vai nào ktkit dùng",
                "viết rõ vai trò vào `description`, hoặc khai trong agents.map.yml")
    slot = ROLE_SLOT.get(role)
    if slot is None:
        return ("S2", "vai `%s` — ktkit chưa có slot cho vai này" % role,
                "không cần sửa; agent vẫn gọi tay được")
    if slot in WRITE_SLOTS:
        need = SLOT_TOOLS[slot]
        if a["write"] and not all(t in a["tools"] for t in need):
            return ("S2", "vai %s nhưng thiếu %s" % (slot, ", ".join(t for t in need if t not in a["tools"])),
                    "thêm tool còn thiếu vào `tools`, hoặc khai trong agents.map.yml")
        if not a["write"]:
            return ("S2", "description như %s nhưng `tools` chỉ cho đọc" % slot,
                    "không cần sửa nếu agent cố ý chỉ đọc")
        return None
    if a["write"]:
        return ("S2", "vai %s (chỉ đọc) nhưng `tools` cho quyền ghi" % slot,
                "bỏ Edit/Write khỏi `tools` nếu agent không cần ghi, hoặc khai trong agents.map.yml")
    return None


def rank(a, strength=None):
    """Sort key, higher first: strength, then the nearer scope."""
    return (strength if strength is not None else (a.get("strength") or WEAK), SCOPE_RANK.get(a.get("scope"), 0))


def best(cands, key=rank):
    """The candidates sharing the top rank."""
    if not cands:
        return []
    top = max(key(c) for c in cands)
    return [c for c in cands if key(c) == top]


def build(repo, map_path=None, off=False, cwd=None):
    state = {"repo": os.path.abspath(repo), "at": time.strftime("%Y-%m-%d %H:%M"),
             "mode": "off" if off else "auto", "map": None, "present": False,
             "agents": [], "slots": {}, "worker": {"map": {}, "candidates": []},
             "warnings": [], "info": [], "scopes": [], "shadowed": [], "plugins": {}}
    if off:
        for s in SLOTS:
            state["slots"][s] = {"agent": DEFAULTS[s], "source": "off"}
        state["info"].append("--agents off — mọi slot chạy bằng agent mặc định")
        return state

    mp = map_path or os.path.join(repo, MAP_DEFAULT)
    mapping = read_map(mp)
    if mapping is not None:
        state["map"] = os.path.relpath(mp, repo) if mp.startswith(repo) else mp
        state["mode"] = "map"
    scopes = map_scopes(mapping)
    state["scopes"] = list(scopes)

    all_project, shadowed = roster(repo, cwd)
    state["present"] = all_project is not None
    all_project = all_project or []
    project = all_project if "project" in scopes else []
    users, user_reason = user_roster() if "user" in scopes else ([], None)
    if "user" not in scopes:
        state["info"].append("agents.map.yml giới hạn `scopes: %s` — không dùng agent global" % ", ".join(scopes))
    if user_reason:
        state["info"].append(user_reason)
    names = {a["name"] for a in all_project}
    kept_users = []
    for a in users:
        if a["name"] in names:
            shadowed.append({"name": a["name"], "file": a["file"],
                             "by": next(p["file"] for p in all_project if p["name"] == a["name"])})
        else:
            kept_users.append(a)
    agents = project + kept_users
    state["agents"] = agents
    state["shadowed"] = shadowed

    usable = {}
    for a in agents:
        skip = why_skipped(a)
        a["skipped"] = list(skip) if skip else None
        if not skip:
            usable.setdefault(ROLE_SLOT[a["role"]], []).append(a)

    def map_ok(slot, name, key=None):
        key = key or slot
        fallback = "slot `phase`" if key in PHASE_KEYS else DEFAULTS.get(slot) or "(không chạy)"
        kind = kind_of(name, agents, state["plugins"], repo)
        if kind == "missing":
            state["warnings"].append({"code": "M1", "agent": name, "slot": key, "scope": "map",
                                      "reason": "agents.map.yml gán cho `%s` nhưng không có agent tên này" % key,
                                      "fallback": fallback,
                                      "fix": "sửa tên trong agents.map.yml"})
            return False
        need_write = slot in WRITE_SLOTS
        declared = next((a for a in agents if a["name"] == name), None) or state["plugins"].get(name)
        if declared and declared.get("tools") is not None and need_write:
            lacking = [x for x in SLOT_TOOLS[slot]
                       if not any(t in declared["tools"] for t in TOOL_ALIASES.get(x, (x,)))]
            if lacking:
                state["warnings"].append({"code": "M2", "agent": name, "slot": key, "scope": "map",
                                          "reason": "agents.map.yml gán `%s` cho agent thiếu %s" % (key, ", ".join(lacking)),
                                          "fallback": fallback,
                                          "fix": "thêm tool còn thiếu hoặc chọn agent khác trong agents.map.yml"})
                return False
        if kind is not None and (kind == "write") != need_write:
            state["warnings"].append({"code": "M2", "agent": name, "slot": key, "scope": "map",
                                      "reason": "agents.map.yml gán `%s` cho agent %s" % (
                                          key, "chỉ đọc" if need_write else "có quyền ghi"),
                                      "fallback": fallback,
                                      "fix": "chọn agent khác trong agents.map.yml"})
            return False
        return True

    for slot in SLOTS:
        if slot == "worker":
            continue
        if mapping and isinstance(mapping.get(slot), str) and map_ok(slot, mapping[slot]):
            state["slots"][slot] = {"agent": mapping[slot], "source": "map",
                                    "scope": scope_of(mapping[slot], agents, state["plugins"])}
            continue
        if slot in ("resolver-code", "phase"):
            # Neither is ever matched automatically: only a map file changes them.
            state["slots"][slot] = {"agent": DEFAULTS[slot], "source": "default"}
            continue
        if slot == "spec-gate":
            cands = [a for a in usable.get("resolver-business", []) if a["gate"]]
        else:
            cands = usable.get(slot, [])
        top = best(cands)
        if len(top) == 1:
            state["slots"][slot] = {"agent": top[0]["name"], "source": "auto", "scope": top[0]["scope"],
                                    "strength": "strong" if top[0]["strength"] == STRONG else "weak"}
        elif len(top) > 1:
            state["slots"][slot] = {"agent": None, "source": "ambiguous",
                                    "candidates": [a["name"] for a in top]}
        else:
            state["slots"][slot] = {"agent": DEFAULTS[slot], "source": "default"}

    for key in PHASE_KEYS:
        if mapping and isinstance(mapping.get(key), str) and map_ok("phase", mapping[key], key):
            state["slots"][key] = {"agent": mapping[key], "source": "map",
                                   "scope": scope_of(mapping[key], agents, state["plugins"])}
    # An agent the map gave a phase is used, whatever role its description has: S2 (no slot
    # for its role, or tools against it) no longer applies. S1 and S3 are still reported.
    phase_agents = {state["slots"][k]["agent"] for k in ("phase",) + PHASE_KEYS
                    if state["slots"].get(k, {}).get("source") == "map"}
    for a in agents:
        if a["name"] in phase_agents and a["skipped"] and a["skipped"][0] == "S2":
            a["skipped"] = None

    if mapping and not isinstance(mapping.get("worker"), dict):
        state["warnings"].append({"code": "M3", "agent": str(mapping.get("worker")), "slot": "worker", "scope": "map",
                                  "reason": "agents.map.yml: `worker:` phải là danh sách `prefix: agent` thụt dòng",
                                  "fallback": "theo path", "fix": "viết `worker:` rồi mỗi dòng `  services/api/: api-builder`"})
        mapping["worker"] = {}
    if mapping:
        for prefix, name in sorted(mapping.get("worker", {}).items()):
            if map_ok("worker", name):
                state["worker"]["map"][prefix] = name
    state["worker"]["candidates"] = [a["name"] for a in usable.get("worker", [])]
    per_task = bool(state["worker"]["candidates"] or state["worker"]["map"])
    state["slots"]["worker"] = {"agent": None if per_task else DEFAULTS["worker"],
                                "source": "per-task" if per_task else "default"}

    # A user's global roster is shared by every repository and mostly holds roles
    # ktkit has no slot for, so its skips are grouped by code: one line each, every
    # agent still named with the slot it would have filled.
    user_skips = {}
    for a in agents:
        if not a["skipped"]:
            continue
        code, reason, fix = a["skipped"]
        if a["scope"] == "user":
            user_skips.setdefault(code, []).append(a)
            continue
        state["warnings"].append({"code": code, "agent": a["name"], "reason": reason, "scope": a["scope"],
                                  "slot": ROLE_SLOT.get(a["role"]) or "-",
                                  "fallback": DEFAULTS.get(ROLE_SLOT.get(a["role"])) or "-",
                                  "fix": fix})
    labels = {"S1": "frontmatter không khai `tools` — thêm `tools: [...]` vào file trong ~/.claude/agents/",
              "S2": "vai không khớp slot, hoặc `tools` trái với vai",
              "S3": "body có lệnh commit / push / tạo branch"}
    for code in sorted(user_skips):
        names = []
        for a in user_skips[code]:
            slot = ROLE_SLOT.get(a["role"]) or "không slot"
            why = "" if code != "S2" else " — " + a["skipped"][1]
            names.append("%s (%s%s)" % (a["name"], slot, why))
        state["info"].append("%d agent global bị bỏ qua vì %s, %s: %s"
                             % (len(names), code, labels[code], "; ".join(names)))
    for s in shadowed:
        state["info"].append("agent `%s` ở %s bị che bởi %s cùng tên — Claude Code chỉ nạp bản gần hơn"
                             % (s["name"], s["file"], s["by"]))
    if not state["present"] and "project" in scopes:
        state["info"].append("project không có .claude/agents/ — dùng agent global khớp được, "
                             "còn lại chạy bằng agent mặc định của ktkit/Claude")
    elif state["present"] and not project:
        state["info"].append("project có .claude/agents/ nhưng không file nào khai `name:`")
    fallen = ["%s → %s" % (slot, state["slots"][slot]["agent"]) for slot in SLOTS
              if state["slots"][slot]["source"] == "default" and slot not in ("resolver-code", "spec-gate", "phase")]
    if fallen:
        state["info"].append("Slot không có agent project hay global nào khớp, dùng mặc định: %s" % "; ".join(fallen))
    if state["slots"]["spec-gate"]["source"] == "default":
        state["info"].append("Slot spec-gate: không có agent nào tự gọi là gate — bước ký duyệt spec không chạy")
    state["info"].append("Slot resolver-code: luôn là ktkit:escalation-resolver trừ khi agents.map.yml nêu tên")
    for slot in SLOTS:
        s = state["slots"][slot]
        if s.get("source") == "ambiguous":
            state["info"].append("Slot %s có %d ứng viên ngang nhau (%s) — lead chọn ở bước 00"
                                 % (slot, len(s["candidates"]), ", ".join(s["candidates"])))
    return state


def scope_of(name, agents, plugins):
    for a in agents:
        if a["name"] == name:
            return a["scope"]
    if name in plugins:
        return "plugin"
    if name in BUILTIN:
        return "ktkit" if name.startswith("ktkit:") else "builtin"
    return "map"


def is_test(path):
    segs = path.split("/")
    return any(TEST_SEGMENT.match(s) for s in segs[:-1]) or bool(TEST_FILE.search(segs[-1]))


def coverage(a, prod):
    """(strength, score) of one agent over a task's production paths, or None if it misses one.

    A path or a layer word the description states covers a file strongly; a layer
    word that only the agent's name carries covers it weakly; an agent naming
    neither covers any file, weakly.
    """
    specialist = bool(a["path_hints"] or a["layers"])
    said = a.get("said_layers", a["layers"])
    per, strong = [], True
    for p in prod:
        segs = [s.lower() for s in p.split("/")[:-1]]
        if any(p.startswith(h) for h in a["path_hints"]):
            per.append(3.0)
        elif any(w in s for w in said for s in segs):
            per.append(1.0)
        elif any(w in s for w in a["layers"] for s in segs):
            per.append(0.75)
            strong = False
        elif not specialist:
            per.append(0.5)
            strong = False
        else:
            per.append(0.0)
    if not per or min(per) <= 0:
        return None
    return (STRONG if strong else WEAK), sum(per)


def slot_for_paths(state, slot, paths):
    """(agent, source, candidates) for a non-worker slot when the dispatch names its paths."""
    prod = [p for p in paths if not is_test(p)] or paths
    cands = [a for a in state.get("agents", []) if not a.get("skipped") and ROLE_SLOT.get(a.get("role")) == slot
             and (slot != "spec-gate" or a.get("gate"))]
    scored = []
    for a in cands:
        cov = coverage(a, prod)
        if cov is None:
            continue
        strength = STRONG if cov[0] == STRONG or (a.get("strength") == STRONG and not (a["path_hints"] or a["layers"])) else WEAK
        scored.append(((strength, SCOPE_RANK.get(a.get("scope"), 0), cov[1]), a["name"]))
    if not scored:
        return None
    scored.sort(reverse=True)
    top = [n for k, n in scored if k == scored[0][0]]
    return (top[0], "auto", []) if len(top) == 1 else (None, "ambiguous", top)


def worker_for(state, paths):
    """(agent, source, candidates) for one task's paths."""
    paths = [p.strip().lstrip("./") for p in paths if p.strip()]
    if not paths:
        return None, "ambiguous", state["worker"]["candidates"]
    prod = [p for p in paths if not is_test(p)] or paths

    for prefix, name in sorted(state["worker"]["map"].items(), key=lambda kv: -len(kv[0])):
        if all(p.startswith(prefix) for p in prod):
            return name, "map", []

    by_name = {a["name"]: a for a in state["agents"]}
    scored = []
    for name in state["worker"]["candidates"]:
        a = by_name[name]
        cov = coverage(a, prod)
        if cov:
            scored.append(((cov[0], SCOPE_RANK.get(a.get("scope"), 0), cov[1]), name))
    if not scored:
        return DEFAULTS["worker"], "default", []
    scored.sort(reverse=True)
    top = [n for k, n in scored if k == scored[0][0]]
    if len(top) == 1:
        return top[0], "auto", []
    return None, "ambiguous", top


def agent_info(state, name):
    """Frontmatter facts G6 needs about a resolved agent: scope, model, effort."""
    for a in state.get("agents", []):
        if a["name"] == name:
            return {"scope": a.get("scope", "project"), "model": a.get("model"), "effort": a.get("effort"),
                    "file": a.get("file")}
    p = state.get("plugins", {}).get(name)
    if p:
        return {"scope": "plugin", "model": p.get("model"), "effort": p.get("effort"), "file": p.get("file")}
    if name and name.startswith("ktkit:"):
        a = plugin_agent(name)
        if a:
            return {"scope": "ktkit", "model": a.get("model"), "effort": a.get("effort"), "file": a.get("file")}
    return {"scope": "builtin" if name in BUILTIN else None, "model": None, "effort": None, "file": None}


def stem(word):
    """A crude stem, so that `maintain` and `maintains` count as one word."""
    for suffix in ("ing", "ies", "es", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[:-len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def match(state, task, paths, needs):
    """At most three usable agents for an ad-hoc task, best first: [(agent, why)]."""
    words = {stem(w) for w in re.findall(r"[a-z][a-z-]{3,}", (task or "").lower())}
    prod = [p for p in paths if not is_test(p)] or paths
    out = []
    for a in state.get("agents", []):
        # The hard filters only: an ad-hoc task needs no slot role.
        if a["tools"] is None or a["risky"]:
            continue
        if needs == "write" and not a["worker_tools"]:
            continue
        if needs == "read" and a["write"]:
            continue
        overlap = len(words & {stem(w) for w in re.findall(r"[a-z][a-z-]{3,}", positive(a["description"]).lower())})
        cov = coverage(a, prod) if prod else None
        if prod and cov is None:
            continue
        relevant = overlap > 0 or (cov is not None and cov[0] == STRONG)
        if not relevant:
            continue
        strength = STRONG if (cov and cov[0] == STRONG) or overlap >= 2 else WEAK
        out.append(((strength, SCOPE_RANK.get(a["scope"], 0), (cov[1] if cov else 0) + overlap), a))
    out.sort(key=lambda kv: kv[0], reverse=True)
    return [(a, "%s · %s · overlap %d" % (a["scope"], "strong" if k[0] == STRONG else "weak", k[2]))
            for k, a in out[:3]]


# ---------------------------------------------------------------- output

def chat_block(state):
    """What the lead prints to the chat, verbatim, at step 00 and at the end of the run."""
    out = []
    w = state["warnings"]
    if w:
        out.append("⚠️ [ktkit:chain] %d agent KHÔNG được dùng tự động — "
                   "việc của vai đó chạy bằng agent mặc định:" % len(w))
        out.append("")
        out.append("| Agent | Bậc | Lý do | Slot → dùng thay | Cách sửa |")
        out.append("|---|---|---|---|---|")
        for x in w:
            slot = x["slot"] if x["slot"] != "-" else "(không slot nào)"
            fb = " → %s" % x["fallback"] if x["fallback"] not in ("-", None) else ""
            out.append("| `%s` | %s | %s: %s | %s%s | %s |" % (
                x["agent"], x.get("scope", "project"), x["code"], x["reason"], slot, fb, x["fix"]))
        out.append("")
    for line in state["info"]:
        out.append(("ℹ️ [ktkit:chain] " if not line.startswith("Slot") else "") + line)
    if not w and not state["info"]:
        out.append("✅ [ktkit:chain] agent của project: " + assignment_line(state))
    elif state["agents"] or any(k.startswith("phase") and s.get("source") == "map"
                                for k, s in state["slots"].items()):
        out.append("")
        out.append("Bảng gán: " + assignment_line(state))
    return "\n".join(out).rstrip() + "\n"


def assignment_line(state):
    bits = []
    for slot in SLOTS + tuple(k for k in PHASE_KEYS if k in state["slots"]):
        s = state["slots"].get(slot, {})
        if slot == "worker" and s.get("source") == "per-task":
            names = sorted(set(state["worker"]["candidates"]) | set(state["worker"]["map"].values()))
            bits.append("worker → theo path (%s)" % ", ".join(names))
        elif s.get("agent") and s.get("source") != "default":
            scope = ", %s" % s["scope"] if s.get("scope") else ""
            bits.append("%s → %s (%s%s)" % (slot, s["agent"], s["source"], scope))
    return " · ".join(bits) if bits else "mọi slot dùng mặc định"


def render_md(state):
    out = ["# Agents for this run", "",
           "Written by `agents.py scan` at %s. Mode: `%s`%s. Scopes: %s." % (
               state["at"], state["mode"], " · map `%s`" % state["map"] if state["map"] else "",
               ", ".join(state.get("scopes") or ["project", "user"])),
           "", "## Slots", "", "| Slot | Agent | Decided by |", "| ---- | ----- | ---------- |"]
    for slot in SLOTS + tuple(k for k in PHASE_KEYS if k in state["slots"]):
        s = state["slots"].get(slot, {})
        if slot == "worker" and s.get("source") == "per-task":
            agent = "per task: map %s · candidates %s" % (
                ", ".join("`%s`→`%s`" % kv for kv in sorted(state["worker"]["map"].items())) or "-",
                ", ".join("`%s`" % n for n in state["worker"]["candidates"]) or "-")
        elif s.get("source") == "ambiguous":
            agent = "one of %s" % ", ".join("`%s`" % n for n in s["candidates"])
        else:
            agent = "`%s`" % s.get("agent") if s.get("agent") else "(none — skipped)"
        decided = s.get("source", "-")
        if s.get("scope"):
            decided += " · %s" % s["scope"]
        if s.get("strength"):
            decided += " · %s" % s["strength"]
        out.append("| %s | %s | %s%s |" % (slot, agent, decided, ": " + s["reason"] if s.get("reason") else ""))
    out += ["", "## Roster (frontmatter only)", "",
            "| Agent | Scope | Role | Tools | Model | Effort | Path hints | Used |",
            "| ----- | ----- | ---- | ----- | ----- | ------ | ---------- | ---- |"]
    for a in state["agents"]:
        tools = "(undeclared)" if a["tools"] is None else ", ".join(a["tools"])
        used = "%s skipped" % a["skipped"][0] if a.get("skipped") else "yes"
        out.append("| `%s` | %s | %s | %s | %s | %s | %s | %s |" % (
            a["name"], a.get("scope", "project"), a["role"] or "-", tools, a["model"], a.get("effort") or "-",
            ", ".join(a["path_hints"] + a["layers"]) or "-", used))
    out += ["", "## Reported to the chat", "", "```", chat_block(state).rstrip(), "```", ""]
    return "\n".join(out)


def save(base, state):
    if not os.path.isdir(base):
        os.makedirs(base)
    with io.open(os.path.join(base, JSON_NAME), "w", encoding="utf-8") as fh:
        fh.write(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    with io.open(os.path.join(base, MD_NAME), "w", encoding="utf-8") as fh:
        fh.write(render_md(state))


def load(base):
    p = os.path.join(base, JSON_NAME)
    if not os.path.isfile(p):
        return None
    return json.load(io.open(p, encoding="utf-8"))


def drift(old, new):
    if not old or old.get("mode") == "off":
        return None
    a = {x["name"]: x["sha"] for x in old.get("agents", [])}
    a.update({n: x.get("sha") for n, x in (old.get("plugins") or {}).items()})
    b = {x["name"]: x["sha"] for x in new.get("agents", [])}
    b.update({n: x.get("sha") for n, x in (new.get("plugins") or {}).items()})
    added = sorted(set(b) - set(a))
    removed = sorted(set(a) - set(b))
    changed = sorted(n for n in set(a) & set(b) if a[n] != b[n])
    if not (added or removed or changed):
        return None
    return "roster changed since the last scan: added %s · removed %s · changed %s" % (
        ", ".join(added) or "-", ", ".join(removed) or "-", ", ".join(changed) or "-")


# ---------------------------------------------------------------- commands

def cmd_scan(a):
    if not os.path.isdir(a.repo):
        print("NO-REPO  %s" % a.repo)
        return 2
    state = build(a.repo, a.map, a.off, a.cwd or os.getcwd())
    if a.base:
        d = drift(load(a.base), state)
        if d:
            state["info"].append(d)
        save(a.base, state)
    sys.stdout.write(chat_block(state))
    return 0


def cmd_report(a):
    state = load(a.base)
    if state is None:
        print("NO-ROSTER  %s has no %s — run scan first" % (a.base, JSON_NAME))
        return 2
    sys.stdout.write(chat_block(state))
    return 0


def git_root(path):
    here = os.path.abspath(path)
    while True:
        if os.path.exists(os.path.join(here, ".git")):
            return here
        parent = os.path.dirname(here)
        if parent == here:
            return os.path.abspath(path)
        here = parent


def state_for(a):
    """The roster of the run (--base), or of the repository scanned live (--repo, else the git root of cwd)."""
    state = load(a.base) if a.base else None
    if state is None:
        repo = a.repo or git_root(os.getcwd())
        state = build(repo, a.map, cwd=os.getcwd())
    return state


def record_path(a, state):
    """Where --record writes: the run directory, or <repo>/.claude/claude/agents-resolved.jsonl alone."""
    if a.base:
        return os.path.join(a.base, RESOLVED_NAME)
    repo = a.repo or state.get("repo") or git_root(os.getcwd())
    return os.path.join(repo, ".claude", "claude", RESOLVED_NAME)


def write_record(path, row):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def cmd_resolve(a):
    if a.slot not in SLOTS and a.slot not in PHASE_KEYS:
        print("UNKNOWN-SLOT  %s (one of %s)" % (a.slot, ", ".join(SLOTS + PHASE_KEYS)))
        return 2
    if a.record and not (a.key or "").strip():
        print("NO-KEY  --record needs --key <the dispatch this decision is for>")
        return 2
    state = state_for(a)
    paths = [p.strip().lstrip("./") for p in (a.paths or "").split(",") if p.strip()]
    reason = None
    if a.slot == "worker" and state["slots"].get("worker", {}).get("source") == "per-task":
        agent, source, cands = worker_for(state, paths)
        if source == "default":
            reason = "no worker covers every production path of the task"
    else:
        s = state["slots"].get(a.slot)
        if s is None and a.slot in PHASE_KEYS:
            s = state["slots"].get("phase")        # no key of its own: the phase slot decides
        s = s or {"agent": DEFAULTS["phase" if a.slot in PHASE_KEYS else a.slot], "source": "default"}
        agent, source, cands = s.get("agent"), s.get("source"), s.get("candidates", [])
        if source == "ambiguous" and s.get("agent"):
            source = "lead"
        if paths and source in ("auto", "ambiguous") and a.slot != "worker":
            hit = slot_for_paths(state, a.slot, paths)
            if hit:
                agent, source, cands = hit
        if source == "default":
            reason = ("agents.map.yml names no agent for the phase" if a.slot == "phase" or a.slot in PHASE_KEYS
                      else "no project or user agent fits the slot")
    if a.choose:
        if source != "ambiguous" or a.choose not in cands:
            print("NOT-A-CANDIDATE  %s is not an open choice for %s" % (a.choose, a.slot))
            return 2
        agent, source = a.choose, "lead"
    info = agent_info(state, agent) if agent else {}
    if a.record:
        write_record(record_path(a, state), {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "key": a.key.strip(), "slot": a.slot, "paths": a.paths,
            "agent": agent, "source": source, "scope": info.get("scope"), "candidates": cands, "reason": reason})
    if source == "ambiguous":
        by = {x["name"]: x for x in state.get("agents", [])}
        print("AMBIGUOUS\t%s" % ",".join(cands))
        for n in cands:
            x = by.get(n, {})
            print("  %s (%s): %s" % (n, x.get("scope", "?"), (x.get("description") or "")[:160]))
        return 3
    if not agent:
        print("NONE\t%s" % source)
        return 1
    if a.json:
        print(json.dumps(dict(info, agent=agent, source=source, slot=a.slot, reason=reason,
                              strength=match_strength(state, a.slot, agent, source, paths)),
                         ensure_ascii=False, sort_keys=True))
    else:
        print("%s\t%s" % (agent, source))
    return 0


def match_strength(state, slot, agent, source, paths):
    """`strong` or `weak` for an agent the ladder matched itself (`auto`), else None -- route.py reads it."""
    if source != "auto" or not agent:
        return None
    if slot == "worker":
        a = {x["name"]: x for x in state.get("agents", [])}.get(agent)
        prod = [p for p in paths if not is_test(p)] or paths
        cov = coverage(a, prod) if a and prod else None
        return ("strong" if cov[0] == STRONG else "weak") if cov else None
    if paths:
        # The same score slot_for_paths chose the agent by, so the strength belongs to the agent chosen.
        x = {y["name"]: y for y in state.get("agents", [])}.get(agent)
        prod = [p for p in paths if not is_test(p)] or paths
        cov = coverage(x, prod) if x else None
        if cov is not None:
            return "strong" if cov[0] == STRONG or (x.get("strength") == STRONG
                                                    and not (x.get("path_hints") or x.get("layers"))) else "weak"
    return (state.get("slots", {}).get(slot) or {}).get("strength")


def cmd_match(a):
    state = state_for(a)
    paths = [p.strip().lstrip("./") for p in (a.paths or "").split(",") if p.strip()]
    found = match(state, a.task, paths, a.needs)
    if not found:
        print("NONE\tno usable %s agent fits — use the slot default and say why in the chat" % a.needs)
        return 1
    for agent, why in found:
        print("%s\t%s" % (agent["name"], why))
    return 0


def cmd_pick(a):
    state = load(a.base)
    if state is None:
        print("NO-ROSTER  %s has no %s — run scan first" % (a.base, JSON_NAME))
        return 2
    s = state["slots"].get(a.slot)
    if a.slot == "worker":
        print("PER-TASK  a worker is recorded per task in execution.yml (`agent:`), not here")
        return 2
    if not s or s.get("source") != "ambiguous" or a.agent not in s.get("candidates", []):
        print("NOT-A-CANDIDATE  %s is not an open choice for %s" % (a.agent, a.slot))
        return 2
    state["slots"][a.slot] = {"agent": a.agent, "source": "lead", "reason": a.reason,
                              "candidates": s["candidates"]}
    state["info"] = [i for i in state["info"] if not i.startswith("Slot %s có" % a.slot)]
    save(a.base, state)
    if a.key:
        write_record(os.path.join(a.base, RESOLVED_NAME), {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "key": a.key, "slot": a.slot, "paths": None,
            "agent": a.agent, "source": "lead", "scope": agent_info(state, a.agent).get("scope"),
            "candidates": s["candidates"], "reason": a.reason})
    print("%s\tlead" % a.agent)
    return 0


def cmd_check_reply(a):
    pattern = REPLY.get(a.slot)
    if pattern is None:
        print("NO-FORMAT  %s has no fixed reply format" % a.slot)
        return 2
    lines = [l.strip() for l in sys.stdin.read().splitlines() if l.strip()]
    if a.slot.startswith("resolver-"):
        # The same validator the Codex resolver contract is held to: every field of the three lines.
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import route
        ok = route.resolver_ok(lines)
    else:
        ok = bool(lines) and bool(pattern.match(lines[0]))
    if ok:
        print("OK")
        return 0
    print("UNPARSEABLE  first line: %r" % (lines[0][:120] if lines else ""))
    return 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="agents.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("scan", help="read the project and user rosters and print the chat block")
    s.add_argument("--repo", required=True)
    s.add_argument("--base", default=None, help="the chain directory; writes agents.json and agents.md")
    s.add_argument("--map", default=None, help="a map file; default <repo>/%s" % MAP_DEFAULT)
    s.add_argument("--off", action="store_true", help="use every slot's default")
    s.add_argument("--cwd", default=None, help="the working directory project agents are read up from")
    r = sub.add_parser("report", help="print the chat block again")
    r.add_argument("--base", required=True)
    v = sub.add_parser("resolve", help="which agent fills a slot")
    v.add_argument("--slot", required=True)
    v.add_argument("--base", default=None)
    v.add_argument("--repo", default=None, help="scan live when there is no chain directory")
    v.add_argument("--map", default=None)
    v.add_argument("--paths", default=None, help="worker only: the task's files, comma-separated")
    v.add_argument("--json", action="store_true", help="print agent, source, scope, model and effort as JSON")
    v.add_argument("--record", action="store_true", help="append the decision to <chain-dir>/%s" % RESOLVED_NAME)
    v.add_argument("--key", default=None, help="the dispatch this decision is for, recorded with --record")
    v.add_argument("--choose", default=None, help="the lead's choice among AMBIGUOUS candidates, from frontmatter")
    m = sub.add_parser("match", help="up to three agents for an ad-hoc task, best first")
    m.add_argument("--task", required=True, help="the task in one line")
    m.add_argument("--paths", default=None, help="the files it touches, comma-separated")
    m.add_argument("--needs", required=True, choices=("read", "write"))
    m.add_argument("--base", default=None)
    m.add_argument("--repo", default=None)
    m.add_argument("--map", default=None)
    p = sub.add_parser("pick", help="record the lead's choice for an ambiguous slot")
    p.add_argument("--base", required=True)
    p.add_argument("--slot", required=True)
    p.add_argument("--agent", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--key", default=None, help="record the choice for this dispatch in agents-resolved.jsonl")
    c = sub.add_parser("check-reply", help="is a reply in the slot's format")
    c.add_argument("--slot", required=True)
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    return {"scan": cmd_scan, "report": cmd_report, "resolve": cmd_resolve, "match": cmd_match,
            "pick": cmd_pick, "check-reply": cmd_check_reply}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
