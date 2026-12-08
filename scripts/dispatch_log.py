#!/usr/bin/env python3
"""Record what an agent was *sent*, because that is the one term nobody measured.

A run of 24 agents cost 5,345,133 tokens. Wave 1 handed its agents 852,260 bytes
of document -- about 213,000 tokens of content, **9.7%** of what the wave spent.
The other 90% went somewhere, and three candidate explanations were fitted
against the 24 agents and all three failed:

    output tokens written   R2 = 0.145   (and the slope came out negative)
    tool calls made         R2 = 0.421
    output x calls          R2 = 0.025

Every model left a fixed 166,000-262,000 per agent unexplained. The clearest case
is `arbiter-B-bugs-accept`: 398,092 tokens spent, 2,286 tokens written back --
a ratio of 174 to 1. Whatever it paid for, it was not reading and it was not
writing.

One term was never measured, and it is the only one left: **the prompt the lead
sends**. It is composed in the dispatch call and never written anywhere, so its
size is invisible -- and a subagent's prompt is re-sent on every internal turn it
takes, which makes an invisible term the one most likely to dominate.

So this script makes it visible. The lead writes each agent's payload here
*before* dispatching, and the file is both the measurement and the artifact:

    dispatch_log.py --base <dir> --agent <name> --wave N --payload-file <path>
    dispatch_log.py --base <dir> --agent <name> --wave N --payload-stdin
    dispatch_log.py --base <dir> --report          -> rewrite dispatch.md

**A dispatch with a cell is registered, not only measured.** With `--cell` the
script also gives the dispatch a unique key, records the cell and the profile in
force, and prints the line that must open the agent's prompt:

    ktkit-cell: junior key=d-20261206T101502-3fa9 run=/abs/path/to/chain-dir

`hooks/model-record.py` reads that line when the agent finishes and records the
model and effort it really ran on, but only into a run directory whose
`dispatch.jsonl` already holds that key -- a prompt cannot make the hook write
anywhere else. The key is what joins the hook's record, the agent's transcript
and this row; two dispatches of the same agent in one wave keep their own keys.

    dispatch_log.py --base <dir> --agent <name> --wave N --cell <cell> --payload-file <path>

It then prints a second line, `pass: ...`, saying exactly which of `model` and
`effort` the Agent call carries: both for ktkit's own agents and the built-ins;
for an agent a project, the user or another plugin wrote, never the model -- its
owner chose it -- and the cell's effort only when its file declares none
(references/models.md, R18). `--agent-type` names the agent dispatched when it
differs from `--agent`; its owner is looked up in the run's `agents.json`.

Every registration says `"require": true`: since every labelled dispatch, the
step-05 worker included, carries what its `pass:` line says, `hooks/model-gate.py`
also refuses one that leaves out a field its tier must carry. A task raised one
cell after two failures is registered with `--escalated-from <the cell it left>`,
so the cost of a raise can be read per dispatch.

`--engine codex` registers a dispatch the lead runs through `codex exec`
(`scripts/route.py one`): the key and the codex pair are recorded, no hook is
involved, and `cost_log.py codex --key <key>` reads the rollout afterwards.

⭐ **This does not optimise anything.** It measures. The next run's `dispatch.md`
answers whether the payload is the missing term, and only then is there a
defensible way to cut it -- a cut aimed at a term nobody has sized is how the
tool-call cap got proposed on the strength of a quadratic the data later refused.

Stdlib only, Python 3.9.
"""
import argparse
import binascii
import io
import json
import os
import re
import sys
import time

try:
    import fcntl
except ImportError:                       # not on this platform: registration runs unlocked
    fcntl = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

LEDGER = "dispatch.jsonl"
RENDER = "dispatch.md"
CHARS_PER_TOKEN = 4.0


KEY = re.compile(r"\A[A-Za-z0-9._-]{1,80}\Z")


def append(base, row, unique_key=None):
    """Append one row; with `unique_key`, refuse a key the ledger already holds. Returns False on a duplicate."""
    if not os.path.isdir(base):
        os.makedirs(base)
    with io.open(os.path.join(base, LEDGER), "a+", encoding="utf-8") as fh:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            if unique_key is not None:
                fh.seek(0)
                for line in fh:
                    if unique_key in line:
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(d, dict) and d.get("key") == unique_key:
                            return False
            fh.seek(0, os.SEEK_END)
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            fh.flush()
        finally:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    return True


def rows(base):
    p = os.path.join(base, LEDGER)
    if not os.path.isfile(p):
        return []
    out = []
    for line in io.open(p, encoding="utf-8", errors="replace"):
        line = line.strip()
        if line:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                out.append(d)
    return out


def costs(base):
    """What each agent actually spent, from cost.jsonl, so the two can be paired."""
    p = os.path.join(base, "cost.jsonl")
    if not os.path.isfile(p):
        return {}
    out = {}
    for line in io.open(p, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("kind") != "agent":
            continue
        tt = d.get("tokens_total")
        if tt is None:
            ti, to = d.get("tokens_in"), d.get("tokens_out")
            tt = (ti or 0) + (to or 0) if (ti is not None or to is not None) else None
        out[d.get("agent")] = {"tokens": tt, "calls": d.get("tool_calls")}
    return out


def pass_line(base, agent, resolved):
    """What the Agent call carries: R18 decided once, in dispatch_label, for this line and for the gate."""
    import dispatch_label
    tier, declared = dispatch_label.agent_tier(base, agent)
    return dispatch_label.pass_text(tier, declared, agent, resolved)


def render(base):
    rs = rows(base)
    cs = costs(base)
    n = lambda v: format(int(v), ",")
    out = ["# What each agent was sent", "",
           "Payload sizes are `[measured]` in characters; the token column is `[derived]`",
           "at %g characters per token. Recorded by `scripts/dispatch_log.py` before each",
           "dispatch, because the prompt a subagent receives is composed in the call and",
           "written nowhere -- and it is re-sent on every internal turn the agent takes.",
           "", "This page measures. It concludes nothing.", ""]
    out[3] = out[3] % CHARS_PER_TOKEN
    if not rs:
        out.append("Nothing recorded yet.")
        io.open(os.path.join(base, RENDER), "w", encoding="utf-8").write("\n".join(out))
        return "\n".join(out)

    tot_chars = sum(r.get("chars") or 0 for r in rs)
    out += ["## Total", "",
            "| | Value | Label |", "| - | ----: | ----- |",
            "| Payloads recorded | %d | [measured] |" % len(rs),
            "| Payload characters | %s | [measured] |" % n(tot_chars),
            "| Payload tokens | %s | [derived] |" % n(tot_chars / CHARS_PER_TOKEN),
            ""]

    paired = [r for r in rs if r.get("agent") and cs.get(r["agent"], {}).get("calls")]
    if paired:
        out += ["## Payload against spend", "",
                "⭐ The column that matters is the last one: a subagent's prompt is re-sent on",
                "every internal turn, so `payload x calls` is the shape to compare against what",
                "the agent actually spent. If that column tracks the spend, the payload is the",
                "term that was missing.", "",
                "| Agent | Payload tok | Calls | Spent | payload x calls | share |",
                "| ----- | ----------: | ----: | ----: | --------------: | ----: |"]
        for r in sorted(paired, key=lambda x: -(x.get("chars") or 0)):
            pt = (r.get("chars") or 0) / CHARS_PER_TOKEN
            c = cs[r["agent"]]["calls"]
            spent = cs[r["agent"]]["tokens"]
            prod = pt * c
            share = ("%.0f%%" % (100.0 * prod / spent)) if spent else "-"
            out.append("| `%s` | %s | %d | %s | %s | %s |"
                       % (r["agent"], n(pt), c,
                          n(spent) if spent else "not reported", n(prod), share))
        out.append("")

    out += ["## Per payload", "",
            "| Wave | Agent | Characters | Tokens | Recorded |",
            "| ---- | ----- | ---------: | -----: | -------- |"]
    for r in rs:
        out.append("| %s | `%s` | %s | %s | %s |"
                   % (r.get("wave", "-"), r.get("agent", "?"),
                      n(r.get("chars") or 0),
                      n((r.get("chars") or 0) / CHARS_PER_TOKEN),
                      r.get("at_iso", "")))
    out.append("")
    text = "\n".join(out)
    io.open(os.path.join(base, RENDER), "w", encoding="utf-8").write(text)
    return text


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="dispatch_log.py",
        description="Measure the prompt each agent is sent, before it is sent.")
    ap.add_argument("--base", required=True, help="the run directory")
    ap.add_argument("--agent", default=None, help="the agent about to be dispatched")
    ap.add_argument("--wave", default=None, help="wave label")
    ap.add_argument("--payload-file", default=None,
                    help="a file holding the payload as it will be sent")
    ap.add_argument("--payload-stdin", action="store_true",
                    help="read the payload from stdin")
    ap.add_argument("--payload-chars", type=int, default=None,
                    help="the length, when the payload itself is not available")
    ap.add_argument("--agent-type", default=None, dest="agent_type",
                    help="the subagent_type dispatched, when it differs from --agent")
    ap.add_argument("--source", default=None,
                    help="how agents.py chose it: map, auto, lead, default or off")
    ap.add_argument("--keep", action="store_true",
                    help="store the payload text alongside its size")
    ap.add_argument("--cell", default=None,
                    help="the cell this dispatch is labelled with; registers a key and prints the label line")
    ap.add_argument("--key", default=None, help="use this key instead of generating one (with --cell)")
    ap.add_argument("--repo", default=None, help="the repository, for the profile in force (with --cell)")
    ap.add_argument("--profile", default=None, help="the invocation's --profile override, if any (with --cell)")
    ap.add_argument("--data", default=None, help="the plugin data directory, for the switch (with --cell)")
    ap.add_argument("--task", default=None, help="the task, question or slice this dispatch serves (with --cell)")
    ap.add_argument("--attempt", default=None, help="the attempt or ordinal of this dispatch for that task (with --cell)")
    ap.add_argument("--slot", default=None, help="the slot agents.py resolved for this dispatch (with --cell)")
    ap.add_argument("--engine", default="claude", choices=("claude", "codex"),
                    help="the engine that runs it (with --cell); codex is run by the lead through route.py")
    ap.add_argument("--escalated-from", default=None, dest="escalated_from",
                    help="the cell this task left after two failures, when this attempt is a raise (with --cell)")
    ap.add_argument("--report", action="store_true", help="rewrite dispatch.md")
    a = ap.parse_args(argv)

    if a.report and not a.agent:
        print(render(a.base))
        return 0
    if not a.agent:
        print("NO-AGENT  --agent is required unless --report is given alone")
        return 2

    text = None
    if a.payload_stdin:
        text = sys.stdin.read()
    elif a.payload_file:
        if not os.path.isfile(a.payload_file):
            print("NO-PAYLOAD  %s" % a.payload_file)
            return 2
        text = io.open(a.payload_file, encoding="utf-8", errors="replace").read()

    if text is None and a.payload_chars is None:
        print("NO-SIZE  give --payload-file, --payload-stdin, or --payload-chars")
        return 2

    chars = len(text) if text is not None else a.payload_chars
    row = {"at": time.time(),
           "at_iso": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "wave": a.wave, "agent": a.agent, "chars": chars}
    if a.agent_type:
        row["agent_type"] = a.agent_type
    if a.source:
        row["source"] = a.source
    if a.keep and text is not None:
        row["payload"] = text
    label = None
    if a.engine != "claude" and not a.cell:
        print("NO-CELL  --engine %s needs --cell: a Codex call is recorded against its key and cell" % a.engine)
        return 2
    if a.cell:
        import models
        if a.cell not in models.CELLS:
            print("UNKNOWN-CELL  %s (one of %s)" % (a.cell, ", ".join(models.CELLS)))
            return 2
        key = a.key or "d-%s-%s" % (time.strftime("%Y%m%dT%H%M%S"), binascii.hexlify(os.urandom(4)).decode())
        if not KEY.match(key):
            print("BAD-KEY  %r -- a key is 1-80 letters, digits, `.`, `_` or `-`" % key)
            return 2
        if a.escalated_from is not None and a.escalated_from not in models.CELLS:
            print("UNKNOWN-CELL  --escalated-from %s (one of %s)" % (a.escalated_from, ", ".join(models.CELLS)))
            return 2
        prof = None
        if a.profile is not None:
            prof = models.parse_profile(a.profile)
            if prof is None:
                print("BAD-PROFILE  %r -- a profile is 1 or 2" % a.profile)
                return 2
        ctx = models.Context(a.repo, prof, a.data)
        try:
            resolved = ctx.effective(a.cell, a.engine)
        except KeyError as exc:
            print("NO-CELL  %s" % exc.args[0])
            return 2
        row.update({"key": key, "cell": resolved["cell"], "engine": a.engine,
                    "profile": resolved["profile"], "profile_source": resolved.get("profile_source") or "flag",
                    "configured": {"model": resolved["model"], "effort": resolved["effort"],
                                   "source": resolved["source"]},
                    "task": a.task, "attempt": a.attempt, "slot": a.slot, "repo": ctx.repo, "data": ctx.data,
                    "orchestrate": ctx.orchestrate, "require": a.engine == "claude"})
        if a.escalated_from:
            row["escalated_from"] = a.escalated_from
        label = "ktkit-cell: %s key=%s run=%s" % (resolved["cell"], key, os.path.realpath(a.base))
        if a.engine == "codex":
            label += ("\npass: nothing to the Agent tool -- engine codex: the model and effort travel in the "
                      "`codex exec` command `route.py one` prints (%s)" % (
                          "Codex's config.toml, orchestrate %s" % ctx.orchestrate if resolved["model"] == "config"
                          else "%s · %s" % (resolved["model"], resolved["effort"])))
        else:
            label += "\n" + pass_line(a.base, a.agent_type or a.agent, resolved)
        if not append(a.base, row, unique_key=key):
            print("DUPLICATE-KEY  %s is already registered in this run" % key)
            return 2
    else:
        append(a.base, row)
    render(a.base)
    print("DISPATCH  %s · wave %s · %s chars (~%s tokens [derived])"
          % (a.agent, a.wave, format(chars, ","),
             format(int(chars / CHARS_PER_TOKEN), ",")))
    if label:
        print(label)
    return 0


if __name__ == "__main__":
    sys.exit(main())
