#!/usr/bin/env python3
"""Persist what a run cost, per agent, in the run's own directory.

The spend was visible and then gone. `cost-model.md` requires one line of chat
after every wave -- `Wave 2: 5 agents · ~340k tokens · 11m · running ~1.2M` --
and that was the whole record. Scroll past it, or compact the conversation, and
the only numbers describing a multi-million-token run are the ones somebody
happened to remember. The report says what was found; nothing said what it cost.

So cost becomes an artifact like every other measurement here, and it obeys the
same rules the evidence files do:

  * append-only. `cost.jsonl` gains a line per agent and no line is ever
    rewritten -- a correction is a new row carrying its reason, because what a
    wave cost before it was re-run is part of the record;
  * a number is `[measured]` or it is absent. An agent that reported no usage is
    written down as having reported none. It is never filled in from an average,
    and the totals say how many agents are missing from them;
  * the lead's own turns are not measurable from inside the run, and the
    rendered file says so rather than implying the total is complete.

    cost_log.py wave   --base <dir> --wave N --row <csv> [--row <csv>]...
    cost_log.py append --base <dir> --wave N --agent <name> [numbers]
    cost_log.py render --base <dir>          -> rewrites <dir>/cost.md
    cost_log.py total  --base <dir>          -> one line, for the chat

**One call per wave, not per agent.** `wave` is the one the skill uses. A wave can
be forty-nine agents, and forty-nine shell calls to write down what a run cost is
itself a cost worth avoiding: measured against a per-agent call it is roughly a
quarter of the tokens and a fiftieth of the round trips. Tracking that eats a
noticeable fraction of what it tracks is not worth having.

Each `--row` is compact CSV, empty field meaning *not reported*:

    agent,toolset,tokens_in,tokens_out,tool_calls,seconds[,note]
    probe-code,A,148200,3100,14,96
    probe-vcs,B,,,,,returned no usage field

`append` takes one agent with named flags and accepts `--usage-json`, which
stores the harness usage object verbatim so a field this script does not know
about is still on disk. It is for a single late-returning agent or for debugging,
not for the hot path.

**A labelled dispatch is measured, not reported.** A dispatch registered with
`dispatch_log.py --cell` carries a key; `hooks/model-record.py` writes the model
it started on and the effort it ran at into `models-seen.jsonl`. Every `wave`,
`append` and `render` first ingests those records: one `kind: "dispatch"` row
per finished dispatch, with its cell, profile, engine, the configured pair, the
observed model and effort and where each came from, and -- read from the
subagent's own transcript -- its request count, its peak prompt, how much of its
prompt sat in requests over 100,000 tokens, and its usage split by model ID and
by prompt tier: uncached input, cache reads, cache writes by TTL, output. No
price is stored: tokens are measured, a price is an assumption of whoever reads
them. A field the transcript does not carry is listed as missing, never guessed.
An agent row from `--row` takes its model from that observation when exactly
one dispatch of that agent in that wave was observed, and says so in
`model_source`; otherwise it falls back to the agent file as before.

Every flag, so that `--help` names them all and a wiring check can see them:
`--base` `--wave` `--row` `--agent` `--toolset` `--tokens-in` `--tokens-out`
`--tokens-total` `--tool-calls` `--seconds` `--usage-json` `--note` `--reason`.

Stdlib only, Python 3.9.
"""
import argparse
import datetime
import io
import json
import os
import re
import sys
import time

try:
    import fcntl
except ImportError:                       # not on this platform: ingest runs unlocked
    fcntl = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

LOG = "cost.jsonl"
RENDER = "cost.md"
KNOWN_SETS = {"A": 6619, "B": 11353, "C": 6875}


def now():
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def log_path(base):
    return os.path.join(base, LOG)


def read_rows(base):
    p = log_path(base)
    if not os.path.isfile(p):
        return []
    rows = []
    for line in io.open(p, encoding="utf-8"):
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append({"kind": "unparseable", "raw": line[:200]})
    return rows


def append_row(base, row):
    if not os.path.isdir(base):
        os.makedirs(base)
    with io.open(log_path(base), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def num(v):
    return v if isinstance(v, int) else None


# The model an agent runs on is a static property of its own file, so it is
# looked up rather than passed. Passing it would mean widening the `--row`
# format that `chain` already writes by hand, and a widened positional format is
# the kind of change that silently shifts every field after it. Looking it up
# also cannot drift: `check_agent_table.py` already holds the agent file and the
# role table to each other, so this reads the one thing that is already the
# source of truth.
#
# Why it matters at all: `cost.jsonl` could say a wave spent 1.4M tokens and not
# which model spent them, and on a subscription the limit is consumed at a rate
# that depends on exactly that. A total without it cannot be compared against
# the next wave's.
MODEL_UNRESOLVED = "[not-an-agent]"
MODEL_INHERIT = "inherit"


def agent_model(name, base=None):
    """The `model:` an agent declares, or why it could not be read.

    `inherit` is a real answer, not a missing one -- it means the agent runs on
    whatever the session runs on. Rows for the pipeline skills, which are not
    agents at all, get MODEL_UNRESOLVED rather than a guess. A repository's own
    agent is looked up in the run's `agents.json`, written by `agents.py scan`.
    """
    if not name:
        return MODEL_UNRESOLVED
    if base:
        try:
            roster = json.load(io.open(os.path.join(base, "agents.json"), encoding="utf-8"))
        except (IOError, OSError, ValueError):
            roster = {}
        for a in roster.get("agents", []):
            if a.get("name") == name:
                return a.get("model") or MODEL_INHERIT
    path = os.path.join(ROOT, "agents", "%s.md" % name.split(":", 1)[-1])
    if not os.path.isfile(path):
        return MODEL_UNRESOLVED
    try:
        text = io.open(path, encoding="utf-8").read()
    except IOError:
        return MODEL_UNRESOLVED
    if not text.startswith("---\n"):
        return MODEL_INHERIT
    end = text.find("\n---", 4)
    m = re.search(r"^model:\s*(\S+)\s*$", text[4:end if end != -1 else None], re.M)
    return m.group(1) if m else MODEL_INHERIT


# ---------------------------------------------------------------- dispatch evidence

SEEN = "models-seen.jsonl"
DISPATCH = "dispatch.jsonl"
TIER_LIMIT = 100000


def read_jsonl(path):
    if not os.path.isfile(path):
        return []
    out = []
    for line in io.open(path, encoding="utf-8", errors="replace"):
        line = line.strip()
        if line:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                out.append(row)
    return out


def transcript_usage(path):
    """Requests, peak prompt and usage components of one subagent transcript, or None.

    A request is one assistant message id; the harness writes a message more than
    once and the last copy wins. A request's prompt is its uncached input plus its
    cache reads plus its cache writes, and it falls in the tier over 100,000
    tokens when that sum is larger. A request with no model, or whose cache
    writes are not fully split by TTL, is counted and listed as missing evidence.
    """
    if not path or not os.path.isfile(path):
        return None
    reqs, meta = {}, {}
    try:
        with io.open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"usage"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                msg = obj.get("message") if isinstance(obj, dict) else None
                if not isinstance(msg, dict) or obj.get("type") != "assistant":
                    continue
                usage = msg.get("usage")
                if not isinstance(usage, dict) or not msg.get("id"):
                    continue
                reqs[msg["id"]] = (msg.get("model") if isinstance(msg.get("model"), str) else None, usage)
    except OSError:
        return None
    side = path[:-len(".jsonl")] + ".meta.json" if path.endswith(".jsonl") else None
    if side and os.path.isfile(side):
        try:
            meta = json.load(io.open(side, encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
    meta = meta if isinstance(meta, dict) else {}
    out = {"requests": len(reqs), "peak_prompt": 0, "prompt_tokens": 0, "prompt_over_100k": 0,
           "components": {}, "missing": [], "meta_model": meta.get("model"), "meta_effort": meta.get("effort"),
           "meta_tool_use_id": meta.get("toolUseId")}
    no_model = ttl_unknown_reqs = ttl_unknown_tokens = 0

    def count(u, k):
        v = u.get(k)
        return v if isinstance(v, int) and v > 0 else 0

    for model, u in reqs.values():
        inp, read, write = count(u, "input_tokens"), count(u, "cache_read_input_tokens"), count(u, "cache_creation_input_tokens")
        cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
        w5, w1 = count(cc, "ephemeral_5m_input_tokens"), count(cc, "ephemeral_1h_input_tokens")
        unknown = max(0, write - w5 - w1)
        if unknown:
            ttl_unknown_reqs += 1
            ttl_unknown_tokens += unknown
        if model is None:
            no_model += 1
        prompt = inp + read + write
        tier = "over_100k" if prompt > TIER_LIMIT else "up_to_100k"
        out["peak_prompt"] = max(out["peak_prompt"], prompt)
        out["prompt_tokens"] += prompt
        if tier == "over_100k":
            out["prompt_over_100k"] += prompt
        c = out["components"].setdefault(model or "[unrecorded]", {}).setdefault(tier, {
            "requests": 0, "input": 0, "cache_read": 0, "cache_write": 0,
            "cache_write_5m": 0, "cache_write_1h": 0, "cache_write_ttl_unknown": 0, "output": 0})
        c["requests"] += 1
        c["input"] += inp
        c["cache_read"] += read
        c["cache_write"] += write
        c["cache_write_5m"] += w5
        c["cache_write_1h"] += w1
        c["cache_write_ttl_unknown"] += unknown
        c["output"] += count(u, "output_tokens")
    if not reqs:
        out["missing"].append("no usage in the transcript")
    if no_model:
        out["missing"].append("model absent on %d request(s)" % no_model)
    if ttl_unknown_reqs:
        out["missing"].append("cache-write TTL unknown for %d token(s) on %d request(s)" % (ttl_unknown_tokens, ttl_unknown_reqs))
    return out


TERMINAL = ("completed", "failed", "error", "cancelled", "killed")
WAIT_FOR_POST = 600       # seconds a stop waits for its post before it is recorded without one
WAIT_FOR_STOP = 120       # seconds a terminal post waits for its stop


def age(stamp):
    try:
        then = datetime.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S")
    except (TypeError, ValueError):
        return 0
    return (datetime.datetime.now() - then).total_seconds()


class RunLock(object):
    """An exclusive lock on <base>/.cost.lock, so two ingests never record one dispatch twice."""

    def __init__(self, base):
        self.path = os.path.join(base, ".cost.lock")
        self.fh = None

    def __enter__(self):
        self.fh = io.open(self.path, "a")
        if fcntl is not None:
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if fcntl is not None:
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        self.fh.close()


def pairs(registered, events):
    """{key: [(post, stop, problems)]} -- one entry per agent the key was seen on, joined on agent id."""
    out = {}
    by_key = {}
    for r in events:
        k = r.get("key")
        if k in registered and r.get("cell") in (None, registered[k].get("cell")):
            by_key.setdefault(k, []).append(r)
    for key, evs in by_key.items():
        agents = []
        for e in evs:
            aid = e.get("agent_id")
            if aid not in agents:
                agents.append(aid)
        rows = []
        for aid in agents:
            posts = [e for e in evs if e.get("event") == "post" and e.get("agent_id") == aid]
            stops = [e for e in evs if e.get("event") == "stop" and e.get("agent_id") == aid]
            problems = []
            if len([a for a in agents if a]) > 1:
                problems.append("key seen on %d agents -- the label was reused" % len([a for a in agents if a]))
            best = [s for s in stops if s.get("effort")] or stops      # SubagentStop fires twice; keep the richer one
            rows.append((posts[-1] if posts else None, best[0] if best else None, problems))
        out[key] = rows
    return out


def ingest(base):
    """Append one `dispatch` row per finished, registered dispatch not yet recorded. Returns how many."""
    with RunLock(base):
        registered = {r["key"]: r for r in read_jsonl(os.path.join(base, DISPATCH)) if r.get("key")}
        if not registered:
            return 0
        done = {}
        for r in read_rows(base):
            if r.get("kind") == "dispatch":
                done[(r.get("key"), r.get("agent_id"))] = r
        added = 0
        for key, entries in sorted(pairs(registered, read_jsonl(os.path.join(base, SEEN))).items()):
            for post, stop, problems in entries:
                agent_id = (stop or post or {}).get("agent_id")
                prior = done.get((key, agent_id))
                if prior is not None:
                    # Evidence that arrived after the row was written supersedes it, in a new row.
                    # A post arriving after a row built without one is new evidence even when the
                    # row looks complete: it carries the call's own model and toolUseId, which can
                    # prove the transcript-derived model and usage belonged to another call.
                    late = ((not prior.get("model") and post and post.get("resolved_model"))
                            or (not prior.get("effort") and stop and stop.get("effort"))
                            or (not prior.get("usage") and stop and stop.get("transcript"))
                            or (post and post.get("tool_use_id") and post["tool_use_id"] != prior.get("tool_use_id")))
                    if not late:
                        continue
                    row = dispatch_row(registered[key], post or {}, stop or {}, problems)
                    if fingerprint(row) == fingerprint(prior):
                        continue
                    row["supersedes"] = prior.get("at")
                    append_row(base, row)
                    added += 1
                    continue
                if stop is None and not (post and post.get("status") in TERMINAL and age(post.get("at")) > WAIT_FOR_STOP):
                    continue              # not finished, or the stop is still on its way
                if post is None and age(stop.get("at")) < WAIT_FOR_POST:
                    continue              # a foreground stop arrives before its post
                try:
                    append_row(base, dispatch_row(registered[key], post or {}, stop or {}, problems))
                    added += 1
                except Exception as exc:                     # noqa: BLE001
                    append_row(base, {"kind": "dispatch", "at": now(), "key": key, "agent_id": agent_id,
                                      "cell": registered[key].get("cell"), "missing": ["ingest failed: %s" % exc]})
        return added


def fingerprint(row):
    """What a superseding row must change to be worth writing."""
    return (row.get("model"), row.get("model_source"), row.get("effort"), bool(row.get("usage")),
            row.get("tool_use_id"))


def dispatch_row(reg, post, stop, problems):
    usage = transcript_usage(stop.get("transcript")) if stop else None
    missing = list(problems)
    if usage and usage.get("meta_tool_use_id") and post.get("tool_use_id") \
            and usage["meta_tool_use_id"] != post["tool_use_id"]:
        missing.append("transcript belongs to another call (toolUseId differs) -- its usage, model and effort "
                       "are not used")
        usage = None
        stop = dict(stop, transcript=None, effort=None)     # the stop that pointed at it is another call's too
    missing += list((usage or {}).get("missing") or [])
    model, model_source = post.get("resolved_model"), "observed:resolvedModel"
    if not model and usage and usage.get("meta_model"):
        model, model_source = usage["meta_model"], "observed:transcript-meta"
    if not model:
        model, model_source = None, "missing"
        missing.append("model")
    effort, effort_source = stop.get("effort"), "observed:SubagentStop"
    if not effort and usage and usage.get("meta_effort"):
        effort, effort_source = usage["meta_effort"], "observed:transcript-meta"
    if not effort:
        effort, effort_source = None, "missing"
        missing.append("effort")
    if not stop:
        missing.append("no SubagentStop event")
    if usage is None and not any("toolUseId differs" in m for m in missing):
        missing.append("transcript")
    return {
        "kind": "dispatch", "at": now(), "key": reg.get("key"), "wave": reg.get("wave"), "agent": reg.get("agent"),
        "task": reg.get("task"), "attempt": reg.get("attempt"), "slot": reg.get("slot"),
        "escalated_from": reg.get("escalated_from"),
        "agent_type": post.get("subagent_type") or stop.get("agent_type"),
        "agent_id": stop.get("agent_id") or post.get("agent_id"),
        "cell": reg.get("cell"), "engine": reg.get("engine") or "claude", "profile": reg.get("profile"),
        "configured": reg.get("configured"), "requested": post.get("requested"), "status": post.get("status"),
        "tool_use_id": post.get("tool_use_id"),
        # The Agent tool's own totals, kept apart: without the transcript there are no per-request tiers.
        "post_usage": ({"usage": post.get("usage"), "total_tokens": post.get("total_tokens")}
                       if usage is None and (post.get("usage") or post.get("total_tokens")) else None),
        "model": model, "model_source": model_source, "effort": effort, "effort_source": effort_source,
        "usage": {k: v for k, v in (usage or {}).items() if k not in ("missing", "meta_model", "meta_effort",
                                                                     "meta_tool_use_id")} or None,
        "missing": missing}


def observed_model(base, wave, agent):
    """The observed model of `agent` in `wave` when every dispatch of it there was observed on one model."""
    latest = {}
    for r in read_rows(base):
        if r.get("kind") == "dispatch" and r.get("engine") != "codex" and str(r.get("wave")) == str(wave) \
                and agent in (r.get("agent"), r.get("agent_type")):
            latest[(r.get("key"), r.get("agent_id"))] = r
    hits = list(latest.values())
    registered = [r for r in read_jsonl(os.path.join(base, DISPATCH))
                  if r.get("key") and r.get("engine") != "codex" and str(r.get("wave")) == str(wave)
                  and agent in (r.get("agent"), r.get("agent_type"))]
    if len({r["key"] for r in registered}) > len({k for k, _a in latest}):
        return None                       # a dispatch of this agent in this wave is not recorded yet
    models = {r.get("model") for r in hits}
    if not hits or len(models) != 1 or None in models or any("toolUseId differs" in m for r in hits for m in r.get("missing") or []):
        return None
    return models.pop()


def model_for(agent, base, wave):
    """(model, source): what was observed beats what the agent file declares."""
    seen = observed_model(base, wave, agent)
    if seen:
        return seen, "observed"
    m = agent_model(agent, base)
    return m, ("unresolved" if m == MODEL_UNRESOLVED else "agent-file")


def totals(rows):
    """Sum only what was reported, and count what was not."""
    agents = [r for r in rows if r.get("kind") == "agent"]
    t = {"agents": len(agents), "reported": 0, "missing": 0,
         "tokens_in": 0, "tokens_out": 0, "tokens_total": 0,
         "tool_calls": 0, "seconds": 0, "base_floor": 0}
    for r in agents:
        ti, to = num(r.get("tokens_in")), num(r.get("tokens_out"))
        tt = num(r.get("tokens_total"))
        if tt is None and (ti is not None or to is not None):
            tt = (ti or 0) + (to or 0)
        if tt is None:
            t["missing"] += 1
        else:
            t["reported"] += 1
            t["tokens_total"] += tt
            t["tokens_in"] += ti or 0
            t["tokens_out"] += to or 0
        t["tool_calls"] += num(r.get("tool_calls")) or 0
        t["seconds"] += num(r.get("seconds")) or 0
        t["base_floor"] += KNOWN_SETS.get(r.get("toolset") or "", 0)
    return t


def thousands(n):
    return "{:,}".format(n)


def model_matches(observed, wanted):
    """True when an observed model id is the wanted alias (`opus` ~ `claude-opus-5-5`) or the same id."""
    if observed == wanted:
        return True
    return bool(re.match(r"^claude-%s(-|$)" % re.escape(wanted), observed))


SESSION_PAIRS = ("session", "config")      # orchestrate share/off: no pair of the dispatch's own to compare


def pass_incomplete(row, configured=None):
    """True when a ktkit or built-in agent's call left out a field its `pass:` line names."""
    import dispatch_label
    if configured and configured.get("model") in SESSION_PAIRS:
        return False
    agent = row.get("agent_type") or ""
    if dispatch_label.agent_tier(None, agent)[0] not in ("ktkit", "builtin"):
        return False
    asked = row.get("requested") if isinstance(row.get("requested"), dict) else {}
    return not (asked.get("model") and asked.get("effort"))


def off_pair(row, configured):
    """True when what a dispatch ran on is known and differs from the pair it was registered with.

    Only a field the call passed is compared: an owner agent keeps its own model, and an
    effort is passed only when its file declares none (R18). The registered model is an alias
    (`opus`) or a full id; the observed one is a full id, so an alias matches when it is part of it.
    """
    if not configured or configured.get("model") in SESSION_PAIRS:
        return False
    asked = row.get("requested") if isinstance(row.get("requested"), dict) else {}
    model, effort = row.get("model"), row.get("effort")
    want_m, want_e = configured.get("model"), configured.get("effort")
    if asked.get("model") and model and want_m and not model_matches(str(model), str(want_m)):
        return True
    return bool(asked.get("effort") and effort and want_e and effort != want_e)


def dispatch_section(base, rows):
    """The per-cell and per-profile tables, from the `dispatch` rows."""
    out = []
    latest = {}
    for r in rows:
        if r.get("kind") == "dispatch":
            # A later row supersedes an earlier one. A Codex call is identified by its key alone: a stream
            # recorded again once its thread is known is the same call, not a second one.
            ident = r.get("key") if r.get("engine") == "codex" else (r.get("key"), r.get("agent_id"))
            latest[ident] = r
    everything = list(latest.values())
    # Codex dispatches are kept apart: their tokens are another provider's and never enter the
    # Claude tables below, which are what a Claude budget reads (no conversion between the two).
    codex = [r for r in everything if r.get("engine") == "codex"]
    dispatches = [r for r in everything if r.get("engine") != "codex"]
    if dispatches:
        out += ["", "## Per cell", "",
                "Measured per labelled dispatch: the model and effort it really ran on, from the hook and the",
                "subagent's transcript; tokens from the transcript. Not added to the totals above, which are",
                "what the lead reported per agent -- the two overlap.", "",
                "| Cell | Profile | Dispatches | With usage | Pair (registered) | Model (observed) | Effort (observed) | Off the pair | Pass incomplete | Requests | Prompt tokens | Prompt in requests > 100K | Output | Missing evidence | Label |",
                "| ---- | ------: | ---------: | ---------: | ----------------- | ---------------- | ----------------- | -----------: | --------------: | -------: | ------------: | ------------------------: | -----: | ---------------: | ----- |"]
        groups = {}
        for r in dispatches:
            groups.setdefault((r.get("cell") or "?", r.get("profile")), []).append(r)
        for (cell, prof), sub in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]))):
            u = [r.get("usage") or {} for r in sub]
            prompt = sum(x.get("prompt_tokens") or 0 for x in u)
            over = sum(x.get("prompt_over_100k") or 0 for x in u)
            output = sum(c.get("output", 0) for x in u for tiers in (x.get("components") or {}).values()
                         for c in tiers.values())
            models = sorted({str(r.get("model")) for r in sub})
            efforts = sorted({str(r.get("effort")) for r in sub})
            conf = [r.get("configured") if isinstance(r.get("configured"), dict) else {} for r in sub]
            pairs_ = ", ".join(sorted({"%s · %s" % (c.get("model"), c.get("effort")) for c in conf})) or "-"
            off = sum(1 for r, c in zip(sub, conf) if off_pair(r, c))
            short = sum(1 for r, c in zip(sub, conf) if pass_incomplete(r, c))
            share = "%.1f%%" % (100.0 * over / prompt) if prompt else "-"
            miss = sum(1 for r in sub if r.get("missing"))
            with_usage = sum(1 for r in sub if r.get("usage"))
            if with_usage:
                nums = (thousands(sum(x.get("requests") or 0 for x in u)), thousands(prompt), share, thousands(output))
                label = "[measured] over %d of %d" % (with_usage, len(sub)) if with_usage < len(sub) else "[measured]"
            else:
                nums, label = ("—", "—", "—", "—"), "[missing]"
            out.append("| `%s` | %s | %d | %d | %s | %s | %s | %d | %d | %s | %s | %s | %s | %d | %s |" % (
                (cell, prof if prof is not None else "-", len(sub), with_usage, pairs_, ", ".join(models),
                 ", ".join(efforts), off, short) + nums + (miss, label)))
        by_profile = {}
        for r in dispatches:
            b = by_profile.setdefault(r.get("profile"), {"n": 0, "with_usage": 0, "prompt": 0, "output": 0})
            b["n"] += 1
            b["with_usage"] += 1 if r.get("usage") else 0
            u = r.get("usage") or {}
            b["prompt"] += u.get("prompt_tokens") or 0
            b["output"] += sum(c.get("output", 0) for tiers in (u.get("components") or {}).values()
                               for c in tiers.values())
        out += ["", "## Per profile", "",
                "Compare a cell with the same cell, never one run's total with another's: two runs differ in",
                "far more than their profile.", "",
                "| Profile | Dispatches | With usage | Prompt tokens | Output | Label |",
                "| ------: | ---------: | ---------: | ------------: | -----: | ----- |"]
        for prof in sorted(by_profile, key=lambda x: str(x)):
            b = by_profile[prof]
            if b["with_usage"]:
                out.append("| %s | %d | %d | %s | %s | [measured]%s |" % (
                    prof if prof is not None else "-", b["n"], b["with_usage"], thousands(b["prompt"]), thousands(b["output"]),
                    "" if b["with_usage"] == b["n"] else " over %d of %d" % (b["with_usage"], b["n"])))
            else:
                out.append("| %s | %d | 0 | — | — | [missing] |" % (prof if prof is not None else "-", b["n"]))
        gaps = [r for r in dispatches if r.get("missing")]
        if gaps:
            out += ["", "⛔ **%d labelled dispatch(es) lack part of their evidence** — listed, never filled in:" % len(gaps), ""]
            for r in gaps:
                out.append("- `%s` (%s, cell `%s`): %s" % (r.get("key"), r.get("agent"), r.get("cell"),
                                                         "; ".join(r.get("missing"))))
    if codex:
        out += ["", "## Codex — engine `codex`", "",
                "Read from each call's rollout (`cost_log.py codex` for transport `x`, `cost_log.py orca` for `o`). Codex",
                "tokens, never added to the Claude tables above and never converted into Claude's. Transport `o` rows",
                "also carry the pair Orca says it launched.", "",
                "| Transport | Cell | Profile | Calls | Pair launched (o) | Model (observed) | Effort (observed) | Input | Cached input | Output | Reasoning | Quota after |",
                "| --------- | ---- | ------: | ----: | ----------------- | ---------------- | ----------------- | ----: | -----------: | -----: | --------: | ----------- |"]
        groups = {}
        for r in codex:
            groups.setdefault((r.get("transport") or "x", r.get("cell") or "?", r.get("profile")), []).append(r)
        for (transport, cell, prof), sub in sorted(groups.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
            u = [r.get("codex_usage") for r in sub if isinstance(r.get("codex_usage"), dict)]
            s = lambda k: thousands(sum(x.get(k) or 0 for x in u)) if u else "—"
            last = sub[-1].get("quota") or {}
            quota = ("%s%% of %s min (%s, read %ss after the call)" % (last.get("percent"), last.get("window_minutes"),
                                                                     last.get("state"), last.get("age_seconds"))
                     if last.get("percent") is not None else (last.get("state") or "-"))
            cover = "" if len(u) == len(sub) else " — usage of %d of %d" % (len(u), len(sub))
            launched = sorted({"%s · %s" % ((r.get("launched") or {}).get("model"), (r.get("launched") or {}).get("effort"))
                               for r in sub if isinstance(r.get("launched"), dict)}) if transport == "o" else []
            out.append("| `%s` | `%s` | %s | %d%s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                transport, cell, prof if prof is not None else "-", len(sub), cover, ", ".join(launched) or "-",
                ", ".join(sorted({str(r.get("model")) for r in sub})),
                ", ".join(sorted({str(r.get("effort")) for r in sub})), s("input_tokens"), s("cached_input_tokens"),
                s("output_tokens"), s("reasoning_output_tokens"), quota))
    registered = [r for r in read_jsonl(os.path.join(base, DISPATCH)) if r.get("key")]
    recorded = {r.get("key") for r in everything}
    pending = [r for r in registered if r["key"] not in recorded]
    if pending:
        out += ["", "%d labelled dispatch(es) registered but not finished or not observed yet: %s"
                % (len(pending), ", ".join("`%s`" % r["key"] for r in pending[:10])
                   + (" …" if len(pending) > 10 else ""))]

    return out


def render(base):
    rows = read_rows(base)
    agents = [r for r in rows if r.get("kind") == "agent"]
    t = totals(rows)
    waves = sorted(set(r.get("wave") for r in agents if r.get("wave") is not None))

    out = ["# Cost of this run", "",
           "Appended by `scripts/cost_log.py` as each wave returns. Source of every",
           "number: `cost.jsonl`, beside this file. A number here was reported by the",
           "agent that spent it, or it is absent -- nothing on this page is an average.",
           ""]

    if not agents:
        out += ["No agent has reported yet.", ""] + dispatch_section(base, rows) + readings_section(rows) + routing_section(base) + lead_section(rows) + [""]
        io.open(os.path.join(base, RENDER), "w", encoding="utf-8").write("\n".join(out))
        return "\n".join(out)

    out += ["## Total", "",
            "| | Value | Label |",
            "| - | ----: | ----- |",
            "| Agents spawned | %d | [measured] |" % t["agents"],
            "| Agents that reported usage | %d of %d | [measured] |"
            % (t["reported"], t["agents"]),
            "| Tokens (in) | %s | [measured] |" % thousands(t["tokens_in"]),
            "| Tokens (out) | %s | [measured] |" % thousands(t["tokens_out"]),
            "| **Tokens (total)** | **%s** | [measured] |" % thousands(t["tokens_total"]),
            "| Tool calls | %s | [measured] |" % thousands(t["tool_calls"]),
            "| Agent wall time | %d s (%.1f min) | [measured] |"
            % (t["seconds"], t["seconds"] / 60.0),
            "| Base floor from tool sets | %s | [derived] |" % thousands(t["base_floor"]),
            ""]

    if t["missing"]:
        out += ["⛔ **%d of %d agents reported no usage.** The total above excludes them "
                "and is therefore a floor, not the bill." % (t["missing"], t["agents"]), ""]

    out += ["⛔ **The lead's own turns are not in this file.** An agent cannot measure the "
            "session that dispatched it, so the true cost of the run is this total plus the "
            "lead's context on every turn. Read the harness's own accounting for that.", "",
            "## Per wave", "",
            "| Wave | Agents | Tokens | Tool calls | Wall time | Running total |",
            "| ---- | -----: | -----: | ---------: | --------: | ------------: |"]
    running = 0
    for w in waves:
        sub = [r for r in agents if r.get("wave") == w]
        st = totals([dict(r, kind="agent") for r in sub])
        running += st["tokens_total"]
        out.append("| %s | %d | %s | %s | %d s | %s |"
                   % (w, st["agents"], thousands(st["tokens_total"]),
                      thousands(st["tool_calls"]), st["seconds"], thousands(running)))

    by_model = {}
    for r in agents:
        m = r.get("model") or "[unrecorded]"
        if r.get("model_source"):
            m = "%s (%s)" % (m, r["model_source"])
        ti, to = num(r.get("tokens_in")) or 0, num(r.get("tokens_out")) or 0
        tt = num(r.get("tokens_total"))
        tt = tt if tt is not None else ti + to
        b = by_model.setdefault(m, {"n": 0, "tokens": 0})
        b["n"] += 1
        b["tokens"] += tt
    out += ["", "## Per model", "",
            "On a subscription the ceiling is a usage window, and a window is consumed at a",
            "rate that depends on which model spent the tokens -- so a total without this",
            "split cannot be compared against the next run's. `[unrecorded]` is a row written",
            "before this column existed; it is never back-filled from a guess.",
            "",
            "| Model | Agents | Tokens | Label |",
            "| ----- | -----: | -----: | ----- |"]
    for m in sorted(by_model, key=lambda k: -by_model[k]["tokens"]):
        out.append("| %s | %d | %s | [measured] |"
                   % (m, by_model[m]["n"], thousands(by_model[m]["tokens"])))

    out += dispatch_section(base, rows)
    out += readings_section(rows)
    out += routing_section(base)
    out += lead_section(rows)
    out += ["", "## Per agent", "",
            "| # | Wave | Agent | Model | Set | Tokens in | out | total | Calls | s | Note |",
            "| -: | ---- | ----- | ----- | --- | --------: | --: | ----: | ----: | -: | ---- |"]
    for i, r in enumerate(agents, 1):
        ti, to = num(r.get("tokens_in")), num(r.get("tokens_out"))
        tt = num(r.get("tokens_total"))
        if tt is None and (ti is not None or to is not None):
            tt = (ti or 0) + (to or 0)
        cell = lambda v: thousands(v) if v is not None else "**not reported**"
        out.append("| %d | %s | `%s` | %s | %s | %s | %s | %s | %s | %s | %s |"
                   % (i, r.get("wave", "-"), r.get("agent", "?"),
                      r.get("model") or "[unrecorded]",
                      r.get("toolset") or "-", cell(ti), cell(to), cell(tt),
                      cell(num(r.get("tool_calls"))), cell(num(r.get("seconds"))),
                      (r.get("note") or "").replace("|", "/")))

    corrections = [r for r in rows if r.get("kind") == "correction"]
    if corrections:
        out += ["", "## Corrections", "",
                "| When | Why |", "| ---- | --- |"]
        for c in corrections:
            out.append("| %s | %s |" % (c.get("at", "?"),
                                        (c.get("reason") or "").replace("|", "/")))

    out.append("")
    text = "\n".join(out)
    io.open(os.path.join(base, RENDER), "w", encoding="utf-8").write(text)
    return text


def one_line(base):
    rows = read_rows(base)
    t = totals(rows)
    agents = [r for r in rows if r.get("kind") == "agent"]
    waves = sorted(set(r.get("wave") for r in agents if r.get("wave") is not None))
    last = waves[-1] if waves else "-"
    sub = totals([r for r in agents if r.get("wave") == last])
    miss = "" if not t["missing"] else " · %d agents reported nothing" % t["missing"]
    return ("Wave %s: %d agents · %s tokens · %.0fm · running %s%s"
            % (last, sub["agents"], thousands(sub["tokens_total"]),
               sub["seconds"] / 60.0, thousands(t["tokens_total"]), miss))



def codex_home():
    return os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")


USAGE_KEYS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
              "reasoning_output_tokens")


def codex_stream(path):
    """(thread_id, this call's usage or None, turns, error lines) from a `codex exec --json` stream file.

    The stream is this call and nothing else, so its `turn.completed` usage is the call's
    own. `total_tokens` is input + output -- the sum the rollout reports as `total_tokens`
    (measured on X1: 25,681 + 5 = 25,686).
    """
    thread, usage, turns, errors = None, None, 0, []
    for line in io.open(path, encoding="utf-8", errors="replace"):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "thread.started" and isinstance(ev.get("thread_id"), str):
            thread = ev["thread_id"]
        elif ev.get("type") == "turn.completed" and isinstance(ev.get("usage"), dict):
            got = {k: ev["usage"][k] for k in USAGE_KEYS
                   if isinstance(ev["usage"].get(k), int) and not isinstance(ev["usage"].get(k), bool)}
            if "input_tokens" in got and "output_tokens" in got:
                usage = usage or {}
                for k, v in got.items():
                    usage[k] = usage.get(k, 0) + v
                turns += 1
        elif ev.get("type") in ("error", "turn.failed"):
            errors.append(json.dumps(ev)[:300])
    if usage is not None:
        usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
    return thread, usage, turns, errors


def codex_rollout(thread, home=None, turns=1):
    """What the rollout of `thread` says about the last `turns` turns -- the ones this call ran -- or a reason.

    Returns (info, None) or (None, reason). The file must say it is that thread
    (`session_meta.payload.id`); two files that both say so are refused rather than
    guessed between. From the call's turns: each `turn_context` model and effort, the
    `token_usage_record` usage, and the last `token_count` rate limits with the time
    they were written.
    """
    import glob
    if not thread or not re.match(r"\A[0-9A-Za-z-]+\Z", thread):
        return None, "no usable thread_id"
    hits = glob.glob(os.path.join(home or codex_home(), "sessions", "**", "rollout-*-%s.jsonl" % thread), recursive=True)
    verified = []
    for path in hits:
        try:
            with io.open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    d = json.loads(line) if line.strip().startswith("{") else None
                    if isinstance(d, dict) and d.get("type") == "session_meta":
                        if isinstance(d.get("payload"), dict) and d["payload"].get("id") == thread:
                            verified.append(path)
                        break
        except (OSError, ValueError):
            continue
    if not verified:
        return None, ("no rollout for the thread (an --ephemeral call writes none)" if not hits
                      else "no rollout whose session_meta names the thread")
    if len(verified) > 1:
        return None, "%d rollouts name the thread -- not attributed" % len(verified)
    contexts, usages, counts = [], {}, []
    for line in io.open(verified[0], encoding="utf-8", errors="replace"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        p = d.get("payload") if isinstance(d, dict) else None
        if not isinstance(p, dict):
            continue
        if d.get("type") == "turn_context" and p.get("turn_id"):
            contexts.append({"turn_id": p["turn_id"], "model": p.get("model"), "effort": p.get("effort")})
        elif d.get("type") == "token_usage_record" and isinstance(p.get("turn_token_usage"), dict):
            usages[p.get("turn_id")] = p["turn_token_usage"]
        elif d.get("type") == "event_msg" and p.get("type") == "token_count" and isinstance(p.get("rate_limits"), dict):
            counts.append((d.get("timestamp"), p["rate_limits"]))
    mine = contexts[-max(1, turns):] if contexts else []
    models = sorted({c["model"] for c in mine if c.get("model")})
    efforts = sorted({c["effort"] for c in mine if c.get("effort")})
    rusage = [usages[c["turn_id"]] for c in mine if c["turn_id"] in usages]
    return {"path": verified[0], "turns": [c["turn_id"] for c in mine],
            "model": models[0] if len(models) == 1 else None, "models": models,
            "effort": efforts[0] if len(efforts) == 1 else None, "efforts": efforts,
            "usage": ({k: sum(u.get(k) or 0 for u in rusage) for k in USAGE_KEYS + ("total_tokens",)}
                      if rusage and len(rusage) == len(mine) else None),
            "rate_limits": counts[-1][1] if counts else None, "rate_at": counts[-1][0] if counts else None}, None


def call_quota(rate_limits, written_at):
    """The quota a call left behind, decoded the way codex_quota.py decodes a reading, dated by its event."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import codex_quota
    if not isinstance(rate_limits, dict):
        return None
    try:
        at = datetime.datetime.strptime(written_at[:19], "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=datetime.timezone.utc).timestamp() if isinstance(written_at, str) else None
    except ValueError:
        at = None
    ws = codex_quota.windows(rate_limits)
    if not ws:
        return {"state": "SKIP", "percent": None, "source": "rollout token_count", "reason": "no usable window"}
    ref = at if at is not None else time.time()
    live = [w for w in ws if w["resets_at"] is not None and w["resets_at"] >= ref]
    top = max(live or ws, key=lambda w: w["used_percent"])
    return {"state": "OK" if live else "STALE", "percent": top["used_percent"] if live else None,
            "last_percent": top["used_percent"], "window": top["name"], "window_minutes": top["window_minutes"],
            "resets_at": top["resets_at"], "reached": rate_limits.get("rate_limit_reached_type"),
            "written_at": written_at, "age_seconds": round(time.time() - at, 1) if at is not None else None,
            "source": "rollout token_count"}


def codex_row(base, key, stream, home=None, exit_status=None):
    """The `dispatch` row of one Codex call: the registration joined to its stream and its rollout."""
    reg = next((r for r in read_jsonl(os.path.join(base, DISPATCH)) if r.get("key") == key), None)
    if reg is None:
        raise KeyError("key %s is not registered in %s" % (key, os.path.join(base, DISPATCH)))
    if reg.get("engine") != "codex" or not reg.get("cell"):
        raise KeyError("key %s is not a Codex registration (`dispatch_log.py --engine codex --cell <cell>`)" % key)
    thread, usage, turns, errors = codex_stream(stream)
    prior = [r for r in read_rows(base) if r.get("kind") == "dispatch" and r.get("key") == key]
    others = {r.get("agent_id") for r in prior if r.get("agent_id")}
    if thread and others and thread not in others:
        raise KeyError("CONFLICT key %s was recorded for thread %s; this stream is thread %s -- one key, one call"
                       % (key, sorted(others)[0], thread))
    roll, why = codex_rollout(thread, home, turns or 1)
    missing = []
    if not thread:
        missing.append("no thread_id in the --json stream")
    if roll is None and thread:
        missing.append(why)
    if usage is None:
        missing.append("usage (no turn.completed with input and output tokens)")
    roll = roll or {}
    for field in ("model", "effort"):
        if not roll.get(field):
            many = roll.get(field + "s") or []
            missing.append("%s (%s)" % (field, "turns disagree: %s" % ", ".join(many) if len(many) > 1 else "not observed"))
    row = {"kind": "dispatch", "at": now(), "key": key, "wave": reg.get("wave"), "agent": reg.get("agent"),
           "task": reg.get("task"), "attempt": reg.get("attempt"), "slot": reg.get("slot"),
           "agent_type": reg.get("agent_type"), "agent_id": thread, "cell": reg.get("cell"), "engine": "codex",
           "transport": "x", "profile": reg.get("profile"), "configured": reg.get("configured"),
           "model": roll.get("model"), "model_source": "observed:rollout" if roll.get("model") else "missing",
           "effort": roll.get("effort"), "effort_source": "observed:rollout" if roll.get("effort") else "missing",
           "usage": None, "codex_usage": usage, "codex_usage_source": "stream turn.completed" if usage else None,
           "rollout_usage": roll.get("usage"), "turns": roll.get("turns"),
           "quota": call_quota(roll.get("rate_limits"), roll.get("rate_at")), "rollout": roll.get("path"),
           "exit_status": exit_status, "errors": errors or None, "missing": missing}
    if prior:
        row["supersedes"] = prior[-1].get("at")
    return row


def orca_rollout(key, started, home=None, run_dir=""):
    """(thread, path) of the one rollout an Orca worker wrote for dispatch `key`, or (None, reason).

    The worker's receipt carries no thread id (probe G14.0), so the rollout is found by what the
    brief put in it: among rollouts written since the start, the one whose text holds the line
    `key: <key> run: <run dir>` -- as a whole line of a user message of the rollout (the brief), never in
    what an agent said, so `T01-a1` never matches `T01-a10` and two runs never share it -- exactly one
    rollout, or nothing is attributed."""
    import glob
    root = os.path.join(home or codex_home(), "sessions")
    needle = "key: %s run: %s" % (key, run_dir)
    hits = []
    for path in glob.glob(os.path.join(root, "**", "rollout-*.jsonl"), recursive=True):
        try:
            if started and os.path.getmtime(path) < started:
                continue
            with io.open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read(4 * 1024 * 1024)
        except OSError:
            continue
        if needle not in text:
            continue
        thread, carried = None, False
        for line in text.splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            p = d.get("payload") if isinstance(d, dict) else None
            if not isinstance(p, dict):
                continue
            if d.get("type") == "session_meta" and thread is None:
                thread = p.get("id") if isinstance(p.get("id"), str) else None
            elif d.get("type") == "response_item" and p.get("type") == "message" and p.get("role") == "user":
                for c in p.get("content") or []:
                    body = c.get("text") if isinstance(c, dict) else None
                    if isinstance(body, str) and any(l.strip() == needle for l in body.splitlines()):
                        carried = True
        if carried and thread:
            hits.append((thread, path))
    if len(hits) != 1:
        return None, ("no rollout since the start holds `%s`" % needle if not hits
                      else "%d rollouts hold `%s` -- not attributed" % (len(hits), needle))
    return hits[0]


def orca_row(base, key, receipt_file, home=None):
    """The `dispatch` row of one Orca Codex worker (transport o): model and effort the receipt says were
    launched, and what the worker's rollout observed -- model, effort and usage of every turn."""
    reg = next((r for r in read_jsonl(os.path.join(base, DISPATCH)) if r.get("key") == key), None)
    if reg is None or reg.get("engine") != "codex":
        raise KeyError("key %s is not a Codex registration in %s" % (key, base))
    receipt = json.load(io.open(receipt_file, encoding="utf-8"))
    if not isinstance(receipt, dict) or receipt.get("ok") is not True or not isinstance(receipt.get("result"), dict):
        raise KeyError("receipt %s is not a successful worker-start receipt (`ok: true` with a result)" % receipt_file)
    res = receipt["result"]
    launch = (res.get("launch") or {}).get("effective") if isinstance(res.get("launch"), dict) else None
    if not isinstance(launch, dict) or not isinstance(res.get("dispatchId"), str):
        raise KeyError("receipt %s carries no launch.effective or dispatchId -- not recorded" % receipt_file)
    earlier = [r for r in read_rows(base) if r.get("kind") == "dispatch" and r.get("key") == key
               and isinstance(r.get("launched"), dict) and r["launched"].get("dispatch")]
    if earlier and earlier[-1]["launched"]["dispatch"] != res["dispatchId"]:
        raise KeyError("CONFLICT key %s was recorded for Orca dispatch %s; this receipt is %s -- one key, one worker"
                       % (key, earlier[-1]["launched"]["dispatch"], res["dispatchId"]))
    submit = ((res.get("prompt") or {}).get("submit") or {}) if isinstance(res.get("prompt"), dict) else {}
    started = (submit.get("pastedAt") or 0) / 1000.0 or None
    found = orca_rollout(key, started, home, os.path.abspath(base))
    missing = []
    roll = {}
    if found[0] is None:
        missing.append(found[1])
    else:
        info, why = codex_rollout(found[0], home, 10 ** 6)
        roll = info or {}
        if info is None:
            missing.append(why)
    usage = None
    if roll.get("usage"):
        usage = roll["usage"]
    else:
        missing.append("usage (no rollout usage for the worker)")
    for field in ("model", "effort"):
        if not roll.get(field):
            missing.append("%s observed in the rollout" % field)
    row = {"kind": "dispatch", "at": now(), "key": key, "wave": reg.get("wave"), "agent": reg.get("agent"),
           "task": reg.get("task"), "attempt": reg.get("attempt"), "slot": reg.get("slot"),
           "agent_type": reg.get("agent_type"), "agent_id": found[0], "cell": reg.get("cell"), "engine": "codex",
           "transport": "o", "profile": reg.get("profile"), "configured": reg.get("configured"),
           "launched": {"model": launch.get("model"), "effort": launch.get("effort"),
                        "dispatch": res.get("dispatchId"), "task": res.get("taskId")},
           "model": roll.get("model"), "model_source": "observed:rollout" if roll.get("model") else "missing",
           "effort": roll.get("effort"), "effort_source": "observed:rollout" if roll.get("effort") else "missing",
           "usage": None, "codex_usage": usage, "codex_usage_source": "rollout token_usage_record" if usage else None,
           "turns": roll.get("turns"), "quota": call_quota(roll.get("rate_limits"), roll.get("rate_at")),
           "rollout": roll.get("path"), "missing": missing}
    prior = [r for r in read_rows(base) if r.get("kind") == "dispatch" and r.get("key") == key]
    if prior:
        row["supersedes"] = prior[-1].get("at")
    return row


def readings_row(boundary):
    """Both quota readings at one boundary, each with its state and source -- recorded, never decided on here."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import codex_quota
    import route
    c = route.claude_reading()
    q = codex_quota.read()
    return {"kind": "readings", "at": now(), "boundary": boundary,
            "claude_pct": c.get("percent"), "claude": c, "codex_pct": q.get("percent"), "codex": q}


def lead_line(base, phase):
    """Record the lead's requests of this phase through lead_cost.py; one line, never an error."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import lead_cost
        row, why = lead_cost.record_phase(base, phase)
    except Exception as exc:                                     # noqa: BLE001
        row, why = None, "%s: %s" % (exc.__class__.__name__, exc)
    if row is None:
        return "LEAD-SKIP  %s" % why
    b, r = row["baseline"], row["routing"]
    return "LEAD  %s · %d requests (%d routing) · prompt %s" % (
        phase, b["requests"] + r["requests"], r["requests"], thousands(b["prompt"] + r["prompt"]))


def lead_section(rows):
    """The lead's own requests, per phase -- never added to the agents' totals (Ô ĐA-6, TB 17.1-17.2)."""
    rs = [r for r in rows if r.get("kind") == "lead" and isinstance(r.get("baseline"), dict)]
    if not rs:
        return []
    out = ["", "## The lead's own requests", "",
           "From the session transcript (`lead_cost.py`), subagents excluded, never added to the totals above. "
           "`routing` is a request that handed work to Codex or read its result, and the one after it. [measured]", "",
           "| Phase | Part | Requests | With usage | Prompt tokens | Prompt in requests > 100K | Output |",
           "| ----- | ---- | -------: | ---------: | ------------: | ------------------------: | -----: |"]
    for r in rs:
        for part in ("baseline", "routing"):
            s = r.get(part) or {}
            out.append("| %s | %s | %d | %d | %s | %s | %s |" % (
                r.get("phase") or r.get("at"), part, s.get("requests") or 0, s.get("with_usage") or 0,
                thousands(s.get("prompt") or 0), thousands(s.get("prompt_over_100k") or 0), thousands(s.get("output") or 0)))
    return out


def readings_section(rows):
    rs = [r for r in rows if r.get("kind") == "readings"]
    if not rs:
        return []
    out = ["", "## Quota readings", "",
           "One pair per boundary, as read. A state other than OK has no number behind it.", "",
           "| Boundary | At | Claude | Claude state | Codex | Codex state |",
           "| -------- | -- | -----: | ------------ | ----: | ----------- |"]
    for r in rs:
        c, q = r.get("claude") or {}, r.get("codex") or {}
        pct = lambda v: "%s%%" % v if v is not None else "-"
        out.append("| %s | %s | %s | %s%s | %s | %s%s |" % (
            r.get("boundary"), r.get("at"), pct(r.get("claude_pct")), c.get("state"),
            " (%s)" % c.get("kind") if c.get("kind") else "", pct(r.get("codex_pct")), q.get("state"),
            " (%s min)" % q.get("window_minutes") if q.get("window_minutes") else ""))
    return out


def routing_section(base):
    """Where `route.py plan` sent each task, per engine, how often a Codex call fell back, the readings at the
    first and last decision, and rework per engine -- from route.jsonl and execution.yml."""
    path = os.path.join(base, "route.jsonl")
    rows = read_jsonl(path) if os.path.isfile(path) else []
    routes = {}
    for r in rows:
        if r.get("kind") == "route":
            routes[(r.get("group"), r.get("task"))] = r          # the last plan of a task is what stands
    ran = [r for r in routes.values() if r.get("engine") not in ("hold", "done")]
    falls = [r for r in rows if r.get("kind") == "fallback" and (r.get("decision") or {}).get("engine") == "claude"]
    if not ran and not falls and not any(r.get("kind") == "plan" and r.get("orchestrate") for r in rows):
        return []
    out = ["", "## Routing", "",
           "Where the last plan of each task sent it, by class -- a plan, not a run: what ran is the attempts table",
           "below. Tokens stay in their own tables above, never added across engines.", "",
           "| Engine (planned) | share | spill | pin | cross | Other | Probes | Agent bypassed |",
           "| ------ | ----: | ----: | --: | ----: | ----: | -----: | -------------: |"]
    by = {}
    for r in ran:
        e = by.setdefault(r.get("engine") or "?", {"share": 0, "spill": 0, "pin": 0, "cross": 0, "other": 0,
                                                    "probe": 0, "bypass": 0})
        k = r.get("class") if r.get("class") in ("share", "spill", "pin", "cross") else "other"
        e[k] += 1
        e["probe"] += 1 if r.get("probe") else 0
        e["bypass"] += 1 if r.get("agent_bypassed") else 0
    for eng in sorted(by):
        e = by[eng]
        out.append("| %s | %d | %d | %d | %d | %d | %d | %d |" % (eng, e["share"], e["spill"], e["pin"], e["cross"],
                                                                  e["other"], e["probe"], e["bypass"]))
    decided = sorted((r for r in rows if r.get("kind") == "route"), key=lambda r: r.get("at") or "")
    def pct(r, k):
        return "%s%%" % r[k] if isinstance(r.get(k), (int, float)) else "unknown"
    share = [r for r in ran if r.get("class") == "share"]
    if decided:
        out += ["", "Balance: Claude %s → %s. Codex %s → %s. %d `share` task(s): %d on Codex, %d on Claude; %d fallback(s)."
                % (pct(decided[0], "claude_pct"), pct(decided[-1], "claude_pct"), pct(decided[0], "codex_pct"),
                   pct(decided[-1], "codex_pct"), len(share), sum(1 for r in share if r.get("engine") == "codex"),
                   sum(1 for r in share if r.get("engine") == "claude"), len(falls))]
    else:
        out += ["", "Fallbacks to Claude after a Codex call: %d." % len(falls)]
    modes = []
    # a plan's mode from its marker (8.2.0: every marker carries it, an empty plan and one of finished tasks
    # included), else from its route rows (an older ledger, or a marker written before the field existed)
    marked = {r.get("plan_id") for r in rows if r.get("kind") == "plan" and r.get("orchestrate")}
    # in the order the ledger was written: append order is the plans' own order, `at` has one-second steps
    marks = [r for r in rows if (r.get("kind") == "plan" and r.get("orchestrate")) or (
        r.get("kind") == "route" and (r.get("plan_id") not in marked or not r.get("plan_id")))]
    for r in marks:
        m = "%s (%s)" % (r.get("orchestrate") or "tier", r.get("orchestrate_source") or "before 8.2.0")
        if not modes or modes[-1] != m:
            modes.append(m)
    if modes:
        # a run compared with another only under the same mode (ĐA-10): a change mid-run is said here
        out += ["", "Orchestrate: %s." % " → ".join(modes)]
    per = {}
    try:
        import route
        tasks, _order = route.read_execution(base)
    except Exception:                                            # noqa: BLE001
        tasks = {}
    findings = rework(base)
    for tid, fields in tasks.items():
        atts = [a for a in fields.get("attempts") or [] if isinstance(a, dict)]
        for a in atts:
            p = per.setdefault(a.get("engine") or "claude", {"n": 0, "gate-fail": 0, "guard-violation": 0, "review": 0})
            p["n"] += 1
            if a.get("verdict") in p:
                p[a["verdict"]] += 1
        if atts and (findings.get(tid) or {}).get("review_findings"):
            # A task's review findings are against the diff of its last attempt: that attempt's engine.
            p = per.setdefault(atts[-1].get("engine") or "claude", {"n": 0, "gate-fail": 0, "guard-violation": 0,
                                                                   "review": 0})
            p["review"] += findings[tid]["review_findings"]
    if per:
        out += ["", "Rework by engine, every attempt of `execution.yml` counted (what ran):", "",
                "| Engine | Attempts | Gate FAIL | Guard VIOLATION | Review findings |",
                "| ------ | -------: | --------: | --------------: | --------------: |"]
        for eng in sorted(per):
            p = per[eng]
            out.append("| %s | %d | %d | %d | %d |" % (eng, p["n"], p["gate-fail"], p["guard-violation"], p["review"]))
    return out

REWORK = ("gate_fails", "guard_violations", "review_findings")


def rework(base):
    """{task: {counter: n}} from <base>/execution.yml -- the three per-task counters, read line by line."""
    path = os.path.join(base, "execution.yml")
    out, task = {}, None
    if not os.path.isfile(path):
        return out
    for line in io.open(path, encoding="utf-8", errors="replace"):
        top = re.match(r"^([A-Za-z0-9._-]+):\s*$", line)
        if top:
            task = top.group(1)
            continue
        m = re.match(r"^\s+(%s):\s*(\d+)\s*(#.*)?$" % "|".join(REWORK), line)
        if m and task:
            out.setdefault(task, {})[m.group(1)] = int(m.group(2))
    return out


def compare(bases, labels):
    """Two or more runs side by side, cell by cell: what each spent per task and how often it was reworked.

    It measures and concludes nothing: whether a cell's cheaper run is the better one is
    R19's question -- equal quality first, then the spend on every attempt per task passed --
    and the pass of each task is read from the run's own task state, not guessed here.
    """
    out = ["# Runs compared, cell by cell", "",
           "Every attempt counts: a task's tokens are the sum over all its dispatches, raises included.",
           "Rework comes from each run's `execution.yml`. [measured]", "",
           "| Run | Cell | Profile | Dispatches | Tasks | Attempts | Raised | Prompt tokens | Output | Prompt per task | Gate FAIL | Guard VIOLATION | Review findings |",
           "| --- | ---- | ------: | ---------: | ----: | -------: | -----: | ------------: | -----: | --------------: | --------: | --------------: | --------------: |"]
    for base, label in zip(bases, labels):
        latest, codex = {}, {}
        for r in read_rows(base):
            if r.get("kind") == "dispatch" and r.get("engine") == "codex":
                codex[r.get("key")] = r            # another provider's tokens: counted apart, never in these columns
            elif r.get("kind") == "dispatch":
                latest[(r.get("key"), r.get("agent_id"))] = r
        if codex:
            out.append("| %s | — | — | %d Codex call(s), not in these columns (cost.md, Codex table) | | | | | | | | | |"
                       % (label, len(codex)))
        raised = {r.get("key") for r in read_jsonl(os.path.join(base, DISPATCH)) if r.get("escalated_from")}
        rw = rework(base)
        groups = {}
        for r in latest.values():
            groups.setdefault((r.get("cell") or "?", r.get("profile")), []).append(r)
        for (cell, prof), sub in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]))):
            tasks = sorted({str(r.get("task")) for r in sub if r.get("task") not in (None, "")})
            u = [r.get("usage") or {} for r in sub]
            prompt = sum(x.get("prompt_tokens") or 0 for x in u)
            output = sum(c.get("output", 0) for x in u for tiers in (x.get("components") or {}).values()
                         for c in tiers.values())
            counters = [sum((rw.get(t) or {}).get(k, 0) for t in tasks) for k in REWORK]
            per_task = thousands(prompt // len(tasks)) if tasks and prompt else "-"
            out.append("| %s | `%s` | %s | %d | %d | %d | %d | %s | %s | %s | %d | %d | %d |" % (
                label, cell, prof if prof is not None else "-", len(sub), len(tasks),
                len({(r.get("task"), r.get("attempt")) for r in sub}), sum(1 for r in sub if r.get("key") in raised),
                thousands(prompt), thousands(output), per_task, counters[0], counters[1], counters[2]))
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="cost_log.py",
        description="Record and render what a run cost.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""subcommands and their flags
  wave    --base --wave --row [--readings] [--lead]
                                         one call per wave; this is the hot path
  append  --base --wave --agent --toolset --tokens-in --tokens-out
          --tokens-total --tool-calls --seconds --usage-json --note
  correct --base --reason                append a correction, never edit a row
  render  --base                         rewrite cost.md from cost.jsonl
  total   --base                         print the one-line running total
  compare --base A --base B [--label ..] two runs side by side, cell by cell (A/B)
  codex   --base --key --stream [--exit]  record one codex exec call from its rollout
  orca    --base --key --receipt         record one Orca Codex worker from its receipt and rollout
  readings --base --boundary [--lead]     both quota readings at a boundary (wave --readings does
                                         the same inside the one per-phase call)

--row is agent,toolset,tokens_in,tokens_out,tool_calls,seconds[,note]
with an empty field meaning the agent did not report that number.""")
    sub = ap.add_subparsers(dest="cmd")

    a = sub.add_parser("append", help="record one agent's usage")
    a.add_argument("--base", required=True, help="the run directory, <dir>/<base>/")
    a.add_argument("--wave", required=True, help="wave label, e.g. 1")
    a.add_argument("--agent", required=True, help="the agent name that was dispatched")
    a.add_argument("--toolset", choices=sorted(KNOWN_SETS), default=None,
                   help="A, B or C -- only for the derived base floor")
    a.add_argument("--tokens-in", type=int, default=None)
    a.add_argument("--tokens-out", type=int, default=None)
    a.add_argument("--tokens-total", type=int, default=None)
    a.add_argument("--tool-calls", type=int, default=None)
    a.add_argument("--seconds", type=int, default=None)
    a.add_argument("--usage-json", default=None,
                   help="the harness usage object, stored verbatim")
    a.add_argument("--note", default=None)

    w = sub.add_parser("wave", help="record a whole wave in one call (the hot path)")
    w.add_argument("--base", required=True, help="the run directory, <dir>/<base>/")
    w.add_argument("--wave", required=True, help="wave label, e.g. 1")
    w.add_argument("--readings", action="store_true",
                   help="also record both quota readings at this boundary (claude_pct, codex_pct)")
    w.add_argument("--lead", action="store_true",
                   help="also record the lead's own requests since the run's last lead row (lead_cost.py)")
    w.add_argument("--row", action="append", default=[], required=True,
                   help="agent,toolset,tokens_in,tokens_out,tool_calls,seconds[,note]"
                        " -- empty field means not reported")

    c = sub.add_parser("correct", help="append a correction, never edit a row")
    c.add_argument("--base", required=True)
    c.add_argument("--reason", required=True)

    cp = sub.add_parser("compare", help="two or more runs side by side, cell by cell (an A/B trial)")
    cp.add_argument("--base", action="append", required=True, help="a run directory; repeat for each run")
    cp.add_argument("--label", action="append", default=[], help="a name per --base, in the same order")

    rd = sub.add_parser("readings", help="record both quota readings at a boundary that dispatched no agent")
    rd.add_argument("--base", required=True)
    rd.add_argument("--boundary", required=True, help="the step or wave this reading closes")
    rd.add_argument("--lead", action="store_true",
                    help="also record the lead's own requests since the run's last lead row (lead_cost.py)")

    cx = sub.add_parser("codex", help="record one codex exec call (engine codex, transport x) from its rollout")
    cx.add_argument("--base", required=True, help="the run directory the call was registered in")
    cx.add_argument("--key", required=True, help="the key dispatch_log.py --engine codex registered")
    cx.add_argument("--stream", required=True, help="the file holding the call's --json stdout")
    cx.add_argument("--exit", type=int, default=None, help="the call's exit status")
    cx.add_argument("--home", default=None, help="the Codex home; default $CODEX_HOME, else ~/.codex")

    ox = sub.add_parser("orca", help="record one Orca Codex worker (engine codex, transport o) from its receipt and rollout")
    ox.add_argument("--base", required=True)
    ox.add_argument("--key", required=True, help="the key dispatch_log.py --engine codex registered")
    ox.add_argument("--receipt", required=True, help="the worker-start --json --full receipt, saved to a file")
    ox.add_argument("--home", default=None, help="the Codex home; default $CODEX_HOME, else ~/.codex")

    for name in ("render", "total"):
        s = sub.add_parser(name, help="rewrite cost.md" if name == "render"
                           else "print the one-line running total")
        s.add_argument("--base", required=True)

    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help()
        return 1
    if args.cmd == "readings":
        row = readings_row(args.boundary)
        append_row(args.base, row)
        if args.lead:
            print(lead_line(args.base, args.boundary))
        render(args.base)
        print("READINGS  %s · claude %s · codex %s" % (args.boundary, row["claude_pct"], row["codex_pct"]))
        return 0
    if args.cmd == "codex":
        try:
            row = codex_row(args.base, args.key, args.stream, args.home, args.exit)
        except (KeyError, OSError) as exc:
            print("CODEX-REJECTED  %s" % exc)
            return 2
        append_row(args.base, row)
        render(args.base)
        print("CODEX  %s · %s · %s · %s tokens%s" % (row["cell"], row["model"], row["effort"],
              (row.get("codex_usage") or {}).get("total_tokens", "missing"),
              " -- missing: %s" % "; ".join(row["missing"]) if row["missing"] else ""))
        return 0
    if args.cmd == "orca":
        try:
            row = orca_row(args.base, args.key, args.receipt, args.home)
        except (KeyError, OSError, ValueError) as exc:
            print("ORCA-REJECTED  %s" % exc)
            return 2
        append_row(args.base, row)
        render(args.base)
        print("ORCA  %s · launched %s · %s, observed %s · %s%s" % (
            row["cell"], row["launched"]["model"], row["launched"]["effort"], row["model"], row["effort"],
            " -- missing: %s" % "; ".join(row["missing"]) if row["missing"] else ""))
        return 0
    if args.cmd == "compare":
        for b in args.base:
            if os.path.isdir(b):
                ingest(b)
        labels = args.label + [os.path.basename(os.path.normpath(b)) for b in args.base[len(args.label):]]
        sys.stdout.write(compare(args.base, labels))
        return 0
    if args.cmd in ("wave", "append", "render") and os.path.isdir(args.base):
        ingest(args.base)

    if args.cmd == "wave":
        stamp = now()
        for raw in args.row:
            parts = [f.strip() for f in raw.split(",")]
            parts += [""] * (7 - len(parts))
            agent, toolset = parts[0], (parts[1] or None)
            if not agent:
                print("ROW-REJECTED  no agent name: %r" % raw)
                return 2
            if toolset and toolset not in KNOWN_SETS:
                print("ROW-REJECTED  unknown tool set %r in %r" % (toolset, raw))
                return 2
            def maybe(v):
                if v == "":
                    return None
                try:
                    return int(v)
                except ValueError:
                    return None
            model, source = model_for(agent, args.base, args.wave)
            append_row(args.base, {
                "kind": "agent", "at": stamp, "wave": args.wave, "agent": agent,
                "model": model, "model_source": source,
                "toolset": toolset, "tokens_in": maybe(parts[2]),
                "tokens_out": maybe(parts[3]), "tokens_total": None,
                "tool_calls": maybe(parts[4]), "seconds": maybe(parts[5]),
                "usage": None, "note": parts[6] or None})
        if args.readings:
            append_row(args.base, readings_row(args.wave))
        if args.lead:
            print(lead_line(args.base, args.wave))
        render(args.base)
        print(one_line(args.base))
        return 0

    if args.cmd == "append":
        usage = None
        if args.usage_json:
            try:
                usage = json.loads(args.usage_json)
            except ValueError:
                usage = {"unparsed": args.usage_json[:500]}
        model, source = model_for(args.agent, args.base, args.wave)
        append_row(args.base, {
            "kind": "agent", "at": now(), "wave": args.wave, "agent": args.agent,
            "model": model, "model_source": source,
            "toolset": args.toolset, "tokens_in": args.tokens_in,
            "tokens_out": args.tokens_out, "tokens_total": args.tokens_total,
            "tool_calls": args.tool_calls, "seconds": args.seconds,
            "usage": usage, "note": args.note})
        render(args.base)
        print(one_line(args.base))
        return 0

    if args.cmd == "correct":
        append_row(args.base, {"kind": "correction", "at": now(),
                               "reason": args.reason})
        render(args.base)
        return 0

    if args.cmd == "render":
        print(render(args.base))
        return 0

    print(one_line(args.base))
    return 0


if __name__ == "__main__":
    sys.exit(main())
