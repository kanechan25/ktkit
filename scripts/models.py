#!/usr/bin/env python3
"""Which model and effort each cell runs on -- the one place that decides it.

A skill never names a model. It names a **cell** -- `senior`, `middle.write`,
`middle.find`, `middle`, `junior`, `junior.find`, `guard` -- and this script
turns (cell, engine, profile) into exactly one model and one effort, or into the
whole Codex command line. `references/models.md` explains the levels and the
matrix; the defaults below are that matrix.

Two profiles. Profile 1 is the full-strength column, profile 2 one notch below
it. Which profile applies, first match wins:

  1. `--profile <1|2>` on the command line              one invocation
  2. env `KTKIT_PROFILE`                                 one process
  3. `profile:` in <repo>/.claude/claude/models.yml      this repository
  4. the switch, <plugin data>/config.json               every repository
  5. the plugin's `model_profile` option (`/config`)     set at install
  6. the plugin default                                  1

The switch is what `/ktkit:config 1|2` writes; `--repo` pins one repository
instead. Every call reads both files again -- nothing is cached -- so a switch
flipped in one session holds in every other from its next call. The plugin data
directory is `--data`, else `CLAUDE_PLUGIN_DATA`, else the documented
`~/.claude/plugins/data/<plugin>-<marketplace or inline>/` when it exists (the
Bash tool's environment does not carry `CLAUDE_PLUGIN_DATA`); the install option is
`--install-profile`, else `CLAUDE_PLUGIN_OPTION_MODEL_PROFILE`.

A repository overrides any cell in <repo>/.claude/claude/models.yml, in the
two-level YAML subset `agents.py` parses for its map file:

  profile: 2
  junior:
    claude.2: haiku high

Hold: until the build step that opens it, `junior.find` on claude in profile 2
resolves to its effective profile-1 pair. The declared pair stays in the table,
`show` and `doctor` say the hold is on, and a repository override of the held
entry is reported and not applied -- the hold exists so that nothing runs that
cell before its baseline. A trial repository opens it for itself with a top-level
`unhold: junior.find.claude.2`; the declared pair, or that repository's override
of it, then applies there and nowhere else. Lifting the hold for everyone is
removing the entry from HOLD below -- one line, once the numbers allow it.

Pinned: `guard` has one pair for both profiles. Its profile-2 entry always
follows profile 1; an override of `guard.claude.2` is reported and not applied.

Usage
    models.py resolve --cell <cell> [--engine claude|codex] [--profile 1|2] [--orchestrate <mode>] [--repo <dir>]
                      [--agent-type <agent> [--declared-effort <effort|none>]]
    models.py argv    --cell <cell> --repo <dir> --out <file> [--sandbox read-only|workspace-write]
                      [--profile 1|2] [--shell]
    models.py show    [--repo <dir>] [--profile 1|2] [--json]
    models.py doctor  [--repo <dir>] [--profile 1|2] [--lead-model <id>]
    models.py set     <1|2> [--repo-scope] [--repo <dir>] [--data <dir>]
    models.py engine  <claude|codex|auto|unset> [--repo-scope] [--repo <dir>] [--data <dir>]
    models.py orchestrate <off|share|tier|unset> [--repo-scope] [--repo <dir>] [--data <dir>]
    models.py balance <pace|percent|unset> [--repo-scope] [--repo <dir>] [--data <dir>]
    models.py unset   --repo-scope [--repo <dir>]
    models.py record  --base <chain-dir> --step <step> [--repo <dir>] [--profile 1|2]

Every command also takes `--data <dir>` and `--install-profile <1|2>`.

The engine mode -- which engine a run may route work to -- follows the same
ladder as the profile, on its own axis: `--engine` > env `KTKIT_ENGINE` >
`engine:` in models.yml > the switch's `engine` key > the `model_engine` option
> `auto` (since 8.1.0). `claude` routes nothing; `codex` and `auto` let
scripts/route.py send work both engines can do to Codex, and with no callable
Codex everything stays on Claude.

The orchestration mode (8.2.0) -- `orchestrate:` -- decides whether the two
mechanisms above apply at all, on the same ladder: `--orchestrate` > env
`KTKIT_ORCHESTRATE` > `orchestrate:` in models.yml > the switch's `orchestrate`
key > `off` -- off until a user turns it on, on install and on upgrade. `tier` is everything above: the cell table and routing between the
engines. `share` keeps the routing and drops the table: every Claude dispatch
runs on the session's own model and effort (`/model`, `/effort`), every Codex
call on Codex's own `config.toml` -- `effective()` returns the pair `session` /
`config` instead of a cell's. `off` drops both: nothing is routed to Codex and
nothing is passed to a dispatch, a plain Claude session. `balance:` (`pace` or
`percent`) pins the rule `auto` routes by, on the same ladder with env
`KTKIT_BALANCE` and default `pace`.

`resolve --agent-type` also prints the `pass:` line for that agent -- the line
`dispatch_log.py` prints inside a run, from the same code (R18).

`argv` prints the command as a JSON list -- the form a runner executes without
a shell re-parsing it; `--shell` prints the same command quoted for a shell.

Exit status
    0  ok -- resolve printed one JSON line; doctor found nothing that skews a call
    1  doctor: at least one SKEW line
    2  unusable arguments: unknown cell, engine or profile, or a cell the engine
       does not have (`guard` on codex)

Stdlib only, Python 3.9. Only `set` and `unset` write: <plugin data>/config.json
or the `profile:` line of models.yml, each by writing a temporary file and
renaming it over the old one, keeping every other key.
"""
import argparse
import glob
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time

try:
    import fcntl
except ImportError:                       # not on this platform: writes run unlocked
    fcntl = None

CELLS = ("senior", "middle.write", "middle.find", "middle", "junior", "junior.find", "guard")
ENGINES = ("claude", "codex")
# Which engine a run may route work to (`--engine`): `claude` routes nothing, `codex` prefers Codex for
# work both engines can do, `auto` weighs the two quota readings (scripts/route.py).
ENGINE_MODES = ("claude", "codex", "auto")
PROFILES = (1, 2)
# Whether the cell table and the routing between engines apply (8.2.0): `tier` both, `share` the routing
# only -- every dispatch on the session's pair (Claude) or Codex's config.toml -- and `off` neither.
ORCHESTRATE_MODES = ("off", "share", "tier")
BALANCES = ("pace", "percent")
SESSION = "session"                       # the Claude pair of `share` and `off`: the session's /model and /effort
CODEX_CONFIG = "config"                   # the Codex pair of `share`: Codex's own config.toml
EFFORTS = ("low", "medium", "high", "xhigh", "max")

# The matrix of references/models.md. (cell, engine) -> {profile: (model, effort)}.
DEFAULTS = {
    ("senior", "claude"): {1: ("opus", "high"), 2: ("opus", "medium")},
    ("senior", "codex"): {1: ("gpt-6.2-sol", "xhigh"), 2: ("gpt-6.2-sol", "high")},
    ("middle.write", "claude"): {1: ("opus", "medium"), 2: ("opus", "low")},
    ("middle.find", "claude"): {1: ("sonnet", "high"), 2: ("sonnet", "medium")},
    ("middle", "codex"): {1: ("gpt-6.2-sol", "high"), 2: ("gpt-6.2-sol", "medium")},
    ("junior", "claude"): {1: ("sonnet", "medium"), 2: ("sonnet", "low")},
    ("junior.find", "claude"): {1: ("sonnet", "medium"), 2: ("haiku", "high")},
    ("junior", "codex"): {1: ("gpt-6.2-sol", "medium"), 2: ("gpt-6.1-terra", "high")},
    ("guard", "claude"): {1: ("sonnet", "low"), 2: ("sonnet", "low")},
}

# A cell asked for on an engine that does not have it resolves to the engine's
# cell of the same level. A claude worker at middle level writes code.
ENGINE_CELL = {
    ("middle.write", "codex"): "middle",
    ("middle.find", "codex"): "middle",
    ("junior.find", "codex"): "junior",
    ("middle", "claude"): "middle.write",
}

# Resolved to the profile-1 pair until the step that opens it.
HOLD = {("junior.find", "claude", 2)}

# One pair for both profiles.
PINNED = {("guard", "claude")}

# Model classes, for "profile 2 is never stronger than profile 1".
MODEL_RANK = {
    "claude": {"haiku": 1, "sonnet": 2, "opus": 3, "fable": 4},
    "codex": {"gpt-6.1-terra": 1, "gpt-6.2-sol": 2},
}
EFFORT_RANK = {e: i for i, e in enumerate(EFFORTS, 1)}

CLAUDE_ALIASES = ("haiku", "sonnet", "opus", "fable")
CODEX_ID = re.compile(r"\Agpt-\d+(?:\.\d+)?-[a-z]+\Z")

MODELS_YML = os.path.join(".claude", "claude", "models.yml")
MIN_CLAUDE_CODE = (2, 1, 292)


# ---------------------------------------------------------------- reading

_ROOTS = {}


def repo_root(path):
    """The git top level of `path`, or `path` itself outside a repository.

    Asked once per path per process, with a two-second limit: hooks call this,
    and a hook has five seconds in all.
    """
    path = os.path.abspath(path or os.getcwd())
    if path not in _ROOTS:
        root = path
        try:
            out = subprocess.run(["git", "-C", path, "rev-parse", "--show-toplevel"],
                                 capture_output=True, text=True, timeout=2)
            if out.returncode == 0 and out.stdout.strip():
                root = out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
        _ROOTS[path] = root
        _ROOTS.setdefault(root, root)
    return _ROOTS[path]


def read_yaml(path, problems):
    """A two-level YAML subset: `key: value`, and `key:` followed by indented `sub: value`.

    Returns (top, blocks) where `top` maps scalar keys to strings and `blocks`
    maps a block key to [(line number, sub, value)]. None when the file does not
    exist. Every line it cannot read is added to `problems` with its number, and
    a malformed top-level line ends the block above it, so that the indented
    lines under it are never filed under the wrong cell.
    """
    if not path or not os.path.isfile(path):
        return None
    try:
        lines = io.open(path, encoding="utf-8", errors="replace").read().splitlines()
    except OSError as exc:
        problems.append("models.yml: unreadable (%s) -- every value comes from the defaults" % exc)
        return None
    top, blocks, current = {}, {}, None
    for number, raw in enumerate(lines, 1):
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indented = line[:1] in (" ", "\t")
        m = re.match(r"^\s+([\w.-]+):\s*(.*?)\s*$", line) if indented else re.match(r"^([\w.-]+):\s*(.*?)\s*$", line)
        if not m:
            problems.append("models.yml:%d: `%s` -- not `key: value`, ignored" % (number, line.strip()))
            if not indented:
                current = None
            continue
        key, value = m.group(1), m.group(2).strip("\"'")
        if not indented:
            if value:
                top.setdefault(key, []).append((number, value))
                current = None
            else:
                current = key
                blocks.setdefault(current, [])
            continue
        if current is None:
            problems.append("models.yml:%d: `%s` -- indented under no cell, ignored" % (number, line.strip()))
            continue
        blocks[current].append((number, key, value))
    return top, blocks


def valid_model(engine, model):
    if engine == "claude":
        return model in CLAUDE_ALIASES
    return bool(CODEX_ID.match(model))


def load_overrides(repo):
    """(overrides, repo_profile, problems, unhold, repo_engine, keys) from <repo>/.claude/claude/models.yml;
    `keys` holds the repository's `orchestrate` and `balance`, None when unset."""
    problems = []
    parsed = read_yaml(os.path.join(repo, MODELS_YML), problems)
    overrides, unhold, keys = {}, set(), {"orchestrate": None, "balance": None}
    if parsed is None:
        return overrides, None, problems, unhold, None, keys
    top, blocks = parsed
    profile, repo_engine = None, None
    for key, values in top.items():
        if key == "unhold":
            # A repository may open a held entry for itself -- the trial repository of an A/B run.
            for n, v in values:
                m = re.match(r"^([\w.]+)\.(claude|codex)\.([12])$", v.strip())
                entry = (m.group(1), m.group(2), int(m.group(3))) if m else None
                if entry in HOLD:
                    unhold.add(entry)
                else:
                    problems.append("models.yml:%d: `unhold: %s` -- not a held entry (%s), ignored"
                                    % (n, v, ", ".join("%s.%s.%d" % h for h in sorted(HOLD))))
            continue
        if key in ("orchestrate", "balance"):
            allowed = ORCHESTRATE_MODES if key == "orchestrate" else BALANCES
            if len(values) > 1:
                problems.append("models.yml:%d: `%s` set again (first at line %d); the last valid value wins"
                                % (values[-1][0], key, values[0][0]))
            for n, v in values:
                if v.strip() not in allowed:
                    problems.append("models.yml:%d: `%s: %s` -- not one of %s, ignored" % (n, key, v, ", ".join(allowed)))
            valid = [v.strip() for n, v in values if v.strip() in allowed]
            keys[key] = valid[-1] if valid else None
            continue
        if key not in ("profile", "engine"):
            problems.append("models.yml:%d: top-level `%s` is not a known key, ignored" % (values[0][0], key))
            continue
        if len(values) > 1:
            problems.append("models.yml:%d: `%s` set again (first at line %d); the last valid value wins"
                            % (values[-1][0], key, values[0][0]))
        if key == "profile":
            valid = [(n, v) for n, v in values if parse_profile(v) is not None]
            for n, v in values:
                if parse_profile(v) is None:
                    problems.append("models.yml:%d: `profile: %s` -- not 1 or 2, ignored" % (n, v))
            profile = valid[-1][1] if valid else None
        if key == "engine":
            valid = [v.strip() for n, v in values if v.strip() in ENGINE_MODES]
            for n, v in values:
                if v.strip() not in ENGINE_MODES:
                    problems.append("models.yml:%d: `engine: %s` -- not one of %s, ignored"
                                    % (n, v, ", ".join(ENGINE_MODES)))
            repo_engine = valid[-1] if valid else None
    for cell, entries in blocks.items():
        if cell not in CELLS:
            problems.append("models.yml: unknown cell `%s` -- ignored" % cell)
            continue
        seen = {}
        for number, key, value in entries:
            where = "models.yml:%d: `%s.%s`" % (number, cell, key)
            m = re.match(r"^(claude|codex)\.([12])$", key)
            if not m:
                problems.append("%s -- a key is <engine>.<profile>, ignored" % where)
                continue
            engine, prof = m.group(1), int(m.group(2))
            if (engine, prof) in seen:
                problems.append("%s -- set again (first at line %d); the last valid value wins"
                                % (where, seen[(engine, prof)]))
            else:
                seen[(engine, prof)] = number
            if (cell, engine) not in DEFAULTS:
                problems.append("%s -- `%s` has no %s cell, ignored" % (where, cell, engine))
                continue
            parts = value.split()
            if len(parts) != 2 or parts[1] not in EFFORTS:
                problems.append("%s: %s -- a value is `<model> <effort>`, ignored" % (where, value or "(empty)"))
                continue
            if not valid_model(engine, parts[0]):
                problems.append("%s: %s -- `%s` is not a %s model (%s), ignored" % (
                    where, value, parts[0], engine,
                    "one of " + ", ".join(CLAUDE_ALIASES) if engine == "claude" else "gpt-<version>-<name>"))
                continue
            overrides[(cell, engine, prof)] = (parts[0], parts[1])
    for (cell, engine, prof) in sorted(overrides):
        if (cell, engine, prof) in HOLD and (cell, engine, prof) not in unhold:
            problems.append("models.yml: `%s.%s.%d` is held until its build step opens it -- not applied"
                            % (cell, engine, prof))
        if (cell, engine) in PINNED and prof == 2:
            problems.append("models.yml: `%s.%s.2` -- `%s` has one pair for both profiles, set `%s.1`; not applied"
                            % (cell, engine, cell, engine))
    return overrides, profile, problems, unhold, repo_engine, keys


def parse_profile(value):
    try:
        p = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return p if p in PROFILES else None


CONFIG = "config.json"
BROKEN = object()                           # a switch file that is there but cannot be read


PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def plugin_id():
    """`<name>@<marketplace>` for an installed copy, `<name>@inline` for one loaded with --plugin-dir, or None."""
    try:
        name = json.load(io.open(os.path.join(PLUGIN_ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    cache = os.path.realpath(os.path.join(config, "plugins", "cache"))
    root = os.path.realpath(PLUGIN_ROOT)
    market = "inline"
    if root.startswith(cache + os.sep):
        parts = os.path.relpath(root, cache).split(os.sep)
        if len(parts) >= 2 and parts[1] == name:
            market = parts[0]
    return "%s@%s" % (name, market)


def installed_profile(option="model_profile"):
    """The `model_profile` (or another option's) answer in the user's settings (`pluginConfigs`), or None.

    Hooks get it as CLAUDE_PLUGIN_OPTION_MODEL_PROFILE; a Bash command does not,
    so this reads where Claude Code stores it: `pluginConfigs[<plugin id>].options`
    of the user settings file (docs: settings-reference, `pluginConfigs`).
    """
    ident = plugin_id()
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    try:
        data = json.load(io.open(os.path.join(config, "settings.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    node = data
    for step in ("pluginConfigs", ident, "options", option):
        if not isinstance(node, dict) or not step:
            return None                     # any level of the wrong shape: no answer, never a crash
        node = node.get(step)
    return str(node) if isinstance(node, (str, int)) and not isinstance(node, bool) else None


def derived_data_dir():
    """The plugin data directory, worked out from where this plugin is installed.

    `CLAUDE_PLUGIN_DATA` is set for hooks and substituted into skill text, but it
    is not in the environment of a command the Bash tool runs. The docs give the
    rule instead: `~/.claude/plugins/data/<id>/`, with `<id>` the plugin
    identifier -- `<name>@<marketplace>` for an installed plugin, `<name>@inline`
    for one loaded with --plugin-dir -- and every character other than a letter,
    digit, `_` or `-` replaced by `-`. Returns it only when it exists.
    """
    ident = plugin_id()
    if not ident:
        return None
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    path = os.path.join(config, "plugins", "data", re.sub(r"[^A-Za-z0-9_-]", "-", ident))
    return path if os.path.isdir(path) else None


SESSION_ID = re.compile(r"\A[A-Za-z0-9_-]{1,80}\Z")


def session_path(data, sid):
    """<data>/sessions/<sid>.json for a well-formed session id, else None."""
    if not data or not isinstance(sid, str) or not SESSION_ID.match(sid):
        return None
    return os.path.join(data, "sessions", "%s.json" % sid)


def read_session(data, sid):
    path = session_path(data, sid)
    if not path or not os.path.isfile(path):
        return None
    try:
        rec = json.load(io.open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def data_dir(explicit=None):
    return explicit or os.environ.get("CLAUDE_PLUGIN_DATA") or derived_data_dir()


def read_switch(data, problems):
    """(profile value, rev) of the user switch, or (None, 0)."""
    if not data:
        return None, 0
    path = os.path.join(data, CONFIG)
    if not os.path.isfile(path):
        return None, 0
    try:
        cfg = json.load(io.open(path, encoding="utf-8"))
    except (OSError, ValueError) as exc:
        problems.append("%s unreadable (%s) -- the switch is ignored" % (path, exc.__class__.__name__))
        return BROKEN, 0
    if not isinstance(cfg, dict):
        problems.append("%s is not a JSON object -- the switch is ignored" % path)
        return BROKEN, 0
    return cfg.get("profile"), cfg.get("rev") if isinstance(cfg.get("rev"), int) else 0


def profile_flag(args):
    """(seen, value or None): the --profile of an argument list, argparse-style -- last wins, `--` ends it.

    One parser for every surface that reads the flag: the typed command (profile-switch.py) and the
    Skill tool's `args` (prereq-gate.py).
    """
    seen, value = False, None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        if a == "--profile":
            seen = True
            value = args[i + 1] if i + 1 < len(args) else None
            i += 2
            continue
        if a.startswith("--profile="):
            seen, value = True, a.split("=", 1)[1]
        i += 1
    return seen, value


def engine_flag(args):
    """(seen, value or None): the --engine of an argument list, read exactly like --profile."""
    seen, value = False, None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        if a == "--engine":
            seen = True
            value = args[i + 1] if i + 1 < len(args) else None
            i += 2
            continue
        if a.startswith("--engine="):
            seen, value = True, a.split("=", 1)[1]
        i += 1
    return seen, value


def parse_engine(value):
    v = str(value).strip() if value is not None else ""
    return v if v in ENGINE_MODES else None


def pick_engine(flag, repo_engine, problems, user=None, install=None):
    """(engine mode, source): flag > env KTKIT_ENGINE > repo > user switch > install option > auto.

    The default is `auto` since 8.1.0: work both engines can do goes to the side with less quota
    pressure, and Codex not installed or not callable keeps everything on Claude (route.py).
    """
    candidates = [("flag", flag), ("env", os.environ.get("KTKIT_ENGINE")), ("repo", repo_engine),
                  ("user", user), ("install", install)]
    for source, value in candidates:
        if value is None or str(value).strip() == "":
            continue
        e = parse_engine(value)
        if e is None:
            problems.append("engine from %s is `%s` -- not one of %s, ignored" % (source, value, ", ".join(ENGINE_MODES)))
            continue
        return e, source
    return "auto", "default"


def read_user_engine(data):
    """The `engine` key of the user switch, or None (an unreadable file is reported by read_switch)."""
    if not data:
        return None
    try:
        cfg = json.load(io.open(os.path.join(data, CONFIG), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return cfg.get("engine") if isinstance(cfg, dict) else None


def read_user_key(data, key):
    """One key of the user switch, or None (an unreadable file is reported by read_switch)."""
    if not data:
        return None
    try:
        cfg = json.load(io.open(os.path.join(data, CONFIG), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return cfg.get(key) if isinstance(cfg, dict) else None


def pick_key(key, allowed, default, flag, env, repo_value, user, problems):
    """(value, source) of `orchestrate` or `balance`: flag > env > repo > user switch > default."""
    for source, value in (("flag", flag), ("env", os.environ.get(env)), ("repo", repo_value), ("user", user)):
        if value is None or str(value).strip() == "":
            continue
        v = str(value).strip()
        if v not in allowed:
            problems.append("%s from %s is `%s` -- not one of %s, ignored" % (key, source, value, ", ".join(allowed)))
            continue
        return v, source
    return default, "default"


def pick_profile(flag, repo_profile, problems, user=None, install=None):
    """(profile, source): the first valid source in precedence order."""
    candidates = [("flag", flag), ("env", os.environ.get("KTKIT_PROFILE")), ("repo", repo_profile),
                  ("user", user), ("install", install)]
    for source, value in candidates:
        if value is None or str(value).strip() == "":
            continue
        p = parse_profile(value)
        if p is None:
            problems.append("profile from %s is `%s` -- not 1 or 2, ignored" % (source, value))
            continue
        return p, source
    return 1, "default"


def orchestrate_now(repo, data=None):
    """The orchestrate mode alone, read in precedence order (env, the repository's models.yml, the switch) and
    nothing else: the last read a caller makes right before it starts Codex, kept as short as a read can be."""
    env = (os.environ.get("KTKIT_ORCHESTRATE") or "").strip()
    if env in ORCHESTRATE_MODES:
        return env
    parsed = read_yaml(os.path.join(repo_root(repo), MODELS_YML), [])
    if parsed:
        valid = [v.strip() for _n, v in parsed[0].get("orchestrate", []) if v.strip() in ORCHESTRATE_MODES]
        if valid:
            return valid[-1]
    user = str(read_user_key(data_dir(data), "orchestrate") or "").strip()
    return user if user in ORCHESTRATE_MODES else "off"


def config_stamp(repo, data=None):
    """What every setting is read from, as one comparable value: the env keys and the bytes of the repository's
    models.yml and of the switch. Equal before and after a read ⇒ nothing changed while it was read."""
    env = tuple(os.environ.get(k) for k in ("KTKIT_ORCHESTRATE", "KTKIT_PROFILE", "KTKIT_ENGINE", "KTKIT_BALANCE"))
    blobs = []
    d = data_dir(data)
    for path in (os.path.join(repo_root(repo), MODELS_YML), os.path.join(d, CONFIG) if d else None):
        try:
            if not path or not stat.S_ISREG(os.stat(path).st_mode):
                blobs.append(None)          # no switch without a data directory; never a FIFO or a device
                continue
            with io.open(path, "rb") as fh:
                blobs.append(fh.read())
        except OSError:
            blobs.append(None)
    return env, tuple(blobs)


class Context(object):
    """Everything one invocation resolves against, read once."""

    def __init__(self, repo=None, profile=None, data=None, install=None, engine=None, orchestrate=None,
                 balance=None):
        self.repo = repo_root(repo)
        (self.overrides, self.repo_profile, self.problems, self.unhold, self.repo_engine,
         keys) = load_overrides(self.repo)
        self.repo_orchestrate, self.repo_balance = keys["orchestrate"], keys["balance"]
        self.data = data_dir(data)
        self.user_profile, self.rev = read_switch(self.data, self.problems)
        # True when a source that could decide the profile is present but unreadable: the
        # profile below is then a fallback, good for showing, not for refusing a dispatch.
        self.unverified = self.user_profile is BROKEN or (
            self.user_profile is not None and parse_profile(self.user_profile) is None)
        switch_broken = self.user_profile is BROKEN
        if self.user_profile is BROKEN:
            self.user_profile = None
        self.install_profile = install if install is not None else (
            os.environ.get("CLAUDE_PLUGIN_OPTION_MODEL_PROFILE") or installed_profile())
        self.profile, self.profile_source = pick_profile(profile, self.repo_profile, self.problems,
                                                         self.user_profile, self.install_profile)
        self.user_engine = read_user_engine(self.data)
        self.install_engine = os.environ.get("CLAUDE_PLUGIN_OPTION_MODEL_ENGINE") or installed_profile("model_engine")
        self.engine, self.engine_source = pick_engine(engine, self.repo_engine, self.problems,
                                                      self.user_engine, self.install_engine)
        self.orchestrate, self.orchestrate_source = pick_key(
            "orchestrate", ORCHESTRATE_MODES, "off", orchestrate, "KTKIT_ORCHESTRATE", self.repo_orchestrate,
            read_user_key(self.data, "orchestrate"), self.problems)
        self.balance, self.balance_source = pick_key(
            "balance", BALANCES, "pace", balance, "KTKIT_BALANCE", self.repo_balance,
            read_user_key(self.data, "balance"), self.problems)
        # True when the mode is the default only because a file that could set it is there but unreadable: a
        # hook then knows no mode to act on (it lets through, or says nothing), rather than act on `tier`
        repo_broken = any(p.startswith("models.yml: unreadable") for p in self.problems)
        # in precedence order: an unreadable source above the one that decided could have decided otherwise
        self.mode_unverified = (self.orchestrate_source == "default" and (switch_broken or repo_broken)) or (
            self.orchestrate_source == "user" and repo_broken)
        if self.orchestrate == "off":
            # off routes nothing, whatever the engine key says: the session is a plain Claude session
            self.engine_set = (self.engine, self.engine_source)
            self.engine, self.engine_source = "claude", "orchestrate off"

    def fingerprint(self):
        """What a session must notice: the profile in force, its source, the switch rev and the repo's table."""
        repo_table = sorted("%s.%s.%d=%s %s" % (c, e, p, m, f) for (c, e, p), (m, f) in self.overrides.items())
        return {"profile": self.profile, "source": self.profile_source, "rev": self.rev,
                "repo_profile": self.repo_profile, "user_profile": self.user_profile, "repo_table": repo_table,
                "engine": self.engine, "engine_source": self.engine_source,
                "orchestrate": self.orchestrate, "orchestrate_source": self.orchestrate_source}

    def pair(self, cell, engine, prof):
        """(model, effort, source) of one entry after overrides, hold and pin."""
        if (cell, engine) in PINNED and prof == 2:
            model, effort, source = self.pair(cell, engine, 1)
            return model, effort, source
        if (cell, engine, prof) in HOLD and (cell, engine, prof) not in self.unhold:
            model, effort, _src = self.pair(cell, engine, 1)
            return model, effort, "hold"
        if (cell, engine, prof) in self.overrides:
            model, effort = self.overrides[(cell, engine, prof)]
            return model, effort, "repo"
        model, effort = DEFAULTS[(cell, engine)][prof]
        return model, effort, "default"

    def resolve(self, cell, engine="claude", profile=None):
        """One dict: the effective model and effort of (cell, engine, profile)."""
        prof = profile or self.profile
        actual = ENGINE_CELL.get((cell, engine), cell)
        if (actual, engine) not in DEFAULTS:
            raise KeyError("cell `%s` has no %s engine" % (cell, engine))
        model, effort, source = self.pair(actual, engine, prof)
        out = {"cell": actual, "engine": engine, "profile": prof,
               "model": model, "effort": effort, "source": source}
        if profile is None:
            out["profile_source"] = self.profile_source
        if actual != cell:
            out["asked"] = cell
        if source == "hold":
            declared = DEFAULTS[(actual, engine)][prof]
            out["declared"] = {"model": declared[0], "effort": declared[1]}
        return out


    def effective(self, cell, engine="claude", profile=None):
        """What a dispatch of `cell` runs on under the orchestration mode in force: the cell's pair
        (`resolve`) under `tier`; under `share` and `off` the session's pair on Claude and Codex's
        config.toml on Codex -- `model` and `effort` are then `session` or `config`, not a value."""
        if self.orchestrate == "tier":
            return self.resolve(cell, engine, profile)
        actual = ENGINE_CELL.get((cell, engine), cell)
        if (actual, engine) not in DEFAULTS:
            raise KeyError("cell `%s` has no %s engine" % (cell, engine))
        pair = SESSION if engine == "claude" else CODEX_CONFIG
        out = {"cell": actual, "engine": engine, "profile": profile or self.profile, "model": pair, "effort": pair,
               "source": "orchestrate %s" % self.orchestrate, "orchestrate": self.orchestrate,
               "orchestrate_source": self.orchestrate_source}
        if profile is None:
            out["profile_source"] = self.profile_source
        if actual != cell:
            out["asked"] = cell
        return out


# ---------------------------------------------------------------- codex

def codex_argv(model, effort, repo, out_file, sandbox="read-only"):
    """The Codex command line: brief on stdin, no --ephemeral (the rollout is the evidence). The pair
    `config` (orchestrate share) passes neither `-m` nor the effort: Codex runs its config.toml's (T16)."""
    pair = [] if model == CODEX_CONFIG else ["-m", model, "-c", 'model_reasoning_effort="%s"' % effort]
    return ["codex", "exec"] + pair + ["-s", sandbox, "-C", repo, "--json", "-o", out_file, "-"]


def codex_models():
    """(slugs -> supported efforts, path) from $CODEX_HOME/models_cache.json, or (None, reason)."""
    home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
    path = os.path.join(home, "models_cache.json")
    if not os.path.isfile(path):
        return None, "no models_cache.json under %s" % home
    try:
        data = json.load(io.open(path, encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, "models_cache.json unreadable: %s" % exc
    items = data.get("models") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return None, "models_cache.json has no list of models -- format changed?"
    out = {}
    for m in items:
        slug = m.get("slug") if isinstance(m, dict) else None
        if isinstance(slug, str) and slug:
            levels = m.get("supported_reasoning_levels")
            efforts = [lv.get("effort") for lv in levels if isinstance(lv, dict)] if isinstance(levels, list) else []
            out[slug] = [e for e in efforts if isinstance(e, str)] or None
    if not out:
        return None, "models_cache.json lists no model slug -- format changed?"
    return out, path


# ---------------------------------------------------------------- doctor

def claude_code_version():
    """(version tuple, text) of the Claude Code that runs this session, or (None, reason)."""
    candidates = []
    if os.environ.get("CLAUDE_CODE_EXECPATH"):
        candidates.append(os.environ["CLAUDE_CODE_EXECPATH"])
    candidates.append("claude")
    for exe in candidates:
        try:
            out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            continue
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", out.stdout or "")
        if m:
            return tuple(int(x) for x in m.groups()), "%s (%s)" % (m.group(0), exe)
    return None, "no `claude --version` answered"


def settings_files(repo):
    home = os.path.expanduser("~/.claude")
    config = os.environ.get("CLAUDE_CONFIG_DIR") or home
    return [os.path.join(config, "settings.json"),
            os.path.join(repo, ".claude", "settings.json"),
            os.path.join(repo, ".claude", "settings.local.json"),
            "/Library/Application Support/ClaudeCode/managed-settings.json",
            "/etc/claude-code/managed-settings.json"]


def codex_environment(repo):
    """Doctor rows about where Codex runs from: its home, stale copies, and the sandbox setting it needs.

    Read-only. Nothing here infers a permission mode; it reports what the files say.
    """
    rows = []
    legacy = os.path.expanduser("~/.codex")
    home = os.environ.get("CODEX_HOME")
    if home:
        rows.append(("INFO", "codex home", "CODEX_HOME=%s" % home))
        if os.path.realpath(home) != os.path.realpath(legacy) and os.path.isdir(legacy):
            rows.append(("INFO", "codex home", "~/.codex is another home -- its config and models cache are not "
                         "this account's (an Orca-launched session sets CODEX_HOME)"))
    else:
        rows.append(("INFO", "codex home", "CODEX_HOME unset -- ~/.codex"))
    copies = os.path.join(legacy, "skills")
    if home and os.path.realpath(home) != os.path.realpath(legacy) and os.path.isdir(copies):
        names = sorted(n for n in os.listdir(copies) if not n.startswith("."))
        if names:
            rows.append(("INFO", "codex skills", "%d hand copies under ~/.codex/skills/ (%s) -- a Codex launched with "
                         "this CODEX_HOME does not read them; ktkit's role contracts travel inside the brief "
                         "(scripts/route.py)" % (len(names), ", ".join(names[:5]) + (" …" if len(names) > 5 else ""))))
    # Claude Code applies settings highest first: managed, then local project, shared project, user
    # (command-line --settings sit between managed and local, and no file shows them). The managed tier
    # on macOS is managed-settings.json and its managed-settings.d/ drop-ins.
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    managed = "/Library/Application Support/ClaudeCode"
    tiers = [("managed", sorted(glob.glob(os.path.join(managed, "managed-settings.d", "*.json")))
              + [os.path.join(managed, "managed-settings.json")]),
             ("local", [os.path.join(repo, ".claude", "settings.local.json")]),
             ("project", [os.path.join(repo, ".claude", "settings.json")]),
             ("user", [os.path.join(config, "settings.json")])]
    found, unreadable = None, []
    for tier, paths in tiers:
        values = []
        for path in paths:
            if not os.path.exists(path):
                continue
            try:
                data = json.load(io.open(path, encoding="utf-8"))
            except (OSError, ValueError) as exc:
                unreadable.append("%s (%s)" % (path, exc.__class__.__name__))
                continue
            box = data.get("sandbox") if isinstance(data, dict) else None
            if isinstance(box, dict) and "allowUnsandboxedCommands" in box:
                values.append((path, box.get("allowUnsandboxedCommands")))
        if values:
            found = values[0] if len({v for _p, v in values}) == 1 else ("several %s files" % tier, "conflict")
            break
        if unreadable:
            break                           # a higher tier we could not read may hold the effective value
    if unreadable and not found:
        rows.append(("SKIP", "codex sandbox", "cannot read %s -- the effective sandbox.allowUnsandboxedCommands is "
                     "unknown; the executor probe (`preflight.py --groups executor`) decides" % "; ".join(unreadable)))
    elif found and found[1] == "conflict":
        rows.append(("SKIP", "codex sandbox", "%s set sandbox.allowUnsandboxedCommands differently -- the effective "
                     "value is unknown; the executor probe decides" % found[0]))
    elif found and found[1] is False:
        rows.append(("SKEW", "codex sandbox", "%s sets sandbox.allowUnsandboxedCommands false -- `codex exec` fails "
                     "inside the Bash sandbox, so the codex engine falls back to claude" % found[0]))
    else:
        rows.append(("INFO", "codex sandbox", "`codex exec` fails inside the Bash sandbox (Operation not permitted); "
                     "each call runs outside it%s. Fewer prompts: add it to `sandbox.excludedCommands` yourself -- "
                     "ktkit never writes settings" % (" (%s allows it)" % found[0] if found else "")))
    return rows


def doctor(ctx, lead_model=None):
    """[(status, check, detail)] -- status is OK, SKEW, SKIP or INFO."""
    rows = []
    env = os.environ
    seen = read_session(ctx.data, env.get("CLAUDE_CODE_SESSION_ID")) or {}
    if not lead_model and seen.get("lead_model"):
        lead_model = seen["lead_model"]

    if env.get("CLAUDE_CODE_EFFORT_LEVEL"):
        rows.append(("SKEW", "CLAUDE_CODE_EFFORT_LEVEL",
                     "set to `%s` -- overrides the effort of every cell" % env["CLAUDE_CODE_EFFORT_LEVEL"]))
    else:
        rows.append(("OK", "CLAUDE_CODE_EFFORT_LEVEL", "not set"))
    if env.get("CLAUDE_CODE_SUBAGENT_MODEL_FORCE") in ("1", "true", "TRUE"):
        rows.append(("SKEW", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE", "set -- a dispatch cannot pass its cell's model"))
    else:
        rows.append(("OK", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE", "not set"))

    version, text = claude_code_version()
    if version is None:
        rows.append(("SKIP", "Claude Code version", text))
    elif version < MIN_CLAUDE_CODE:
        rows.append(("SKEW", "Claude Code version", "%s -- the per-call `effort` needs 2.1.292 or later" % text))
    else:
        rows.append(("OK", "Claude Code version", text))

    pinned = ["%s=%s" % (k, env[k]) for k in ("ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
                                               "ANTHROPIC_DEFAULT_HAIKU_MODEL") if env.get(k)]
    provider = [k for k in ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
                if env.get(k) in ("1", "true", "TRUE")]
    if pinned or provider:
        rows.append(("SKEW", "model aliases", "an alias may select another version: %s"
                     % ", ".join(pinned + provider)))
    else:
        rows.append(("OK", "model aliases", "first-party aliases, nothing pinned"))

    found, unread, read = [], [], 0
    for path in settings_files(ctx.repo):
        if not os.path.isfile(path):
            continue
        try:
            data = json.load(io.open(path, encoding="utf-8"))
        except (OSError, ValueError) as exc:
            unread.append("%s (%s)" % (path, exc.__class__.__name__))
            continue
        if not isinstance(data, dict):
            unread.append("%s (not a JSON object)" % path)
            continue
        read += 1
        for key in ("maxEffortLevel", "availableModels"):
            if key in data:
                found.append("%s in %s" % (key, path))
    if found:
        rows.append(("SKEW", "settings caps", "may cap or substitute a cell's pair: %s" % "; ".join(found)))
    elif unread:
        rows.append(("SKIP", "settings caps", "could not read %s -- caps there are unknown" % ", ".join(unread)))
    else:
        rows.append(("OK", "settings caps", "no maxEffortLevel or availableModels in the %d settings file(s) read" % read))
    rows.append(("INFO", "organization caps and agent.spawn mods", "not exposed to a script -- not checked"))

    lead_effort = env.get("CLAUDE_EFFORT")
    expected = ctx.resolve("senior")
    if ctx.orchestrate != "tier":
        rows.append(("INFO", "orchestrate", "%s (source: %s) -- %s" % (ctx.orchestrate, ctx.orchestrate_source, MODE_TEXT[ctx.orchestrate])))
        if ctx.orchestrate == "share" and lead_model and not re.match(r"^claude-(opus|sonnet|haiku|fable)-", lead_model) \
                and lead_model not in CLAUDE_ALIASES:
            rows.append(("SKEW", "lead model", "`%s` has no alias (opus, sonnet, haiku, fable): a ktkit agent whose "
                         "file declares a model is passed none and runs its file's model" % lead_model))
        lead_effort = lead_model = None
        rows.append(("SKIP", "lead model and effort", "no cell table under orchestrate %s: the session's pair is the pair"
                     % ctx.orchestrate))
    elif lead_effort:
        status = "OK" if lead_effort == expected["effort"] else "SKEW"
        rows.append((status, "lead effort", "`%s`; a lead that rules expects `senior` = `%s` -- `/effort %s`"
                     % (lead_effort, expected["effort"], expected["effort"])))
    else:
        rows.append(("SKIP", "lead effort", "CLAUDE_EFFORT not visible to this process"))
    if ctx.orchestrate != "tier":
        pass
    elif lead_model:
        alias = expected["model"]
        ok = lead_model == alias or re.match(r"^claude-%s-[\d-]+(?:\[1m\])?$" % re.escape(alias), lead_model) is not None
        rows.append(("OK" if ok else "SKEW", "lead model", "`%s`; `senior` expects `%s` -- `/model %s`"
                     % (lead_model, alias, alias)))
    else:
        rows.append(("SKIP", "lead model", "not known -- SessionStart carries no `model` field in every session"))

    have_codex = shutil.which("codex") is not None
    cached, where = codex_models() if have_codex else (None, None)
    if have_codex:
        rows += codex_environment(ctx.repo)
        try:
            import codex_setup                  # the role contracts as Codex skills (G16, L1/L2)
            rows += codex_setup.doctor_rows()
        except Exception:                       # noqa: BLE001 -- a report line, never a crash
            pass
    if not have_codex:
        rows.append(("SKIP", "codex", "not on PATH -- the codex engine is unavailable on this machine"))
    elif ctx.orchestrate != "tier":
        rows.append(("INFO", "codex models", "orchestrate %s: Codex runs the model and effort of its own config.toml, "
                     "no cell's pair" % ctx.orchestrate))
    elif cached is None:
        rows.append(("SKEW", "codex models", where))
    else:
        bad = []
        for (cell, engine), profiles in sorted(DEFAULTS.items()):
            if engine != "codex":
                continue
            for prof in PROFILES:
                r = ctx.resolve(cell, "codex", prof)
                if r["model"] not in cached:
                    bad.append("%s.%d `%s` is not in the account's model list" % (cell, prof, r["model"]))
                    continue
                levels = cached[r["model"]]
                if levels is None:
                    bad.append("%s.%d `%s` lists no supported efforts -- `%s` cannot be verified"
                               % (cell, prof, r["model"], r["effort"]))
                elif r["effort"] not in levels:
                    bad.append("%s.%d `%s` does not support `%s`" % (cell, prof, r["model"], r["effort"]))
        if bad:
            rows.append(("SKEW", "codex models", "; ".join(bad)))
        else:
            rows.append(("OK", "codex models", "every codex cell is in %s" % where))

    for (cell, engine, prof) in sorted(HOLD):
        if (cell, engine, prof) in ctx.unhold:
            rows.append(("INFO", "hold", "`%s` · %s · profile %d is opened by this repository (`unhold:`)"
                         % (cell, engine, prof)))
        else:
            rows.append(("INFO", "hold", "`%s` · %s · profile %d resolves to its profile-1 pair until it is opened"
                         % (cell, engine, prof)))
    for p in ctx.problems:
        rows.append(("SKEW", "models.yml", p))
    return rows


# ---------------------------------------------------------------- output

MODE_TEXT = {
    "tier": "tiering on, routing on: each cell runs its pair below, work both engines can do is routed by quota",
    "share": "tiering off, routing on: every ktkit Claude dispatch runs on the session's /model and /effort (an "
             "owner's agent keeps its model; a ktkit agent whose file declares a model other than inherit gets the "
             "session's alias, or none once the transcript shows a model no alias names), every Codex call on "
             "Codex's config.toml; work both engines can do is still routed by quota",
    "off": "tiering off, routing off: a plain Claude session -- nothing is passed to a dispatch, nothing goes to "
           "Codex, the lead hook is silent",
}


def mode_line(ctx):
    return "Orchestrate: %s (source: %s) -- %s · balance: %s (source: %s)" % (
        ctx.orchestrate, ctx.orchestrate_source, MODE_TEXT[ctx.orchestrate], ctx.balance, ctx.balance_source)


def table(ctx):
    out = [mode_line(ctx),
           "Profile in force: %d (source: %s) · engine: %s (source: %s) · repo: %s"
           % (ctx.profile, ctx.profile_source, ctx.engine, ctx.engine_source, ctx.repo)]
    if ctx.orchestrate != "tier":
        out.append("The table below is the `tier` table: it applies only when orchestrate is `tier`.")
    out += ["", "| Cell | Engine | Profile 1 | Profile 2 |", "|---|---|---|---|"]
    for (cell, engine) in DEFAULTS:
        cols = []
        for prof in PROFILES:
            r = ctx.resolve(cell, engine, prof)
            mark = {"repo": " (repo)", "hold": " (hold)"}.get(r["source"], "")
            cols.append("`%s` · `%s`%s" % (r["model"], r["effort"], mark))
        out.append("| `%s` | %s | %s | %s |" % (cell, engine, cols[0], cols[1]))
    notes = []
    for (cell, engine, prof) in sorted(HOLD - ctx.unhold):
        declared = DEFAULTS[(cell, engine)][prof]
        notes.append("hold: `%s` · %s · profile %d resolves to its profile-1 pair; declared `%s` · `%s`"
                     % (cell, engine, prof, declared[0], declared[1]))
    if os.environ.get("KTKIT_PROFILE") and ctx.profile_source == "env":
        notes.append("KTKIT_PROFILE=%s overrides the switch: `/ktkit:config` changes nothing until it is unset"
                     % os.environ["KTKIT_PROFILE"])
    if ctx.profile_source == "repo" and ctx.user_profile is not None:
        notes.append("this repository is pinned to profile %s; the switch (profile %s) does not apply here -- "
                     "`/ktkit:config --repo unset` removes the pin" % (ctx.repo_profile, ctx.user_profile))
    notes += ctx.problems
    if notes:
        out.append("")
        out += ["- " + n for n in notes]
    return "\n".join(out) + "\n"


def brief(ctx):
    """The table in force in four lines, for a hook's context (Ô §8.2: at most ten)."""
    if ctx.orchestrate != "tier":
        return "Orchestrate %s (source: %s): %s.\n" % (ctx.orchestrate, ctx.orchestrate_source,
                                                       MODE_TEXT[ctx.orchestrate])
    cells = []
    for cell in ("senior", "middle.write", "middle.find", "junior", "junior.find", "guard"):
        r = ctx.resolve(cell)
        cells.append("%s %s %s%s" % (cell, r["model"], r["effort"], " (hold)" if r["source"] == "hold" else ""))
    head = "Profile %d (source: %s)" % (ctx.profile, ctx.profile_source)
    if ctx.profile_source == "repo" and ctx.user_profile is not None:
        head += "; this repository is pinned — the switch (profile %s) does not apply here" % ctx.user_profile
    if ctx.engine != "claude" or ctx.engine_source != "default":
        head += " · engine %s (source: %s)" % (ctx.engine, ctx.engine_source)
    return "%s:\n  %s\n  %s\n" % (head, " · ".join(cells[:3]), " · ".join(cells[3:]))


def flag_context(args, repo, data=None):
    """The context for `--profile` and `--engine` given to one invocation, or None. Used by profile-switch.py (typed) and prereq-gate.py (Skill tool)."""
    seen, value = profile_flag(args)
    eseen, evalue = engine_flag(args)
    if not seen and not eseen:
        return None
    notes, prof, eng = [], None, None
    if seen:
        prof = parse_profile(value) if value is not None else None
        if prof is None:
            notes.append("`--profile` takes 1 or 2; this invocation keeps the profile in force.")
        else:
            notes.append("`--profile %d` for this invocation only — the switch is unchanged. Pass `--profile %d` to "
                         "every `models.py` and `dispatch_log.py` call of it." % (prof, prof))
    ctx = Context(repo, prof, data, engine=parse_engine(evalue) if eseen else None)
    if eseen:
        eng = parse_engine(evalue)
        if eng is None:
            notes.append("`--engine` takes %s; this invocation keeps the engine in force." % ", ".join(ENGINE_MODES))
        elif ctx.orchestrate == "off":
            notes.append("`--engine %s` has no effect: orchestrate is off (source: %s), the engine stays `claude`."
                         % (eng, ctx.orchestrate_source))
        else:
            notes.append("`--engine %s` for this invocation only — the switch is unchanged. Pass `--engine %s` to "
                         "every `route.py` call of it." % (eng, eng))
    return "[ktkit] %s\n%s" % (" ".join(notes), brief(ctx))


def cmd_resolve(a):
    ctx = Context(a.repo, a.profile, a.data, a.install_profile, orchestrate=a.orchestrate)
    try:
        r = ctx.effective(a.cell, a.engine)
    except KeyError as exc:
        print("NO-CELL  %s" % exc.args[0])
        return 2
    print(json.dumps(r, sort_keys=True))
    if a.agent_type and r["engine"] != "claude":
        print("pass: none (engine %s runs through route.py, not the Agent tool)" % r["engine"])
    elif a.agent_type:
        # Outside a run there is no agents.json: the caller says what the agent's file declares,
        # from `agents.py resolve --json` (`effort`), or the agent's tier stays unknown (R18).
        import dispatch_label
        tier, declared = dispatch_label.agent_tier(None, a.agent_type)
        if tier == "owner" and a.declared_effort is not None:
            declared = None if a.declared_effort == "none" else a.declared_effort
        print(dispatch_label.pass_text(tier, declared, a.agent_type, r))
    return 0


def cmd_argv(a):
    ctx = Context(a.repo, a.profile, a.data, a.install_profile, orchestrate=a.orchestrate)
    try:
        r = ctx.effective(a.cell, "codex")
    except KeyError as exc:
        print("NO-CELL  %s" % exc.args[0])
        return 2
    argv = codex_argv(r["model"], r["effort"], ctx.repo, a.out, a.sandbox)
    print(" ".join(shlex.quote(x) for x in argv) if a.shell else json.dumps(argv))
    return 0


def cmd_show(a):
    ctx = Context(a.repo, a.profile, a.data, a.install_profile)
    if a.json:
        rows = [ctx.resolve(c, e, p) for (c, e) in DEFAULTS for p in PROFILES]
        print(json.dumps({"profile": ctx.profile, "profile_source": ctx.profile_source,
                          "engine": ctx.engine, "engine_source": ctx.engine_source,
                          "orchestrate": ctx.orchestrate, "orchestrate_source": ctx.orchestrate_source,
                          "balance": ctx.balance, "balance_source": ctx.balance_source,
                          "repo": ctx.repo, "cells": rows, "problems": ctx.problems}, sort_keys=True))
    else:
        sys.stdout.write(table(ctx))
    return 0


def cmd_doctor(a):
    ctx = Context(a.repo, a.profile, a.data, a.install_profile)
    rows = doctor(ctx, a.lead_model)
    for status, check, detail in rows:
        print("%-4s  %s: %s" % (status, check, detail))
    return 1 if any(r[0] == "SKEW" for r in rows) else 0


def atomic_write(path, text):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    try:
        with io.open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def set_repo_profile(repo, value):
    """Write, replace or (value None) remove the top-level `profile:` line of models.yml, keeping the rest."""
    path = os.path.join(repo, MODELS_YML)
    with Locked(path):
        return _set_repo_key(path, "profile", value)


def set_repo_engine(repo, value):
    """Write, replace or (value None) remove the top-level `engine:` line of models.yml, keeping the rest."""
    path = os.path.join(repo, MODELS_YML)
    with Locked(path):
        return _set_repo_key(path, "engine", value)


def _set_repo_key(path, key, value):
    lines = io.open(path, encoding="utf-8").read().splitlines() if os.path.isfile(path) else []
    kept = [l for l in lines if not re.match(r"^%s:" % key, l)]
    if value is not None:
        kept.insert(0, "%s: %s" % (key, value))
    if not kept and value is None and os.path.isfile(path) and not lines:
        return path
    atomic_write(path, "\n".join(kept) + ("\n" if kept else ""))
    return path


class Locked(object):
    """An exclusive lock on <path>.lock around a read-modify-write."""

    def __init__(self, path):
        self.path = path + ".lock"

    def __enter__(self):
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.fh = io.open(self.path, "a")
        if fcntl is not None:
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if fcntl is not None:
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        self.fh.close()


def set_user_engine(data, value):
    """Set (or, with None, remove) the `engine` key of the user switch, keeping every other key; bumps `rev`."""
    return set_user_key(data, "engine", value)


def set_user_profile(data, value):
    return set_user_key(data, "profile", value)


def set_user_key(data, key, value):
    path = os.path.join(data, CONFIG)
    with Locked(path):
        cfg = {}
        if os.path.lexists(path):
            # A switch file that is there but cannot be read, or is not an object, holds somebody's
            # profile and rev: refuse rather than write a new file over it.
            try:
                cfg = json.load(io.open(path, encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise OSError("%s exists but cannot be read (%s); fix or remove it -- nothing changed"
                              % (path, exc.__class__.__name__))
            if not isinstance(cfg, dict):
                raise OSError("%s is not a JSON object; fix or remove it -- nothing changed" % path)
        if value is None:
            cfg.pop(key, None)
        else:
            cfg[key] = value
        cfg["rev"] = (cfg.get("rev") if isinstance(cfg.get("rev"), int) else 0) + 1
        cfg["changed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        atomic_write(path, json.dumps(cfg, sort_keys=True, indent=1) + "\n")
    return path, cfg["rev"]


def cmd_set(a):
    try:
        return _cmd_set(a)
    except OSError as exc:
        print("WRITE-FAILED  %s -- nothing changed" % exc)
        return 1


def _cmd_set(a):
    value = parse_profile(a.value)
    if value is None:
        print("BAD-PROFILE  %r -- a profile is 1 or 2" % a.value)
        return 2
    repo = repo_root(a.repo)
    if a.repo_scope:
        path = set_repo_profile(repo, value)
        print("SET  profile %d for this repository (%s)" % (value, path))
    else:
        data = data_dir(a.data)
        if not data:
            print("NO-DATA  the switch lives in the plugin data directory: pass --data \"${CLAUDE_PLUGIN_DATA}\"")
            return 2
        path, rev = set_user_profile(data, value)
        print("SET  profile %d for every repository (%s, rev %d)" % (value, path, rev))
        ctx = Context(repo, None, data, a.install_profile)
        if ctx.profile_source == "repo":
            print("NOTE  this repository is pinned to profile %s and keeps it -- `/ktkit:config --repo unset` removes the pin"
                  % ctx.repo_profile)
    sys.stdout.write("\n" + table(Context(repo, None, a.data, a.install_profile)))
    return 0


def cmd_record(a):
    """Append the profile applied at one chain step to <chain-dir>/models.json -- a record, never a source."""
    ctx = Context(a.repo, a.profile, a.data, a.install_profile)
    path = os.path.join(a.base, "models.json")
    with Locked(path):
        return _record(a, ctx, path)


def _record(a, ctx, path):
    rec = {"steps": []}
    if os.path.isfile(path):
        try:
            rec = json.load(io.open(path, encoding="utf-8"))
        except (OSError, ValueError):
            rec = {"steps": []}
    rec = rec if isinstance(rec, dict) and isinstance(rec.get("steps"), list) else {"steps": []}
    rec["steps"] = [s for s in rec["steps"] if isinstance(s, dict)]
    prev = rec["steps"][-1] if rec["steps"] else None
    entry = {"step": a.step, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "profile": ctx.profile,
             "attempt": 1 + sum(1 for s in rec["steps"] if s.get("step") == a.step),
             "source": ctx.profile_source if a.profile is None else "flag",
             "orchestrate": ctx.orchestrate, "orchestrate_source": ctx.orchestrate_source,
             "cells": {"%s.%s" % (c, e): "%s %s" % (ctx.effective(c, e)["model"], ctx.effective(c, e)["effort"])
                       for (c, e) in DEFAULTS}}
    rec["steps"].append(entry)
    atomic_write(path, json.dumps(rec, indent=1, sort_keys=True) + "\n")
    if prev and prev.get("orchestrate", "tier") != entry["orchestrate"]:
        print("CHANGED  orchestrate %s -> %s at step %s (source: %s) -- write one ledger line: numbers before and "
              "after this step no longer compare" % (prev.get("orchestrate", "tier"), entry["orchestrate"], a.step,
                                                     entry["orchestrate_source"]))
        return 0
    if prev and prev.get("profile") != entry["profile"]:
        print("CHANGED  profile %s -> %d at step %s (source: %s) -- write one ledger line: numbers before and after "
              "this step no longer compare" % (prev.get("profile"), entry["profile"], a.step, entry["source"]))
        return 0
    print("PROFILE  %d (source: %s) at step %s" % (entry["profile"], entry["source"], a.step))
    return 0


def cmd_unset(a):
    if not a.repo_scope:
        print("UNSET-WHAT  only the repository pin can be removed: `unset --repo-scope`")
        return 2
    repo = repo_root(a.repo)
    path = set_repo_profile(repo, None)
    print("UNSET  this repository follows the switch again (%s)" % path)
    sys.stdout.write("\n" + table(Context(repo, None, a.data, a.install_profile)))
    return 0


def cmd_key(a):
    """`orchestrate <off|share|tier>` / `balance <pace|percent>` for every repository, or for this one with
    `--repo-scope`; `<key> unset --repo-scope` removes the repository's pin."""
    key = a.cmd
    allowed = ORCHESTRATE_MODES if key == "orchestrate" else BALANCES
    repo = repo_root(a.repo)
    try:
        if a.value == "unset":
            if not a.repo_scope:
                print("UNSET-WHAT  only the repository's pin can be removed: `%s unset --repo-scope`" % key)
                return 2
            path = os.path.join(repo, MODELS_YML)
            with Locked(path):
                _set_repo_key(path, key, None)
            print("UNSET  this repository's %s follows the switch again (%s)" % (key, path))
        elif a.value not in allowed:
            print("BAD-%s  %r -- one of %s, or unset" % (key.upper(), a.value, ", ".join(allowed)))
            return 2
        elif a.repo_scope:
            path = os.path.join(repo, MODELS_YML)
            with Locked(path):
                _set_repo_key(path, key, a.value)
            print("SET  %s %s for this repository (%s)" % (key, a.value, path))
        else:
            data = data_dir(a.data)
            if not data:
                print("NO-DATA  the switch lives in the plugin data directory: pass --data \"${CLAUDE_PLUGIN_DATA}\"")
                return 2
            path, rev = set_user_key(data, key, a.value)
            print("SET  %s %s for every repository (%s, rev %d)" % (key, a.value, path, rev))
    except (OSError, ValueError) as exc:          # ValueError: a models.yml that is not UTF-8
        print("WRITE-FAILED  %s -- nothing changed" % exc)
        return 1
    ctx = Context(repo, None, a.data, a.install_profile)
    if key == "orchestrate":
        print("ORCHESTRATE  %s (source: %s) -- %s" % (ctx.orchestrate, ctx.orchestrate_source,
                                                      MODE_TEXT[ctx.orchestrate]))
    else:
        print("BALANCE  %s (source: %s)" % (ctx.balance, ctx.balance_source))
    return 0


def cmd_engine(a):
    try:
        return _cmd_engine(a)
    except OSError as exc:
        print("WRITE-FAILED  %s -- nothing changed" % exc)
        return 1


def _cmd_engine(a):
    """`engine <claude|codex|auto> [--repo-scope]` sets the engine mode; `engine unset --repo-scope` removes a pin."""
    repo = repo_root(a.repo)
    if a.value == "unset":
        if not a.repo_scope:
            print("UNSET-WHAT  only the repository's engine pin can be removed: `engine unset --repo-scope`")
            return 2
        path = set_repo_engine(repo, None)
        print("UNSET  this repository's engine follows the switch again (%s)" % path)
    elif parse_engine(a.value) is None:
        print("BAD-ENGINE  %r -- one of %s" % (a.value, ", ".join(ENGINE_MODES)))
        return 2
    elif a.repo_scope:
        path = set_repo_engine(repo, a.value)
        print("SET  engine %s for this repository (%s)" % (a.value, path))
    else:
        data = data_dir(a.data)
        if not data:
            print("NO-DATA  the switch lives in the plugin data directory: pass --data \"${CLAUDE_PLUGIN_DATA}\"")
            return 2
        path, rev = set_user_engine(data, a.value)
        print("SET  engine %s for every repository (%s, rev %d)" % (a.value, path, rev))
    ctx = Context(repo, None, a.data, a.install_profile)
    print("ENGINE  %s (source: %s)" % (ctx.engine, ctx.engine_source))
    return 0


def profile_arg(value):
    p = parse_profile(value)
    if p is None:
        raise argparse.ArgumentTypeError("a profile is 1 or 2")
    return p


def main(argv=None):
    ap = argparse.ArgumentParser(prog="models.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("resolve", help="the model and effort of one cell, as one JSON line")
    r.add_argument("--cell", required=True, choices=CELLS)
    r.add_argument("--engine", default="claude", choices=ENGINES)
    r.add_argument("--profile", type=profile_arg, default=None)
    r.add_argument("--repo", default=None, help="the repository; default the working directory")
    r.add_argument("--agent-type", default=None,
                   help="also print the `pass:` line for this agent (the name you dispatch)")
    r.add_argument("--declared-effort", default=None,
                   help="for a project, user or other plugin's agent: the `effort` its file declares "
                        "(from `agents.py resolve --json`), or `none`")
    v = sub.add_parser("argv", help="the Codex command line of one cell, as a JSON list")
    v.add_argument("--cell", required=True, choices=CELLS)
    v.add_argument("--repo", required=True)
    v.add_argument("--out", required=True, help="the file Codex writes its last message to")
    v.add_argument("--sandbox", default="read-only", choices=("read-only", "workspace-write"))
    v.add_argument("--profile", type=profile_arg, default=None)
    v.add_argument("--shell", action="store_true", help="print the command quoted for a shell instead of JSON")
    for p in (r, v):
        p.add_argument("--orchestrate", default=None, choices=ORCHESTRATE_MODES,
                       help="this invocation only (default: KTKIT_ORCHESTRATE, models.yml, the switch, off); under "
                            "share and off the pair printed is `session` (Claude) or `config` (Codex)")
    s = sub.add_parser("show", help="the table in force, with where each value came from")
    s.add_argument("--repo", default=None)
    s.add_argument("--profile", type=profile_arg, default=None)
    s.add_argument("--json", action="store_true")
    d = sub.add_parser("doctor", help="what would make a call run on another model or effort")
    d.add_argument("--repo", default=None)
    d.add_argument("--profile", type=profile_arg, default=None)
    d.add_argument("--lead-model", default=None, help="the session's model, when the caller knows it")
    st = sub.add_parser("set", help="flip the switch (every repository), or pin this repository with --repo-scope")
    st.add_argument("value", help="1 or 2")
    st.add_argument("--repo-scope", action="store_true", help="pin this repository instead of flipping the switch")
    st.add_argument("--repo", default=None)
    un = sub.add_parser("unset", help="remove this repository's pin")
    un.add_argument("--repo-scope", action="store_true")
    un.add_argument("--repo", default=None)
    en = sub.add_parser("engine", help="set the engine mode (claude, codex, auto) for every repository, or pin it "
                                       "for this one with --repo-scope; `engine unset --repo-scope` removes the pin")
    en.add_argument("value", help="claude, codex, auto -- or unset")
    en.add_argument("--repo-scope", action="store_true")
    en.add_argument("--repo", default=None)
    oc = sub.add_parser("orchestrate", help="tier, share or off for every repository, or pin it for this one with "
                                            "--repo-scope; `orchestrate unset --repo-scope` removes the pin")
    oc.add_argument("value", help="off, share, tier -- or unset")
    oc.add_argument("--repo-scope", action="store_true")
    oc.add_argument("--repo", default=None)
    bl = sub.add_parser("balance", help="the rule `auto` routes by (pace, percent) for every repository, or pin it "
                                        "for this one with --repo-scope; `balance unset --repo-scope` removes the pin")
    bl.add_argument("value", help="pace, percent -- or unset")
    bl.add_argument("--repo-scope", action="store_true")
    bl.add_argument("--repo", default=None)
    rc = sub.add_parser("record", help="record the profile applied at one chain step in <chain-dir>/models.json")
    rc.add_argument("--base", required=True)
    rc.add_argument("--step", required=True)
    rc.add_argument("--repo", default=None)
    rc.add_argument("--profile", type=profile_arg, default=None)
    for p in (r, v, s, d, st, un, en, oc, bl, rc):
        p.add_argument("--data", default=None, help="the plugin data directory; default $CLAUDE_PLUGIN_DATA")
        p.add_argument("--install-profile", default=None,
                       help="the plugin's model_profile option; default $CLAUDE_PLUGIN_OPTION_MODEL_PROFILE")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    return {"resolve": cmd_resolve, "argv": cmd_argv, "show": cmd_show, "doctor": cmd_doctor,
            "set": cmd_set, "unset": cmd_unset, "engine": cmd_engine, "orchestrate": cmd_key, "balance": cmd_key,
            "record": cmd_record}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
