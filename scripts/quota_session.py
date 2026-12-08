#!/usr/bin/env python3
"""Track the subscription windows of the account a session is signed in to.

The core of `/ktkit:quota-handoff`. One session, any task, no pipeline input:
the job is "whatever this session is doing". It answers three questions, in
this order, every time it is consulted:

  1. Which stored credential does this process's profile hold right now?
  2. Whose credential is that -- which account, in which organisation?
  3. How far has that account spent its windows?

and from the answers decides GO, PAUSE or ACCOUNT_CHANGED.

    quota_session.py check             measure only: account, windows, age
    quota_session.py arm [--at PCT]    measure and start tracking this session
    quota_session.py status            the accounts this session went through
    quota_session.py off               stop tracking
    quota_session.py guard             GO 0 / PAUSE 3 / ACCOUNT_CHANGED 4 / UNKNOWN 2
    quota_session.py pause             write the checkpoint skeleton
    quota_session.py paused            record that the checkpoint is filled in
    quota_session.py await             sleep until the window resets or the account changes
    quota_session.py resume [FILE]     measure again and, if clear, carry on
    quota_session.py whoami            question 1 and 2 only
    quota_session.py hook              the plugin's hook entry (JSON on stdin)

Which account -- one direction, never from a label
--------------------------------------------------
A session's account is decided in three layers. Orca picks a profile directory
when it opens the terminal. `cswap run <N>` overrides that directory. Then
`/login`, any number of times, replaces the credential *inside* it. The first
two are fixed for the life of the process; only the third moves, and it moves
the contents, not the box.

So the account is read in one direction and nothing is inferred from a name:

    process environment -> profile directory -> that profile's credential
    store -> token -> /api/oauth/profile -> (account uuid, organisation uuid)

A cswap slot number or an Orca profile name is a label. After the first
`/login` the label is wrong for the rest of the session. It is printed, never
trusted.

Two tiers, because a token does not say whose it is but never changes owner:

  * cheap, every time: re-read the credential, compare its fingerprint. No
    network. A fingerprint that did not move is the same account.
  * dear, once per token: ask the profile endpoint, cache the answer by
    fingerprint. A token refresh on the same account changes the fingerprint
    and costs one request; only a different (account, organisation) pair is
    ACCOUNT_CHANGED.

Unreadable is not exhausted, and unverified is not changed. No token, no
network, an endpoint that moved: UNKNOWN, exit 2, and the caller carries on.
A profile endpoint that will not answer leaves the account UNVERIFIED -- the
usage figure is still the token owner's and is still acted on.

Freshness
---------
The usage endpoint rate-limits per account, not per session (see `quota.py`).
A reading is reused for FRESH_SECONDS on an explicit check and USAGE_SECONDS
at a boundary; within NEAR_BAND points of the threshold it is read again. A
figure that could not be refreshed is printed with its age in seconds, never
as current. A reading is cached under the account, so two profiles holding two
tokens of one account share it.

State
-----
One JSON file per session in a directory the sandboxed tool and the plugin's
hooks both resolve to the same place (`state_dir`): a hook does not inherit the
sandbox's TMPDIR, so `tempfile.gettempdir()` alone would give each its own.
The state keeps an entry per account the session went through -- the last
reading and when each window resets -- because a session that walks A -> B -> C
needs to know, when C fills up too, which of the three is back.

Stdlib only, Python 3.9. The token is never printed, logged or written.
"""
import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import quota  # noqa: E402  (same directory; the only reader of credentials)

PLUGIN_ROOT = os.path.dirname(HERE)
PROFILE_ENDPOINT = "https://api.anthropic.com/api/oauth/profile"

DEFAULT_THRESHOLD = 95.0
NEAR_BAND = 5.0           # this close to the threshold, read again rather than reuse
FRESH_SECONDS = 15        # an explicit check accepts a reading this old
USAGE_SECONDS = 60        # a boundary accepts a reading this old
IDENTITY_DEBOUNCE = 15    # PostToolUse re-reads the credential at most this often
AWAIT_INTERVAL = 20       # the watcher's tick: a local credential read, no network
RESET_MARGIN = 60         # after a window's reset time, let the endpoint catch up
HOOK_TIMEOUT = 6          # a hook never holds a tool call for the default timeout
DEFAULT_TIMEOUT = 15      # network reads outside a hook
ADOPT_SECONDS = 12 * 3600 # a /clear-ed session is adopted only if touched this recently
TRAIL_CAP = 200
STATE_DIRNAME = "ktkit-quota-handoff"

EXIT_GO, EXIT_UNKNOWN, EXIT_PAUSE, EXIT_CHANGED = 0, 2, 3, 4

FILL = "<fill:"
STARTS_WORK = re.compile(r"\bcodex\s+(?:[^|;&\n]*\s)?exec(?![\w-])|\broute\.py[\"']?\s+run(?![\w-])")
INTERCEPT = re.compile(r"^\s*/(?:ktkit:)?quota-handoff(?:[ \t]+(.*?))?\s*$", re.S)


# ----------------------------------------------------------------- small I/O

def _read_json(path):
    try:
        with io.open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:                                          # noqa: BLE001
        return None


def _write_json(path, obj):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with io.open(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False, indent=1))
    os.replace(tmp, path)


def _usable(directory):
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    except OSError:
        return False
    return os.access(directory, os.W_OK | os.X_OK)


def state_base(env=None):
    """The directory the state directory lives in, before it is created.

    `hooks/quota-handoff.py` resolves the same three candidates without
    importing this module; `test_quota_session.py` holds the two together.

    The sandboxed Bash tool is given CLAUDE_CODE_TMPDIR; a plugin hook is not,
    and inherits the terminal's own TMPDIR instead. Both can write the
    per-user directory the sandbox uses, so that is the meeting point.
    """
    env = os.environ if env is None else env
    override = env.get("KTKIT_QUOTA_STATE_DIR")
    if override:
        return override, True
    for cand in (env.get("CLAUDE_CODE_TMPDIR"),
                 "/tmp/claude-%d" % os.getuid() if hasattr(os, "getuid") else None):
        if cand:
            return os.path.join(cand, STATE_DIRNAME), False
    return os.path.join(tempfile.gettempdir(), STATE_DIRNAME), False


FALLBACK_NOTE = ("the shared state directory is not writable, so state is in a "
                 "per-process temp directory: the plugin's hooks may not see it and the "
                 "guard then relies on `guard` being run by hand")
_fallback_in_use = False


def state_dir():
    global _fallback_in_use
    path, explicit = state_base()
    if _usable(path):
        return path
    if explicit:
        raise OSError("KTKIT_QUOTA_STATE_DIR is not writable: %s" % path)
    uid = os.getuid() if hasattr(os, "getuid") else 0
    fallback = os.path.join(tempfile.gettempdir(), "%s-%d" % (STATE_DIRNAME, uid))
    os.makedirs(fallback, mode=0o700, exist_ok=True)
    _fallback_in_use = True
    return fallback


def clean_id(value):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(value)) if value else None


def session_id(payload=None):
    return clean_id((payload or {}).get("session_id")
                    or os.environ.get("CLAUDE_CODE_SESSION_ID"))


def state_path(sid):
    return os.path.join(state_dir(), "session-%s.json" % sid)


def pid_marker(pid):
    return os.path.join(state_dir(), "pid-%s.sid" % clean_id(pid))


def tick_path(sid):
    return os.path.join(state_dir(), "tick-%s" % sid)


def tick_time(sid):
    """When a hook last looked at this session, kept apart from the state.

    A hook that only notes "I looked" must not rewrite the state: the watcher
    or a CLI call may have changed it in between, and a whole-file write would
    put the old status back.
    """
    try:
        return os.path.getmtime(tick_path(sid))
    except OSError:
        return 0.0


def touch_tick(sid):
    try:
        with io.open(tick_path(sid), "w", encoding="utf-8"):
            pass
    except (OSError, IOError):
        pass


def load_state(sid):
    """This session's state, following it across a `/clear`.

    `/clear` gives the session a new id and keeps the process. The state is
    filed under the id, so without the marker a cleared session would look
    untracked and the guard would go quiet -- armed in the user's mind, off in
    fact. The marker maps the process to the id the state was filed under.
    """
    if not sid:
        return None
    state = _read_json(state_path(sid))
    if state:
        return state
    pid = os.environ.get("CLAUDE_PID")
    if not pid:
        return None
    try:
        with io.open(pid_marker(pid), encoding="utf-8") as fh:
            old = clean_id(fh.read().strip())
    except (OSError, IOError):
        return None
    if not old or old == sid:
        return None
    state = _read_json(state_path(old))
    if not state or state.get("status") == "disarmed":
        return None
    # A pid is reused once its process is gone. Adopt only a state that this
    # very profile touched recently; anything else is a dead session's leftovers.
    touched = max(float(state.get("last_tick") or 0), tick_time(old))
    if (state.get("config_dir") or None) != (os.environ.get("CLAUDE_CONFIG_DIR") or None) \
            or time.time() - touched > ADOPT_SECONDS:
        return None
    state["session_id"] = sid
    state.setdefault("history", []).append(
        {"at": stamp(), "event": "session id changed", "from": old})
    save_state(sid, state)
    try:
        os.remove(state_path(old))
    except OSError:
        pass
    return state


def save_state(sid, state):
    state["session_id"] = sid
    _write_json(state_path(sid), state)
    pid = state.get("pid")
    if pid:
        try:
            with io.open(pid_marker(pid), "w", encoding="utf-8") as fh:
                fh.write(sid)
        except (OSError, IOError):
            pass


def stamp(ts=None):
    return datetime.fromtimestamp(ts or time.time()).astimezone().strftime("%Y-%m-%d %H:%M")


# ------------------------------------------------------------------ identity

def profile_context(env=None):
    """Which profile directory this process runs in, and a label for it.

    The label is for the reader. Nothing branches on it.
    """
    env = os.environ if env is None else env
    cfg = env.get("CLAUDE_CONFIG_DIR") or ""
    kind = "default profile"
    if cfg:
        slot = re.search(r"[/\\]sessions[/\\](\d+)-[^/\\]+[/\\]?$", cfg)
        if slot and "claude-swap" in cfg:
            kind = "cswap slot %s" % slot.group(1)
        elif re.search(r"[/\\]orca[/\\]claude-profiles[/\\]", cfg):
            kind = "orca profile"
        elif not quota._is_default_dir(cfg):
            kind = "custom profile"
    return {"config_dir": cfg or None, "kind": kind}


def local_account(env=None):
    """What the profile's own `.claude.json` says. A cross-check, not a source.

    Claude Code keeps it at `(CLAUDE_CONFIG_DIR or $HOME)/.claude.json`.
    """
    env = os.environ if env is None else env
    base = env.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~")
    data = _read_json(os.path.join(base, ".claude.json")) or {}
    acct = data.get("oauthAccount") or {}
    if not isinstance(acct, dict) or not acct.get("emailAddress"):
        return None
    return {"uuid": acct.get("accountUuid"), "email": acct.get("emailAddress"),
            "org": acct.get("organizationName"), "org_uuid": acct.get("organizationUuid")}


def account_key(acct):
    return "%s:%s" % (acct.get("uuid") or "?", acct.get("org_uuid") or "-")


def fetch_profile(tok, timeout):
    """Ask the endpoint whose token this is. Raises on any failure."""
    req = urllib.request.Request(PROFILE_ENDPOINT, headers={
        "Authorization": "Bearer %s" % tok,
        "anthropic-beta": "oauth-2025-04-20",
        "User-Agent": quota.UA,
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    acct = data.get("account") or {}
    org = data.get("organization") or {}
    if not acct.get("uuid"):
        raise ValueError("the profile response has no account.uuid")
    return {"uuid": acct["uuid"], "email": acct.get("email"),
            "org": org.get("name"), "org_uuid": org.get("uuid")}


def identity(timeout=None):
    """{status, token_fp, source, account, reason}.

    RESOLVED    the endpoint (or its cached answer for this very token) named
                the account.
    UNVERIFIED  there is a token but nobody would say whose. `account` carries
                what the profile's `.claude.json` claims, if anything.
    UNKNOWN     no token at all.
    """
    timeout = timeout or DEFAULT_TIMEOUT
    tok, src = quota.token()
    if not tok:
        return {"status": "UNKNOWN", "source": None, "token_fp": None, "account": None,
                "reason": "no OAuth token for this profile (%s); /login in this session"
                          % ", ".join(quota.keychain_services())}
    fp = quota.fingerprint(tok)
    cache = os.path.join(state_dir(), "profile-%s.json" % fp)
    hit = _read_json(cache)
    if hit and (hit.get("account") or {}).get("uuid"):
        acct = dict(hit["account"])
        acct["key"] = account_key(acct)
        return {"status": "RESOLVED", "source": src, "token_fp": fp, "account": acct,
                "reason": None}
    try:
        acct = fetch_profile(tok, timeout)
    except urllib.error.HTTPError as e:
        reason = "HTTP %d from the profile endpoint%s" % (
            e.code, " (token expired? /login)" if e.code in (401, 403) else "")
    except Exception as e:                                     # noqa: BLE001
        reason = "%s: %s" % (type(e).__name__, e)
    else:
        try:
            _write_json(cache, {"at": time.time(), "account": acct})
        except OSError:
            pass
        acct = dict(acct)
        acct["key"] = account_key(acct)
        return {"status": "RESOLVED", "source": src, "token_fp": fp, "account": acct,
                "reason": None}
    claim = local_account()
    if claim:
        claim = dict(claim)
        claim["key"] = account_key(claim)
    return {"status": "UNVERIFIED", "source": src, "token_fp": fp, "account": claim,
            "reason": reason}


def token_fingerprint():
    tok, _ = quota.token()
    return quota.fingerprint(tok) if tok else None


# --------------------------------------------------------------------- usage

def slim(rows):
    return [{"kind": r["kind"], "percent": float(r["percent"]),
             "resets_at": r.get("resets_at")} for r in rows]


def seconds_until(iso):
    minutes = quota.minutes_until(iso)
    return None if minutes is None else minutes * 60.0


def all_reset(windows):
    dated = [seconds_until(w.get("resets_at")) for w in windows]
    dated = [s for s in dated if s is not None]
    return bool(dated) and all(s < 0 for s in dated)


def read_usage(ident, max_age):
    """(windows, age_seconds, note). `windows` is None when nothing is readable.

    The reading belongs to the token's owner whether or not that owner could
    be named, so an UNVERIFIED identity still gets a figure -- filed under the
    token's fingerprint instead of the account.
    """
    acct = ident.get("account") if ident.get("status") == "RESOLVED" else None
    key = clean_id(acct["key"]) if acct else "fp-%s" % ident.get("token_fp")
    cache = os.path.join(state_dir(), "usage-%s.json" % key)
    hit = _read_json(cache)
    now = time.time()
    if hit and hit.get("windows") and now - float(hit.get("at", 0)) <= max_age \
            and not all_reset(hit["windows"]):
        return hit["windows"], now - float(hit["at"]), None
    payload, src, err, age, _note, _fp = quota.fetch(fresh=True)
    if payload is not None:
        rows = slim(quota.limits(payload))
        if not rows:
            return None, None, "the usage endpoint returned no windows"
        if src == "stale cache":
            return rows, age, ("the usage endpoint is throttling; this figure is "
                               "%.0fs old" % (age or 0))
        try:
            _write_json(cache, {"at": now, "windows": rows})
        except OSError:
            pass
        return rows, 0.0, None
    if hit and hit.get("windows") and not all_reset(hit["windows"]):
        old = now - float(hit.get("at", 0))
        return hit["windows"], old, "%s; this figure is %.0fs old" % (err, old)
    return None, None, err


# --------------------------------------------------------------------- state

def new_state(sid, threshold, cwd):
    ctx = profile_context()
    return {"version": 1, "session_id": sid, "pid": os.environ.get("CLAUDE_PID"),
            "config_dir": ctx["config_dir"], "profile_kind": ctx["kind"],
            "cwd": cwd, "threshold": float(threshold), "status": "armed",
            "armed_at": stamp(), "current": None, "token_fp": None, "opened_on": None,
            "accounts": {}, "order": [], "trail": [], "history": [],
            "last_tick": 0, "last_usage_check": 0, "checkpoint": None}


def note_account(state, ident):
    """File the account under its key; returns (key, changed)."""
    acct = ident.get("account")
    if ident.get("status") != "RESOLVED" or not acct:
        return state.get("current"), False
    key = acct["key"]
    entry = state["accounts"].setdefault(key, {"first_seen": stamp()})
    entry.update({"email": acct.get("email"), "org": acct.get("org"),
                  "uuid": acct.get("uuid"), "org_uuid": acct.get("org_uuid")})
    if key not in state["order"]:
        state["order"].append(key)
    previous = state.get("current")
    changed = bool(previous) and previous != key
    if changed:
        left = state["accounts"].get(previous)
        if left is not None and not left.get("left_at"):
            left["left_at"] = stamp()
            left.setdefault("left_reason", "account switched")
        entry.pop("left_at", None)
        entry.pop("left_reason", None)
        state["history"].append({"at": stamp(), "event": "account changed",
                                 "from": previous, "to": key})
    state["current"] = key
    if not state.get("opened_on"):
        state["opened_on"] = key
    return key, changed


def note_reading(state, key, windows, event):
    if not key or not windows:
        return
    entry = state["accounts"].setdefault(key, {"first_seen": stamp()})
    entry["last_read"] = {"at": time.time(), "windows": windows}
    state["trail"].append({"at": stamp(), "account": key, "event": event,
                           "windows": [[w["kind"], w["percent"]] for w in windows]})
    del state["trail"][:-TRAIL_CAP]


def measure(state, max_age=USAGE_SECONDS, timeout=None, event="read"):
    """One full reading against `state`; mutates it, does not save it.

    Returns {verdict, changed, ident, windows, age, note, blocking, previous}.
    """
    result = {"verdict": "UNKNOWN", "changed": False, "windows": None, "age": None,
              "note": None, "blocking": [], "previous": state.get("current")}
    ident = identity(timeout)
    result["ident"] = ident
    if ident["status"] == "UNKNOWN":
        result["note"] = ident.get("reason")
        return result
    fp_moved = bool(state.get("token_fp")) and ident["token_fp"] != state["token_fp"]
    key, changed = note_account(state, ident)
    result["changed"] = changed
    if ident["status"] == "UNVERIFIED" and not fp_moved and state.get("current"):
        # Same token as the last verified read: the account did not change,
        # whatever the endpoint is refusing to say today.
        key = state["current"]
    elif ident["status"] == "UNVERIFIED":
        key = None
    state["token_fp"] = ident["token_fp"]
    windows, age, note = read_usage(ident, 0 if changed else max_age)
    threshold = state["threshold"]
    if windows and age and any(w["percent"] >= threshold - NEAR_BAND for w in windows):
        again, again_age, again_note = read_usage(ident, min(max_age, FRESH_SECONDS))
        if again:
            windows, age, note = again, again_age, again_note
    result.update(windows=windows, age=age, note=note)
    now = time.time()
    state["last_tick"] = now
    if not windows:
        return result
    state["last_usage_check"] = now
    if not age or changed:
        note_reading(state, key, windows, "account changed" if changed else event)
    result["blocking"] = [w for w in windows if w["percent"] >= threshold]
    result["verdict"] = "PAUSE" if result["blocking"] else "GO"
    return result


# ------------------------------------------------------------------- reports

def duration(seconds):
    if seconds is None:
        return "?"
    if seconds < 0:
        return "%s ago" % duration(-seconds)
    minutes = int(seconds // 60)
    if minutes < 60:
        return "%dm" % minutes
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return "%dh%02dm" % (hours, minutes)
    return "%dd%02dh" % divmod(hours, 24)


def local_time(iso):
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%a %H:%M")
    except (ValueError, TypeError):
        return "?"


def window_lines(windows, threshold=None):
    lines = []
    for w in windows:
        left = seconds_until(w.get("resets_at"))
        mark = "  <- at or over %.0f%%" % threshold \
            if threshold is not None and w["percent"] >= threshold else ""
        when = "resets %s (%s)" % (
            local_time(w.get("resets_at")),
            "in %s" % duration(left) if left is not None and left >= 0 else duration(left)) \
            if w.get("resets_at") else "no reset time"
        lines.append("  %-14s %5.1f%%  %s%s" % (w["kind"], w["percent"], when, mark))
    return lines


def who(acct):
    if not acct:
        return "unknown account"
    org = " [%s]" % acct["org"] if acct.get("org") else ""
    return "%s%s" % (acct.get("email") or acct.get("uuid") or "?", org)


def report(state, result, title):
    ident = result["ident"]
    lines = ["ktkit quota-handoff -- %s" % title]
    if ident["status"] == "UNKNOWN":
        lines.append("  account: UNKNOWN -- %s" % ident.get("reason"))
        lines.append("  Not the same as exhausted: nothing is paused on this.")
        return "\n".join(lines)
    acct_line = "  account: %s" % who(ident.get("account"))
    if ident["status"] == "UNVERIFIED":
        acct_line += "  (UNVERIFIED: %s; shown from the profile's .claude.json)" % ident["reason"]
    lines.append(acct_line)
    ctx = profile_context()
    lines.append("  profile: %s   credential: %s" % (ctx["kind"], ident.get("source")))
    opened = state.get("opened_on")
    if opened and state.get("current") and opened != state["current"]:
        lines.append("  label-drift: this session opened on %s; it is now signed in as %s"
                     % (who(state["accounts"].get(opened)), who(ident.get("account"))))
    if result["windows"]:
        lines += window_lines(result["windows"], state.get("threshold"))
        age = result["age"] or 0
        lines.append("  figure: %s" % ("read now" if age < 1 else "%.0fs old" % age))
    if result["note"]:
        lines.append("  note: %s" % result["note"])
    if not result["windows"]:
        lines.append("  usage: UNKNOWN. Not the same as exhausted: nothing is paused on this.")
    return "\n".join(lines)


def accounts_table(state):
    lines = []
    for key in state.get("order", []):
        entry = state["accounts"].get(key) or {}
        tag = "here" if key == state.get("current") else \
            "left %s (%s)" % (entry.get("left_at") or "?", entry.get("left_reason") or "?")
        lines.append("  %s -- %s" % (who(entry), tag))
        read = entry.get("last_read")
        if not read:
            lines.append("      no reading")
            continue
        old = time.time() - float(read["at"])
        for w in read["windows"]:
            left = seconds_until(w.get("resets_at"))
            if left is not None and left < 0:
                when = "reset %s -- this window is back" % duration(left)
            elif left is not None:
                when = "resets %s (in %s)" % (local_time(w["resets_at"]), duration(left))
            else:
                when = "no reset time"
            lines.append("      %-14s %5.1f%% read %s ago; %s"
                         % (w["kind"], w["percent"], duration(old), when))
    return lines


# --------------------------------------------------------------- checkpoints

def repo_root(cwd):
    try:
        out = subprocess.check_output(["git", "-C", cwd, "rev-parse", "--show-toplevel"],
                                      stderr=subprocess.DEVNULL, timeout=10)
        return out.decode("utf-8").strip(), True
    except Exception:                                          # noqa: BLE001
        return os.path.abspath(cwd), False


def git_facts(root):
    def run(*args):
        try:
            return subprocess.check_output(("git", "-C", root) + args,
                                           stderr=subprocess.DEVNULL,
                                           timeout=10).decode("utf-8").strip()
        except Exception:                                      # noqa: BLE001
            return ""
    dirty = run("status", "--short").splitlines()
    return {"branch": run("rev-parse", "--abbrev-ref", "HEAD") or "?",
            "head": run("rev-parse", "--short", "HEAD") or "?", "dirty": dirty}


def checkpoint_path(state):
    """`<root>/.claude/claude/quota/<date>-<sid8>/pause.md`, root-relative too."""
    root, _ = repo_root(state.get("cwd") or os.getcwd())
    day = (state.get("armed_at") or stamp())[:10].replace("-", "")
    rel = os.path.join(".claude", "claude", "quota",
                       "%s-%s" % (day, (state.get("session_id") or "session")[:8]), "pause.md")
    return root, rel


def skeleton(state, result):
    root, is_git = repo_root(state.get("cwd") or os.getcwd())
    ident = result["ident"]
    out = ["## Pause %s" % stamp(), "",
           "- account: %s (account_fp `%s`)" % (who(ident.get("account")), ident.get("token_fp")),
           "- profile: %s" % state.get("profile_kind")]
    for w in result["windows"] or []:
        left = seconds_until(w.get("resets_at"))
        out.append("- %s: %.1f%% -- resets %s (in %s)"
                   % (w["kind"], w["percent"], local_time(w.get("resets_at")), duration(left)))
    out.append("- threshold: %.0f%%" % state["threshold"])
    if is_git:
        facts = git_facts(root)
        out.append("- git: branch `%s`, HEAD `%s`, %d path(s) not committed"
                   % (facts["branch"], facts["head"], len(facts["dirty"])))
        state["git"] = {"branch": facts["branch"], "head": facts["head"]}
        if facts["dirty"]:
            out += ["", "Working tree at the pause (left as it is -- nothing is reverted):", "",
                    "```"] + facts["dirty"][:40] + ["```"]
    else:
        out.append("- git: n/a (not a repository)")
        state.pop("git", None)
    out += ["", "### Done", "",
            "%s what is finished and verified, one line each>" % FILL, "",
            "### In flight", "",
            "%s what was half-done when the session stopped, with the file it is in>" % FILL, "",
            "### Next", "",
            "%s the first thing to do on resume, as a command or a one-line instruction>" % FILL,
            ""]
    return "\n".join(out)


def last_pause_section(text):
    parts = re.split(r"(?m)^## Pause ", text)
    return parts[-1] if len(parts) > 1 else ""


# ------------------------------------------------------------------ commands

def require_session(sid):
    if not sid:
        raise SystemExit("quota-handoff: no session id (CLAUDE_CODE_SESSION_ID is unset). "
                         "Tracking belongs to a Claude Code session; `check` works without one.")


def cmd_check(sid, cwd, args=None):
    state = load_state(sid) or new_state(sid, DEFAULT_THRESHOLD, cwd)
    tracked = bool(sid) and os.path.exists(state_path(sid))
    result = measure(state, FRESH_SECONDS, event="check")
    if tracked:
        save_state(sid, state)
    tracking = "tracking %s at %.0f%%" % (state["status"], state["threshold"]) \
        if tracked else "not tracking this session"
    print(report(state, result, "check (%s)" % tracking))
    return EXIT_GO


def valid_threshold(at):
    """A percentage a window can reach: above 0, at most 100. `nan` is not one."""
    if at is None:
        return None
    at = float(at)
    if not 0 < at <= 100:
        raise ValueError("--at takes a percentage above 0 and at most 100, got %r" % at)
    return at


def cmd_arm(sid, cwd, at=None):
    require_session(sid)
    at = valid_threshold(at)
    state = load_state(sid)
    fresh = state is None or state.get("status") == "disarmed"
    if state is None:
        state = new_state(sid, at or DEFAULT_THRESHOLD, cwd)
    if at:
        state["threshold"] = float(at)
    state.setdefault("pid", os.environ.get("CLAUDE_PID"))
    result = measure(state, FRESH_SECONDS, event="arm")
    if result["ident"]["status"] == "UNKNOWN":
        print(report(state, result, "not armed"))
        return EXIT_UNKNOWN
    if state.get("status") in (None, "disarmed", "armed"):
        state["status"] = "armed"
    elif result["verdict"] == "GO":
        # A bare call on a paused session is a re-measure: clear means carry on.
        resume_state(sid, state, result, "re-measured on request: every window under %.0f%%"
                     % state["threshold"])
    if result["verdict"] == "PAUSE" and state["status"] == "armed":
        if fresh:
            # Over the line before anything started: no work to checkpoint.
            state["status"] = "paused"
            state["history"].append({"at": stamp(), "event": "paused at arm"})
        else:
            # Re-armed mid-work under a lower line: the work in flight still
            # needs its checkpoint, so this is a trip, not a pause.
            state["status"] = "triggered"
            state["history"].append({"at": stamp(), "event": "triggered at re-arm"})
    save_state(sid, state)
    title = "tracking %s at %.0f%%" % ("on" if fresh else "refreshed", state["threshold"])
    print(report(state, result, title))
    if _fallback_in_use:
        print("  warning: %s." % FALLBACK_NOTE)
    if state["status"] == "paused":
        print("  Already at or over the threshold: start nothing. /login to another "
              "account, or wait for the reset.")
    elif state["status"] == "triggered":
        print("  At or over the new threshold: pause now -- follow %s" % pause_guide())
    return EXIT_GO


def cmd_status(sid, cwd, args=None):
    state = load_state(sid)
    if not state:
        print("ktkit quota-handoff -- status\n  This session is not tracked. "
              "`/ktkit:quota-handoff` starts tracking it.")
        return EXIT_GO
    print("ktkit quota-handoff -- status: %s at %.0f%% since %s (%s)"
          % (state["status"], state["threshold"], state.get("armed_at"),
             state.get("profile_kind")))
    print("\n".join(accounts_table(state)) or "  no account read yet")
    if state.get("checkpoint"):
        print("  checkpoint: %s" % state["checkpoint"])
    trail = state.get("trail", [])[-10:]
    if trail:
        print("  last readings (percentage points; the account is shared with every "
              "other session on it):")
        for row in trail:
            acct = state["accounts"].get(row["account"]) or {}
            print("    %s  %-22s %s  %s" % (
                row["at"], (acct.get("email") or "?")[:22], row["event"],
                "  ".join("%s %.0f%%" % (k, p) for k, p in row["windows"])))
    return EXIT_GO


def cmd_off(sid, cwd, args=None):
    state = load_state(sid)
    if not state:
        print("ktkit quota-handoff -- off\n  This session was not tracked.")
        return EXIT_GO
    state["status"] = "disarmed"
    state["history"].append({"at": stamp(), "event": "disarmed"})
    save_state(sid, state)
    if state.get("pid"):
        try:
            os.remove(pid_marker(state["pid"]))
        except OSError:
            pass
    print("ktkit quota-handoff -- off\n  Tracking stopped. A running watcher exits at its "
          "next tick.")
    return EXIT_GO


def cmd_whoami(sid, cwd, args=None):
    ident = identity()
    ctx = profile_context()
    print(json.dumps({"status": ident["status"], "account": ident.get("account"),
                      "account_fp": ident.get("token_fp"), "credential": ident.get("source"),
                      "profile": ctx, "reason": ident.get("reason")},
                     ensure_ascii=False, indent=1))
    return EXIT_UNKNOWN if ident["status"] == "UNKNOWN" else EXIT_GO


def cmd_guard(sid, cwd, args=None):
    require_session(sid)
    state = load_state(sid)
    if not state or state.get("status") == "disarmed":
        print(json.dumps({"verdict": "UNKNOWN", "reason": "this session is not tracked"}))
        return EXIT_UNKNOWN
    result = measure(state, USAGE_SECONDS, event="guard")
    if result["verdict"] == "PAUSE" and state["status"] == "armed":
        state["status"] = "triggered"
    save_state(sid, state)
    print(json.dumps({"verdict": "ACCOUNT_CHANGED" if result["changed"] and
                      result["verdict"] == "GO" else result["verdict"],
                      "status": state["status"], "account": who(result["ident"].get("account")),
                      "windows": result["windows"], "age_seconds": result["age"],
                      "blocking": [w["kind"] for w in result["blocking"]],
                      "note": result["note"]}, ensure_ascii=False))
    if result["verdict"] == "PAUSE":
        return EXIT_PAUSE
    if result["verdict"] == "UNKNOWN":
        return EXIT_UNKNOWN
    return EXIT_CHANGED if result["changed"] else EXIT_GO


def cmd_pause(sid, cwd, args=None):
    """Write the machine half of the checkpoint; the model fills three fields."""
    require_session(sid)
    state = load_state(sid) or new_state(sid, DEFAULT_THRESHOLD, cwd)
    result = measure(state, USAGE_SECONDS, event="pause")
    if result["ident"]["status"] == "UNKNOWN":
        print(report(state, result, "pause"))
        return EXIT_UNKNOWN
    root, rel = checkpoint_path(state)
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    head = "" if os.path.exists(path) else (
        "# Quota pause -- session %s\n\nOne section per pause, newest last. Paths are "
        "relative to `%s`.\n\n" % ((sid or "")[:8], os.path.basename(root) or root))
    with io.open(path, "a", encoding="utf-8") as fh:
        fh.write(head + skeleton(state, result) + "\n")
    state["status"] = "triggered"
    state["checkpoint"] = rel
    state["checkpoint_root"] = root
    state["history"].append({"at": stamp(), "event": "pause requested"})
    save_state(sid, state)
    print("ktkit quota-handoff -- pause\n  checkpoint: %s\n  Fill the three `%s ...>` "
          "fields under the newest `## Pause`, then run `paused`." % (path, FILL))
    return EXIT_GO


def cmd_paused(sid, cwd, args=None):
    require_session(sid)
    state = load_state(sid)
    if not state or not state.get("checkpoint"):
        print("ktkit quota-handoff -- paused\n  No checkpoint on record: run `pause` first.")
        return EXIT_UNKNOWN
    path = os.path.join(state.get("checkpoint_root") or "", state["checkpoint"])
    try:
        with io.open(path, encoding="utf-8") as fh:
            section = last_pause_section(fh.read())
    except (OSError, IOError) as e:
        print("ktkit quota-handoff -- paused\n  Cannot read %s: %s" % (path, e))
        return EXIT_UNKNOWN
    if FILL in section:
        print("ktkit quota-handoff -- paused\n  %s still has an unfilled `%s ...>` field."
              % (path, FILL))
        return EXIT_UNKNOWN
    state["status"] = "paused"
    current = state["accounts"].get(state.get("current") or "")
    if current is not None:
        current["left_reason"] = "reached the threshold"
    state["history"].append({"at": stamp(), "event": "paused"})
    save_state(sid, state)
    print("ktkit quota-handoff -- paused at %.0f%%\n  checkpoint: %s"
          % (state["threshold"], path))
    print("\n".join(accounts_table(state)))
    print("  Two ways out, whichever comes first:\n"
          "    wait   -- the watcher wakes this session when the window resets\n"
          "    switch -- /login to another account here; the watcher sees it within "
          "%ds\n  Live figures for accounts not listed as `here`: run `cswap list` in a "
          "terminal." % AWAIT_INTERVAL)
    return EXIT_GO


def resume_state(sid, state, result, reason):
    state["status"] = "armed"
    state["history"].append({"at": stamp(), "event": "resumed", "reason": reason})
    if state.get("checkpoint"):
        path = os.path.join(state.get("checkpoint_root") or "", state["checkpoint"])
        try:
            with io.open(path, "a", encoding="utf-8") as fh:
                fh.write("\n## Resume %s -- account %s\n\n%s\n" % (
                    stamp(), who(result["ident"].get("account")), reason))
        except (OSError, IOError):
            pass
    save_state(sid, state)


def cmd_resume(sid, cwd, checkpoint=None):
    require_session(sid)
    state = load_state(sid)
    if not state:
        state = new_state(sid, DEFAULT_THRESHOLD, cwd)
    if checkpoint:
        full = os.path.abspath(checkpoint)
        root, _ = repo_root(cwd)
        state["checkpoint_root"] = root
        state["checkpoint"] = os.path.relpath(full, root)
    result = measure(state, 0, event="resume")
    if result["verdict"] != "GO":
        save_state(sid, state)
        print(report(state, result, "resume refused: %s" % (
            "still at or over the threshold" if result["verdict"] == "PAUSE"
            else "the windows could not be read")))
        return EXIT_PAUSE if result["verdict"] == "PAUSE" else EXIT_UNKNOWN
    recorded = state.get("git")
    resume_state(sid, state, result, "every window under %.0f%%" % state["threshold"])
    print(report(state, result, "resume: clear to continue"))
    if state.get("checkpoint"):
        print("  checkpoint: %s" % os.path.join(state.get("checkpoint_root") or "",
                                                state["checkpoint"]))
    if recorded:
        now = git_facts(state.get("checkpoint_root") or cwd)
        same = (now["branch"], now["head"]) == (recorded["branch"], recorded["head"])
        print("  git: paused on `%s` at `%s`; now `%s` at `%s`%s" % (
            recorded["branch"], recorded["head"], now["branch"], now["head"],
            "" if same else "  <- DIFFERENT: rule on it before touching anything"))
    return EXIT_GO


def cmd_await(sid, cwd, interval=AWAIT_INTERVAL, once=False):
    """Sleep until the paused session may carry on, then exit.

    The exit is the signal: a finished background command wakes the session.
    A tick costs one local credential read and no network. The usage endpoint
    is consulted only when the account changed or a window's reset time has
    passed -- never on a clock of its own.
    """
    require_session(sid)
    next_usage = 0.0
    while True:
        state = load_state(sid)
        if not state or state.get("status") != "paused":
            print("%s  not paused (%s); nothing to await"
                  % (stamp(), (state or {}).get("status", "untracked")), flush=True)
            return EXIT_GO
        now = time.time()
        fp = token_fingerprint()
        moved = bool(fp) and fp != state.get("token_fp")
        entry = state["accounts"].get(state.get("current") or "") or {}
        windows = (entry.get("last_read") or {}).get("windows") or []
        over = [w for w in windows if w["percent"] >= state["threshold"]]
        waits = [seconds_until(w.get("resets_at")) for w in over]
        waits = [w for w in waits if w is not None]
        due = (not over) or (bool(waits) and max(waits) + RESET_MARGIN <= 0) or not waits
        if moved or (due and now >= next_usage):
            result = measure(state, 0, event="await")
            next_usage = now + USAGE_SECONDS
            if result["verdict"] == "GO":
                reason = ("account changed to %s" % who(result["ident"].get("account"))
                          if result["changed"] else "every window under %.0f%%"
                          % state["threshold"])
                resume_state(sid, state, result, reason)
                print("%s  RESUMED -- %s. %s" % (stamp(), reason, "  ".join(
                    "%s %.0f%%" % (w["kind"], w["percent"]) for w in result["windows"])),
                      flush=True)
                if state.get("checkpoint"):
                    print("Continue the paused work; the checkpoint is %s"
                          % os.path.join(state.get("checkpoint_root") or "",
                                         state["checkpoint"]), flush=True)
                return EXIT_GO
            save_state(sid, state)
            print("%s  still paused on %s: %s" % (
                stamp(), who(result["ident"].get("account")),
                result["note"] if not result["windows"] else "  ".join(
                    "%s %.0f%%" % (w["kind"], w["percent"]) for w in result["windows"])),
                  flush=True)
        if once:
            return EXIT_PAUSE
        time.sleep(interval)


# ---------------------------------------------------------------------- hook

def _emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))


def _context(event, text):
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def pause_guide():
    root = os.environ.get("CLAUDE_PLUGIN_ROOT") or PLUGIN_ROOT
    return os.path.join(root, "skills", "quota-handoff", "references", "pause.md")


def self_command():
    return 'python3 "%s"' % os.path.join(
        os.environ.get("CLAUDE_PLUGIN_ROOT") or PLUGIN_ROOT, "scripts", "quota_session.py")


def trip_text(result, state, in_subagent):
    hot = ", ".join("%s %.0f%%" % (w["kind"], w["percent"]) for w in result["blocking"])
    head = "[ktkit quota] PAUSE -- %s is at %s (threshold %.0f%%)." % (
        who(result["ident"].get("account")), hot, state["threshold"])
    if in_subagent:
        return head + (" Finish the step you are on, start nothing new, and return to "
                       "the lead; the lead writes the checkpoint.")
    return head + (" Start nothing new, let in-flight work finish, revert nothing. "
                   "Then follow %s -- its commands run as `%s <verb>`."
                   % (pause_guide(), self_command()))


def intercept(payload, sid):
    """Answer `check`, `status`, `off` and the bare call without a model turn.

    A blocked prompt is never sent, so the answer costs no tokens at all. Any
    other argument -- `pause`, `resume`, `--help`, something unknown -- falls
    through to the skill, which handles every verb on its own.
    """
    if os.environ.get("KTKIT_QUOTA_NO_INTERCEPT"):
        return None
    match = INTERCEPT.match(payload.get("prompt") or "")
    if not match:
        return None
    words = (match.group(1) or "").split()
    cwd = payload.get("cwd") or os.getcwd()
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            if not words:
                cmd_arm(sid, cwd)
            elif len(words) == 2 and words[0] == "--at":
                cmd_arm(sid, cwd, float(words[1]))
            elif words in (["check"], ["status"], ["off"]):
                {"check": cmd_check, "status": cmd_status, "off": cmd_off}[words[0]](sid, cwd)
            else:
                return None
    except (SystemExit, ValueError):
        return None
    return buf.getvalue().rstrip() + "\n(answered by the hook: no model turn was spent)"


def hook_main(payload):
    global DEFAULT_TIMEOUT
    event = payload.get("hook_event_name") or ""
    sid = session_id(payload)
    # Inside a hook every network read is short, including the ones a command
    # answered by `intercept` makes: a hook killed by its own timeout lets the
    # prompt through to the model, which is the cost the hook exists to avoid.
    quota.TIMEOUT = HOOK_TIMEOUT
    DEFAULT_TIMEOUT = HOOK_TIMEOUT
    if event == "UserPromptSubmit":
        text = intercept(payload, sid)
        if text is not None:
            _emit({"decision": "block", "reason": text,
                   "hookSpecificOutput": {"hookEventName": event,
                                          "suppressOriginalPrompt": True}})
            return 0
    state = load_state(sid)
    if not state or state.get("status") == "disarmed":
        return 0
    status = state["status"]
    in_subagent = bool(payload.get("agent_id"))

    if event == "PreToolUse" and payload.get("tool_name") == "Bash":
        # A Bash call is never measured here: only one that starts routed work -- `codex exec`, `route.py run` --
        # is refused, and only on a status already set. The lead spends Claude to start it and to read its reply.
        command = (payload.get("tool_input") or {}).get("command") or ""
        if status in ("triggered", "paused") and STARTS_WORK.search(command):
            _emit({"hookSpecificOutput": {
                "hookEventName": event, "permissionDecision": "deny",
                "permissionDecisionReason": "[ktkit quota] paused at the threshold: no new Codex call or "
                                            "routed run may start. Follow %s." % pause_guide()}})
        return 0

    if event == "Stop":
        if status == "triggered" and not payload.get("stop_hook_active") and not in_subagent:
            _emit({"decision": "block", "reason": "[ktkit quota] a pause was triggered and "
                   "no checkpoint is recorded yet. Follow %s before stopping." % pause_guide()})
        return 0
    if event not in ("UserPromptSubmit", "PreToolUse", "PostToolUse"):
        return 0

    now = time.time()
    last = max(float(state.get("last_tick", 0)), tick_time(sid))
    if event == "PostToolUse" and now - last < IDENTITY_DEBOUNCE:
        return 0
    fp = token_fingerprint()
    moved = bool(fp) and fp != state.get("token_fp")
    due = now - float(state.get("last_usage_check", 0)) >= USAGE_SECONDS
    if not moved and not due:
        touch_tick(sid)
        if event == "PreToolUse" and status in ("triggered", "paused"):
            _emit({"hookSpecificOutput": {
                "hookEventName": event, "permissionDecision": "deny",
                "permissionDecisionReason": "[ktkit quota] paused at the threshold: no new "
                                            "subagent may start."}})
        return 0

    result = measure(state, USAGE_SECONDS, timeout=HOOK_TIMEOUT, event=event)
    verdict = result["verdict"]
    if verdict == "PAUSE" and status == "armed":
        state["status"] = "triggered"
        state["history"].append({"at": stamp(), "event": "triggered"})
        save_state(sid, state)
        text = trip_text(result, state, in_subagent)
        if event == "PreToolUse":
            _emit({"hookSpecificOutput": {"hookEventName": event, "permissionDecision": "deny",
                                          "permissionDecisionReason": text}})
        else:
            _emit(_context(event, text))
        return 0
    if verdict == "GO" and status in ("triggered", "paused"):
        reason = ("account changed to %s" % who(result["ident"].get("account"))
                  if result["changed"] else "every window under %.0f%%" % state["threshold"])
        resume_state(sid, state, result, reason)
        if event != "PreToolUse":
            where = " The checkpoint is %s." % os.path.join(
                state.get("checkpoint_root") or "", state["checkpoint"]) \
                if state.get("checkpoint") else ""
            _emit(_context(event, "[ktkit quota] RESUMED -- %s. %s.%s" % (
                reason, "  ".join("%s %.0f%%" % (w["kind"], w["percent"])
                                  for w in result["windows"]), where)))
        return 0
    save_state(sid, state)
    if verdict == "PAUSE":
        text = "[ktkit quota] still paused: %s is at %s." % (
            who(result["ident"].get("account")),
            ", ".join("%s %.0f%%" % (w["kind"], w["percent"]) for w in result["blocking"]))
        if event == "PreToolUse":
            _emit({"hookSpecificOutput": {"hookEventName": event, "permissionDecision": "deny",
                                          "permissionDecisionReason": text}})
        elif event == "UserPromptSubmit":
            _emit(_context(event, text + " Start no new work; /login to another account "
                                         "or wait for the reset."))
        return 0
    if verdict == "GO" and result["changed"] and event != "PreToolUse":
        previous = state["accounts"].get(result["previous"] or "") or {}
        _emit(_context(event, "[ktkit quota] account changed: %s -> %s. %s. Tracking follows "
                              "the new account." % (
                                  who(previous), who(result["ident"].get("account")),
                                  "  ".join("%s %.0f%%" % (w["kind"], w["percent"])
                                            for w in result["windows"]))))
    return 0


# ----------------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="quota_session.py",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Track the subscription windows of the account this session is on.",
        epilog="commands:\n"
               "  arm [--at PCT]   measure and track this session (also the default)\n"
               "  check            measure only\n"
               "  status           every account this session went through\n"
               "  off              stop tracking\n"
               "  guard            GO 0 / PAUSE 3 / ACCOUNT_CHANGED 4 / UNKNOWN 2\n"
               "  pause | paused   write the checkpoint, then record it as filled\n"
               "  await [--interval S]  wait for a reset or another account\n"
               "  resume [FILE]    measure again and carry on if clear\n"
               "  whoami           which account this credential belongs to\n"
               "  hook             the plugin's hook entry")
    sub = ap.add_subparsers(dest="cmd")
    arm = sub.add_parser("arm")
    arm.add_argument("--at", type=float, default=None, metavar="PCT")
    for name in ("check", "status", "off", "whoami", "guard", "pause", "paused", "hook"):
        sub.add_parser(name)
    res = sub.add_parser("resume")
    res.add_argument("checkpoint", nargs="?")
    wait = sub.add_parser("await")
    wait.add_argument("--interval", type=float, default=AWAIT_INTERVAL)
    wait.add_argument("--once", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    sid, cwd = session_id(), os.getcwd()
    if a.cmd == "hook":
        try:
            payload = json.load(sys.stdin)
        except ValueError:
            return 0
        return hook_main(payload if isinstance(payload, dict) else {})
    if a.cmd in (None, "arm"):
        try:
            return cmd_arm(sid, cwd, getattr(a, "at", None))
        except ValueError as e:
            print("quota-handoff: %s" % e)
            return EXIT_UNKNOWN
    if a.cmd == "resume":
        return cmd_resume(sid, cwd, a.checkpoint)
    if a.cmd == "await":
        return cmd_await(sid, cwd, a.interval, a.once)
    return {"check": cmd_check, "status": cmd_status, "off": cmd_off, "whoami": cmd_whoami,
            "guard": cmd_guard, "pause": cmd_pause, "paused": cmd_paused}[a.cmd](sid, cwd)


if __name__ == "__main__":
    sys.exit(main())
