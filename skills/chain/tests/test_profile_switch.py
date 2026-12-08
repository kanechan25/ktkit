#!/usr/bin/env python3
"""One command flips the model profile for the whole plugin, and every session hears it.

`/ktkit:config 1|2` writes the switch from a hook, `--repo` pins one repository,
`--profile` sets one invocation, and every call reads the files again. These are
the promises, each checked against the scripts and hooks themselves.

  S1  six levels, narrow wins: --profile > KTKIT_PROFILE > repo pin > switch > install option > 1
  S2  set/unset write atomically, keep every other key, bump rev; two repositories keep two pins
  S3  the expansion hook: `/ktkit:config 2` writes the switch and hands the table to the skill as context
  S4  `/ktkit:config 2` on a pinned repository warns that this repository does not change
  S5  `--repo` pins, `--repo unset` removes the pin; a bare `/ktkit:config` is left to the skill
  S6  `--profile 2` on another skill prints that invocation's table and writes nothing
  S7  the submit hook: silent on the first prompt and when nothing changed, one notice when the switch moved
  S8  a hand-back or task notification never triggers the submit hook
  S9  an unreadable switch file is reported and ignored, never a crash; the hooks exit 0 on bad input
  S10 the session rules print the model protocol in at most ten lines and record what the session saw
  S11 `models.py record` writes models.json per step and says CHANGED when the profile moved mid-run
  S12 plugin.json registers both hooks and the model_profile option; prereq-gate exempts config
  S13 the switch's rev counts every one of many concurrent sets
  S14 `--profile=2` is read, the last --profile wins, nothing after `--` counts
  S15 a quota-handoff command the quota hook answers never consumes the change notice
  S16 the switch rewritten to the same profile is silent; a repository table change is announced
  S17 a data directory that cannot be written gives a context line, not silence
  S18 a session id with path characters is never turned into a file name
  S19 prereq-gate hands a Skill call's --profile table to the model as context
  S20 the typed command and the Skill tool read --profile with one parser
  S21 a prompt from an active session refreshes its record, so pruning keeps it
  S24 the engine switch: typed `/ktkit:config engine …` is written by the hook; `--engine` is per invocation
  S23 the session sending a prompt is never pruned by it
  S22 settings whose pluginConfigs has the wrong shape never break a command

Run:  python3 skills/chain/tests/test_profile_switch.py
"""
import io
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile

# These checks exercise the cell table: orchestrate is `off` by default since 8.2.0, so they pin `tier`.
os.environ["KTKIT_ORCHESTRATE"] = "tier"

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
MODELS = os.path.join(ROOT, "scripts", "models.py")
SWITCH = os.path.join(ROOT, "hooks", "profile-switch.py")
RULES = os.path.join(ROOT, "hooks", "session-rules.py")
DROP = ("KTKIT_BALANCE", "KTKIT_PROFILE", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE", "CLAUDE_PROJECT_DIR")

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


def models(*args, **kw):
    p = subprocess.run([sys.executable, MODELS] + list(args), capture_output=True, text=True, env=env(**kw),
                       stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout


def hook(script, event, payload, **kw):
    p = subprocess.run([sys.executable, script] + ([event] if event else []), input=json.dumps(payload)
                       if isinstance(payload, dict) else payload, capture_output=True, text=True, env=env(**kw))
    return p.returncode, p.stdout


def profile_of(repo, data, *extra, **kw):
    rc, out = models("resolve", "--cell", "senior", "--repo", repo, "--data", data, *extra, **kw)
    r = json.loads(out) if rc == 0 else {}
    return r.get("profile"), r.get("profile_source")


def main():
    tmp = tempfile.mkdtemp(prefix="profile-switch-")
    try:
        data = os.path.join(tmp, "data")
        repo = os.path.join(tmp, "repo")
        repo2 = os.path.join(tmp, "repo2")
        for d in (data, repo, repo2):
            os.makedirs(d)

        # S1
        check("S1 default is 1", profile_of(repo, data) == (1, "default"))
        check("S1 the install option beats the default",
              profile_of(repo, data, CLAUDE_PLUGIN_OPTION_MODEL_PROFILE="2") == (2, "install"))
        models("set", "2", "--repo", repo, "--data", data)
        check("S1 the switch beats the install option",
              profile_of(repo, data, CLAUDE_PLUGIN_OPTION_MODEL_PROFILE="1") == (2, "user"))
        models("set", "1", "--repo-scope", "--repo", repo)
        check("S1 the repo pin beats the switch", profile_of(repo, data) == (1, "repo"))
        check("S1 KTKIT_PROFILE beats the pin", profile_of(repo, data, KTKIT_PROFILE="2") == (2, "env"))
        check("S1 --profile beats KTKIT_PROFILE", profile_of(repo, data, "--profile", "1", KTKIT_PROFILE="2") == (1, "flag"))
        rc, out = models("show", "--repo", repo, "--data", data, KTKIT_PROFILE="2")
        check("S1 show warns that KTKIT_PROFILE outranks the switch", "overrides the switch" in out, out)

        # S2
        yml = os.path.join(repo, ".claude", "claude", "models.yml")
        io.open(yml, "a").write("junior:\n  claude.2: haiku high\n")
        models("set", "2", "--repo-scope", "--repo", repo)
        text = io.open(yml).read()
        check("S2 the pin replaces the profile line and keeps the rest",
              text.count("profile:") == 1 and "profile: 2" in text and "claude.2: haiku high" in text, text)
        models("unset", "--repo-scope", "--repo", repo)
        text = io.open(yml).read()
        check("S2 unset removes only the profile line", "profile:" not in text and "claude.2: haiku high" in text, text)
        cfg = json.load(io.open(os.path.join(data, "config.json")))
        models("set", "1", "--repo", repo, "--data", data)
        cfg2 = json.load(io.open(os.path.join(data, "config.json")))
        check("S2 each set bumps rev", cfg2["rev"] == cfg["rev"] + 1 and cfg2["profile"] == 1, (cfg, cfg2))
        check("S2 no temporary file is left", not [f for f in os.listdir(data) if ".tmp." in f], os.listdir(data))
        models("set", "2", "--repo-scope", "--repo", repo2)
        check("S2 two repositories keep two pins", profile_of(repo, data) == (1, "user") and profile_of(repo2, data) == (2, "repo"))

        # S3 / S4 / S5
        base = {"hook_event_name": "UserPromptExpansion", "expansion_type": "slash_command", "command_source": "plugin",
                "session_id": "s1", "cwd": repo}
        rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:config", command_args="2"),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""
        check("S3 the hook writes the switch", json.load(io.open(os.path.join(data, "config.json")))["profile"] == 2)
        check("S3 and hands the table over as context", "applied by the hook" in ctx and "senior opus" in ctx, ctx[:200])
        check("S3 in at most ten lines", 0 < len(ctx.strip().splitlines()) <= 10, ctx)
        rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:config", command_args="1", cwd=repo2),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo2)
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""
        check("S4 a pinned repository is warned it does not change", "does NOT change" in ctx and "--repo unset" in ctx, ctx[:300])
        rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:config", command_args="--repo unset", cwd=repo2),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo2)
        check("S5 --repo unset removes the pin", profile_of(repo2, data) == (1, "user"), out)
        rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:config", command_args="2 --repo", cwd=repo2),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo2)
        check("S5 2 --repo pins", profile_of(repo2, data) == (2, "repo"), out)
        rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:config", command_args=""),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S5 a bare /ktkit:config is left to the skill", rc == 0 and out.strip() == "", out)

        # S6
        before = io.open(os.path.join(data, "config.json")).read()
        rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:chain", command_args="req.md --profile 2"),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""
        check("S6 --profile prints that invocation's table", "this invocation only" in ctx and "Profile 2 (source: flag)" in ctx, ctx[:200])
        check("S6 and writes nothing", io.open(os.path.join(data, "config.json")).read() == before)
        rc, out = hook(SWITCH, "expansion", dict(base, command_name="other:skill", command_args="--profile 2"),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S6 another plugin's skill is not touched", out.strip() == "", out)

        # S7 / S8
        sub = {"hook_event_name": "UserPromptSubmit", "session_id": "s7", "cwd": repo, "prompt": "do the thing"}
        rc, out = hook(SWITCH, "submit", sub, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S7 the first prompt of a session is silent", out.strip() == "", out)
        rc, out = hook(SWITCH, "submit", sub, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S7 nothing changed: silent", out.strip() == "", out)
        flip = "1" if json.load(io.open(os.path.join(data, "config.json")))["profile"] == 2 else "2"
        models("set", flip, "--repo", repo, "--data", data)
        rc, out = hook(SWITCH, "submit", dict(sub, prompt="<agent-message from=\"a1\">done</agent-message>"),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S8 a hand-back does not trigger it", out.strip() == "", out)
        rc, out = hook(SWITCH, "submit", dict(sub, prompt="<task-notification>x</task-notification>"),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S8 a task notification does not trigger it", out.strip() == "", out)
        rc, out = hook(SWITCH, "submit", sub, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S7 the next real prompt hears the change once", "model table changed" in out and ("now profile %s" % flip) in out, out)
        rc, out = hook(SWITCH, "submit", sub, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S7 and only once", out.strip() == "", out)

        # S9
        io.open(os.path.join(data, "config.json"), "w").write("{broken")
        rc, out = models("show", "--repo", repo, "--data", data)
        check("S9 an unreadable switch is reported and ignored", rc == 0 and "unreadable" in out, out)
        for script, event in ((SWITCH, "submit"), (SWITCH, "expansion")):
            rc, out = hook(script, event, "{not json", CLAUDE_PLUGIN_DATA=data)
            check("S9 %s %s exits 0 on bad input" % (os.path.basename(script), event), rc == 0 and out == "", out)
        rc, out = models("set", "2", "--repo", repo, "--data", data)
        check("S9 set refuses to write over the unreadable switch", rc == 1 and "WRITE-FAILED" in out
              and io.open(os.path.join(data, "config.json")).read() == "{broken", out)
        os.remove(os.path.join(data, "config.json"))
        models("set", "2", "--repo", repo, "--data", data)

        # S10
        rc, out = hook(RULES, None, {"session_id": "s10", "cwd": repo}, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        block = out[out.index("[ktkit] Model protocol"):].split("\n\n")[0] if "[ktkit] Model protocol" in out else ""
        check("S10 the model protocol is printed", "profile 2 (source: user)" in block, out[-500:])
        check("S10 in at most ten lines", 0 < len(block.strip().splitlines()) <= 10, block)
        check("S10 and the session's view is recorded", os.path.isfile(os.path.join(data, "sessions", "s10.json")))
        rc, out = hook(RULES, None, {"session_id": "s10b"}, CLAUDE_PLUGIN_DATA=os.path.join(tmp, "nowhere"))
        check("S10 nothing readable still gives the default table", rc == 0 and "profile 1 (source: default)" in out, out[-300:])

        # S11
        run = os.path.join(tmp, "chain-run")
        rc, out = models("record", "--base", run, "--step", "00", "--repo", repo, "--data", data)
        check("S11 step 00 is recorded", rc == 0 and out.startswith("PROFILE  2"), out)
        models("set", "1", "--repo", repo, "--data", data)
        rc, out = models("record", "--base", run, "--step", "03", "--repo", repo, "--data", data)
        check("S11 a profile that moved mid-run says CHANGED", out.startswith("CHANGED  profile 2 -> 1"), out)
        rec = json.load(io.open(os.path.join(run, "models.json")))
        check("S11 models.json keeps one entry per step with the table",
              [s["step"] for s in rec["steps"]] == ["00", "03"] and "senior.claude" in rec["steps"][1]["cells"], rec)

        # S12
        manifest = json.load(io.open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"))
        hooks = manifest.get("hooks", {})
        cmds = lambda ev: [h["command"] for e in hooks.get(ev, []) for h in e["hooks"]]
        check("S12 UserPromptExpansion runs profile-switch.py expansion",
              any("profile-switch.py\" expansion" in c for c in cmds("UserPromptExpansion")))
        check("S12 UserPromptSubmit runs profile-switch.py submit",
              any("profile-switch.py\" submit" in c for c in cmds("UserPromptSubmit")))
        opt = manifest.get("userConfig", {}).get("model_profile", {})
        check("S12 the model_profile option offers 1 and 2", opt.get("options") == ["1", "2"] and opt.get("default") == "1", opt)
        gate = io.open(os.path.join(ROOT, "hooks", "prereq-gate.py"), encoding="utf-8").read()
        check("S12 prereq-gate exempts config", re.search(r'EXEMPT = \([^)]*"config"', gate) is not None)
        # S13
        d13 = os.path.join(tmp, "d13")
        os.makedirs(d13)
        procs = [subprocess.Popen([sys.executable, MODELS, "set", str(1 + i % 2), "--repo", repo, "--data", d13],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env()) for i in range(16)]
        for pr in procs:
            pr.wait()
        check("S13 sixteen concurrent sets give rev 16", json.load(io.open(os.path.join(d13, "config.json")))["rev"] == 16)

        # S14
        def flag_ctx(args):
            rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:chain", command_args=args),
                           CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
            return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""
        check("S14 --profile=2 is read", "Profile 2 (source: flag)" in flag_ctx("req.md --profile=2"))
        check("S14 the last --profile wins", "Profile 2 (source: flag)" in flag_ctx("req.md --profile 1 --profile 2"))
        check("S14 nothing after -- counts", flag_ctx("req.md -- --profile 2") == "")

        # S15 / S16
        sub15 = dict(sub, session_id="s15")
        hook(SWITCH, "submit", sub15, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        models("set", "1" if json.load(io.open(os.path.join(data, "config.json")))["profile"] == 2 else "2",
               "--repo", repo, "--data", data)
        rc, out = hook(SWITCH, "submit", dict(sub15, prompt="/ktkit:quota-handoff status"),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S15 a quota-handoff command does not consume the notice", out.strip() == "", out)
        rc, out = hook(SWITCH, "submit", sub15, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S15 the next real prompt still gets it", "model table changed" in out, out)
        current = json.load(io.open(os.path.join(data, "config.json")))["profile"]
        models("set", str(current), "--repo", repo, "--data", data)
        rc, out = hook(SWITCH, "submit", sub15, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S16 the same profile written again is silent", out.strip() == "", out)
        io.open(os.path.join(repo, ".claude", "claude", "models.yml"), "a").write("senior:\n  claude.1: sonnet high\n  claude.2: sonnet medium\n")
        rc, out = hook(SWITCH, "submit", sub15, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S16 a repository table change is announced", "table changed" in out, out)

        # S17
        ro = os.path.join(tmp, "readonly")
        os.makedirs(ro)
        io.open(os.path.join(ro, "config.json"), "w").write('{"profile": 1, "rev": 1}')
        os.chmod(ro, 0o555)
        try:
            rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:config", command_args="2"),
                           CLAUDE_PLUGIN_DATA=ro, CLAUDE_PROJECT_DIR=repo)
            ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""
            check("S17 a write failure is said in the context", "could not write" in ctx or os.access(ro, os.W_OK), ctx)
            rc, out = models("set", "2", "--repo", repo, "--data", ro)
            check("S17 and the CLI says so without a traceback", (rc == 1 and "WRITE-FAILED" in out) or os.access(ro, os.W_OK), out)
        finally:
            os.chmod(ro, 0o755)

        # S18
        for bad in ("../evil", "a\\b", ".hidden", "x" * 200):
            hook(SWITCH, "submit", dict(sub, session_id=bad), CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        names = os.listdir(os.path.join(data, "sessions"))
        check("S18 no session file from a malformed id", all(n.endswith(".json") is False or n[:-5].replace("-", "").replace("_", "").isalnum()
                                                              for n in names if n != ".pruned"), names)

        # S19
        gate = os.path.join(ROOT, "hooks", "prereq-gate.py")
        rc, out = hook(gate, None, {"tool_name": "Skill", "tool_input": {"skill": "ktkit:help", "args": "--profile 2"},
                                    "cwd": repo}, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        add = json.loads(out)["hookSpecificOutput"].get("additionalContext", "") if out.strip() else ""
        check("S19 a Skill call's --profile reaches the model as context", "Profile 2 (source: flag)" in add, out)

        # S20 -- one parser for both surfaces
        for args in ("req.md -- --profile 2", "req.md --profile 1 --profile=2"):
            rc, out = hook(gate, None, {"tool_name": "Skill", "tool_input": {"skill": "ktkit:help", "args": args},
                                        "cwd": repo}, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
            g = json.loads(out)["hookSpecificOutput"].get("additionalContext", "") if out.strip() else ""
            rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:help", command_args=args),
                           CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
            x = json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""
            check("S20 both surfaces read `%s` alike" % args, ("Profile 2 (source: flag)" in g) == ("Profile 2 (source: flag)" in x)
                  and bool(g) == bool(x), (g, x))

        # S21 -- an active session's record is kept from pruning
        sp = os.path.join(data, "sessions", "s-active.json")
        hook(SWITCH, "submit", dict(sub, session_id="s-active"), CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        if os.path.isfile(sp):
            old_t = __import__("time").time() - 3 * 86400
            os.utime(sp, (old_t, old_t))
            hook(SWITCH, "submit", dict(sub, session_id="s-active"), CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        check("S21 a prompt from an active session refreshes its record",
              os.path.isfile(sp) and __import__("time").time() - os.path.getmtime(sp) < 60, sp)

        # S23 -- a session whose record is old enough to prune keeps it when it is the one prompting
        sp2 = os.path.join(data, "sessions", "s-old.json")
        hook(SWITCH, "submit", dict(sub, session_id="s-old"), CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        rec = json.load(io.open(sp2))
        rec["lead_model"] = "claude-opus-5-5"
        io.open(sp2, "w").write(json.dumps(rec))
        old8 = __import__("time").time() - 8 * 86400
        os.utime(sp2, (old8, old8))
        stamp = os.path.join(data, "sessions", ".pruned")
        if os.path.exists(stamp):
            os.utime(stamp, (old8, old8))
        hook(SWITCH, "submit", dict(sub, session_id="s-old"), CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        kept = json.load(io.open(sp2)) if os.path.isfile(sp2) else {}
        check("S23 the prompting session is never pruned by its own prompt", kept.get("lead_model") == "claude-opus-5-5", kept)

        # S24 -- the engine switch, typed: written by the hook; --engine on another skill writes nothing
        rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:config", command_args="engine codex"),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""
        cfg = json.load(io.open(os.path.join(data, "config.json")))
        check("S24 /ktkit:config engine codex is written by the hook", cfg.get("engine") == "codex"
              and "engine codex" in ctx, (ctx, cfg))
        rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:config", command_args="engine auto --repo"),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        yml = io.open(os.path.join(repo, ".claude", "claude", "models.yml")).read()
        check("S24 engine <mode> --repo pins this repository", "engine: auto" in yml, yml)
        hook(SWITCH, "expansion", dict(base, command_name="ktkit:config", command_args="engine --repo unset"),
             CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        yml = io.open(os.path.join(repo, ".claude", "claude", "models.yml")).read()
        check("S24 engine --repo unset removes the pin", "engine:" not in yml, yml)
        before = io.open(os.path.join(data, "config.json")).read()
        rc, out = hook(SWITCH, "expansion", dict(base, command_name="ktkit:help", command_args="--engine auto"),
                       CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""
        check("S24 --engine on another skill is for that invocation only", "engine auto (source: flag)" in ctx
              and io.open(os.path.join(data, "config.json")).read() == before, ctx)
        rc, out = hook(gate, None, {"tool_name": "Skill", "tool_input": {"skill": "ktkit:help", "args": "--engine codex"},
                                    "cwd": repo}, CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)
        add = json.loads(out)["hookSpecificOutput"].get("additionalContext", "") if out.strip() else ""
        check("S24 a Skill call's --engine reaches the model as context", "engine codex (source: flag)" in add, out)
        hook(SWITCH, "expansion", dict(base, command_name="ktkit:config", command_args="engine claude"),
             CLAUDE_PLUGIN_DATA=data, CLAUDE_PROJECT_DIR=repo)

        # S22 -- settings of the wrong shape never break a command
        cfg = os.path.join(tmp, "cfg-bad")
        os.makedirs(cfg)
        io.open(os.path.join(cfg, "settings.json"), "w").write(json.dumps({"pluginConfigs": [{"options": 1}]}))
        rc, out = models("resolve", "--cell", "senior", "--repo", repo, "--data", data, CLAUDE_CONFIG_DIR=cfg)
        check("S22 a pluginConfigs of the wrong shape is ignored", rc == 0 and '"profile"' in out, out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
