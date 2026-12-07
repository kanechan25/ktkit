#!/usr/bin/env python3
"""One verdict at every step boundary: keep going, or stop while the work is safe.

A run of `spec-recon` spent 15.2M tokens across 34 agents, hit the session limit
in the middle of its final wave, and produced no verdict at all. Nothing in the
skill could have seen it coming, because nothing measured anything until it was
over.

This is the thing that measures. It is called at every step boundary and answers
`GO` or `STOP`, from three inputs and no predictions:

    tokens spent   sum of `cost.jsonl` -- what each agent reported [measured]
    step cost      the last step's own tokens, and its own percent [measured]
    window         the percentage the usage endpoint reports        [measured]

The decision is arithmetic on those three:

    spent + last_step * SAFETY > budget          -> STOP (the ceiling)
    window_headroom < last_step_pct * SAFETY     -> STOP (the session)

⭐ **Nothing here forecasts.** An earlier design converted quota percent into
tokens so it could predict whether a run would fit, which required a calibration
that is only valid for one account and one tier -- and signing in with a
different account moved the window from 94% used to 6% mid-investigation. What
the last step actually cost is the only estimate the next step needs, and it is
an observation.

    budget.py --base <dir> --budget 4000000 [--step <name>] [--quota-gate 80]

Exit codes are the interface:

    0   GO      there is room for another step of the size of the last one
    1   STOP    there is not; the reason and the resume command are printed
    2   the arguments or the run directory do not make sense

`SAFETY` is the one tunable, and it is a margin rather than a model: a step may
cost more than the one before it, so the check asks for that much again plus
half. Set it lower and a run dies inside a step; set it higher and it stops with
budget unspent.

The estimate is **the last step that actually cost something**, not literally the
last row. Called twice at the same spend -- a retry, a boundary checked again --
the difference is zero, and a zero would switch the lookahead off while still
printing GO. That failed silently in the first version of this, and silence is
the failure mode the whole file exists to remove.

⭐ **A ceiling the window cannot reach is rejected outright.** Once the run knows
its own rate it also knows what the remaining window allows, and a `--budget`
above that figure is not a ceiling at all -- the run would die on the window long
before reaching it, which is the original failure. So it stops with
`BUDGET-UNREACHABLE` and prints the number that *is* reachable, for the user to
pass back.

⚠️ That number is **computed every time and never constant**. It is
`spent + headroom x rate`, and both terms move: at 84% headroom this corpus
allowed ~14.5M, at 20% headroom the same rate allows ~4.8M, and a lighter corpus
at the same headroom allows ~35M. Writing any of those down as a limit would
permit a run that cannot finish, and refuse one that could.

⭐ **Raising the ceiling is the point of `--budget`, and it is measured against
this run.** Once a step has reported both tokens and a window percentage, the
run knows its own rate -- tokens per percent of window, for this account, this
tier, this corpus -- and can say whether a larger ceiling is reachable before it
is spent. That rate is **never stored** and never carried between runs: it is two
observations from the run in front of you, and it stops being true the moment
either changes.

`--window-advisory` is for `/ktkit:chain`, and only for it. There the window is
guarded by `window_watch.py`, which measures every session and weekly window
and calls a wind-down at a threshold, so a forecast here would only stop a run
that still has room. With the flag, the ceiling is a hard cap -- `STOP` once
spent reaches `--budget`, not once a step like the last one *might* pass it --
and the lookahead, `BUDGET-UNREACHABLE` and `--quota-gate` are printed as notes.
`spec-recon` does not pass it and keeps every rule above.

Stdlib only, Python 3.9.
"""
import argparse
import io
import json
import os
import subprocess
import sys
import time

SAFETY = 1.5
# `scripts/` sits directly under the plugin root. `${CLAUDE_PLUGIN_ROOT}` wins
# when set, because a plugin can be installed anywhere -- and this walked up four
# levels when the file lived under `skills/spec-recon/scripts/`, which is exactly
# the kind of breakage the move was made to prevent.
PLUGIN_ROOT = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))
QUOTA = os.path.join(PLUGIN_ROOT, "scripts", "quota.py")
LEDGER = "budget.jsonl"


def codex_tokens(base):
    """Tokens of the Codex calls recorded in cost.jsonl (`kind: dispatch`, `engine: codex`), the latest row
    per key -- a superseding row replaces, never adds."""
    p = os.path.join(base, "cost.jsonl")
    latest = {}
    if not os.path.isfile(p):
        return 0
    for line in io.open(p, encoding="utf-8", errors="replace"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("kind") == "dispatch" and d.get("engine") == "codex":
            latest[d.get("key")] = d
    total = 0
    for d in latest.values():
        u = d.get("codex_usage") if isinstance(d.get("codex_usage"), dict) else {}
        if isinstance(u.get("total_tokens"), int):
            total += u["total_tokens"]
    return total


def read_cost(base):
    """(total_tokens, agents, reported, missing) from cost.jsonl -- the Claude agents' rows. The Codex calls
    are added by the caller from `codex_tokens`, labelled apart."""
    p = os.path.join(base, "cost.jsonl")
    total = agents = reported = missing = 0
    if not os.path.isfile(p):
        return 0, 0, 0, 0
    for line in io.open(p, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("kind") != "agent":
            continue
        agents += 1
        tt = d.get("tokens_total")
        if tt is None:
            ti, to = d.get("tokens_in"), d.get("tokens_out")
            tt = (ti or 0) + (to or 0) if (ti is not None or to is not None) else None
        if tt is None:
            missing += 1
        else:
            reported += 1
            total += tt
    return total, agents, reported, missing


def quota_percent(gate=None):
    """(percent, headroom, resets_in_min, note). Unreachable is not exhausted."""
    if not os.path.isfile(QUOTA):
        return None, None, None, "quota.py not found at %s" % QUOTA
    try:
        out = subprocess.check_output([sys.executable, QUOTA, "--json"],
                                      stderr=subprocess.STDOUT, timeout=30)
        d = json.loads(out.decode("utf-8"))
    except Exception as e:                                     # noqa: BLE001
        return None, None, None, "quota unreadable (%s)" % type(e).__name__
    # `STALE` is an answer, `SKIP` is not. A stale payload is the last figure the
    # endpoint gave before it refused, and quota.py only serves one whose windows
    # have not reset yet -- so it is a **lower bound** on current use, which is
    # the safe direction for a gate that stops when use is high. It is carried
    # through with its age attached rather than discarded, because discarding it
    # would turn a throttled endpoint into an unguarded run.
    status = d.get("status")
    if status not in ("OK", "STALE"):
        return None, None, None, "quota not-checked: %s" % d.get("reason", "?")
    sess = d.get("session") or {}
    pct = sess.get("percent")
    if pct is None:
        return None, None, None, "quota returned no session window"
    note = None
    if status == "STALE":
        note = ("quota figure is stale (%.0fs old, endpoint refused) -- a lower "
                "bound, not the current number" % (d.get("age_seconds") or 0.0))
    return float(pct), 100.0 - float(pct), sess.get("minutes"), note


def ledger(base):
    p = os.path.join(base, LEDGER)
    if not os.path.isfile(p):
        return []
    rows = []
    for line in io.open(p, encoding="utf-8", errors="replace"):
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def append(base, row):
    if not os.path.isdir(base):
        os.makedirs(base)
    with io.open(os.path.join(base, LEDGER), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def last_step(rows):
    """What the previous boundary observed, so a delta can be taken."""
    return rows[-1] if rows else None


def last_real_step(rows):
    """The most recent step that actually cost tokens.

    Called twice at the same spend, the difference is zero -- and a zero need
    would turn the lookahead off while still printing GO. The last step that cost
    something is still a measurement, and it is the honest stand-in.
    """
    for r in reversed(rows):
        if (r.get("step_tokens") or 0) > 0:
            return r
    return None


def rate(rows):
    """(tokens_per_percent, from_step) measured in THIS run, or (None, None).

    Two observations from the run in front of you -- never stored, never carried
    between runs, because the ratio depends on the account, the tier and what the
    agents are reading.
    """
    best = None
    for r in rows:
        tk, pc = r.get("step_tokens") or 0, r.get("step_percent") or 0
        if tk > 0 and pc > 0:
            best = (tk / pc, r.get("step"))
    return best if best else (None, None)


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="budget.py",
        description="Decide at a step boundary whether another step fits.")
    ap.add_argument("--base", required=True, help="the run directory, <dir>/<base>/")
    ap.add_argument("--budget", type=int, required=True,
                    help="hard ceiling in tokens for this run")
    ap.add_argument("--step", default="?", help="name of the step just finished")
    ap.add_argument("--quota-gate", type=float, default=None, metavar="PCT",
                    help="also stop when the session window is at or above PCT")
    ap.add_argument("--safety", type=float, default=SAFETY,
                    help="margin on the last step's cost (default %.1f)" % SAFETY)
    ap.add_argument("--window-advisory", action="store_true",
                    help="chain: stop only on the spent ceiling; window and "
                         "lookahead reasons become notes")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if a.budget <= 0:
        print("BAD-BUDGET  --budget must be positive")
        return 2

    spent, agents, reported, missing = read_cost(a.base)
    # The run's ceiling covers every measured token, Codex calls included (counted once, shown apart).
    codex = codex_tokens(a.base)
    spent += codex
    pct, headroom, resets, note = quota_percent()
    rows = ledger(a.base)
    prev = last_step(rows)

    step_tokens = spent - (prev.get("spent", 0) if prev else 0)
    # A boundary checked twice sees no difference; fall back to the last step
    # that did cost something rather than losing the lookahead entirely.
    estimate = step_tokens
    stale = None
    if estimate <= 0:
        fallback = last_real_step(rows)
        if fallback:
            estimate = fallback.get("step_tokens") or 0
            stale = fallback.get("step")
    step_pct = (pct - prev["percent"]) if (prev and prev.get("percent") is not None
                                          and pct is not None) else None

    append(a.base, {"at": time.time(), "step": a.step, "spent": spent,
                    "agents": agents, "percent": pct,
                    "step_tokens": step_tokens, "step_percent": step_pct})

    need = max(estimate, 0) * a.safety
    remaining = a.budget - spent
    reasons = []
    if remaining <= 0:
        reasons.append("the ceiling is spent: %s of %s tokens"
                       % (format(spent, ","), format(a.budget, ",")))
    elif need and remaining < need:
        which = ("a step like `%s`" % stale) if stale else "a step like the last one"
        reasons.append("%s tokens left, and %s needs %s (%s x %.1f)"
                       % (format(int(remaining), ","), which, format(int(need), ","),
                          format(int(estimate), ","), a.safety))
    per_pct, from_step = rate(rows + [{"step_tokens": step_tokens,
                                       "step_percent": step_pct,
                                       "step": a.step}])
    affordable = None
    if per_pct and headroom is not None:
        affordable = spent + headroom * per_pct
    unreachable = bool(affordable and a.budget > affordable)
    if unreachable:
        reasons.append("the %s ceiling is unreachable: this window allows about "
                       "%s in total, at this run's own rate of %s per 1%%"
                       % (format(a.budget, ","), format(int(affordable), ","),
                          format(int(per_pct), ",")))
    if a.quota_gate is not None and pct is not None and pct >= a.quota_gate:
        reasons.append("session window at %.0f%% (gate %.0f%%)" % (pct, a.quota_gate))
    if step_pct and headroom is not None and headroom < step_pct * a.safety:
        reasons.append("%.0f%% of the window left, and a step like the last one "
                       "took %.0f%%" % (headroom, step_pct))

    notes = []
    if a.window_advisory:
        # Only the measured ceiling stops; every forecast is reported, not obeyed.
        hard = [r for r in reasons if r.startswith("the ceiling is spent")]
        notes = [r for r in reasons if r not in hard]
        reasons = hard

    verdict = "STOP" if reasons else "GO"     # set after every reason is known
    out = {"verdict": verdict, "budget_unreachable": unreachable, "step": a.step, "spent": spent, "budget": a.budget,
           "remaining": max(int(remaining), 0), "agents": agents,
           "agents_missing_usage": missing, "step_tokens": int(step_tokens),
           "estimate_used": int(estimate), "estimate_from": stale,
           "codex_tokens": codex, "window_percent": pct, "window_headroom": headroom,
           "tokens_per_window_percent": int(per_pct) if per_pct else None,
           "rate_from_step": from_step,
           "window_allows_about": int(affordable) if affordable else None,
           "resets_in_minutes": resets, "quota_note": note, "reasons": reasons,
           "notes": notes}

    if a.json:
        print(json.dumps(out, indent=2))
    else:
        n = lambda v: format(int(v), ",")
        bar = ""
        if a.budget:
            f = min(int(20.0 * spent / a.budget), 20)
            bar = "  [%s%s]" % ("#" * f, "." * (20 - f))
        print("%s  after %s" % (verdict, a.step))
        print("  budget   %s / %s tokens%s   [measured: cost.jsonl, %d agents%s]"
              % (n(spent), n(a.budget), bar, agents, ", Codex %s" % n(codex) if codex else ""))
        if step_tokens:
            print("  last step %s tokens%s"
                  % (n(step_tokens),
                     ("  (%.1f%% of the window)" % step_pct) if step_pct else ""))
        if pct is not None:
            print("  window   %.0f%% used · %.0f%% left%s"
                  % (pct, headroom,
                     (" · resets in %.0f min" % resets) if resets else ""))
        elif note:
            print("  window   %s   <- not a stop; the run continues and says so" % note)
        if stale:
            print("  (no spend since the last check; the lookahead uses `%s`, "
                  "the last step that cost anything)" % stale)
        if affordable:
            verb = "allows" if not unreachable else "⛔ allows only"
            print("  window %s about %s tokens in total, at this run's own rate "
                  "of %s per 1%%  [measured here, not stored]"
                  % (verb, n(affordable), n(per_pct)))
        if missing:
            print("  ⚠️ %d agent(s) reported no usage: the spend above is a floor" % missing)
        for r in reasons:
            print("  ⛔ %s" % r)
        for r in notes:
            print("  ℹ️ %s   <- a note, not a stop (--window-advisory)" % r)
        if unreachable and not a.window_advisory:
            print("")
            print("  BUDGET-UNREACHABLE. Re-run with a ceiling this window can hold:")
            print("      --budget %d" % int(affordable))
            print("  Or wait for the reset%s and keep the ceiling you wanted."
                  % ((" in %.0f min" % resets) if resets else ""))
            print("  ⚠️ That figure is computed now, not fixed: it is what has been")
            print("     spent plus the remaining window at this run's measured rate,")
            print("     so it moves as the window empties and differs per corpus.")
        if verdict == "STOP":
            print("")
            print("  Everything finished so far is on disk. Nothing in flight is lost.")
            if resets:
                print("  The window resets in %.0f minutes." % resets)
            if a.window_advisory:
                print("  Resume:  /ktkit:chain <input> --resume --budget <new>")
            else:
                print("  Resume:  ktkit:spec-recon --resume %s --budget <new>" % a.base)
    return 1 if verdict == "STOP" else 0


if __name__ == "__main__":
    sys.exit(main())
