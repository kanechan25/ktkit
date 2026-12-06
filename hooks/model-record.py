#!/usr/bin/env python3
"""Record the model and effort a labelled dispatch really ran on.

`cost.jsonl` knew how many tokens a wave spent and, for nine dispatches in ten,
not which model spent them: a phase skill or a worker runs as `general-purpose`,
and there is no agent file to look its model up in. The harness knows. The
`PostToolUse` event of the Agent tool carries `tool_response.resolvedModel`, the
model the subagent started on, and `SubagentStop` carries `effort.level`, the
level it ran at -- both measured on Claude Code 2.1.332 (`references/models.md`,
"Harness facts", T03 and T04).

So this hook writes those two facts down, for ktkit's own dispatches only. A
dispatch is ktkit's when the first line of its prompt is the label
`dispatch_log.py --cell` printed:

    ktkit-cell: <cell> key=<key> run=<chain-dir>

and the run directory named there already holds that key, for that cell, in its
`dispatch.jsonl`. Anything else -- an unlabelled dispatch, a label naming a
directory that never registered the key, a run directory, registry or record
that is a symbolic link or not a regular file -- is left alone, so a prompt
cannot make this hook write anywhere it chooses. The record goes to
`<chain-dir>/models-seen.jsonl`, one line per event:

  post   key, cell, tool_use_id, agent_id, what was requested, resolvedModel,
         status, usage (foreground only), the calling subagent when nested
  stop   key, cell, agent_id, effort.level, the transcript path

`SubagentStop` has no prompt, so the stop event reads the label from the first
line of the subagent's own transcript. It fires twice per subagent; the reader
keeps one per agent and joins post and stop on the agent id.

Contract: silent, bounded and fail-open. It prints nothing, never blocks a
call, and exits 0 on anything it cannot read. Every read is capped -- the
payload, the registry, the first transcript line -- and nothing is opened that
is not a regular file, so no input can hold the hook until its timeout.

Usage (from plugin.json):  model-record.py post | stop
"""
import errno
import io
import json
import os
import stat
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
from dispatch_label import MAX_LINE, label_of, read_stdin, regular, registration  # noqa: E402

SEEN = "models-seen.jsonl"
MAX_PAYLOAD = 8 * 1024 * 1024


def registered(run, key, cell):
    return registration(run, key, cell) is not None


def write(run, row):
    """Append one line to <run>/models-seen.jsonl, never through a link or into a non-file."""
    path = os.path.join(run, SEEN)
    if os.path.lexists(path) and not regular(path):
        return
    row["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    data = (json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENXIO):
            return
        raise
    try:
        if stat.S_ISREG(os.fstat(fd).st_mode):
            os.write(fd, data)                # one write per line: lines from parallel hooks do not interleave
    finally:
        os.close(fd)


def first_prompt(transcript):
    """The first user message of a subagent transcript, or None."""
    if not transcript or not os.path.isabs(transcript) or not regular(transcript):
        return None
    with io.open(transcript, encoding="utf-8", errors="replace") as fh:
        for _ in range(21):
            line = fh.readline(MAX_LINE)
            if not line:
                return None
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if not isinstance(o, dict) or o.get("type") != "user":
                continue
            content = (o.get("message") or {}).get("content") if isinstance(o.get("message"), dict) else None
            if isinstance(content, list):
                content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
            return content if isinstance(content, str) else None
    return None


def on_post(p):
    ti = p.get("tool_input") if isinstance(p.get("tool_input"), dict) else {}
    lab = label_of(ti.get("prompt"))
    if not lab:
        return
    cell, key, run = lab
    if not registered(run, key, cell):
        return
    tr = p.get("tool_response") if isinstance(p.get("tool_response"), dict) else {}
    write(run, {
        "event": "post", "key": key, "cell": cell,
        "tool_use_id": p.get("tool_use_id"), "agent_id": tr.get("agentId"),
        "subagent_type": ti.get("subagent_type"),
        "requested": {"model": ti.get("model"), "effort": ti.get("effort")},
        "resolved_model": tr.get("resolvedModel"), "models_used": tr.get("modelsUsed"),
        "status": tr.get("status"), "usage": tr.get("usage") if isinstance(tr.get("usage"), dict) else None,
        "total_tokens": tr.get("totalTokens"), "caller_agent_id": p.get("agent_id"),
        "session_id": p.get("session_id"),
    })


def on_stop(p):
    transcript = p.get("agent_transcript_path")
    lab = label_of(first_prompt(transcript))
    if not lab:
        return
    cell, key, run = lab
    if not registered(run, key, cell):
        return
    effort = p.get("effort") if isinstance(p.get("effort"), dict) else {}
    write(run, {
        "event": "stop", "key": key, "cell": cell, "agent_id": p.get("agent_id"),
        "agent_type": p.get("agent_type"), "effort": effort.get("level"), "transcript": transcript,
    })


def main():
    try:
        payload = json.loads(read_stdin(MAX_PAYLOAD) or "{}")
        if not isinstance(payload, dict):
            return 0
        event = sys.argv[1] if len(sys.argv) > 1 else ""
        if event == "post" and payload.get("tool_name") in ("Agent", "Task"):
            on_post(payload)
        elif event == "stop":
            on_stop(payload)
    except Exception:                                          # noqa: BLE001
        # A record lost is a gap in the measurement; a hook that breaks the
        # dispatch it measures is worse.
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
