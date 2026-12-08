#!/usr/bin/env python3
"""Put ktkit's eight role contracts where Codex finds them as skills -- only when asked.

Codex never sees ktkit's skills, so `route.py one` embeds the role contract in
every brief (layer L0). Two layers make the contract a Codex skill instead, so a
brief can name it in one line:

  L1  the Codex plugin: this repository is also a Codex marketplace
      (`.agents/plugins/marketplace.json`) whose plugin `ktkit`
      (`.codex-plugin/plugin.json`) ships `codex/skills/`. The user adds it with
          codex plugin marketplace add <this repository, or owner/repo>
          codex plugin add ktkit@ktkit
      Codex lists a plugin's skills as `<plugin>:<skill>` (probe N2, N1).
  L2  the user's skills folder: the eight `codex/skills/ktkit-*` directories
      copied into `~/.agents/skills/` (or `--skills-dir`), each with a
      `.ktkit-version` file naming the plugin version it came from.

Nothing here runs by itself. Every command is a dry run that prints exactly what
it would write or run, where, until `--apply` is given. `~/.codex/skills/` is
never read or written: the hand copies there are left alone (O15).

`$<skill>` in a `codex exec` prompt injects that skill (probe N1, measured on a
project-level skill). So a brief may shrink to one line only through L2, whose
skill name is plain; triggering a plugin skill by its `ktkit:` name is not
measured yet, so L1 never shrinks a brief.

    codex_setup.py status [--json] [--skills-dir <dir>] [--codex-home <dir>]
    codex_setup.py l2 [--skills-dir <dir>] [--apply]
    codex_setup.py l1 [--source <path or owner/repo>] [--apply]
    codex_setup.py skill-line --role <role> [--skills-dir <dir>]

Exit status: 0 ok; 1 `skill-line` has no installed skill to name (keep L0), or
`--apply` failed; 2 unusable arguments.

Stdlib only, Python 3.9.
"""
import argparse
import filecmp
import glob
import io
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "codex", "skills")
ROLES = ("worker", "bulk-edit", "reviewer", "critic", "resolver", "translate", "reader", "analyst")
MARKER = ".ktkit-version"
FORBIDDEN = os.path.join(os.path.expanduser("~"), ".codex", "skills")


def version():
    """The plugin version, from the Claude manifest (the Codex manifest is held to it by a test)."""
    try:
        return json.load(io.open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return None


def marketplace_name():
    try:
        return json.load(io.open(os.path.join(ROOT, ".agents", "plugins", "marketplace.json"), encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError):
        return None


def skills_dir(explicit=None):
    return os.path.abspath(os.path.expanduser(explicit or "~/.agents/skills"))


def codex_home(explicit=None):
    return explicit or os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")


def forbidden(path):
    real, bad = os.path.realpath(path), os.path.realpath(FORBIDDEN)
    return real == bad or real.startswith(bad + os.sep)


def unsafe(dest, role):
    """Why the role's directory under `dest` is not a safe place to read or write, or None.

    Each role is a plain directory `ktkit-<role>` directly inside the resolved skills
    directory, and its two files are plain files: a symbolic link at any of those three
    places could send a write -- or a version check -- somewhere else, `~/.codex/skills`
    included.
    """
    base = os.path.realpath(dest)
    target = os.path.join(dest, "ktkit-" + role)
    if os.path.islink(target):
        return "%s is a symbolic link" % target
    real = os.path.realpath(target)
    if os.path.dirname(real) != base:
        return "%s resolves to %s, outside %s" % (target, real, base)
    if forbidden(real):
        return "%s resolves into ~/.codex/skills" % target
    for name in ("SKILL.md", MARKER):
        p = os.path.join(target, name)
        if os.path.islink(p) or (os.path.lexists(p) and not os.path.isfile(p)):
            return "%s is not a plain file" % p
    return None


def l2_state(dest):
    """{role: 'current' | 'old <v>' | 'unmarked' | 'missing' | 'unsafe: <why>'} for the copies under `dest`."""
    want, out = version(), {}
    for role in ROLES:
        d = os.path.join(dest, "ktkit-" + role)
        why = unsafe(dest, role)
        if why:
            out[role] = "unsafe: %s" % why
            continue
        if not os.path.isfile(os.path.join(d, "SKILL.md")):
            out[role] = "missing"
            continue
        try:
            have = io.open(os.path.join(d, MARKER), encoding="utf-8").read().strip()
        except OSError:
            out[role] = "unmarked"
            continue
        except ValueError:
            out[role] = "unsafe: %s is not text" % os.path.join(d, MARKER)   # this role only; the others stand
            continue
        same = filecmp.cmp(os.path.join(d, "SKILL.md"), os.path.join(SOURCE, "ktkit-" + role, "SKILL.md"), shallow=False)
        out[role] = "current" if have == want and same else "old %s" % have
    return out


def l1_state(home):
    """(installed version or None, enabled) of the `ktkit` Codex plugin in `home`."""
    mk = marketplace_name()
    if not mk:
        return None, False
    # Only this repository's marketplace counts: another marketplace's `ktkit` is another plugin.
    found = sorted(glob.glob(os.path.join(home, "plugins", "cache", glob.escape(mk), "ktkit", "*",
                                          ".codex-plugin", "plugin.json")))
    have = None
    for path in found:
        try:
            have = json.load(io.open(path, encoding="utf-8")).get("version")
        except (OSError, ValueError):
            continue
    enabled = False
    try:
        text = io.open(os.path.join(home, "config.toml"), encoding="utf-8").read()
        mk = marketplace_name()
        if mk and '[plugins."ktkit@%s"]' % mk in text:
            tail = text.split('[plugins."ktkit@%s"]' % mk, 1)[1].split("\n[", 1)[0]
            enabled = "enabled = true" in tail
    except OSError:
        pass
    return have, enabled


def doctor_rows(skills=None, home=None):
    """[(status, check, detail)] for `models.py doctor`: OK, SKEW or INFO, never a failure."""
    want = version()
    rows = []
    st = l2_state(skills_dir(skills))
    states = set(st.values())
    if states == {"current"}:
        rows.append(("OK", "codex role skills (L2)", "the eight contracts at %s match %s -- a brief may name "
                     "`$ktkit-<role>` instead of embedding it" % (skills_dir(skills), want)))
    elif states == {"missing"}:
        rows.append(("INFO", "codex role skills (L2)", "not installed -- briefs embed the contract (L0); "
                     "`/ktkit:codex-setup` shows how to install"))
    else:
        rows.append(("SKEW", "codex role skills (L2)", "%s -- run `/ktkit:codex-setup l2 --apply` again; "
                     "until then briefs embed the contract (L0)"
                     % ", ".join("%s %s" % (r, s) for r, s in sorted(st.items()) if s != "current")))
    have, enabled = l1_state(codex_home(home))
    if have is None:
        rows.append(("INFO", "codex plugin (L1)", "not installed in %s" % codex_home(home)))
    elif have != want:
        rows.append(("SKEW", "codex plugin (L1)", "ktkit %s installed, the plugin is %s -- `codex plugin add "
                     "ktkit@%s` again" % (have, want, marketplace_name())))
    else:
        rows.append(("OK" if enabled else "INFO", "codex plugin (L1)", "ktkit %s %s; its skills are named "
                     "`ktkit:<skill>`, which no brief uses until triggering one by that name is measured"
                     % (have, "enabled" if enabled else "installed but not enabled")))
    return rows


def skill_line(role, skills=None):
    """`$ktkit-<role>` when the L2 copy of that role is current, else None (keep L0)."""
    if role not in ROLES:
        return None
    return "$ktkit-%s" % role if l2_state(skills_dir(skills)).get(role) == "current" else None


def cmd_status(a):
    rows = doctor_rows(a.skills_dir, a.codex_home)
    if a.json:
        print(json.dumps([{"status": s, "check": c, "detail": d} for s, c, d in rows], sort_keys=True))
    else:
        for s, c, d in rows:
            print("%-5s %s: %s" % (s, c, d))
    return 0


def cmd_l2(a):
    dest = skills_dir(a.skills_dir)
    if forbidden(dest):
        print("REFUSED  %s is ~/.codex/skills -- ktkit never writes there (O15)" % dest)
        return 2
    want = version()
    bad = [(r, unsafe(dest, r)) for r in ROLES if unsafe(dest, r)]
    if bad:
        for role, why in bad:
            print("UNSAFE   %s -- %s" % (role, why))
        print("REFUSED  nothing written: remove or fix those paths, then run again")
        return 2
    st = l2_state(dest)
    plan = []
    for role in ROLES:
        target = os.path.join(dest, "ktkit-" + role)
        verb = {"missing": "create", "current": "unchanged"}.get(st[role], "overwrite")
        plan.append((role, target, verb))
        print("%-9s %s/SKILL.md and %s (%s)" % (verb, target, MARKER, want))
    if not a.apply:
        print("dry run -- nothing written. Add --apply to write these %d directories."
              % sum(1 for _r, _t, v in plan if v != "unchanged"))
        return 0
    try:
        for role, target, verb in plan:
            if verb == "unchanged":
                continue
            os.makedirs(target, exist_ok=True)
            # Write beside, then rename over: a hard-linked target is replaced, never written through.
            for name, data in (("SKILL.md", io.open(os.path.join(SOURCE, "ktkit-" + role, "SKILL.md"), "rb").read()),
                               (MARKER, (want + "\n").encode("utf-8"))):
                tmp = os.path.join(target, ".%s.tmp" % name)
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, os.path.join(target, name))
    except OSError as exc:
        print("WRITE-FAILED  %s" % exc)
        return 1
    print("written. `codex_setup.py status` checks them.")
    return 0


def cmd_l1(a):
    mk = marketplace_name()
    if not mk:
        print("NO-MARKETPLACE  .agents/plugins/marketplace.json is missing or unreadable")
        return 2
    source = a.source or ROOT
    cmds = [["codex", "plugin", "marketplace", "add", source], ["codex", "plugin", "add", "ktkit@%s" % mk]]
    for c in cmds:
        print("run      %s" % " ".join(c))
    print("writes   the marketplace and the plugin into %s (config.toml, plugins/cache)" % codex_home())
    if not a.apply:
        print("dry run -- nothing run. Add --apply to run these two commands (outside the Bash sandbox).")
        return 0
    for c in cmds:
        try:
            p = subprocess.run(c, capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as exc:
            print("RUN-FAILED  %s: %s" % (" ".join(c), exc))
            return 1
        print((p.stdout or p.stderr).strip())
        if p.returncode != 0:
            print("RUN-FAILED  %s exited %d" % (" ".join(c), p.returncode))
            return 1
    return 0


def cmd_skill_line(a):
    line = skill_line(a.role, a.skills_dir)
    if not line:
        print("NONE  no current L2 copy of ktkit-%s -- embed the contract (L0)" % a.role)
        return 1
    print(line)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="codex_setup.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("status", help="what is installed at the Codex side")
    s.add_argument("--json", action="store_true")
    s.add_argument("--skills-dir", default=None)
    s.add_argument("--codex-home", default=None)
    l2 = sub.add_parser("l2", help="copy the eight contracts into the skills folder (dry run without --apply)")
    l2.add_argument("--skills-dir", default=None, help="default ~/.agents/skills")
    l2.add_argument("--apply", action="store_true")
    l1 = sub.add_parser("l1", help="add this repository as a Codex marketplace and install the plugin (dry run without --apply)")
    l1.add_argument("--source", default=None, help="default this repository's path")
    l1.add_argument("--apply", action="store_true")
    sl = sub.add_parser("skill-line", help="the one-line skill reference a brief may use, or NONE")
    sl.add_argument("--role", required=True, choices=ROLES)
    sl.add_argument("--skills-dir", default=None)
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    return {"status": cmd_status, "l2": cmd_l2, "l1": cmd_l1, "skill-line": cmd_skill_line}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
