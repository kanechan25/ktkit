#!/usr/bin/env python3
"""Probe every capability a run will need, before it spends a single token.

A run that discovers halfway through that `gh` cannot reach the network, or that
the output directory is not writable, has already paid for the agents it
dispatched and still cannot finish. This gate is cheap and idempotent: it asks
every question up front, prints one line per capability, and exits non-zero if
any of them failed, so the caller stops before spawning anything.

Shared by every skill in this plugin. `docs-review` needs the runtime, write and
read groups; `spec-recon` needs those plus vcs and forge.

Two lessons are wired into this file and must not be undone:

  * `gh auth status` is NOT a usable gate. Inside the Claude Code sandbox it
    prints "The token in keyring is invalid" for a token that is perfectly
    valid, because `gh` is a Go binary that verifies certificates through the
    macOS Security framework and the sandbox denies it. The real check is to
    take a token and make one request with a client that does not use that
    framework. A tool's error message is not evidence about its own cause.

  * The same sandbox denies the SSH agent socket, so `git ls-remote` against an
    SSH remote fails with a broken pipe. That is NOT proof the remote is
    unreachable, and a caller must never turn it into "the branch does not
    exist". It is reported as SKIP, never as FAIL.

Usage
    preflight.py --groups runtime,write,read,vcs,forge,artifacts,speckit,superpowers,
                          testcmd,mcp,executor [options]

    `executor` makes one real Codex call and is never in a default group: ask for
    it only once a mode that uses the codex engine has been chosen.

    --out <dir>        directory the run will write to (group: write)
    --inputs <p> [..]  paths the run will read (group: read)
    --repo <dir>       repository root (groups: vcs, forge, artifacts, speckit)
    --report <path>    also write the table here, e.g. <base>/steps/00-preflight.md
    --json             emit machine-readable results instead of the table

Output, one line per capability:
    PASS  python3 stdlib      zipfile, xml.etree.ElementTree, hashlib, json
    FAIL  forge token         -> gh auth login -h github.com --scopes repo
    SKIP  git remote (ssh)    ssh agent denied by sandbox; forge API used instead

Exit status
    0  no FAIL rows
    1  at least one FAIL row
    2  the arguments themselves are unusable

A SKIP is a capability that is unavailable for a reason the run can work around.
It never blocks. Whoever consumes a SKIP must degrade honestly: the questions it
would have answered become `not-accessed`, never `missing` and never guessed.

A WARN is present-but-outdated: the capability exists in a form that still runs
today and will not tomorrow. It never blocks either, and it exists so an upgrade
that is about to be required is visible before it becomes a FAIL.
"""
import argparse
import io
import json as jsonlib
import os
import re
import subprocess
import sys

GROUPS = ("runtime", "write", "read", "vcs", "forge",
          "artifacts", "speckit", "superpowers", "testcmd", "mcp", "executor")

# Every skill in this plugin writes its artifacts here, and nowhere else. The
# path is a rule, not a discovery: a repository that does not have the directory
# gets one, and no skill ever probes for an alternative layout. Creating a
# missing directory is the only filesystem change this gate is allowed to make.
ARTIFACT_ROOT = os.path.join(".claude", "claude")
ARTIFACT_DIRS = ("prompts", "analyze", "specs", "pipeline", "implemented",
                 "compacts", "resolve-conflict-pr")

# speckit is a separate toolkit with its own lifecycle. This plugin never ships
# it and never vendors it: `.specify/` is scaffolding that lives inside the
# repository being worked on, so no plugin can supply it on the user's behalf.
SPECKIT_SCAFFOLD = ".specify"

# speckit has shipped its Claude skills under two layouts, and a check that knows
# only one reports the wrong answer under the other -- silently, and in the
# direction that matters: a machine that upgraded correctly keeps being told to
# upgrade, which is how a warning gets ignored.
#
#   project-local, hyphenated   <repo>/.claude/skills/speckit-converge/
#   user-level, dotted          ~/.claude/skills/speckit.converge/
#
# The first is what current speckit writes: `IntegrationBase.skills_dest` returns
# `project_root / config["folder"] / commands_subdir`, and the Claude integration
# sets those to `.claude` and `skills`; `build_command_invocation` strips the
# `speckit.` prefix, which is where the hyphen comes from. The second is what
# older releases installed, and it is still on machines that have not re-run
# `specify init`. Both are accepted, project-local first because that is the one
# a current install produces.
SPECKIT_SKILL_NAMES = ("speckit-specify", "speckit.specify")

# The capability the closed loop actually depends on, rather than a version
# string. `converge` is the only command that reads the delivered code and asks
# whether it satisfies the spec, and it landed in speckit 1.0.0 -- so a machine
# whose skills predate it has a `.specify/` that looks complete and a loop that
# cannot close. Probing for the skill proves the capability; parsing
# `specify --version` would only prove what the CLI says about itself.
SPECKIT_CONVERGE_NAMES = ("speckit-converge", "speckit.converge")

# The skills of superpowers that ktkit actually invokes. The BUG lane depends on
# the first three outright -- it has no spec to fall back on, so a missing
# `systematic-debugging` leaves it with nothing but improvisation -- and
# `analyze-feat` takes its three-path classification from the fourth.
#
# Probed by name rather than by version string, for the same reason `converge`
# is: a version tells you what the CLI says about itself, a directory tells you
# what is there to call.
SUPERPOWERS_SKILLS = ("systematic-debugging", "test-driven-development",
                      "verification-before-completion", "brainstorming")

INSTALLED_PLUGINS = os.path.expanduser(
    os.path.join("~", ".claude", "plugins", "installed_plugins.json"))


def speckit_skill(repo, names):
    """Where a speckit skill is, across both layouts, or None.

    Project-local is checked first: it is what a current `specify init` writes,
    and a stale user-level copy left over from an older release must not be
    allowed to answer for it.
    """
    for name in names:
        here = os.path.abspath(os.path.join(repo or ".", ".claude", "skills", name))
        if os.path.isdir(here):
            return here
        there = os.path.expanduser(os.path.join("~", ".claude", "skills", name))
        if os.path.isdir(there):
            return there
    return None

# The transport used for every forge request. Deliberately not `gh api`: see the
# module docstring. urllib goes through OpenSSL and works where `gh` does not.
API_ROOT = "https://api.github.com"
UA = "ktkit-preflight"

# Scopes that let a token read issues, pull requests and milestones. Nothing
# here asks for write access -- these skills only read the forge, and demanding
# a broader scope would widen the blast radius of a token for no benefit.
READ_SCOPES = ("repo", "public_repo")


class Result(object):
    def __init__(self, status, name, detail):
        self.status = status          # PASS | WARN | FAIL | SKIP
        self.name = name
        self.detail = detail          # a fix command when FAIL, a reason when SKIP

    def line(self):
        return "%-4s  %-22s %s" % (self.status, self.name, self.detail)

    def as_dict(self):
        return {"status": self.status, "name": self.name, "detail": self.detail}


def run(cmd, timeout=20):
    """Run a command, returning (rc, stdout, stderr). Never raises.

    `timeout` is passed to subprocess rather than the `timeout` binary, which
    does not exist on macOS.
    """
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except (OSError, ValueError) as exc:
        return 127, "", str(exc)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        out, err = p.communicate()
        return 124, _dec(out), "timed out after %ss" % timeout
    return p.returncode, _dec(out), _dec(err)


def _dec(b):
    if isinstance(b, bytes):
        return b.decode("utf-8", "replace").strip()
    return (b or "").strip()


def have(binary):
    rc, _, _ = run(["/usr/bin/env", "which", binary], timeout=10)
    return rc == 0


# --------------------------------------------------------------------------
# groups
# --------------------------------------------------------------------------

def check_runtime():
    out = []
    if sys.version_info < (3, 6):
        out.append(Result("FAIL", "python3", "need >= 3.6, have %s" %
                          ".".join(str(x) for x in sys.version_info[:3])))
        return out
    missing = []
    for mod in ("zipfile", "xml.etree.ElementTree", "hashlib", "json",
                "urllib.request", "ssl"):
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        out.append(Result("FAIL", "python3 stdlib",
                          "missing: %s -> reinstall python3" % ", ".join(missing)))
    else:
        out.append(Result("PASS", "python3 stdlib",
                          "%s, zipfile, ElementTree, hashlib, json, urllib, ssl"
                          % ".".join(str(x) for x in sys.version_info[:3])))
    return out


def check_write(out_dir):
    res = []
    if not out_dir:
        return [Result("FAIL", "write target", "--out is required for group 'write'")]
    target = os.path.abspath(out_dir)
    try:
        for sub in ("", "steps", "evidence"):
            d = os.path.join(target, sub) if sub else target
            if not os.path.isdir(d):
                os.makedirs(d)
        probe = os.path.join(target, ".preflight-probe")
        with open(probe, "w") as fh:
            fh.write("ok\n")
        os.remove(probe)
        res.append(Result("PASS", "write --out", target))
    except (OSError, IOError) as exc:
        res.append(Result("FAIL", "write --out",
                          "%s -> the sandbox may deny writes outside the repo; "
                          "run /sandbox or point --out inside it (%s)"
                          % (target, exc)))
    return res


def check_read(inputs):
    res = []
    if not inputs:
        return [Result("SKIP", "read inputs", "no --inputs given")]
    bad = []
    for p in inputs:
        if not os.path.exists(p):
            bad.append("%s (does not exist)" % p)
        elif not os.access(p, os.R_OK):
            bad.append("%s (not readable)" % p)
    if bad:
        res.append(Result("FAIL", "read inputs", "; ".join(bad)))
    else:
        res.append(Result("PASS", "read inputs", "%d path(s) readable" % len(inputs)))
    return res


def check_vcs(repo):
    """git itself, plus whether the remote is reachable.

    An SSH remote that fails inside the sandbox is a SKIP, not a FAIL: the forge
    API reaches the same data over HTTPS, and treating it as a hard failure
    would stop runs that can complete.
    """
    res = []
    if not have("git"):
        return [Result("FAIL", "git", "not installed -> install git")]
    rc, out, _ = run(["git", "-C", repo or ".", "rev-parse", "--show-toplevel"])
    if rc != 0:
        return [Result("SKIP", "git repo", "%s is not a git work tree" % (repo or "."))]
    res.append(Result("PASS", "git repo", out))

    rc, url, _ = run(["git", "-C", repo or ".", "remote", "get-url", "origin"])
    if rc != 0:
        res.append(Result("SKIP", "git remote", "no 'origin' remote"))
        return res
    is_ssh = url.startswith("git@") or url.startswith("ssh://")
    rc, _, err = run(["git", "-C", repo or ".", "ls-remote", "--heads", "origin"],
                     timeout=25)
    if rc == 0:
        res.append(Result("PASS", "git ls-remote", url))
    elif is_ssh:
        res.append(Result("SKIP", "git remote (ssh)",
                          "%s unreachable here (%s); the sandbox denies the ssh "
                          "agent -- use the forge API, and report anything it "
                          "cannot answer as not-accessed"
                          % (url, err.splitlines()[0] if err else "no detail")))
    else:
        res.append(Result("FAIL", "git ls-remote",
                          "%s -> %s" % (url, err.splitlines()[0] if err else "failed")))
    return res


def forge_token():
    """Find a token without ever asking `gh` to touch the network.

    Order matters: an explicit environment variable beats the keyring, because
    that is how CI and a deliberate override both work.
    """
    for var in ("GH_TOKEN", "GITHUB_TOKEN"):
        val = os.environ.get(var, "").strip()
        if val:
            return val, var
    if have("gh"):
        rc, out, _ = run(["gh", "auth", "token"], timeout=15)
        if rc == 0 and out:
            return out, "gh auth token"
    return None, None


def check_forge(repo):
    """Prove the forge is reachable by making one real request.

    Never `gh auth status`, never "is the binary installed". Both answer a
    different question than the one that matters.
    """
    res = []
    token, source = forge_token()
    if not token:
        return [Result("FAIL", "forge token",
                       "no GH_TOKEN, no GITHUB_TOKEN, no gh keyring token -> "
                       "gh auth login -h github.com --scopes repo,read:org")]
    res.append(Result("PASS", "forge token", "from %s" % source))

    try:
        import urllib.request
    except ImportError:
        return res + [Result("FAIL", "forge api", "urllib unavailable")]

    req = urllib.request.Request(
        API_ROOT + "/rate_limit",
        headers={"Authorization": "Bearer " + token,
                 "Accept": "application/vnd.github+json",
                 "User-Agent": UA})
    try:
        resp = urllib.request.urlopen(req, timeout=20)
        body = jsonlib.loads(resp.read().decode("utf-8"))
        scopes = resp.headers.get("X-OAuth-Scopes") or ""
    except Exception as exc:                                  # noqa: BLE001
        return res + [Result("FAIL", "forge api",
                             "GET /rate_limit failed (%s: %s) -> check network, "
                             "then the token" % (type(exc).__name__, exc))]

    core = body.get("resources", {}).get("core", {})
    res.append(Result("PASS", "forge api",
                      "rate limit %s/%s remaining"
                      % (core.get("remaining", "?"), core.get("limit", "?"))))

    have_scopes = set(s.strip() for s in scopes.split(",") if s.strip())
    if have_scopes & set(READ_SCOPES):
        res.append(Result("PASS", "forge scopes", scopes))
    elif not scopes:
        # Fine-grained tokens send no X-OAuth-Scopes header at all. Absence is
        # not proof of insufficiency, so this cannot be a FAIL.
        res.append(Result("SKIP", "forge scopes",
                          "no X-OAuth-Scopes header (fine-grained token); "
                          "permissions will show up as 403 on first use"))
    else:
        res.append(Result("FAIL", "forge scopes",
                          "have '%s', need one of %s -> gh auth login -h "
                          "github.com --scopes repo,read:org"
                          % (scopes, " or ".join(READ_SCOPES))))
    return res


def check_artifacts(repo):
    """Make the plugin's artifact root exist, and prove it can be written to.

    This is the one place the layout rule is enforced. A skill that asks for
    this group may then write under `<repo>/.claude/claude/<area>/` without
    checking anything, and must never write outside `<repo>/.claude/`.
    """
    root = os.path.abspath(os.path.join(repo or ".", ARTIFACT_ROOT))
    made = []
    try:
        for sub in ARTIFACT_DIRS:
            d = os.path.join(root, sub)
            if not os.path.isdir(d):
                os.makedirs(d)
                made.append(sub)
        probe = os.path.join(root, ".preflight-probe")
        with open(probe, "w") as fh:
            fh.write("ok\n")
        os.remove(probe)
    except (OSError, IOError) as exc:
        return [Result("FAIL", "artifact root",
                       "%s not writable (%s) -> run from the repository root, "
                       "or /sandbox to allow writes there" % (root, exc))]
    detail = root if not made else "%s (created %s)" % (root, ", ".join(made))
    return [Result("PASS", "artifact root", detail)]


def check_speckit(repo):
    """Both halves of speckit, reported separately because they fail apart.

    The scaffolding is per-repository and the skills are per-machine, so a user
    can easily have one and not the other. Each missing half gets its own fix,
    and either one is a FAIL: a run that calls `/speckit.plan` without them
    burns tokens up to the point of the call and then cannot continue.

    A FAIL here stops the run, and there is no flag that turns it into a warning.
    spec-kit is a stated prerequisite of this plugin, not a mode it can be run
    without: `hooks/prereq-gate.py` refuses to start the skills that need it, and
    this group is the in-run proof of the same fact. Silently delivering a
    different thing under the same name is how a workflow loses the user's trust.
    """
    res = []
    scaffold = os.path.abspath(os.path.join(repo or ".", SPECKIT_SCAFFOLD))
    if os.path.isdir(scaffold):
        res.append(Result("PASS", "speckit scaffolding", scaffold))
    else:
        res.append(Result("FAIL", "speckit scaffolding",
                          "no %s in this repository -> run `specify init --here "
                          "--integration claude` at the repository root, then "
                          "`rm -rf .claude/skills/speckit-*` -- the skills are "
                          "already global" % SPECKIT_SCAFFOLD))
    skill = speckit_skill(repo, SPECKIT_SKILL_NAMES)
    if skill:
        res.append(Result("PASS", "speckit skills", skill))
    else:
        res.append(Result("FAIL", "speckit skills",
                          "none of %s under .claude/skills, in this repository "
                          "or your home -> run scripts/speckit_global.py"
                          % ", ".join(SPECKIT_SKILL_NAMES)))
    converge = speckit_skill(repo, SPECKIT_CONVERGE_NAMES)
    if converge:
        res.append(Result("PASS", "speckit converge", converge))
    else:
        # Was a WARN until 5.0.0, when step 07 of `chain` made `converge` the
        # step that closes the loop. Without it the chain still produces a spec
        # and still produces code, and nothing ever asks whether they agree --
        # which is the whole difference between a pipeline and a closed loop.
        res.append(Result("FAIL", "speckit converge",
                          "no %s -- speckit predates 1.0.0, so nothing checks "
                          "delivered code against the spec -> `uv tool upgrade "
                          "specify-cli` then scripts/speckit_global.py"
                          % " or ".join(SPECKIT_CONVERGE_NAMES)))
    if os.path.isdir(scaffold):
        res.append(check_speckit_pin(scaffold))
    return res


def check_speckit_pin(scaffold):
    """Report the persisted feature pointer, which is nobody's feature yet.

    Reported rather than judged: at preflight time no feature directory has been
    resolved, so there is nothing to compare against and no basis for a FAIL.
    What it buys is visibility. The pointer is a single mutable value for the
    whole repository, and every script-backed speckit skill resolves through it
    once the environment variable that appears to take precedence has evaporated
    with the shell that set it. A value naming an unrelated feature is the state
    in which `setup-plan.sh` copies the plan template into *that* feature's
    directory and exits 0, so seeing it here -- next to the value the run is
    about to pin -- is the difference between a caught pointer and a lost file.
    """
    path = os.path.join(scaffold, "feature.json")
    if not os.path.isfile(path):
        return Result("PASS", "speckit feature pin",
                      "unset -> resolution falls back to the branch name; "
                      "scripts/speckit_pin.py pins it once the feature dir exists")
    try:
        with open(path, "r") as fh:
            doc = jsonlib.load(fh)
        value = doc.get("feature_directory") if isinstance(doc, dict) else None
    except (ValueError, OSError, IOError):
        return Result("PASS", "speckit feature pin",
                      "%s is unreadable -> scripts/speckit_pin.py will back it "
                      "up and rewrite the key" % path)
    if not isinstance(value, str) or not value.strip():
        return Result("PASS", "speckit feature pin",
                      "no feature_directory key in %s -> the branch name decides "
                      "until it is pinned" % path)
    return Result("PASS", "speckit feature pin",
                  "%s -- confirm this is THIS run's feature before any "
                  "script-backed speckit call" % value.strip())


def superpowers_root():
    """Where superpowers is installed, or None.

    Read from the installed-plugin record rather than by globbing the cache: a
    cache directory survives an uninstall, and this must answer "is it installed"
    rather than "was it ever". The record carries the install path, so the
    version in the directory name never has to be guessed.
    """
    try:
        with open(INSTALLED_PLUGINS, "r") as fh:
            data = jsonlib.load(fh)
    except (OSError, ValueError):
        return None
    for key, entries in (data.get("plugins") or {}).items():
        if key.split("@")[0] != "superpowers":
            continue
        for entry in entries or []:
            path = entry.get("installPath")
            if path and os.path.isdir(path):
                return path
    return None


def check_superpowers():
    """The execution discipline the BUG lane runs on.

    This is a FAIL and never a WARN. The BUG lane stopped writing a spec when it
    moved to this engine, so a missing `systematic-debugging` does not leave a
    degraded path -- it leaves improvisation under the same name, which is the
    one thing every other group here exists to prevent.
    """
    root = superpowers_root()
    if root is None:
        return [Result("FAIL", "superpowers",
                       "not installed -> claude plugin install "
                       "superpowers@claude-plugins-official")]
    absent = [n for n in SUPERPOWERS_SKILLS
              if not os.path.isdir(os.path.join(root, "skills", n))]
    if absent:
        return [Result("FAIL", "superpowers skills",
                       "%s missing from %s -> claude plugin update "
                       "superpowers@claude-plugins-official"
                       % (", ".join(absent), root))]
    return [Result("PASS", "superpowers",
                   "%d skills under %s" % (len(SUPERPOWERS_SKILLS), root))]


# Where a repository states how to run its tests. Read in this order, and the
# first hit wins -- a repository with both a Makefile and a package.json has
# usually made the package.json the entry point.
TESTCMD_SOURCES = (
    ("package.json", "scripts.test"),
    ("Makefile", "a `test:` target"),
    ("pyproject.toml", "[tool.pytest.ini_options] or a `test` script"),
    ("pytest.ini", "a pytest configuration"),
    ("tox.ini", "a tox configuration"),
)


def testcmd_source(repo):
    """(filename, what was found) for the first file that states a test command.

    Deliberately only reports WHERE the command is written, never what it is.
    Guessing `npm test` from the presence of a package.json is how a gate ends
    up running the wrong command and reporting the wrong colour -- the skill
    reads the file and, failing that, asks once.
    """
    root = os.path.abspath(repo or ".")
    for name, what in TESTCMD_SOURCES:
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            continue
        try:
            body = open(path, "r").read()
        except OSError:
            continue
        if name == "package.json":
            if '"test"' not in body:
                continue
        elif name == "Makefile":
            if not re.search(r"^test:", body, re.M):
                continue
        return name, what
    return None, None


def check_testcmd(repo):
    """Can the deterministic gate be run at all?

    The gate that costs nothing -- build, test, lint, typecheck before any
    reviewer is dispatched -- needs one thing this plugin cannot supply: the
    command this repository uses. A SKIP here is honest; a guess is not, because
    a green from the wrong command is worse than no gate at all.
    """
    name, what = testcmd_source(repo)
    if name:
        return [Result("PASS", "test command", "%s -> %s" % (name, what))]
    return [Result("SKIP", "test command",
                   "none of %s states one -> the skill asks once and records "
                   "the answer in <chain-dir>/testcmd; it never guesses"
                   % ", ".join(n for n, _w in TESTCMD_SOURCES))]


def check_mcp():
    """The transport for the MCP server this plugin ships in `.mcp.json`.

    The server itself is the plugin's responsibility, not the user's, so a
    failure here is never "go and install it" -- installing a second copy by
    hand produces a differently-named tool that the skills do not call. What can
    actually break is the runner: `npx` fetches the package on first use, so no
    `npx` and no network means no server. Say that, and say it as an environment
    fault.
    """
    if have("npx"):
        return [Result("PASS", "npx (mcp runner)",
                       "ktkit ships sequential-thinking via .mcp.json")]
    return [Result("FAIL", "npx (mcp runner)",
                   "npx not found -> install Node.js. The plugin ships the "
                   "sequential-thinking server itself; do not add a second copy "
                   "by hand, its tool would have a different name")]


PROFILE = [None]                            # the run's --profile, set by main()


def check_executor(repo, out_dir=None):
    """One minimal, read-only Codex call under a role contract, before any task is handed to Codex.

    Never FAIL: the default engine is claude, so a Codex that cannot run is a SKIP,
    and the caller keeps every task on claude and says so in one chat line. Every
    attempt writes files of its own, so an old reply can never pass for a new one,
    and PASS needs both a reply under the contract and a `thread_id` in the stream.
    The call's --json stream is kept, so `cost_log.py codex` can record it as the
    run's first Codex reading.
    """
    try:
        return _check_executor(repo, out_dir)
    except Exception as exc:                                     # noqa: BLE001
        return [Result("SKIP", "codex executor", "the check itself failed (%s: %s) -- engine claude"
                       % (exc.__class__.__name__, str(exc)[:120]))]


def stream_thread(path):
    """The `thread_id` of the `thread.started` event in a `codex exec --json` stream, or None."""
    for line in io.open(path, encoding="utf-8", errors="replace"):
        try:
            ev = jsonlib.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "thread.started" and isinstance(ev.get("thread_id"), str) \
                and ev["thread_id"]:
            return ev["thread_id"]
    return None


def _check_executor(repo, out_dir):
    import tempfile
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    if not have("codex"):
        return [Result("SKIP", "codex executor", "codex not on PATH -- every task stays on engine claude")]
    try:
        import models
        mode = models.Context(repo, PROFILE[0])
    except Exception:                                            # noqa: BLE001
        mode = None
    if mode is not None and mode.orchestrate == "off":
        # orchestrate off: nothing goes to Codex whatever --engine says, so no call is spent proving it could
        return [Result("SKIP", "codex executor", "orchestrate off (source: %s) -- no call made, engine claude"
                       % mode.orchestrate_source)]
    try:
        import codex_quota
        q = codex_quota.read()
    except Exception:                                            # noqa: BLE001
        q = {}
    if q.get("reached") or (isinstance(q.get("percent"), (int, float)) and q["percent"] >= 96):
        # The model call is spent only when Codex could take work: a limit reached or near it is `out` anyway.
        return [Result("SKIP", "codex executor", "Codex quota %s (%s) -- out; no call made, engine claude"
                       % (q.get("reached") or "%s%%" % q.get("percent"), q.get("source") or "rollout"))]
    try:
        import models
        import route
        # the same reading that decided `off` above: a switch flipped between two reads never reaches Codex
        r = (mode or models.Context(repo, PROFILE[0])).effective("junior", "codex")
        body = route.contract("resolver")
    except Exception as exc:                                     # noqa: BLE001
        return [Result("SKIP", "codex executor", "cannot compose the call: %s -- engine claude" % exc)]
    parent = out_dir if out_dir and os.path.isdir(out_dir) else None
    where = tempfile.mkdtemp(prefix="executor-preflight-", dir=parent)
    stream, last = os.path.join(where, "stream.jsonl"), os.path.join(where, "last.txt")
    brief = (body + "\n---\n\ntask: preflight · cell: junior · engine: codex\n" + route.RULES + "\n"
             + route.REPLY_LINE + "\n\nQuestion: what is the name of the repository's top-level directory?\n"
             "Paths you may read: none -- answer EXTERNAL when no line of the repository states it.\n")
    argv = models.codex_argv(r["model"], r["effort"], repo, last, "read-only")
    try:
        with open(stream, "w") as fh:
            # read once more with the stream open, right before the call: a switch flipped while the quota was
            # read, while the file opened, or while this very read ran, never reaches Codex
            try:
                before = models.config_stamp(repo)
                again = models.Context(repo, PROFILE[0])
                now = again.effective("junior", "codex")
                mode_now = models.orchestrate_now(repo)
                moved = models.config_stamp(repo) != before
            except Exception:                                    # noqa: BLE001
                now, mode_now, moved = r, None, False
            if mode_now == "off" or moved or (now["model"], now["effort"]) != (r["model"], r["effort"]):
                return [Result("SKIP", "codex executor", "the configuration changed while it was read -- no call made"
                               if moved else "orchestrate or the junior pair changed while checking (now orchestrate "
                               "%s) -- no call made" % mode_now)]
            p = subprocess.run(argv, input=brief, stdout=fh, stderr=subprocess.PIPE, text=True, timeout=300)
        err = p.stderr or ""
        rc = p.returncode
    except (OSError, subprocess.SubprocessError) as exc:
        return [Result("SKIP", "codex executor", "codex did not run: %s -- engine claude" % exc.__class__.__name__)]
    if "Operation not permitted" in err:
        return [Result("SKIP", "codex executor", "codex cannot start inside the Bash sandbox -- run this group "
                       "outside it; until then engine claude")]
    if rc != 0:
        first = next((l for l in err.splitlines() if l.strip()), "no message")
        return [Result("SKIP", "codex executor", "codex exit %d: %s -- engine claude" % (rc, first[:160]))]
    try:
        reply = io.open(last, encoding="utf-8", errors="replace").read() if os.path.isfile(last) else ""
        thread = stream_thread(stream)
    except OSError as exc:
        return [Result("SKIP", "codex executor", "cannot read the call's output (%s) -- engine claude" % exc)]
    if not thread:
        return [Result("SKIP", "codex executor", "the stream carries no thread_id, so no rollout can prove the "
                       "call -- engine claude")]
    if not route.check("resolver", reply):
        return [Result("SKIP", "codex executor", "the reply did not follow the role contract (%r) -- engine claude"
                       % reply.strip()[:80])]
    return [Result("PASS", "codex executor", "%s · %s answered under the resolver contract; stream %s"
                   % (r["model"], r["effort"], stream))]


CHECKS = {
    "runtime": lambda a: check_runtime(),
    "write": lambda a: check_write(a.out),
    "read": lambda a: check_read(a.inputs),
    "vcs": lambda a: check_vcs(a.repo),
    "forge": lambda a: check_forge(a.repo),
    "artifacts": lambda a: check_artifacts(a.repo),
    "speckit": lambda a: check_speckit(a.repo),
    "superpowers": lambda a: check_superpowers(),
    "testcmd": lambda a: check_testcmd(a.repo),
    "mcp": lambda a: check_mcp(),
    "executor": lambda a: check_executor(a.repo, a.out),
}


def render(results, groups):
    lines = ["# Preflight", "",
             "Groups probed: %s" % ", ".join(groups), "",
             "```text"]
    lines += [r.line() for r in results]
    lines += ["```", ""]
    fails = [r for r in results if r.status == "FAIL"]
    warns = [r for r in results if r.status == "WARN"]
    skips = [r for r in results if r.status == "SKIP"]
    if fails:
        lines.append("**%d FAIL - do not spawn any agent.** Fix these, then run "
                     "again; this gate is cheap and idempotent." % len(fails))
    else:
        lines.append("**No FAIL.** The run may proceed.")
    if warns:
        lines.append("")
        lines.append("%d WARN - runs today, will not once the requirement lands. "
                     "The fix is on each row." % len(warns))
    if skips:
        lines.append("")
        lines.append("%d SKIP - available capability is narrower than the full set. "
                     "Every question these would have answered must be reported as "
                     "`not-accessed` with the reason, never as a finding and never "
                     "guessed." % len(skips))
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--groups", default="runtime,write,read")
    ap.add_argument("--out")
    ap.add_argument("--inputs", nargs="*", default=[])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--report")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--profile", type=int, choices=(1, 2), default=None,
                    help="the run's profile: the executor group tests that profile's Codex pair")
    a = ap.parse_args(argv)
    PROFILE[0] = a.profile

    groups = [g.strip() for g in a.groups.split(",") if g.strip()]
    unknown = [g for g in groups if g not in CHECKS]
    if unknown:
        sys.stderr.write("unknown group(s): %s; known: %s\n"
                         % (", ".join(unknown), ", ".join(GROUPS)))
        return 2

    results = []
    for g in groups:
        results.extend(CHECKS[g](a))

    if a.json:
        sys.stdout.write(jsonlib.dumps([r.as_dict() for r in results], indent=1) + "\n")
    else:
        for r in results:
            sys.stdout.write(r.line() + "\n")

    if a.report:
        d = os.path.dirname(os.path.abspath(a.report))
        if d and not os.path.isdir(d):
            try:
                os.makedirs(d)
            except OSError:
                pass
        try:
            with open(a.report, "w") as fh:
                fh.write(render(results, groups))
        except (OSError, IOError) as exc:
            sys.stderr.write("could not write --report %s: %s\n" % (a.report, exc))

    return 1 if any(r.status == "FAIL" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
