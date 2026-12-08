#!/usr/bin/env python3
"""The lead's todo list for one prompt: a run directory, a `todo.yml` the router reads, and its checks.

`/ktkit:lead` turns a task typed in the chat into a list of items before any work starts. Each item
names its action (A01-A25), its level, what it needs and how big it is; `route.py plan --tasks` then
decides which engine runs it. The file is `execution.yml`'s subset, so the router reads it unchanged:

    T2:
      what: Read the API log around the first 500 and list what precedes it
      action: A25
      size: large
      needs: files
      files: logs/api.log
      parallel_group: g1
      status: todo
      attempts: []

    lead.py init   --repo <dir> (--task <text> | --task-file <file>)
                                                   make <repo>/.claude/claude/lead/<stamp>-<slug>/; print the
                                                   orchestrate mode, then the directory; exit 3 under `off`
    lead.py check  <run-dir | todo.yml> [--repo <dir>]
                                                   exit 1 and one line per problem, else OK and the groups;
                                                   exit 3 under orchestrate off
    lead.py matrix <run-dir> [--group <g>]          the item x level x cell x engine table: the planned engine
                                                   from route.jsonl, what ran from the attempts and run rows

Rules `check` holds (references/models.md, "Levels" and "Classes"):

  - every item has `what`, `action`, `parallel_group`, `size` (`small` / `large`) and a `status`;
  - a ruling (A04-A07, A15, A22) is `level: senior`; the action decides the cell of a lookup, a survey and
    a synthesis (A02, A03, A25), so they carry no `level`;
  - an item that needs the conversation, an MCP server, git or the network stays with the lead: its class is
    `pin`, or it says `mode: inline` or `engine: claude`;
  - a `small` item that the router could hand off says `mode: inline` -- a dispatch costs more than it saves;
  - `after` names items of an earlier group; `dropped` says `why`; no item id twice.

Under orchestrate `share` (8.2.0) there is no level: the rules on `level` are not checked and a `level`
written anyway is ignored by the router. Under `off` `check` refuses the list -- the session is a plain one.

Stdlib only, Python 3.9. Writes only `init`'s directory.
"""
import argparse
import io
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import route  # noqa: E402

RULINGS = {"A04", "A05", "A06", "A07", "A15", "A22"}
ACTION_DECIDES = {"A02", "A03", "A25"}
WRITERS = {"A08", "A13", "A21"}
NEEDS = {"files", "conversation", "mcp", "git", "network", "none"}
STAYS = {"conversation", "mcp", "git", "network"}
STATUS = {"todo", "doing", "done", "dropped"}
TEMPLATE = """# One item per thing to do for this prompt. route.py plan --tasks reads this file unchanged.
# action: A01-A25 (references/models.md, "Actions"); size: small | large; needs: files | conversation | mcp | git | network | none
# status: todo | doing | done | dropped (with why:)
"""


def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:40].rstrip("-") or "task")


def todo_path(target):
    return target if target.endswith((".yml", ".yaml")) else os.path.join(target, "todo.yml")


def cmd_init(a):
    if a.task_file:
        a.task = io.open(a.task_file, encoding="utf-8").read()
    if not (a.task or "").strip():
        print("NO-TASK  pass --task <text> or --task-file <file>")
        return 2
    root = os.path.realpath(a.repo)
    mode, source = orchestration(os.path.join(root, "todo.yml"), root)
    if mode == "off":
        print("ORCHESTRATE-OFF  orchestrate is off for this repository (source: %s) -- a plain Claude session: answer "
              "the prompt directly; `/ktkit:config orchestrate tier` or `share` turns /ktkit:lead on" % source)
        return 3
    run = os.path.join(root, ".claude", "claude", "lead", "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), slug(a.task)))
    os.makedirs(os.path.join(run, "briefs"))
    io.open(os.path.join(run, "prompt.md"), "w", encoding="utf-8").write(a.task.rstrip("\n") + "\n")
    io.open(os.path.join(run, "todo.yml"), "w", encoding="utf-8").write(TEMPLATE)
    io.open(os.path.join(run, "lead.json"), "w", encoding="utf-8").write(json.dumps({"repo": root}) + "\n")
    print("ORCHESTRATE  %s (source: %s) -- %s" % (mode, source, "give every item a level" if mode == "tier" else
                                                  "no levels: every dispatch runs on the session's or Codex's own pair"))
    print(run)
    return 0


ID = re.compile(r"\A[A-Za-z0-9_][A-Za-z0-9._-]{0,39}\Z")   # never a leading `-` (a CLI flag); a key adds `-a<n>-claude`


def shape_problems(path):
    """Duplicate ids, and every line that is neither an item header, a field, an attempt nor a comment --
    the router would silently file such a line under the item before it, or drop the item."""
    seen, out = set(), []
    for n, raw in enumerate(io.open(path, encoding="utf-8", errors="replace"), 1):
        # read exactly as route.read_execution reads it: a comment starts at " #", a header is `id:` alone
        line = raw.rstrip("\n").split(" #", 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        head = re.match(r"^([A-Za-z0-9._-]+):\s*$", line)
        if not head and re.match(r"^\S", line):
            out.append("line %d: `%s` -- an item header is `<id>:` alone on its line" % (n, line[:60]))
            continue
        if head:
            tid = head.group(1)
            if not ID.match(tid):
                out.append("line %d: item id `%s` -- letters, digits, `.`, `_`, `-`, at most 40" % (n, tid))
            elif tid in seen:
                out.append("%s: the item id is used twice" % tid)
            seen.add(tid)
            continue
        if re.match(r"^\s+[A-Za-z_]+:\s*\S", line) or re.match(r"^\s+attempts:\s*(?:\[\])?\s*$", line) \
                or re.match(r"^\s+-\s*\{.*\}\s*$", line):
            continue
        out.append("line %d: `%s` is neither an item, a `key: value` field nor an attempt" % (n, line.strip()[:60]))
    return out


def run_repo(path, repo=None):
    """The repository a list belongs to: `--repo`, else the one `init` wrote into the run's lead.json, else the
    repository around the list's directory."""
    if repo:
        return repo
    try:
        saved = json.load(io.open(os.path.join(os.path.dirname(os.path.abspath(path)), "lead.json"), encoding="utf-8"))
        if isinstance(saved, dict) and isinstance(saved.get("repo"), str) and os.path.isdir(saved["repo"]):
            return saved["repo"]
    except (OSError, ValueError):
        pass
    return os.path.dirname(os.path.abspath(path))


def orchestration(path, repo=None):
    """(mode, source) in force for the repository the list belongs to."""
    import models
    ctx = models.Context(run_repo(path, repo), None, models.data_dir())
    return ctx.orchestrate, ctx.orchestrate_source


def problems(tasks, order, path, mode="tier"):
    out = shape_problems(path)
    tiered = mode == "tier"
    group_of = {t: tasks[t].get("parallel_group") for t in order}
    groups = []
    for t in order:
        if group_of[t] and group_of[t] not in groups:
            groups.append(group_of[t])
    for t in order:
        f = tasks[t]
        p = lambda msg: out.append("%s: %s" % (t, msg))          # noqa: E731
        for key in ("what", "action", "parallel_group", "size", "status"):
            if not f.get(key):
                p("`%s` is missing" % key)
        # without the table a `level` is not read, so it is not checked either
        for bad in route.problems_of(f if tiered else {k: v for k, v in f.items() if k != "level"}):
            p(bad)
        action = f.get("action")
        klass = route.klass_of(f) if action in route.CLASSES else None
        if tiered and action in RULINGS and f.get("level") != "senior":
            p("%s is a ruling: `level: senior` (references/models.md, \"Levels\")" % action)
        if tiered and action in ACTION_DECIDES and f.get("level"):
            p("%s takes its cell from the action: drop `level` (a harder read is A03 or A25, not a higher level)"
              % action)
        held = f.get("mode") == "inline" or f.get("engine") == "claude"
        if f.get("cell"):
            p("`cell` is not set by hand in a lead's list: the router takes it from %s"
              % ("`level` and the action" if tiered else "the action"))
        if action in WRITERS:
            if tiered and not f.get("level"):
                p("%s changes files: say its `level` (junior or middle; senior stays with you)" % action)
            if not f.get("files"):
                p("%s changes files: list them in `files` (the router orders writers by them)" % action)
        if action == "A09" and not f.get("pairs_with"):
            p("A09 is the A08's red test: put it in the A08 brief's `test` slot, or say `pairs_with: <the A08>`")
        needs = [n.strip() for n in (f.get("needs") or "").split(",") if n.strip()]
        if not needs:
            p("`needs` is missing: files, conversation, mcp, git, network or none")
        if "none" in needs and len(needs) > 1:
            p("needs `none` stands alone")
        if action == "A03" and "files" not in needs and not held:
            p("A03 leaves the lead only with `needs: files`; otherwise say `mode: inline`")
        for n in needs:
            if n not in NEEDS:
                p("needs `%s` is not one of %s" % (n, ", ".join(sorted(NEEDS))))
        stays = [n for n in needs if n in STAYS]
        if stays and klass not in ("pin", "script", "session", None) and not held:
            p("needs %s, which only the lead has: say `mode: inline` or `engine: claude`" % ", ".join(stays))
        if f.get("size") and f["size"] not in ("small", "large"):
            p("size `%s` is not small or large" % f["size"])
        if f.get("size") == "small" and klass in ("share", "spill") and f.get("mode") != "inline":
            p("small: a dispatch costs more than it saves -- say `mode: inline`")
        if f.get("status") and f["status"] not in STATUS:
            p("status `%s` is not one of %s" % (f["status"], ", ".join(sorted(STATUS))))
        if f.get("status") == "dropped" and not f.get("why"):
            p("dropped: say `why`")
        for dep in [d.strip() for d in (f.get("after") or "").split(",") if d.strip()]:
            if dep not in tasks:
                p("after `%s`: no such item" % dep)
            elif group_of.get(t) in groups and group_of.get(dep) in groups \
                    and groups.index(group_of[dep]) >= groups.index(group_of[t]):
                p("after `%s`: it is not in an earlier group" % dep)
    return out


def cmd_check(a):
    path = todo_path(a.target)
    mode, source = orchestration(path, a.repo)
    if mode == "off":
        print("ORCHESTRATE-OFF  orchestrate is off for this repository (source: %s) -- a plain Claude session: answer "
              "the prompt directly; `/ktkit:config orchestrate tier` or `share` turns /ktkit:lead on" % source)
        return 3
    if not os.path.isfile(path):
        print("NO-TODO  %s does not exist" % path)
        return 2
    tasks, order = route.read_execution(os.path.dirname(path), path)
    if not order:
        print("EMPTY  %s holds no item -- write the list first" % path)
        return 1
    bad = problems(tasks, order, path, mode)
    if bad:
        for line in bad:
            print("PROBLEM  %s" % line)
        return 1
    groups = []
    for t in order:
        g = tasks[t]["parallel_group"]
        if g not in groups:
            groups.append(g)
    print("OK  orchestrate %s · %d items in %d groups: %s" % (mode, len(order), len(groups), ", ".join(
        "%s (%s)" % (g, ", ".join(t for t in order if tasks[t]["parallel_group"] == g)) for g in groups)))
    return 0


def cmd_matrix(a):
    path = todo_path(a.target)
    base = os.path.dirname(path)
    tasks, order = route.read_execution(base, path)
    tiered = orchestration(path, a.repo)[0] == "tier"
    routes, runs = {}, {}
    for r in route.read_jsonl(os.path.join(base, "route.jsonl")):
        if r.get("kind") == "route":
            routes[r["task"]] = r
        elif r.get("kind") == "run":
            runs[r["task"]] = r
    print("| # | Task | Action | Class | Level · cell | Planned engine | Why | Ran on | Status |")
    print("|---|---|---|---|---|---|---|---|---|")
    for t in order:
        f = tasks[t]
        if a.group and f.get("parallel_group") != a.group:
            continue
        r = routes.get(t) or {}
        klass = route.klass_of(f) if f.get("action") in route.CLASSES else "?"
        level = (f.get("level") or {"A02": "junior", "A03": "middle", "A25": "middle"}.get(f.get("action"), "-")) \
            if tiered else "—"
        planned_cell = r.get("cell") or route.base_cell(f if tiered else {"action": f.get("action")})
        cell = "—" if klass in ("script", "session") else "`%s`" % planned_cell
        engine = r.get("engine") or "not planned"
        if engine == "codex":
            engine = "codex (%s)" % r.get("role")
        why = (r.get("reason") or "").replace("|", "/")
        # what actually ran: the item's recorded attempts first, else the last `route.py run` outcome
        atts = f.get("attempts") or []
        if atts:
            ran = ", ".join("%s %s" % (x.get("engine") or "?", x.get("verdict") or "?") for x in atts)
        elif t in runs:
            ran = "codex %s" % runs[t].get("outcome")
        else:
            ran = "—"
        print("| %s | %s | %s | %s | %s · %s | %s | %s | %s | %s |" % (
            t, (f.get("what") or "").replace("|", "/"), f.get("action") or "?", klass, level, cell, engine, why,
            ran, f.get("status") or "?"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lead.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    i = sub.add_parser("init", help="make the run directory of one prompt and print it")
    i.add_argument("--repo", required=True)
    t = i.add_mutually_exclusive_group(required=True)
    t.add_argument("--task", help="the prompt, verbatim")
    t.add_argument("--task-file", help="a file holding the prompt")
    c = sub.add_parser("check", help="check todo.yml against the rules above")
    c.add_argument("target", help="the run directory or its todo.yml")
    m = sub.add_parser("matrix", help="print the item x level x cell x engine table")
    m.add_argument("target", help="the run directory or its todo.yml")
    m.add_argument("--group", default=None)
    for x in (c, m):
        x.add_argument("--repo", default=None, help="the repository whose orchestrate mode applies (default: the "
                                                    "one init recorded in lead.json, else the list's directory)")
    a = ap.parse_args(argv)
    if a.cmd == "init":
        return cmd_init(a)
    if a.cmd == "check":
        return cmd_check(a)
    if a.cmd == "matrix":
        return cmd_matrix(a)
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
