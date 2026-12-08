#!/usr/bin/env python3
"""`orchestrate: tier | share | off` (8.2.0, ĐA-10): the cell table and the routing switched per machine or repository.

  O1  the ladder: `tier` by default; the switch; a repository pin wins over it; KTKIT_ORCHESTRATE over both;
      a flag on `models.py resolve` over all; `show` prints the mode first, `show --json` carries it
  O2  `effective()`: `tier` is the cell's pair; `share` is `session` on Claude and `config` on Codex; `off`
      also forces the engine to `claude`, whatever the engine key says
  O3  the Codex command under `share` carries neither `-m` nor the effort (T16); under `tier` it carries both
  O4  the `pass:` line under `share`: nothing for a built-in or a ktkit agent without a model; the session's
      alias for a ktkit agent whose file declares one; nothing for an owner's agent; `off` passes nothing
  O5  the gate under `share`: an effort other than the caller's is refused, the caller's or none passes; a ktkit
      agent declaring a model must be passed one (any alias -- never compared with the transcript, T15), unless the
      session runs a model no alias names; one declaring an effort must be passed the caller's; an owner's agent
      gets no model, and no effort when its file decides it (R18); `off` lets anything through, even another agent;
      a registration made under another mode is refused, in both directions
  O6  `route.py plan` under `share`: rows carry the mode and `session`/`config`; the Codex argv has no `-m`; a
      writer's `level: senior` does not hold it on Claude; a bad `level` is not read; three failures on any profile
      stop the task; a task passed on another profile stays done; a retry keeps Codex across cell names; under `off`
      every dispatch line is `claude` with reason `orchestrate off`, never raised or stopped
  O7  `balance:` pinned in models.yml reaches the plan rows with its source; `--balance` wins over it
  O8  `doctor` under `share` reports the mode and checks no cell pair; `cost_log` does not count a `session`
      pair as off its pair or as a missing field
  O9  `lead.py` under `share` accepts a list without levels; under `off` `init` and `check` exit 3, an empty list
      included; `check` reads the mode of the repository `init` recorded, or `--repo`
  O10 a plan made under one mode is refused under another: `route.py run` answers `not-run`, `route.py one
      --decision` exits 2 with MODE-CHANGED; the executor preflight makes no Codex call under `off`
  O11 `cost.md` names the mode of the run's plans; `models.py record` writes the mode and says when it changed
  O12 the re-reads inside `route.py run` (before the registration, right before the launch) and the preflight
      (right before the call) see a switch made while they run; `cost.md` with a ledger of markers only, and an
      old ledger followed by new markers

Run:  python3 skills/chain/tests/test_orchestrate.py
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
MODELS = os.path.join(ROOT, "scripts", "models.py")
ROUTE = os.path.join(ROOT, "scripts", "route.py")
DLOG = os.path.join(ROOT, "scripts", "dispatch_log.py")
LEAD = os.path.join(ROOT, "scripts", "lead.py")
GATE = os.path.join(ROOT, "hooks", "model-gate.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
DROP = ("KTKIT_ORCHESTRATE", "KTKIT_BALANCE", "KTKIT_PROFILE", "KTKIT_ENGINE", "KTKIT_GATE_REQUIRE",
        "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE", "CLAUDE_PLUGIN_OPTION_MODEL_ENGINE")
CONFIG = tempfile.mkdtemp(prefix="ktkit-config-")
failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def env(**extra):
    e = {k: v for k, v in os.environ.items() if k not in DROP}
    e["CLAUDE_CONFIG_DIR"] = CONFIG
    e.update(extra)
    return e


def run(script, *args, stdin=None, **kw):
    p = subprocess.run([sys.executable, script] + list(args), capture_output=True, text=True, env=env(**kw),
                       input=stdin if stdin is not None else "")
    return p.returncode, p.stdout + p.stderr


def yml(repo, text):
    d = os.path.join(repo, ".claude", "claude")
    os.makedirs(d, exist_ok=True)
    io.open(os.path.join(d, "models.yml"), "w").write(text)


def transcript(path, model):
    with io.open(path, "w") as fh:
        fh.write(json.dumps({"type": "user", "message": {"role": "user", "content": "go"}}) + "\n")
        fh.write(json.dumps({"type": "assistant", "message": {"model": model, "content": []}}) + "\n")
    return path


def gate(label, agent="general-purpose", model=None, effort=None, caller="high", tpath=None, **kw):
    ti = {"subagent_type": agent, "prompt": label + "\nDo the task.", "description": "t"}
    if model:
        ti["model"] = model
    if effort:
        ti["effort"] = effort
    payload = {"tool_name": "Agent", "tool_input": ti, "effort": {"level": caller}}
    if tpath:
        payload["transcript_path"] = tpath
    rc, out = run(GATE, stdin=json.dumps(payload), **kw)
    out = out.strip()
    return json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"] if out else None


def plan_rows(base, repo, data, snap, group="g1", *extra, **kw):
    path = os.path.join(base, "readings-%s.json" % time.time())
    io.open(path, "w").write(json.dumps(snap))
    rc, out = run(ROUTE, "plan", "--base", base, "--group", group, "--readings", path, "--codex-callable", "yes",
                  "--repo", repo, "--data", data, *extra, **kw)
    return {r["task"]: r for r in (json.loads(l) for l in out.splitlines() if l.startswith("{"))}, rc, out


def main():
    import cost_log
    import models
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="orchestrate-"))
    try:
        repo, data = os.path.join(tmp, "repo"), os.path.join(tmp, "data")
        os.makedirs(repo)
        os.makedirs(data)
        subprocess.run(["git", "init", "-q", repo], check=True)

        # O1
        rc, out = run(MODELS, "show", "--repo", repo, "--data", data)
        check("O1 off by default (install and upgrade), printed first",
              out.startswith("Orchestrate: off (source: default)"), out[:200])
        rc, out = run(MODELS, "orchestrate", "share", "--repo", repo, "--data", data)
        check("O1 the switch", rc == 0 and "ORCHESTRATE  share (source: user)" in out, out)
        rc, out = run(MODELS, "orchestrate", "off", "--repo-scope", "--repo", repo, "--data", data)
        check("O1 a repository pin wins over the switch", rc == 0 and "ORCHESTRATE  off (source: repo)" in out, out)
        rc, out = run(MODELS, "show", "--json", "--repo", repo, "--data", data, KTKIT_ORCHESTRATE="tier")
        j = json.loads(out)
        check("O1 KTKIT_ORCHESTRATE wins over both; show --json carries it",
              j["orchestrate"] == "tier" and j["orchestrate_source"] == "env" and j["balance"] == "pace", j)
        rc, out = run(MODELS, "resolve", "--cell", "junior", "--orchestrate", "share", "--repo", repo, "--data", data,
                      KTKIT_ORCHESTRATE="tier")
        check("O1 a flag on resolve wins over all", json.loads(out.splitlines()[0])["orchestrate_source"] == "flag", out)
        run(MODELS, "orchestrate", "unset", "--repo-scope", "--repo", repo)
        run(MODELS, "orchestrate", "tier", "--repo", repo, "--data", data)

        # O2
        ctx = models.Context(repo, None, data, orchestrate="tier")
        check("O2 tier is the cell's pair", ctx.effective("junior")["model"] == ctx.resolve("junior")["model"] != "session")
        ctx = models.Context(repo, None, data, orchestrate="share")
        check("O2 share: session on Claude, config on Codex",
              (ctx.effective("senior")["model"], ctx.effective("senior")["effort"]) == ("session", "session")
              and ctx.effective("junior", "codex")["model"] == "config" and ctx.engine == "auto", ctx.effective("senior"))
        yml(repo, "engine: codex\n")
        ctx = models.Context(repo, None, data, orchestrate="off")
        check("O2 off forces the engine to claude", ctx.engine == "claude" and ctx.engine_source == "orchestrate off",
              (ctx.engine, ctx.engine_source))
        yml(repo, "")

        # O3
        rc, out = run(MODELS, "argv", "--cell", "junior", "--repo", repo, "--out", "/x", "--orchestrate", "share")
        argv = json.loads(out)
        check("O3 share: no -m, no effort", "-m" not in argv and not any("model_reasoning_effort" in a for a in argv)
              and argv[:2] == ["codex", "exec"] and "-s" in argv, argv)
        rc, out = run(MODELS, "argv", "--cell", "junior", "--repo", repo, "--out", "/x", "--orchestrate", "tier")
        argv = json.loads(out)
        check("O3 tier: both", "-m" in argv and any("model_reasoning_effort" in x for x in argv), out)

        # O4
        def pass_line(agent, mode, cell="junior"):
            rc, out = run(MODELS, "resolve", "--cell", cell, "--agent-type", agent, "--orchestrate", mode,
                          "--repo", repo, "--data", data)
            return [l for l in out.splitlines() if l.startswith("pass:")][0]
        check("O4 share, a built-in: nothing", pass_line("general-purpose", "share").startswith("pass: nothing (orchestrate share"))
        fm = [n for n in sorted(os.listdir(os.path.join(ROOT, "agents")))
              if "\nmodel: sonnet" in io.open(os.path.join(ROOT, "agents", n)).read()][0][:-3]
        line = pass_line("ktkit:" + fm, "share")
        check("O4 share, a ktkit agent declaring a model: the session's alias, no effort",
              line.startswith("pass: model=<the alias of the model you run on") and "model: sonnet" in line, line)
        inherit = [n for n in sorted(os.listdir(os.path.join(ROOT, "agents")))
                   if "\nmodel: inherit" in io.open(os.path.join(ROOT, "agents", n)).read()]
        if inherit:
            check("O4 share, a ktkit agent with `model: inherit`: nothing",
                  pass_line("ktkit:" + inherit[0][:-3], "share").startswith("pass: nothing"))
        check("O4 share, an owner's agent: nothing", pass_line("api-builder", "share").startswith(
            "pass: nothing (orchestrate share: `api-builder` keeps its owner's model"))
        check("O4 off: nothing", pass_line("general-purpose", "off").startswith("pass: nothing (orchestrate off"))
        check("O4 tier unchanged", pass_line("general-purpose", "tier").startswith("pass: model="))

        # O5
        run_dir = os.path.join(tmp, "run")
        payload = os.path.join(tmp, "p.txt")
        io.open(payload, "w").write("brief\n")

        def register(cell="junior", **kw):
            rc, out = run(DLOG, "--base", run_dir, "--agent", "x", "--wave", "05", "--cell", cell, "--repo", repo,
                          "--data", data, "--payload-file", payload, **kw)
            return [l for l in out.splitlines() if l.startswith("ktkit-cell:")][0], out
        label, out = register(KTKIT_ORCHESTRATE="share")
        check("O5 the registration's pass line under share", "pass: nothing (orchestrate share" in out, out)
        reg = [json.loads(l) for l in io.open(os.path.join(run_dir, "dispatch.jsonl"))][-1]
        check("O5 the registration records the session pair and the mode",
              reg["configured"]["model"] == "session" and reg["orchestrate"] == "share", reg)
        tpath = transcript(os.path.join(tmp, "t.jsonl"), "claude-opus-5-5")
        S = dict(KTKIT_ORCHESTRATE="share")
        check("O5 no model, no effort passes", gate(label, tpath=tpath, **S) is None)
        check("O5 the caller's effort passes", gate(label, effort="high", tpath=tpath, **S) is None)
        why = gate(label, effort="low", tpath=tpath, **S)
        check("O5 another effort is refused", why and "session's effort (`high`)" in why, why)
        check("O5 a model passed to a built-in is not compared with the transcript (T15)",
              gate(label, model="sonnet", tpath=tpath, **S) is None)
        why = gate(label, agent="ktkit:" + fm, tpath=tpath, **S)
        check("O5 a ktkit agent declaring a model must be passed one, the transcript's alias named",
              why and "must pass the alias of the model you run on (opus)" in why, why)
        check("O5 ... and passes with it", gate(label, agent="ktkit:" + fm, model="opus", tpath=tpath, **S) is None)
        check("O5 ... another alias is not compared (the transcript can lag a /model switch)",
              gate(label, agent="ktkit:" + fm, model="haiku", tpath=tpath, **S) is None)
        why = gate(label, agent="ktkit:" + fm, tpath=os.path.join(tmp, "none.jsonl"), **S)
        check("O5 an unreadable transcript still needs a model", why and "opus, sonnet, haiku or fable" in why, why)
        odd = transcript(os.path.join(tmp, "odd.jsonl"), "custom-model-x")
        check("O5 a session on a model no alias names passes none", gate(label, agent="ktkit:" + fm, tpath=odd, **S) is None)
        synth = transcript(os.path.join(tmp, "synth.jsonl"), "claude-opus-5-5")
        with io.open(synth, "a") as fh:
            fh.write(json.dumps({"type": "assistant", "message": {"model": "<synthetic>", "content": []}}) + "\n")
            fh.write('["assistant"]\n')
        why = gate(label, agent="ktkit:" + fm, tpath=synth, **S)
        check("O5 a synthetic entry and a JSON array are skipped", why and "(opus)" in why, why)
        guard = "ktkit:minimal-diff-guard"
        why = gate(label, agent=guard, model="opus", tpath=tpath, **S)
        check("O5 a ktkit agent declaring an effort must be passed the caller's", why and "must pass effort `high`" in why,
              why)
        check("O5 ... and passes with it", gate(label, agent=guard, model="opus", effort="high", tpath=tpath, **S) is None)
        io.open(os.path.join(run_dir, "agents.json"), "w").write(json.dumps(
            {"agents": [{"name": "api-builder", "scope": "project", "effort": None},
                        {"name": "deep-builder", "scope": "user", "effort": "low"}], "plugins": {}}))
        why = gate(label, agent="deep-builder", effort="high", tpath=tpath, **S)
        check("O5 an owner's agent declaring an effort gets none, even the caller's (R18)", why and "R18" in why, why)
        why = gate(label, agent="api-builder", model="opus", tpath=tpath, **S)
        check("O5 an owner's agent gets no model (R18)", why and "R18" in why, why)
        check("O5 an owner's agent with nothing passes", gate(label, agent="api-builder", tpath=tpath, **S) is None)
        off_label, _out = register(KTKIT_ORCHESTRATE="off")
        check("O5 off lets anything through",
              gate(off_label, model="haiku", effort="max", tpath=tpath, KTKIT_ORCHESTRATE="off") is None)
        tier_label, _out = register(KTKIT_ORCHESTRATE="tier")
        why = gate(tier_label, tpath=tpath, **S)
        check("O5 a registration made under tier is refused once share is in force, with a new key",
              why and "registered under orchestrate tier" in why and "new --key" in why, why)
        why = gate(off_label, tpath=tpath, **S)
        check("O5 a registration made under off is refused once share is in force",
              why and "registered under orchestrate off" in why, why)
        check("O5 off is silent even for a registration of another mode and another agent",
              gate(tier_label, agent="api-builder", model="haiku", tpath=tpath, KTKIT_ORCHESTRATE="off") is None)
        rc, out = run(DLOG, "--base", run_dir, "--agent", "x", "--agent-type", "general-purpose", "--wave", "05",
                      "--cell", "junior", "--repo", repo, "--data", data, "--payload-file", payload,
                      KTKIT_ORCHESTRATE="tier")
        bound = [l for l in out.splitlines() if l.startswith("ktkit-cell:")][0]
        check("O5 off is silent for a registration bound to another agent",
              gate(bound, agent="api-builder", tpath=tpath, KTKIT_ORCHESTRATE="off") is None)
        check("O5 ... which tier refuses", "resolved to agent `general-purpose`" in (gate(bound, agent="api-builder",
              tpath=tpath, KTKIT_ORCHESTRATE="tier") or ""))
        sw = os.path.join(data, "config.json")
        saved_sw = io.open(sw).read() if os.path.isfile(sw) else None
        io.open(sw, "w").write("{broken")
        why = gate(label, effort="low", tpath=tpath, **S)
        check("O5 a broken switch does not switch the share checks off when the mode is known",
              why and "session's effort" in why, why)
        check("O5 a broken switch with no mode set anywhere lets the call through (the mode is a guess)",
              gate(label, model="haiku", effort="max", tpath=tpath) is None)
        if saved_sw is None:
            os.remove(sw)
        else:
            io.open(sw, "w").write(saved_sw)
        import dispatch_label
        fake = os.path.join(tmp, "fakeplugin")
        os.makedirs(os.path.join(fake, "agents"))
        for name, text in (("c1", "---\nmodel: \"opus\" # pinned\n---\n"), ("c2", "---\nmodel: 'opus\n---\n"),
                           ("c3", "---\nmodel: \"a # b\"\n---\n"), ("c4", "---\nmodel: opus\n"),
                           ("c5", "---\nother:\n  model: opus\n---\n"), ("c6", "---\nmodel: \"inherit\" junk\n---\n"),
                           ("c7", "---\nmodel: 'it''s'\n---\n"), ("c8", "---\nmodel: \"inher\\u0069t\"\n---\n"),
                           ("c9", "---\nmodel: \"s\\onnet\"\n---\n"),
                           ("c10", "---\nmodel: \"s\\x6fnnet\"\n---\n"),
                           ("c11", "---\ndescription: \"a \\\\U00110000 b\"\nmodel: sonnet\n---\n")):
            io.open(os.path.join(fake, "agents", name + ".md"), "w").write(text)
        saved_root, dispatch_label.ROOT = dispatch_label.ROOT, fake
        try:
            got = [dispatch_label.ktkit_agent_model("ktkit:c%d" % i) for i in range(1, 12)]
        finally:
            dispatch_label.ROOT = saved_root
        check("O5 frontmatter: comment after quotes, unclosed quote, # inside quotes, unclosed block, nested key, "
              "text after a closing quote, a doubled single quote, a \\u escape, a bad escape",
              got == ["opus", None, "a # b", None, None, None, "it's", None, None, "sonnet", "sonnet"], got)
        io.open(sw, "w").write(json.dumps({"orchestrate": "share", "rev": 1}))
        yml(repo, "orchestrate: off\n")
        ymlp = os.path.join(repo, ".claude", "claude", "models.yml")
        os.chmod(ymlp, 0)
        try:
            unreadable = not os.access(ymlp, os.R_OK)
            check("O5 an unreadable repository pin above a `share` switch lets the call through",
                  not unreadable or gate(label, effort="low", tpath=tpath) is None)
        finally:
            os.chmod(ymlp, 0o644)
            yml(repo, "")
            if saved_sw is None:
                os.remove(sw)
            else:
                io.open(sw, "w").write(saved_sw)

        # O6
        base = os.path.join(tmp, "plan")
        os.makedirs(base)
        prepo = os.path.join(tmp, "plan-repo")
        os.makedirs(prepo)
        io.open(os.path.join(base, "execution.yml"), "w").write(
            "W1:\n  action: A08\n  level: senior\n  files: a.py\n  parallel_group: g1\n  attempts: []\n"
            "W2:\n  action: A08\n  level: junior\n  files: b.py\n  parallel_group: g1\n  attempts:\n"
            "    - {n: 1, engine: codex, cell: junior, verdict: gate-fail, profile: 1}\n"
            "    - {n: 2, engine: codex, cell: junior, verdict: gate-fail, profile: 1}\n"
            "    - {n: 3, engine: codex, cell: junior, verdict: gate-fail, profile: 1}\n"
            "R1:\n  action: A05\n  level: senior\n  parallel_group: g1\n  attempts: []\n"
            "W3:\n  action: A08\n  level: nonsense\n  files: c.py\n  parallel_group: g1\n  attempts:\n"
            "    - {n: 1, engine: codex, cell: junior, verdict: gate-fail, profile: 1}\n"
            "    - {n: 2, engine: codex, cell: junior, verdict: gate-fail, profile: 2}\n"
            "    - {n: 3, engine: codex, cell: junior, verdict: gate-fail, profile: 1}\n"
            "W4:\n  action: A08\n  files: d.py\n  parallel_group: g1\n  attempts:\n"
            "    - {n: 1, engine: codex, cell: junior, verdict: pass, profile: 1}\n"
            "Q5:\n  action: A02\n  parallel_group: g1\n  attempts:\n"
            "    - {n: 1, engine: codex, cell: junior, verdict: gate-fail, profile: 1}\n")
        snap = {"claude": {"state": "OK", "percent": 80}, "codex": {"state": "OK", "percent": 10}}
        rows, rc, out = plan_rows(base, prepo, os.path.join(base, "nodata"), snap, "g1", "--engine", "auto",
                                  KTKIT_ORCHESTRATE="share")
        w1 = rows.get("W1") or {}
        check("O6 share: a writer's level senior does not hold it on Claude; the row carries the mode and config",
              w1.get("engine") == "codex" and w1.get("orchestrate") == "share" and w1.get("model") == "config"
              and "-m" not in (w1.get("argv") or ["-m"]), w1)
        check("O6 share: three failures stop the task", (rows.get("W2") or {}).get("engine") == "stop"
              and "orchestrate share" in rows["W2"].get("reason", ""), rows.get("W2"))
        check("O6 share: a ruling stays on Claude, on the session's pair",
              (rows.get("R1") or {}).get("engine") == "claude" and rows["R1"].get("model") == "session", rows.get("R1"))
        check("O6 share: a bad level is not read; three failures on mixed profiles stop the task",
              (rows.get("W3") or {}).get("engine") == "stop", rows.get("W3"))
        check("O6 share: a retry keeps Codex although its cell is named for the other engine",
              (rows.get("Q5") or {}).get("engine") == "codex" and "retry keeps" in rows["Q5"].get("reason", ""),
              rows.get("Q5"))
        rows, rc, out = plan_rows(base, prepo, os.path.join(base, "nodata"), snap, "g1", "--engine", "auto",
                                  "--profile", "2", KTKIT_ORCHESTRATE="share")
        check("O6 share: a task passed on another profile stays done, a stopped one stays stopped",
              rows["W4"]["engine"] == "done" and rows["W2"]["engine"] == "stop", (rows.get("W4"), rows.get("W2")))
        rows, rc, out = plan_rows(base, prepo, os.path.join(base, "nodata"), snap, "g1", "--engine", "codex",
                                  KTKIT_ORCHESTRATE="off")
        dispatch = [r for r in rows.values() if r.get("engine") != "done"]
        check("O6 off: every dispatch line is claude, reason orchestrate off, never raised or stopped",
              dispatch and all(r.get("engine") == "claude" and r.get("reason", "").startswith("orchestrate off")
                               and r.get("model") == "session" for r in dispatch) and rows["W1"].get("mode") == "claude",
              out)
        rows, rc, out = plan_rows(base, prepo, os.path.join(base, "nodata"), snap, "g1", "--engine", "auto",
                                  KTKIT_ORCHESTRATE="tier")
        check("O6 tier unchanged: W1 at level senior stays on Claude on its cell's pair",
              rows["W1"]["engine"] == "claude" and rows["W1"]["model"] not in ("session", "config"), rows["W1"])

        # O7
        yml(prepo, "balance: percent\n")
        rows, rc, out = plan_rows(base, prepo, os.path.join(base, "nodata"), snap, "g1", "--engine", "auto",
                                  KTKIT_ORCHESTRATE="tier")
        check("O7 a pinned balance reaches the rows with its source",
              rows["W1"].get("balance") == "percent" and rows["W1"].get("balance_source") == "repo", rows["W1"])
        rows, rc, out = plan_rows(base, prepo, os.path.join(base, "nodata"), snap, "g1", "--engine", "auto",
                                  "--balance", "pace", KTKIT_ORCHESTRATE="tier")
        check("O7 --balance wins over the pin", rows["W1"].get("balance") == "pace"
              and rows["W1"].get("balance_source") == "flag", rows["W1"])
        paced = {"claude": {"state": "OK", "percent": 20, "kind": "session", "minutes": 270},
                 "codex": {"state": "OK", "percent": 30, "window_minutes": 10080, "resets_at": time.time() + 5040 * 60}}
        bbase = os.path.join(tmp, "balance")
        os.makedirs(bbase)
        io.open(os.path.join(bbase, "execution.yml"), "w").write(
            "B1:\n  action: A08\n  level: junior\n  files: e.py\n  parallel_group: g1\n  attempts: []\n")
        rows, rc, out = plan_rows(bbase, prepo, os.path.join(bbase, "nodata"), paced, "g1", "--engine", "auto",
                                  KTKIT_ORCHESTRATE="tier")
        check("O7 the pinned percent rule decides with both sides ok", rows["B1"]["engine"] == "claude", rows["B1"])
        rows, rc, out = plan_rows(bbase, prepo, os.path.join(bbase, "nodata"), paced, "g1", "--engine", "auto",
                                  "--balance", "pace", KTKIT_ORCHESTRATE="tier")
        check("O7 pace decides when the flag says so", rows["B1"]["engine"] == "codex"
              and "by pace" in rows["B1"]["reason"], rows["B1"])
        rc, out = run(MODELS, "balance", "sideways", "--repo", repo, "--data", data)
        check("O7 a bad balance is refused", rc == 2 and "BAD-BALANCE" in out, out)

        # O8
        rc, out = run(MODELS, "doctor", "--repo", repo, "--data", data, KTKIT_ORCHESTRATE="share")
        check("O8 doctor reports the mode and checks no lead pair",
              "INFO  orchestrate: share (source: env)" in out and "SKIP  lead model and effort" in out
              and "`senior` expects" not in out and ("INFO  codex models: orchestrate share" in out
                                                     or "SKIP  codex: not on PATH" in out), out)
        rc, out = run(MODELS, "doctor", "--repo", repo, "--data", data, "--lead-model", "custom-x",
                      KTKIT_ORCHESTRATE="share")
        check("O8 doctor names a session model no alias names", "SKEW  lead model: `custom-x` has no alias" in out, out)
        row = {"agent_type": "general-purpose", "requested": {}, "model": "claude-opus-5-5", "effort": "high"}
        conf = {"model": "session", "effort": "session"}
        check("O8 cost_log: a session pair is neither off its pair nor short of a field",
              not cost_log.off_pair(row, conf) and not cost_log.pass_incomplete(row, conf))

        # O9
        todo = os.path.join(repo, "todo-share")
        os.makedirs(todo)
        io.open(os.path.join(todo, "todo.yml"), "w").write(
            "T1:\n  what: Change the export handler\n  action: A08\n  files: src/x.py\n  needs: files\n  size: large\n"
            "  parallel_group: g1\n  status: todo\n  attempts: []\n"
            "T2:\n  what: Name the cause\n  action: A05\n  needs: conversation\n  size: small\n"
            "  parallel_group: g2\n  status: todo\n  attempts: []\n")
        rc, out = run(LEAD, "check", todo, KTKIT_ORCHESTRATE="share")
        check("O9 share: a list without levels passes", rc == 0 and out.startswith("OK  orchestrate share"), out)
        rc, out = run(LEAD, "check", todo, KTKIT_ORCHESTRATE="tier")
        check("O9 tier: the same list is refused for its levels", rc == 1 and "level" in out, out)
        rc, out = run(LEAD, "check", todo, KTKIT_ORCHESTRATE="off")
        check("O9 off: check exits 3", rc == 3 and "ORCHESTRATE-OFF" in out, out)
        rc, out = run(LEAD, "init", "--repo", repo, "--task", "two things", KTKIT_ORCHESTRATE="off")
        check("O9 off: init exits 3 and makes nothing", rc == 3 and not os.path.isdir(
            os.path.join(repo, ".claude", "claude", "lead")), out)
        rc, out = run(LEAD, "init", "--repo", repo, "--task", "two things", KTKIT_ORCHESTRATE="share")
        check("O9 share: init names the mode, then the directory",
              rc == 0 and out.splitlines()[0].startswith("ORCHESTRATE  share") and os.path.isdir(out.splitlines()[-1]),
              out)
        lead_run = out.splitlines()[-1]
        rc, out = run(LEAD, "check", lead_run, KTKIT_ORCHESTRATE="off")
        check("O9 off: an empty list exits 3 too", rc == 3 and "ORCHESTRATE-OFF" in out, out)
        check("O9 init records the repository", json.load(io.open(os.path.join(lead_run, "lead.json")))["repo"]
              == os.path.realpath(repo))
        yml(repo, "orchestrate: share\n")
        moved = os.path.join(tmp, "moved")
        shutil.copytree(todo, moved)
        rc, out = run(LEAD, "check", moved)
        check("O9 a list outside the repository reads the mode of its own directory (off by default)",
              rc == 3 and "ORCHESTRATE-OFF" in out, out)
        rc, out = run(LEAD, "check", moved, "--repo", repo)
        check("O9 --repo names the repository whose mode applies", rc == 0 and "orchestrate share" in out, out)
        yml(repo, "")

        # O10
        mbase = os.path.join(tmp, "mode")
        os.makedirs(os.path.join(mbase, "briefs"))
        io.open(os.path.join(mbase, "execution.yml"), "w").write(
            "Q1:\n  action: A02\n  needs: files\n  parallel_group: g1\n  attempts: []\n")
        io.open(os.path.join(mbase, "briefs", "Q1.md"), "w").write("Question: where is x?\n")
        rows, rc, out = plan_rows(mbase, prepo, os.path.join(mbase, "nodata"), snap, "g1", "--engine", "codex",
                                  KTKIT_ORCHESTRATE="share")
        check("O10 the plan sends Q1 to codex under share", rows["Q1"]["engine"] == "codex", out)
        rc, out = run(ROUTE, "run", "--base", mbase, "--group", "g1", "--briefs", os.path.join(mbase, "briefs"),
                      "--repo", prepo, "--data", os.path.join(mbase, "nodata"), KTKIT_ORCHESTRATE="off")
        res = [json.loads(l) for l in out.splitlines() if l.startswith("{")]
        check("O10 run refuses a share plan once orchestrate is off, before any call",
              res and res[0].get("outcome") == "not-run" and "orchestrate is now off" in res[0].get("reason", ""), out)
        rc, out = run(ROUTE, "one", "--decision", "--role", "resolver", "--brief", os.path.join(mbase, "briefs", "Q1.md"),
                      "--task", "Q1", "--base", mbase, "--repo", prepo, KTKIT_ORCHESTRATE="tier")
        check("O10 one --decision refuses it under another mode", rc == 2 and "MODE-CHANGED" in out, out)
        import preflight
        stub = os.path.join(tmp, "bin")
        os.makedirs(stub)
        io.open(os.path.join(stub, "codex"), "w").write("#!/bin/sh\necho called > %s\nexit 0\n"
                                                         % os.path.join(tmp, "codex-called"))
        os.chmod(os.path.join(stub, "codex"), 0o755)
        saved = dict(os.environ)
        try:
            os.environ.update(KTKIT_ORCHESTRATE="off", PATH=stub + os.pathsep + os.environ.get("PATH", ""))
            res = preflight.check_executor(prepo, tmp)
        finally:
            os.environ.clear()
            os.environ.update(saved)
        check("O10 the executor preflight makes no Codex call under off",
              res and res[0].status == "SKIP" and "orchestrate off" in res[0].detail
              and not os.path.exists(os.path.join(tmp, "codex-called")), [(r.status, r.detail) for r in res])

        import route
        row = {"orchestrate": "share"}
        os.environ["KTKIT_ORCHESTRATE"] = "share"
        same = route.mode_changed(row, prepo, None)
        os.environ["KTKIT_ORCHESTRATE"] = "off"
        moved_on = route.mode_changed(row, prepo, None)
        os.environ.pop("KTKIT_ORCHESTRATE", None)
        check("O10 a switch made while `run` runs is seen before the call (read again at each step)",
              same is None and "orchestrate is now off" in (moved_on or ""), (same, moved_on))

        # O12 -- the re-reads inside `run_one` and the preflight, driven through their real code paths
        import argparse
        import threading
        import codex_quota
        rows, rc, out = plan_rows(mbase, prepo, os.path.join(mbase, "nodata"), snap, "g1", "--engine", "codex",
                                  KTKIT_ORCHESTRATE="share")
        io.open(os.path.join(mbase, "execution.yml"), "w").write(
            "Q1:\n  action: A02\n  needs: files\n  parallel_group: g1\n  attempts: []\n")
        rows, rc, out = plan_rows(mbase, prepo, os.path.join(mbase, "nodata"), snap, "g1", "--engine", "codex",
                                  KTKIT_ORCHESTRATE="share")
        q1 = rows["Q1"]
        real_script, real_remove = route.script, route.os.remove
        args = argparse.Namespace(base=mbase, data=None, group="g1", timeout=30, remote=None, branch=None)
        fake_bin = os.path.join(tmp, "bin-run")
        os.makedirs(fake_bin)
        calls = os.path.join(tmp, "codex-run-calls")
        io.open(os.path.join(fake_bin, "codex"), "w").write("#!/bin/sh\necho launched >> %s\nexit 0\n" % calls)
        os.chmod(os.path.join(fake_bin, "codex"), 0o755)

        def launched_count():
            return len(io.open(calls).read().splitlines()) if os.path.exists(calls) else 0

        def drive(flip_after, flip=("KTKIT_ORCHESTRATE", "off"), mode="share", line=None):
            if os.path.exists(calls):
                os.remove(calls)
            res = {}

            def flip_now():
                if flip[0] == "yml":
                    yml(prepo, flip[1])
                else:
                    os.environ[flip[0]] = flip[1]

            def fake_script(name, *xs, **kw):
                rc_, text_ = real_script(name, *xs, **kw)
                if name == flip_after:
                    flip_now()
                return rc_, text_

            def fake_remove(path):
                if flip_after == "cleanup" and path == q1["stream"]:
                    flip_now()
                return real_remove(path)

            class FlipIO(object):
                def __getattr__(self, name):
                    return getattr(io, name)

                @staticmethod
                def open(path, *xs, **kw):
                    if flip_after == "open-stream" and path == (line or q1)["stream"]:
                        flip_now()
                    return io.open(path, *xs, **kw)
            route.script, route.os.remove, route.io = fake_script, fake_remove, FlipIO()
            saved_path = os.environ.get("PATH", "")
            os.environ["PATH"] = fake_bin + os.pathsep + saved_path
            os.environ["KTKIT_ORCHESTRATE"] = mode
            try:
                row = dict(line or q1, key="Q1-a%s-%s-%s" % (q1.get("attempt"), flip_after.split(".")[0], flip[0]))
                route.run_one(row, args, os.path.join(mbase, "briefs", "Q1.md"), [], res,
                              {"lock": threading.Lock(), "out": None})
            finally:
                route.script, route.os.remove, route.io = real_script, real_remove, io
                os.environ["PATH"] = saved_path
                os.environ.pop("KTKIT_ORCHESTRATE", None)
                yml(prepo, "")
            return res
        res = drive("route.py")
        check("O12 off between the brief and the registration: not-run, nothing launched",
              res.get("outcome") == "not-run" and "orchestrate is now off" in res.get("reason", "") and not launched_count(), res)
        res = drive("dispatch_log.py")
        check("O12 off after the registration: claude, nothing launched",
              res.get("outcome") == "claude" and "after this line was registered" in res.get("reason", "")
              and not launched_count(), res)
        res = drive("cleanup")
        check("O12 off while the old answers are cleaned: the guard after the files open stops it",
              res.get("outcome") == "claude" and not launched_count(), res)
        res = drive("open-stream")
        check("O12 off while the stream file opens: the guard after the files open stops it",
              res.get("outcome") == "claude" and not launched_count(), res)
        res = drive("never")
        check("O12 ... and with nothing switched the call is launched", res.get("exit") == 0 and launched_count() == 1, res)
        rows_t, rc, out = plan_rows(mbase, prepo, os.path.join(mbase, "nodata"), snap, "g1", "--engine", "codex",
                                    KTKIT_ORCHESTRATE="tier")
        qt = rows_t["Q1"]
        res = drive("route.py", flip=("yml", "%s:\n  codex.%s: %s low\n" % (qt["cell"], qt["profile"], qt["model"])),
                    mode="tier", line=qt)
        check("O12 tier: the cell's pair changed after the brief (same mode) -- not-run, nothing launched",
              res.get("outcome") == "not-run" and "resolves to" in res.get("reason", "") and not launched_count(), res)
        stub_bin = os.path.join(tmp, "bin2")
        os.makedirs(stub_bin)
        io.open(os.path.join(stub_bin, "codex"), "w").write("#!/bin/sh\necho called > %s\nexit 0\n"
                                                            % os.path.join(tmp, "codex-called-2"))
        os.chmod(os.path.join(stub_bin, "codex"), 0o755)
        saved, real_read = dict(os.environ), codex_quota.read

        def flipping_read():
            os.environ["KTKIT_ORCHESTRATE"] = "off"
            return {"state": "OK", "percent": 10}
        try:
            os.environ.update(KTKIT_ORCHESTRATE="share", PATH=stub_bin + os.pathsep + os.environ.get("PATH", ""))
            codex_quota.read = flipping_read
            res = preflight.check_executor(prepo, tmp)
        finally:
            codex_quota.read = real_read
            os.environ.clear()
            os.environ.update(saved)
        check("O12 the preflight reads the mode again right before the call",
              res and res[0].status == "SKIP" and not os.path.exists(os.path.join(tmp, "codex-called-2")),
              [(r.status, r.detail) for r in res])
        real_open = getattr(preflight, "open", None)

        def flipping_open(path, *xs, **kw):
            if str(path).endswith("stream.jsonl"):
                os.environ["KTKIT_ORCHESTRATE"] = "off"
            return io.open(path, *xs, **kw)
        try:
            os.environ.update(KTKIT_ORCHESTRATE="share", PATH=stub_bin + os.pathsep + os.environ.get("PATH", ""))
            codex_quota.read = lambda: {"state": "OK", "percent": 10}
            preflight.open = flipping_open
            res = preflight.check_executor(prepo, tmp)
        finally:
            codex_quota.read = real_read
            if real_open is None:
                del preflight.open
            else:
                preflight.open = real_open
            os.environ.clear()
            os.environ.update(saved)
        check("O12 the preflight: off while its stream opens -- no call",
              res and res[0].status == "SKIP" and not os.path.exists(os.path.join(tmp, "codex-called-2")),
              [(r.status, r.detail) for r in res])
        rc_ = route.call_codex(["true"], os.path.join(tmp, "nope", "brief"), os.path.join(tmp, "s"), os.path.join(tmp, "e"),
                               5, lambda: "orchestrate is now off")
        check("O12 a file that will not open, with the mode changed, is GUARDED (not an exit code)",
              rc_ == route.GUARDED and route.GUARDED not in (0, -2, 124, 127), rc_)
        rc_ = route.call_codex(["true"], os.path.join(tmp, "nope", "brief"), os.path.join(tmp, "s"), os.path.join(tmp, "e"),
                               5, lambda: None)
        check("O12 ... with the mode unchanged it is OPEN_FAILED with its cause, not 127",
              isinstance(rc_, tuple) and rc_[0] == route.OPEN_FAILED and "nope" in rc_[1], rc_)
        sw2 = os.path.join(tmp, "data-ws")
        os.makedirs(sw2)
        io.open(os.path.join(sw2, "config.json"), "w").write(json.dumps({"orchestrate": " share "}))
        check("O12 the last read normalises the switch like Context does", models.orchestrate_now(prepo, sw2) == "share"
              and models.Context(prepo, None, sw2).orchestrate == "share")
        real_ctx = models.Context

        def moving_ctx(*xs, **kw):
            c = real_ctx(*xs, **kw)
            yml(prepo, "balance: percent\n")          # a write while the configuration is being read
            return c
        models.Context = moving_ctx
        os.environ["KTKIT_ORCHESTRATE"] = "share"
        try:
            why = route.mode_changed({"orchestrate": "share", "cell": "junior"}, prepo, None)
        finally:
            models.Context = real_ctx
            os.environ.pop("KTKIT_ORCHESTRATE", None)
            yml(prepo, "")
        check("O12 a write while the last read runs is seen (the configuration stamp)",
              "changed while it was read" in (why or ""), why)
        import cost_log as cl
        led = os.path.join(tmp, "ledgers")
        os.makedirs(led)

        def section(lines):
            io.open(os.path.join(led, "route.jsonl"), "w").write("\n".join(json.dumps(x) for x in lines) + "\n")
            return "\n".join(cl.routing_section(led))
        old_route = {"kind": "route", "group": "g1", "task": "T", "engine": "claude", "at": "2026-01-01T00:00:00"}
        new_mark = {"kind": "plan", "group": "g1", "plan_id": "p2", "tasks": [], "orchestrate": "off",
                    "orchestrate_source": "repo", "at": "2026-01-02T00:00:00"}
        check("O12 cost.md: a ledger of markers only names its mode", "Orchestrate: off (repo)." in section([new_mark]))
        check("O12 cost.md: an old ledger followed by new markers keeps the old mode first",
              "Orchestrate: tier (before 8.2.0) → off (repo)." in section([old_route, new_mark]))
        same_sec = [dict(old_route, at="2026-01-03T00:00:00", orchestrate="share", orchestrate_source="env"),
                    dict(new_mark, at="2026-01-03T00:00:00")]
        check("O12 cost.md: two plans in the same second keep the ledger's order",
              "Orchestrate: share (env) → off (repo)." in section(same_sec), section(same_sec))

        # O11
        rc, out = run(os.path.join(ROOT, "scripts", "cost_log.py"), "render", "--base", base)
        cost = io.open(os.path.join(base, "cost.md")).read() if os.path.isfile(os.path.join(base, "cost.md")) else ""
        check("O11 cost.md names the modes of the run's plans", "Orchestrate: share (env)" in cost and "off (env)" in cost,
              cost[-800:])
        io.open(os.path.join(mbase, "execution.yml"), "w").write(
            "Q1:\n  action: A02\n  needs: files\n  parallel_group: g1\n  status: done\n  attempts: []\n")
        plan_rows(mbase, prepo, os.path.join(mbase, "nodata"), snap, "g1", "--engine", "codex", KTKIT_ORCHESTRATE="share")
        plan_rows(mbase, prepo, os.path.join(mbase, "nodata"), snap, "g9", "--engine", "codex", KTKIT_ORCHESTRATE="off")
        run(os.path.join(ROOT, "scripts", "cost_log.py"), "render", "--base", mbase)
        cost = io.open(os.path.join(mbase, "cost.md")).read() if os.path.isfile(os.path.join(mbase, "cost.md")) else ""
        check("O11 an empty plan and a plan of finished tasks still record their mode",
              "→ off (env)" in cost, cost[-600:])
        rbase = os.path.join(tmp, "record")
        os.makedirs(rbase)
        run(MODELS, "record", "--base", rbase, "--step", "01", "--repo", repo, "--data", data, KTKIT_ORCHESTRATE="tier")
        rc, out = run(MODELS, "record", "--base", rbase, "--step", "02", "--repo", repo, "--data", data,
                      KTKIT_ORCHESTRATE="share")
        rec = json.load(io.open(os.path.join(rbase, "models.json")))
        check("O11 record writes the mode and the effective pairs, and says when the mode changed",
              "CHANGED  orchestrate tier -> share" in out and rec["steps"][-1]["orchestrate"] == "share"
              and rec["steps"][-1]["cells"]["junior.claude"] == "session session", out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(CONFIG, ignore_errors=True)
    print("\n%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
