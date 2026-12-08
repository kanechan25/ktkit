#!/usr/bin/env python3
"""`/ktkit:lead`'s list: `lead.py` makes the run, holds the rules, prints the matrix; the router reads the list.

  L1  `init` makes <repo>/.claude/claude/lead/<stamp>-<slug>/ with briefs/, prompt.md and a todo.yml template
  L2  `check` passes a well-formed list and names its groups
  L3  `check` refuses: a ruling below senior, a level on A02/A03/A25, a small item left for hand-off, an item
      needing the conversation left for hand-off, an unknown action, a dependency on a later group, a duplicate
      id, a dropped item with no why
  L4  `route.py plan --tasks todo.yml`: rulings and inline items stay with the lead; a large A25 goes to Codex as
      `analyst`, read-only, on the codex `middle` cell; with Codex out it goes to Claude on `middle.find`
  L5  `matrix` prints one row per item with the plan's engine, and "not planned" before a plan
  L6  the analyst contract: SUMMARY, FINDING lines with a citation, the closing line counting them; BLOCKED reruns
      on Claude through `fallback`

Run:  python3 skills/lead/tests/test_lead.py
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
LEAD = os.path.join(ROOT, "scripts", "lead.py")
ROUTE = os.path.join(ROOT, "scripts", "route.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import route  # noqa: E402

# These checks exercise the cell table: orchestrate is `off` by default since 8.2.0, so they pin `tier`.
os.environ["KTKIT_ORCHESTRATE"] = "tier"

DROP = ("KTKIT_PROFILE", "KTKIT_ENGINE", "KTKIT_BALANCE", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE",
        "CLAUDE_PLUGIN_OPTION_MODEL_ENGINE")
failures = []

GOOD = """T1:
  what: Restate the symptom and what fixed means
  action: A04
  level: senior
  needs: conversation
  size: small
  mode: inline
  parallel_group: g0
  status: todo
  attempts: []
T2:
  what: Read the API log around the first 500 and list what precedes it
  action: A25
  needs: files
  files: logs/api.log
  size: large
  parallel_group: g1
  status: todo
  attempts: []
T3:
  what: Find where the export handler is registered
  action: A02
  needs: files
  size: small
  mode: inline
  parallel_group: g1
  status: todo
  attempts: []
T4:
  what: Name the cause and its falsifier
  action: A05
  level: senior
  needs: conversation
  size: small
  parallel_group: g2
  after: T2
  status: todo
  attempts: []
"""


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def env(tmp):
    e = {k: v for k, v in os.environ.items() if k not in DROP}
    e["CLAUDE_CONFIG_DIR"] = os.path.join(tmp, "config")
    return e


def py(tmp, script, *args):
    p = subprocess.run([sys.executable, script] + list(args), capture_output=True, text=True, env=env(tmp),
                       stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout + p.stderr


def lint(tmp, text):
    d = tempfile.mkdtemp(dir=tmp)
    io.open(os.path.join(d, "todo.yml"), "w").write(text)
    return py(tmp, LEAD, "check", d)


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="lead-"))
    try:
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)
        # L1
        rc, out = py(tmp, LEAD, "init", "--repo", repo, "--task", "Find out why the export API returns 500!")
        run = out.strip().splitlines()[-1] if out.strip() else ""
        check("L1 init makes the run directory under .claude/claude/lead",
              rc == 0 and run.startswith(os.path.join(repo, ".claude", "claude", "lead") + os.sep)
              and run.endswith("-find-out-why-the-export-api-returns-500"), out)
        check("L1 with briefs/, prompt.md and a todo.yml template",
              os.path.isdir(os.path.join(run, "briefs")) and "500" in io.open(os.path.join(run, "prompt.md")).read()
              and os.path.isfile(os.path.join(run, "todo.yml")), os.listdir(run) if os.path.isdir(run) else run)
        rc, out = py(tmp, LEAD, "check", run)
        check("L1 an empty list is refused", rc == 1 and "EMPTY" in out, out)

        # L2
        rc, out = lint(tmp, GOOD)
        check("L2 a well-formed list passes and names its groups",
              rc == 0 and out.startswith("OK  orchestrate tier · 4 items in 3 groups: g0 (T1), g1 (T2, T3), g2 (T4)"), out)

        # L3
        bad = {
            "a ruling below senior": GOOD.replace("  action: A05\n  level: senior", "  action: A05\n  level: middle"),
            "a level on A25": GOOD.replace("  action: A25\n", "  action: A25\n  level: middle\n"),
            "a small item left for hand-off": GOOD.replace("  size: small\n  mode: inline\n  parallel_group: g1",
                                                           "  size: small\n  parallel_group: g1"),
            "an item needing the conversation left for hand-off": GOOD.replace(
                "  needs: files\n  files: logs/api.log", "  needs: conversation\n  files: logs/api.log"),
            "an unknown action": GOOD.replace("action: A25", "action: A99"),
            "a dependency on a later group": GOOD.replace("  parallel_group: g1\n  status: todo\n  attempts: []\nT3",
                                                          "  parallel_group: g1\n  after: T4\n  status: todo\n"
                                                          "  attempts: []\nT3"),
            "a duplicate id": GOOD + "T4:\n  what: again\n  action: A04\n  level: senior\n  size: small\n"
                                     "  parallel_group: g3\n  status: todo\n  attempts: []\n",
            "a cell set by hand": GOOD.replace("  action: A25\n", "  action: A25\n  cell: junior\n"),
            "a writer without files": GOOD + "T5:\n  what: fix it\n  action: A08\n  level: junior\n  needs: files\n"
                                             "  size: large\n  parallel_group: g3\n  status: todo\n  attempts: []\n",
            "an A09 with no A08 to pair with": GOOD + "T5:\n  what: red test\n  action: A09\n  level: junior\n"
                                                      "  files: t.py\n  needs: files\n  size: large\n"
                                                      "  parallel_group: g3\n  status: todo\n  attempts: []\n",
            "a missing needs": GOOD.replace("  needs: files\n  files: logs/api.log", "  files: logs/api.log"),
            "an id with a space": GOOD.replace("T3:", "T 3:"),
            "a line that is neither item nor field": GOOD.replace("  status: todo\n  attempts: []\nT3",
                                                                  "  status: todo\n  attempts: []\nnot a field\nT3"),
            "a small item held on claude but not inline": GOOD.replace("  size: small\n  mode: inline\n  parallel_group: g1",
                                                                         "  size: small\n  engine: claude\n  parallel_group: g1"),
            "a dropped item with no why": GOOD.replace("  action: A05\n  level: senior\n  needs: conversation\n"
                                                       "  size: small\n  parallel_group: g2\n  after: T2\n"
                                                       "  status: todo",
                                                       "  action: A05\n  level: senior\n  needs: conversation\n"
                                                       "  size: small\n  parallel_group: g2\n  after: T2\n"
                                                       "  status: dropped"),
        }
        for name, text in sorted(bad.items()):
            assert text != GOOD, name
            rc, out = lint(tmp, text)
            check("L3 check refuses %s" % name, rc == 1 and "PROBLEM" in out, out)

        # L4
        io.open(os.path.join(run, "todo.yml"), "w").write(GOOD)
        readings = os.path.join(tmp, "readings.json")
        io.open(readings, "w").write(json.dumps({"claude": {"state": "OK", "percent": 40},
                                                 "codex": {"state": "OK", "percent": 5}}))

        def plan(group, reading):
            io.open(readings, "w").write(json.dumps(reading))
            rc, out = py(tmp, ROUTE, "plan", "--base", run, "--group", group, "--tasks", os.path.join(run, "todo.yml"),
                         "--readings", readings, "--codex-callable", "yes", "--repo", repo, "--data",
                         os.path.join(tmp, "nodata"), "--engine", "auto")
            return {json.loads(l)["task"]: json.loads(l) for l in out.splitlines() if l.startswith("{")}, out

        rows, out = plan("g0", {"claude": {"state": "OK", "percent": 40}, "codex": {"state": "OK", "percent": 5}})
        check("L4 a ruling held inline stays with the lead", rows.get("T1", {}).get("engine") == "inline", out)
        rows, out = plan("g1", {"claude": {"state": "OK", "percent": 40}, "codex": {"state": "OK", "percent": 5}})
        t2 = rows.get("T2", {})
        check("L4 a large A25 goes to Codex as analyst, read-only, on the codex middle cell",
              t2.get("engine") == "codex" and t2.get("role") == "analyst" and t2.get("sandbox") == "read-only"
              and t2.get("cell") == "middle" and t2.get("claude_cell") == "middle.find", out)
        check("L4 a small lookup marked inline stays with the lead", rows.get("T3", {}).get("engine") == "inline", out)
        rows, out = plan("g1", {"claude": {"state": "OK", "percent": 40},
                                "codex": {"state": "OK", "percent": 99}})
        check("L4 with Codex out the A25 runs on Claude's middle.find",
              rows.get("T2", {}).get("engine") == "claude" and rows["T2"].get("cell") == "middle.find", out)
        rows, out = plan("g2", {"claude": {"state": "OK", "percent": 40}, "codex": {"state": "OK", "percent": 5}})
        check("L4 the cause (A05) stays on Claude", rows.get("T4", {}).get("engine") == "claude"
              and rows["T4"].get("cell") == "senior", out)

        # L5
        rc, out = py(tmp, LEAD, "matrix", run)
        lines = [l for l in out.splitlines() if l.startswith("| T")]
        check("L5 matrix: one row per item, with the plan's engine", rc == 0 and len(lines) == 4
              and "| inline |" in lines[0] and "claude" in lines[1] and "senior" in lines[3], out)
        fresh = tempfile.mkdtemp(dir=tmp)
        io.open(os.path.join(fresh, "todo.yml"), "w").write(GOOD)
        rc, out = py(tmp, LEAD, "matrix", fresh)
        check("L5 before any plan every row says not planned", out.count("not planned") == 4, out)

        # L6
        good = ("SUMMARY: the 500s start after the deploy\nFINDING: first 500 at 10:02 — logs/api.log:120\n"
                "ANALYST: DONE — rows: 1\n")
        check("L6 a cited synthesis passes the analyst contract", route.check("analyst", good))
        check("L6 a finding without a citation fails", not route.check(
            "analyst", "FINDING: the deploy broke it\nANALYST: DONE — rows: 1"))
        reply = os.path.join(tmp, "blocked.last")
        io.open(reply, "w").write("ANALYST: BLOCKED — missing: logs/api.log — the file is not in the repo\n")
        rc, out = py(tmp, ROUTE, "fallback", "--base", run, "--task", "T2", "--exit", "0", "--role", "analyst",
                     "--reply-file", reply)
        v = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
        check("L6 a blocked analyst reruns on Claude", v.get("engine") == "claude"
              and "analyst blocked" in v.get("reason", ""), out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
