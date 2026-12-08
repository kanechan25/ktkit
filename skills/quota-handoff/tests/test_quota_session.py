#!/usr/bin/env python3
"""`/ktkit:quota-handoff`: which account, how full, and when to stop.

The skill exists for a session that changes account under its own feet: opened
as one account, `/login` to a second when the first fills up, then a third. So
most of these checks are about the one question everything else hangs on --
"whose windows am I reading right now" -- and about never answering it from a
label, a stale figure or another account's number.

Identity
  S1   a token refresh on the same account is not an account change
  S2   the same email in another organisation is an account change
  S3   an account change reads the new account's usage at once, closes the
       old account's entry and keeps its last reading
  S4   coming back to an account reopens its entry
  S5   a token nobody will name is UNVERIFIED: neither "changed" nor "the same"
  S6   no token is UNKNOWN, arms nothing and pauses nothing

Freshness
  S7   a throttled reading is printed with its age, never as "read now"
  S8   two tokens of one account share one reading
  S9   the token is never written to the state directory

Standing alone
  S10  `check` needs no session, no argument and leaves no state behind
  S11  the bare call arms with nothing but a session id
  S12  a directory that is not a repository still gets a checkpoint
  S13  a session that ran `/clear` is still tracked

Pause and resume
  S14  `paused` refuses a checkpoint with an unfilled field
  S15  the watcher does not touch the network while there is nothing to learn
  S16  the watcher resumes on an account change, and on a reset
  S17  `resume` refuses while a window is still over the threshold
  S18  nothing here can revert, stash or reset a working tree

Hooks
  S19  an untracked session costs one process start and prints nothing
  S20  a trip denies subagents, tells the lead where the pause guide is, and
       tells a subagent only to return
  S20d a held session refuses a Bash call that starts routed work (`codex exec`,
       `route.py run`) and no other; an armed one refuses none; `route.py`
       itself answers wind-down and runs nothing while held
  S21  Stop is blocked once while a pause has no checkpoint, never twice
  S22  the bare call, `check`, `status` and `off` are answered by the hook;
       `pause`, `resume` and `--help` are left to the skill
  S23  the hook and the script resolve the same state directory

Wiring
  S24  the skill pins effort, pins no model, and stays out of every session's
       context; the manifest wires the four events; the gate lets it through

Run:  python3 skills/quota-handoff/tests/test_quota_session.py
"""
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SCRIPT = os.path.join(ROOT, "scripts", "quota_session.py")
HOOK = os.path.join(ROOT, "hooks", "quota-handoff.py")
SKILL = os.path.join(ROOT, "skills", "quota-handoff", "SKILL.md")
GUIDE = os.path.join(ROOT, "skills", "quota-handoff", "references", "pause.md")
MANIFEST = os.path.join(ROOT, ".claude-plugin", "plugin.json")

sys.path.insert(0, os.path.join(ROOT, "scripts"))
import quota_session as qs  # noqa: E402

failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def read(path):
    return io.open(path, encoding="utf-8").read()


def soon(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def rows(session, weekly, session_reset=4, weekly_reset=30):
    return [{"kind": "session", "percent": session, "resets_at": soon(session_reset)},
            {"kind": "weekly_all", "percent": weekly, "resets_at": soon(weekly_reset)}]


ALICE = {"uuid": "acct-alice", "email": "alice@example.test", "org": "Acme",
         "org_uuid": "org-acme"}
ALICE_OTHER_ORG = dict(ALICE, org="Globex", org_uuid="org-globex")
BOB = {"uuid": "acct-bob", "email": "bob@example.test", "org": "Acme", "org_uuid": "org-acme"}


class World(object):
    """A machine with one credential store, an identity endpoint and a usage endpoint."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="qs-state-")
        self.token = "token-alice-1"
        self.owners = {"token-alice-1": ALICE, "token-alice-2": ALICE,
                       "token-alice-globex": ALICE_OTHER_ORG, "token-bob-1": BOB}
        self.usage = {"acct-alice": rows(20, 40), "acct-bob": rows(5, 10)}
        self.throttled = False
        self.profile_calls = 0
        self.usage_calls = 0
        self.saved = {}

    def _token(self):
        return (self.token, "test-store") if self.token else (None, None)

    def _profile(self, tok, timeout):
        self.profile_calls += 1
        owner = self.owners.get(tok)
        if owner is None:
            raise OSError("profile endpoint unreachable")
        return dict(owner)

    def _fetch(self, fresh=False):
        self.usage_calls += 1
        fp = qs.quota.fingerprint(self.token) if self.token else None
        if not self.token:
            return None, None, "no OAuth token found", None, None, None
        owner = self.owners.get(self.token) or {"uuid": "acct-unnamed"}
        payload = {"limits": [dict(r) for r in self.usage.get(owner["uuid"], rows(1, 1))]}
        if self.throttled:
            return payload, "stale cache", None, 300.0, None, fp
        return payload, "test-store", None, 0.0, None, fp

    def __enter__(self):
        self.saved = {"token": qs.quota.token, "fetch": qs.quota.fetch,
                      "profile": qs.fetch_profile, "local": qs.local_account,
                      "env": dict(os.environ)}
        qs.quota.token, qs.quota.fetch, qs.fetch_profile = self._token, self._fetch, self._profile
        # Never the developer's own `.claude.json`: a test must not read, and
        # must never print, whoever is signed in on the machine running it.
        qs.local_account = lambda env=None: None
        os.environ["KTKIT_QUOTA_STATE_DIR"] = self.dir
        for var in ("CLAUDE_PID", "CLAUDE_CONFIG_DIR", "KTKIT_QUOTA_NO_INTERCEPT"):
            os.environ.pop(var, None)
        return self

    def __exit__(self, *exc):
        qs.quota.token, qs.quota.fetch = self.saved["token"], self.saved["fetch"]
        qs.fetch_profile, qs.local_account = self.saved["profile"], self.saved["local"]
        os.environ.clear()
        os.environ.update(self.saved["env"])
        shutil.rmtree(self.dir, ignore_errors=True)

    def expire_readings(self, seconds=3600):
        """Age every cached reading -- by default, past any reuse window."""
        for name in os.listdir(self.dir):
            if name.startswith("usage-"):
                path = os.path.join(self.dir, name)
                data = json.load(io.open(path, encoding="utf-8"))
                data["at"] = time.time() - seconds
                io.open(path, "w", encoding="utf-8").write(json.dumps(data))


def run(fn, *args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = fn(*args)
    return code, buf.getvalue()


def hook(payload):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        qs.hook_main(payload)
    out = buf.getvalue()
    return json.loads(out) if out.strip() else None


def age_ticks(sid):
    state = qs.load_state(sid)
    state["last_tick"] = 0
    state["last_usage_check"] = 0
    qs.save_state(sid, state)


# ------------------------------------------------------------------ identity

def test_s1_token_refresh_is_not_a_change():
    with World() as w:
        run(qs.cmd_arm, "s1", w.dir)
        w.token = "token-alice-2"
        state = qs.load_state("s1")
        result = qs.measure(state, qs.USAGE_SECONDS)
        check("S1 refresh: verdict GO, not changed",
              result["verdict"] == "GO" and not result["changed"], str(result["changed"]))
        check("S1 refresh: still one account on record", len(state["accounts"]) == 1)
        check("S1 refresh: no 'account changed' in the history",
              not any(h["event"] == "account changed" for h in state["history"]))
        check("S1 refresh: the new fingerprint is remembered",
              state["token_fp"] == qs.quota.fingerprint("token-alice-2"))


def test_s2_same_email_other_organisation_is_a_change():
    with World() as w:
        w.usage["acct-alice"] = rows(20, 40)
        run(qs.cmd_arm, "s2", w.dir)
        w.token = "token-alice-globex"
        state = qs.load_state("s2")
        result = qs.measure(state, qs.USAGE_SECONDS)
        check("S2 same email, other organisation: changed", result["changed"])
        check("S2 two entries, one per organisation", len(state["accounts"]) == 2,
              str(list(state["accounts"])))


def test_s3_account_change_reads_fresh_and_keeps_the_old_reading():
    with World() as w:
        w.usage["acct-alice"] = rows(96, 40)
        run(qs.cmd_arm, "s3", w.dir)
        before = w.usage_calls
        w.token = "token-bob-1"
        state = qs.load_state("s3")
        result = qs.measure(state, qs.USAGE_SECONDS)
        check("S3 change: the new account is read at once", w.usage_calls == before + 1)
        check("S3 change: the verdict is the new account's",
              result["verdict"] == "GO" and result["windows"][0]["percent"] == 5.0,
              str(result["windows"]))
        old = state["accounts"]["acct-alice:org-acme"]
        check("S3 change: the old entry is closed", bool(old.get("left_at")))
        check("S3 change: the old entry keeps its last reading",
              old["last_read"]["windows"][0]["percent"] == 96.0)
        check("S3 change: current is the new account",
              state["current"] == "acct-bob:org-acme")
        check("S3 change: the session still knows where it opened",
              state["opened_on"] == "acct-alice:org-acme")
        text = qs.report(state, result, "x")
        check("S3 change: the report says the label drifted", "label-drift" in text, text)


def test_s4_returning_reopens_the_entry():
    with World() as w:
        run(qs.cmd_arm, "s4", w.dir)
        state = qs.load_state("s4")
        w.token = "token-bob-1"
        qs.measure(state, qs.USAGE_SECONDS)
        w.token = "token-alice-2"
        result = qs.measure(state, qs.USAGE_SECONDS)
        entry = state["accounts"]["acct-alice:org-acme"]
        check("S4 return: changed again", result["changed"])
        check("S4 return: the entry is open again", "left_at" not in entry, str(entry))
        check("S4 return: still two accounts, not three", len(state["accounts"]) == 2)
        check("S4 return: bob is now the one that was left",
              bool(state["accounts"]["acct-bob:org-acme"].get("left_at")))


def test_s5_unnamed_token_is_unverified():
    with World() as w:
        run(qs.cmd_arm, "s5", w.dir)
        w.token = "token-nobody-knows"
        state = qs.load_state("s5")
        result = qs.measure(state, qs.USAGE_SECONDS)
        check("S5 unverified: status says so", result["ident"]["status"] == "UNVERIFIED")
        check("S5 unverified: not reported as an account change", not result["changed"])
        check("S5 unverified: usage is still read and judged", result["verdict"] == "GO")
        check("S5 unverified: nothing is filed under the previous account",
              len(state["trail"]) == 1, str(state["trail"]))
        text = qs.report(state, result, "x")
        check("S5 unverified: the report carries the word", "UNVERIFIED" in text, text)


def test_s6_no_token_is_unknown():
    with World() as w:
        w.token = None
        code, out = run(qs.cmd_arm, "s6", w.dir)
        check("S6 no token: exit 2", code == qs.EXIT_UNKNOWN, str(code))
        check("S6 no token: nothing armed", qs.load_state("s6") is None)
        check("S6 no token: says it is not exhaustion", "Not the same as exhausted" in out, out)


# ----------------------------------------------------------------- freshness

def test_s7_throttled_figure_carries_its_age():
    with World() as w:
        w.throttled = True
        code, out = run(qs.cmd_check, None, w.dir)
        check("S7 throttled: an age is printed", "300s old" in out, out)
        check("S7 throttled: never 'read now'", "read now" not in out, out)


def test_s8_two_tokens_of_one_account_share_a_reading():
    with World() as w:
        run(qs.cmd_check, None, w.dir)
        calls = w.usage_calls
        w.expire_readings(5)
        w.token = "token-alice-2"
        code, out = run(qs.cmd_check, None, w.dir)
        check("S8 shared reading: the endpoint is not asked again", w.usage_calls == calls,
              "%d -> %d" % (calls, w.usage_calls))
        check("S8 shared reading: and the figure says how old it is",
              re.search(r"figure: \ds old", out), out)


def test_s9_token_never_reaches_disk():
    with World() as w:
        run(qs.cmd_arm, "s9", w.dir)
        w.token = "token-bob-1"
        run(qs.cmd_check, "s9", w.dir)
        leaked = [n for n in os.listdir(w.dir)
                  if "token-" in read(os.path.join(w.dir, n))]
        check("S9 no token in the state directory", not leaked, str(leaked))


# ------------------------------------------------------------ standing alone

def test_s10_check_needs_nothing_and_leaves_nothing():
    with World() as w:
        code, out = run(qs.cmd_check, None, w.dir)
        check("S10 check: exit 0", code == 0)
        check("S10 check: names the account and a window",
              "alice@example.test" in out and "session" in out, out)
        check("S10 check: says the session is not tracked", "not tracking" in out, out)
        check("S10 check: no session file", not [n for n in os.listdir(w.dir)
                                                if n.startswith("session-")])


def test_s11_bare_call_arms_from_a_session_id_alone():
    with World() as w:
        code, out = run(qs.cmd_arm, "s11", w.dir)
        state = qs.load_state("s11")
        check("S11 arm: armed at the default threshold",
              state["status"] == "armed" and state["threshold"] == qs.DEFAULT_THRESHOLD)
        check("S11 arm: the account came from the credential, not an argument",
              state["current"] == "acct-alice:org-acme")
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                qs.cmd_arm(None, w.dir)
                refused = False
            except SystemExit:
                refused = True
        check("S11 arm: without a session id it refuses instead of guessing", refused)


def test_s12_checkpoint_outside_a_repository():
    with World() as w:
        work = tempfile.mkdtemp(prefix="qs-work-")
        try:
            run(qs.cmd_arm, "s12", work)
            code, out = run(qs.cmd_pause, "s12", work)
            state = qs.load_state("s12")
            path = os.path.join(state["checkpoint_root"], state["checkpoint"])
            check("S12 no repo: the checkpoint exists", os.path.isfile(path), path)
            check("S12 no repo: under the artifact root of the working directory",
                  os.path.realpath(path).startswith(os.path.realpath(work))
                  and os.sep + os.path.join(".claude", "claude", "quota") + os.sep in path, path)
            check("S12 no repo: git is n/a, not an error", "git: n/a" in read(path))
            check("S12 no repo: the recorded path is relative",
                  not os.path.isabs(state["checkpoint"]))
        finally:
            shutil.rmtree(work, ignore_errors=True)


def test_s13_clear_keeps_the_session_tracked():
    with World() as w:
        os.environ["CLAUDE_PID"] = "424242"
        run(qs.cmd_arm, "before-clear", w.dir)
        state = qs.load_state("after-clear")
        check("S13 /clear: the new session id finds the state",
              state is not None and state["status"] == "armed")
        check("S13 /clear: and the state is now filed under it",
              os.path.exists(qs.state_path("after-clear"))
              and not os.path.exists(qs.state_path("before-clear")))
        os.environ["CLAUDE_PID"] = "999999"
        check("S13 /clear: another process does not inherit it",
              qs.load_state("somebody-else") is None)
        os.environ["CLAUDE_PID"] = "424242"
        state = qs.load_state("after-clear")
        state["last_tick"] = time.time() - qs.ADOPT_SECONDS - 60
        qs.save_state("after-clear", state)
        os.utime(qs.tick_path("after-clear"), (0, 0)) if os.path.exists(
            qs.tick_path("after-clear")) else None
        check("S13 /clear: a reused pid does not adopt a long-dead session's state",
              qs.load_state("third-session") is None)
        state["last_tick"] = time.time()
        qs.save_state("after-clear", state)
        os.environ["CLAUDE_CONFIG_DIR"] = "/another/profile"
        check("S13 /clear: nor one filed by another profile",
              qs.load_state("fourth-session") is None)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        for bad in ("nan", "0", "-5", "101"):
            try:
                qs.valid_threshold(bad)
                ok = False
            except ValueError:
                ok = True
            check("S13 --at %s is refused" % bad, ok)


# ---------------------------------------------------------- pause and resume

def paused_world(w, sid, work):
    w.usage["acct-alice"] = rows(96, 40)
    run(qs.cmd_arm, sid, work)
    state = qs.load_state(sid)
    state["status"] = "armed"
    qs.save_state(sid, state)
    run(qs.cmd_pause, sid, work)
    state = qs.load_state(sid)
    path = os.path.join(state["checkpoint_root"], state["checkpoint"])
    return path


def fill(path):
    text = re.sub(r"<fill:[^>]*>", "done", read(path))
    io.open(path, "w", encoding="utf-8").write(text)


def test_s14_paused_refuses_an_unfilled_checkpoint():
    with World() as w:
        work = tempfile.mkdtemp(prefix="qs-work-")
        try:
            path = paused_world(w, "s14", work)
            code, out = run(qs.cmd_paused, "s14", work)
            check("S14 unfilled: refused", code == qs.EXIT_UNKNOWN and "unfilled" in out, out)
            check("S14 unfilled: still triggered", qs.load_state("s14")["status"] == "triggered")
            fill(path)
            code, out = run(qs.cmd_paused, "s14", work)
            check("S14 filled: paused", qs.load_state("s14")["status"] == "paused", out)
            check("S14 filled: the report lists the account and both ways out",
                  "alice@example.test" in out and "wait" in out and "switch" in out, out)
        finally:
            shutil.rmtree(work, ignore_errors=True)


def test_s15_watcher_is_silent_on_the_network():
    with World() as w:
        work = tempfile.mkdtemp(prefix="qs-work-")
        try:
            fill(paused_world(w, "s15", work))
            run(qs.cmd_paused, "s15", work)
            calls = (w.usage_calls, w.profile_calls)
            code, out = run(qs.cmd_await, "s15", work, 0, True)
            check("S15 watcher: still paused", code == qs.EXIT_PAUSE, out)
            check("S15 watcher: no request made while the reset is hours away",
                  (w.usage_calls, w.profile_calls) == calls,
                  "%s -> %s" % (calls, (w.usage_calls, w.profile_calls)))
        finally:
            shutil.rmtree(work, ignore_errors=True)


def test_s16_watcher_resumes_on_change_and_on_reset():
    with World() as w:
        work = tempfile.mkdtemp(prefix="qs-work-")
        try:
            path = paused_world(w, "s16", work)
            fill(path)
            run(qs.cmd_paused, "s16", work)
            w.token = "token-bob-1"
            code, out = run(qs.cmd_await, "s16", work, 0, True)
            state = qs.load_state("s16")
            check("S16 change: resumed", code == 0 and "RESUMED" in out, out)
            check("S16 change: armed again on the new account",
                  state["status"] == "armed" and state["current"] == "acct-bob:org-acme")
            check("S16 change: the checkpoint records the resume",
                  "## Resume" in read(path) and "bob@example.test" in read(path))
        finally:
            shutil.rmtree(work, ignore_errors=True)
    with World() as w:
        work = tempfile.mkdtemp(prefix="qs-work-")
        try:
            fill(paused_world(w, "s16b", work))
            run(qs.cmd_paused, "s16b", work)
            state = qs.load_state("s16b")
            entry = state["accounts"][state["current"]]
            for window in entry["last_read"]["windows"]:
                window["resets_at"] = soon(-1)
            qs.save_state("s16b", state)
            w.usage["acct-alice"] = rows(2, 41)
            code, out = run(qs.cmd_await, "s16b", work, 0, True)
            check("S16 reset: resumed on a reading, not on the clock",
                  code == 0 and "RESUMED" in out
                  and qs.load_state("s16b")["status"] == "armed", out)
        finally:
            shutil.rmtree(work, ignore_errors=True)


def test_s17_resume_refuses_over_the_threshold():
    with World() as w:
        work = tempfile.mkdtemp(prefix="qs-work-")
        try:
            fill(paused_world(w, "s17", work))
            run(qs.cmd_paused, "s17", work)
            code, out = run(qs.cmd_resume, "s17", work)
            check("S17 resume: refused, exit 3", code == qs.EXIT_PAUSE, out)
            check("S17 resume: still paused", qs.load_state("s17")["status"] == "paused")
            w.token = "token-bob-1"
            code, out = run(qs.cmd_resume, "s17", work)
            check("S17 resume: clear on another account", code == 0
                  and qs.load_state("s17")["status"] == "armed", out)
        finally:
            shutil.rmtree(work, ignore_errors=True)


def test_s18_nothing_reverts_a_working_tree():
    source = read(SCRIPT)
    git_calls = set(re.findall(r'run\("([a-z-]+)"', source))
    git_calls |= set(re.findall(r'"git", "-C", [a-z]+, "([a-z-]+)"', source))
    check("S18 the script only reads git", git_calls <= {"rev-parse", "status"},
          str(sorted(git_calls)))
    banned = ("git stash", "git reset", "git checkout --", "git restore", "git clean")
    for path in (SKILL, GUIDE):
        hits = [b for b in banned if b in read(path)]
        check("S18 %s names no reverting command" % os.path.basename(path), not hits,
              str(hits))
    check("S18 the pause guide says nothing is reverted",
          "revert nothing" in read(GUIDE).lower() or "never revert" in read(GUIDE).lower())


# --------------------------------------------------------------------- hooks

def test_s19_untracked_session_costs_one_process_start():
    state = tempfile.mkdtemp(prefix="qs-state-")
    try:
        env = dict(os.environ, KTKIT_QUOTA_STATE_DIR=state,
                   CLAUDE_CODE_SESSION_ID="never-armed")
        env.pop("CLAUDE_PID", None)

        def once(event, payload):
            start = time.perf_counter()
            p = subprocess.run([sys.executable, HOOK, event], input=payload, env=env,
                               capture_output=True)
            return (time.perf_counter() - start) * 1000, p

        ms, p = once("PostToolUse", b'{"session_id": "never-armed"}')
        check("S19 untracked: exit 0 and no output", p.returncode == 0 and p.stdout == b"",
              repr(p.stdout[:80]))
        ms, p = once("PostToolUse", b"not json at all")
        check("S19 untracked: garbage on stdin is still exit 0",
              p.returncode == 0 and p.stdout == b"")
        ms, p = once("UserPromptSubmit", json.dumps(
            {"session_id": "never-armed", "prompt": "fix the parser"}).encode())
        check("S19 untracked: an ordinary prompt passes untouched",
              p.returncode == 0 and p.stdout == b"")
        hook_ms = statistics.median(once("PostToolUse", b"{}")[0] for _ in range(9))
        bare = []
        for _ in range(9):
            start = time.perf_counter()
            subprocess.run([sys.executable, "-c", "pass"], capture_output=True)
            bare.append((time.perf_counter() - start) * 1000)
        check("S19 untracked: within 10 ms of an empty interpreter",
              hook_ms <= statistics.median(bare) + 10,
              "hook %.1f ms, bare %.1f ms" % (hook_ms, statistics.median(bare)))
    finally:
        shutil.rmtree(state, ignore_errors=True)


def test_s20_trip_denies_and_points_at_the_guide():
    with World() as w:
        run(qs.cmd_arm, "s20", w.dir)
        out = hook({"hook_event_name": "PostToolUse", "session_id": "s20"})
        check("S20 under the threshold: the hook prints nothing", out is None, str(out))
        w.usage["acct-alice"] = rows(97, 40)
        w.expire_readings()
        age_ticks("s20")
        out = hook({"hook_event_name": "PostToolUse", "session_id": "s20"})
        text = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        check("S20 trip: the lead is told to pause", "PAUSE" in text, str(out))
        check("S20 trip: and where the guide is", "pause.md" in text, text)
        check("S20 trip: and that nothing is reverted", "revert nothing" in text, text)
        check("S20 trip: state is triggered", qs.load_state("s20")["status"] == "triggered")
        out = hook({"hook_event_name": "PreToolUse", "session_id": "s20",
                    "tool_name": "Agent"})
        check("S20 trip: a new subagent is denied",
              (out or {}).get("hookSpecificOutput", {}).get("permissionDecision") == "deny",
              str(out))
    with World() as w:
        run(qs.cmd_arm, "s20b", w.dir)
        w.usage["acct-alice"] = rows(97, 40)
        w.expire_readings()
        age_ticks("s20b")
        out = hook({"hook_event_name": "PostToolUse", "session_id": "s20b",
                    "agent_id": "agent-7"})
        text = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        check("S20 trip in a subagent: told to return to the lead",
              "return to the lead" in text, text)
        check("S20 trip in a subagent: not handed the checkpoint job",
              "pause.md" not in text, text)


def test_s20c_a_hook_that_only_looked_does_not_rewrite_the_state():
    with World() as w:
        run(qs.cmd_arm, "s20c", w.dir)
        loaded = qs.load_state("s20c")
        state = qs.load_state("s20c")
        state["status"] = "paused"
        qs.save_state("s20c", state)
        before = read(qs.state_path("s20c"))
        out = hook({"hook_event_name": "PreToolUse", "session_id": "s20c",
                    "tool_name": "Agent"})
        check("S20c a quiet look leaves the state file byte for byte",
              read(qs.state_path("s20c")) == before)
        check("S20c and still denies the subagent while paused",
              (out or {}).get("hookSpecificOutput", {}).get("permissionDecision") == "deny",
              str(out))
        check("S20c the look is recorded in the tick file instead",
              qs.tick_time("s20c") > 0 and loaded["status"] == "armed")


def test_s20d_a_held_session_starts_no_routed_work():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import route
    with World() as w:
        run(qs.cmd_arm, "s20d", w.dir)

        def bash(command):
            out = hook({"hook_event_name": "PreToolUse", "session_id": "s20d", "tool_name": "Bash",
                        "tool_input": {"command": command}})
            return (out or {}).get("hookSpecificOutput", {}).get("permissionDecision")
        starts = ['codex exec -m gpt -C /r - < brief.md', 'codex -a never exec x',
                  'python3 "/p/scripts/route.py" run --base b --group g1']
        others = ["python3 /p/scripts/route.py plan --base b", "git status", "codex exec-server --help"]
        check("S20d armed: no Bash call is refused", not any(bash(c) for c in starts + others))
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s20d"
        check("S20d armed: route.py holds nothing", route.handoff_hold() is None)
        for status in ("triggered", "paused"):
            state = qs.load_state("s20d")
            state["status"] = status
            qs.save_state("s20d", state)
            check("S20d %s: a Bash call that starts routed work is refused" % status,
                  all(bash(c) == "deny" for c in starts), [bash(c) for c in starts])
            check("S20d %s: any other Bash call is not" % status, not any(bash(c) for c in others))
            held = route.handoff_hold()
            check("S20d %s: route.py holds the session" % status, held and status in held, held)
            row = route.decide("T1", {"action": "A02", "parallel_group": "g1"},
                               {"group": "g1", "handoff": held, "cs": "ok", "orchestrate": "tier"})
            check("S20d %s: a plan line winds down" % status,
                  row.get("engine") == "wind-down" and row.get("reason") == held, row)
            check("S20d %s: a planned line is not launched" % status,
                  route.mode_changed({"orchestrate": "tier"}, w.dir, None) == held)


def test_s21_stop_is_blocked_once():
    with World() as w:
        run(qs.cmd_arm, "s21", w.dir)
        state = qs.load_state("s21")
        state["status"] = "triggered"
        qs.save_state("s21", state)
        out = hook({"hook_event_name": "Stop", "session_id": "s21"})
        check("S21 stop: blocked while no checkpoint is recorded",
              (out or {}).get("decision") == "block", str(out))
        out = hook({"hook_event_name": "Stop", "session_id": "s21", "stop_hook_active": True})
        check("S21 stop: not blocked a second time", out is None, str(out))
        state["status"] = "paused"
        qs.save_state("s21", state)
        out = hook({"hook_event_name": "Stop", "session_id": "s21"})
        check("S21 stop: not blocked once paused", out is None, str(out))


def test_s22_the_hook_answers_the_cheap_verbs():
    with World() as w:
        def ask(prompt, sid="s22"):
            return hook({"hook_event_name": "UserPromptSubmit", "session_id": sid,
                         "prompt": prompt, "cwd": w.dir})
        out = ask("/ktkit:quota-handoff check")
        check("S22 check: blocked, so no model turn",
              (out or {}).get("decision") == "block", str(out))
        check("S22 check: the answer is the report",
              "alice@example.test" in (out or {}).get("reason", ""), str(out))
        check("S22 check: the typed line is not echoed back",
              (out or {}).get("hookSpecificOutput", {}).get("suppressOriginalPrompt") is True)
        check("S22 check: did not arm", qs.load_state("s22") is None)
        out = ask("/ktkit:quota-handoff")
        check("S22 bare call: answered by the hook and armed",
              (out or {}).get("decision") == "block"
              and qs.load_state("s22")["status"] == "armed", str(out))
        out = ask("/ktkit:quota-handoff --at 80")
        check("S22 --at: threshold taken", qs.load_state("s22")["threshold"] == 80.0)
        out = ask("/ktkit:quota-handoff --at 30")
        check("S22 re-arm under the live figure mid-work: a trip, not a silent pause",
              qs.load_state("s22")["status"] == "triggered"
              and "pause now" in (out or {}).get("reason", ""), str(out))
        state = qs.load_state("s22")
        state["status"] = "armed"
        state["threshold"] = 95.0
        qs.save_state("s22", state)
        out = ask("/quota-handoff status")
        check("S22 status: answered without the namespace too",
              (out or {}).get("decision") == "block", str(out))
        for prompt in ("/ktkit:quota-handoff pause", "/ktkit:quota-handoff resume",
                       "/ktkit:quota-handoff --help", "/ktkit:quota-handoff nonsense",
                       "what does /ktkit:quota-handoff check do?",
                       "/ktkit:quota-handoff-other check"):
            out = ask(prompt)
            check("S22 left to the model: %s" % prompt,
                  (out or {}).get("decision") != "block", str(out))
        out = ask("/ktkit:quota-handoff off")
        check("S22 off: disarmed", qs.load_state("s22")["status"] == "disarmed")
        os.environ["KTKIT_QUOTA_NO_INTERCEPT"] = "1"
        out = ask("/ktkit:quota-handoff check")
        check("S22 the interception can be switched off", out is None, str(out))


def test_s23_hook_and_script_agree_on_the_state_directory():
    spec = importlib.util.spec_from_file_location("quota_handoff_hook", HOOK)
    thin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(thin)
    uid_dir = "/tmp/claude-%d" % os.getuid()
    cases = [({}, os.path.join(uid_dir, "ktkit-quota-handoff")),
             ({"CLAUDE_CODE_TMPDIR": "/somewhere/tmp"}, "/somewhere/tmp/ktkit-quota-handoff"),
             ({"KTKIT_QUOTA_STATE_DIR": "/explicit", "CLAUDE_CODE_TMPDIR": "/x"}, "/explicit"),
             ({"TMPDIR": "/var/folders/zz/T/"}, os.path.join(uid_dir, "ktkit-quota-handoff"))]
    for env, want in cases:
        got_hook = thin.state_base(env)
        got_script = qs.state_base(env)[0]
        check("S23 %s" % (sorted(env) or "empty env"),
              got_hook == got_script == want, "%s / %s" % (got_hook, got_script))


# -------------------------------------------------------------------- wiring

def test_s24_wiring():
    front = read(SKILL).split("---")[1]
    check("S24 the skill pins effort low", re.search(r"(?m)^effort:\s*low\s*$", front),
          front)
    check("S24 the skill pins no model", not re.search(r"(?m)^model:", front), front)
    check("S24 the skill is not loaded into every session",
          re.search(r"(?m)^disable-model-invocation:\s*true\s*$", front), front)
    hooks = json.loads(read(MANIFEST))["hooks"]
    for event in ("UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"):
        wired = [h["command"] for entry in hooks.get(event, []) for h in entry["hooks"]
                 if "quota-handoff.py" in h["command"]]
        check("S24 %s is wired to the hook, with its own name as the argument" % event,
              len(wired) == 1 and wired[0].rstrip().endswith(event), str(wired))
    pre = [e for e in hooks["PreToolUse"]
           if "quota-handoff.py" in json.dumps(e.get("hooks"))]
    check("S24 PreToolUse watches subagent dispatches and Bash, nothing else",
          pre and pre[0].get("matcher") == "Agent|Task|Bash", str(pre))
    gate = read(os.path.join(ROOT, "hooks", "prereq-gate.py"))
    exempt = re.search(r"(?m)^EXEMPT = \(([^)]*)\)", gate)
    check("S24 the prerequisite gate lets the skill through",
          exempt and '"quota-handoff"' in exempt.group(1), str(exempt and exempt.group(0)))


def main():
    for fn in sorted(
            (v for k, v in globals().items() if k.startswith("test_")),
            key=lambda f: f.__code__.co_firstlineno):
        fn()
    print("\n%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
