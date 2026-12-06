#!/usr/bin/env python3
"""Turn one closed brief into a one-task run the router can decide on.

`/ktkit:delegate <brief-file>` hands a single brief -- written by the person or
by another skill -- to the same router a chain run uses, outside any chain. The
router (`route.py plan`) reads a run directory, so this makes one:

    <repo>/.claude/claude/delegate/<YYYYmmdd-HHMMSS>-<slug>/
        brief.md          the brief, copied unchanged
        execution.yml     one task, D1, in parallel group g1

and prints its path. The skill then runs `route.py plan --base <dir> --group g1`
and follows the decision: `route.py one` and `codex exec` for a task routed to
Codex, a labelled Agent dispatch for one that stays on Claude.

    delegate.py prepare --brief <file> --role <role> [--repo <dir>] [--level junior|middle|senior]
                        [--tier R0|R1|R2] [--files <a,b>] [--task D1]

The role decides the action code the router classifies (references/models.md,
"Classes"): worker A08, bulk-edit A21, resolver A02, translate A19, reviewer A12,
critic A24. Exit status: 0 the run directory was written; 2 unusable arguments.

Stdlib only, Python 3.9.
"""
import argparse
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ACTION = {"worker": "A08", "bulk-edit": "A21", "resolver": "A02", "translate": "A19",
          "reviewer": "A12", "critic": "A24"}
SLUG = re.compile(r"[^a-z0-9]+")
WRITES = ("worker", "bulk-edit")       # roles whose brief is the five-slot one and whose level names the cell


def repo_root(path):
    try:
        out = subprocess.run(["git", "-C", path, "rev-parse", "--show-toplevel"], capture_output=True,
                             text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return os.path.abspath(path)


def prepare(brief, role, repo, level="junior", tier="R1", files=None, task="D1", now=None):
    """The run directory for one delegated task; raises ValueError on unusable input."""
    if role not in ACTION:
        raise ValueError("unknown role %r (one of %s)" % (role, ", ".join(sorted(ACTION))))
    if level not in ("junior", "middle", "senior"):
        raise ValueError("unknown level %r" % level)
    if tier not in ("R0", "R1", "R2"):
        raise ValueError("unknown tier %r" % tier)
    if level == "junior" and tier == "R0":
        tier = "R1"                         # R3: a junior executor always gets the guard
    if not re.match(r"\A[A-Za-z0-9._-]{1,40}\Z", task):
        raise ValueError("a task id is 1-40 letters, digits, `.`, `_` or `-`")
    if not os.path.isfile(brief):
        raise ValueError("no brief at %s" % brief)
    text = io.open(brief, encoding="utf-8", errors="replace").read()
    if role in WRITES:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import route
        gone = route.missing_slots(text)
        if gone:
            raise ValueError("MISSING-SLOT %s -- a brief is closed before it is delegated" % ", ".join(gone))
    elif not text.strip():
        raise ValueError("the brief is empty")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    slug = SLUG.sub("-", os.path.splitext(os.path.basename(brief))[0].lower()).strip("-")[:30] or "brief"
    parent = os.path.join(repo, ".claude", "claude", "delegate")
    os.makedirs(parent, exist_ok=True)
    base = tempfile.mkdtemp(prefix="%s-%s-" % (stamp, slug), dir=parent)   # one directory per call, never shared
    shutil.copyfile(brief, os.path.join(base, "brief.md"))
    lines = ["%s:" % task, "  action: %s" % ACTION[role], "  role: %s" % role,
             "  tier: %s" % tier, "  parallel_group: g1", "  mode: subagent", "  brief: brief.md"]
    if role in WRITES:
        lines.insert(3, "  level: %s" % level)     # a level names a writer's cell; a reader's cell is its action's
    if files:
        lines.append("  files: %s" % ",".join(p.strip() for p in files.split(",") if p.strip()))
    io.open(os.path.join(base, "execution.yml"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    return base


def main(argv=None):
    ap = argparse.ArgumentParser(prog="delegate.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("prepare", help="write the one-task run directory and print its path")
    p.add_argument("--brief", required=True)
    p.add_argument("--role", required=True, choices=sorted(ACTION))
    p.add_argument("--repo", default=None, help="default: the git top level of the working directory")
    p.add_argument("--level", default="junior")
    p.add_argument("--tier", default="R1")
    p.add_argument("--files", default=None, help="the brief's files, comma-separated, when it names them")
    p.add_argument("--task", default="D1")
    a = ap.parse_args(argv)
    if a.cmd != "prepare":
        ap.print_help()
        return 2
    try:
        base = prepare(a.brief, a.role, repo_root(a.repo or os.getcwd()), a.level, a.tier, a.files, a.task)
    except (ValueError, OSError) as exc:
        print("REFUSED  %s" % exc)
        return 2
    print(base)
    return 0


if __name__ == "__main__":
    sys.exit(main())
