#!/usr/bin/env python3
"""The Codex role contracts say one thing, in one place, and the brief carries them whole.

A Codex call never loads ktkit's skills, so its role travels inside the brief
(`scripts/route.py one`). A contract that drifted from the Claude side -- a
resolver reply that `agents.py check-reply` would refuse -- would turn a
working answer into UNPARSEABLE, silently.

  RC1  eight contracts under codex/skills/, each under 60 lines, frontmatter name = directory, a description
  RC2  the reply format comes before the rules in every contract, and a path:line is asked for bare
  RC3  one source: the resolver's three lines are agents/escalation-resolver.md's, byte for byte, and
       the worker's checkpoint rules are skills/chain/references/execution.md's
  RC4  every role: a valid reply passes `route.py check`, an invalid one does not; a citation written as a
       markdown link, in backticks or as a #L anchor reads as the bare path:line it names
  RC5  the worker contract keeps the five slots, the failing test first, only `files`, verify, no commit/push/branch
  RC6  `route.py one` puts the contract at the top with plugin paths made absolute, the header, rules and
       reply lines, the brief unchanged, and ends with the codex exec command (no --ephemeral)
  RC7  a worker brief missing a slot is refused
  RC8  the fallback table: model refused, exit not 0, no diff -> one rerun on claude, never an escalation
  RC9  a codex call registered with dispatch_log --engine codex is recorded by `cost_log.py codex` from its
       rollout -- engine codex, transport x -- and kept out of the Claude tables

Run:  python3 skills/chain/tests/test_role_contracts.py
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import route  # noqa: E402

# These checks exercise the cell table: orchestrate is `off` by default since 8.2.0, so they pin `tier`.
os.environ["KTKIT_ORCHESTRATE"] = "tier"

ROUTE = os.path.join(ROOT, "scripts", "route.py")
DLOG = os.path.join(ROOT, "scripts", "dispatch_log.py")
COST = os.path.join(ROOT, "scripts", "cost_log.py")
ROLES = ("worker", "bulk-edit", "reviewer", "critic", "resolver", "translate", "analyst")
DROP = ("KTKIT_BALANCE", "KTKIT_PROFILE", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE", "CODEX_HOME")
ISOLATED_CONFIG = tempfile.mkdtemp(prefix="ktkit-config-")

failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def env(**extra):
    e = {k: v for k, v in os.environ.items() if k not in DROP}
    e["CLAUDE_CONFIG_DIR"] = ISOLATED_CONFIG
    e.update(extra)
    return e


def py(script, *args, stdin=None, **kw):
    p = subprocess.run([sys.executable, script] + list(args), input=stdin, capture_output=True, text=True,
                       env=env(**kw))
    return p.returncode, p.stdout + p.stderr


def text(*parts):
    return io.open(os.path.join(ROOT, *parts), encoding="utf-8").read()


def fence_after(body, heading):
    m = re.search(re.escape(heading) + r"[^\n]*\n\n(```\n.*?\n```)", body, re.S)
    return m.group(1) if m else None


VALID = {
    "worker": ["DONE: T1 — files: a.py, b.py — verify: PASS", "FAILED: T1 — verify: pytest -q — E assert 1 == 2",
               "BLOCKED: T1 — missing: verify — the brief names no command\n- a.py:3 the only entry point",
               "PAUSED: T1 — next: 3/5 make the test pass — wind-down"],
    "bulk-edit": ["EDITED: 4 files — verify: PASS", "BLOCKED: missing: rule — the brief gives a list only"],
    "reviewer": ["VERDICT: APPROVE", "FINDING: LOW — a.py:3 — name shadows a builtin\nVERDICT: APPROVE",
                 "FINDING: HIGH — a.py:9 — the 202 the brief asks for is 201\nVERDICT: CHANGES — 1 findings",
                 "FINDING: LOW — [a.py:3](/abs/a.py:3) — name shadows a builtin\nVERDICT: APPROVE"],
    "critic": ["OBJECTION: the cache is shared — a.py:4\nALTERNATIVE: one cache per tenant\n"
               "WRONG-IF: two tenants never run at once\nVERDICT: UNDECIDED"],
    "resolver": ['RESOLVED: demo — config.txt:1 — "name = demo"', 'RESOLVED: demo — [config.txt:1](/abs/config.txt:1) — "name = demo"', "UNRESOLVED: tried src/ with terms x, y — nothing addresses it",
                 'RESOLVED: three statuses — docs/my rules.md:4 — "open, closed, held"\n- docs/my rules.md:5 open\n- src/s.py:9 held',
                 "EXTERNAL: the vendor's rate limit — the answer depends on it because the repo only calls the API\n"
                 "EXTRA-QUESTIONS: 2 more were passed; dispatch them separately"],
    "translate": ["TRANSLATED: docs/a.ja.md — 40 lines — kept: 12 technical tokens",
                  "TRANSLATED: docs/with space.md — 3 lines — kept: 0 technical tokens"],
    "analyst": ["SUMMARY: the 500s start one minute after the deploy\nFINDING: first 500 at 10:02 — logs/app.log:120\n"
                "FINDING: the deploy ran at 10:01 — cmd: git log -1 --format=%ci => 2026-12-08 10:01:00 +0900\n"
                "ANALYST: DONE — rows: 2",
                "ANALYST: DONE — rows: 0",
                "ANALYST: BLOCKED — missing: the log path — the brief names no log",
                # a global rule can make a citation a link, backticks or an anchor; the check reads it bare
                "FINDING: x — [plan.md:6](/abs/path/plan.md:6), `src/a.ts:12`, src/b.ts#L3-L9\nANALYST: DONE — rows: 1",
                "FINDING: x — /Users/x/Application Support/a.ts:12\nANALYST: DONE — rows: 1"],
}
INVALID = {
    "worker": ["Done! I changed a.py.", "DONE: T1 — files: a.py — verify: FAIL", "DONE: T1 — files: a.py — verify: PASS\nI also tidied b.py",
               "BLOCKED: T1 — missing: verify — no command\n- the brief is short"],
    "bulk-edit": ["Edited everything.", "EDITED: 4 files — verify: PASS\n- one file did not fit"],
    "reviewer": ["FINDING: HIGH — a.py:9 — wrong code\nVERDICT: APPROVE", "VERDICT: CHANGES — 2 findings\nFINDING: LOW — a.py:1 — x",
                 "Looks good to me.", "FINDING: LOW — a.py:1 — x\nVERDICT: CHANGES — 1 findings"],
    "critic": ["OBJECTION: none\nVERDICT: UPHOLD"],
    "resolver": ["`name` is `demo`.", "EXTERNAL:", "RESOLVED: demo", "UNRESOLVED: nothing found",
                 'RESOLVED: demo — config.txt:1 — "name = demo"\nI also checked the README.',
                 "EXTERNAL: x — the answer depends on it because y\n- a.py:1 extra"],
    "translate": ["Here is the translation:"],
    "analyst": ["FINDING: the deploy caused it\nANALYST: DONE — rows: 1",
                "FINDING: x — a.py:3\nANALYST: DONE — rows: 2",
                "FINDING: x — a.py:3",
                "I read the logs.\nANALYST: DONE — rows: 0",
                "ANALYST: BLOCKED — missing: logs",
                "FINDING: x — [the notes](docs/notes.md)\nANALYST: DONE — rows: 1"],
}


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="role-contracts-"))
    try:
        # RC1 / RC2
        for role in ROLES:
            body = text("codex", "skills", "ktkit-%s" % role, "SKILL.md")
            lines = body.splitlines()
            fm = re.match(r"\A---\nname: (\S+)\ndescription: (.+)\n---\n", body)
            check("RC1 %s: under 60 lines, frontmatter name and description" % role,
                  len(lines) < 60 and fm and fm.group(1) == "ktkit-%s" % role and len(fm.group(2)) > 20, len(lines))
            reply = min([i for i in (body.find("## Reply"), body.find("## Your output")) if i >= 0] or [-1])
            rules = body.find("## Rules")
            check("RC2 %s: the reply format comes before the rules" % role, 0 <= reply < rules, (reply, rules))
            check("RC2 %s: a contract that asks for a path:line asks for it bare" % role,
                  "`path:line`" not in body or "bare — no markdown link, no backticks" in body)

        # RC3
        claude = fence_after(text("agents", "escalation-resolver.md"), "## Your output — exactly one of these three lines")
        codex = fence_after(text("codex", "skills", "ktkit-resolver", "SKILL.md"), "## Your output — exactly one of these three lines")
        check("RC3 the resolver reply is the Claude resolver's, byte for byte", claude and claude == codex)
        ex = text("skills", "chain", "references", "execution.md")
        rules_block = ex[ex.index("```\nBefore each sub-step:"):]
        rules_block = rules_block[:rules_block.index("\n```", 4) + 4]
        check("RC3 the worker's checkpoint rules are execution.md's, byte for byte",
              rules_block in text("codex", "skills", "ktkit-worker", "SKILL.md"))

        # RC4
        for role in ROLES:
            check("RC4 %s: valid replies pass" % role, all(route.check(role, r) for r in VALID[role]),
                  [r for r in VALID[role] if not route.check(role, r)])
            check("RC4 %s: invalid replies fail" % role, not any(route.check(role, r) for r in INVALID[role]),
                  [r for r in INVALID[role] if route.check(role, r)])
        rc, out = py(ROUTE, "check", "--role", "resolver", stdin=VALID["resolver"][0])
        check("RC4 route.py check prints OK", rc == 0 and out.strip() == "OK", out)
        rc, out = py(os.path.join(ROOT, "scripts", "agents.py"), "check-reply", "--slot", "resolver-code",
                     stdin=VALID["resolver"][0])
        check("RC4 the Claude side accepts the same resolver reply", rc == 0, out)
        rc, out = py(os.path.join(ROOT, "scripts", "agents.py"), "check-reply", "--slot", "resolver-code", stdin="EXTERNAL:\n")
        check("RC4 the Claude side refuses an empty resolver line too", rc == 1, out)

        # RC5
        wk = text("codex", "skills", "ktkit-worker", "SKILL.md")
        check("RC5 the worker contract keeps the five slots and its rules",
              all("`%s`" % s in wk for s in route.SLOTS) and "failing test" in wk and "Change only the paths in `files`" in wk
              and "Run the `verify` command" in wk and "No commit, no push, no branch" in wk)

        # RC6 / RC7
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)
        subprocess.run(["git", "init", "-q", repo], check=True)
        brief = os.path.join(tmp, "brief.md")
        io.open(brief, "w").write("files: a.py\ninterfaces: none\nacceptance: a() returns 1\ntest: tests/test_a.py\n"
                                  "verify: python3 -m pytest -q\n")
        run = os.path.join(tmp, "run")
        out_file = os.path.join(tmp, "out.txt")
        rc, out = py(ROUTE, "one", "--role", "worker", "--brief", brief, "--task", "T3", "--attempt", "2",
                     "--profile", "2", "--repo", repo, "--base", run, "--role-file", brief, "--out", out_file)
        composed = io.open(out_file, encoding="utf-8").read() if os.path.isfile(out_file) else ""
        last = out.strip().splitlines()[-1] if out.strip() else ""
        check("RC6 the contract is at the top, plugin paths absolute",
              composed.startswith("You implement exactly one task") and "${CLAUDE_PLUGIN_ROOT}" not in composed
              and os.path.join(ROOT, "skills", "chain", "scripts", "checkpoint.py") in composed
              and "--base %s" % run in composed, composed[:200])
        check("RC6 header, rules and reply lines, brief unchanged",
              re.search(r"task: T3 · cell: junior · engine: codex · model: \S+ · effort: \S+ · profile: 2 · attempt: 2", composed)
              and "role file: %s" % brief in composed and "\nrules: no commit, no push, no branch" in composed
              and "\nreply: " in composed and composed.rstrip().endswith("verify: python3 -m pytest -q"), composed[-400:])
        check("RC6 the last line is the codex exec command, rollout kept",
              rc == 0 and last.startswith("codex exec -m ") and " -s workspace-write " in last and " --json " in last
              and " -o " in last and " -C " in last and "--ephemeral" not in last and last.endswith("< %s" % out_file), last)
        rc, out = py(ROUTE, "one", "--role", "reviewer", "--brief", brief, "--task", "T3", "--repo", repo)
        check("RC6 a read-only role runs -s read-only", rc == 0 and " -s read-only " in out.strip().splitlines()[-1], out[-200:])
        short = os.path.join(tmp, "short.md")
        io.open(short, "w").write("files: a.py\nacceptance: a() returns 1\n")
        rc, out = py(ROUTE, "one", "--role", "worker", "--brief", short, "--task", "T4", "--repo", repo)
        check("RC7 a worker brief missing slots is refused", rc == 2 and "MISSING-SLOT  interfaces, test, verify" in out, out)
        named = os.path.join(tmp, "named.md")
        io.open(named, "w").write("Files are pending\nInterfaces\nAcceptance\nTest\nVerify\n")
        rc, out = py(ROUTE, "one", "--role", "worker", "--brief", named, "--task", "T5", "--repo", repo)
        check("RC7 slots only named, or empty, are missing", rc == 2 and "MISSING-SLOT  files, interfaces, acceptance, test, verify" in out, out)
        bare = os.path.join(tmp, "bare.md")
        io.open(bare, "w").write("files: a.py\ninterfaces: none\nacceptance: x\ntest: none\nverify: y\n")
        rc, out = py(ROUTE, "one", "--role", "worker", "--brief", bare, "--task", "T6", "--repo", repo)
        check("RC7 a bare `test: none` does not fill the slot", rc == 2 and "MISSING-SLOT  test" in out, out)
        setup = os.path.join(tmp, "setup.md")
        io.open(setup, "w").write("## files\n- a.py\n\ninterfaces: none\nacceptance: x\ntest: none — setup only\n"
                                  "verify: python3 ${CLAUDE_PLUGIN_ROOT}/scripts/help.py\n")
        rc, out = py(ROUTE, "one", "--role", "worker", "--brief", setup, "--task", "T7", "--repo", repo)
        check("RC7 `test: none — <why>` and a heading slot are accepted", rc == 0, out[-300:])
        check("RC6 the plugin root is expanded over the whole brief", "${CLAUDE_PLUGIN_ROOT}" not in out
              and os.path.join(ROOT, "scripts", "help.py") in out, out[-300:])
        check("RC6 without --base no checkpoint command is sent half filled",
              "<chain-dir>" not in out and "checkpoint: none" in out, out[:300])

        # RC8
        f = route.fallback
        check("RC8 a refused model falls back on the same cell, not an escalation",
              (f(1, "error: model gpt-6.2-terra not supported") or {}).get("reason") == "model refused"
              and f(1, "error: model gpt-6.2-terra not supported")["escalation"] is False)
        check("RC8 exit not 0 and no diff rerun on claude; a clean call stands",
              (f(2) or {}).get("fallback_from") == "codex" and (f(0, diff=False) or {}).get("reason") == "no diff"
              and f(0, diff=False, editing=False) is None and f(0) is None)

        # RC9
        home = os.path.join(tmp, "codex-home")
        day = os.path.join(home, "sessions", "2026", "12", "06")
        os.makedirs(day)
        thread = "01aa-test-thread"
        def rollout(path, thread, model="gpt-6.2-sol", total_before=0):
            with io.open(path, "w") as fh:
                fh.write(json.dumps({"timestamp": "2026-12-06T10:00:00.000Z", "type": "session_meta",
                                     "payload": {"id": thread}}) + "\n")
                fh.write(json.dumps({"timestamp": "2026-12-06T10:00:01.000Z", "type": "turn_context",
                                     "payload": {"turn_id": "turn-1", "model": model, "effort": "medium"}}) + "\n")
                fh.write(json.dumps({"timestamp": "2026-12-06T10:00:02.000Z", "type": "token_usage_record",
                                     "payload": {"turn_id": "turn-1", "turn_token_usage": {
                                         "input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 7,
                                         "reasoning_output_tokens": 2, "total_tokens": 107}}}) + "\n")
                fh.write(json.dumps({"timestamp": "2026-12-06T10:00:02.100Z", "type": "event_msg",
                                     "payload": {"type": "token_count", "info": {"total_token_usage": {
                                         "input_tokens": 100 + total_before, "output_tokens": 7, "total_tokens": 107 + total_before}},
                                         "rate_limits": {"primary": {"used_percent": 3.0, "window_minutes": 10080,
                                                                     "resets_at": 4102444800}, "secondary": None,
                                                         "rate_limit_reached_type": None}}}) + "\n")
        rollout(os.path.join(day, "rollout-2026-12-06T10-00-00-%s.jsonl" % thread), thread, total_before=5000)
        stream = os.path.join(tmp, "stream.jsonl")
        io.open(stream, "w").write(json.dumps({"type": "thread.started", "thread_id": thread}) + "\n"
                                   + json.dumps({"type": "turn.completed", "usage": {
                                       "input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 7,
                                       "reasoning_output_tokens": 2}}) + "\n")
        rc, out = py(DLOG, "--base", run, "--agent", "ktkit-worker", "--wave", "05", "--cell", "junior", "--engine",
                     "codex", "--repo", repo, "--task", "T3", "--attempt", "1", "--slot", "worker", "--payload-file", brief)
        reg = [json.loads(l) for l in io.open(os.path.join(run, "dispatch.jsonl"))][-1] if rc == 0 else {}
        check("RC9 dispatch_log --engine codex registers the codex pair",
              reg.get("engine") == "codex" and reg.get("require") is False and "gpt-" in str(reg.get("configured"))
              and "engine codex" in out, out)
        rc, out = py(COST, "codex", "--base", run, "--key", reg.get("key", "x"), "--stream", stream, "--exit", "0",
                     CODEX_HOME=home)
        rows = [json.loads(l) for l in io.open(os.path.join(run, "cost.jsonl"))] if os.path.isfile(os.path.join(run, "cost.jsonl")) else []
        d = [r for r in rows if r.get("kind") == "dispatch"]
        check("RC9 the call is recorded from its rollout",
              rc == 0 and d and d[-1]["engine"] == "codex" and d[-1]["transport"] == "x" and d[-1]["model"] == "gpt-6.2-sol"
              and d[-1]["effort"] == "medium" and d[-1]["codex_usage"]["total_tokens"] == 107
              and d[-1]["quota"]["percent"] == 3.0 and not d[-1]["missing"], (out, d[-1:]))
        md = io.open(os.path.join(run, "cost.md"), encoding="utf-8").read()
        check("RC9 cost.md lists it apart and leaves the Claude tables without it",
              "## Codex — engine `codex`" in md and "| `x` | `junior` |" in md and "## Per cell" not in md, md[-600:])
        rc, out = py(COST, "codex", "--base", run, "--key", "nope", "--stream", stream, CODEX_HOME=home)
        check("RC9 an unregistered key is refused", rc == 2 and "CODEX-REJECTED" in out, out)
        rc, out = py(COST, "codex", "--base", run, "--key", reg.get("key", "x"), "--stream", stream, "--exit", "0",
                     CODEX_HOME=home)
        md = io.open(os.path.join(run, "cost.md"), encoding="utf-8").read()
        line = [l for l in md.splitlines() if l.startswith("| `x` | `junior` |")]
        check("RC9 recording the same key again is the same call, not a second one", line and "| 1 |" in line[0], line)
        rc, out = py(DLOG, "--base", run, "--agent", "x", "--wave", "05", "--cell", "junior", "--repo", repo,
                     "--payload-file", brief)
        ckey = [json.loads(l) for l in io.open(os.path.join(run, "dispatch.jsonl"))][-1]["key"]
        rc, out = py(COST, "codex", "--base", run, "--key", ckey, "--stream", stream, CODEX_HOME=home)
        check("RC9 a Claude registration is refused on the codex branch", rc == 2 and "not a Codex registration" in out, out)
        other = os.path.join(home, "sessions", "2026", "12", "07")
        os.makedirs(other)
        rollout(os.path.join(other, "rollout-2026-12-07T10-00-00-%s.jsonl" % thread), thread, model="gpt-6.1-terra")
        rc, out = py(DLOG, "--base", run, "--agent", "ktkit-worker", "--wave", "05", "--cell", "junior", "--engine",
                     "codex", "--repo", repo, "--payload-file", brief)
        k2 = [json.loads(l) for l in io.open(os.path.join(run, "dispatch.jsonl"))][-1]["key"]
        rc, out = py(COST, "codex", "--base", run, "--key", k2, "--stream", stream, CODEX_HOME=home)
        rows = [json.loads(l) for l in io.open(os.path.join(run, "cost.jsonl"))]
        r2 = [r for r in rows if r.get("key") == k2]
        check("RC9 two rollouts naming one thread are not attributed",
              r2 and r2[-1]["model"] is None and any("rollouts name the thread" in m for m in r2[-1]["missing"]), r2[-1:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
