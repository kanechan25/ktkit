#!/usr/bin/env python3
"""One table decides which model and effort each cell runs on, and it stays in sync.

`scripts/models.py` turns (cell, engine, profile) into one model and one effort.
The table is useful only if nothing drifts from it: the defaults in the script,
the matrix in `references/models.md`, and every cell a shipped file names.

  M1   the script's defaults are exactly the 9 x 2 matrix of references/models.md
  M2   every one of the 18 entries resolves through the CLI to its default, the hold aside
  M3   codex model IDs have the shape of an ID, claude models are aliases (offline)
  M4   an override of each of the 18 entries wins for that entry only; the hold follows
       an overridden profile 1, and an override of the held or pinned entry is reported, not applied
  M5   profile 2 is never stronger than profile 1, compared by (model class, effort)
  M6   every cell a shipped file names exists in the table -- and the scan does catch a bad one
  M7   precedence: --profile > KTKIT_PROFILE > models.yml > default 1; a bad env or repo value
       is skipped and reported, a bad flag is refused with exit 2
  M8   a malformed models.yml is reported line by line and never applied to the wrong cell
  M9   a cell asked for on an engine without it maps to that engine's cell; guard has no codex cell
  M10  the Codex command line keeps the rollout (no --ephemeral) and reads the brief from stdin
  M12  every converted dispatch site tells the call to carry the cell's pair (the `pass:` line, or resolve when run directly)
  M16  every skill count in README and plugin.json matches the skills directory
  M15  a repository's `unhold:` opens the held entry there only
  M14  every dispatch_log --cell command names --agent-type and --data; resolve --agent-type prints the pass line
  M13  the plan has its own skill (feat-req-plan); the worker runs on its task's level's cell; two failures raise one
       cell, written down, never into profile 1; R3 and the brief rule are in execution.md
  M11  doctor: a clean environment exits 0; CLAUDE_CODE_EFFORT_LEVEL alone makes it exit 1;
       a broken Codex cache or settings file is reported, not a traceback

Run:  python3 skills/chain/tests/test_models.py
"""
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SCRIPT = os.path.join(ROOT, "scripts", "models.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import models  # noqa: E402

# These checks exercise the cell table: orchestrate is `off` by default since 8.2.0, so they pin `tier`.
os.environ["KTKIT_ORCHESTRATE"] = "tier"

failures = []
ISOLATED_CONFIG = __import__("tempfile").mkdtemp(prefix="ktkit-config-")
ENV_KEYS = ("KTKIT_PROFILE", "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE", "CLAUDE_PLUGIN_DATA",
            "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE")
CELL_REF = re.compile(r"ktkit-cell:\s*`?([\w.<>-]+)|--cell(?:\s+|=)`?([\w.<>-]+)")


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def run(*args, env=None, clean=False):
    if clean:
        home = env.pop("HOME")
        e = {"PATH": env.pop("PATH"), "HOME": home, "CLAUDE_CONFIG_DIR": os.path.join(home, ".claude")}
    else:
        e = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
    e.setdefault("CLAUDE_CONFIG_DIR", ISOLATED_CONFIG)
    e.update(env or {})
    p = subprocess.run([sys.executable, SCRIPT] + list(args), capture_output=True, text=True, env=e)
    return p.returncode, p.stdout + p.stderr


def resolve(repo, cell, engine="claude", profile=None, env=None):
    args = ["resolve", "--cell", cell, "--engine", engine, "--repo", repo]
    if profile:
        args += ["--profile", str(profile)]
    rc, out = run(*args, env=env)
    try:
        return rc, json.loads(out) if rc == 0 else out
    except ValueError:
        return rc, out


def write(repo, text):
    d = os.path.join(repo, ".claude", "claude")
    os.makedirs(d, exist_ok=True)
    with io.open(os.path.join(d, "models.yml"), "w", encoding="utf-8") as fh:
        fh.write(text)


def doc_matrix():
    text = io.open(os.path.join(ROOT, "references", "models.md"), encoding="utf-8").read()
    block = text[text.index("## The matrix"):text.index("## Overrides")]
    rows = {}
    for line in block.splitlines():
        m = re.match(r"^\| `([\w.]+)`[^|]*\| (claude|codex) \| `([\w.-]+)` · `(\w+)` \| `([\w.-]+)` · `(\w+)` \|$", line)
        if m:
            rows[(m.group(1), m.group(2))] = {1: (m.group(3), m.group(4)), 2: (m.group(5), m.group(6))}
    return rows


def shipped_files():
    for top in ("skills", "references", "agents", "hooks", "scripts", ".claude-plugin"):
        for root, _dirs, files in os.walk(os.path.join(ROOT, top)):
            if os.sep + "tests" in root:
                continue
            for f in files:
                if f.endswith((".md", ".py", ".json", ".yml", ".yaml")):
                    yield os.path.join(root, f)
    yield os.path.join(ROOT, "README.md")


def cells_named(text):
    out = set()
    for m in CELL_REF.finditer(text):
        cell = (m.group(1) or m.group(2)).strip("`")
        if not cell.startswith("<") and cell not in ("cell",):
            out.add(cell)
    return out


def other_profile_value(engine):
    return ("opus", "max") if engine == "claude" else ("gpt-6.2-sol", "low")


def main():
    for k in ENV_KEYS:
        os.environ.pop(k, None)

    # M1
    doc = doc_matrix()
    check("M1 the document has 9 rows", len(doc) == 9, sorted(doc))
    check("M1 the script has 9 rows", len(models.DEFAULTS) == 9)
    check("M1 script and document agree, cell by cell", doc == models.DEFAULTS,
          [k for k in models.DEFAULTS if doc.get(k) != models.DEFAULTS[k]])

    tmp = tempfile.mkdtemp()
    try:
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)

        # M2
        for (cell, engine), profiles in sorted(models.DEFAULTS.items()):
            for prof in (1, 2):
                rc, r = resolve(repo, cell, engine, prof)
                want = profiles[1] if (cell, engine, prof) in models.HOLD else profiles[prof]
                src = "hold" if (cell, engine, prof) in models.HOLD else "default"
                check("M2 %s.%s.%d resolves to its default" % (cell, engine, prof),
                      rc == 0 and (r["model"], r["effort"], r["source"]) == (want[0], want[1], src), r)
        rc, r = resolve(repo, "junior.find", profile=2)
        check("M2 the held entry names its declared pair", rc == 0 and r.get("declared") == {"model": "haiku", "effort": "high"}, r)

        # M3
        for (cell, engine), profiles in models.DEFAULTS.items():
            for prof, (model, effort) in profiles.items():
                check("M3 %s.%s.%d `%s` has the shape of a %s model" % (cell, engine, prof, model, engine),
                      models.valid_model(engine, model))
                check("M3 %s.%s.%d effort is a known level" % (cell, engine, prof), effort in models.EFFORTS)

        # M4
        for (cell, engine), profiles in sorted(models.DEFAULTS.items()):
            for prof in (1, 2):
                r4 = os.path.join(tmp, "m4-%s-%s-%d" % (cell, engine, prof))
                os.makedirs(r4)
                value = other_profile_value(engine)
                write(r4, "%s:\n  %s.%d: %s %s\n" % (cell, engine, prof, value[0], value[1]))
                rc, r = resolve(r4, cell, engine, prof)
                held = (cell, engine, prof) in models.HOLD or ((cell, engine) in models.PINNED and prof == 2)
                if held:
                    check("M4 %s.%s.%d override is not applied" % (cell, engine, prof),
                          rc == 0 and (r["model"], r["effort"]) != value, r)
                    rc2, out = run("show", "--repo", r4)
                    check("M4 %s.%s.%d and is reported" % (cell, engine, prof), "not applied" in out, out)
                else:
                    check("M4 %s.%s.%d override wins" % (cell, engine, prof),
                          rc == 0 and (r["model"], r["effort"], r["source"]) == (value[0], value[1], "repo"), r)
                other = 2 if prof == 1 else 1
                rc, r = resolve(r4, cell, engine, other)
                untouched = r.get("source") != "repo" or ((cell, engine) in models.PINNED and other == 2) \
                    or (cell, engine, other) in models.HOLD
                check("M4 %s.%s.%d override touches only its own entry" % (cell, engine, prof), rc == 0 and untouched, r)
        r4 = os.path.join(tmp, "m4-hold")
        os.makedirs(r4)
        write(r4, "junior.find:\n  claude.1: opus medium\n")
        rc, r = resolve(r4, "junior.find", profile=2)
        check("M4 the hold follows an overridden profile 1", rc == 0 and (r["model"], r["effort"], r["source"]) == ("opus", "medium", "hold"), r)
        write(r4, "guard:\n  claude.1: opus low\n")
        rc, r = resolve(r4, "guard", profile=2)
        check("M4 the pinned guard follows its profile 1", rc == 0 and (r["model"], r["effort"]) == ("opus", "low"), r)

        # M5
        for (cell, engine), profiles in models.DEFAULTS.items():
            ranks = models.MODEL_RANK[engine]
            p1 = (ranks[profiles[1][0]], models.EFFORT_RANK[profiles[1][1]])
            p2 = (ranks[profiles[2][0]], models.EFFORT_RANK[profiles[2][1]])
            check("M5 %s.%s profile 2 is not stronger than profile 1" % (cell, engine), p2 <= p1, (p1, p2))

        # M6
        named = set()
        for path in shipped_files():
            text = io.open(path, encoding="utf-8", errors="replace").read()
            for cell in cells_named(text):
                named.add((cell, os.path.relpath(path, ROOT)))
        unknown = sorted(x for x in named if x[0] not in models.CELLS)
        check("M6 every cell named in a shipped file is in the table", not unknown, unknown)
        probe = "ktkit-cell: bogus\nrun --cell=nonsense here, and `--cell junior` too"
        check("M6 the scan catches a bad name in both spellings", cells_named(probe) == {"bogus", "nonsense", "junior"},
              cells_named(probe))

        # M7
        repo2 = os.path.join(tmp, "repo2")
        os.makedirs(repo2)
        rc, r = resolve(repo2, "senior")
        check("M7 default is profile 1", rc == 0 and (r["profile"], r["profile_source"]) == (1, "default"), r)
        write(repo2, "profile: 2\n")
        rc, r = resolve(repo2, "senior")
        check("M7 models.yml beats the default", rc == 0 and (r["profile"], r["profile_source"], r["effort"]) == (2, "repo", "medium"), r)
        rc, r = resolve(repo2, "senior", env={"KTKIT_PROFILE": "1"})
        check("M7 KTKIT_PROFILE beats models.yml", rc == 0 and (r["profile"], r["profile_source"]) == (1, "env"), r)
        rc, r = resolve(repo2, "senior", profile=2, env={"KTKIT_PROFILE": "1"})
        check("M7 --profile beats KTKIT_PROFILE", rc == 0 and (r["profile"], r["profile_source"]) == (2, "flag"), r)
        rc, r = resolve(repo2, "senior", env={"KTKIT_PROFILE": "9"})
        check("M7 an invalid KTKIT_PROFILE is skipped", rc == 0 and (r["profile"], r["profile_source"]) == (2, "repo"), r)
        rc, out = run("show", "--repo", repo2, env={"KTKIT_PROFILE": "9"})
        check("M7 and reported", "not 1 or 2" in out, out)
        write(repo2, "profile: three\n")
        rc, r = resolve(repo2, "senior")
        check("M7 an invalid repo profile is skipped", rc == 0 and (r["profile"], r["profile_source"]) == (1, "default"), r)
        rc, out = run("resolve", "--cell", "senior", "--repo", repo2, "--profile", "3")
        check("M7 an invalid --profile is refused with exit 2", rc == 2, (rc, out))
        rc, out = run("show", "--repo", repo2, "--json")
        rows = json.loads(out)["cells"] if rc == 0 else []
        check("M7 show --json puts the profile source on the table, not on each row",
              rows and all("profile_source" not in r for r in rows), out[:200])

        # M8
        bad = os.path.join(tmp, "bad")
        os.makedirs(bad)
        write(bad, "senior:\n  claude.1: opus high\nsneior\n  claude.1: haiku low\n"
                   "junior:\n  claude.3: opus high\n  claude.2: opus\n  claude.2: sonnet medium\n  claude.2: sonnet\n"
                   "  claude.1: definitely-invalid-model xhigh\n  claude.@: opus low\nnosuch:\n  claude.1: opus high\n"
                   "guard:\n  codex.1: gpt-6.2-sol low\n  orphan line\n")
        rc, out = run("show", "--repo", bad)
        check("M8 a malformed top-level line is reported with its number", "models.yml:3:" in out, out)
        check("M8 the indented line under it is not filed under the cell above", "indented under no cell" in out, out)
        rc, r = resolve(bad, "senior")
        check("M8 so senior keeps its own pair", rc == 0 and (r["model"], r["effort"]) == ("opus", "high"), r)
        check("M8 a bad profile key is reported", "a key is <engine>.<profile>" in out, out)
        check("M8 a value without an effort is reported", "a value is `<model> <effort>`" in out, out)
        check("M8 a model outside the Agent tool's aliases is reported", "is not a claude model" in out, out)
        check("M8 a duplicate key is reported", "set again" in out, out)
        check("M8 an unknown cell is reported", "unknown cell `nosuch`" in out, out)
        check("M8 a cell without that engine is reported", "`guard` has no codex cell" in out, out)
        rc, r = resolve(bad, "junior", profile=2)
        check("M8 the last valid duplicate wins, the invalid one is dropped",
              rc == 0 and (r["model"], r["effort"], r["source"]) == ("sonnet", "medium", "repo"), r)
        rc, r = resolve(bad, "junior", profile=1)
        check("M8 an invalid model is not applied", rc == 0 and r["model"] == "sonnet" and r["source"] == "default", r)
        locked = os.path.join(tmp, "locked")
        os.makedirs(locked)
        write(locked, "profile: 2\n")
        path = os.path.join(locked, ".claude", "claude", "models.yml")
        os.chmod(path, 0)
        try:
            readable = os.access(path, os.R_OK)
            rc, out = run("show", "--repo", locked)
            check("M8 an unreadable models.yml is reported, not a traceback",
                  readable or (rc == 0 and "unreadable" in out and "Traceback" not in out), out)
        finally:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)

        # M9
        rc, r = resolve(repo, "middle.find", engine="codex")
        check("M9 middle.find on codex is the codex middle cell", rc == 0 and r["cell"] == "middle" and r["asked"] == "middle.find", r)
        rc, r = resolve(repo, "middle.write", engine="codex")
        check("M9 middle.write on codex is the codex middle cell", rc == 0 and r["cell"] == "middle", r)
        rc, r = resolve(repo, "junior.find", engine="codex", profile=2)
        check("M9 junior.find on codex is the codex junior cell", rc == 0 and (r["cell"], r["model"]) == ("junior", "gpt-6.1-terra"), r)
        rc, r = resolve(repo, "middle")
        check("M9 a claude worker at middle level writes", rc == 0 and r["cell"] == "middle.write", r)
        rc, out = resolve(repo, "guard", engine="codex")
        check("M9 guard has no codex cell", rc == 2 and "NO-CELL" in out, out)

        # M10
        rc, out = run("argv", "--cell", "junior", "--repo", repo, "--out", os.path.join(tmp, "o.txt"),
                      "--sandbox", "workspace-write")
        argv = json.loads(out) if rc == 0 else []
        check("M10 argv starts with codex exec", argv[:2] == ["codex", "exec"], argv)
        check("M10 argv keeps the rollout", "--ephemeral" not in argv, argv)
        check("M10 argv passes the cell's model and effort",
              "-m" in argv and argv[argv.index("-m") + 1] == "gpt-6.2-sol" and 'model_reasoning_effort="medium"' in argv, argv)
        check("M10 argv reads the brief from stdin, writes json", argv[-1:] == ["-"] and "--json" in argv and "-o" in argv, argv)
        check("M10 argv runs in the requested sandbox", "-s" in argv and argv[argv.index("-s") + 1] == "workspace-write", argv)
        rc, out = run("argv", "--cell", "junior", "--repo", repo, "--out", "a b.txt", "--shell")
        check("M10 --shell quotes for a shell", rc == 0 and "'a b.txt'" in out and out.startswith("codex exec"), out)

        # M11
        home = os.path.join(tmp, "home")
        bin_dir = os.path.join(tmp, "bin")
        os.makedirs(os.path.join(home, ".claude"))
        os.makedirs(os.path.join(bin_dir, "codex"))       # a directory called codex is not an executable
        clean_repo = os.path.join(tmp, "clean")
        os.makedirs(clean_repo)
        base_env = {"PATH": bin_dir + os.pathsep + "/usr/bin" + os.pathsep + "/bin", "HOME": home,
                    "KTKIT_ORCHESTRATE": "tier"}
        rc, out = run("doctor", "--repo", clean_repo, env=dict(base_env), clean=True)
        check("M11 a clean environment exits 0", rc == 0, out)
        check("M11 a directory named codex is not Codex", "SKIP  codex" in out, out)
        rc, out = run("doctor", "--repo", clean_repo, env=dict(base_env, CLAUDE_CODE_EFFORT_LEVEL="low"), clean=True)
        check("M11 CLAUDE_CODE_EFFORT_LEVEL alone is a skew", rc == 1 and "SKEW  CLAUDE_CODE_EFFORT_LEVEL" in out, out)
        fake_codex = os.path.join(tmp, "bin2")
        os.makedirs(fake_codex)
        exe = os.path.join(fake_codex, "codex")
        io.open(exe, "w").write("#!/bin/sh\nexit 0\n")
        os.chmod(exe, 0o755)
        codex_home = os.path.join(tmp, "codex-home")
        os.makedirs(codex_home)
        io.open(os.path.join(codex_home, "models_cache.json"), "w").write('{"models": 7}')
        rc, out = run("doctor", "--repo", clean_repo, clean=True,
                      env=dict(base_env, PATH=fake_codex + os.pathsep + "/usr/bin:/bin", CODEX_HOME=codex_home))
        check("M11 a broken Codex cache is a skew, not a traceback", rc == 1 and "SKEW  codex models" in out
              and "Traceback" not in out, out)
        io.open(os.path.join(home, ".claude", "settings.json"), "w").write('{"availableModels": [')
        rc, out = run("doctor", "--repo", clean_repo, env=dict(base_env), clean=True)
        check("M11 an unreadable settings file is not reported as OK", "SKIP  settings caps" in out, out)
        rc, out = run("doctor", "--repo", clean_repo, "--lead-model", "not-opus", env=dict(base_env), clean=True)
        check("M11 a lead model that is not the senior alias is a skew", "SKEW  lead model" in out, out)
        rc, out = run("doctor", "--repo", clean_repo, "--lead-model", "claude-opus-5-5", env=dict(base_env), clean=True)
        check("M11 the senior model ID is recognised", "OK    lead model" in out, out)
        rc, out = run("doctor", "--repo", clean_repo, env=dict(base_env, CLAUDE_EFFORT="low"), clean=True)
        check("M11 a lead effort below senior's is a skew", "SKEW  lead effort" in out, out)
        io.open(os.path.join(codex_home, "models_cache.json"), "w").write(
            '{"models": [{"slug": "gpt-6.2-sol"}, {"slug": "gpt-6.1-terra", "supported_reasoning_levels": []}]}')
        rc, out = run("doctor", "--repo", clean_repo, clean=True,
                      env=dict(base_env, PATH=fake_codex + os.pathsep + "/usr/bin:/bin", CODEX_HOME=codex_home))
        check("M11 a model with no listed efforts cannot be verified", "cannot be verified" in out and rc == 1, out)
        io.open(os.path.join(home, ".claude", "settings.json"), "w").write('[]')
        rc, out = run("doctor", "--repo", clean_repo, env=dict(base_env), clean=True)
        check("M11 a settings file that is not an object is not OK", "SKIP  settings caps" in out, out)
        r21 = os.path.join(tmp, "dup-top")
        os.makedirs(r21)
        write(r21, "profile: 2\nprofile: wrong\nweird: 1\n")
        rc, r = resolve(r21, "senior")
        check("M7 a repeated top-level key keeps its last valid value", rc == 0 and r["profile"] == 2, r)
        rc, out = run("show", "--repo", r21)
        check("M7 and the repeat, the bad value and the unknown key are reported",
              "set again" in out and "not 1 or 2" in out and "not a known key" in out, out)
        # M12
        def text(*parts):
            return io.open(os.path.join(ROOT, *parts), encoding="utf-8").read()
        sites = {
            ("skills", "chain", "SKILL.md"): ["`pass: …`", "registered with --cell guard; passes its `pass:` line"],
            ("skills", "chain", "references", "self-loop.md"): ["its `pass:` line says"],
            ("skills", "escalation-ladder", "SKILL.md"): ["its `pass:` line says", "--cell junior.find"],
            ("skills", "self-decide", "SKILL.md"): ["its `pass:` line says", "resolve --cell senior"],
            ("skills", "spec-recon", "SKILL.md"): ["the `pass:` line says"],
            ("skills", "docs-review", "references", "review-team.md"): ["the `pass:` line says"],
            ("skills", "feat-req-execute", "SKILL.md"): ["what the `pass:` line says"],
            ("skills", "bug-fix-execute", "SKILL.md"): ["what the `pass:` line says"],
        }
        for sk in ("analyze-feat", "rca", "feat-req-specs", "bug-fix-specs"):
            sites[("skills", sk, "SKILL.md")] = ["its `pass:` line says", "resolve --cell junior.find"]
        sites[("skills", "analyze-feat", "SKILL.md")].append("resolve --cell middle.find")
        for parts, needles in sites.items():
            body = text(*parts)
            missing = [n for n in needles if n not in body]
            check("M12 %s carries the cell's pair" % "/".join(parts[1:]), not missing, missing)
        check("M12 the guard's file carries the guard cell's pair",
              "model: sonnet" in text("agents", "minimal-diff-guard.md") and "effort: low" in text("agents", "minimal-diff-guard.md"))
        check("M12 the rule is written once in references/models.md", "## Passing a cell's pair" in text("references", "models.md"))
        # M13 -- G7: the plan has its own skill, the worker its level's cell, a raise is written down
        chain = text("skills", "chain", "SKILL.md")
        fx = text("skills", "feat-req-execute", "SKILL.md")
        fp = text("skills", "feat-req-plan", "SKILL.md")
        check("M13 feat-req-execute has no plan step", "### STEP 6 — PLAN (call skill" not in fx and "### STEP 6.5" not in fx
              and "\n/speckit-plan\n" not in fx, "")
        check("M13 feat-req-execute stops without plan.md and tasks.md, naming feat-req-plan",
              "Either file missing → STOP" in fx and "/ktkit:feat-req-plan" in fx)
        check("M13 feat-req-plan runs speckit plan, tasks and analyze",
              all(s in fp for s in ("\n/speckit-plan\n", "/speckit-tasks", "/speckit-analyze", "--groups artifacts,read,speckit,mcp")))
        check("M13 prereq-gate gates feat-req-plan on speckit",
              '"feat-req-plan"' in text("hooks", "prereq-gate.py"))
        check("M13 chain step 04 runs feat-req-plan", "`--plan yes` ⇒ run `/ktkit:feat-req-plan`" in chain)
        ex = text("skills", "chain", "references", "execution.md")
        check("M13 execution.yml carries level and the raise",
              all(k in ex for k in ("level: junior | middle | senior", "escalated_from:", "escalation_reason:")))
        check("M13 the level is decided senior first", ex.find("| 1 | touches a contract") < ex.find("| 2 | tier R2") < ex.find("| 3 | tier R0 or R1"))
        check("M13 R3: a junior executor is at least R1", "R3: a `junior` executor is at least R1" in ex)
        check("M13 the brief is senior work in both profiles", "## The brief is senior work, in both profiles" in ex
              and "The lead writes the brief, in both profiles" in chain)
        stale = []
        for top in ("skills", "references", "README.md"):
            path = os.path.join(ROOT, top)
            walk = [(path, [], [""])] if os.path.isfile(path) else os.walk(path)
            for d, _s, files in walk:
                for f in files:
                    fpath = os.path.join(d, f) if f else d
                    if fpath.endswith(".md") and "until its task carries" in io.open(fpath, encoding="utf-8").read():
                        stale.append(os.path.relpath(fpath, ROOT))
        check("M13 no worker is left passing nothing", not stale, stale)
        bx = text("skills", "bug-fix-execute", "SKILL.md")
        check("M13 bug-fix-execute: attempts 1-2 junior, 3 senior",
              "| 1 or 2 | `junior` |" in bx and "| 3 | `senior` (raised from `junior`) |" in bx)
        check("M13 escalation never crosses into profile 1",
              "never borrows a cell of profile 1" in chain and "--profile 1" in bx)
        # M14 -- every registration a skill body tells the lead to run names the agent and the data directory,
        # and the standalone path prints the same pass line from the same code
        import glob
        import re
        bare = []
        for f in sorted(glob.glob(os.path.join(ROOT, "skills", "**", "*.md"), recursive=True)) + \
                [os.path.join(ROOT, "references", "models.md")]:
            body = io.open(f, encoding="utf-8").read()
            for m in re.finditer(r"dispatch_log\.py", body):
                seg = body[m.start(): m.start() + 700]
                if "--base" in seg[:120] and "--cell" in seg[:500]:
                    if "--agent-type" not in seg[:600] or "--data" not in seg[:600]:
                        bare.append("%s:%d" % (os.path.relpath(f, ROOT), body[:m.start()].count("\n") + 1))
        check("M14 every dispatch_log --cell command passes --agent-type and --data", not bare, bare)
        one = run("resolve", "--cell", "junior.find", "--agent-type", "ktkit:escalation-resolver", "--repo", repo)
        check("M14 resolve --agent-type prints the pass line of a ktkit agent", "pass: model=" in one[1], one)
        own = run("resolve", "--cell", "junior.find", "--agent-type", "my-resolver", "--declared-effort", "none", "--repo", repo)
        check("M14 a project agent declaring no effort gets the effort only", "pass: effort=" in own[1], own)
        unk = run("resolve", "--cell", "junior.find", "--agent-type", "my-resolver", "--repo", repo)
        check("M14 an agent whose file was not read gets nothing", "pass: nothing" in unk[1], unk)
        # M15 -- a trial repository opens the held entry for itself, and only that one
        trial = os.path.join(tmp, "trial")
        os.makedirs(os.path.join(trial, ".claude", "claude"))
        io.open(os.path.join(trial, ".claude", "claude", "models.yml"), "w").write(
            "unhold: junior.find.claude.2\nunhold: guard.claude.2\njunior.find:\n  claude.2: haiku medium\n")
        rc, out = run("resolve", "--cell", "junior.find", "--profile", "2", "--repo", trial)
        check("M15 unhold opens the held entry in that repository", '"model": "haiku"' in out and '"source": "repo"' in out, out)
        rc, out = run("resolve", "--cell", "junior.find", "--profile", "2", "--repo", repo)
        check("M15 everywhere else the hold stays", '"source": "hold"' in out, out)
        rc, out = run("doctor", "--repo", trial)
        check("M15 an unhold of an entry that is not held is reported", "not a held entry" in out, out)
        # M16 -- every place that counts the skills says the same number as the skills directory
        import glob
        import re as _re
        n_skills = len(glob.glob(os.path.join(ROOT, "skills", "*", "SKILL.md")))
        words = {20: "twenty", 21: "twenty-one", 22: "twenty-two", 23: "twenty-three", 24: "twenty-four",
                 25: "twenty-five", 26: "twenty-six", 27: "twenty-seven", 28: "twenty-eight", 29: "twenty-nine"}
        want = words.get(n_skills, str(n_skills))
        readme = io.open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
        manifest = io.open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8").read()
        said = _re.findall(r"(?i)\b(twenty(?:-[a-z]+)?)(?= skills\b)", readme + manifest)
        said += _re.findall(r"(?i)\bacross all (twenty(?:-[a-z]+)?)\b|\bone of the (twenty(?:-[a-z]+)?) skills", readme)
        flat = [w.lower() for x in said for w in (x if isinstance(x, tuple) else (x,)) if w]
        check("M16 README and plugin.json count %d skills everywhere" % n_skills, flat and set(flat) == {want}, flat)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
