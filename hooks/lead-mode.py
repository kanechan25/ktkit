#!/usr/bin/env python3
"""While orchestration is on, tell the model to run a prompt of several steps through `/ktkit:lead`.

The orchestration mode (`/ktkit:config orchestrate tier|share|off`, `--repo` for one
repository; `off` by default) decides it: under `tier` and `share` each prompt the
user types gets one short paragraph of context -- a prompt with two or more things
to do, or a lot to read, goes through the `ktkit:lead` skill; a one-step question is
answered directly. The model decides which, because only it can read the prompt -- a
script cannot tell a one-liner from a task, nor a short "go on" from the large piece
of work it continues (RB69: no length threshold). Under `off` the hook is silent: the
session is a plain Claude session. The paragraph is paid on every prompt, so it stays
short.

Skipped: a subagent's hand-back, a background notification, a system reminder and any
slash command (the user already chose what runs). Contract: fail-open and quiet --
anything unreadable exits 0 with no output.

Usage (from plugin.json):  lead-mode.py
"""
import json
import os
import select
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

SKIP_PREFIXES = ("<agent-message", "<task-notification", "<system-reminder", "/")
DEADLINE = 1.0
NOTE = ("[ktkit] Orchestrate %s (source: %s). If this prompt asks for two or more things, or for reading many files, "
        "a long log or history, run it through the `ktkit:lead` skill first (Skill tool, args: the prompt verbatim): "
        "list the items%s, let the router hand reading and mechanical work to subagents or Codex. A prompt that "
        "continues work `/ktkit:lead` already runs goes on from its todo.yml; new work it uncovers becomes new items. "
        "A one-step question is answered directly. %s turns this off.\n")
OFF = {"user": "`/ktkit:config orchestrate off`", "repo": "`/ktkit:config orchestrate off --repo`",
       "env": "`KTKIT_ORCHESTRATE=off` in the environment",
       "default": "`/ktkit:config orchestrate off`"}


def read_stdin(limit=4 * 1024 * 1024, deadline=DEADLINE):
    """Everything on stdin until EOF, `limit` bytes, or `deadline` seconds -- whichever comes first."""
    if sys.stdin.isatty():
        return ""
    fd, chunks, size, end = sys.stdin.fileno(), [], 0, time.time() + deadline
    while size < limit:
        left = end - time.time()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            break
        chunk = os.read(fd, min(65536, limit - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks).decode("utf-8", "replace")


def main():
    try:
        p = json.loads(read_stdin() or "{}")
        if not isinstance(p, dict):
            return 0
        prompt = p.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or prompt.lstrip().startswith(SKIP_PREFIXES):
            return 0
        import models
        # the same repository session-rules.py and profile-switch.py read: the project, else the working directory
        ctx = models.Context(os.environ.get("CLAUDE_PROJECT_DIR") or p.get("cwd") or os.getcwd(), None,
                             models.data_dir())
        if ctx.mode_unverified:
            return 0                    # the switch is there but unreadable: its mode is unknown, so say nothing
        if ctx.orchestrate in ("tier", "share"):
            sys.stdout.write(NOTE % (ctx.orchestrate, ctx.orchestrate_source,
                                     ", give each a level" if ctx.orchestrate == "tier" else "",
                                     OFF.get(ctx.orchestrate_source, OFF["default"])))
    except Exception:                                          # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
