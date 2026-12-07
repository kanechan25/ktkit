#!/usr/bin/env python3
"""How much of its Codex quota this machine's account has used, read from disk -- no call made.

`codex exec --json` does not carry the rate limits, and `codex doctor` reports
none (probe X5, `build-log/probes/g9-x5-doctor.txt`). The one place they are
written is the rollout every non-ephemeral session leaves under
`$CODEX_HOME/sessions/YYYY/MM/DD/rollout-*.jsonl`: each `event_msg` whose
payload `type` is `token_count` carries

    payload.rate_limits.primary   {used_percent, window_minutes, resets_at (epoch seconds)}
    payload.rate_limits.secondary the same, or null
    payload.rate_limits.rate_limit_reached_type

This reads the last `token_count` of the newest rollout that has one (a session still on its first turn has none yet). With two windows it
reports the higher `used_percent` and that window's length and reset; on a plan
with one window, `secondary` is null (measured, X6). States:

    OK      at least one window has not reset yet; the higher of those is the number
    STALE   every window of the newest reading has reset, or none says when -- the number
            is history: `percent` is null and the old value is kept in `last_percent`
    SKIP    no rollout, no `token_count`, or nothing readable; a router reads it as `unknown`

`CODEX_HOME` decides the account: an Orca-launched session points it at an
Orca-managed home, and `~/.codex` is then another account's, or a stale one.

    codex_quota.py [--json] [--home <dir>]

Stdlib only, Python 3.9. Reads only.
"""
import argparse
import glob
import io
import json
import math
import os
import sys
import time

TAIL = 2 * 1024 * 1024


def home(explicit=None):
    return explicit or os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")


MAX_FILES = 20


def rollouts(root):
    """Rollout files under <root>/sessions, newest first; a file that vanishes while listed is skipped."""
    out = []
    for f in glob.glob(os.path.join(root, "sessions", "**", "rollout-*.jsonl"), recursive=True):
        try:
            out.append((os.path.getmtime(f), f))
        except OSError:
            continue
    return [f for _m, f in sorted(out, reverse=True)]


def newest_rollout(root):
    files = rollouts(root)
    return files[0] if files else None


MAX_TAIL = 16 * 1024 * 1024


def last_token_count(path):
    """The payload of the last `token_count` event, read from the end of the file -- 2 MiB first, then
    wider up to 16 MiB, so one very long line after the event does not hide it -- or None."""
    try:
        with io.open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            window = TAIL
            while True:
                fh.seek(max(0, size - window))
                found = _last_in(fh.read(), size > window)
                if found is not None or window >= min(size, MAX_TAIL):
                    return found
                window *= 2
    except OSError:
        return None


def _last_in(data, cut):
    lines = data.split(b"\n")
    if cut:
        lines = lines[1:]                   # the first line of the window may be cut
    for raw in reversed(lines):
        if b'"token_count"' not in raw:
            continue
        try:
            d = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            continue
        p = d.get("payload") if isinstance(d, dict) else None
        if isinstance(d, dict) and d.get("type") == "event_msg" and isinstance(p, dict) \
                and p.get("type") == "token_count" and isinstance(p.get("rate_limits"), dict):
            return dict(p, _at=event_time(d.get("timestamp")))
    return None


def event_time(stamp):
    """Epoch seconds of a rollout line's `timestamp` (ISO 8601, `Z`), or None."""
    if not isinstance(stamp, str):
        return None
    try:
        import datetime
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def windows(rate_limits):
    """Every window with a finite `used_percent`; `resets_at` kept only when it is a finite number."""
    out = []
    for name in ("primary", "secondary"):
        w = rate_limits.get(name)
        if isinstance(w, dict) and number(w.get("used_percent")):
            out.append({"name": name, "used_percent": w["used_percent"],
                        "window_minutes": w.get("window_minutes") if number(w.get("window_minutes")) else None,
                        "resets_at": w.get("resets_at") if number(w.get("resets_at")) else None})
    return out


def read(explicit_home=None, now=None):
    """One reading: {state, percent, window, window_minutes, resets_at, reached, source, reason, last_*}.

    The newest rollout that holds a `token_count` with rate limits is the reading -- a
    session still writing its first turn has none yet, so older files are tried, at most
    MAX_FILES. Only windows that have not reset count: the higher `used_percent` among
    them is the current number. When every window has reset, or none says when it
    resets, the state is STALE and `percent` is None; the old numbers stay in `last_*`.
    """
    root = home(explicit_home)
    now = now if now is not None else time.time()
    base = {"percent": None, "window": None, "window_minutes": None, "resets_at": None, "reached": None,
            "kind": None, "source": None, "last_percent": None, "last_resets_at": None}
    files = rollouts(root)
    if not files:
        return dict(base, state="SKIP", reason="no rollout under %s/sessions" % root)
    # The newest quota event wins by its own timestamp, not by which file was touched last: a file
    # written to again can hold an older event than another file's newest one.
    found = []
    for i, path in enumerate(files[:MAX_FILES]):
        payload = last_token_count(path)
        if payload is None:
            continue
        rl = payload["rate_limits"]
        reached = rl.get("rate_limit_reached_type") if isinstance(rl.get("rate_limit_reached_type"), str) else None
        if windows(rl) or reached:
            at = payload.get("_at")
            found.append(((at if at is not None else float("-inf")), -i, path, rl, reached))
    if not found:
        return dict(base, state="SKIP", source=files[0],
                    reason="none of the %d newest rollouts holds a token_count with a usable window"
                           % min(len(files), MAX_FILES))
    _at, _i, path, rl, reached = max(found)
    ws = windows(rl)
    live = [w for w in ws if w["resets_at"] is not None and w["resets_at"] > now]   # at the reset it is history
    if live:
        top = max(live, key=lambda w: w["used_percent"])
        return dict(base, state="OK", percent=top["used_percent"], window=top["name"],
                    window_minutes=top["window_minutes"], resets_at=top["resets_at"], reached=reached,
                    source=path, reason=None)
    if reached:
        # A limit marked reached with no live number is still a limit: report it full, never as history.
        return dict(base, state="OK", percent=100.0, reached=reached, source=path,
                    reason="limit reached (%s) with no live window number" % reached)
    last = max(ws, key=lambda w: w["used_percent"])
    why = ("every window reset by now (last reset %s); the reading is history" % last["resets_at"]
           if last["resets_at"] is not None else "no window says when it resets; the reading cannot be dated")
    return dict(base, state="STALE", source=path, reason=why, last_percent=last["used_percent"],
                last_resets_at=last["resets_at"], window=last["name"], window_minutes=last["window_minutes"])


def main(argv=None):
    ap = argparse.ArgumentParser(prog="codex_quota.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true", help="one JSON object")
    ap.add_argument("--home", default=None, help="the Codex home; default $CODEX_HOME, else ~/.codex")
    a = ap.parse_args(argv)
    r = read(a.home)
    if a.json:
        print(json.dumps(r, sort_keys=True))
    elif r["state"] == "SKIP":
        print("SKIP  codex quota -- %s" % r["reason"])
    elif r["state"] == "STALE":
        print("STALE  codex quota unknown now -- %s (last %s%%)" % (r["reason"], r["last_percent"]))
    else:
        print("%s  codex quota %s%% of the %s-minute window (%s), resets %s%s" % (
            r["state"], r["percent"], r["window_minutes"], r["window"],
            time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(r["resets_at"])) if r["resets_at"] else "?",
            " -- limit reached: %s" % r["reached"] if r["reached"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
