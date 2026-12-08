#!/usr/bin/env python3
"""State ktkit's session-wide rules for every session that has this plugin.

The `self-decide` skill replaces asking the user to confirm with a ruling the
model makes and records itself. Its description says when to fire, but a
description only ranks a skill for selection -- it is a hint, not an
instruction. What actually makes it reliable is a rule in the reading context
saying a confirmation question MUST go through it instead of to the user.

The obvious way to install such a rule is to append it to the user's own
`CLAUDE.md`. This plugin does not do that, for two reasons:

  * `skills/ccompact/SKILL.md` forbids writing to any shared rule file, and a
    plugin that both forbids and does it is not one anybody should trust;
  * a line written into someone's rule file survives uninstalling the plugin.
    Nothing removes it, and later they find a rule they did not write.

A SessionStart hook has neither problem. It prints the rule, the rule is in
context for that session only, and removing the plugin removes the rule.

The same reasoning carries a second rule. `--help` is not a flag any skill
declares, so nothing in a SKILL.md tells the model what to do with it -- and the
alternative, a help gate pasted into every skill body, is paid on every run of
every skill and would have to be kept in step everywhere. One rule here is paid
once per session and lives in one place.

A third rule says which agent a ktkit dispatch goes to. The skills name a slot
and `scripts/agents.py` names the agent; a dispatch written in a hurry would
otherwise reach for `general-purpose` while a project agent built for exactly
that work sits unused. It prints the plugin's own absolute path, because
`${CLAUDE_PLUGIN_ROOT}` is not set in the Bash tool's environment.

A fourth block states the model table in force: which profile, where it came
from (`repo`, `user`, `install`, `default`), and each Claude cell's pair. For
that it reads the repository's `models.yml` and the switch in the plugin data
directory, and it records what this session saw, so that `profile-switch.py`
can tell the session on a later prompt that another one flipped the switch.

Contract: whatever this writes to stdout is added to the session context. So it
must stay short -- it is paid for in every session, used or not; the model
block is at most ten lines -- and it must never fail loudly: a hook that errors
on session start is worse than a missing rule. It reads two small files and the
SessionStart payload, writes one small record in the plugin data directory, and
makes no network call. Anything it cannot read falls back to the default table;
anything else that fails drops the block, never the session.
"""
import json
import os
import select
import shlex
import sys
import time

RULE = """\
[ktkit] Self-decide protocol — active while the ktkit plugin is installed.

Never stop to ask the user to confirm, approve or choose ("should I proceed?",
"confirm?", "A or B?"). Wanting to ask means you already hold a proposal: invoke
the skill `ktkit:self-decide` instead — gather evidence, attack the proposal
against its strongest alternative, rule, record the ruling with a falsifier,
and carry on. The same applies to a step that says to wait for approval, and to
the legacy phrase `confirm with me` in an old spec, plan or skill body: it no
longer gates anything. The final report lists every ruling so the user can
overturn it. A skill that ends by handing over to the next one is not asking:
it ends. Missing input nothing can supply is reported, not asked for.

[ktkit] Help protocol.

When a ktkit skill is invoked with `--help`, `-h` or `help` as its ONLY
argument, do not run the skill. Run

    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/help.py" <skill-name>

print that output verbatim, and stop. Any other argument alongside it means the
skill runs normally. `/ktkit:help` with no argument prints the index of every
skill.
"""

MODEL_RULE = """
[ktkit] Model protocol — profile {profile} (source: {source}). The cells, model and effort:
  {row1}
  {row2}
A skill passes a cell's pair to a dispatch only where its instructions say so. `--profile 1|2` on a ktkit skill sets the table for that invocation; `/ktkit:config 1|2` flips it everywhere, `/ktkit:config 1|2 --repo` pins this repository.
"""

MODE_RULE = """
[ktkit] Model protocol — orchestrate {mode} (source: {source}): {text}. Follow each `pass:` line `dispatch_log.py` prints. `/ktkit:config orchestrate tier|share|off` changes it everywhere, `--repo` pins this repository.
"""

AGENT_RULE = """
[ktkit] Agent protocol — when a ktkit skill dispatches a slot (not a fixed agent such as ktkit:minimal-diff-guard), resolve it first:
    python3 {script} resolve --slot <slot> [--paths <files>] [--base <chain-dir> | --repo <root>]
Exit 0 prints the agent and its source: dispatch that agent. Exit 3 lists equal candidates: choose one from their descriptions (`--choose`, or `pick` in a chain). Exit 1: the slot has no agent (spec-gate: skip it).
A strong match beats a weak one; between equals the project's agent beats the user's; `general-purpose` is the last rung.
"""


def model_block(root):
    """The Model protocol: at most ten lines, the default table when nothing can be read."""
    sys.path.insert(0, os.path.join(root, "scripts"))
    import models
    payload = {}
    try:
        # Read with a deadline: a caller that passes no stdin, or keeps the pipe
        # open, must not hold the session start.
        if not sys.stdin.isatty():
            fd, chunks, end = sys.stdin.fileno(), [], time.time() + 0.5
            while sum(len(c) for c in chunks) < 1024 * 1024:
                left = end - time.time()
                if left <= 0 or not select.select([fd], [], [], left)[0]:
                    break
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
            payload = json.loads(b"".join(chunks).decode("utf-8", "replace") or "{}")
    except (ValueError, OSError):
        payload = {}
    payload = payload if isinstance(payload, dict) else {}
    repo = os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()
    try:
        ctx = models.Context(repo, None, models.data_dir())
    except Exception:                                      # noqa: BLE001
        ctx = models.Context(os.devnull, None, None)
    cells = []
    for cell in ("senior", "middle.write", "middle.find", "junior", "junior.find", "guard"):
        r = ctx.resolve(cell)
        cells.append("%s %s %s%s" % (cell, r["model"], r["effort"], " (hold)" if r["source"] == "hold" else ""))
    try:
        path = models.session_path(ctx.data, payload.get("session_id"))
        if path:
            rec = dict(ctx.fingerprint(), seen_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
            if isinstance(payload.get("model"), str):
                rec["lead_model"] = payload["model"]       # for `doctor`, when SessionStart carries it
            models.atomic_write(path, json.dumps(rec, sort_keys=True) + "\n")
    except Exception:                                      # noqa: BLE001
        pass
    if ctx.orchestrate != "tier":
        return MODE_RULE.format(mode=ctx.orchestrate, source=ctx.orchestrate_source,
                                text=models.MODE_TEXT[ctx.orchestrate])
    return MODEL_RULE.format(profile=ctx.profile, source=ctx.profile_source,
                             row1=" · ".join(cells[:3]), row2=" · ".join(cells[3:]))


def main():
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        script = shlex.quote(os.path.join(root, "scripts", "agents.py"))
        sys.stdout.write(RULE + AGENT_RULE.format(script=script))
        try:
            sys.stdout.write(model_block(root))
        except Exception:                                  # noqa: BLE001
            pass
    except Exception:                                          # noqa: BLE001
        # A session must start whatever happens here. Losing the rule is
        # recoverable; refusing to start the session is not.
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
