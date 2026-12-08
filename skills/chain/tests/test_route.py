#!/usr/bin/env python3
"""`route.py plan` sends work to Claude or Codex by the class of the action, the agent ladder and the quota,
and never sends a `pin` action to Codex.

  T1   the class table covers A01-A25, and references/models.md "Classes" says the same as route.py
  T2   no `pin` action goes to Codex, in any mode, under any reading
  T3   mode `claude` routes everything to Claude; Codex not callable or `out` -> Claude with the reason
  T4   the agent ladder comes first: a map agent stays on Claude; a strong match stays on Claude in mode codex;
       a weak match follows the class
  T5   a retry keeps its engine; a raise to `senior` is Claude; a raise keeps the engine unless it went tight
  T6   files: Codex writers with disjoint files run in parallel; overlapping files wait for each other
  T7   Claude `out` -> wind down before any dispatch; Claude SKIP is read as ok, with a note
  T8   ĐP §6.3 with two reading pairs: both ok and close -> the previous group's engine (else claude);
       Claude tight, Codex ok -> Codex; both tight -> the lower side, a tie -> claude; strong agent stays on
       Claude when both are tight
  T9   Codex unknown: at most one probe (share first, lowest tier), the rest wait; the second plan picks no
       other probe and sends the unresolved work to Claude
  T10  12.6: a strong agent, Claude tight, Codex ok, first attempt -> Codex with the agent as role file
  T11  fallback: a refused model or a failed call reruns on claude; a read-only verdict with no diff stands
  T12  vcs: a commit after the run's starting HEAD is a VIOLATION; none is UPHELD
  T13  the engine switch: flag > env > repo > user > install > claude; `models.py engine` keeps profile and rev
  T19  the brief names `$ktkit-<role>` only for a current L2 copy of a contract with nothing to fill in; else L0
  T20  an empty or broken readings file plans as no reading, never a traceback
  T18  the X7 review's findings: extension-less paths, explicit cells, missing or bad replies, lead commits
  T17  cross (G15): both ĐP §13 review rows, second eye trigger, critic only when irreversible, A24 off unless
       --challenge, mode claude and Codex not callable keep judgements on Claude
  T16  transport o: off unless asked, parallel writers, waves of four, x when Orca is unreachable, recorded by key
  T15  the G11+G12 audit: independent pin list, engine pin vs overrides, unreadable switch, A03/A02 spill, inline, held
       task, raise keeps codex, probe role file, profile rerun, wind-down, --decision, quota fallback, PAUSED, ordering,
       tie, odd fields
  T21  audit G13-G17: A09 with its A08, stale probes, passed tasks, one spelling per file, bad attempts, skipped
       judgements, author conflicts, `test: none` reasons, fallback inputs, the quota lock
  T29 pace (8.2.0): the side further behind an even spend takes the work; --balance percent keeps 8.1.0
  T28 no callable Codex: quota unread, all Claude; a reset Claude window never decides
  T27 identity locks, own agent file, A19 out of the auto spill rule, BLOCKED and stream quota fallbacks
  T26 wave routing: a docs-review/spec-recon reader may go to Codex read-only with its agent file; judges never
  T23 the A09 pairing never overrides mode claude, a lead hold, Codex out, a pin or the senior cell; mate must be A08
  T22  the routing table: one row per task's last plan; review findings by the reviewed attempt's engine
  T14  every decision is recorded in route.jsonl, and cost.md reports routing per engine

Run:  python3 skills/chain/tests/test_route.py
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import route  # noqa: E402

# These checks exercise the cell table: orchestrate is `off` by default since 8.2.0, so they pin `tier`.
os.environ["KTKIT_ORCHESTRATE"] = "tier"

ROUTE = os.path.join(ROOT, "scripts", "route.py")
MODELS = os.path.join(ROOT, "scripts", "models.py")
COST = os.path.join(ROOT, "scripts", "cost_log.py")
DROP = ("KTKIT_BALANCE", "KTKIT_PROFILE", "KTKIT_ENGINE", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE",
        "CLAUDE_PLUGIN_OPTION_MODEL_ENGINE")
ISOLATED_CONFIG = tempfile.mkdtemp(prefix="ktkit-config-")
failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def env(**extra):
    e = {k: v for k, v in os.environ.items() if k not in DROP}
    e["CLAUDE_CONFIG_DIR"] = ISOLATED_CONFIG
    e.update(extra)
    return e


def run(script, *args, **kw):
    p = subprocess.run([sys.executable, script] + list(args), capture_output=True, text=True, env=env(**kw),
                       stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout, p.stderr


def reading(cpct, xpct, cstate="OK", xstate="OK", reached=None):
    return {"claude": {"state": cstate, "percent": cpct}, "codex": {"state": xstate, "percent": xpct, "reached": reached}}


class Run(object):
    def __init__(self, tmp, name, tasks):
        self.base = os.path.join(tmp, name)
        self.repo = os.path.join(tmp, name + "-repo")
        os.makedirs(self.base)
        os.makedirs(self.repo)
        lines = []
        for tid, fields in tasks:
            lines.append("%s:" % tid)
            for k, v in fields.items():
                if k == "attempts":
                    lines.append("  attempts:")
                    for a in v:
                        lines.append("    - {%s}" % ", ".join("%s: %s" % kv for kv in a.items()))
                else:
                    lines.append("  %s: %s" % (k, v))
        io.open(os.path.join(self.base, "execution.yml"), "w").write("\n".join(lines) + "\n")
        self.n = 0

    def plan(self, snap, *extra, group="g1", engine="codex", callable_="yes", **kw):
        self.n += 1
        path = os.path.join(self.base, "readings-%d.json" % self.n)
        io.open(path, "w").write(json.dumps(snap))
        args = ["plan", "--base", self.base, "--group", group, "--readings", path, "--codex-callable", callable_,
                "--repo", self.repo, "--data", os.path.join(self.base, "nodata")]
        if engine:
            args += ["--engine", engine]
        rc, out, err = run(ROUTE, *(args + list(extra)), **kw)
        rows = [json.loads(l) for l in out.splitlines() if l.startswith("{")]
        return {r["task"]: r for r in rows}, rc, out + err


def W(group="g1", **kw):
    d = {"parallel_group": group, "level": "junior", "tier": "R1", "action": "A08"}
    d.update(kw)
    return d


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="route-"))
    try:
        # T1
        codes = ["A%02d" % i for i in range(1, 26)]
        check("T1 every action has a class", sorted(route.CLASSES) == codes, sorted(route.CLASSES))
        md = io.open(os.path.join(ROOT, "references", "models.md"), encoding="utf-8").read()
        sec = md[md.index("## Classes"):]
        sec = sec[:sec.index("\n## ", 3)] if "\n## " in sec[3:] else sec
        doc = dict(re.findall(r"^\| (A\d\d) \| [^|]+\| `(\w+)` \|", sec, re.M))
        check("T1 references/models.md lists the same class for each action", doc == route.CLASSES,
              {k: (doc.get(k), v) for k, v in route.CLASSES.items() if doc.get(k) != v})

        # T2
        pins = [a for a, c in route.CLASSES.items() if c == "pin"]
        r = Run(tmp, "pins", [("P%s" % a, W(action=a)) for a in pins])
        leaked = []
        for mode in ("codex", "auto"):
            for snap in (reading(90, 5), reading(10, 5), reading(80, 80), reading(None, 5, "SKIP")):
                rows, _rc, _o = r.plan(snap, engine=mode)
                leaked += [(mode, t) for t, row in rows.items() if row.get("engine") == "codex"]
        check("T2 no pin action goes to Codex", not leaked and len(pins) >= 10, leaked)

        # T3
        r = Run(tmp, "modes", [("T01", W())])
        rows, _rc, out = r.plan(reading(90, 5), engine="claude")
        check("T3 mode claude routes to Claude", rows["T01"]["engine"] == "claude" and rows["T01"]["reason"] == "mode claude", out)
        rows, _rc, out = r.plan(reading(90, 5), callable_="no")
        check("T3 Codex not callable -> Claude, saying why", rows["T01"]["engine"] == "claude"
              and "not callable" in rows["T01"]["reason"], out)
        rows, _rc, out = r.plan(reading(90, 5, reached="primary"))
        check("T3 Codex out -> Claude", rows["T01"]["engine"] == "claude" and "rate limit" in rows["T01"]["reason"], out)

        # T4
        r = Run(tmp, "ladder", [("T01", W(agent="api-builder", agent_source="map")),
                                ("T02", W(agent="api-builder", agent_source="auto", agent_strength="strong")),
                                ("T03", W(agent="api-builder", agent_source="auto", agent_strength="weak")),
                                ("T04", W())])
        rows, _rc, out = r.plan(reading(20, 5))
        check("T4 a map agent stays on Claude", rows["T01"]["engine"] == "claude" and rows["T01"]["agent"] == "api-builder", out)
        check("T4 a strong match stays on Claude in mode codex", rows["T02"]["engine"] == "claude", out)
        check("T4 a weak match follows the class", rows["T03"]["engine"] == "codex", out)
        check("T4 a Codex row names the role and the command", rows["T04"].get("role") == "worker"
              and rows["T04"]["argv"][:2] == ["codex", "exec"] and "workspace-write" in rows["T04"]["argv"], out)

        # T5
        r = Run(tmp, "sticky", [
            ("T01", W(attempts=[{"n": 1, "cell": "junior", "profile": 1, "verdict": "gate-fail", "engine": "codex"}])),
            ("T02", W(attempts=[{"n": 1, "cell": "junior", "profile": 1, "verdict": "gate-fail", "engine": "claude"}])),
            ("T03", W(level="middle", attempts=[
                {"n": 1, "cell": "middle.write", "profile": 1, "verdict": "gate-fail", "engine": "codex"},
                {"n": 2, "cell": "middle.write", "profile": 1, "verdict": "guard-violation", "engine": "codex"}])),
            ("T04", W(attempts=[
                {"n": 1, "cell": "junior", "profile": 1, "verdict": "gate-fail", "engine": "codex"},
                {"n": 2, "cell": "junior", "profile": 1, "verdict": "gate-fail", "engine": "codex"}]))])
        rows, _rc, out = r.plan(reading(20, 85))
        check("T5 a retry on Codex stays on Codex even when Codex is tight", rows["T01"]["engine"] == "codex", out)
        check("T5 a retry on Claude stays on Claude", rows["T02"]["engine"] == "claude", out)
        check("T5 a raise to senior is Claude", rows["T03"]["cell"] == "senior" and rows["T03"]["engine"] == "claude", out)
        check("T5 a raise whose engine went tight is decided again", rows["T04"]["cell"] in ("middle", "middle.write")
              and rows["T04"]["engine"] == "claude", out)
        rows, _rc, out = r.plan(reading(20, 5))
        check("T5 a raise keeps Codex while it is ok", rows["T04"]["engine"] == "codex" and rows["T04"]["cell"] == "middle", out)

        # T6
        r = Run(tmp, "files", [("T01", W(files="src/a.py")), ("T02", W(files="src/b.py")), ("T03", W(files="src/a.py,src/c.py"))])
        rows, _rc, out = r.plan(reading(20, 5))
        check("T6 disjoint writers run in parallel", rows["T01"].get("parallel") and rows["T02"].get("parallel"), out)
        check("T6 an overlapping writer waits", rows["T03"].get("after") == ["T01"], out)

        # T7
        r = Run(tmp, "out", [("T01", W())])
        rows, _rc, out = r.plan(reading(97, 5))
        check("T7 Claude out -> wind down first", rows["T01"]["engine"] == "wind-down", out)
        rows, _rc, out = r.plan(reading(None, 5, cstate="SKIP"), engine="auto")
        check("T7 Claude SKIP is read as ok, with a note", rows["T01"]["claude_state"] == "ok"
              and any("treated as ok" in n for n in rows["T01"]["notes"]), out)

        # T8
        r = Run(tmp, "table", [("T01", W()), ("T02", W(agent="api-builder", agent_source="auto", agent_strength="strong"))])
        rows, _rc, out = r.plan(reading(30, 25), engine="auto")
        check("T8 both ok and close, no previous group -> claude", rows["T01"]["engine"] == "claude", out)
        rows, _rc, out = r.plan(reading(75, 20), engine="auto")
        check("T8 Claude tight, Codex ok -> Codex", rows["T01"]["engine"] == "codex", out)
        rows, _rc, out = r.plan(reading(85, 75), engine="auto")
        check("T8 both tight -> the lower side", rows["T01"]["engine"] == "codex", out)
        check("T8 both tight -> a strong agent stays on Claude", rows["T02"]["engine"] == "claude", out)
        rows, _rc, out = r.plan(reading(80, 80), engine="auto")
        check("T8 both tight and equal -> claude", rows["T01"]["engine"] == "claude", out)
        r2 = Run(tmp, "margin", [("T01", W()), ("T05", W(group="g2"))])
        r2.plan(reading(75, 20), engine="auto")                          # g1 goes to Codex
        rows, _rc, out = r2.plan(reading(30, 25), group="g2", engine="auto")
        check("T8 both ok within the margin -> the previous group's engine", rows["T05"]["engine"] == "codex", out)
        rows, _rc, out = r2.plan(reading(10, 40), group="g2", engine="auto")
        check("T8 both ok, beyond the margin -> the lower side", rows["T05"]["engine"] == "claude", out)

        # T9
        r = Run(tmp, "probe", [("T01", W(tier="R2")), ("T02", W(tier="R1")), ("T03", W(action="A19")),
                               ("T04", W(action="A04"))])
        rows, _rc, out = r.plan(reading(75, None, xstate="SKIP"), engine="auto")
        probes = [t for t, row in rows.items() if row.get("probe")]
        check("T9 one probe, the share task of the lowest tier", probes == ["T02"], out)
        check("T9 the rest of the group waits for it, pin work included",
              all(rows[t]["engine"] == "hold" for t in ("T01", "T03", "T04")), out)
        rows, _rc, out = r.plan(reading(75, None, xstate="SKIP"), engine="auto")
        check("T9 a probe that has not run yet is the probe again, and the rest still wait",
              rows["T02"].get("probe") and rows["T01"]["engine"] == "hold", out)
        ex = os.path.join(r.base, "execution.yml")
        lines = io.open(ex).read().replace("T02:\n", "T02:\n  attempts:\n    - {n: 1, cell: junior, profile: 1, verdict: gate-fail, engine: codex}\n", 1)
        io.open(ex, "w").write(lines)
        rows, _rc, out = r.plan(reading(75, None, xstate="SKIP"), engine="auto")
        check("T9 once the probe ran, the group is planned with no second probe; its task retries on Codex",
              not any(row.get("probe") for row in rows.values()) and rows["T01"]["engine"] == "claude"
              and rows["T02"]["engine"] == "codex" and rows["T04"]["engine"] == "claude", out)

        # T10
        r = Run(tmp, "bypass", [("T01", W(agent="api-builder", agent_source="auto", agent_strength="strong",
                                         agent_file=".claude/agents/api-builder.md"))])
        os.makedirs(os.path.join(r.repo, ".claude", "agents"))
        io.open(os.path.join(r.repo, ".claude", "agents", "api-builder.md"), "w").write("---\nname: api-builder\n---\n")
        rows, _rc, out = r.plan(reading(75, 20), engine="auto")
        check("T10 a strong agent goes to Codex with its file as the role file when Claude is tight",
              rows["T01"]["engine"] == "codex" and rows["T01"].get("agent_bypassed") == "api-builder"
              and rows["T01"].get("role_file") == ".claude/agents/api-builder.md", out)

        # T11
        check("T11 a refused model reruns on claude", (route.fallback(1, "error: model gpt-6.2-terra not supported") or {}).get("reason") == "model refused")
        check("T11 a failed call reruns on claude, not an escalation",
              (route.fallback(2) or {}).get("escalation") is False)
        check("T11 an editing call with no diff reruns", (route.fallback(0, diff=False) or {}).get("reason") == "no diff")
        check("T11 a read-only verdict with no diff stands", route.fallback(0, diff=False, editing=False) is None)
        rc, out, _e = run(ROUTE, "fallback", "--base", r.base, "--task", "T01", "--exit", "0", "--no-diff", "--read-only")
        check("T11 the CLI records it", rc == 0 and "the result stands" in out
              and any(x.get("kind") == "fallback" for x in route.read_jsonl(os.path.join(r.base, "route.jsonl"))), out)

        # T12
        g = os.path.join(tmp, "git")
        os.makedirs(g)
        q = lambda *a: subprocess.run(["git", "-C", g] + list(a), capture_output=True, text=True,
                                      env=env(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                                              GIT_COMMITTER_EMAIL="t@t"))
        q("init", "-q")
        io.open(os.path.join(g, "f"), "w").write("1\n")
        q("add", "f")
        q("commit", "-qm", "base")
        start = q("rev-parse", "HEAD").stdout.strip()
        rc, out, _e = run(ROUTE, "vcs", "--repo", g, "--since", start)
        check("T12 no commit is UPHELD", rc == 0 and "UPHELD" in out, out)
        io.open(os.path.join(g, "f"), "w").write("2\n")
        q("commit", "-qam", "worker")
        rc, out, _e = run(ROUTE, "vcs", "--repo", g, "--since", start)
        check("T12 a worker's commit is a VIOLATION", rc == 1 and "VIOLATION" in out, out)
        rc, out, _e = run(ROUTE, "vcs", "--repo", tmp, "--since", "missing")
        check("T12 no git work tree is UNVERIFIED, never UPHELD", rc == 2 and "UNVERIFIED" in out, out)
        rc, out, _e = run(ROUTE, "vcs", "--repo", g, "--since", "0" * 40)
        check("T12 a baseline that is not a commit is UNVERIFIED", rc == 2 and "UNVERIFIED" in out, out)
        bare = os.path.join(tmp, "bare.git")
        subprocess.run(["git", "init", "-q", "--bare", bare], capture_output=True)
        q("remote", "add", "origin", bare)
        q("push", "-q", "origin", "HEAD:refs/heads/main")
        rc, snap_out, _e = run(ROUTE, "vcs", "--repo", g, "--snapshot", "--remote", "origin", "--branch", "main")
        snap = json.loads(snap_out)
        io.open(os.path.join(g, "f"), "w").write("3\n")
        q("commit", "-qam", "worker again")
        q("push", "-q", "origin", "HEAD:refs/heads/main")
        rc, out, _e = run(ROUTE, "vcs", "--repo", g, "--since", snap["head"], "--started", str(snap["at"] - 5),
                          "--remote", "origin", "--branch", "main", "--remote-sha", snap["remote_sha"])
        check("T12 a push seen on the remote itself is a VIOLATION", rc == 1 and "on the remote -- a push" in out, out)

        # T13
        repo = os.path.join(tmp, "eng-repo")
        data = os.path.join(tmp, "eng-data")
        os.makedirs(os.path.join(repo, ".claude", "claude"))
        os.makedirs(data)
        io.open(os.path.join(data, "config.json"), "w").write(json.dumps({"profile": 2, "rev": 4}))
        rc, out, _e = run(MODELS, "engine", "codex", "--repo", repo, "--data", data)
        cfg = json.load(io.open(os.path.join(data, "config.json")))
        check("T13 models.py engine keeps profile and bumps rev", cfg.get("engine") == "codex" and cfg.get("profile") == 2
              and cfg.get("rev") == 5, cfg)

        def eng(*extra, **kw):
            rc, out, _e = run(MODELS, "show", "--json", "--repo", repo, "--data", data, *extra, **kw)
            d = json.loads(out)
            return d["engine"], d["engine_source"]
        check("T13 the user switch applies", eng() == ("codex", "user"), eng())
        io.open(os.path.join(repo, ".claude", "claude", "models.yml"), "w").write("engine: auto\n")
        check("T13 the repository beats the switch", eng() == ("auto", "repo"), eng())
        check("T13 the env beats the repository", eng(KTKIT_ENGINE="claude") == ("claude", "env"))
        os.remove(os.path.join(repo, ".claude", "claude", "models.yml"))
        os.remove(os.path.join(data, "config.json"))
        check("T13 the install option beats the default", eng(CLAUDE_PLUGIN_OPTION_MODEL_ENGINE="claude") == ("claude", "install"))
        check("T13 the default is auto (8.1.0)", eng() == ("auto", "default"))
        rc, out, _e = run(MODELS, "engine", "turbo", "--repo", repo, "--data", data)
        check("T13 an unknown engine is refused", rc == 2 and "BAD-ENGINE" in out, out)

        # T14
        r = Run(tmp, "record", [("T01", W()), ("T02", W(action="A04"))])
        r.plan(reading(75, 20), engine="auto")
        rec = [x for x in route.read_jsonl(os.path.join(r.base, "route.jsonl")) if x.get("kind") == "route"]
        check("T14 each decision is recorded with its reason and readings", len(rec) == 2
              and all("reason" in x and "claude_pct" in x for x in rec), rec)
        rc, out, _e = run(COST, "render", "--base", r.base)
        page = io.open(os.path.join(r.base, "cost.md"), encoding="utf-8").read()
        check("T14 cost.md reports routing per engine", "## Routing" in page and "| codex |" in page, page[-800:])
        # T15 -- what the G11+G12 audit found
        pins = ["A04", "A05", "A06", "A07", "A11", "A14", "A15", "A16", "A17", "A18", "A20", "A22"]  # ĐP §5, read by hand
        r = Run(tmp, "pins2", [("P%s" % a, W(action=a)) for a in pins] + [("PR12", W(action="A12", reviewer="repo",
                                attempts=[{"n": 1, "cell": "junior", "profile": 1, "verdict": "gate-fail", "engine": "codex"}]))])
        leaked = []
        for mode in ("codex", "auto"):
            for snap in (reading(90, 5), reading(80, 5), reading(10, 5), reading(None, 5, "SKIP"), reading(80, None, xstate="SKIP")):
                rows, _rc, _o = r.plan(snap, engine=mode)
                leaked += [(mode, t) for t, row in rows.items() if row.get("engine") in ("codex",) or row.get("held_engine") == "codex"]
        check("T15 an independent pin list (ĐP §5), A12 with the repo's reviewer and a Codex retry included, never reaches Codex", not leaked, leaked)
        repo15 = os.path.join(tmp, "r15")
        os.makedirs(os.path.join(repo15, ".claude", "claude"))
        io.open(os.path.join(repo15, ".claude", "claude", "models.yml"), "w").write(
            "profile: 2\nengine: claude\njunior:\n  codex.1: gpt-6.2-sol medium\n")
        rc, out, _e = run(MODELS, "show", "--json", "--repo", repo15, "--data", os.path.join(tmp, "nod15"))
        d = json.loads(out)
        check("T15 a cell override never turns the engine on or drops the repo's engine pin",
              (d["engine"], d["engine_source"], d["profile"]) == ("claude", "repo", 2), (d["engine"], d["engine_source"]))
        io.open(os.path.join(repo15, ".claude", "claude", "models.yml"), "w").write("junior:\n  codex.1: gpt-6.2-sol medium\n")
        rc, out, _e = run(MODELS, "show", "--json", "--repo", repo15, "--data", os.path.join(tmp, "nod15"))
        check("T15 without an engine line the engine is the default", json.loads(out)["engine"] == "auto", out[:200])
        data16 = os.path.join(tmp, "d16")
        os.makedirs(data16)
        cfgp = os.path.join(data16, "config.json")
        io.open(cfgp, "w").write("{broken")
        rc, out, _e = run(MODELS, "engine", "codex", "--repo", repo15, "--data", data16)
        check("T15 an unreadable switch file is never overwritten", rc == 1 and "WRITE-FAILED" in out
              and io.open(cfgp).read() == "{broken", out)
        r = Run(tmp, "spill", [("S1", W(action="A03", level="")), ("S2", W(action="A03", needs="files")),
                               ("S3", W(engine="claude")), ("S4", W(mode="inline")), ("S5", W(action="A02", level=""))])
        rows, _rc, out = r.plan(reading(75, 20), engine="auto")
        check("T15 A03 without `needs: files` stays on claude; with it, it spills read-only",
              rows["S1"]["engine"] == "claude" and rows["S2"]["engine"] == "codex" and rows["S2"]["sandbox"] == "read-only", out)
        check("T15 a task the lead holds on claude, and an inline task, never reach Codex",
              rows["S3"]["engine"] == "claude" and rows["S4"]["engine"] == "inline", out)
        rows, _rc, out = r.plan(reading(10, 20), engine="auto")
        check("T15 a lookup on claude runs on junior.find, a survey on middle.find",
              rows["S5"]["cell"] == "junior.find" and rows["S1"]["cell"] == "middle.find", out)
        r = Run(tmp, "raise", [("T01", W(attempts=[{"n": 1, "cell": "junior", "profile": 1, "verdict": "gate-fail", "engine": "codex"},
                                                    {"n": 2, "cell": "junior", "profile": 1, "verdict": "gate-fail", "engine": "codex"}]))])
        rows, _rc, out = r.plan(reading(75, None, xstate="STALE"), engine="auto")
        check("T15 a raise keeps codex while Codex is only unknown, and a tried task is never the probe",
              rows["T01"]["engine"] == "codex" and not rows["T01"].get("probe") and rows["T01"]["cell"] in ("middle.write", "middle"), out)
        r = Run(tmp, "probe-file", [("T01", W(agent="api-builder", agent_source="auto", agent_strength="strong",
                                              agent_file=".claude/agents/api-builder.md"))])
        os.makedirs(os.path.join(r.repo, ".claude", "agents"))
        io.open(os.path.join(r.repo, ".claude", "agents", "api-builder.md"), "w").write("x\n")
        rows, _rc, out = r.plan(reading(75, None, xstate="SKIP"), engine="auto")
        check("T15 a probe chosen from a strong match carries the role file and agent_bypassed",
              rows["T01"].get("probe") and rows["T01"].get("role_file") and rows["T01"].get("agent_bypassed") == "api-builder", out)
        senior_fails = [{"n": i, "cell": "senior", "profile": 2, "verdict": "gate-fail", "engine": "claude"} for i in (1, 2)]
        r = Run(tmp, "reprofile", [("T01", W(attempts=senior_fails))])
        rows, _rc, out = r.plan(reading(10, 20), "--profile", "1", engine="auto")
        check("T15 a rerun on another profile starts again at the level's cell",
              rows["T01"]["engine"] != "stop" and rows["T01"]["cell"] == "junior", out)
        rows, _rc, out = r.plan(reading(10, 20), "--profile", "2", engine="auto")
        check("T15 on the same profile the ceiling stops", rows["T01"]["engine"] == "stop", out)
        rows, _rc, out = r.plan(reading(92, 20), "--profile", "2", "--wind-down", "90", engine="auto")
        check("T15 the run's wind-down is honoured, and before the ceiling", rows["T01"]["engine"] == "wind-down", out)
        rows, rc, out = r.plan(reading(98, 20), "--wind-down", "nan", engine="auto")
        check("T15 a wind-down that is not a finite percent is refused", rc == 2, out)
        r = Run(tmp, "decision", [("T01", W(files="src/a.py"))])
        rows, _rc, out = r.plan(reading(75, 20), engine="auto")
        brief = os.path.join(r.base, "b.md")
        io.open(brief, "w").write("files: src/a.py\ninterfaces: none\nacceptance: a\ntest: none — setup\nverify: true\n")
        rc, out1, _e = run(ROUTE, "one", "--role", "worker", "--brief", brief, "--task", "T01", "--base", r.base,
                           "--decision", "--repo", r.repo, "--data", os.path.join(r.base, "nodata"))
        argv_line = out1.strip().splitlines()[-1]
        check("T15 the brief's command is the plan's command, -o file included",
              rc == 0 and rows["T01"]["last"] in argv_line and "codex-T01-a1.last" in argv_line, out1[-400:])
        check("T15 a quota refusal is its own fallback reason",
              (route.fallback(1, "ERROR: You've hit your usage limit") or {}).get("reason") == "quota")
        errf = os.path.join(r.base, "err.txt")
        io.open(errf, "w").write("stream error: 429 Too Many Requests\n")
        run(ROUTE, "fallback", "--base", r.base, "--task", "T01", "--exit", "1", "--stderr-file", errf, "--group", "g1")
        os.utime(os.path.join(r.base, "readings-%d.json" % r.n), (1, 1))
        rows, _rc, out = r.plan(dict(reading(75, 20), codex={"state": "OK", "percent": 20, "source": os.path.join(r.base, "readings-1.json")}), engine="auto")
        check("T15 after a quota refusal Codex is out until a newer reading", rows["T01"]["codex_state"] == "out", out)
        pf = os.path.join(r.base, "paused.txt")
        io.open(pf, "w").write("PAUSED: T01 — next: 2/3 write code — wind-down\n")
        rc, out, _e = run(ROUTE, "fallback", "--base", r.base, "--task", "T01", "--exit", "0", "--no-diff",
                          "--role", "worker", "--reply-file", pf)
        check("T15 a PAUSED reply is resumed, never rerun on claude", '"paused": true' in out, out)
        r = Run(tmp, "seq", [("A", W()), ("B", W(files="src/a.py")), ("C", W(files="./src/a.py, src/b.py")),
                             ("D", W(files="src/c.py", agent="x", agent_source="map"))])
        rows, _rc, out = r.plan(reading(75, 20), engine="auto")
        check("T15 a writer with unknown files orders everything after it",
              rows["B"]["after"] == ["A"] and "A" in rows["D"]["after"], out)
        check("T15 paths are compared normalised", "B" in rows["C"]["after"], out)
        io.open(os.path.join(tmp, "route-tie.jsonl"), "w")
        b = os.path.join(tmp, "tie")
        os.makedirs(b)
        with io.open(os.path.join(b, "route.jsonl"), "w") as fh:
            fh.write(json.dumps({"kind": "route", "group": "g0", "task": "X", "class": "share", "engine": "codex", "at": "1"}) + "\n")
            fh.write(json.dumps({"kind": "route", "group": "g0", "task": "Y", "class": "share", "engine": "claude", "at": "1"}) + "\n")
        check("T15 an even split of the previous group is claude, every time", route.previous_group_engine(b, "g1") == "claude")
        r = Run(tmp, "odd", [("T01", W(cell="bogus")), ("T02", W(parallel_group='"g1"'))])
        lines = io.open(os.path.join(r.base, "execution.yml")).read().replace("  attempts:\n", "")
        io.open(os.path.join(r.base, "execution.yml"), "w").write(lines + "T03:\n  parallel_group: g1\n  attempts: []\n")
        rows, rc, out = r.plan({"claude": {"state": "OK", "percent": "42"}, "codex": {"state": "OK", "percent": 30}}, engine="auto")
        check("T15 odd fields are named, not crashed on: a bad cell, a quoted group, an empty attempts list, a string percent",
              rc == 0 and rows["T01"]["engine"] == "invalid" and "T02" in rows and rows["T03"]["engine"] in ("claude", "codex"), out)
        import agents
        st = {"agents": [{"name": "path-resolver", "path_hints": ["src/api/"], "layers": [], "strength": 1}],
              "slots": {"resolver-business": {"strength": "weak"}}}
        check("T15 a resolver chosen by path carries its own strength, not the slot's",
              agents.match_strength(st, "resolver-business", "path-resolver", "auto", ["src/api/x.py"]) == "strong")
        # T16 -- transport o (G14): off unless asked, parallel writers only, at most four per wave, recorded from the rollout
        tasks16 = [("T%02d" % i, W(files="src/f%d.py" % i)) for i in range(1, 7)] + [("R1", W(action="A02", level=""))]
        r = Run(tmp, "orca", tasks16)
        rows, _rc, out = r.plan(reading(75, 20), engine="codex")
        check("T16 without --transport o every Codex task stays on x", all(x.get("transport") in ("x", "agent", None) for x in rows.values()), out)
        orca_stub = os.path.join(tmp, "orca-stub")
        io.open(orca_stub, "w").write("#!/bin/sh\necho '{\"ok\": true, \"result\": {\"app\": {\"running\": true}}}'\n")
        os.chmod(orca_stub, 0o755)
        orca_down = os.path.join(tmp, "orca-down")
        io.open(orca_down, "w").write("#!/bin/sh\necho 'runtime_access_denied' >&2\nexit 1\n")
        os.chmod(orca_down, 0o755)
        rows, _rc, out = r.plan(reading(75, 20), "--transport", "o", engine="codex", ORCA_CLI_COMMAND="true", ORCA_TERMINAL_HANDLE="t")
        check("T16 a binary that answers nothing is not a reachable Orca", all(x.get("transport") != "o" for x in rows.values()), out)
        rows, _rc, out = r.plan(reading(75, 20), "--transport", "o", engine="codex", ORCA_CLI_COMMAND=orca_down)
        check("T16 a runtime that refuses the connection is not reachable", all(x.get("transport") != "o" for x in rows.values()), out)
        rows, _rc, out = r.plan(reading(75, 20), "--transport", "o", engine="codex", ORCA_CLI_COMMAND=orca_stub)
        writers = [x for x in rows.values() if x.get("transport") == "o"]
        check("T16 with --transport o and Orca reachable, parallel writers go to Orca workers",
              len(writers) == 6 and all("worker-start" in x["orca_argv"] and "--model" in x["orca_argv"] for x in writers), out)
        check("T16 at most four start in one wave", sorted(x["wave"] for x in writers) == [1, 1, 1, 1, 2, 2], out)
        check("T16 read-only work never goes to o", rows["R1"].get("transport") != "o", out)
        rows, _rc, out = r.plan(reading(75, 20), "--transport", "o", engine="codex", ORCA_CLI_COMMAND="/nonexistent-orca")
        check("T16 Orca not reachable -> x, saying why", all(x.get("transport") == "x" for x in rows.values() if x.get("engine") == "codex")
              and any("not reachable" in (x.get("transport_note") or "") for x in rows.values()), out)
        home = os.path.join(tmp, "codex-home")
        sess = os.path.join(home, "sessions", "2026", "12", "06")
        os.makedirs(sess)
        with io.open(os.path.join(sess, "rollout-x-th1.jsonl"), "w") as fh:
            for d in ({"type": "session_meta", "payload": {"id": "th1"}},
                      {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "task: T01\nkey: T01-a1 run: %s\n" % r.base}]}},
                      {"type": "turn_context", "payload": {"turn_id": "u1", "model": "gpt-6.2-sol", "effort": "medium"}},
                      {"type": "token_usage_record", "payload": {"turn_id": "u1", "turn_token_usage": {"input_tokens": 100, "output_tokens": 5, "total_tokens": 105}}}):
                fh.write(json.dumps(d) + "\n")
        payload = os.path.join(r.base, "p.txt")
        io.open(payload, "w").write("x")
        run(os.path.join(ROOT, "scripts", "dispatch_log.py"), "--base", r.base, "--engine", "codex", "--cell", "junior",
            "--key", "T01-a1", "--task", "T01", "--attempt", "1", "--agent", "codex", "--agent-type", "codex",
            "--wave", "05", "--repo", r.repo, "--data", os.path.join(r.base, "nodata"), "--payload-file", payload)
        rec = os.path.join(r.base, "receipt.json")
        io.open(rec, "w").write(json.dumps({"ok": True, "result": {"dispatchId": "ctx_1", "taskId": "task_1",
                                "launch": {"effective": {"model": "gpt-6.2-sol", "effort": "medium"}},
                                "prompt": {"submit": {"pastedAt": 1000}}}}))
        rc, out, err = run(COST, "orca", "--base", r.base, "--key", "T01-a1", "--receipt", rec, "--home", home)
        rowsd = [x for x in route.read_jsonl(os.path.join(r.base, "cost.jsonl")) if x.get("transport") == "o"]
        check("T16 an Orca worker is recorded from its receipt and the rollout its key names",
              rc == 0 and rowsd and rowsd[-1]["model"] == "gpt-6.2-sol" and rowsd[-1]["launched"]["model"] == "gpt-6.2-sol"
              and (rowsd[-1]["codex_usage"] or {}).get("total_tokens") == 105 and not rowsd[-1]["missing"], out + err)
        bad = os.path.join(r.base, "receipt-bad.json")
        io.open(bad, "w").write(json.dumps({"ok": False, "error": "start failed"}))
        rc, out, _e = run(COST, "orca", "--base", r.base, "--key", "T01-a1", "--receipt", bad, "--home", home)
        check("T16 a failed receipt is refused, never recorded", rc == 2 and "ORCA-REJECTED" in out, out)
        other = os.path.join(r.base, "receipt-other.json")
        io.open(other, "w").write(json.dumps({"ok": True, "result": {"dispatchId": "ctx_other",
                                  "launch": {"effective": {"model": "x", "effort": "y"}}}}))
        rc, out, _e = run(COST, "orca", "--base", r.base, "--key", "T01-a1", "--receipt", other, "--home", home)
        check("T16 another worker's receipt for the same key is a conflict", rc == 2 and "CONFLICT" in out, out)
        with io.open(os.path.join(sess, "rollout-y-th2.jsonl"), "w") as fh:
            for d in ({"type": "session_meta", "payload": {"id": "th2"}},
                      {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [
                          {"type": "output_text", "text": "quoting key: T01-a2 run: %s" % r.base}]}}):
                fh.write(json.dumps(d) + "\n")
        import cost_log
        check("T16 a key quoted by an agent is not the brief's header",
              cost_log.orca_rollout("T01-a2", None, home, r.base)[0] is None)
        # T17 -- the cross layer (G15), both review rows of ĐP §13
        cl = {"n": 1, "cell": "junior", "profile": 1, "verdict": "pass", "engine": "claude"}
        cx = dict(cl, engine="codex")
        r = Run(tmp, "cross-own", [
            ("T04", W(action="A08", attempts=[cl])),
            ("R1", W(action="A12", level="", reviewer="repo", agent="repo-reviewer", agent_source="map", of="T04")),
            ("R2", W(action="A12", level="", variant="second-eye", touches="schema", of="T04")),
            ("T05", W(action="A08", attempts=[cx])),
            ("R3", W(action="A12", level="", variant="second-eye", touches="schema", of="T05"))])
        rows, _rc, out = r.plan(reading(30, 25), engine="auto")
        check("T17 repo with its own reviewer: that reviewer judges, on Claude", rows["R1"]["engine"] == "claude"
              and rows["R1"]["class"] == "pin" and rows["R1"].get("agent") == "repo-reviewer", out)
        check("T17 a Claude-written diff touching a schema gets the Codex second eye, read-only, on senior",
              rows["R2"]["engine"] == "codex" and rows["R2"]["sandbox"] == "read-only" and rows["R2"]["cell"] == "senior"
              and rows["R2"]["role"] == "reviewer", out)
        check("T17 a Codex-written diff needs no second eye", rows["R3"]["engine"] == "skip", out)
        r = Run(tmp, "cross-none", [
            ("T04", W(action="A08", attempts=[cl])), ("R1", W(action="A12", level="", of="T04")),
            ("T05", W(action="A08", attempts=[cx])), ("R2", W(action="A12", level="", of="T05")),
            ("C1", W(action="A22", level="", variant="critic", irreversible="yes")),
            ("C2", W(action="A22", level="", variant="critic")),
            ("S1", W(action="A24", level=""))])
        rows, _rc, out = r.plan(reading(30, 25), engine="auto")
        check("T17 no repo reviewer, Claude-written diff: Codex senior is the main reviewer",
              rows["R1"]["engine"] == "codex" and rows["R1"]["cell"] == "senior", out)
        check("T17 no repo reviewer, Codex-written diff: Claude senior reviews", rows["R2"]["engine"] == "claude"
              and rows["R2"]["cell"] == "senior", out)
        check("T17 the critic goes to Codex only for a ruling that is hard to reverse",
              rows["C1"]["engine"] == "codex" and rows["C2"]["engine"] == "skip", out)
        check("T17 A24 is off by default", rows["S1"]["engine"] == "skip", out)
        rows, _rc, out = r.plan(reading(30, 25), "--challenge", engine="auto")
        check("T17 --challenge turns A24 on: Codex challenges what Claude wrote", rows["S1"]["engine"] == "codex", out)
        rows, _rc, out = r.plan(reading(30, 25), engine="claude")
        check("T17 mode claude: no cross at all", all(x["engine"] in ("claude", "skip", "inline", "done") for x in rows.values())
              and rows["R1"]["engine"] == "claude", out)
        rows, _rc, out = r.plan(reading(30, 25), callable_="no", engine="auto")
        check("T17 Codex not callable: the judgement stays on Claude", rows["R1"]["engine"] == "claude"
              and rows["C1"]["engine"] == "claude", out)
        # T18 -- what the X7 `codex review` of this tree found, in route.py
        b18 = os.path.join(tmp, "b18")
        os.makedirs(b18)
        io.open(os.path.join(b18, "b1.md"), "w").write("files: src/a.py, Makefile\n")
        check("T18 a files slot keeps a path without an extension",
              route.task_files(b18, {"brief": "b1.md"}) == ["Makefile", "src/a.py"], route.task_files(b18, {"brief": "b1.md"}))
        jf = [{"n": i, "cell": "junior", "profile": 1, "verdict": "gate-fail", "engine": "codex"} for i in (1, 2)]
        check("T18 an explicit cell (the BUG lane's attempt 3 on senior) is never raised past",
              route.current_cell({"cell": "senior", "attempts": jf}, 1) == "senior")
        rc, out, _e = run(ROUTE, "fallback", "--base", b18, "--task", "T1", "--exit", "1", "--role", "worker",
                          "--reply-file", os.path.join(b18, "missing.last"))
        check("T18 a missing reply file never crashes the fallback", rc == 0 and '"engine": "claude"' in out, out)
        io.open(os.path.join(b18, "bad.last"), "w").write("all good\n")
        rc, out, _e = run(ROUTE, "fallback", "--base", b18, "--task", "T1", "--exit", "0", "--role", "worker",
                          "--reply-file", os.path.join(b18, "bad.last"))
        check("T18 exit 0 with a reply outside the contract reruns on Claude", '"engine": "claude"' in out, out)
        before = q("rev-parse", "HEAD").stdout.strip()
        io.open(os.path.join(g, "f"), "w").write("4\n")
        q("commit", "-qam", "lead commits another task")
        lead = q("rev-parse", "HEAD").stdout.strip()
        rc, out, _e = run(ROUTE, "vcs", "--repo", g, "--since", before, "--ignore", lead)
        check("T18 a commit the lead made itself is not a worker's", "VIOLATION" not in out, out)
        # T19 -- the brief names the L2 skill only when its copy is current and its contract needs no filling in
        repo19 = os.path.join(tmp, "repo19")
        skills = os.path.join(repo19, ".agents", "skills")
        os.makedirs(skills)
        brief19 = os.path.join(tmp, "q19.md")
        io.open(brief19, "w").write("Question: where is X defined?\nPaths you may read: src/\n")
        rc, out, _e = run(ROUTE, "one", "--role", "resolver", "--brief", brief19, "--task", "Q1", "--skills-dir", skills, "--repo", repo19)
        check("T19 without an L2 copy the resolver contract is embedded (L0)", rc == 0 and "$ktkit-resolver" not in out
              and "exactly one of these" in out, out[:300])
        run(os.path.join(ROOT, "scripts", "codex_setup.py"), "l2", "--skills-dir", skills, "--apply")
        rc, out, _e = run(ROUTE, "one", "--role", "resolver", "--brief", brief19, "--task", "Q1", "--skills-dir", skills, "--repo", repo19)
        check("T19 with a current L2 copy the brief names $ktkit-resolver instead", rc == 0 and
              out.lstrip().startswith("$ktkit-resolver") and "exactly one of these" not in out, out[:300])
        custom = os.path.join(tmp, "custom19")
        run(os.path.join(ROOT, "scripts", "codex_setup.py"), "l2", "--skills-dir", custom, "--apply")
        rc, out, _e = run(ROUTE, "one", "--role", "resolver", "--brief", brief19, "--task", "Q1", "--skills-dir", custom,
                          "--repo", repo19)
        check("T19 a current copy in a directory Codex was never shown to load keeps L0", rc == 0
              and "exactly one of these" in out, out[:300])
        io.open(os.path.join(skills, "ktkit-resolver", ".ktkit-version"), "w").write("0.0.1\n")
        rc, out, _e = run(ROUTE, "one", "--role", "resolver", "--brief", brief19, "--task", "Q1", "--skills-dir", skills, "--repo", repo19)
        check("T19 an L2 copy of another version keeps L0", rc == 0 and "exactly one of these" in out, out[:300])
        wb = os.path.join(tmp, "w19.md")
        io.open(wb, "w").write("files: a.py\ninterfaces: none\nacceptance: x\ntest: none — setup\nverify: true\n")
        rc, out, _e = run(ROUTE, "one", "--role", "worker", "--brief", wb, "--task", "T1", "--skills-dir", skills, "--repo", repo19)
        check("T19 the worker always travels as L0 (its checkpoint rules need filling in)",
              rc == 0 and "$ktkit-worker" not in out, out[:300])

        # T24 -- auto, both ok: a read-only spill goes to Codex when Codex is lower by the margin, else it stays home
        r24 = Run(tmp, "t24", [("T01", W(action="A02", files="src/a.py"))])
        rows, _rc, out = r24.plan(reading(30, 7), engine="auto")
        check("T24 a spill goes to Codex when Codex pressure is lower by the margin", rows["T01"]["engine"] == "codex", out)
        rows, _rc, out = r24.plan(reading(15, 7), engine="auto")
        check("T24 within the margin a spill stays on Claude", rows["T01"]["engine"] == "claude", out)

        # T25 -- Codex near or at its limit (5-hour or weekly window) sends everything back to Claude
        r25 = Run(tmp, "t25", [("T01", W(files="src/a.py")), ("T02", W(action="A02", files="src/b.py"))])
        rows, _rc, out = r25.plan(reading(60, 97), engine="auto")
        check("T25 Codex at the wind-down line: every task on Claude",
              all(r["engine"] == "claude" for r in rows.values()), out)
        rows, _rc, out = r25.plan(reading(60, 40, reached="secondary"), engine="codex")
        check("T25 Codex limit reached: every task on Claude, even in mode codex",
              all(r["engine"] == "claude" for r in rows.values()), out)

        # T26 -- wave routing (8.1.0): a docs-review / spec-recon reader may leave Claude, a judge never does
        rd = lambda agent, **kw: W(action="A03", needs="files", role="reader", agent="ktkit:" + agent,
                                  role_file="agents/%s.md" % agent, cell="middle.find", **kw)
        r26 = Run(tmp, "t26", [("M1", rd("docs-review-mapper", files="docs/a.md")),
                               ("J1", rd("docs-review-adjudicator", files="docs/a.md")),
                               ("P1", rd("spec-recon-probe-code", files="src/a.py")),
                               ("N1", W(action="A03", needs="files", role="reader", agent="ktkit:docs-review-claims",
                                        files="docs/b.md"))])
        rows, _rc, out = r26.plan(reading(30, 7), engine="auto")
        check("T26 a reader goes to Codex as a read-only spill when Codex is lower by the margin",
              rows["M1"]["engine"] == "codex" and rows["M1"]["role"] == "reader" and rows["M1"]["sandbox"] == "read-only"
              and rows["M1"]["run"] == "background"
              and rows["M1"].get("role_file") == os.path.realpath(os.path.join(ROOT, "agents", "docs-review-mapper.md")), out)
        check("T26 a judge never gets a codex line", rows["J1"]["engine"] == "claude" and "stays on Claude" in rows["J1"]["reason"], out)
        check("T26 a reader without role_file gets the plugin's own agent file",
              rows["N1"]["engine"] == "codex" and rows["N1"]["role_file"].endswith("agents/docs-review-claims.md"), out)
        check("T26 every reader agent name is a real agent file",
              all(os.path.isfile(os.path.join(ROOT, "agents", n + ".md")) for n in route.READER_AGENTS))
        check("T26 no senior judge is a reader", not any(n in route.READER_AGENTS for n in (
            "docs-review-adjudicator", "docs-review-failure", "docs-review-fix-safety", "docs-review-implication",
            "docs-review-solo-reviewer", "spec-recon-arbiter-impl", "spec-recon-probe-runtime", "spec-recon-probe-vcs")))
        rows, _rc, out = r26.plan(reading(15, 7), engine="auto")
        check("T26 within the margin a reader stays on Claude, dispatched as the agent itself",
              rows["M1"]["engine"] == "claude" and "role" not in rows["M1"] and rows["M1"]["agent"] == "ktkit:docs-review-mapper", out)
        r26b = Run(tmp, "t26b", [("X1", W(action="A08", role="reader", agent="ktkit:docs-review-mapper"))])
        rows, _rc, out = r26b.plan(reading(30, 7), engine="auto")
        check("T26 role reader on an action other than A03 is invalid", rows["X1"]["engine"] == "invalid", out)
        bf = os.path.join(tmp, "reader-brief.md")
        io.open(bf, "w").write("Slice: docs/a.md against requirements R1-R3.\n")
        rc, out, err = run(ROUTE, "one", "--role", "reader", "--brief", bf, "--task", "M1",
                           "--role-file", os.path.join(ROOT, "agents", "docs-review-mapper.md"), "--repo", ROOT)
        check("T26 the reader brief embeds the agent file's body, not its frontmatter",
              rc == 0 and "## Role file — docs-review-mapper.md" in out and "\nname: docs-review-mapper" not in out
              and "READER: DONE" in out and "-s read-only" in out, (out + err)[:400])
        rc, out, err = run(ROUTE, "one", "--role", "reader", "--brief", bf, "--task", "J1",
                           "--role-file", os.path.join(ROOT, "agents", "docs-review-adjudicator.md"), "--repo", ROOT)
        check("T26 a judge's file is refused as a reader", rc == 2 and "NOT-A-READER" in out, out)
        ok_reply = "| R1 | Covered | docs/a.md:12 |\nREADER: DONE — rows: 1"
        check("T26 the reader validator accepts output then DONE", route.check("reader", ok_reply))
        check("T26 the reader validator accepts BLOCKED",
              route.check("reader", "READER: BLOCKED — missing: docs/a.md — the path is not in the slice"))
        check("T26 the reader validator rejects DONE with no output", not route.check("reader", "READER: DONE — rows: 0"))
        check("T26 the reader validator rejects output with no closing line", not route.check("reader", "| R1 | Covered |"))
        check("T26 a DONE whose output cites nothing is not a result",
              not route.check("reader", "wrote shard 1 -- 12 rows\nREADER: DONE — rows: 12"))

        # T27 -- the 8.1.0 audit: identity locks without `role`, the plugin's own file only, A19 keeps its rule,
        # BLOCKED and stream quota fall back with the task's own Claude pair
        r27 = Run(tmp, "t27", [("V1", W(action="A03", needs="files", agent="ktkit:spec-recon-probe-vcs", files="x")),
                               ("F1", W(action="A03", needs="files", role="reader", agent="ktkit:docs-review-mapper",
                                        role_file="/tmp/agents/docs-review-mapper.md", files="x")),
                               ("T1", W(action="A19", files="docs/a.md")),
                               ("R1", W(action="A03", needs="files", agent="ktkit:docs-review-mapper", cell="middle.find",
                                        files="docs/a.md"))])
        rows, _rc, out = r27.plan(reading(30, 7), engine="auto")
        check("T27 a forge probe stays on Claude even without `role: reader`", rows["V1"]["engine"] == "claude", out)
        check("T27 a role_file that is not the plugin's own file keeps the task on Claude", rows["F1"]["engine"] == "claude", out)
        check("T27 A19 is not moved by the read-only auto rule", rows["T1"]["engine"] == "claude", out)
        check("T27 a Codex reader line carries the task's own Claude cell and agent",
              rows["R1"]["engine"] == "codex" and rows["R1"]["claude_cell"] == "middle.find"
              and rows["R1"]["claude_agent"] == "ktkit:docs-review-mapper", out)
        blocked = os.path.join(tmp, "blocked.last")
        io.open(blocked, "w").write("READER: BLOCKED — missing: 01c-code-index.md — not in the brief\n")
        rc, out, _e = run(ROUTE, "fallback", "--base", r27.base, "--task", "R1", "--exit", "0", "--role", "reader",
                          "--reply-file", blocked)
        v = json.loads(out.strip().splitlines()[-1])
        check("T27 a BLOCKED reader reruns on Claude with its own cell", v["engine"] == "claude"
              and v.get("claude_cell") == "middle.find" and "blocked" in v["reason"], out)
        sf = os.path.join(tmp, "stream.jsonl")
        io.open(sf, "w").write(json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit"}}) + "\n")
        rc, out, _e = run(ROUTE, "fallback", "--base", r27.base, "--task", "R1", "--exit", "1", "--role", "reader",
                          "--stream-file", sf)
        v = json.loads(out.strip().splitlines()[-1])
        check("T27 a quota error only in the stream is a quota refusal", v["reason"] == "quota", out)
        r27p = Run(tmp, "t27p", [("M1", W(action="A03", needs="files", agent="ktkit:docs-review-mapper", files="a.md")),
                                 ("J1", W(action="A03", needs="files", agent="ktkit:docs-review-adjudicator", files="a.md"))])
        rows, _rc, out = r27p.plan(reading(30, 7, xstate="SKIP"), engine="auto")
        check("T27 with Codex unknown the judge waits on hold beside the probe (D81)",
              rows["J1"]["engine"] == "hold" and rows["M1"].get("probe"), out)
        rows, _rc, out = r27p.plan(reading(30, 7, xstate="SKIP"), "--after-probe", engine="auto")
        check("T27 --after-probe never issues the probe again and releases the judge on Claude",
              not any(r.get("probe") for r in rows.values()) and rows["M1"]["engine"] == "claude"
              and rows["J1"]["engine"] == "claude", out)

        # T28 -- no callable Codex: its quota is not read and nothing leaves Claude; a Claude row whose window
        # already reset never decides
        r28 = Run(tmp, "t28", [("T01", W(files="src/a.py"))])
        rc, out, err = run(ROUTE, "plan", "--base", r28.base, "--group", "g1", "--codex-callable", "no",
                           "--repo", r28.repo, "--data", os.path.join(r28.base, "nodata"), "--engine", "auto")
        rows28 = [json.loads(l) for l in out.splitlines() if l.startswith("{")]
        check("T28 without a callable Codex every task stays on Claude and its quota is not read",
              rows28 and rows28[0]["engine"] == "claude" and rows28[0].get("codex_state") == "out"
              and "not callable" in " ".join(rows28[0].get("notes") or []) + rows28[0]["reason"], out + err)
        import subprocess as _sp
        real_run = _sp.run
        class _P(object):
            stdout = json.dumps({"status": "OK", "limits": [
                {"kind": "session", "percent": 99.0, "active": True, "minutes": -5},
                {"kind": "weekly_all", "percent": 21.0, "active": False, "minutes": 9000}]})
        try:
            route.subprocess.run = lambda *a_, **k_: _P()
            cr = route.claude_reading()
        finally:
            route.subprocess.run = real_run
        check("T28 a Claude window already reset is not the reading", cr["percent"] == 21.0, cr)

        # T29 -- 8.2.0 pace: with both sides ok, the side further behind an even spend of its window takes the
        # work, a tie goes to Codex; --balance percent keeps 8.1.0; a reading without its window falls back
        import time as _time

        def paced_reading(cpct, cleft, xpct, xleft):
            return {"claude": {"state": "OK", "percent": cpct, "kind": "session", "minutes": cleft},
                    "codex": {"state": "OK", "percent": xpct, "window_minutes": 10080,
                              "resets_at": _time.time() + xleft * 60}}
        r29 = Run(tmp, "t29", [("T01", W(files="src/a.py")), ("Q1", W(action="A02", level=""))])
        # Claude 20% with 270 of 300 minutes left: +10; Codex 30% half way through its week: -20
        rows, _rc, out = r29.plan(paced_reading(20, 270, 30, 5040), engine="auto")
        check("T29 pace: Codex behind its even spend takes the share task though its percent is higher",
              rows["T01"]["engine"] == "codex" and "by pace" in rows["T01"]["reason"]
              and rows["T01"].get("codex_pace") == -20.0, out)
        check("T29 pace: a read-only spill follows the same rule", rows["Q1"]["engine"] == "codex", out)
        rows, _rc, out = r29.plan(paced_reading(20, 60, 30, 9000), engine="auto")
        check("T29 pace: Claude further behind keeps the work", rows["T01"]["engine"] == "claude"
              and rows["Q1"]["engine"] == "claude", out)
        rows, _rc, out = r29.plan(paced_reading(20, 270, 30, 5040), "--balance", "percent", engine="auto")
        check("T29 --balance percent keeps the 8.1.0 rule", rows["T01"]["engine"] == "claude"
              and "by pace" not in rows["T01"]["reason"], out)
        rows, _rc, out = r29.plan(reading(20, 30), engine="auto")
        check("T29 a reading without its window falls back to the percent rule",
              "by pace" not in rows["T01"]["reason"] and rows["T01"].get("codex_pace") is None, out)
        rows, _rc, out = r29.plan(paced_reading(50, 150, 75, 5040), engine="auto")
        check("T29 pace never overrides a tight side", rows["T01"]["engine"] == "claude", out)
        # Claude 50% with 150 of 300 left: 0.0; Codex 50% half way through its week: 0.0 -- a tie goes to Codex
        rows, _rc, out = r29.plan(paced_reading(50, 150, 50, 5040), engine="auto")
        check("T29 pace: a tie goes to Codex", rows["T01"]["engine"] == "codex" and "by pace" in rows["T01"]["reason"],
              out)
        # Codex far behind its pace but tight: the lock wins
        rows, _rc, out = r29.plan(paced_reading(60, 270, 75, 200), engine="auto")
        check("T29 pace never moves work onto a tight side", rows["T01"]["engine"] == "claude"
              and rows["T01"].get("codex_pace") < rows["T01"].get("claude_pace"), out)
        half = paced_reading(20, 270, 30, 5040)
        del half["claude"]["minutes"]
        rows, _rc, out = r29.plan(half, engine="auto")
        check("T29 one missing field on one side falls back to the percent rule",
              rows["T01"].get("claude_pace") is None and "by pace" not in rows["T01"]["reason"], out)
        stale = paced_reading(20, 270, 30, -1)
        rows, _rc, out = r29.plan(stale, engine="auto")
        check("T29 a Codex window already reset is not a reading: unknown, never a pace",
              rows["T01"].get("codex_state") == "unknown" and rows["T01"].get("codex_pace") is None, out)
        gone = paced_reading(99, -1, 5, 5040)
        rows, _rc, out = r29.plan(gone, engine="auto")
        check("T29 a Claude window already reset never decides out", rows["T01"].get("claude_state") == "ok"
              and rows["T01"]["engine"] != "wind-down", out)
        rc, out, err = run(ROUTE, "plan", "--base", r29.base, "--group", "g1", "--readings",
                           os.path.join(r29.base, "readings-1.json"), "--codex-callable", "yes", "--repo", r29.repo,
                           KTKIT_BALANCE="typo")
        check("T29 a misspelt KTKIT_BALANCE is refused", rc == 2 and "BAD-BALANCE" in out, out + err)
        r29b = Run(tmp, "t29b", [("T01", W(files="src/a.py")),
                                 ("T02", W(action="A09", pairs_with="T01", files="src/b.py",
                                           attempts=[{"n": 1, "cell": "junior", "profile": 1, "verdict": "gate-fail",
                                                     "engine": "claude"}]))])
        rows, _rc, out = r29b.plan(paced_reading(20, 270, 30, 5040), engine="auto")
        check("T29 an A09 retrying on Claude keeps Claude though its A08 goes to Codex",
              rows["T01"]["engine"] == "codex" and rows["T02"]["engine"] == "claude", out)
        nan = paced_reading(20, 270, 30, 5040)
        nan["claude"]["minutes"] = float("nan")
        rows, _rc, out = r29.plan(nan, engine="auto")
        check("T29 a non-finite reading field gives no pace", rows["T01"].get("claude_pace") is None
              and "nan" not in rows["T01"]["reason"], out)
        old = {"claude": {"state": "OK", "percent": 95, "kind": "session", "minutes": -2},
               "codex": {"state": "OK", "percent": 40, "window_minutes": 10080, "resets_at": _time.time() + 3600}}
        rows, _rc, out = r29.plan(old, "--balance", "percent", engine="auto")
        check("T29 an expired percent never decides, in either balance", rows["T01"].get("claude_pct") is None, out)
        r29c = Run(tmp, "t29c", [("T01", W(files="src/a.py", level="senior",
                                           attempts=[{"n": 1, "cell": "junior", "profile": 1, "verdict": "gate-fail",
                                                      "engine": "codex"}]))])
        rows, _rc, out = r29c.plan(paced_reading(20, 270, 30, 5040), engine="auto")
        check("T29 an older lower attempt never takes a senior item below its level",
              rows["T01"]["cell"] == "senior" and rows["T01"]["engine"] == "claude", out)
        fails = [{"n": i, "cell": "junior", "profile": 1, "verdict": "gate-fail", "engine": "claude"} for i in (1, 2)]
        r29d = Run(tmp, "t29d", [("T01", W(files="src/a.py")),
                                 ("T02", W(action="A09", pairs_with="T01", files="src/b.py", attempts=fails))])
        rows, _rc, out = r29d.plan(paced_reading(20, 270, 30, 5040), engine="auto")
        check("T29 an A09 raised after two failures is not pulled to its A08's engine",
              rows["T02"]["engine"] == "claude" and rows["T01"]["engine"] == "codex", out)
        check("T29 pace helpers", route.window_minutes({"kind": "weekly_all"}, "claude") == 10080.0
              and route.pace_of({"state": "OK", "percent": 26, "kind": "weekly_all", "minutes": 8064}, "claude") == 6.0
              and route.pace_of({"state": "OK", "percent": 26}, "claude") is None)

        # T23 -- the A09 pairing never overrides a lock, and pairs only with an A08 (sync audit round 3, F1/F2)
        r23 = Run(tmp, "t23", [("T01", W(files="src/a.py")),
                               ("T02", W(action="A09", pairs_with="T01", files="src/b.py", cell="senior"))])
        rows, _rc, out = r23.plan(reading(80, 20), engine="auto")
        check("T23 an A09 on the senior cell stays on claude though its A08 goes to codex",
              rows["T02"]["engine"] == "claude", out)
        r23b = Run(tmp, "t23b", [("T01", W(files="src/a.py")),
                                 ("T02", W(action="A09", pairs_with="T01", files="src/b.py", engine="claude"))])
        rows, _rc, out = r23b.plan(reading(80, 20), engine="auto")
        check("T23 an A09 the lead holds on claude stays on claude", rows["T02"]["engine"] == "claude", out)
        r23c = Run(tmp, "t23c", [("T01", W(action="A05", files="src/a.py")),
                                 ("T02", W(action="A09", pairs_with="T01", files="src/b.py"))])
        rows, _rc, out = r23c.plan(reading(80, 20), engine="auto")
        check("T23 an A09 paired with something that is not an A08 is decided on its own",
              "goes with the A08" not in (rows["T02"].get("reason") or ""), out)
        r23e = Run(tmp, "t23e", [("T01", W(files="src/a.py")),
                                 ("T02", W(action="A09", pairs_with="T01", files="src/b.py", agent="api-tester",
                                           agent_source="map"))])
        rows_e, _rc, out_e = r23e.plan(reading(80, 20), engine="auto")
        check("T23 an A09 whose agent comes from the map file stays on claude",
              rows_e["T02"]["engine"] == "claude", out_e)
        r23f = Run(tmp, "t23f", [("T01", W(files="src/a.py", tier="R2")),
                                 ("T02", W(action="A09", pairs_with="T01", files="src/b.py"))])
        rows_f, _rc, out_f = r23f.plan(reading(80, 20, xstate="SKIP"), engine="auto")
        pf = [k for k, v in rows_f.items() if v.get("probe")]
        check("T23 a probe is never put on hold by its own pairing",
              len(pf) == 1 and rows_f[pf[0]]["engine"] == "codex", out_f)
        r23g = Run(tmp, "t23g", [("T01", W(action="A05", files="src/a.py")),
                                 ("T02", W(action="A09", pairs_with="T01", files="src/b.py"))])
        io.open(os.path.join(r23g.base, "route.jsonl"), "w").write(json.dumps(
            {"kind": "route", "group": "g1", "task": "T01", "action": "A08", "engine": "codex"}) + "\n")
        rows_g, _rc, out_g = r23g.plan(reading(80, 20), engine="auto")
        check("T23 an old A08 decision does not pull an A09 whose mate is no longer an A08",
              "goes with the A08" not in (rows_g["T02"].get("reason") or ""), out_g)
        check("T23 the lock marker never reaches the plan output", all("locked" not in r for r in rows.values()), out)
        r23d = Run(tmp, "t23d", [("T01", W(files="src/a.py")),
                                 ("T02", W(action="A09", pairs_with="T01", files="src/test_a.py", tier="R2"))])
        rows, _rc, out = r23d.plan(reading(80, 20, xstate="SKIP"), engine="auto")
        probes = [k for k, v in rows.items() if v.get("probe")]
        check("T23 the A09 of a probe A08 waits on hold, so only the probe is dispatched",
              probes == ["T01"] and rows["T02"]["engine"] == "hold", out)

        # T21 -- what the G13-G17 audit found in route.py
        r21 = Run(tmp, "t21", [("T01", W(files="src/a.py")), ("T02", W(action="A09", pairs_with="T01", files="src/b.py"))])
        rows, _rc, out = r21.plan(reading(75, 20), engine="codex")
        check("T21 A09 takes the engine decided for its A08 in the same plan",
              rows["T02"]["engine"] == rows["T01"]["engine"], out)
        r21b = Run(tmp, "t21b", [("T01", W(files="src/a.py"))])
        rows, _rc, out = r21b.plan(reading(75, 20, xstate="SKIP"), engine="codex")
        probe_task = [k for k, v in rows.items() if v.get("probe")]
        rows2, _rc, out2 = r21b.plan(reading(75, 20, xstate="SKIP"), engine="claude")
        check("T21 a probe not yet run is not restored once the mode is claude",
              probe_task and rows2["T01"]["engine"] == "claude", out + out2)
        r21c = Run(tmp, "t21c", [("T01", W(files="src/a.py", attempts=[
            {"n": 1, "cell": "junior", "profile": 1, "verdict": "pass", "engine": "codex"}]))])
        rows, _rc, out = r21c.plan(reading(75, 20), engine="codex")
        check("T21 a task whose last attempt passed is not dispatched again",
              rows["T01"]["engine"] == "done" and "argv" not in rows["T01"], out)
        r21d = Run(tmp, "t21d", [("T01", W(files="Makefile")), ("T02", W(files="PLACEHOLDER"))])
        ex = os.path.join(r21d.base, "execution.yml")
        text21 = io.open(ex).read()
        io.open(ex, "w").write(text21.replace("PLACEHOLDER", os.path.join(r21d.repo, "Makefile")))
        rows, _rc, out = r21d.plan(reading(75, 20), engine="codex")
        check("T21 one file named relative and absolute is one file: the writers run in turn",
              rows["T02"].get("after") == ["T01"], out)
        r21e = Run(tmp, "t21e", [("T01", W(files="src/a.py"))])
        ex = os.path.join(r21e.base, "execution.yml")
        io.open(ex, "w").write("T01:\n  parallel_group: g1\n  level: junior\n  tier: R1\n  action: A08\n  attempts: broken\n")
        rows, _rc, out = r21e.plan(reading(75, 20), engine="codex")
        check("T21 an unreadable attempts value is invalid, never `no attempt`", rows["T01"]["engine"] == "invalid", out)
        r21f = Run(tmp, "t21f", [("S1", W(action="A24")), ("C2", W(action="A22")),
                                 ("E1", W(action="A12", variant="second-eye", author="codex"))])
        rows, _rc, out = r21f.plan(reading(30, 25), callable_="no", engine="codex")
        check("T21 a judgement that should not run is skipped even when Codex is not callable",
              all(rows[k]["engine"] == "skip" for k in ("S1", "C2", "E1")), out)
        b21 = os.path.join(tmp, "b21")
        os.makedirs(b21)
        io.open(os.path.join(b21, "execution.yml"), "w").write(
            "W:\n  attempts:\n    - {n: 2, cell: junior, profile: 1, verdict: pass, engine: codex}\n")
        io.open(os.path.join(b21, "cost.jsonl"), "w").write(json.dumps(
            {"kind": "dispatch", "task": "W", "attempt": "2", "engine": "claude", "slot": "worker"}) + "\n")
        eng, why = route.author_engine(b21, "R", {"action": "A12", "of": "W"})
        check("T21 when the attempt and cost.jsonl disagree, the author is unknown", eng is None and "not settled" in why, why)
        check("T21 `test: none however` is no reason", "test" in route.missing_slots(
            "files: a\ninterfaces: none\nacceptance: x\ntest: none however\nverify: true\n"))
        rc, out, _e = run(ROUTE, "fallback", "--base", b21, "--task", "T", "--exit", "1", "--stderr-file",
                          os.path.join(b21, "missing.err"))
        check("T21 a stderr file that is missing never crashes the fallback", rc == 0 and out.strip().startswith("{"), out)
        io.open(os.path.join(b21, "p.last"), "w").write("PAUSED: OTHER — next: verify — wind-down\n")
        rc, out, _e = run(ROUTE, "fallback", "--base", b21, "--task", "T", "--exit", "1", "--role", "worker",
                          "--reply-file", os.path.join(b21, "p.last"))
        check("T21 PAUSED of another task is not this dispatch's pause", '"paused"' not in out and "OTHER" in out, out)
        io.open(os.path.join(b21, "route.jsonl"), "w").write(json.dumps(
            {"kind": "fallback", "epoch": 10, "decision": {"reason": "quota"}}) + "\n")
        check("T21 the quota lock stays shut without a usable newer reading",
              route.quota_fallback_since(b21, {"state": "SKIP", "source": "x"}) == 10)

        # T22 -- the routing table counts each task's last plan once, and review findings by engine
        b22 = os.path.join(tmp, "b22")
        os.makedirs(b22)
        with io.open(os.path.join(b22, "route.jsonl"), "w") as fh:
            for _ in range(3):
                fh.write(json.dumps({"kind": "route", "group": "g1", "task": "T1", "class": "share", "engine": "codex",
                                     "probe": True, "at": "2026-12-06T10:00:00"}) + "\n")
        io.open(os.path.join(b22, "execution.yml"), "w").write(
            "T1:\n  review_findings: 2\n  attempts:\n    - {n: 1, cell: junior, profile: 1, verdict: pass, engine: codex}\n")
        import cost_log
        page = "\n".join(cost_log.routing_section(b22))
        check("T22 three plans of one probe count once", "| codex | 1 | 0 | 0 | 0 | 0 | 1 | 0 |" in page, page)
        check("T22 review findings are counted against the engine of the reviewed attempt",
              "| codex | 1 | 0 | 0 | 2 |" in page, page)

        # T20 -- an empty readings file is no reading, never a traceback
        base20 = os.path.join(tmp, "run20")
        os.makedirs(base20)
        io.open(os.path.join(base20, "execution.yml"), "w").write(
            "T1:\n  action: A08\n  parallel_group: g1\n  level: junior\n  tier: R1\n  files: a.py\n")
        for path in ("/dev/null", os.path.join(tmp, "bad.json")):
            if path != "/dev/null":
                io.open(path, "w").write("[1, 2")
            rc, out, err = run(ROUTE, "plan", "--base", base20, "--group", "g1", "--engine", "auto",
                               "--readings", path, "--codex-callable", "no")
            check("T20 readings %s: a plan, no traceback" % os.path.basename(path),
                  rc == 0 and "Traceback" not in err and '"engine"' in out, (out[-300:], err[-300:]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
