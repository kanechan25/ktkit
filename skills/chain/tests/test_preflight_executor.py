#!/usr/bin/env python3
"""The `executor` group of preflight passes a Codex that answers under its contract, and only that.

`scripts/preflight.py --groups executor` makes one read-only Codex call before
any task is handed to Codex. A `codex` stub on PATH stands in for the real one.

  E1  a stub that starts a thread and writes a resolver reply under the contract is PASS
  E2  a stub that writes no reply is SKIP, naming the contract
  E3  a stub whose stream has no `thread.started` event is SKIP, naming the thread id
  E4  a stub that exits non-zero is SKIP with its message -- never FAIL
  E5  Codex quota at the wind-down line is SKIP before the model call

Run:  python3 skills/chain/tests/test_preflight_executor.py
"""
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
PREFLIGHT = os.path.join(ROOT, "scripts", "preflight.py")
DROP = ("KTKIT_BALANCE", "KTKIT_PROFILE", "KTKIT_ENGINE", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE",
        "CLAUDE_PLUGIN_OPTION_MODEL_ENGINE")

failures = []
# These checks exercise the cell table: orchestrate is `off` by default since 8.2.0, so they pin `tier`.
os.environ["KTKIT_ORCHESTRATE"] = "tier"

STUB = '''#!/usr/bin/env python3
import json, sys

args = sys.argv[1:]
out = args[args.index("-o") + 1] if "-o" in args else None
sys.stdin.read()
mode = %r
if mode == "fail":
    sys.stderr.write("model refused\\n")
    sys.exit(3)
if mode != "nothread":
    print(json.dumps({"type": "thread.started", "thread_id": "t-stub"}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}}))
if out and mode != "noreply":
    open(out, "w").write("EXTERNAL: the directory name is not written in any file \\u2014 "
                         "the answer depends on it because nothing in the repository states it\\n")
'''


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def run(tmp, mode, codex_home=None):
    bindir = os.path.join(tmp, "bin-" + mode)
    os.makedirs(bindir)
    stub = os.path.join(bindir, "codex")
    io.open(stub, "w").write(STUB % mode)
    os.chmod(stub, os.stat(stub).st_mode | stat.S_IEXEC)
    repo = os.path.join(tmp, "repo")
    out = os.path.join(tmp, "out-" + mode)
    os.makedirs(out)
    env = {k: v for k, v in os.environ.items() if k not in DROP}
    env["PATH"] = bindir + os.pathsep + env.get("PATH", "")
    env["CLAUDE_CONFIG_DIR"] = os.path.join(tmp, "config")
    env["CODEX_HOME"] = codex_home or os.path.join(tmp, "codex-home-empty")
    p = subprocess.run([sys.executable, PREFLIGHT, "--groups", "executor", "--repo", repo, "--out", out],
                       capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout + p.stderr


def main():
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="preflight-executor-"))
    try:
        os.makedirs(os.path.join(tmp, "repo"))
        rc, out = run(tmp, "ok")
        check("E1 a contract reply with a thread is PASS", "PASS" in out and "codex executor" in out, out[-400:])
        rc, out = run(tmp, "noreply")
        check("E2 no reply is SKIP, naming the contract", "SKIP" in out and "contract" in out and rc == 0, out[-400:])
        rc, out = run(tmp, "nothread")
        check("E3 no thread.started is SKIP", "SKIP" in out and "thread_id" in out and rc == 0, out[-400:])
        rc, out = run(tmp, "fail")
        check("E4 a failing codex is SKIP, never FAIL", "SKIP" in out and "FAIL " not in out and rc == 0, out[-400:])
        home = os.path.join(tmp, "codex-home-full")
        day = os.path.join(home, "sessions", "2026", "12", "07")
        os.makedirs(day)
        io.open(os.path.join(day, "rollout-x.jsonl"), "w").write(json.dumps({"type": "event_msg", "payload": {
            "type": "token_count", "rate_limits": {"primary": {"used_percent": 97.0, "window_minutes": 300,
                                                               "resets_at": 4102444800}}}}) + "\n")
        rc, out = run(tmp, "ok2", codex_home=home)
        check("E5 Codex at 97% is SKIP before any model call", "SKIP" in out and "no call made" in out, out[-400:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
