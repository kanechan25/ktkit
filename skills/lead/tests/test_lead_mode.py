#!/usr/bin/env python3
"""The lead hook follows `/ktkit:config orchestrate tier|share|off` (8.2.0, RB76): no switch of its own.

  LM1  `off` by default (install and upgrade): the hook adds nothing; under `tier` one short paragraph naming
       the skill, the mode, the source, and asking for a level per item
  LM2  `share` (the switch): the paragraph names share and asks for no level
  LM3  nothing for a slash command, a subagent hand-back, a notification or a system reminder; a short
       continuation ("tiếp tục đi", "ok go on") gets it -- no length threshold (RB69)
  LM4  `off` silences it; a repository pin wins over the switch and names its own off command;
       `orchestrate unset --repo-scope` removes the pin; KTKIT_ORCHESTRATE wins over both and names
       `KTKIT_ORCHESTRATE=off`; CLAUDE_PROJECT_DIR, not the prompt's cwd, decides the repository
  LM5  an `orchestrate:` line in models.yml is not reported as an unknown key; a bad value is reported and the
       valid one kept; a bad value on the command line is refused; the old `lead` command is gone
  LM6  the hook is registered on UserPromptSubmit in plugin.json, every call exits 0 quietly, and its paragraph
       stays under 120 words

Run:  python3 skills/lead/tests/test_lead_mode.py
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
MODELS = os.path.join(ROOT, "scripts", "models.py")
HOOK = os.path.join(ROOT, "hooks", "lead-mode.py")
DROP = ("KTKIT_PROFILE", "KTKIT_ENGINE", "KTKIT_ORCHESTRATE", "KTKIT_BALANCE", "CLAUDE_PLUGIN_DATA",
        "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE", "CLAUDE_PLUGIN_OPTION_MODEL_ENGINE")
failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="lead-mode-"))
    try:
        repo, data = os.path.join(tmp, "repo"), os.path.join(tmp, "data")
        os.makedirs(repo)
        os.makedirs(data)
        subprocess.run(["git", "init", "-q", repo], check=True)
        base = {k: v for k, v in os.environ.items() if k not in DROP}
        base.update(CLAUDE_CONFIG_DIR=os.path.join(tmp, "config"), CLAUDE_PLUGIN_DATA=data)

        def models(*args, **extra):
            e = dict(base, **extra)
            p = subprocess.run([sys.executable, MODELS] + list(args), capture_output=True, text=True, env=e,
                               stdin=subprocess.DEVNULL)
            return p.returncode, p.stdout + p.stderr

        def hook(prompt, **extra):
            e = dict(base, **extra)
            p = subprocess.run([sys.executable, HOOK], input=json.dumps({"prompt": prompt, "cwd": repo,
                                                                         "session_id": "s1"}),
                               capture_output=True, text=True, env=e)
            hook.rcs.append((p.returncode, p.stderr))
            return p.stdout
        hook.rcs = []

        long_prompt = "find out why the export API returns 500 since the deploy"
        check("LM1 off by default (install and upgrade): the hook adds nothing", hook(long_prompt) == "")
        text = hook(long_prompt, KTKIT_ORCHESTRATE="tier")
        check("LM1 tier: the paragraph names the skill, the mode and the source",
              "ktkit:lead" in text and "Orchestrate tier (source: env)" in text, text)
        check("LM1 tier asks for a level per item", "give each a level" in text, text)

        rc, out = models("orchestrate", "share", "--repo", repo, "--data", data)
        check("LM2 orchestrate share sets the switch", rc == 0 and "ORCHESTRATE  share (source: user)" in out, out)
        shared = hook(long_prompt)
        check("LM2 share: the paragraph names share and asks for no level",
              "Orchestrate share (source: user)" in shared and "level" not in shared, shared)

        for name, prompt in (("a slash command", "/ktkit:rca the export API returns 500 since yesterday"),
                             ("a subagent hand-back", "<agent-message from=x>the export API returns 500</agent-message>"),
                             ("a notification", "<task-notification>done, a long enough line</task-notification>"),
                             ("a system reminder", "<system-reminder>a reminder long enough to count</system-reminder>"),
                             ("an empty prompt", "   ")):
            check("LM3 nothing for %s" % name, hook(prompt) == "")
        for prompt in ("tiếp tục đi", "ok go on"):
            check("LM3 a short continuation gets it: %s" % prompt, "ktkit:lead" in hook(prompt))
        check("LM3 the paragraph says a continuation goes on from todo.yml", "todo.yml" in shared, shared)

        rc, out = models("orchestrate", "off", "--repo", repo, "--data", data)
        check("LM4 off on the switch silences the hook", rc == 0 and hook(long_prompt) == "", out)
        rc, out = models("orchestrate", "tier", "--repo-scope", "--repo", repo)
        pinned = hook(long_prompt)
        check("LM4 a repository pin wins over the switch and names its own off command",
              rc == 0 and "ORCHESTRATE  tier (source: repo)" in out and "orchestrate off --repo" in pinned, out + pinned)
        env_text = hook(long_prompt, KTKIT_ORCHESTRATE="share")
        check("LM4 KTKIT_ORCHESTRATE wins over both, and names `KTKIT_ORCHESTRATE=off` as its off switch",
              hook(long_prompt, KTKIT_ORCHESTRATE="off") == "" and "source: env" in env_text
              and "KTKIT_ORCHESTRATE=off" in env_text, env_text)
        other = os.path.join(tmp, "other")
        os.makedirs(os.path.join(other, ".claude", "claude"))
        subprocess.run(["git", "init", "-q", other], check=True)
        io.open(os.path.join(other, ".claude", "claude", "models.yml"), "w").write("orchestrate: off\n")
        check("LM4 CLAUDE_PROJECT_DIR decides the repository, as for the other hooks",
              hook(long_prompt, CLAUDE_PROJECT_DIR=other) == "")
        rc, out = models("orchestrate", "unset", "--repo-scope", "--repo", repo)
        check("LM4 unset removes the pin", rc == 0 and "ORCHESTRATE  off (source: user)" in out
              and hook(long_prompt) == "", out)
        rc, out = models("orchestrate", "unset", "--repo", repo, "--data", data)
        check("LM4 unset without --repo-scope is refused", rc == 2 and "UNSET-WHAT" in out, out)

        yml = os.path.join(repo, ".claude", "claude", "models.yml")
        io.open(yml, "w").write('orchestrate: "share"  # quoted, with a comment\n')
        check("LM5 a quoted orchestrate value with a comment is read", "Orchestrate share (source: repo)"
              in hook(long_prompt))
        io.open(yml, "w").write("orchestrate: tier\norchestrate: typo\n")
        rc, out = models("show", "--repo", repo, "--data", data)
        check("LM5 an orchestrate line is not an unknown key; a bad value is reported and the valid one kept",
              rc == 0 and "top-level `orchestrate`" not in out and "`orchestrate: typo` -- not one of" in out
              and "Orchestrate: tier (source: repo)" in out, out)
        rc, out = models("orchestrate", "maybe", "--repo", repo, "--data", data)
        check("LM5 a bad value is refused", rc == 2 and "BAD-ORCHESTRATE" in out, out)
        rc, out = models("lead", "on", "--repo", repo, "--data", data)
        check("LM5 the old `lead` command is gone", rc == 2 and "invalid choice: 'lead'" in out, out)

        check("LM6 every hook call exited 0 with nothing on stderr", all(rc == 0 and not err for rc, err in hook.rcs),
              hook.rcs)
        manifest = json.load(io.open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"))
        cmds = [h.get("command", "") for e in manifest["hooks"]["UserPromptSubmit"] for h in e.get("hooks", [])]
        check("LM6 the hook is registered on UserPromptSubmit", any("hooks/lead-mode.py" in c for c in cmds), cmds)
        check("LM6 its paragraph stays under 120 words", 0 < len(text.split()) < 120, len(text.split()))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
