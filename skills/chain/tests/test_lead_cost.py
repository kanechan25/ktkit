#!/usr/bin/env python3
"""The lead's own turns, read from the session transcript (G17, measure only).

  LC1  one request written as several entries is counted once, with its usage
  LC2  a sidechain entry is not the lead's
  LC3  a request that runs route.py / codex exec, and the one after it, are `routing`; the rest is baseline
  LC4  --since / --until cut a run's window out of the session
  LC5  `record` appends one `kind: lead` row to the run's cost.jsonl
  LC6  a session id is found by name under the projects folder; none found is SKIP, exit 1
  LC8  the run's start bounds the first row; ids, not seconds, are the cursor; odd lines skipped; offsets compared
  LC7  `cost_log.py wave --lead` records one lead row per phase, each after the last counted, shown in cost.md

Run:  python3 skills/chain/tests/test_lead_cost.py
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SCRIPT = os.path.join(ROOT, "scripts", "lead_cost.py")
failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def entry(mid, at, blocks, usage=None, side=False):
    m = {"id": mid, "model": "claude-opus-5-5", "content": blocks}
    if usage:
        m["usage"] = usage
    return json.dumps({"type": "assistant", "isSidechain": side, "timestamp": at, "message": m})


def bash(cmd):
    return {"type": "tool_use", "name": "Bash", "id": "t", "input": {"command": cmd}}


def u(prompt_read, out):
    return {"input_tokens": 10, "cache_read_input_tokens": prompt_read, "cache_creation_input_tokens": 0,
            "output_tokens": out}


def run(*args, **env):
    e = dict(os.environ)
    e.pop("CLAUDE_CODE_SESSION_ID", None)
    e.update(env)
    p = subprocess.run([sys.executable, SCRIPT] + list(args), capture_output=True, text=True, env=e,
                       stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="lead-cost-"))
    try:
        proj = os.path.join(tmp, "config", "projects", "-x-repo")
        os.makedirs(proj)
        path = os.path.join(proj, "s-1.jsonl")
        lines = [
            json.dumps({"type": "user", "timestamp": "2026-12-06T09:59:00Z"}),
            entry("m1", "2026-12-06T10:00:00Z", [{"type": "text", "text": "x"}], u(1000, 5)),
            entry("m1", "2026-12-06T10:00:00Z", [bash("ls")], u(1000, 5)),
            entry("m2", "2026-12-06T10:01:00Z", [bash('python3 "/p/scripts/route.py" plan --base b --group g1')], u(150000, 7)),
            entry("m3", "2026-12-06T10:02:00Z", [{"type": "text", "text": "codex said"}], u(2000, 9)),
            entry("m4", "2026-12-06T10:03:00Z", [{"type": "text", "text": "back to work"}], u(3000, 11)),
            entry("s1", "2026-12-06T10:03:30Z", [bash("route.py plan")], u(99999, 99), side=True),
            entry("m5", "2026-12-06T11:00:00Z", [{"type": "text", "text": "later"}], u(4000, 13)),
        ]
        io.open(path, "w").write("\n".join(lines) + "\n")
        rc, out = run("show", "--transcript", path, "--json")
        s = json.loads(out) if rc == 0 else {}
        b, r = s.get("baseline", {}), s.get("routing", {})
        check("LC1 one request written twice is counted once", b.get("requests") == 3 and r.get("requests") == 2, s)
        check("LC2 the sidechain entry is not the lead's", "99999" not in out and b.get("output") == 5 + 11 + 13, s)
        check("LC3 the routing request and the one after it are routing",
              r.get("output") == 7 + 9 and r.get("prompt_over_100k") == 150010 and r.get("requests_over_100k") == 1, r)
        rc, out = run("show", "--transcript", path, "--json", "--since", "2026-12-06T10:00:30Z",
                      "--until", "2026-12-06T10:30:00Z")
        s = json.loads(out) if rc == 0 else {}
        check("LC4 the window cuts the session", s["baseline"]["requests"] == 1 and s["routing"]["requests"] == 2, s)
        base = os.path.join(tmp, "run")
        rc, out = run("record", "--base", base, "--transcript", path)
        rows = [json.loads(l) for l in io.open(os.path.join(base, "cost.jsonl"))] if rc == 0 else []
        check("LC5 record appends one lead row", rc == 0 and len(rows) == 1 and rows[0]["kind"] == "lead"
              and rows[0]["baseline"]["requests"] == 3 and "What the lead spent" in out, (rc, out, rows))
        rc, out = run("show", "--session", "s-1", CLAUDE_CONFIG_DIR=os.path.join(tmp, "config"))
        check("LC6 a session is found by its id", rc == 0 and path in out, out)
        rc, out = run("show", "--session", "nope", CLAUDE_CONFIG_DIR=os.path.join(tmp, "config"))
        check("LC6 no transcript is SKIP", rc == 1 and out.startswith("SKIP"), out)

        # LC7 -- the phase's own cost command records the lead's requests of that phase, once each
        cost = os.path.join(ROOT, "scripts", "cost_log.py")
        base7 = os.path.join(tmp, "run7")
        cfg = os.path.join(tmp, "config")
        def wave(label, **kw):
            e = dict(os.environ, CLAUDE_CONFIG_DIR=cfg, CLAUDE_CODE_SESSION_ID="s-1")
            e.update(kw)
            p = subprocess.run([sys.executable, cost, "wave", "--base", base7, "--wave", label, "--lead",
                                "--row", "resolver-1,A,10,1,1,1"], capture_output=True, text=True, env=e,
                               stdin=subprocess.DEVNULL)
            return p.returncode, p.stdout
        os.makedirs(base7)
        started = os.path.join(base7, "gates")
        io.open(started, "w").write("auto\n")
        import calendar
        t0 = calendar.timegm((2026, 12, 6, 9, 30, 0, 0, 0, 0))
        os.utime(started, (t0, t0))           # the run began at 09:30Z, before the transcript's requests
        rc, out = wave("01")
        leads = [json.loads(l) for l in io.open(os.path.join(base7, "cost.jsonl")) if '"lead"' in l]
        check("LC7 wave --lead records one lead row for the phase", rc == 0 and "LEAD  01" in out and len(leads) == 1
              and leads[0]["baseline"]["requests"] + leads[0]["routing"]["requests"] == 5, (out, leads))
        rc, out = wave("02")
        leads = [json.loads(l) for l in io.open(os.path.join(base7, "cost.jsonl")) if '"lead"' in l]
        check("LC7 the next phase counts only requests after the last one counted",
              rc == 0 and len(leads) == 2 and leads[1]["baseline"]["requests"] + leads[1]["routing"]["requests"] == 0, leads)
        md = io.open(os.path.join(base7, "cost.md"), encoding="utf-8").read()
        check("LC7 cost.md shows the lead in its own table", "## The lead's own requests" in md and "| 01 | baseline | 3 |" in md, md[-600:])
        rc, out = wave("03", CLAUDE_CODE_SESSION_ID="nope")
        check("LC7 no transcript is one LEAD-SKIP line and the wave is still recorded", rc == 0 and "LEAD-SKIP" in out, out)
        # LC8 -- the audit of G13-G17: the run's start, one timestamp for two requests, odd lines, offsets
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import lead_cost
        p8 = os.path.join(tmp, "t8.jsonl")
        io.open(p8, "w").write("\n".join([
            entry("a1", "2026-12-06T08:00:00Z", [{"type": "text", "text": "before the run"}], u(100, 1)),
            entry("a2", "2026-12-06T10:00:00Z", [{"type": "text", "text": "in the run"}], u(10, 1)),
            json.dumps({"type": "assistant", "timestamp": "2026-12-06T10:00:00Z", "message": {"id": ["odd"], "usage": {}}}),
            json.dumps({"type": "assistant", "timestamp": "not a time", "message": {"id": "odd2"}}),
        ]) + "\n")
        base8 = os.path.join(tmp, "run8")
        os.makedirs(base8)
        g8 = os.path.join(base8, "gates")
        io.open(g8, "w").write("auto\n")
        t9 = calendar.timegm((2026, 12, 6, 9, 0, 0, 0, 0, 0))
        os.utime(g8, (t9, t9))
        row, why = lead_cost.record_phase(base8, "05", p8)
        check("LC8 the lead's work before the run is not the run's, and odd lines are skipped",
              row and row["baseline"]["requests"] == 1 and row["ids"] == ["a2"], (row, why))
        with io.open(p8, "a") as fh:
            fh.write(entry("a3", "2026-12-06T10:00:00Z", [{"type": "text", "text": "same second"}], u(5, 1)) + "\n")
        row, why = lead_cost.record_phase(base8, "06", p8)
        check("LC8 a request at the same second as the last one counted is counted once", row and row["ids"] == ["a3"], row)
        reqs = lead_cost.requests(p8, since="2026-12-06T09:15:00Z")
        check("LC8 --since compares as times, not strings",
              [r["id"] for r in lead_cost.requests(p8, since="2026-12-06T11:30:00+02:00")] == ["a2", "a3"], reqs)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
