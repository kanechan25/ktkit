#!/usr/bin/env python3
"""The Codex quota is read from the newest rollout, and a missing number is never invented.

  Q1  no rollout, or a home that does not exist -> SKIP with the reason
  Q2  one window (secondary null) -> its used_percent, window and reset
  Q3  two windows -> the higher used_percent, and that window's length
  Q4  rate_limit_reached_type is reported when set
  Q5  a window whose reset has passed -> STALE, percent null, the number kept as history (last_percent)
  Q6  a rollout without token_count, or with unreadable lines only -> SKIP
  Q7  the newest rollout by modification time is the one read; its last token_count wins
  Q8  --json prints one object; the plain line names the state
  Q11 only an event_msg envelope; at the reset second it is history; a long line after the event
  Q12 the newest quota event by timestamp across rollouts; a reached limit without a number stays reached
  Q10 a live window beats a reset one; an older rollout is read when the newest has no reading; wrong types never OK
  Q9  `cost_log.py readings` records both readings at a boundary (no Claude login reachable here: SKIP, no number)
      and cost.md shows them, a state with no number as `-`

Run:  python3 skills/chain/tests/test_codex_quota.py
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import codex_quota  # noqa: E402

SCRIPT = os.path.join(ROOT, "scripts", "codex_quota.py")
COST = os.path.join(ROOT, "scripts", "cost_log.py")
FUTURE = 4102444800            # 2100-01-01
failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def token_count(primary, secondary=None, reached=None):
    return json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {}, "rate_limits": {
        "primary": primary, "secondary": secondary, "rate_limit_reached_type": reached}}}) + "\n"


def rollout(home, name, lines, mtime=None):
    day = os.path.join(home, "sessions", "2026", "12", "06")
    os.makedirs(day, exist_ok=True)
    path = os.path.join(day, "rollout-2026-12-06T10-00-00-%s.jsonl" % name)
    io.open(path, "w").write("".join(lines))
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def main():
    tmp = tempfile.mkdtemp(prefix="codex-quota-")
    try:
        r = codex_quota.read(os.path.join(tmp, "absent"))
        check("Q1 a home that does not exist is SKIP", r["state"] == "SKIP" and r["percent"] is None and r["reason"], r)
        empty = os.path.join(tmp, "empty")
        os.makedirs(os.path.join(empty, "sessions"))
        check("Q1 no rollout is SKIP", codex_quota.read(empty)["state"] == "SKIP")

        h2 = os.path.join(tmp, "one")
        rollout(h2, "a", [token_count({"used_percent": 4.0, "window_minutes": 10080, "resets_at": FUTURE})])
        r = codex_quota.read(h2)
        check("Q2 one window", r["state"] == "OK" and r["percent"] == 4.0 and r["window"] == "primary"
              and r["window_minutes"] == 10080 and r["resets_at"] == FUTURE, r)

        h3 = os.path.join(tmp, "two")
        rollout(h3, "a", [token_count({"used_percent": 1.0, "window_minutes": 300, "resets_at": FUTURE},
                                      {"used_percent": 37.5, "window_minutes": 10080, "resets_at": FUTURE})])
        r = codex_quota.read(h3)
        check("Q3 two windows: the higher one", r["percent"] == 37.5 and r["window"] == "secondary"
              and r["window_minutes"] == 10080, r)

        h4 = os.path.join(tmp, "reached")
        rollout(h4, "a", [token_count({"used_percent": 100.0, "window_minutes": 300, "resets_at": FUTURE},
                                      reached="primary")])
        check("Q4 a reached limit is reported", codex_quota.read(h4)["reached"] == "primary")

        h5 = os.path.join(tmp, "stale")
        rollout(h5, "a", [token_count({"used_percent": 80.0, "window_minutes": 300, "resets_at": 1000})])
        r = codex_quota.read(h5)
        check("Q5 a window already reset is STALE, no current number, the old one kept as history",
              r["state"] == "STALE" and r["percent"] is None and r["last_percent"] == 80.0 and r["reason"], r)

        h6 = os.path.join(tmp, "notoken")
        rollout(h6, "a", [json.dumps({"type": "turn_context", "payload": {"model": "gpt-6.2-sol"}}) + "\n", "not json\n"])
        check("Q6 no token_count is SKIP", codex_quota.read(h6)["state"] == "SKIP")
        h6b = os.path.join(tmp, "nowin")
        rollout(h6b, "a", [token_count(None)])
        check("Q6 rate_limits without a window is SKIP", codex_quota.read(h6b)["state"] == "SKIP")

        h7 = os.path.join(tmp, "newest")
        now = time.time()
        rollout(h7, "old", [token_count({"used_percent": 90.0, "window_minutes": 300, "resets_at": FUTURE})], now - 3600)
        rollout(h7, "new", [token_count({"used_percent": 10.0, "window_minutes": 300, "resets_at": FUTURE}),
                            token_count({"used_percent": 12.0, "window_minutes": 300, "resets_at": FUTURE})], now)
        r = codex_quota.read(h7)
        check("Q7 the newest rollout's last token_count", r["percent"] == 12.0 and r["source"].endswith("-new.jsonl"), r)

        env = {k: v for k, v in os.environ.items() if k != "CODEX_HOME"}
        p = subprocess.run([sys.executable, SCRIPT, "--json", "--home", h2], capture_output=True, text=True, env=env)
        check("Q8 --json prints one object", p.returncode == 0 and json.loads(p.stdout)["percent"] == 4.0, p.stdout)
        p = subprocess.run([sys.executable, SCRIPT, "--home", h5], capture_output=True, text=True, env=env)
        check("Q8 the plain line names the state", p.stdout.startswith("STALE  codex quota unknown now") and "last 80.0%" in p.stdout, p.stdout)

        import cost_log
        row = {"kind": "readings", "boundary": "03", "at": "t", "claude_pct": None,
               "claude": {"state": "SKIP", "reason": "quota.py status SKIP"}, "codex_pct": 4.0,
               "codex": {"state": "OK", "window_minutes": 10080}}
        md = "\n".join(cost_log.readings_section([row]))
        check("Q9 cost.md shows both readings, a state with no number as -",
              "## Quota readings" in md and "| 03 | t | - | SKIP | 4.0% | OK (10080 min) |" in md, md)
        base = os.path.join(tmp, "run")
        os.makedirs(base)
        p = subprocess.run([sys.executable, COST, "readings", "--base", base, "--boundary", "05"],
                           capture_output=True, text=True, timeout=60,
                           env=dict(env, CODEX_HOME=h2, CLAUDE_CONFIG_DIR=os.path.join(tmp, "noauth"),
                                    CLAUDE_SECURESTORAGE_CONFIG_DIR=os.path.join(tmp, "noauth"),
                                    KTKIT_QUOTA_CACHE=os.path.join(tmp, "nocache.json"),
                                    CLAUDE_CODE_OAUTH_TOKEN="", ANTHROPIC_OAUTH_TOKEN=""))
        rows = [json.loads(l) for l in io.open(os.path.join(base, "cost.jsonl"))] if os.path.isfile(os.path.join(base, "cost.jsonl")) else []
        check("Q9 `cost_log.py readings` records the pair with each state",
              p.returncode == 0 and rows and rows[-1]["kind"] == "readings" and rows[-1]["codex_pct"] == 4.0
              and rows[-1]["claude"].get("state") == "SKIP" and rows[-1]["claude_pct"] is None, (p.stdout, p.stderr[-300:], rows[-1:]))
        # Q10 -- a live window beats a reset one; an unfinished newest rollout falls back to an older one
        root10 = os.path.join(tmp, "q10")
        d10 = os.path.join(root10, "sessions", "2026", "12", "06")
        os.makedirs(d10)
        future = 4102444800
        old_f = os.path.join(d10, "rollout-old.jsonl")
        io.open(old_f, "w").write(json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
            "primary": {"used_percent": 90.0, "window_minutes": 300, "resets_at": 1000},
            "secondary": {"used_percent": 30.0, "window_minutes": 10080, "resets_at": future}}}}) + "\n")
        new_f = os.path.join(d10, "rollout-new.jsonl")
        io.open(new_f, "w").write(json.dumps({"type": "session_meta", "payload": {}}) + "\n")
        os.utime(old_f, (1, 1))
        r10 = codex_quota.read(root10)
        check("Q10 a live window beats a reset one, and an unfinished newest rollout falls back to an older one",
              r10["state"] == "OK" and r10["percent"] == 30.0 and r10["window"] == "secondary" and r10["source"] == old_f, r10)
        io.open(old_f, "w").write(json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
            "primary": {"used_percent": "high", "resets_at": "soon"}}}}) + "\n")
        r11 = codex_quota.read(root10)
        check("Q10 values of the wrong type never give OK", r11["state"] == "SKIP", r11)
        # Q11 -- the envelope, the reset second, a long line after the event
        root11 = os.path.join(tmp, "q11")
        d11 = os.path.join(root11, "sessions", "2026", "12", "06")
        os.makedirs(d11)
        f11 = os.path.join(d11, "rollout-a.jsonl")
        tc = {"type": "token_count", "rate_limits": {"primary": {"used_percent": 91.0, "window_minutes": 300,
                                                                 "resets_at": 2000}}}
        io.open(f11, "w").write(json.dumps({"type": "other", "payload": tc}) + "\n")
        check("Q11 a token_count outside an event_msg envelope is not a reading", codex_quota.read(root11, now=1000)["state"] == "SKIP")
        io.open(f11, "w").write(json.dumps({"type": "event_msg", "payload": tc}) + "\n")
        check("Q11 at the reset second the window is history", codex_quota.read(root11, now=2000)["state"] == "STALE")
        with io.open(f11, "a") as fh:
            fh.write(json.dumps({"type": "response_item", "payload": {"text": "x" * (3 * 1024 * 1024)}}) + "\n")
        check("Q11 a line longer than the first window does not hide the reading",
              codex_quota.read(root11, now=1000)["percent"] == 91.0)

        # Q12 -- the newest event by its own timestamp, whatever file was touched last; a reached limit
        # with no live number is still reached
        root12 = os.path.join(tmp, "q12")
        d12 = os.path.join(root12, "sessions", "2026", "12", "06")
        os.makedirs(d12)
        def ev(ts, pct, reached=None, window=True):
            rl = {"rate_limit_reached_type": reached}
            if window:
                rl["primary"] = {"used_percent": pct, "window_minutes": 10080, "resets_at": 4102444800}
            return json.dumps({"timestamp": ts, "type": "event_msg",
                               "payload": {"type": "token_count", "rate_limits": rl}}) + "\n"
        newer = os.path.join(d12, "rollout-new.jsonl")
        older = os.path.join(d12, "rollout-old.jsonl")
        io.open(newer, "w").write(ev("2026-12-07T10:00:00.000Z", 98.0))
        io.open(older, "w").write(ev("2026-12-07T09:00:00.000Z", 12.0))
        os.utime(newer, (1, 1))                       # the file with the older event was touched last
        r12 = codex_quota.read(root12, now=1000)
        check("Q12 the newest event wins by its timestamp, not by file mtime", r12["percent"] == 98.0, r12)
        io.open(newer, "w").write(ev("2026-12-07T10:00:00.000Z", None, reached="secondary", window=False))
        os.utime(newer, (1, 1))
        r12b = codex_quota.read(root12, now=1000)
        check("Q12 a reached limit with no window number stays reached",
              r12b.get("reached") == "secondary" and r12b["state"] == "OK", r12b)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
