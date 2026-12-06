#!/usr/bin/env python3
"""The hook half of `/ktkit:quota-handoff`: a thin door in front of the logic.

Every session of every project that has this plugin runs this file -- once per
prompt, once per subagent dispatch, once per tool call, once per stop. Almost
none of those sessions track anything. So the only thing that matters here is
how fast it gets out of the way: no state file for this session means exit, and
that is decided with `os` and `sys` alone. `json`, `urllib` and the script that
does the work are imported only on the other branch.

    quota-handoff.py <EventName>      the hook payload arrives on stdin

The event name comes as an argument so the fast path never has to parse the
payload to learn it.

"No state" is: neither `session-<id>.json` nor `pid-<CLAUDE_PID>.sid` exists in
the state directory. The second file is how a session that ran `/clear` -- new
session id, same process -- is still recognised as tracked.

`UserPromptSubmit` has one more reason to stay: the prompt may be the skill's
own command, which this hook answers without a model turn. That is detected on
the raw payload text, before anything is parsed.

Contract: this never fails loudly and never blocks on its own bug. Any
exception is exit 0 with no output -- a missing guard is recoverable, a session
that cannot run a tool is not. The state directory is resolved exactly as
`scripts/quota_session.py:state_base` resolves it; a test holds the two
together.
"""
import os
import sys

STATE_DIRNAME = "ktkit-quota-handoff"
SAFE = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"


def state_base(env):
    override = env.get("KTKIT_QUOTA_STATE_DIR")
    if override:
        return override
    for cand in (env.get("CLAUDE_CODE_TMPDIR"),
                 "/tmp/claude-%d" % os.getuid() if hasattr(os, "getuid") else None):
        if cand:
            return os.path.join(cand, STATE_DIRNAME)
    return None


def tracked(env):
    """True when this session may have state. Unsure counts as True."""
    base = state_base(env)
    if base is None:
        return True
    if not os.path.isdir(base):
        # Nothing on this machine has been tracked from here yet.
        return False
    sid = env.get("CLAUDE_CODE_SESSION_ID") or ""
    if not sid or any(c not in SAFE for c in sid):
        return True
    if os.path.exists(os.path.join(base, "session-%s.json" % sid)):
        return True
    pid = env.get("CLAUDE_PID") or ""
    if pid and all(c in SAFE for c in pid):
        return os.path.exists(os.path.join(base, "pid-%s.sid" % pid))
    return False


def main():
    try:
        event = sys.argv[1] if len(sys.argv) > 1 else ""
        maybe = tracked(os.environ)
        if not maybe and event != "UserPromptSubmit":
            return 0
        raw = sys.stdin.read()
        if not maybe and "quota-handoff" not in raw:
            return 0
        import json
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return 0
        payload.setdefault("hook_event_name", event)
        scripts = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "scripts")
        sys.path.insert(0, scripts)
        import quota_session
        return quota_session.hook_main(payload) or 0
    except Exception:                                          # noqa: BLE001
        return 0


if __name__ == "__main__":
    sys.exit(main())
