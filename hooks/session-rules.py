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

Contract: whatever this writes to stdout is added to the session context. So it
must stay short -- it is paid for in every session, used or not -- and it must
never fail loudly: a hook that errors on session start is worse than a missing
rule. It reads nothing, writes nothing, and makes no network call.
"""
import sys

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


def main():
    try:
        sys.stdout.write(RULE)
    except Exception:                                          # noqa: BLE001
        # A session must start whatever happens here. Losing the rule is
        # recoverable; refusing to start the session is not.
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
