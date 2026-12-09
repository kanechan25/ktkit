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
  U1   no project agents: a user agent in ~/.claude/agents fills the slot it fits
  U2   a strong match one scope out beats a weak match close by
  U3   between equals, the project agent wins over the user agent
  U4   a user agent with undeclared tools is reported, never used
  U5   user agents are reported one line per skip code, every agent named, not one warning row each
  U6   a project agent shadows a user agent of the same name, and that is said
  U7   project agents are read from the working directory up to the root; the nearest wins
  U8   `scopes: project` in the map file keeps user agents out
  U9   CLAUDE_CONFIG_DIR pointing elsewhere skips the user scope, and says why
  U10  a map may name another plugin's agent only if its file exists
  U11  match: at most three usable agents, filtered by what the task needs
  U12  the new slots: translator needs Write, critic must not write
  U13  resolve --json carries scope, model and effort; --record appends the decision
  U14  a rescan reports a changed user agent
  U15  an agent 6.9.0 placed in an old role keeps it, whatever words of a new role it uses
  U16  disallowedTools removes a tool; a memory scope can write, so it never holds a read-only slot
  U17  a map naming an agent for a writing slot is refused when its declared tools lack the slot's
  U18  another plugin's agent: refused when that plugin is disabled; a malformed registry does not crash
  U19  `scopes: user` still lets a project agent shadow the user agent of the same name
  U20  match: scans the git root of cwd by default, keeps at most three, takes a roleless agent that fits
       the task, drops one with nothing in common with it
  U21  a tie outside a chain: descriptions printed, --choose records the lead's choice, --record needs --key
  U22  pick --key records the lead's choice in a chain
  U23  every new slot resolves: bulk-editor, conflict-resolver, pr-writer
  U24  a long S3 line and a malformed worker map are reported, not a crash
  U25  a non-worker slot given --paths prefers the agent whose description names them
  P1   the session rules carry the Agent protocol in four lines, and the command it prints runs
  PH1  no map: `phase` is general-purpose, said nowhere in the chat, and phase-NN resolves to it
  PH2  `phase` is never matched automatically, even by a business role with every tool
  PH3  a map gives `phase` to a project agent: it resolves, and is used rather than reported S2
  PH4  a map gives `phase` to an agent lacking Agent: M2, and the phase falls back to general-purpose
  PH5  a `phase-NN` key overrides `phase` for that phase only; an unknown phase key is refused
  PH6  --off: the phase runs general-purpose
  PH7  a run whose agents.json predates the phase slot resumes with general-purpose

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


HOME = tempfile.mkdtemp(prefix="agents-home-")


def run(*args, stdin=None, home=None, env=None, cwd=None):
    """Run agents.py with a private HOME, so the user's own ~/.claude/agents never votes."""
    e = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    e["HOME"] = home or HOME
    e.update(env or {})
    p = subprocess.run([sys.executable, SCRIPT] + list(args), input=stdin,
                       capture_output=True, text=True, env=e, cwd=cwd)
    return p.returncode, p.stdout


def agent(repo, fname, front, body="You do the work.\n"):
    d = os.path.join(repo, ".claude", "agents")
    os.makedirs(d, exist_ok=True)
    with io.open(os.path.join(d, fname), "w", encoding="utf-8") as fh:
        fh.write("---\n%s\n---\n\n%s" % (front.strip(), body))


def uagent(home, fname, front, body="You do the work.\n"):
    d = os.path.join(home, ".claude", "agents")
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

        # U1 / U4 / U5 / U13
        home = os.path.join(tmp, "home-u1")
        repo, base = os.path.join(tmp, "u1"), os.path.join(tmp, "u1-run")
        os.makedirs(repo)
        uagent(home, "rev.md", """
name: global-reviewer
description: Reviews a finished change and reports findings with a severity.
tools: [Read, Grep, Glob]
model: opus
effort: high""")
        uagent(home, "loose.md", "name: loose-global\ndescription: Reviews changes.")
        uagent(home, "design.md", "name: brand-guardian\ndescription: Keeps the brand voice consistent.\ntools: [Read]")
        rc, out = run("scan", "--repo", repo, "--base", base, home=home)
        st = json.load(io.open(os.path.join(base, "agents.json"), encoding="utf-8"))
        rc, o = run("resolve", "--base", base, "--slot", "reviewer", home=home)
        check("U1 a user agent fills the reviewer slot", o.strip() == "global-reviewer\tauto", o)
        check("U1 recorded with its scope", st["slots"]["reviewer"].get("scope") == "user", st["slots"]["reviewer"])
        s1 = [l for l in st["info"] if "vì S1" in l]
        check("U4 S1 user agent reported, grouped by code, never used",
              len(s1) == 1 and "loose-global (reviewer)" in s1[0] and st["slots"]["reviewer"]["agent"] == "global-reviewer", st["info"])
        check("U5 user skips are one info line per code, not a warning row each", "brand-guardian" in out
              and not any(w.get("scope") == "user" for w in st["warnings"]), out)
        rc, o = run("resolve", "--base", base, "--slot", "reviewer", "--json", "--record", "--key", "T01-a1", home=home)
        info = json.loads(o) if rc == 0 else {}
        check("U13 --json carries scope, model, effort",
              (info.get("scope"), info.get("model"), info.get("effort")) == ("user", "opus", "high"), o)
        rec = io.open(os.path.join(base, "agents-resolved.jsonl"), encoding="utf-8").read().splitlines()
        check("U13 --record appends one line with the key",
              len(rec) == 1 and json.loads(rec[0])["key"] == "T01-a1" and json.loads(rec[0])["agent"] == "global-reviewer", rec)

        # U14
        with io.open(os.path.join(home, ".claude", "agents", "rev.md"), "a") as fh:
            fh.write("Also check the tests.\n")
        rc, out = run("scan", "--repo", repo, "--base", base, home=home)
        check("U14 rescan names the changed user agent", "changed global-reviewer" in out, out)

        # U2 / U3 / U6
        home = os.path.join(tmp, "home-u2")
        repo, base = os.path.join(tmp, "u2"), os.path.join(tmp, "u2-run")
        os.makedirs(repo)
        agent(repo, "near.md", "name: code-reviewer-lite\ndescription: Looks at changes.\ntools: [Read]")
        uagent(home, "far.md", "name: careful-auditor\ndescription: Reviews a finished change line by line and audits it.\ntools: [Read, Grep]")
        uagent(home, "dup.md", "name: code-reviewer-lite\ndescription: Reviews everything.\ntools: [Read]")
        rc, out = run("scan", "--repo", repo, "--base", base, home=home)
        rc, o = run("resolve", "--base", base, "--slot", "reviewer", home=home)
        check("U2 strong user beats weak project", o.strip() == "careful-auditor\tauto", o)
        check("U6 the shadowed user agent is said", "code-reviewer-lite" in out and "bị che" in out, out)
        agent(repo, "near2.md", "name: project-auditor\ndescription: Reviews a finished change and audits it.\ntools: [Read]")
        run("scan", "--repo", repo, "--base", base, home=home)
        rc, o = run("resolve", "--base", base, "--slot", "reviewer", home=home)
        check("U3 between equals the project agent wins", o.strip() == "project-auditor\tauto", o)

        # U7
        repo, base = os.path.join(tmp, "u7"), os.path.join(tmp, "u7-run")
        sub = os.path.join(repo, "services", "api")
        os.makedirs(sub)
        agent(repo, "root.md", "name: builder\ndescription: Implements anything.\ntools: [Read, Edit, Write, Bash]")
        agent(sub, "near.md", "name: builder\ndescription: Implements the API under services/api.\ntools: [Read, Edit, Write, Bash]")
        rc, out = run("scan", "--repo", repo, "--base", base, "--cwd", sub)
        st = json.load(io.open(os.path.join(base, "agents.json"), encoding="utf-8"))
        b = [a for a in st["agents"] if a["name"] == "builder"]
        check("U7 one builder, the nearer file", len(b) == 1 and b[0]["file"].startswith("services/api/"), b)
        check("U7 the farther duplicate is said", "bị che" in out, out)

        # U8 / U9
        home = os.path.join(tmp, "home-u8")
        repo, base = os.path.join(tmp, "u8"), os.path.join(tmp, "u8-run")
        os.makedirs(repo)
        uagent(home, "rev.md", "name: global-reviewer\ndescription: Reviews a finished change.\ntools: [Read]")
        mp = os.path.join(repo, ".claude", "claude", "chain", "agents.map.yml")
        os.makedirs(os.path.dirname(mp))
        io.open(mp, "w").write("scopes: project\n")
        rc, out = run("scan", "--repo", repo, "--base", base, home=home)
        rc, o = run("resolve", "--base", base, "--slot", "reviewer", home=home)
        check("U8 scopes: project keeps user agents out", o.strip().endswith("\tdefault"), o)
        check("U8 and says so", "scopes: project" in out, out)
        os.remove(mp)
        rc, out = run("scan", "--repo", repo, "--base", base, home=home, env={"CLAUDE_CONFIG_DIR": os.path.join(tmp, "elsewhere")})
        rc, o = run("resolve", "--base", base, "--slot", "reviewer", home=home)
        check("U9 CLAUDE_CONFIG_DIR elsewhere skips the user scope", o.strip().endswith("\tdefault"), o)
        check("U9 and says why", "CLAUDE_CONFIG_DIR" in out, out)

        # U10
        repo, base = os.path.join(tmp, "u10"), os.path.join(tmp, "u10-run")
        os.makedirs(os.path.join(repo, ".claude", "claude", "chain"))
        io.open(os.path.join(repo, ".claude", "claude", "chain", "agents.map.yml"), "w").write(
            "reviewer: ktkit:minimal-diff-guard\ncritic: otherplug:nobody\n")
        rc, out = run("scan", "--repo", repo, "--base", base)
        st = json.load(io.open(os.path.join(base, "agents.json"), encoding="utf-8"))
        check("U10 a plugin agent whose file exists is used", st["slots"]["reviewer"]["agent"] == "ktkit:minimal-diff-guard"
              and st["slots"]["reviewer"]["source"] == "map", st["slots"]["reviewer"])
        check("U10 one that does not exist is refused (M1)",
              any(w["code"] == "M1" and w["agent"] == "otherplug:nobody" for w in st["warnings"]), st["warnings"])

        # U11 / U12
        repo, base = os.path.join(tmp, "u11"), os.path.join(tmp, "u11-run")
        os.makedirs(repo)
        standard(repo)
        agent(repo, "tr.md", "name: doc-translator\ndescription: Translates a document into Japanese.\ntools: [Read, Write]")
        agent(repo, "cr.md", "name: plan-critic\ndescription: Writes the strongest counter-argument against a plan.\ntools: [Read, Grep]")
        agent(repo, "cr2.md", "name: noisy-critic\ndescription: Writes the strongest counter-argument against a plan.\ntools: [Read, Edit, Write]")
        rc, out = run("scan", "--repo", repo, "--base", base)
        rc, o = run("resolve", "--base", base, "--slot", "translator")
        check("U12 translator slot filled by a Write agent", o.strip() == "doc-translator\tauto", o)
        rc, o = run("resolve", "--base", base, "--slot", "critic")
        check("U12 critic slot filled by the read-only one", o.strip() == "plan-critic\tauto", o)
        check("U12 a writing critic is refused", "noisy-critic" in out, out)
        rc, o = run("match", "--base", base, "--task", "fix the order total rounding", "--paths",
                    "services/api/orders.py", "--needs", "write")
        lines = [l for l in o.splitlines() if l.strip()]
        check("U11 match returns the covering worker first", rc == 0 and lines and lines[0].startswith("api-builder\t"), o)
        check("U11 at most three", len(lines) <= 3, o)
        rc, o = run("match", "--base", base, "--task", "review the auth change", "--needs", "read")
        check("U11 a read task gets no writing agent", rc == 0 and all("builder" not in l for l in o.splitlines()), o)

        # U15
        repo, base = os.path.join(tmp, "u15"), os.path.join(tmp, "u15-run")
        os.makedirs(repo)
        agent(repo, "lr.md", "name: localization-reviewer\ndescription: Reviews localization. Audits translations for locale consistency. Corrects translations and compares translation memory.\ntools: [Read]")
        run("scan", "--repo", repo, "--base", base)
        rc, o = run("resolve", "--base", base, "--slot", "reviewer")
        check("U15 an old-role agent keeps its 6.9.0 role", o.strip() == "localization-reviewer\tauto", o)

        # U16
        repo, base = os.path.join(tmp, "u16"), os.path.join(tmp, "u16-run")
        os.makedirs(repo)
        agent(repo, "w.md", "name: denied-builder\ndescription: Implements a change under services/api.\ntools: [Read, Edit, Write, Bash]\ndisallowedTools: Write")
        agent(repo, "c.md", "name: memo-critic\ndescription: Writes the strongest counter-argument against a plan.\ntools: [Read]\nmemory: project")
        rc, out = run("scan", "--repo", repo, "--base", base)
        st = json.load(io.open(os.path.join(base, "agents.json"), encoding="utf-8"))
        check("U16 a disallowed Write takes the worker out", "denied-builder" not in st["worker"]["candidates"], st["worker"])
        check("U16 a memory scope never holds a read-only slot", st["slots"]["critic"]["agent"] != "memo-critic", st["slots"]["critic"])

        # U17
        repo, base = os.path.join(tmp, "u17"), os.path.join(tmp, "u17-run")
        os.makedirs(os.path.join(repo, ".claude", "claude", "chain"))
        agent(repo, "e.md", "name: edit-only\ndescription: Edits files.\ntools: [Read, Edit]")
        io.open(os.path.join(repo, ".claude", "claude", "chain", "agents.map.yml"), "w").write(
            "translator: edit-only\nworker:\n  src/: edit-only\n")
        rc, out = run("scan", "--repo", repo, "--base", base)
        st = json.load(io.open(os.path.join(base, "agents.json"), encoding="utf-8"))
        m2 = sorted(w["slot"] for w in st["warnings"] if w["code"] == "M2" and w["agent"] == "edit-only")
        check("U17 a map lacking the slot's tools is refused", m2 == ["translator", "worker"], st["warnings"])

        # U18
        home = os.path.join(tmp, "home-u18")
        inst = os.path.join(home, ".claude", "plugins", "acme-install")
        os.makedirs(os.path.join(inst, "agents"))
        io.open(os.path.join(inst, "agents", "crit.md"), "w").write(
            "---\nname: crit\ndescription: Writes the counter-argument.\ntools: [Read]\n---\nbody\n")
        io.open(os.path.join(home, ".claude", "plugins", "installed_plugins.json"), "w").write(
            json.dumps({"plugins": {"acme@market": [{"installPath": inst}]}}))
        repo, base = os.path.join(tmp, "u18"), os.path.join(tmp, "u18-run")
        os.makedirs(os.path.join(repo, ".claude", "claude", "chain"))
        io.open(os.path.join(repo, ".claude", "claude", "chain", "agents.map.yml"), "w").write("critic: acme:crit\n")
        run("scan", "--repo", repo, "--base", base, home=home)
        st = json.load(io.open(os.path.join(base, "agents.json"), encoding="utf-8"))
        check("U18 an enabled plugin's agent is used", st["slots"]["critic"].get("agent") == "acme:crit", st["slots"]["critic"])
        io.open(os.path.join(home, ".claude", "settings.json"), "w").write(json.dumps({"enabledPlugins": {"acme@market": False}}))
        run("scan", "--repo", repo, "--base", base, home=home)
        st = json.load(io.open(os.path.join(base, "agents.json"), encoding="utf-8"))
        check("U18 a disabled plugin's agent is refused (M1)", st["slots"]["critic"].get("agent") != "acme:crit"
              and any(w["code"] == "M1" for w in st["warnings"]), st["slots"]["critic"])
        io.open(os.path.join(home, ".claude", "plugins", "installed_plugins.json"), "w").write("[]")
        rc, out = run("scan", "--repo", repo, "--base", base, home=home)
        check("U18 a malformed registry does not crash", rc == 0 and "Traceback" not in out, out)

        # U19
        home = os.path.join(tmp, "home-u19")
        repo, base = os.path.join(tmp, "u19"), os.path.join(tmp, "u19-run")
        os.makedirs(os.path.join(repo, ".claude", "claude", "chain"))
        agent(repo, "s.md", "name: same-reviewer\ndescription: Reviews a finished change.\ntools: [Read]")
        uagent(home, "s.md", "name: same-reviewer\ndescription: Reviews everything globally.\ntools: [Read]")
        io.open(os.path.join(repo, ".claude", "claude", "chain", "agents.map.yml"), "w").write("scopes: user\n")
        rc, out = run("scan", "--repo", repo, "--base", base, home=home)
        st = json.load(io.open(os.path.join(base, "agents.json"), encoding="utf-8"))
        check("U19 scopes: user still respects the project's shadow", st["slots"]["reviewer"].get("agent") != "same-reviewer"
              and "bị che" in out, (st["slots"]["reviewer"], out))

        # U20
        repo = os.path.join(tmp, "u20")
        os.makedirs(os.path.join(repo, ".git"))
        for i in range(5):
            agent(repo, "b%d.md" % i, "name: builder-%d\ndescription: Implements release registries code.\ntools: [Read, Edit, Write, Bash]" % i)
        agent(repo, "h.md", "name: helper\ndescription: Maintains release registries.\ntools: [Read, Edit, Write, Bash]")
        agent(repo, "x.md", "name: painter\ndescription: Paints pictures.\ntools: [Read, Edit, Write, Bash]")
        rc, o = run("match", "--task", "Maintain release registries", "--needs", "write", cwd=repo)
        lines = [l for l in o.splitlines() if l.strip()]
        check("U20 match scans the git root of cwd", rc == 0 and lines, o)
        check("U20 at most three", len(lines) == 3, o)
        check("U20 a roleless agent that fits is offered", any(l.startswith("helper\t") for l in lines), o)
        check("U20 an unrelated agent is not", not any(l.startswith("painter\t") for l in lines), o)

        # U21 / U22
        repo = os.path.join(tmp, "u21")
        os.makedirs(os.path.join(repo, ".git"))
        agent(repo, "c1.md", "name: critic-one\ndescription: Writes the counter-argument against a plan.\ntools: [Read]")
        agent(repo, "c2.md", "name: critic-two\ndescription: Writes the counter-argument against a ruling.\ntools: [Read]")
        rc, o = run("resolve", "--slot", "critic", "--repo", repo)
        check("U21 a tie prints each candidate's description", rc == 3 and "critic-one" in o and "against a plan" in o, o)
        rc, o = run("resolve", "--slot", "critic", "--repo", repo, "--record")
        check("U21 --record without --key is refused", rc == 2 and "NO-KEY" in o, o)
        rc, o = run("resolve", "--slot", "critic", "--repo", repo, "--record", "--key", "R1", "--choose", "critic-two")
        rec = os.path.join(repo, ".claude", "claude", "agents-resolved.jsonl")
        last = json.loads(io.open(rec).read().splitlines()[-1]) if os.path.isfile(rec) else {}
        check("U21 --choose records the lead's choice for the key", rc == 0 and (last.get("key"), last.get("agent"), last.get("source"))
              == ("R1", "critic-two", "lead"), (o, last))
        base = os.path.join(tmp, "u22-run")
        run("scan", "--repo", repo, "--base", base)
        rc, o = run("pick", "--base", base, "--slot", "critic", "--agent", "critic-one", "--reason", "plan", "--key", "R2")
        last = json.loads(io.open(os.path.join(base, "agents-resolved.jsonl")).read().splitlines()[-1])
        check("U22 pick --key records the choice", (last["key"], last["agent"], last["source"]) == ("R2", "critic-one", "lead"), last)

        # U23
        repo, base = os.path.join(tmp, "u23"), os.path.join(tmp, "u23-run")
        os.makedirs(repo)
        agent(repo, "bk.md", "name: bulk-renamer\ndescription: Applies a bulk codemod across many files.\ntools: [Read, Edit, Write, Bash]")
        agent(repo, "mc.md", "name: merger\ndescription: Resolves merge conflicts hunk by hunk.\ntools: [Read, Edit, Write]")
        agent(repo, "pw.md", "name: pr-writer\ndescription: Drafts pull request descriptions from commit bodies.\ntools: [Read, Grep]")
        run("scan", "--repo", repo, "--base", base)
        for slot, want in (("bulk-editor", "bulk-renamer"), ("conflict-resolver", "merger"), ("pr-writer", "pr-writer")):
            rc, o = run("resolve", "--base", base, "--slot", slot)
            check("U23 %s resolves" % slot, o.strip() == "%s\tauto" % want, o)

        # U24
        repo, base = os.path.join(tmp, "u24"), os.path.join(tmp, "u24-run")
        os.makedirs(os.path.join(repo, ".claude", "claude", "chain"))
        agent(repo, "l.md", "name: long-builder\ndescription: Implements a change.\ntools: [Read, Edit, Write, Bash]",
              "x" * 200 + " then git push origin HEAD\n")
        io.open(os.path.join(repo, ".claude", "claude", "chain", "agents.map.yml"), "w").write("worker: long-builder\n")
        rc, out = run("scan", "--repo", repo, "--base", base)
        st = json.load(io.open(os.path.join(base, "agents.json"), encoding="utf-8"))
        codes = {(w["agent"], w["code"]) for w in st["warnings"]}
        check("U24 a long S3 line is reported", rc == 0 and ("long-builder", "S3") in codes, (rc, out[-300:]))
        check("U24 a scalar worker map is reported (M3)", any(c == "M3" for _a, c in codes), codes)

        # U25
        repo, base = os.path.join(tmp, "u25"), os.path.join(tmp, "u25-run")
        os.makedirs(repo)
        agent(repo, "g.md", "name: guides-reviewer\ndescription: Reviews changes under guides/ for tone.\ntools: [Read]")
        agent(repo, "a.md", "name: api-reviewer\ndescription: Reviews changes under services/api/.\ntools: [Read]")
        run("scan", "--repo", repo, "--base", base)
        rc, o = run("resolve", "--base", base, "--slot", "reviewer", "--paths", "guides/setup.md")
        check("U25 --paths picks the reviewer that names them", o.strip() == "guides-reviewer\tauto", o)

        # P1
        hook = subprocess.run([sys.executable, os.path.join(ROOT, "hooks", "session-rules.py")],
                              capture_output=True, text=True).stdout
        block = hook[hook.index("[ktkit] Agent protocol"):] if "[ktkit] Agent protocol" in hook else ""
        block = block.split("\n\n")[0].strip()
        lines = block.splitlines()
        check("P1 the session rules carry the Agent protocol", "agents.py" in block and "resolve" in block, hook[-600:])
        check("P1 in four lines", len(lines) == 4, lines)
        cmd = lines[1].strip().split(" resolve ")[0] if len(lines) > 1 else ""
        p = subprocess.run(cmd + " resolve --slot pr-writer --repo " + os.path.join(tmp, "u23"), shell=True,
                           capture_output=True, text=True, env=dict(os.environ, HOME=HOME))
        check("P1 the printed command runs", p.returncode == 0 and p.stdout.strip() == "pr-writer\tauto", (cmd, p.stdout, p.stderr))

        # PH1 / PH2: no map -- the phase is never matched, and nothing new reaches the chat
        repo, base = os.path.join(tmp, "ph1"), os.path.join(tmp, "ph1-run")
        os.makedirs(repo)
        standard(repo)
        agent(repo, "ba.md", """
name: business-analyst
description: Business analyst. Analyses the requirements and the acceptance criteria, writes the analysis and the spec.
tools: [Read, Grep, Glob, Edit, Write, Bash, Skill, Agent]""")
        rc, out, st = scan(repo, base)
        check("PH1 phase defaults to general-purpose",
              st["slots"]["phase"] == {"agent": "general-purpose", "source": "default"}, st["slots"].get("phase"))
        check("PH1 the chat says nothing about the phase", "phase" not in out, out)
        for k in ("phase", "phase-01", "phase-07"):
            check("PH1 resolve %s" % k, resolve(base, k)[1] == "general-purpose\tdefault", resolve(base, k))
        check("PH2 a business role with every tool is not matched to phase",
              st["slots"]["phase"]["agent"] == "general-purpose" and "business-analyst" not in
              [st["slots"][k].get("agent") for k in st["slots"] if k.startswith("phase")], st["slots"])

        # PH3 / PH4 / PH5: the map decides
        repo, base = os.path.join(tmp, "ph3"), os.path.join(tmp, "ph3-run")
        os.makedirs(repo)
        agent(repo, "pa.md", """
name: proj-analyst
description: Analyses an issue with the project's sources of truth.
tools: [Read, Grep, Glob, Edit, Write, Bash, Skill, Task]""")
        agent(repo, "planner.md", """
name: proj-planner
description: Plans a decided change.
tools: [Read, Grep, Glob, Edit, Write, Bash, Skill, Agent]""")
        agent(repo, "thin.md", """
name: thin-writer
description: Writes a file.
tools: [Read, Edit, Write, Bash, Skill]""")
        mp = os.path.join(tmp, "ph3.map.yml")
        io.open(mp, "w").write("phase: proj-analyst\nphase-04: proj-planner\nphase-07: thin-writer\nphase-99: proj-planner\n")
        rc, out, st = scan(repo, base, "--map", mp)
        check("PH3 the step-00 chat names the phase agent", "phase → proj-analyst (map" in out
              and "phase-04 → proj-planner (map" in out, out)
        check("PH3 resolve phase-01 -> the map's agent", resolve(base, "phase-01")[1] == "proj-analyst\tmap",
              resolve(base, "phase-01"))
        check("PH3 an agent declaring `Task` has the Agent tool", st["slots"]["phase"].get("source") == "map", st["slots"])
        pa = next(a for a in st["agents"] if a["name"] == "proj-analyst")
        check("PH3 the mapped agent is used, not S2", pa["skipped"] is None, pa["skipped"])
        check("PH3 and is not reported", not any(w["agent"] == "proj-analyst" for w in st["warnings"]), st["warnings"])
        check("PH3 agents.md names it", "| phase | `proj-analyst` | map" in io.open(os.path.join(base, "agents.md")).read())
        check("PH5 phase-04 has its own agent", resolve(base, "phase-04")[1] == "proj-planner\tmap", resolve(base, "phase-04"))
        check("PH5 phase-03 falls back to phase", resolve(base, "phase-03")[1] == "proj-analyst\tmap", resolve(base, "phase-03"))
        mcodes = [(w["code"], w["agent"], w["slot"]) for w in st["warnings"]]
        check("PH4 a phase agent lacking Agent is M2", ("M2", "thin-writer", "phase-07") in mcodes, mcodes)
        check("PH4 and that phase falls back to phase", resolve(base, "phase-07")[1] == "proj-analyst\tmap",
              resolve(base, "phase-07"))
        rc, o = run("resolve", "--base", base, "--slot", "phase-99")
        check("PH5 an unknown phase key is refused", rc == 2 and "UNKNOWN-SLOT" in o, o)
        io.open(mp, "w").write("phase: thin-writer\n")
        rc, out, st = scan(repo, base, "--map", mp)
        check("PH4 M2 on phase -> general-purpose", resolve(base, "phase-01")[1] == "general-purpose\tdefault"
              and any(w["code"] == "M2" and w["slot"] == "phase" for w in st["warnings"]), (st["warnings"], resolve(base, "phase-01")))

        # PH7: a run started before the phase slot existed (agents.json without it) resumes on the default
        old = os.path.join(tmp, "ph7-run")
        os.makedirs(old)
        st_old = dict(st)
        st_old["slots"] = {k: v for k, v in st["slots"].items() if not k.startswith("phase")}
        io.open(os.path.join(old, "agents.json"), "w").write(json.dumps(st_old))
        check("PH7 an old agents.json resolves phase-01 to general-purpose",
              resolve(old, "phase-01")[1] == "general-purpose\tdefault", resolve(old, "phase-01"))

        # PH6
        rc, out, st = scan(repo, os.path.join(tmp, "ph6-run"), "--off")
        check("PH6 --off: phase is general-purpose", resolve(os.path.join(tmp, "ph6-run"), "phase-03")[1] == "general-purpose\toff")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # D: the instructions carry the script, not just the script existing
    def text(*p):
        return io.open(os.path.join(ROOT, *p), encoding="utf-8").read()
    chain = text("skills", "chain", "SKILL.md")
    step00 = chain[chain.index("### 00 — route"):chain.index("### 01 — analyse")]
    check("D1 step 00 scans the roster", "agents.py\" scan" in step00)
    check("D1 and prints it to the chat, verbatim", "into the chat, verbatim" in step00)
    check("D1 and says it is not a gate", "Not a gate**: it is posted" in step00)
    check("D1 and prints it again at the end", "agents.py report" in step00)
    for sk in ("analyze-feat", "feat-req-specs", "rca", "bug-fix-specs", "escalation-ladder"):
        check("D2 %s routes business questions through the slot" % sk,
              "--slot resolver-business" in text("skills", sk, "SKILL.md"))
    check("D3 step 05 picks the worker by the brief's paths", "--slot worker --paths" in chain)
    check("D3 and the reviewer by its slot", "--slot reviewer" in chain)
    check("D4 the guard is never replaced", "replace `ktkit:minimal-diff-guard`" in chain)
    check("D5 a phase dispatches the agent its slot resolves", "resolve --base <chain-dir> --slot phase-<NN>`" in chain
          and "--agent-type <phase agent>" in chain and "The phase agent is `general-purpose`" in chain
          and "--agent-type general-purpose --cell senior --slot phase" not in chain)

    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
