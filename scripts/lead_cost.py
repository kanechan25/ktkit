#!/usr/bin/env python3
"""What the lead itself spent -- the session's own turns, never its subagents'. Measures only.

`cost_log.py` counts what subagents spend: the lead's turns are not in its total,
and the chain says so. Ô ĐA-6 ("a thin lead") cannot be judged without them, so
this reads them from the one place they are written: the session transcript,

    <CLAUDE_CONFIG_DIR, else ~/.claude>/projects/<project>/<session id>.jsonl

where every lead request is an `assistant` entry (`isSidechain: false`) carrying
`message.id`, `message.model` and `message.usage`. One request is written as
several entries -- one per content block, the same usage on each -- so requests
are counted once per `message.id`. Subagents write to `<session id>/subagents/`,
a different file, and are not read here.

A request is tagged `routing` when it issued a command that hands work to Codex
or reads its result (`route.py`, `codex exec`, `cost_log.py codex`,
`codex_quota.py`, `delegate.py`), and so is the request right after it, which
reads that command's output. Everything else is the Claude-only lead baseline
(TB 17.2). Nothing here decides anything (17.3): it records and prints.

    lead_cost.py show   [--session <id> | --transcript <file>] [--since <iso>] [--until <iso>] [--json]
    lead_cost.py record --base <run-dir> [the same selectors]

Inside a chain run the lead's turns are recorded by the phase's own cost command,
`cost_log.py wave --lead` (or `readings --lead`), one row per phase starting after
the last request the run already counted -- no extra command.

`record` appends one row, `kind: lead`, to `<run-dir>/cost.jsonl` and prints
the same table as `show`. `--since` / `--until` take the transcript's own
timestamps (`2026-12-06T10:00:00Z`), so a run's window can be cut out of a long
session. The session defaults to `CLAUDE_CODE_SESSION_ID`.

Stdlib only, Python 3.9.
"""
import argparse
import datetime
import glob
import io
import json
import os
import re
import sys
import time

ROUTING = re.compile(r"route\.py|codex\s+exec|cost_log\.py\"?\s+(?:codex|orca)|codex_quota\.py|delegate\.py"
                     r"|orchestration\s+worker-start")
OVER = 100000
KIND = "lead"


def config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def find_transcript(session):
    """The transcript of `session`, found by name under every project folder, or None."""
    if not session or not re.match(r"\A[A-Za-z0-9_-]{1,80}\Z", session):
        return None
    hits = [p for p in glob.glob(os.path.join(config_dir(), "projects", "*", session + ".jsonl")) if os.path.isfile(p)]
    return max(hits, key=os.path.getmtime) if hits else None


def stamp(value):
    """Epoch seconds of an ISO 8601 timestamp (`Z` or an offset), or None -- times are compared as times."""
    if not isinstance(value, str) or not value:
        return None
    try:
        d = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d.timestamp()


def requests(path, since=None, until=None):
    """[{id, model, usage, at, routing}] -- one per lead request, in file order.

    A line that is not a well-formed lead request -- no string id, no readable timestamp -- is
    skipped, never a crash; `since` / `until` compare as times, whatever offset they carry."""
    order, by_id = [], {}
    lo, hi = stamp(since), stamp(until)
    with io.open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"assistant"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("type") != "assistant" or d.get("isSidechain"):
                continue
            m = d.get("message") if isinstance(d.get("message"), dict) else {}
            mid = m.get("id")
            at = d.get("timestamp")
            when = stamp(at)
            if not isinstance(mid, str) or not mid or when is None:
                continue
            if (lo is not None and when < lo) or (hi is not None and when > hi):
                continue
            r = by_id.get(mid)
            if r is None:
                r = by_id[mid] = {"id": mid, "model": m.get("model") if isinstance(m.get("model"), str) else None,
                                  "usage": None, "at": at, "when": when, "issues": False}
                order.append(r)
            if isinstance(m.get("usage"), dict):
                r["usage"] = m["usage"]
            for b in m.get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    cmd = (b.get("input") or {}).get("command") if isinstance(b.get("input"), dict) else None
                    if isinstance(cmd, str) and ROUTING.search(cmd):
                        r["issues"] = True
    for i, r in enumerate(order):
        r["routing"] = r["issues"] or (i > 0 and order[i - 1]["issues"])
    return order


def num(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def summarise(reqs):
    """{baseline, routing}: requests, with/without usage, prompt and output tokens, prompt in requests > 100K."""
    out = {}
    for part in ("baseline", "routing"):
        sub = [r for r in reqs if r["routing"] == (part == "routing")]
        s = {"requests": len(sub), "with_usage": 0, "input": 0, "cache_read": 0, "cache_write": 0,
             "prompt": 0, "prompt_over_100k": 0, "requests_over_100k": 0, "output": 0, "models": {}}
        for r in sub:
            u = r["usage"]
            if not u:
                continue
            s["with_usage"] += 1
            inp, rd, wr = num(u.get("input_tokens")), num(u.get("cache_read_input_tokens")), num(u.get("cache_creation_input_tokens"))
            prompt = inp + rd + wr
            s["input"] += inp
            s["cache_read"] += rd
            s["cache_write"] += wr
            s["prompt"] += prompt
            s["output"] += num(u.get("output_tokens"))
            if prompt > OVER:
                s["prompt_over_100k"] += prompt
                s["requests_over_100k"] += 1
            s["models"][r["model"] or "?"] = s["models"].get(r["model"] or "?", 0) + 1
        out[part] = s
    return out


def table(summary, source):
    f = lambda n: "{:,}".format(n)
    lines = ["# What the lead spent", "", "Source: `%s` -- the session's own requests, subagents excluded. Tokens are "
             "[measured]; which requests are `routing` is [derived]: a request whose command hands work to Codex or "
             "reads its result, and the one after it -- a heuristic, not a measured split." % source, "",
             "| Part | Requests | With usage | Prompt tokens | Prompt in requests > 100K | Output | Models |",
             "| ---- | -------: | ---------: | ------------: | ------------------------: | -----: | ------ |"]
    for part in ("baseline", "routing"):
        s = summary[part]
        lines.append("| %s | %d | %d | %s | %s | %s | %s |" % (
            "Claude-only lead" if part == "baseline" else "routing to Codex and reading it [derived: by command]",
            s["requests"],
            s["with_usage"], f(s["prompt"]), f(s["prompt_over_100k"]), f(s["output"]),
            ", ".join("%s × %d" % (m, n) for m, n in sorted(s["models"].items())) or "—"))
    return "\n".join(lines) + "\n"


def resolve(a):
    path = a.transcript or find_transcript(a.session or os.environ.get("CLAUDE_CODE_SESSION_ID"))
    if not path or not os.path.isfile(path):
        return None
    return path


def run_start(base):
    """When the run began, as an ISO timestamp: the oldest file of its directory -- the lead's work before
    it is not the run's."""
    oldest = None
    for root, _dirs, files in os.walk(base):
        for name in files:
            try:
                m = os.path.getmtime(os.path.join(root, name))
            except OSError:
                continue
            oldest = m if oldest is None or m < oldest else oldest
    if oldest is None:
        return None
    return datetime.datetime.fromtimestamp(oldest, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def last_ids(base):
    """The request ids the run's `lead` rows already counted."""
    out = set()
    try:
        with io.open(os.path.join(base, "cost.jsonl"), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"lead"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("kind") == KIND and isinstance(d.get("ids"), list):
                    out.update(i for i in d["ids"] if isinstance(i, str))
    except OSError:
        pass
    return out


def last_seen(base):
    """The newest request timestamp a `lead` row of this run already counted, or None."""
    seen = None
    try:
        with io.open(os.path.join(base, "cost.jsonl"), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"lead"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("kind") == KIND and stamp(d.get("last_at")) is not None:
                    if seen is None or stamp(d["last_at"]) > stamp(seen):
                        seen = d["last_at"]
    except OSError:
        return None
    return seen


def record_phase(base, phase, transcript=None, session=None):
    """(row, None) after appending one `lead` row for the requests since this run's last one, or (None, why).

    What `cost_log.py wave --lead` and `readings --lead` call, so the chain's one command
    per phase also records the lead's own turns of that phase: each row starts strictly
    after the newest request the previous row counted.
    """
    path = transcript or find_transcript(session or os.environ.get("CLAUDE_CODE_SESSION_ID"))
    if not path or not os.path.isfile(path):
        return None, "no transcript -- CLAUDE_CODE_SESSION_ID names no session file"
    seen = last_ids(base)
    since = last_seen(base) or run_start(base)
    # Counted by request id, from the newest timestamp already counted (or the run's start): a request
    # written at the same second as the last one counted is still counted, and only once.
    reqs = [r for r in requests(path, since) if r["id"] not in seen]
    summary = summarise(reqs)
    newest = max((r["when"] for r in reqs), default=None)
    row = {"kind": KIND, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": path, "phase": phase,
           "since": since, "until": None,
           "last_at": max((r["at"] for r in reqs), key=stamp, default=since),
           "ids": [r["id"] for r in reqs], "baseline": summary["baseline"], "routing": summary["routing"]}
    del newest
    try:
        os.makedirs(base, exist_ok=True)
        with io.open(os.path.join(base, "cost.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    except OSError as exc:
        return None, "not recorded: %s" % exc
    return row, None


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lead_cost.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    for name in ("show", "record"):
        p = sub.add_parser(name)
        p.add_argument("--session", default=None)
        p.add_argument("--transcript", default=None)
        p.add_argument("--since", default=None)
        p.add_argument("--until", default=None)
        p.add_argument("--json", action="store_true")
        if name == "record":
            p.add_argument("--base", required=True, help="the run directory whose cost.jsonl gets the row")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    path = resolve(a)
    if not path:
        print("SKIP  no transcript -- pass --transcript, or --session (default CLAUDE_CODE_SESSION_ID)")
        return 1
    summary = summarise(requests(path, a.since, a.until))
    if a.cmd == "record":
        reqs = requests(path, a.since, a.until)
        row = {"kind": KIND, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": path,
               "since": a.since, "until": a.until, "last_at": max((r["at"] for r in reqs), default=None),
               "baseline": summary["baseline"], "routing": summary["routing"]}
        try:
            os.makedirs(a.base, exist_ok=True)
            with io.open(os.path.join(a.base, "cost.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, sort_keys=True) + "\n")
        except OSError as exc:
            print("NOT-RECORDED  %s" % exc)
            return 1
    if a.json:
        print(json.dumps(summary, sort_keys=True))
    else:
        sys.stdout.write(table(summary, path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
