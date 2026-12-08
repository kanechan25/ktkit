#!/usr/bin/env python3
"""`route.py run` does for a group's Codex lines what the lead did in six commands, and rules each one.

A `codex` stub on PATH stands in for the real one; what it does is read from the brief it is sent
(`STUB:edit <file>`, `STUB:nochange`, `STUB:quota`, `STUB:badreply`).

  RR1  two read-only lines run in one command: each registered, recorded and ruled; both stand
  RR2  a writer that edits its file stands, and `vcs` is UPHELD; a writer that changes nothing reruns on Claude
  RR3  a quota refusal reruns that line on Claude; a line past the batch waits for the next plan; a rerun on
       the same plan after the refusal runs nothing
  RR4  a line with no brief is not run; a line already ruled is not run twice
  RR5  a plan with no codex line answers NO-CODEX-LINES (exit 2)
  RR6  a reply outside the contract reruns on Claude with the task's own Claude cell
  RR7  `after`: a writer runs only once the lead accepted the one it waits for (a passing attempt or
       `status: done`), never on a bare Codex verdict; never hangs on a line that did not run
  RR8  only the group's latest plan runs: a task the new plan found done is not called again
  RR9  an answer file left by an earlier call is never taken as this call's
  RR10 a call past --timeout is stopped and reruns on Claude
  RR11 a worker that commits is a `violation`, whatever it replied
  RR12 a brief the role refuses registers nothing: fixed, it runs under the same key
  RR13 a lead's item marked done or dropped is never dispatched; a plan with nothing left leaves run nothing
       to run, even when an older plan had Codex lines
  RR14 a writer that replies FAILED is `failed`, not a result that stands
  RR15 an item's own `after` reaches the plan; a dependency that ended in a violation is not finished
  RR16 a call past --timeout is stopped with every process it started
  RR17 a group emptied and planned again runs none of its older lines
  RR18 a session `/ktkit:quota-handoff` holds (triggered or paused): `plan` winds every line down and `run`
       launches nothing it planned before the hold

Run:  python3 skills/chain/tests/test_route_run.py
"""
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROUTE = os.path.join(ROOT, "scripts", "route.py")
DROP = ("KTKIT_BALANCE", "KTKIT_PROFILE", "KTKIT_ENGINE", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE",
        "CLAUDE_PLUGIN_OPTION_MODEL_ENGINE")
failures = []
# These checks exercise the cell table: orchestrate is `off` by default since 8.2.0, so they pin `tier`.
os.environ["KTKIT_ORCHESTRATE"] = "tier"

STUB = r'''#!/usr/bin/env python3
import json, os, sys

args = sys.argv[1:]
out = args[args.index("-o") + 1]
repo = args[args.index("-C") + 1]
brief = sys.stdin.read()
print(json.dumps({"type": "thread.started", "thread_id": "t-stub"}))
if "STUB:sleep" in brief:
    import time
    time.sleep(30)
if "STUB:orphan" in brief:
    import subprocess
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3); open(%r, 'w').write('late')"
                      % os.path.join(repo, "late.txt")])
    import time
    time.sleep(30)
if "STUB:silent" in brief:
    sys.exit(0)
if "STUB:quota" in brief:
    sys.stderr.write("ERROR: You've hit your usage limit\n")
    sys.exit(1)
task = brief.split("task: ", 1)[1].split(" ", 1)[0]
if "STUB:badreply" in brief:
    open(out, "w").write("I looked around and it seems fine.\n")
elif "STUB:commit" in brief:
    import subprocess
    open(os.path.join(repo, "a.txt"), "a").write("committed\n")
    subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "w"])
    open(out, "w").write("DONE: %s \u2014 files: a.txt \u2014 verify: PASS\n" % task)
elif "STUB:edit " in brief:
    name = brief.split("STUB:edit ", 1)[1].split()[0]
    open(os.path.join(repo, name), "a").write("changed\n")
    open(out, "w").write("DONE: %s — files: %s — verify: PASS\n" % (task, name))
elif "STUB:failed" in brief:
    open(os.path.join(repo, "a.txt"), "a").write("half\n")
    open(out, "w").write("FAILED: %s \u2014 verify: false \u2014 exit 1\n" % task)
elif "STUB:nochange" in brief:
    open(out, "w").write("DONE: %s — files: none — verify: PASS\n" % task)
else:
    open(out, "w").write("EXTERNAL: the value lives in a vault — the answer depends on it because no file "
                         "of the repository holds it\n")
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 2}}))
'''

WORKER = """files: {f}
interfaces: none
acceptance: the line is appended
test: none -- a stub task
verify: true
STUB:{mode}
"""


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


class Fixture(object):
    def __init__(self, tmp):
        self.tmp = tmp
        self.bindir = os.path.join(tmp, "bin")
        os.makedirs(self.bindir)
        stub = os.path.join(self.bindir, "codex")
        io.open(stub, "w").write(STUB)
        os.chmod(stub, os.stat(stub).st_mode | stat.S_IEXEC)
        self.repo = os.path.join(tmp, "repo")
        os.makedirs(self.repo)
        for name in ("a.txt", "b.txt"):
            io.open(os.path.join(self.repo, name), "w").write("x\n")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "init")
        self.env = {k: v for k, v in os.environ.items() if k not in DROP}
        self.env.update(PATH=self.bindir + os.pathsep + self.env.get("PATH", ""),
                        CLAUDE_CONFIG_DIR=os.path.join(tmp, "config"), CODEX_HOME=os.path.join(tmp, "codex-home"),
                        KTKIT_QUOTA_STATE_DIR=os.path.join(tmp, "quota-state"), CLAUDE_CODE_SESSION_ID="rr-session")
        self.env.pop("CLAUDE_PID", None)

    def git(self, *args):
        subprocess.run(["git", "-C", self.repo] + list(args), check=True, capture_output=True)

    def route(self, *args):
        p = subprocess.run([sys.executable, ROUTE] + list(args), capture_output=True, text=True, env=self.env,
                           stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr

    def plan(self, base, engine="codex"):
        readings = os.path.join(base, "readings.json")
        rc, out, err = self.route("plan", "--base", base, "--group", "g1", "--tasks", os.path.join(base, "tasks.yml"),
                                  "--readings", readings, "--codex-callable", "yes", "--engine", engine,
                                  "--repo", self.repo, "--data", os.path.join(base, "nodata"))
        return {json.loads(l)["task"]: json.loads(l) for l in out.splitlines() if l.startswith("{")}

    def write_tasks(self, base, tasks):
        lines = []
        for tid, fields in tasks:
            lines.append("%s:" % tid)
            lines += ["  %s: %s" % kv for kv in fields.items() if kv[0] != "attempts"]
            if fields.get("attempts"):
                lines.append("  attempts:")
                lines += ["    - %s" % x for x in fields["attempts"]]
            else:
                lines.append("  attempts: []")
        io.open(os.path.join(base, "tasks.yml"), "w").write("\n".join(lines) + "\n")

    def run_dir(self, name, tasks, briefs, engine="codex"):
        base = os.path.join(self.tmp, name)
        os.makedirs(os.path.join(base, "briefs"))
        self.write_tasks(base, tasks)
        for tid, text in briefs.items():
            io.open(os.path.join(base, "briefs", tid + ".md"), "w").write(text)
        readings = os.path.join(base, "readings.json")
        io.open(readings, "w").write(json.dumps({"claude": {"state": "OK", "percent": 40},
                                                 "codex": {"state": "OK", "percent": 5}}))
        rc, out, err = self.route("plan", "--base", base, "--group", "g1", "--tasks", os.path.join(base, "tasks.yml"),
                                  "--readings", readings, "--codex-callable", "yes", "--engine", engine,
                                  "--repo", self.repo, "--data", os.path.join(base, "nodata"))
        plan = {json.loads(l)["task"]: json.loads(l) for l in out.splitlines() if l.startswith("{")}
        return base, plan, rc, out + err

    def run(self, base, *extra):
        rc, out, err = self.route("run", "--base", base, "--group", "g1", "--briefs", os.path.join(base, "briefs"),
                                  "--tasks", os.path.join(base, "tasks.yml"), "--repo", self.repo,
                                  "--data", os.path.join(base, "nodata"), *extra)
        return rc, {json.loads(l)["task"]: json.loads(l) for l in out.splitlines() if l.startswith("{")}, out + err


def rows(base, kind):
    path = os.path.join(base, "route.jsonl")
    return [json.loads(l) for l in io.open(path) if json.loads(l).get("kind") == kind] if os.path.isfile(path) else []


def cost_rows(base):
    path = os.path.join(base, "cost.jsonl")
    return [json.loads(l) for l in io.open(path) if l.strip()] if os.path.isfile(path) else []


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="route-run-"))
    try:
        fx = Fixture(tmp)
        look = {"action": "A02", "parallel_group": "g1"}
        # RR1
        base, plan, rc, text = fx.run_dir("rr1", [("Q1", look), ("Q2", look)],
                                          {"Q1": "Where is the token kept?\n", "Q2": "Where is the secret kept?\n"})
        check("RR1 plan sends both lookups to codex", rc == 0 and all(p.get("engine") == "codex" for p in plan.values()),
              text)
        rc, res, text = fx.run(base)
        check("RR1 both lines stand", rc == 0 and [res[t].get("outcome") for t in ("Q1", "Q2")] == ["stands", "stands"],
              text)
        check("RR1 each line ruled once in route.jsonl", sorted(r["task"] for r in rows(base, "fallback")) == ["Q1", "Q2"])
        reg = [r for r in cost_rows(base) if r.get("engine") == "codex"]
        check("RR1 each call registered and recorded", sorted({r.get("key") for r in reg}) == ["Q1-a1", "Q2-a1"],
              json.dumps(cost_rows(base))[:600] + " " + str(os.listdir(base)))
        check("RR1 the composed brief is kept", os.path.isfile(os.path.join(base, "codex-Q1-a1.brief.md")))

        # RR2
        w = {"action": "A08", "parallel_group": "g1", "level": "junior", "tier": "R1"}
        base, plan, rc, text = fx.run_dir("rr2", [("W1", dict(w, files="a.txt")), ("W2", dict(w, files="b.txt"))],
                                          {"W1": WORKER.format(f="a.txt", mode="edit a.txt"),
                                           "W2": WORKER.format(f="b.txt", mode="nochange")})
        check("RR2 plan sends both writers to codex", all(p.get("engine") == "codex" for p in plan.values()), text)
        rc, res, text = fx.run(base)
        check("RR2 the editing writer stands", res.get("W1", {}).get("outcome") == "stands", text)
        check("RR2 its vcs check is UPHELD", res.get("W1", {}).get("vcs", "").startswith("UPHELD"), text)
        check("RR2 a writer that changed nothing reruns on Claude",
              res.get("W2", {}).get("outcome") == "claude"
              and res["W2"]["verdict"].get("reason") == "no diff", text)
        fx.git("checkout", "--", ".")

        # RR3
        base, plan, rc, text = fx.run_dir("rr3", [("Q1", look), ("Q2", look)],
                                          {"Q1": "STUB:quota\n", "Q2": "Where is it?\n"})
        rc, res, text = fx.run(base, "--parallel", "1")
        q1, q2 = res.get("Q1", {}), res.get("Q2", {})
        check("RR3 the refused line reruns on Claude for quota",
              (q1.get("verdict") or {}).get("reason") == "quota" and q1.get("outcome") == "claude", text)
        check("RR3 a line past the batch waits for the next plan",
              q2.get("outcome") == "not-run" and "past the batch" in q2.get("reason", ""), text)
        rc, res, text = fx.run(base, "--only", "Q2")
        check("RR3 the same plan after a quota refusal runs nothing",
              res.get("Q2", {}).get("outcome") == "not-run" and "refused a call for quota" in res["Q2"].get("reason", ""),
              text)

        # RR4
        base, plan, rc, text = fx.run_dir("rr4", [("Q1", look), ("Q2", look)], {"Q1": "Where is it?\n"})
        rc, res, text = fx.run(base)
        check("RR4 no brief -> not run", res.get("Q2", {}).get("outcome") == "not-run"
              and "no brief" in res["Q2"].get("reason", ""), text)
        rc, res, text = fx.run(base, "--only", "Q1")
        check("RR4 a ruled line is never run twice", res.get("Q1", {}).get("outcome") == "already-run", text)

        # RR5
        base, plan, rc, text = fx.run_dir("rr5", [("Q1", look)], {"Q1": "x\n"}, engine="claude")
        rc, res, text = fx.run(base)
        check("RR5 no codex line -> NO-CODEX-LINES, exit 2", rc == 2 and "NO-CODEX-LINES" in text, text)

        # RR6
        base, plan, rc, text = fx.run_dir("rr6", [("Q1", look)], {"Q1": "STUB:badreply\n"})
        rc, res, text = fx.run(base)
        v = res.get("Q1", {}).get("verdict") or {}
        check("RR6 a reply outside the contract reruns on Claude with its own cell",
              res.get("Q1", {}).get("outcome") == "claude" and v.get("claude_cell") == "junior.find", text)
        # RR7
        same = dict(w, files="a.txt")
        base, plan, rc, text = fx.run_dir("rr7a", [("W1", same), ("W2", same)],
                                          {"W1": WORKER.format(f="a.txt", mode="edit a.txt"),
                                           "W2": WORKER.format(f="a.txt", mode="edit a.txt")})
        check("RR7 the plan orders the second writer after the first", plan.get("W2", {}).get("after") == ["W1"], text)
        rc, res, text = fx.run(base)
        check("RR7 the second writer waits while the first is not accepted, though it stood",
              res.get("W1", {}).get("outcome") == "stands" and res.get("W2", {}).get("outcome") == "not-run"
              and "not accepted" in res["W2"].get("reason", ""), text)
        fx.write_tasks(base, [("W1", dict(same, attempts=["{n: 1, cell: junior, profile: 1, verdict: pass, "
                                                         "engine: codex}"])), ("W2", same)])
        rc, res, text = fx.run(base, "--only", "W2")
        check("RR7 once the lead records a pass, the second writer runs", res.get("W2", {}).get("outcome") == "stands",
              text)
        fx.git("checkout", "--", ".")
        base, plan, rc, text = fx.run_dir("rr7b", [("W1", same), ("W2", same)],
                                          {"W2": WORKER.format(f="a.txt", mode="edit a.txt")})
        rc, res, text = fx.run(base)
        check("RR7 a writer whose predecessor did not run is not run, and nothing hangs",
              res.get("W2", {}).get("outcome") == "not-run" and "W1" in res["W2"].get("reason", ""), text)
        base, plan, rc, text = fx.run_dir("rr7c", [("W1", same), ("W2", same)],
                                          {"W1": WORKER.format(f="a.txt", mode="nochange"),
                                           "W2": WORKER.format(f="a.txt", mode="edit a.txt")})
        rc, res, text = fx.run(base)
        check("RR7 a writer whose predecessor did not stand is not run",
              res.get("W1", {}).get("outcome") == "claude" and res.get("W2", {}).get("outcome") == "not-run"
              and "not accepted" in res["W2"].get("reason", ""), text)
        fx.git("checkout", "--", ".")

        # RR8
        base, plan, rc, text = fx.run_dir("rr8", [("Q1", look), ("Q2", look)], {"Q1": "x?\n", "Q2": "y?\n"})
        fx.write_tasks(base, [("Q1", dict(look, attempts=["{n: 1, cell: junior.find, profile: 1, verdict: pass, "
                                                          "engine: codex}"])), ("Q2", look)])
        plan2 = fx.plan(base)
        rc, res, text = fx.run(base)
        check("RR8 only the latest plan runs: the task it found done is not called",
              "Q1" not in res and res.get("Q2", {}).get("outcome") == "stands", (plan2, text))

        # RR9
        base, plan, rc, text = fx.run_dir("rr9", [("Q1", look)], {"Q1": "STUB:silent\n"})
        io.open(os.path.join(base, "codex-Q1-a1.last"), "w").write(
            "EXTERNAL: old \u2014 the answer depends on it because it is old\n")
        rc, res, text = fx.run(base)
        check("RR9 an old answer file is not this call's answer", res.get("Q1", {}).get("outcome") == "claude"
              and (res["Q1"].get("verdict") or {}).get("reason") == "no reply", text)

        # RR10
        base, plan, rc, text = fx.run_dir("rr10", [("Q1", look)], {"Q1": "STUB:sleep\n"})
        t0 = time.time()
        rc, res, text = fx.run(base, "--timeout", "2")
        check("RR10 a call past --timeout is stopped and reruns on Claude",
              res.get("Q1", {}).get("exit") == 124 and res["Q1"].get("outcome") == "claude" and time.time() - t0 < 25,
              text)

        # RR11
        base, plan, rc, text = fx.run_dir("rr11", [("W1", dict(w, files="a.txt"))],
                                          {"W1": WORKER.format(f="a.txt", mode="commit")})
        rc, res, text = fx.run(base)
        check("RR11 a worker that commits is a violation", res.get("W1", {}).get("outcome") == "violation"
              and res["W1"].get("vcs", "").startswith("VIOLATION"), text)
        fx.git("reset", "-q", "--hard", "HEAD~1")

        # RR12
        base, plan, rc, text = fx.run_dir("rr12", [("W1", dict(w, files="a.txt"))],
                                          {"W1": "files: a.txt\nSTUB:edit a.txt\n"})
        rc, res, text = fx.run(base)
        check("RR12 a brief missing a slot is not run", res.get("W1", {}).get("outcome") == "not-run"
              and "MISSING-SLOT" in res["W1"].get("reason", ""), text)
        io.open(os.path.join(base, "briefs", "W1.md"), "w").write(WORKER.format(f="a.txt", mode="edit a.txt"))
        rc, res, text = fx.run(base)
        check("RR12 fixed, it runs under the same key", res.get("W1", {}).get("outcome") == "stands", text)
        fx.git("checkout", "--", ".")
        # RR13
        base, plan, rc, text = fx.run_dir("rr13", [("Q1", look), ("Q2", look)], {"Q1": "x?\n", "Q2": "y?\n"})
        fx.write_tasks(base, [("Q1", dict(look, status="done")), ("Q2", dict(look, status="dropped", why="moot"))])
        plan2 = fx.plan(base)
        check("RR13 done and dropped items are not dispatched",
              plan2.get("Q1", {}).get("engine") == "done" and plan2.get("Q2", {}).get("engine") == "done", plan2)
        rc, res, text = fx.run(base)
        check("RR13 a plan with nothing left runs nothing, though an older plan had Codex lines",
              rc == 2 and "NO-CODEX-LINES" in text and not res, text)

        # RR14
        base, plan, rc, text = fx.run_dir("rr14", [("W1", dict(w, files="a.txt"))],
                                          {"W1": WORKER.format(f="a.txt", mode="failed")})
        rc, res, text = fx.run(base)
        check("RR14 a writer that replies FAILED is failed", res.get("W1", {}).get("outcome") == "failed", text)
        fx.git("checkout", "--", ".")

        # RR15
        base, plan, rc, text = fx.run_dir("rr15", [("W1", dict(w, files="a.txt"))],
                                          {"W1": WORKER.format(f="a.txt", mode="commit")})
        rc, res, text = fx.run(base)
        fx.git("reset", "-q", "--hard", "HEAD~1")
        tasks = [("W1", dict(w, files="a.txt")),
                 ("W2", dict(w, files="b.txt", parallel_group="g1", after="W1"))]
        fx.write_tasks(base, tasks)
        io.open(os.path.join(base, "briefs", "W2.md"), "w").write(WORKER.format(f="b.txt", mode="edit b.txt"))
        plan2 = fx.plan(base)
        check("RR15 an item's own after reaches the plan", plan2.get("W2", {}).get("after") == ["W1"], plan2)
        rc, res, text = fx.run(base)
        check("RR15 a dependency that ended in a violation is not finished",
              res.get("W2", {}).get("outcome") == "not-run" and "W1" in res["W2"].get("reason", ""), text)
        fx.git("checkout", "--", ".")
        # RR16
        base, plan, rc, text = fx.run_dir("rr16", [("Q1", look)], {"Q1": "STUB:orphan\n"})
        rc, res, text = fx.run(base, "--timeout", "1")
        time.sleep(4)
        check("RR16 a timed-out call's children are stopped with it", res.get("Q1", {}).get("exit") == 124
              and not os.path.exists(os.path.join(fx.repo, "late.txt")), text)

        # RR17
        base, plan, rc, text = fx.run_dir("rr17", [("Q1", look)], {"Q1": "x?\n"})
        fx.write_tasks(base, [("Q9", dict(look, parallel_group="g2"))])
        fx.plan(base)
        rc, res, text = fx.run(base)
        check("RR17 a group emptied and planned again runs none of its older lines",
              rc == 2 and "NO-CODEX-LINES" in text and not res, text)

        # RR18
        base, plan, rc, text = fx.run_dir("rr18", [("Q1", look)], {"Q1": "Where is it?\n"})
        os.makedirs(fx.env["KTKIT_QUOTA_STATE_DIR"], exist_ok=True)
        io.open(os.path.join(fx.env["KTKIT_QUOTA_STATE_DIR"], "session-rr-session.json"), "w").write(
            json.dumps({"session_id": "rr-session", "status": "triggered", "threshold": 80.0}))
        rc, res, text = fx.run(base)
        check("RR18 a line planned before the hold is not launched",
              res.get("Q1", {}).get("outcome") == "not-run" and "quota-handoff" in res["Q1"].get("reason", "")
              and not rows(base, "fallback"), text)
        plan2 = fx.plan(base)
        check("RR18 planned while held, every line winds down",
              plan2.get("Q1", {}).get("engine") == "wind-down" and "quota-handoff" in plan2["Q1"].get("reason", ""),
              plan2)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
