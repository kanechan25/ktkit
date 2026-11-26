#!/usr/bin/env python3
"""Which of the project's own agents fills each role the chain dispatches.

A repository can define its own agents under `<repo>/.claude/agents/*.md`: roles
that preload the project's skills, know which paths are whose, and have their
output checked by the project's hooks. Left alone, the chain dispatches the same
generic agents in every repository and none of that is used. This script reads
the project's roster once, at step 00, and answers one question per dispatch:
for this slot, which agent?

The chain names **slots**, never agents, because the same role is called
`backend-implementer` in one repository and `be-implementer` in the next:

  resolver-business  a question about what the system SHOULD do      read-only
  resolver-code      a question about what the code DOES             read-only
  explorer           a wide scan of one subsystem                    read-only
  worker             builds one task, chosen per task by its paths   Edit+Write+Bash
  reviewer           reviews a finished task (tier R2)               read-only
  spec-gate          signs a spec off before planning, if the project has one

Precedence, first match wins: `--off`, then a hand-written map file, then the
automatic match below, then the slot's default -- which is exactly what the
chain dispatched before this script existed. A repository with no
`.claude/agents/` gets the defaults and one information line, nothing else.

The automatic match reads frontmatter only -- `name`, `description`, `tools`,
`model` -- and treats `tools` as a hard filter: an agent that cannot write is
never a worker, and an agent that can write is never handed a read-only slot.
The description decides the role, the tools decide whether it may hold it.

Three cases are never mapped automatically, and every one is reported, because
an agent ignored in silence reads to the user as an agent in use:

  S1  frontmatter declares no `tools` -- the harness then grants every tool, so
      nothing says whether the agent writes code or only reads
  S2  the description matches no slot the chain uses, or the role it matches
      conflicts with the tools it declares
  S3  the body runs `git commit`, `git push`, `gh pr ...` or creates a branch --
      the chain commits each task itself and never creates a branch

A map file names an agent for a slot outright and is the way to use an agent the
automatic match skipped. It is still refused when declared tools contradict the
slot: a read-only agent given the worker slot would fail on its first edit.

Usage
    agents.py scan        --repo <dir> [--base <chain-dir>] [--map <file>] [--off]
    agents.py report      --base <chain-dir>
    agents.py resolve     --slot <slot> [--base <chain-dir> | --repo <dir>]
                          [--paths <a,b>] [--map <file>]
    agents.py pick        --base <chain-dir> --slot <slot> --agent <name> --reason <text>
    agents.py check-reply --slot <slot>  < reply

Exit status
    0  ok -- resolve printed `<agent>\\t<source>`; check-reply found the format
    1  resolve: the slot has no agent and no default (spec-gate: skip it);
       check-reply: the reply is not in the slot's format
    2  unusable arguments, or no chain directory where one is required
    3  resolve: several agents fit equally -- the lead picks from agents.md

Stdlib only, Python 3.9. Writes only `<chain-dir>/agents.json` and `agents.md`.
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import time

SLOTS = ("resolver-business", "resolver-code", "explorer", "worker", "reviewer", "spec-gate")
READ_ONLY_SLOTS = ("resolver-business", "resolver-code", "explorer", "reviewer", "spec-gate")

# What each slot dispatched before this script existed. `reviewer` names a skill,
# not an agent: superpowers:requesting-code-review dispatches its own reviewer.
DEFAULTS = {
    "resolver-business": "ktkit:escalation-resolver",
    "resolver-code": "ktkit:escalation-resolver",
    "explorer": "Explore",
    "worker": "general-purpose",
    "reviewer": "superpowers:requesting-code-review",
    "spec-gate": None,
}

# Agents a map file may name although no file under .claude/agents/ defines them.
BUILTIN = {
    "general-purpose": "write", "Explore": "read", "Plan": "read",
    "ktkit:escalation-resolver": "read", "superpowers:requesting-code-review": "read",
}

WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
WORKER_TOOLS = ("Edit", "Write", "Bash")

ROLE_TERMS = {
    "review": r"\breview(?:s|er|ers|ing)?\b|\baudit(?:s|or|ing)?\b",
    "business": r"\bbusiness\b|\brequirements?\b|\bacceptance\b|\bdomain\b",
    "explore": r"\bexplor(?:e|er|es|ing|ation)\b",
    "implement": r"\bimplement(?:s|er|ers|ing|ation)?\b|\bbuilds?\b|\bdevelop(?:s|er|ers)?\b",
    "test": r"\btests?\b|\btesting\b",
}
NAME_TERMS = {
    "review": r"review", "business": r"analyst|business", "explore": r"explor",
    "implement": r"implement|develop|\bdev\b|engineer", "test": r"test",
}
# Torn between two roles, the earlier one wins.
ROLE_ORDER = ("review", "business", "implement", "test", "explore")
ROLE_SLOT = {"review": "reviewer", "business": "resolver-business",
             "explore": "explorer", "implement": "worker"}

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
MAP_DEFAULT = os.path.join(".claude", "claude", "chain", "agents.map.yml")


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
    text = positive(description).lower()
    score = {}
    for role in ROLE_ORDER:
        score[role] = len(re.findall(ROLE_TERMS[role], text))
        if re.search(NAME_TERMS[role], name.lower()):
            score[role] += 2
    best = max(score.values())
    if best == 0:
        return None
    for role in ROLE_ORDER:
        if score[role] == best:
            return role
    return None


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


def risky_lines(body):
    out = []
    for line in body.splitlines():
        if RISKY.search(line) and not NEGATED.search(line):
            out.append(line.strip()[:120])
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
    model = unquote(fm.get("model")) or "inherit"
    write = None if tools is None else any(t in WRITE_TOOLS for t in tools)
    return {
        "name": name,
        "file": path,
        "sha": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16],
        "description": description,
        "tools": tools,
        "model": model,
        "write": write,
        "worker_tools": tools is not None and all(t in tools for t in WORKER_TOOLS),
        "role": role_of(name, description),
        "gate": bool(GATE.search(positive(description))),
        "path_hints": path_hints(description),
        "layers": layers(name, description),
        "risky": risky_lines(body),
    }


def roster(repo):
    d = os.path.join(repo, ".claude", "agents")
    if not os.path.isdir(d):
        return None
    out = []
    for root, _dirs, files in os.walk(d):
        for f in sorted(files):
            if f.endswith(".md"):
                a = read_agent(os.path.join(root, f))
                if a:
                    a["file"] = os.path.relpath(a["file"], repo)
                    out.append(a)
    return sorted(out, key=lambda a: a["name"])


def read_map(path):
    """A two-level YAML subset: `slot: agent`, and under `worker:` `prefix: agent`."""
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


# ---------------------------------------------------------------- matching

def kind_of(agent_name, agents):
    """'read', 'write' or None (tools undeclared) for an agent a map names."""
    for a in agents:
        if a["name"] == agent_name:
            if a["tools"] is None:
                return None
            return "write" if a["write"] else "read"
    return BUILTIN.get(agent_name, "missing")


def why_skipped(a):
    """Why the automatic match did not use this agent, or None when it did."""
    if a["tools"] is None:
        return ("S1", "frontmatter không khai `tools` — không biết agent ghi code hay chỉ đọc",
                "thêm `tools: [...]` vào %s, hoặc khai agent trong agents.map.yml" % a["file"])
    if a["risky"]:
        return ("S3", "body có lệnh `%s` — chain tự commit từng task, không tạo branch"
                % RISKY.search(a["risky"][0]).group(0),
                "gỡ lệnh đó khỏi %s, hoặc khai trong agents.map.yml nếu chấp nhận rủi ro" % a["file"])
    role = a["role"]
    if role is None:
        return ("S2", "description không khớp vai nào chain dùng",
                "viết rõ vai trò vào `description`, hoặc khai trong agents.map.yml")
    slot = ROLE_SLOT.get(role)
    if slot is None:
        return ("S2", "vai `%s` — chain chưa có slot cho vai này" % role,
                "không cần sửa; agent vẫn gọi tay được")
    if slot == "worker":
        if not a["worker_tools"] and a["write"]:
            return ("S2", "vai worker nhưng thiếu %s — worker phải tự sửa file và chạy lệnh verify"
                    % ", ".join(t for t in WORKER_TOOLS if t not in a["tools"]),
                    "thêm tool còn thiếu vào `tools`, hoặc khai trong agents.map.yml")
        if not a["write"]:
            return ("S2", "description như worker nhưng `tools` chỉ cho đọc",
                    "không cần sửa nếu agent cố ý chỉ đọc")
        return None
    if a["write"]:
        return ("S2", "vai %s (chỉ đọc) nhưng `tools` cho quyền ghi" % slot,
                "bỏ Edit/Write khỏi `tools` nếu agent không cần ghi, hoặc khai trong agents.map.yml")
    return None


def build(repo, map_path=None, off=False):
    state = {"repo": os.path.abspath(repo), "at": time.strftime("%Y-%m-%d %H:%M"),
             "mode": "off" if off else "auto", "map": None, "present": False,
             "agents": [], "slots": {}, "worker": {"map": {}, "candidates": []},
             "warnings": [], "info": []}
    if off:
        for s in SLOTS:
            state["slots"][s] = {"agent": DEFAULTS[s], "source": "off"}
        state["info"].append("--agents off — mọi slot chạy bằng agent mặc định")
        return state

    agents = roster(repo)
    state["present"] = agents is not None
    agents = agents or []
    state["agents"] = agents
    mp = map_path or os.path.join(repo, MAP_DEFAULT)
    mapping = read_map(mp)
    if mapping is not None:
        state["map"] = os.path.relpath(mp, repo) if mp.startswith(repo) else mp
        state["mode"] = "map"

    usable = {}
    for a in agents:
        skip = why_skipped(a)
        a["skipped"] = list(skip) if skip else None
        if not skip:
            usable.setdefault(ROLE_SLOT[a["role"]], []).append(a)

    def map_ok(slot, name):
        kind = kind_of(name, agents)
        if kind == "missing":
            state["warnings"].append({"code": "M1", "agent": name, "slot": slot,
                                      "reason": "agents.map.yml gán cho `%s` nhưng không có agent tên này" % slot,
                                      "fallback": DEFAULTS.get(slot) or "(không chạy)",
                                      "fix": "sửa tên trong agents.map.yml"})
            return False
        need_write = slot == "worker"
        if kind is not None and (kind == "write") != need_write:
            state["warnings"].append({"code": "M2", "agent": name, "slot": slot,
                                      "reason": "agents.map.yml gán `%s` cho agent %s" % (
                                          slot, "chỉ đọc" if need_write else "có quyền ghi"),
                                      "fallback": DEFAULTS.get(slot) or "(không chạy)",
                                      "fix": "chọn agent khác trong agents.map.yml"})
            return False
        return True

    for slot in READ_ONLY_SLOTS:
        if mapping and isinstance(mapping.get(slot), str) and map_ok(slot, mapping[slot]):
            state["slots"][slot] = {"agent": mapping[slot], "source": "map"}
            continue
        if slot == "resolver-code":
            state["slots"][slot] = {"agent": DEFAULTS[slot], "source": "default"}
            continue
        if slot == "spec-gate":
            cands = [a for a in usable.get("resolver-business", []) if a["gate"]]
        else:
            cands = usable.get(slot, [])
        if len(cands) == 1:
            state["slots"][slot] = {"agent": cands[0]["name"], "source": "auto"}
        elif len(cands) > 1:
            state["slots"][slot] = {"agent": None, "source": "ambiguous",
                                    "candidates": [a["name"] for a in cands]}
        else:
            state["slots"][slot] = {"agent": DEFAULTS[slot], "source": "default"}

    if mapping:
        for prefix, name in sorted(mapping.get("worker", {}).items()):
            if map_ok("worker", name):
                state["worker"]["map"][prefix] = name
    state["worker"]["candidates"] = [a["name"] for a in usable.get("worker", [])]
    state["slots"]["worker"] = {"agent": None if state["worker"]["candidates"] or state["worker"]["map"]
                                else DEFAULTS["worker"],
                                "source": "per-task" if state["worker"]["candidates"] or state["worker"]["map"]
                                else "default"}

    for a in agents:
        if a["skipped"]:
            code, reason, fix = a["skipped"]
            state["warnings"].append({"code": code, "agent": a["name"], "reason": reason,
                                      "slot": ROLE_SLOT.get(a["role"]) or "-",
                                      "fallback": DEFAULTS.get(ROLE_SLOT.get(a["role"])) or "-",
                                      "fix": fix})
    if not state["present"]:
        state["info"].append("project không có .claude/agents/ — chạy bằng agent mặc định của ktkit/Claude")
    elif not agents:
        state["info"].append("project có .claude/agents/ nhưng không file nào khai `name:` — "
                             "chạy bằng agent mặc định của ktkit/Claude")
    elif agents:
        for slot in ("resolver-business", "explorer", "reviewer", "worker"):
            s = state["slots"][slot]
            if s["source"] == "default":
                state["info"].append("Slot không có agent project nào khớp: %s → %s" % (slot, s["agent"]))
            elif s["source"] == "ambiguous":
                state["info"].append("Slot %s có %d ứng viên ngang nhau (%s) — lead chọn ở bước 00"
                                     % (slot, len(s["candidates"]), ", ".join(s["candidates"])))
    return state


def is_test(path):
    segs = path.split("/")
    return any(TEST_SEGMENT.match(s) for s in segs[:-1]) or bool(TEST_FILE.search(segs[-1]))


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
        specialist = bool(a["path_hints"] or a["layers"])
        per = []
        for p in prod:
            segs = [s.lower() for s in p.split("/")[:-1]]
            if any(p.startswith(h) for h in a["path_hints"]):
                per.append(3.0)
            elif any(w in s for w in a["layers"] for s in segs):
                per.append(1.0)
            elif not specialist:
                per.append(0.5)
            else:
                per.append(0.0)
        if min(per) > 0:
            scored.append((sum(per), name))
    if not scored:
        return DEFAULTS["worker"], "default", []
    scored.sort(reverse=True)
    top = [n for s, n in scored if s == scored[0][0]]
    if len(top) == 1:
        return top[0], "auto", []
    return None, "ambiguous", top


# ---------------------------------------------------------------- output

def chat_block(state):
    """What the lead prints to the chat, verbatim, at step 00 and at the end of the run."""
    out = []
    w = state["warnings"]
    if w:
        out.append("⚠️ [ktkit:chain] %d agent của project KHÔNG được chain dùng tự động — "
                   "việc của vai đó chạy bằng agent mặc định:" % len(w))
        out.append("")
        out.append("| Agent | Lý do | Slot → dùng thay | Cách sửa |")
        out.append("|---|---|---|---|")
        for x in w:
            slot = x["slot"] if x["slot"] != "-" else "(không slot nào)"
            fb = " → %s" % x["fallback"] if x["fallback"] not in ("-", None) else ""
            out.append("| `%s` | %s: %s | %s%s | %s |" % (x["agent"], x["code"], x["reason"], slot, fb, x["fix"]))
        out.append("")
    for line in state["info"]:
        out.append(("ℹ️ [ktkit:chain] " if not line.startswith("Slot") else "") + line)
    if not w and not state["info"]:
        out.append("✅ [ktkit:chain] agent của project: " + assignment_line(state))
    elif state["agents"]:
        out.append("")
        out.append("Bảng gán: " + assignment_line(state))
    return "\n".join(out).rstrip() + "\n"


def assignment_line(state):
    bits = []
    for slot in SLOTS:
        s = state["slots"].get(slot, {})
        if slot == "worker" and s.get("source") == "per-task":
            names = sorted(set(state["worker"]["candidates"]) | set(state["worker"]["map"].values()))
            bits.append("worker → theo path (%s)" % ", ".join(names))
        elif s.get("agent"):
            bits.append("%s → %s (%s)" % (slot, s["agent"], s["source"]))
    return " · ".join(bits) if bits else "không có"


def render_md(state):
    out = ["# Agents for this run", "",
           "Written by `agents.py scan` at %s. Mode: `%s`%s." % (
               state["at"], state["mode"], " · map `%s`" % state["map"] if state["map"] else ""),
           "", "## Slots", "", "| Slot | Agent | Decided by |", "| ---- | ----- | ---------- |"]
    for slot in SLOTS:
        s = state["slots"].get(slot, {})
        if slot == "worker" and s.get("source") == "per-task":
            agent = "per task: map %s · candidates %s" % (
                ", ".join("`%s`→`%s`" % kv for kv in sorted(state["worker"]["map"].items())) or "-",
                ", ".join("`%s`" % n for n in state["worker"]["candidates"]) or "-")
        elif s.get("source") == "ambiguous":
            agent = "one of %s" % ", ".join("`%s`" % n for n in s["candidates"])
        else:
            agent = "`%s`" % s.get("agent") if s.get("agent") else "(none — skipped)"
        out.append("| %s | %s | %s%s |" % (slot, agent, s.get("source", "-"),
                                          ": " + s["reason"] if s.get("reason") else ""))
    out += ["", "## Roster (frontmatter only)", "",
            "| Agent | Role | Tools | Model | Path hints | Used |",
            "| ----- | ---- | ----- | ----- | ---------- | ---- |"]
    for a in state["agents"]:
        tools = "(undeclared)" if a["tools"] is None else ", ".join(a["tools"])
        used = "%s skipped" % a["skipped"][0] if a.get("skipped") else "yes"
        out.append("| `%s` | %s | %s | %s | %s | %s |" % (
            a["name"], a["role"] or "-", tools, a["model"],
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
    b = {x["name"]: x["sha"] for x in new.get("agents", [])}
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
    state = build(a.repo, a.map, a.off)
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


def cmd_resolve(a):
    if a.slot not in SLOTS:
        print("UNKNOWN-SLOT  %s (one of %s)" % (a.slot, ", ".join(SLOTS)))
        return 2
    state = load(a.base) if a.base else None
    if state is None and a.repo:
        state = build(a.repo, a.map)
    if state is None:
        state = {"slots": {}, "worker": {"map": {}, "candidates": []}, "agents": []}

    if a.slot == "worker" and state["slots"].get("worker", {}).get("source") == "per-task":
        agent, source, cands = worker_for(state, (a.paths or "").split(","))
    else:
        s = state["slots"].get(a.slot) or {"agent": DEFAULTS[a.slot], "source": "default"}
        agent, source, cands = s.get("agent"), s.get("source"), s.get("candidates", [])
        if source == "ambiguous" and s.get("agent"):
            source = "lead"
    if source == "ambiguous":
        print("AMBIGUOUS\t%s" % ",".join(cands))
        return 3
    if not agent:
        print("NONE\t%s" % source)
        return 1
    print("%s\t%s" % (agent, source))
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
    print("%s\tlead" % a.agent)
    return 0


def cmd_check_reply(a):
    pattern = REPLY.get(a.slot)
    if pattern is None:
        print("NO-FORMAT  %s has no fixed reply format" % a.slot)
        return 2
    lines = [l.strip() for l in sys.stdin.read().splitlines() if l.strip()]
    if lines and pattern.match(lines[0]):
        print("OK")
        return 0
    print("UNPARSEABLE  first line: %r" % (lines[0][:120] if lines else ""))
    return 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="agents.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("scan", help="read <repo>/.claude/agents/ and print the chat block")
    s.add_argument("--repo", required=True)
    s.add_argument("--base", default=None, help="the chain directory; writes agents.json and agents.md")
    s.add_argument("--map", default=None, help="a map file; default <repo>/%s" % MAP_DEFAULT)
    s.add_argument("--off", action="store_true", help="use every slot's default")
    r = sub.add_parser("report", help="print the chat block again")
    r.add_argument("--base", required=True)
    v = sub.add_parser("resolve", help="which agent fills a slot")
    v.add_argument("--slot", required=True)
    v.add_argument("--base", default=None)
    v.add_argument("--repo", default=None, help="scan live when there is no chain directory")
    v.add_argument("--map", default=None)
    v.add_argument("--paths", default=None, help="worker only: the task's files, comma-separated")
    p = sub.add_parser("pick", help="record the lead's choice for an ambiguous slot")
    p.add_argument("--base", required=True)
    p.add_argument("--slot", required=True)
    p.add_argument("--agent", required=True)
    p.add_argument("--reason", required=True)
    c = sub.add_parser("check-reply", help="is a reply in the slot's format")
    c.add_argument("--slot", required=True)
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    return {"scan": cmd_scan, "report": cmd_report, "resolve": cmd_resolve,
            "pick": cmd_pick, "check-reply": cmd_check_reply}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
