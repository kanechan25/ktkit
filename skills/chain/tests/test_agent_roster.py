#!/usr/bin/env python3
"""The chain dispatches the project's own agents, and says which it skipped.

`agents.py` decides, for each slot the chain dispatches, whether one of the
repository's `.claude/agents/*.md` fills it. Two failures matter and both are
quiet: an agent handed a slot its tools cannot serve (a read-only role asked to
build a task), and an agent skipped without a word, which reads to the user as
an agent in use.

  R1   no .claude/agents/ -> every slot keeps its old default, one info line
  R2   a standard roster fills resolver-business, reviewer and worker by itself
  R3   a worker is chosen per task from its paths; test files do not vote
  R4   a task no single worker covers falls back to general-purpose
  R5   S1: undeclared tools -> never auto-mapped, reported
  R6   S2: no role, or a read-only role with write tools -> reported
  R7   S3: a body that pushes -> reported; a line that forbids pushing is not
  R8   "Does not answer business questions" is not a business role
  R9   a map file wins, and may name an S1 agent
  R10  a map naming an unknown agent (M1) or contradicting tools (M2) is refused
  R11  two equal candidates -> exit 3; pick records the lead's choice
  R12  check-reply accepts the slot's format and refuses prose
  R13  a rescan reports which agent files changed
  R14  --off restores every default
  R15  tools as a flow list, a comma string and a block list mean the same
  R16  spec-gate is filled only by a read-only business role that calls itself a gate

Run:  python3 skills/chain/tests/test_agent_roster.py
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SCRIPT = os.path.join(ROOT, "scripts", "agents.py")

failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def run(*args, stdin=None):
    p = subprocess.run([sys.executable, SCRIPT] + list(args), input=stdin,
                       capture_output=True, text=True)
    return p.returncode, p.stdout


def agent(repo, fname, front, body="You do the work.\n"):
    d = os.path.join(repo, ".claude", "agents")
    os.makedirs(d, exist_ok=True)
    with io.open(os.path.join(d, fname), "w", encoding="utf-8") as fh:
        fh.write("---\n%s\n---\n\n%s" % (front.strip(), body))


def standard(repo):
    agent(repo, "analyst.md", """
name: domain-analyst
description: Answers what the product should do from the requirements and the business rules, drafts acceptance criteria, with a citation. Writes nothing.
tools: [Read, Grep, Glob, Bash]
model: opus""")
    agent(repo, "reviewer.md", """
name: change-reviewer
description: Independent read-only reviewer. Reviews a finished change and reports findings with a severity.
tools: Read, Grep, Glob""")
    agent(repo, "api.md", """
name: api-builder
description: Implements a decided server change under services/api, runs the unit tests, reports what passed. Does not answer business questions.
tools: [Read, Grep, Glob, Edit, Write, Bash]
model: sonnet""")
    agent(repo, "web.md", """
name: web-builder
description: Implements a decided screen under apps/web and verifies it with the build.
tools: [Read, Grep, Glob, Edit, Write, Bash]""")
    io.open(os.path.join(repo, ".claude", "agents", "README.md"), "w").write("# Roles\n")


def scan(repo, base, *extra):
    rc, out = run("scan", "--repo", repo, "--base", base, *extra)
    state = json.load(io.open(os.path.join(base, "agents.json"), encoding="utf-8"))
    return rc, out, state


def resolve(base, slot, paths=None):
    args = ["resolve", "--base", base, "--slot", slot]
    if paths:
        args += ["--paths", paths]
    rc, out = run(*args)
    return rc, out.strip()


def main():
    tmp = tempfile.mkdtemp(prefix="agents-roster-")
    try:
        # R1
        repo, base = os.path.join(tmp, "r1"), os.path.join(tmp, "r1-run")
        os.makedirs(repo)
        rc, out, st = scan(repo, base)
        check("R1 exit 0", rc == 0, out)
        check("R1 one info line names the missing directory",
              "không có .claude/agents/" in out and "⚠️" not in out, out)
        check("R1 worker keeps general-purpose", resolve(base, "worker", "a/b.py")[1] == "general-purpose\tdefault")
        check("R1 reviewer keeps the superpowers skill",
              resolve(base, "reviewer")[1] == "superpowers:requesting-code-review\tdefault")
        check("R1 resolver keeps ktkit:escalation-resolver",
              resolve(base, "resolver-business")[1] == "ktkit:escalation-resolver\tdefault")
        check("R1 agents.md written", os.path.isfile(os.path.join(base, "agents.md")))

        # R2 / R3 / R4 / R8
        repo, base = os.path.join(tmp, "r2"), os.path.join(tmp, "r2-run")
        os.makedirs(repo)
        standard(repo)
        rc, out, st = scan(repo, base)
        check("R2 no warning for a clean roster", "⚠️" not in out, out)
        check("R2 resolver-business auto", resolve(base, "resolver-business")[1] == "domain-analyst\tauto")
        check("R2 reviewer auto", resolve(base, "reviewer")[1] == "change-reviewer\tauto")
        check("R2 resolver-code never auto-mapped",
              resolve(base, "resolver-code")[1] == "ktkit:escalation-resolver\tdefault")
        check("R2 README without frontmatter is not an agent",
              all(a["name"] != "README" for a in st["agents"]) and len(st["agents"]) == 4)
        check("R3 api task -> api-builder",
              resolve(base, "worker", "services/api/orders.py,tests/unit/test_orders.py")[1] == "api-builder\tauto")
        check("R3 web task -> web-builder",
              resolve(base, "worker", "apps/web/pages/home.tsx")[1] == "web-builder\tauto")
        check("R4 a task spanning both -> general-purpose",
              resolve(base, "worker", "services/api/a.py,apps/web/b.tsx")[1] == "general-purpose\tdefault")
        api = [a for a in st["agents"] if a["name"] == "api-builder"][0]
        check("R8 'Does not answer business questions' stays implement", api["role"] == "implement", api["role"])

        # R5 / R6 / R7
        repo, base = os.path.join(tmp, "r5"), os.path.join(tmp, "r5-run")
        os.makedirs(repo)
        standard(repo)
        agent(repo, "loose.md", """
name: loose-builder
description: Implements backend changes.""")
        agent(repo, "vague.md", """
name: helper
description: Helps with things.
tools: [Read]""")
        agent(repo, "writer-review.md", """
name: fixing-reviewer
description: Reviews a change and fixes what it finds.
tools: [Read, Edit, Write]""")
        agent(repo, "pusher.md", """
name: ship-builder
description: Implements a change under services/api.
tools: [Read, Edit, Write, Bash]""", "When done, run `git push origin HEAD`.\n")
        agent(repo, "careful.md", """
name: careful-builder
description: Implements a change under services/jobs.
tools: [Read, Edit, Write, Bash]""", "Never git push; never git commit. The lead commits.\n")
        rc, out, st = scan(repo, base)
        codes = {w["agent"]: w["code"] for w in st["warnings"]}
        check("R5 S1 reported", codes.get("loose-builder") == "S1", codes)
        check("R5 S1 not a worker candidate", "loose-builder" not in st["worker"]["candidates"])
        check("R6 S2 vague description", codes.get("helper") == "S2", codes)
        check("R6 S2 read-only role with write tools", codes.get("fixing-reviewer") == "S2", codes)
        check("R7 S3 pushing body", codes.get("ship-builder") == "S3", codes)
        check("R7 a forbidding line is not S3", "careful-builder" not in codes, codes)
        check("R5-7 every skip is in the chat block",
              all(n in out for n in ("loose-builder", "helper", "fixing-reviewer", "ship-builder"))
              and out.startswith("⚠️"), out)
        check("R5-7 the block says how to fix S1", "thêm `tools: [...]`" in out, out)

        # R9 / R10
        mp = os.path.join(repo, ".claude", "claude", "chain", "agents.map.yml")
        os.makedirs(os.path.dirname(mp))
        io.open(mp, "w").write(
            "# chosen by hand\n"
            "reviewer: domain-analyst\n"
            "resolver-business: nobody-here\n"
            "explorer: fixing-reviewer\n"
            "worker:\n"
            "  services/api/: loose-builder\n"
            "  apps/: helper\n")
        base9 = os.path.join(tmp, "r9-run")
        rc, out, st = scan(repo, base9)
        check("R9 map reviewer wins", resolve(base9, "reviewer")[1] == "domain-analyst\tmap")
        check("R9 map may name an S1 agent for a worker",
              resolve(base9, "worker", "services/api/x.py")[1] == "loose-builder\tmap")
        mcodes = sorted((w["code"], w["agent"]) for w in st["warnings"] if w["code"].startswith("M"))
        check("R10 M1 unknown agent refused", ("M1", "nobody-here") in mcodes, mcodes)
        check("R10 M2 read-only agent as worker refused", ("M2", "helper") in mcodes, mcodes)
        check("R10 M2 write agent in a read-only slot refused", ("M2", "fixing-reviewer") in mcodes, mcodes)
        check("R10 refused slot falls back",
              resolve(base9, "resolver-business")[1] == "domain-analyst\tauto", resolve(base9, "resolver-business"))

        # R11
        repo, base = os.path.join(tmp, "r11"), os.path.join(tmp, "r11-run")
        os.makedirs(repo)
        standard(repo)
        agent(repo, "rev2.md", """
name: second-reviewer
description: Reviews a change for security and reports findings.
tools: [Read, Grep]""")
        scan(repo, base)
        rc, out = resolve(base, "reviewer")
        check("R11 ambiguous -> exit 3", rc == 3 and out.startswith("AMBIGUOUS"), (rc, out))
        rc, out = run("pick", "--base", base, "--slot", "reviewer", "--agent", "second-reviewer",
                      "--reason", "the change touches auth")
        check("R11 pick accepted", rc == 0, out)
        check("R11 resolve returns the pick", resolve(base, "reviewer")[1] == "second-reviewer\tlead")
        rc, out = run("pick", "--base", base, "--slot", "reviewer", "--agent", "api-builder", "--reason", "x")
        check("R11 pick refuses a non-candidate", rc == 2, out)

        # R12
        rc, _ = run("check-reply", "--slot", "resolver-business",
                    stdin="RESOLVED: 24h — docs/rules.md:12 — \"24 hours\"\n")
        check("R12 resolver format accepted", rc == 0)
        rc, _ = run("check-reply", "--slot", "resolver-business", stdin="I looked around and think it is 24h.\n")
        check("R12 prose refused", rc == 1)
        rc, _ = run("check-reply", "--slot", "spec-gate", stdin="REJECT: missing rule — spec.md:4\n")
        check("R12 spec-gate format accepted", rc == 0)

        # R13
        repo, base = os.path.join(tmp, "r2"), os.path.join(tmp, "r2-run")
        with io.open(os.path.join(repo, ".claude", "agents", "web.md"), "a") as fh:
            fh.write("Also check the bundle size.\n")
        rc, out, st = scan(repo, base)
        check("R13 rescan names the changed agent", "changed web-builder" in out, out)

        # R14
        base14 = os.path.join(tmp, "r14-run")
        rc, out, st = scan(repo, base14, "--off")
        check("R14 --off: worker default", resolve(base14, "worker", "apps/web/a.tsx")[1] == "general-purpose\toff")
        check("R14 --off: one info line", "--agents off" in out and "⚠️" not in out, out)

        # R15
        repo, base = os.path.join(tmp, "r15"), os.path.join(tmp, "r15-run")
        os.makedirs(repo)
        agent(repo, "a.md", "name: flow-builder\ndescription: Implements things.\ntools: [Read, Edit, Write, Bash]")
        agent(repo, "b.md", "name: comma-builder\ndescription: Implements things.\ntools: Read, Edit, Write, Bash")
        agent(repo, "c.md", "name: block-builder\ndescription: Implements things.\ntools:\n  - Read\n  - Edit\n  - Write\n  - Bash")
        rc, out, st = scan(repo, base)
        check("R15 three tool syntaxes, three workers",
              sorted(st["worker"]["candidates"]) == ["block-builder", "comma-builder", "flow-builder"],
              st["worker"]["candidates"])

        # R16
        repo, base = os.path.join(tmp, "r16"), os.path.join(tmp, "r16-run")
        os.makedirs(repo)
        standard(repo)
        rc, out, st = scan(repo, base)
        rc, o = resolve(base, "spec-gate")
        check("R16 no gate keyword -> spec-gate skipped", rc == 1 and o.startswith("NONE"), (rc, o))
        agent(repo, "analyst.md", """
name: domain-analyst
description: Answers what the product should do from the business rules. The mandatory gate for business-logic changes, returning APPROVE or REJECT.
tools: [Read, Grep]""")
        scan(repo, base)
        check("R16 a gate role fills spec-gate", resolve(base, "spec-gate")[1] == "domain-analyst\tauto")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # D: the instructions carry the script, not just the script existing
    def text(*p):
        return io.open(os.path.join(ROOT, *p), encoding="utf-8").read()
    chain = text("skills", "chain", "SKILL.md")
    step00 = chain[chain.index("### 00 — route"):chain.index("### 01 — analyse")]
    check("D1 step 00 scans the roster", "agents.py\" scan" in step00)
    check("D1 and prints it to the chat, verbatim", "into the chat, verbatim" in step00)
    check("D1 and says it is not a gate", "Not a gate, and not governed by `--confirm`" in step00)
    check("D1 and prints it again at the end", "agents.py report" in step00)
    for sk in ("analyze-feat", "feat-req-specs", "rca", "bug-fix-specs", "escalation-ladder"):
        check("D2 %s routes business questions through the slot" % sk,
              "--slot resolver-business" in text("skills", sk, "SKILL.md"))
    check("D3 step 05 picks the worker by the brief's paths", "--slot worker --paths" in chain)
    check("D3 and the reviewer by its slot", "--slot reviewer" in chain)
    check("D4 the guard is never replaced", "replace `ktkit:minimal-diff-guard`" in chain)

    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
