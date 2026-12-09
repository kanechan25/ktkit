#!/usr/bin/env python3
"""A labelled dispatch that passes the wrong model, effort or agent does not run.

`hooks/model-gate.py` is the second of the three layers in references/models.md:
resolve, refuse, record. It refuses only what it has measured to be wrong, and
only for ktkit's own labelled dispatches.

  G1  an unlabelled dispatch, or a label whose key the run never registered, passes untouched
  G2  ktkit / built-in agent: a model or an effort that differs from the cell's pair is refused, with the pair
  G3  a registration dispatch_log writes is at the second notch: a missing field is refused; one without
      `require` (an older run) keeps the first notch unless KTKIT_GATE_REQUIRE=1
  G4  a project / user agent: passing a model is refused; its own declared effort may not be overridden;
      without one, only the cell's effort passes
  G5  the agent: a subagent_type other than the one resolved for this dispatch is refused
  G6  the switch is read at the call: after `/ktkit:config 2` the old pair is refused with the new one;
      a `--profile` the invocation registered wins over the switch
  G7  a broken payload, an unknown agent tier or an unreadable run lets the call through, silently
  G8  plugin.json runs the gate on PreToolUse(Agent)
  G10 a linked or slashed run path, an empty field, a resumed agent, the Task name, the registration's
      data directory, an unreadable switch, a compact or very large registry, a stdin left open
  G11 a switch value that is no profile, a registered data dir that is gone, a pair changed under one profile,
      a tail window that starts on a whole line
  G9  the step-05 worker: registered on its level's cell, raised with --escalated-from, refused when it
      leaves out its pair; the dispatch superpowers composes itself is not asked for fields
  G12 a chain phase on `senior`: registered as general-purpose it passes on the cell's pair as before; registered
      as the project agent `agents.py` resolved for `phase`, it is refused only a model, and must be that agent

Run:  python3 skills/chain/tests/test_model_gate.py
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

# These checks exercise the cell table: orchestrate is `off` by default since 8.2.0, so they pin `tier`.
os.environ["KTKIT_ORCHESTRATE"] = "tier"

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
GATE = os.path.join(ROOT, "hooks", "model-gate.py")
DLOG = os.path.join(ROOT, "scripts", "dispatch_log.py")
MODELS = os.path.join(ROOT, "scripts", "models.py")
DROP = ("KTKIT_BALANCE", "KTKIT_PROFILE", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE", "KTKIT_GATE_REQUIRE")

failures = []
ISOLATED_CONFIG = __import__("tempfile").mkdtemp(prefix="ktkit-config-")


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


def register(base, repo, cell, payload, *extra, **kw):
    p = subprocess.run([sys.executable, DLOG, "--base", base, "--agent", "x", "--wave", "05", "--cell", cell,
                        "--repo", repo, "--payload-file", payload] + list(extra),
                       capture_output=True, text=True, env=env(**kw))
    return [l for l in p.stdout.splitlines() if l.startswith("ktkit-cell:")][0]


def gate(label, agent="general-purpose", model=None, effort=None, raw=None, **kw):
    ti = {"subagent_type": agent, "prompt": label + "\nDo the task.", "description": "t"}
    if model:
        ti["model"] = model
    if effort:
        ti["effort"] = effort
    payload = raw if raw is not None else json.dumps({"tool_name": "Agent", "tool_input": ti})
    p = subprocess.run([sys.executable, GATE], input=payload, capture_output=True, text=True, env=env(**kw))
    out = p.stdout.strip()
    if not out:
        return p.returncode, None
    return p.returncode, json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="model-gate-"))
    try:
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)
        base = os.path.join(tmp, "run")
        payload = os.path.join(tmp, "p.txt")
        io.open(payload, "w").write("brief\n")
        label = register(base, repo, "junior", payload)

        # G1
        check("G1 an unlabelled dispatch passes", gate("no label", model="opus", effort="max") == (0, None))
        check("G1 an unregistered key passes", gate("ktkit-cell: junior key=nope run=%s" % base, model="opus")[1] is None)

        # G2
        rc, why = gate(label, model="sonnet", effort="medium")
        check("G2 the cell's own pair passes", rc == 0 and why is None, why)
        rc, why = gate(label, model="opus", effort="medium")
        check("G2 a wrong model is refused, naming the pair", why and "passes model `opus`" in why and "`sonnet` · `medium`" in why, why)
        rc, why = gate(label, model="sonnet", effort="high")
        check("G2 a wrong effort is refused", why and "passes effort `high`" in why, why)
        rc, why = gate(label, agent="ktkit:minimal-diff-guard", model="haiku")
        check("G2 the same holds for ktkit's own agents", why and "passes model `haiku`" in why, why)

        # G3
        old = os.path.join(tmp, "old-run")
        os.makedirs(old)
        io.open(os.path.join(old, "dispatch.jsonl"), "w").write(json.dumps(
            {"key": "k-old", "cell": "junior", "agent": "x", "profile": 1, "profile_source": "default", "repo": repo}) + "\n")
        old_label = "ktkit-cell: junior key=k-old run=%s" % old
        check("G3 a registration without `require` keeps the first notch", gate(old_label)[1] is None)
        rc, why = gate(old_label, model="sonnet", KTKIT_GATE_REQUIRE="1")
        check("G3 KTKIT_GATE_REQUIRE=1 turns the second notch on for it", why and "must pass model and effort" in why, why)
        rc, why = gate(label, model="sonnet")
        check("G3 a registration dispatch_log writes is at the second notch", why and "must pass model and effort" in why, why)

        # G4
        state = {"agents": [{"name": "api-builder", "scope": "project", "effort": None},
                            {"name": "deep-builder", "scope": "user", "effort": "xhigh"}], "plugins": {}}
        io.open(os.path.join(base, "agents.json"), "w").write(json.dumps(state))
        rc, why = gate(label, agent="api-builder", model="sonnet")
        check("G4 passing a model to a project agent is refused", why and "do not pass a model" in why, why)
        rc, why = gate(label, agent="deep-builder", effort="medium")
        check("G4 a declared effort may not be overridden", why and "declares `effort: xhigh`" in why, why)
        check("G4 an agent with a declared effort passes without one", gate(label, agent="deep-builder")[1] is None)
        rc, why = gate(label, agent="api-builder", effort="low")
        check("G4 without a declared effort, only the cell's effort passes", why and "the cell's effort is `medium`" in why, why)
        check("G4 the cell's effort passes", gate(label, agent="api-builder", effort="medium")[1] is None)

        # G5
        key = label.split("key=")[1].split()[0]
        io.open(os.path.join(base, "agents-resolved.jsonl"), "w").write(json.dumps(
            {"key": key, "agent": "api-builder", "slot": "worker", "source": "auto"}) + "\n")
        rc, why = gate(label, agent="general-purpose")
        check("G5 an agent other than the resolved one is refused", why and "resolved to agent `api-builder`" in why, why)
        check("G5 the resolved agent passes", gate(label, agent="api-builder", effort="medium")[1] is None)
        label2 = register(base, repo, "senior", payload, "--agent-type", "superpowers:requesting-code-review",
                          "--slot", "reviewer")
        check("G5 the superpowers reviewer's own dispatch is not refused", gate(label2, agent="general-purpose")[1] is None)
        label2b = register(base, repo, "senior", payload, "--agent-type", "superpowers:other-skill", "--slot", "critic")
        rc, why = gate(label2b, agent="general-purpose")
        check("G5 another superpowers name, or another slot, is not exempt", why and "resolved to agent" in why, why)

        # G6
        data = os.path.join(tmp, "data")
        label3 = register(base, repo, "senior", payload, CLAUDE_PLUGIN_DATA=data)
        check("G6 the profile-1 pair passes", gate(label3, model="opus", effort="high", CLAUDE_PLUGIN_DATA=data)[1] is None)
        subprocess.run([sys.executable, MODELS, "set", "2", "--repo", repo, "--data", data], capture_output=True, env=env())
        rc, why = gate(label3, model="opus", effort="high", CLAUDE_PLUGIN_DATA=data)
        check("G6 after the switch a registration on the old profile must be made again", why and "register it again" in why.lower(), why)
        label3b = register(base, repo, "senior", payload, CLAUDE_PLUGIN_DATA=data)
        rc, why = gate(label3b, model="opus", effort="high", CLAUDE_PLUGIN_DATA=data)
        check("G6 after the switch the old pair is refused with the new one", why and "`opus` · `medium`" in why, why)
        label4 = register(base, repo, "senior", payload, "--profile", "1", CLAUDE_PLUGIN_DATA=data)
        check("G6 a registered --profile wins over the switch",
              gate(label4, model="opus", effort="high", CLAUDE_PLUGIN_DATA=data)[1] is None)

        # G7
        rc, why = gate(label, raw="{broken")
        check("G7 a broken payload passes silently", rc == 0 and why is None)
        label5 = register(base, repo, "junior", payload)
        check("G7 an agent of unknown tier passes without fields", gate(label5, agent="mystery-agent")[1] is None)
        rc, why = gate(label5, agent="mystery-agent", effort="low")
        check("G7 an agent of unknown tier is not given an effort", why and "does not describe" in why, why)
        os.remove(os.path.join(base, "dispatch.jsonl"))
        check("G7 a run whose registry vanished passes", gate(label, model="opus")[1] is None)

        # G9 -- the step-05 worker is a labelled dispatch with the full contract
        base = os.path.join(tmp, "run9")
        register(base, repo, "junior", payload, "--slot", "worker", "--task", "T03", "--attempt", "1")
        w_mid = register(base, repo, "middle.write", payload, "--slot", "worker", "--task", "T03", "--attempt", "3",
                         "--escalated-from", "junior")
        rows = [json.loads(l) for l in io.open(os.path.join(base, "dispatch.jsonl"), encoding="utf-8")]
        check("G9 every registration carries require", len(rows) == 2 and all(r.get("require") is True for r in rows), rows)
        check("G9 a raised worker passes its new cell's pair", gate(w_mid, model="opus", effort="medium")[1] is None)
        rc, why = gate(w_mid, model="sonnet", effort="medium")
        check("G9 a raised worker sent on the old cell's model is refused", why and "passes model `sonnet`" in why, why)
        rc, why = gate(w_mid, model="opus")
        check("G9 a worker that leaves out its effort is refused", why and "must pass model and effort" in why, why)
        rc, why = gate(w_mid)
        check("G9 a worker that passes nothing is refused", why and "must pass model and effort" in why, why)
        row = [json.loads(l) for l in io.open(os.path.join(base, "dispatch.jsonl"), encoding="utf-8")][-1]
        check("G9 the raise is recorded on the registration", row.get("escalated_from") == "junior" and row.get("attempt") == "3", row)
        p = subprocess.run([sys.executable, DLOG, "--base", base, "--agent", "x", "--wave", "05", "--cell", "senior",
                            "--repo", repo, "--payload-file", payload, "--escalated-from", "intern"],
                           capture_output=True, text=True, env=env())
        check("G9 an unknown --escalated-from cell is refused", p.returncode == 2 and "UNKNOWN-CELL" in p.stdout, p.stdout)
        label_sp = register(base, repo, "senior", payload, "--agent-type", "superpowers:requesting-code-review",
                            "--slot", "reviewer")
        check("G9 the dispatch superpowers composes itself is not asked for fields",
              gate(label_sp, agent="general-purpose")[1] is None)

        # G10 -- what the G5/G6 audit found
        base = os.path.join(tmp, "run10")
        lab = register(base, repo, "junior", payload)
        key10 = lab.split("key=")[1].split()[0]
        link = os.path.join(tmp, "via-link")
        os.symlink(tmp, link)
        check("G10 a run named through a linked parent is not a registration",
              gate(lab.replace("run=" + tmp, "run=" + link), model="opus")[1] is None)
        check("G10 a run named with a trailing slash is not a registration", gate(lab + "/", model="opus")[1] is None)
        rc, why = gate(lab, raw=json.dumps({"tool_name": "Agent", "tool_input": {
            "subagent_type": "general-purpose", "model": "", "effort": "medium", "prompt": lab + "\nx"}}))
        check("G10 a model present but empty is refused", why and "passes model ``" in why, why)
        rc, why = gate(lab, raw=json.dumps({"tool_name": "Agent", "tool_input": {"resume": "a1", "prompt": lab + "\nx"}}))
        check("G10 a resumed agent is left alone", why is None, why)
        rc, why = gate(lab, raw=json.dumps({"tool_name": "Task", "tool_input": {
            "subagent_type": "general-purpose", "model": "opus", "effort": "medium", "prompt": lab + "\nx"}}))
        check("G10 the Task name is gated like Agent", why and "passes model `opus`" in why, why)
        data10 = os.path.join(tmp, "data10")
        subprocess.run([sys.executable, MODELS, "set", "2", "--repo", repo, "--data", data10], capture_output=True, env=env())
        lab_d = register(base, repo, "senior", payload, "--data", data10)
        check("G10 the gate reads the data directory the registration used",
              gate(lab_d, model="opus", effort="medium")[1] is None)
        data11 = os.path.join(tmp, "data11")
        os.makedirs(data11)
        lab_b = register(base, repo, "senior", payload, CLAUDE_PLUGIN_DATA=data11)
        io.open(os.path.join(data11, "config.json"), "w").write("{broken")
        check("G10 an unreadable switch lets the call through",
              gate(lab_b, model="sonnet", effort="max", CLAUDE_PLUGIN_DATA=data11)[1] is None)
        data12 = os.path.join(tmp, "data12")
        os.makedirs(data12)
        lab_v = register(base, repo, "senior", payload, CLAUDE_PLUGIN_DATA=data12)
        io.open(os.path.join(data12, "config.json"), "w").write('{"profile": "damaged"}')
        check("G11 a switch holding a value that is not a profile lets the call through",
              gate(lab_v, model="sonnet", effort="max", CLAUDE_PLUGIN_DATA=data12)[1] is None)
        data13 = os.path.join(tmp, "data13")
        os.makedirs(data13)
        lab_g = register(base, repo, "senior", payload, "--data", data13)
        shutil.rmtree(data13)
        check("G11 a registered data directory that is gone lets the call through",
              gate(lab_g, model="sonnet", effort="max")[1] is None)
        repo14 = os.path.join(tmp, "repo14")
        os.makedirs(os.path.join(repo14, ".claude", "claude"))
        lab_p = register(base, repo14, "senior", payload)
        io.open(os.path.join(repo14, ".claude", "claude", "models.yml"), "w").write("senior:\n  claude.1: sonnet high\n")
        rc, why = gate(lab_p, model="sonnet", effort="high")
        check("G11 a pair changed under the same profile must be registered again", why and "register it again" in why.lower(), why)
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import dispatch_label
        edge = os.path.join(tmp, "edge.txt")
        io.open(edge, "w").write("first line\nlast\n")
        check("G11 a tail window that starts on a whole line keeps it",
              dispatch_label.read_capped(edge, limit=len("last\n"), tail=True) == "last\n",
              dispatch_label.read_capped(edge, limit=len("last\n"), tail=True))
        compact = os.path.join(tmp, "run-compact")
        os.makedirs(compact)
        io.open(os.path.join(compact, "dispatch.jsonl"), "w").write(json.dumps(
            {"key": "k-c", "cell": "junior", "profile": 1, "profile_source": "default", "repo": repo, "require": True},
            separators=(",", ":")) + "\n")
        rc, why = gate("ktkit-cell: junior key=k-c run=%s" % compact, model="opus", effort="medium")
        check("G10 a compact JSON registry row is read", why and "passes model `opus`" in why, why)
        big = os.path.join(tmp, "run-big")
        os.makedirs(big)
        with io.open(os.path.join(big, "dispatch.jsonl"), "w") as fh:
            filler = json.dumps({"key": "f", "cell": "junior", "pad": "x" * 1000}) + "\n"
            for _ in range(17 * 1024):
                fh.write(filler)
            fh.write(json.dumps({"key": "k-late", "cell": "junior", "profile": 1, "profile_source": "default",
                                 "repo": repo, "require": True}) + "\n")
        rc, why = gate("ktkit-cell: junior key=k-late run=%s" % big, model="opus", effort="medium")
        check("G10 a key past the first 16 MiB of the registry is still found", why and "passes model `opus`" in why, why)
        import time as _t
        proc = subprocess.Popen([sys.executable, GATE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env())
        proc.stdin.write(json.dumps({"tool_name": "Agent", "tool_input": {"prompt": lab, "model": "opus"}}).encode())
        proc.stdin.flush()
        t0 = _t.time()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
        proc.stdin.close()
        check("G10 a stdin that never closes does not hold the gate", _t.time() - t0 < 3, _t.time() - t0)

        # G12 -- the phase slot (no change in the gate: an owner's agent is an owner's agent)
        prun = os.path.join(tmp, "phase-run")
        lp = register(prun, repo, "senior", payload, "--agent-type", "general-purpose", "--slot", "phase-01")
        pair = {"model": "opus", "effort": "high"}          # senior on profile 1, as the G2 pair is junior's
        rc, why = gate(lp, model=pair.get("model"), effort=pair.get("effort"))
        check("G12 a general-purpose phase on its cell's pair passes", pair and why is None, (pair, why))
        io.open(os.path.join(prun, "agents.json"), "w").write(json.dumps(
            {"agents": [{"name": "proj-analyst", "scope": "project", "effort": None}], "plugins": {}}))
        io.open(os.path.join(prun, "agents-resolved.jsonl"), "w").write(json.dumps(
            {"key": "phase-03-a1", "agent": "proj-analyst", "slot": "phase-03", "source": "map"}) + "\n")
        lp3 = register(prun, repo, "senior", payload, "--agent-type", "proj-analyst", "--slot", "phase-03",
                       "--key", "phase-03-a1")
        rc, why = gate(lp3, agent="proj-analyst", model=pair.get("model"), effort=pair.get("effort"))
        check("G12 a project phase agent is refused a model", why and "do not pass a model" in why, why)
        check("G12 and passes with the cell's effort", gate(lp3, agent="proj-analyst", effort=pair.get("effort"))[1] is None)
        rc, why = gate(lp3, agent="general-purpose", effort=pair.get("effort"))
        check("G12 general-purpose in its place is refused", why and "resolved to agent `proj-analyst`" in why, why)
        lp4 = register(prun, repo, "senior", payload, "--agent-type", "proj-analyst", "--slot", "phase-04")
        rc, why = gate(lp4, agent="general-purpose", effort=pair.get("effort"))
        check("G12 without --record, the registered --agent-type alone holds the agent",
              why and "resolved to agent `proj-analyst`" in why, why)
        check("G12 and a second phase dispatch gets its own key, as before", lp4 != lp3 and "key=d-" in lp4, lp4)

        # G8
        manifest = json.load(io.open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"))
        cmds = [h["command"] for e in manifest["hooks"].get("PreToolUse", []) if e.get("matcher") == "Agent|Task" for h in e["hooks"]]
        check("G8 PreToolUse(Agent) runs the gate", any("model-gate.py" in c for c in cmds), cmds)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
