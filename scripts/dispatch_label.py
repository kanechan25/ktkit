#!/usr/bin/env python3
"""Read and verify the `ktkit-cell:` label that opens a labelled dispatch's prompt.

`dispatch_log.py --cell` registers a dispatch in its run directory and prints

    ktkit-cell: <cell> key=<key> run=<chain-dir>

which the lead puts on the first line of the agent's prompt. Two hooks read it:
`hooks/model-record.py` records what the dispatch really ran on, and
`hooks/model-gate.py` refuses a dispatch whose model, effort or agent differs
from what was registered and resolved. Both use this module, so the label has
one grammar and one notion of "registered": the run directory, its
`dispatch.jsonl` and the record file are real directories and regular files,
never reached through a symbolic link, and the registry holds the key for the
same cell. The run directory must be named by its canonical path -- no symbolic
link in any component, no trailing slash -- which is what `dispatch_log.py`
prints. Every read is capped in size, and stdin also in time, so no input can
hold a hook until its timeout.

    dispatch_label.py check "<first line of a prompt>"    -> the registry row, or exit 1

Stdlib only, Python 3.9.
"""
import json
import os
import re
import select
import stat
import sys
import time

LABEL = re.compile(r"^ktkit-cell:\s*([\w.]+)\s+key=([A-Za-z0-9._-]+)\s+run=(/.+?)\s*$")
MAX_REGISTRY = 16 * 1024 * 1024
MAX_LINE = 64 * 1024
DEADLINE = 1.0


def read_stdin(limit=8 * 1024 * 1024, deadline=DEADLINE):
    """Everything on stdin until EOF, `limit` bytes, or `deadline` seconds -- whichever comes first."""
    try:
        if sys.stdin.isatty():
            return ""
        fd = sys.stdin.fileno()
    except (OSError, ValueError):
        return ""
    chunks, size, end = [], 0, time.time() + deadline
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


def regular(path):
    """True when `path` is a regular file reached without following a symbolic link."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def real_dir(path):
    """True when `path` is a directory that is not itself a symbolic link."""
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def canonical_dir(path):
    """True when `path` is an absolute directory named by its canonical path: no link in any component."""
    return (isinstance(path, str) and os.path.isabs(path) and not path.endswith("/")
            and os.path.realpath(path) == path and real_dir(path))


def label_of(text):
    """(cell, key, run) from the first non-empty line of a prompt, or None."""
    if not isinstance(text, str):
        return None
    for line in text[:MAX_LINE].splitlines():
        if line.strip():
            m = LABEL.match(line.strip())
            return (m.group(1), m.group(2), m.group(3)) if m else None
    return None


def read_capped(path, limit=MAX_REGISTRY, tail=False):
    """The text of a regular file opened without following a link, at most `limit` bytes, or None.

    `tail` reads the last `limit` bytes instead of the first: an append-only file
    keeps its newest rows at the end, and a partial first line is dropped.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        cut = tail and st.st_size > limit
        if cut:
            # One byte more than the window: when it is a newline, the window starts on a whole line.
            os.lseek(fd, st.st_size - limit - 1, os.SEEK_SET)
            limit += 1
        chunks, size = [], 0
        while size < limit:
            chunk = os.read(fd, min(1 << 20, limit - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        data = b"".join(chunks)
        if cut:
            data = data.split(b"\n", 1)[1] if b"\n" in data else b""   # a partial first line, or the extra byte
        return data.decode("utf-8", "replace")
    finally:
        os.close(fd)


def read_json(path, limit=MAX_REGISTRY):
    """A JSON document from a regular file, read the capped, no-follow way, or None."""
    text = read_capped(path, limit)
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def rows_with(path, key):
    """Every JSON object row of an append-only file whose `key` is `key`, read from its newest end."""
    text = read_capped(path, tail=True)
    if text is None:
        return []
    out = []
    for line in text.splitlines():
        if key in line:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("key") == key:
                out.append(row)
    return out


def registration(run, key, cell):
    """The `dispatch.jsonl` row of this key for this cell, or None."""
    if not canonical_dir(run):
        return None
    for row in rows_with(os.path.join(run, "dispatch.jsonl"), key):
        if row.get("cell") == cell:
            return row
    return None


BUILTIN = ("general-purpose", "Explore", "Plan", "statusline-setup")


def agent_tier(run, agent):
    """('ktkit' | 'builtin' | 'owner', declared effort, None, or 'unknown') for the agent being dispatched.

    One answer for `dispatch_log.py`'s `pass:` line and for the gate, so the two never
    disagree (R18). An owner's agent the run's roster does not describe is `unknown`:
    neither its model nor its effort is passed, and none is required.
    """
    if agent in BUILTIN:
        return "builtin", None
    if agent.startswith("ktkit:"):
        return "ktkit", None
    state = read_json(os.path.join(run, "agents.json"), 4 * 1024 * 1024) if run else None
    state = state if isinstance(state, dict) else {}
    for a in state.get("agents") if isinstance(state.get("agents"), list) else []:
        if isinstance(a, dict) and a.get("name") == agent:
            return "owner", a.get("effort")
    plugins = state.get("plugins") if isinstance(state.get("plugins"), dict) else {}
    if isinstance(plugins.get(agent), dict):
        return "owner", plugins[agent].get("effort")
    return "owner", "unknown"


def pass_text(tier, declared, agent, resolved):
    """The `pass:` line: which of the cell's pair the Agent call carries (R18), decided here once."""
    m, e = resolved["model"], resolved["effort"]
    if tier in ("ktkit", "builtin"):
        return "pass: model=%s effort=%s" % (m, e)
    if declared == "unknown":
        return ("pass: nothing (`%s` is described neither in the run's agents.json nor by --declared-effort -- whether its file declares an "
                "effort is unknown, so its owner's model and effort stand)" % agent)
    if declared:
        return "pass: nothing (`%s` declares its own model and effort: %s)" % (agent, declared)
    return "pass: effort=%s (no model: `%s` keeps its owner's model)" % (e, agent)


def resolved_agent(run, key):
    """The agent `agents.py resolve --record --key` last recorded for this dispatch, or None."""
    found = [r for r in rows_with(os.path.join(run, "agents-resolved.jsonl"), key) if r.get("agent")]
    return found[-1] if found else None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help") or argv[0] != "check" or len(argv) < 2:
        print(__doc__)
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    lab = label_of(argv[1])
    row = registration(lab[2], lab[1], lab[0]) if lab else None
    if not row:
        print("NOT-REGISTERED")
        return 1
    print(json.dumps(row, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
