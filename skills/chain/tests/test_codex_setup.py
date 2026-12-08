#!/usr/bin/env python3
"""The Codex side of the role contracts, and one brief delegated outside a run (G16).

  CS1  the Codex plugin manifest carries the Claude manifest's version, ships `codex/skills/`
       with the eight contracts, and the Codex marketplace lists it from the repository root
  CS2  `l2` is a dry run until --apply; --apply writes the eight copies and their version marks;
       `status` and `skill-line` then report them; an edited copy is SKEW; ~/.codex/skills is refused
  CS3  `l1` without --apply prints the two `codex plugin` commands and runs nothing
  CS4  an installed Codex plugin is read from the Codex home: same version OK, older SKEW
  CS5  prereq-gate lets `codex-setup` start without superpowers; `delegate` stays gated
  CS6  a role directory or file that is a link, or resolves outside the skills dir, is refused and untrusted
  DG3  a delegated brief is closed; one directory per call; a resolver's cell is its action's
  CS7  a hard-linked target is replaced; a broken marker spoils one role; one marketplace's cache
  DG2  the delegate skill's commands use only flags the subcommands accept; the Codex brief comes from the plan row
  DG1  `delegate.py prepare` writes a one-task run the router reads; a junior task is at least R1;
       a missing brief or an unknown role is refused

Run:  python3 skills/chain/tests/test_codex_setup.py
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
SETUP = os.path.join(ROOT, "scripts", "codex_setup.py")
DELEGATE = os.path.join(ROOT, "scripts", "delegate.py")
ROUTE = os.path.join(ROOT, "scripts", "route.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import codex_setup  # noqa: E402

DROP = ("KTKIT_ORCHESTRATE", "KTKIT_BALANCE", "CLAUDE_PLUGIN_DATA", "KTKIT_PROFILE", "KTKIT_ENGINE", "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE",
        "CLAUDE_PLUGIN_OPTION_MODEL_ENGINE")
failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def run(script, *args, **env):
    e = {k: v for k, v in os.environ.items() if k not in DROP}
    e.update(env)
    p = subprocess.run([sys.executable, script] + list(args), capture_output=True, text=True, env=e,
                       stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout + p.stderr


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="codex-setup-"))
    try:
        # CS1
        claude = json.load(io.open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"))
        codex = json.load(io.open(os.path.join(ROOT, ".codex-plugin", "plugin.json"), encoding="utf-8"))
        market = json.load(io.open(os.path.join(ROOT, ".agents", "plugins", "marketplace.json"), encoding="utf-8"))
        check("CS1 the Codex manifest carries the plugin's version", codex.get("version") == claude.get("version"),
              (codex.get("version"), claude.get("version")))
        skills = os.path.join(ROOT, codex.get("skills", ""))
        roles = sorted(d for d in os.listdir(skills) if os.path.isfile(os.path.join(skills, d, "SKILL.md")))
        check("CS1 it ships the eight role contracts", roles == sorted("ktkit-" + r for r in codex_setup.ROLES), roles)
        entry = (market.get("plugins") or [{}])[0]
        check("CS1 the marketplace lists the plugin from the repository root",
              entry.get("name") == codex.get("name") and entry.get("source") == "./", entry)

        # CS2
        dest = os.path.join(tmp, "skills")
        rc, out = run(SETUP, "l2", "--skills-dir", dest)
        check("CS2 l2 without --apply writes nothing", rc == 0 and not os.path.exists(dest) and "dry run" in out, out)
        rc, out = run(SETUP, "l2", "--skills-dir", dest, "--apply")
        marks = [io.open(os.path.join(dest, "ktkit-" + r, ".ktkit-version")).read().strip() for r in codex_setup.ROLES]
        check("CS2 --apply writes the eight copies and their version marks",
              rc == 0 and marks == [claude["version"]] * len(codex_setup.ROLES), (rc, out, marks))
        rc, out = run(SETUP, "status", "--skills-dir", dest, "--codex-home", os.path.join(tmp, "nohome"))
        check("CS2 status reports them current", out.startswith("OK    codex role skills (L2)"), out)
        rc, out = run(SETUP, "skill-line", "--role", "resolver", "--skills-dir", dest)
        check("CS2 skill-line names the installed skill", rc == 0 and out.strip() == "$ktkit-resolver", out)
        io.open(os.path.join(dest, "ktkit-worker", "SKILL.md"), "a").write("\nedited by hand\n")
        rc, out = run(SETUP, "status", "--skills-dir", dest, "--codex-home", os.path.join(tmp, "nohome"))
        check("CS2 an edited copy is SKEW", out.startswith("SKEW") and "worker" in out, out)
        rc, out = run(SETUP, "skill-line", "--role", "worker", "--skills-dir", dest)
        check("CS2 and its skill line falls back to L0", rc == 1 and "NONE" in out, out)
        home = os.path.join(tmp, "home")
        os.makedirs(home)
        rc, out = run(SETUP, "l2", "--skills-dir", os.path.join(home, ".codex", "skills"), "--apply", HOME=home)
        check("CS2 ~/.codex/skills is refused", rc == 2 and "REFUSED" in out
              and not os.path.exists(os.path.join(home, ".codex", "skills")), out)

        # CS3
        rc, out = run(SETUP, "l1", PATH="/nonexistent")
        check("CS3 l1 without --apply prints the two commands and runs nothing",
              rc == 0 and "codex plugin marketplace add" in out and "codex plugin add ktkit@" in out
              and "dry run" in out, out)

        # CS4
        ch = os.path.join(tmp, "codex-home")
        man = os.path.join(ch, "plugins", "cache", "ktkit", "ktkit", claude["version"], ".codex-plugin")
        os.makedirs(man)
        io.open(os.path.join(man, "plugin.json"), "w").write(json.dumps({"name": "ktkit", "version": claude["version"]}))
        io.open(os.path.join(ch, "config.toml"), "w").write('[plugins."ktkit@%s"]\nenabled = true\n' % market["name"])
        rows = dict((c, (s, d)) for s, c, d in codex_setup.doctor_rows(dest, ch))
        check("CS4 an installed, enabled plugin of this version is OK", rows["codex plugin (L1)"][0] == "OK", rows)
        io.open(os.path.join(man, "plugin.json"), "w").write(json.dumps({"name": "ktkit", "version": "0.0.1"}))
        rows = dict((c, (s, d)) for s, c, d in codex_setup.doctor_rows(dest, ch))
        check("CS4 an older one is SKEW", rows["codex plugin (L1)"][0] == "SKEW", rows)

        # CS5
        gate = io.open(os.path.join(ROOT, "hooks", "prereq-gate.py"), encoding="utf-8").read()
        exempt = gate.split("EXEMPT = (", 1)[1].split(")", 1)[0]
        check("CS5 codex-setup is exempt from the prerequisite gate, delegate is not",
              '"codex-setup"' in exempt and '"delegate"' not in exempt, exempt)

        # DG1
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)
        subprocess.run(["git", "init", "-q", repo], check=True)
        brief = os.path.join(repo, "brief.md")
        io.open(brief, "w").write("files: a.py\ninterfaces: none\nacceptance: a.py prints 1\n"
                                  "test: none — one line\nverify: python3 a.py\n")
        rc, out = run(DELEGATE, "prepare", "--brief", brief, "--role", "worker", "--repo", repo, "--tier", "R0",
                      "--files", "a.py")
        base = out.strip()
        ex = io.open(os.path.join(base, "execution.yml")).read() if rc == 0 else ""
        check("DG1 prepare writes a one-task run under the artifact root",
              rc == 0 and base.startswith(os.path.join(repo, ".claude", "claude", "delegate"))
              and "D1:" in ex and "action: A08" in ex and "parallel_group: g1" in ex
              and os.path.isfile(os.path.join(base, "brief.md")), (rc, out, ex))
        check("DG1 a junior task is at least R1", "tier: R1" in ex, ex)
        readings = os.path.join(tmp, "readings.json")
        io.open(readings, "w").write(json.dumps({"claude": {"state": "OK", "percent": 20},
                                                 "codex": {"state": "OK", "percent": 10}}))
        rc, out = run(ROUTE, "plan", "--base", base, "--group", "g1", "--engine", "claude", "--readings", readings,
                      "--repo", repo, "--data", os.path.join(tmp, "data"), CLAUDE_CONFIG_DIR=tmp)
        line = json.loads(out.strip().splitlines()[-1]) if rc == 0 else {}
        check("DG1 the router reads it", line.get("task") == "D1" or line.get("action") == "A08", out[-300:])
        rc, out = run(DELEGATE, "prepare", "--brief", os.path.join(repo, "missing.md"), "--role", "worker",
                      "--repo", repo)
        check("DG1 a missing brief is refused", rc == 2 and "REFUSED" in out, out)
        rc, out = run(DELEGATE, "prepare", "--brief", brief, "--role", "poet", "--repo", repo)
        check("DG1 an unknown role is refused", rc == 2, out)
        # DG3 -- the audit of G13-G17: closed briefs only, one directory per call, a reader's cell is its action's
        open_brief = os.path.join(repo, "open.md")
        io.open(open_brief, "w").write("not a closed brief\n")
        rc, out = run(DELEGATE, "prepare", "--brief", open_brief, "--role", "worker", "--repo", repo)
        check("DG3 a worker brief missing slots is refused before any run is made", rc == 2 and "MISSING-SLOT" in out, out)
        rc1, out1 = run(DELEGATE, "prepare", "--brief", brief, "--role", "worker", "--repo", repo)
        rc2, out2 = run(DELEGATE, "prepare", "--brief", brief, "--role", "worker", "--repo", repo)
        check("DG3 two delegations in one second get two directories", rc1 == 0 and rc2 == 0 and out1 != out2, (out1, out2))
        q = os.path.join(repo, "q.md")
        io.open(q, "w").write("Question: where is X defined?\nPaths you may read: src/\n")
        rc, out = run(DELEGATE, "prepare", "--brief", q, "--role", "resolver", "--repo", repo)
        exr = io.open(os.path.join(out.strip(), "execution.yml")).read() if rc == 0 else ""
        check("DG3 a resolver task carries no level, so its cell is its action's", rc == 0 and "level:" not in exr, exr)
        rc, out = run(ROUTE, "plan", "--base", out.strip(), "--group", "g1", "--engine", "claude", "--readings", readings,
                      "--repo", repo, "--data", os.path.join(tmp, "data"), CLAUDE_CONFIG_DIR=tmp)
        row = json.loads(out.strip().splitlines()[-1]) if rc == 0 else {}
        check("DG3 the router puts the resolver on junior.find", row.get("cell") == "junior.find", out[-300:])
        # CS7 -- a hard link, a broken marker, another marketplace
        dest8 = os.path.join(tmp, "skills8")
        run(SETUP, "l2", "--skills-dir", dest8, "--apply")
        outside = os.path.join(tmp, "outside.txt")
        io.open(outside, "w").write("fixture\n")
        target = os.path.join(dest8, "ktkit-resolver", "SKILL.md")
        os.remove(target)
        os.link(outside, target)
        io.open(os.path.join(dest8, "ktkit-resolver", ".ktkit-version"), "w").write("0.0.0\n")
        run(SETUP, "l2", "--skills-dir", dest8, "--apply")
        check("CS7 a hard-linked target is replaced, never written through", io.open(outside).read() == "fixture\n")
        io.open(os.path.join(dest8, "ktkit-worker", ".ktkit-version"), "wb").write(b"\xff\xfe")
        st = codex_setup.l2_state(dest8)
        check("CS7 a broken marker spoils its role only", st["worker"].startswith("unsafe") and st["resolver"] == "current", st)
        home9 = os.path.join(tmp, "home9")
        mk = codex_setup.marketplace_name()
        for market, ver in ((mk, codex_setup.version()), ("zzz-other", "0.0.1")):
            d = os.path.join(home9, "plugins", "cache", market, "ktkit", ver, ".codex-plugin")
            os.makedirs(d)
            io.open(os.path.join(d, "plugin.json"), "w").write(json.dumps({"version": ver}))
        check("CS7 only this marketplace's cache is read", codex_setup.l1_state(home9)[0] == codex_setup.version(),
              codex_setup.l1_state(home9))
        # CS6 -- a role target that is a link, or resolves elsewhere, is never written or trusted
        dest6 = os.path.join(tmp, "skills6")
        os.makedirs(dest6)
        elsewhere = os.path.join(tmp, "elsewhere")
        os.makedirs(elsewhere)
        os.symlink(elsewhere, os.path.join(dest6, "ktkit-worker"))
        rc, out = run(SETUP, "l2", "--skills-dir", dest6, "--apply")
        check("CS6 a linked role directory refuses the whole write", rc == 2 and "UNSAFE" in out and not os.listdir(elsewhere), out)
        st6 = codex_setup.l2_state(dest6)
        check("CS6 status calls it unsafe, and the brief keeps the contract",
              st6["worker"].startswith("unsafe") and codex_setup.skill_line("worker", dest6) is None, st6)
        dest7 = os.path.join(tmp, "skills7")
        run(SETUP, "l2", "--skills-dir", dest7, "--apply")
        os.remove(os.path.join(dest7, "ktkit-critic", "SKILL.md"))
        os.symlink(os.path.join(elsewhere), os.path.join(dest7, "ktkit-critic", "SKILL.md"))
        check("CS6 a linked SKILL.md inside a role is unsafe", codex_setup.l2_state(dest7)["critic"].startswith("unsafe"))

        # DG2 -- every command the delegate skill gives uses only flags its script's subcommand accepts
        import re
        body = io.open(os.path.join(ROOT, "skills", "delegate", "SKILL.md"), encoding="utf-8").read().replace("\\\n", " ")
        bad = []
        for m in re.finditer(r'python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/([a-z_]+\.py)"([^\n`]*)', body):
            words = m.group(2).split()
            sub = words[0] if words and not words[0].startswith("-") else None
            rc, h = run(os.path.join(ROOT, "scripts", m.group(1)), *([sub] if sub else []), "--help")
            for flag in re.findall(r"(?<![\w-])--[a-z][a-z0-9-]+", m.group(2)):
                if flag not in h:
                    bad.append("%s %s: %s" % (m.group(1), sub or "", flag))
        check("DG2 the delegate skill passes only flags its scripts' subcommands accept", not bad, bad)
        check("DG2 the Codex brief is composed from the plan row", "one --decision" in body)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
