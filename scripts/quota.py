#!/usr/bin/env python3
"""How much of the subscription window is left, from the source `/usage` reads.

An earlier round of this work concluded that a run cannot know its remaining
quota, and designed around that: the user would supply a ceiling and the run
would meter itself against the session transcript. That conclusion was wrong,
and the cost of being wrong was a run that spent 15.2M tokens and returned no
verdict at all.

The number is served by the same authenticated endpoint the `/usage` command
reads:

    GET https://api.anthropic.com/api/oauth/usage

It answers with a `limits` array -- one row per active window, each carrying a
`kind`, a `percent`, a `severity` and a `resets_at`. That is the whole gate: a
run about to spend an hour of agents can ask whether the window it would spend
into has room, and when it would refill if not.

    quota.py                 human-readable, one line per window
    quota.py --json          the parsed limits, for a gate to branch on
    quota.py --gate <pct>    exit 1 when the session window is at or above <pct>
    quota.py --gate <pct> --all-windows
                             ... or when any weekly window is (`/ktkit:chain`)

Credentials, in order: `CLAUDE_CODE_OAUTH_TOKEN`, then the macOS keychain item
of the profile this process runs in, then that profile's `.credentials.json`.
"The profile this process runs in" is resolved exactly as Claude Code resolves
it, because the first version did not: it always read the unsuffixed item
`Claude Code-credentials`, and under Orca or `cswap run` -- both export
`CLAUDE_CONFIG_DIR` -- Claude Code keeps its login in
`Claude Code-credentials-<sha256(NFC(dir))[:8]>`. Every gate in such a session
was branching on the percentage of whichever account was signed in to the
default profile. See `keychain_services`.

The token is re-read on every call, never remembered, so a `/login` to another
account mid-session is seen by the very next call. The token is read, used as a
bearer header, and never printed -- not in output, not in an error, not in a
debug line. What is printed is `account_fp`, the first 16 hex of its sha256,
so a reader can tell two accounts' figures apart without seeing either token.

Unreachable is **not** the same as exhausted. No network, an expired token, an
endpoint that moved: each reports `SKIP` with the reason and exits 0, because a
gate that blocks a run on its own inability to check is worse than no gate. Only
a real percentage at or above the threshold is a stop.

**Percent is the unit, and it stays the unit.** An earlier draft converted the
percentage into tokens so a run could predict whether it would fit -- which meant
measuring how many tokens one percent buys, and that figure is only valid for the
account and tier it was measured on. Signing in with a different account moved
this machine from 94% used to 6% mid-investigation; a stored conversion would
have survived that and been wrong. So there is no conversion, no calibration and
no stored ratio. A run reads the percentage when it needs it, and reads it again
at the next boundary. What the last step actually cost, in percent, is the only
estimate needed for the next one.

The answer is cached for `CACHE_SECONDS`, and that is not an optimisation. The
endpoint rate-limits: probing it four times inside a minute while testing this
script returned `HTTP 429`. A gate consulted at every step boundary would do
exactly that, so a fresh read happens at most once a minute and every check in
between is served from a file in the system temp directory. `--fresh` forces a
read; a cached row is labelled with its age so nothing reports a stale figure as
current.

The cache is keyed by `account_fp`, not by uid alone, and the token is resolved
**before** the cache is consulted. Keyed by uid, a `/login` to another account
kept serving the previous account's percentage for up to a minute, two sessions
on different accounts read each other's figures, and the 429 fallback could hand
a gate another account's stale answer. A new token is a cache miss by
construction. A token refresh on the same account costs one extra request; that
is the price of never having to decide whether two tokens are the same account.

Stdlib only, Python 3.9.
"""
import argparse
import hashlib
import json
import os
import io
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone

ENDPOINT = "https://api.anthropic.com/api/oauth/usage"
# A sixty-second cache has no business living in a permanent directory, and the
# first version's `~/.claude/` was worse than merely odd: Claude Code's own
# sandbox denies writes there, so every `store` failed, the cache never aged out
# of being empty, and every call went to the network -- which is the traffic the
# TTL exists to prevent, and which ends in the 429 whose fallback is a frozen
# cache. See `fix(quota)`.
#
# `gettempdir()` rather than a hard-coded path: it honours `TMPDIR` where a
# sandbox sets one and falls back to `/tmp` where nothing does, so the same line
# works inside the sandbox, outside it, and in CI. The uid and the account
# fingerprint in the name keep two users, and two accounts of one user, from
# reading each other's usage; the file is written 0600 for the same reason.
#
# Losing this cache on reboot costs exactly one HTTP request. That is the whole
# downside, and it is the right trade for a file that is stale after a minute.
# `KTKIT_QUOTA_CACHE` overrides the location. It exists so a test can point the
# script at a file it controls: the previous tests isolated by faking `HOME`,
# which worked only while the path was derived from it, and an isolation
# mechanism that breaks silently when the path moves is worse than none.
#
# The override replaces the path only. The fingerprint inside the file is still
# checked, so a test seeding it must seed the account it runs as.
CACHE_OVERRIDE = os.environ.get("KTKIT_QUOTA_CACHE")
CACHE_SECONDS = 60
KEYCHAIN_SERVICE = "Claude Code-credentials"
UA = "claude-cli/2.1.236"
TIMEOUT = 20


def _from_env():
    for var in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_OAUTH_TOKEN"):
        v = os.environ.get(var, "").strip()
        if v:
            return v, var
    return None, None


def _suffixed(value):
    """The keychain item Claude Code derives from a config dir string.

    The raw string as exported, NFC-normalised -- not a resolved path. Claude
    hashes what it was given, so `~/x` and the same path spelled out from the
    root are two different items.
    """
    digest = hashlib.sha256(
        unicodedata.normalize("NFC", value).encode("utf-8")).hexdigest()[:8]
    return "%s-%s" % (KEYCHAIN_SERVICE, digest)


def _is_default_dir(value):
    try:
        return (os.path.realpath(os.path.expanduser(value))
                == os.path.realpath(os.path.expanduser("~/.claude")))
    except (OSError, ValueError):
        return False


def keychain_services(env=None):
    """Keychain items to try, in order, for the profile this process runs in.

    Mirrors Claude Code 2.1.308's own resolution, read from its binary: a
    *defined* `CLAUDE_SECURESTORAGE_CONFIG_DIR` wins -- empty selects the
    unsuffixed default item, anything else its own suffixed item and nothing
    else, since that is the only store Claude reads there. Otherwise a set
    `CLAUDE_CONFIG_DIR` selects its suffixed item; otherwise the default.

    One fallback Claude does not have: `CLAUDE_CONFIG_DIR` naming `~/.claude`
    itself also tries the unsuffixed item, which holds the same profile's login
    for anyone who signed in before exporting the variable. It is never tried
    for any other directory -- that item belongs to another profile, and reading
    it is the bug this function exists to fix.
    """
    env = os.environ if env is None else env
    secure = env.get("CLAUDE_SECURESTORAGE_CONFIG_DIR")
    if secure is not None:
        return [_suffixed(secure)] if secure else [KEYCHAIN_SERVICE]
    config_dir = env.get("CLAUDE_CONFIG_DIR")
    if not config_dir:
        return [KEYCHAIN_SERVICE]
    services = [_suffixed(config_dir)]
    if _is_default_dir(config_dir):
        services.append(KEYCHAIN_SERVICE)
    return services


def credentials_file(env=None):
    """The plaintext store Claude Code uses where there is no keychain.

    Same precedence as `keychain_services`: `CLAUDE_SECURESTORAGE_CONFIG_DIR`
    when defined (empty meaning `~/.claude`), else `CLAUDE_CONFIG_DIR`, else
    `~/.claude`.
    """
    env = os.environ if env is None else env
    secure = env.get("CLAUDE_SECURESTORAGE_CONFIG_DIR")
    if secure is not None:
        base = secure or "~/.claude"
    else:
        base = env.get("CLAUDE_CONFIG_DIR") or "~/.claude"
    return os.path.join(os.path.expanduser(base), ".credentials.json")


def _from_keychain():
    if sys.platform != "darwin":
        return None, None
    for service in keychain_services():
        try:
            out = subprocess.check_output(
                ["security", "find-generic-password", "-s", service, "-w"],
                stderr=subprocess.DEVNULL, timeout=15)
        except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired):
            continue
        try:
            d = json.loads(out.decode("utf-8"))
        except ValueError:
            continue
        tok = (d.get("claudeAiOauth") or {}).get("accessToken")
        if tok:
            return tok, "keychain:%s" % service
    return None, None


def _from_file():
    p = credentials_file()
    if not os.path.isfile(p):
        return None, None
    try:
        with io.open(p, encoding="utf-8") as fh:
            d = json.load(fh)
    except (ValueError, IOError):
        return None, None
    tok = (d.get("claudeAiOauth") or {}).get("accessToken")
    return (tok, p) if tok else (None, None)


def token():
    for fn in (_from_env, _from_keychain, _from_file):
        tok, src = fn()
        if tok:
            return tok, src
    return None, None


def fingerprint(tok):
    """Which account a token belongs to, as far as the cache needs to know."""
    return hashlib.sha256(tok.encode("utf-8")).hexdigest()[:16]


def cache_path(fp):
    return CACHE_OVERRIDE or os.path.join(
        tempfile.gettempdir(), "ktkit-quota-%d-%s.json" % (os.getuid(), fp))


def _read_cache(fp):
    """(payload, age) for this account whatever its age, or (None, None).

    A file written for another fingerprint is a miss, even at the right path:
    the override shares one path between accounts, and so would any future bug
    in `cache_path`.
    """
    try:
        with io.open(cache_path(fp), encoding="utf-8") as fh:
            d = json.load(fh)
        if d.get("fp") != fp:
            return None, None
        return d["payload"], time.time() - float(d["at"])
    except Exception:                                          # noqa: BLE001
        return None, None


def cached(fp):
    """(payload, age_seconds) or (None, None). A cache miss is not an error."""
    payload, age = _read_cache(fp)
    if payload is not None and age <= CACHE_SECONDS:
        return payload, age
    return None, None


def store(payload, fp):
    """Write the cache. Returns None on success, or why it could not be written.

    A cache that cannot be written is not a failure of the read -- but it is not
    nothing either, and the first version swallowed it. On a machine whose
    sandbox denies writes under `~/.claude/`, every `store` fails, the cache
    stays frozen at whatever it held, and so **every** call goes to the network.
    That is precisely the traffic the cache exists to prevent, and it ends in the
    429 whose fallback is the frozen cache. Silent, self-reinforcing, and
    invisible until somebody reads a percentage from last week.

    So the reason is returned and surfaced as a note. It never blocks.
    """
    try:
        path = cache_path(fp)
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with io.open(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": time.time(), "fp": fp, "payload": payload}))
        os.replace(tmp, path)
        return None
    except Exception as e:                                     # noqa: BLE001
        return "%s: %s" % (type(e).__name__, e)


def expired(payload):
    """True when every dated row in the payload has already reset.

    The principled staleness test, and the only one that survives moving between
    accounts: a window whose `resets_at` has passed describes a window that no
    longer exists, whatever its percentage says. No fixed age threshold is used,
    for the same reason no token conversion is stored -- a number calibrated here
    is wrong on the next tier.

    A payload with no dated row at all is not judged expired; there is nothing to
    judge it by, and guessing would be the error this function prevents.
    """
    dated = [r for r in limits(payload) if r.get("minutes") is not None]
    return bool(dated) and all(r["minutes"] < 0 for r in dated)


def fetch(fresh=False):
    """(payload, source, error, age, cache_note, account_fp).

    Exactly one of payload/error is set. `cache_note` is why the cache could not
    be written, when it could not; it never makes the read a failure.

    The token comes first, the cache second. The other order served a cached
    percentage without knowing whose it was -- including when no token could be
    found at all, which now reports SKIP rather than somebody's last figure.
    """
    tok, src = token()
    if not tok:
        return None, None, ("no OAuth token found for this profile (%s): set "
                            "CLAUDE_CODE_OAUTH_TOKEN, or /login in this session"
                            % ", ".join(keychain_services())), None, None, None
    fp = fingerprint(tok)
    if not fresh:
        hit, age = cached(fp)
        if hit is not None:
            return hit, "cache (%s)" % src, None, age, None, fp
    req = urllib.request.Request(ENDPOINT, headers={
        "Authorization": "Bearer %s" % tok,
        "anthropic-beta": "oauth-2025-04-20",
        "User-Agent": UA,
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            payload = json.loads(r.read().decode("utf-8"))
        note = store(payload, fp)
        return payload, src, None, 0.0, note, fp
    except urllib.error.HTTPError as e:
        hint = {401: " (token expired? run /login)",
                403: " (token expired? run /login)",
                429: " (the endpoint rate-limits; this is why the answer is "
                     "cached for %ds)" % CACHE_SECONDS}.get(e.code, "")
        # A stale cache beats no answer when the reason is throttling -- but only
        # while it still describes a window that exists. Serving a payload whose
        # windows have all reset is worse than SKIP: SKIP is visibly a non-answer
        # and every caller here is built to continue past one, whereas a stale
        # percentage is indistinguishable from a current one and a gate will
        # branch on it.
        # Only this account's: another account's stale figure is not a lower
        # bound on anything here.
        stale, age = _read_cache(fp)
        if stale is not None:
            if expired(stale):
                return (None, src,
                        "HTTP %d from the usage endpoint%s, and the cached answer "
                        "is %.0fs old with every window already reset -- refusing "
                        "to report last window's percentage as this one's"
                        % (e.code, hint, age), None, None, fp)
            return stale, "stale cache", None, age, None, fp
        return (None, src, "HTTP %d from the usage endpoint%s" % (e.code, hint),
                None, None, fp)
    except Exception as e:                                     # noqa: BLE001
        return None, src, "%s: %s" % (type(e).__name__, e), None, None, fp


def minutes_until(iso):
    if not iso:
        return None
    try:
        return (datetime.fromisoformat(iso)
                - datetime.now(timezone.utc)).total_seconds() / 60.0
    except (ValueError, TypeError):
        return None


def limits(payload):
    """Normalise the `limits` array; fall back to the per-window objects."""
    rows = []
    for row in payload.get("limits") or []:
        if not isinstance(row, dict) or row.get("percent") is None:
            continue
        rows.append({"kind": row.get("kind") or row.get("group") or "?",
                     "percent": float(row["percent"]),
                     "severity": row.get("severity") or "unknown",
                     "resets_at": row.get("resets_at"),
                     "minutes": minutes_until(row.get("resets_at")),
                     "active": bool(row.get("is_active"))})
    if rows:
        return rows
    for key in ("five_hour", "seven_day"):
        w = payload.get(key)
        if isinstance(w, dict) and w.get("utilization") is not None:
            rows.append({"kind": key, "percent": float(w["utilization"]),
                         "severity": "unknown", "resets_at": w.get("resets_at"),
                         "minutes": minutes_until(w.get("resets_at")),
                         "active": True})
    return rows


def session_row(rows):
    """The window a run about to start would actually spend into."""
    for r in rows:
        if r["kind"] in ("session", "five_hour"):
            return r
    return rows[0] if rows else None


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="quota.py",
        description="Report subscription window utilisation from the usage endpoint.")
    ap.add_argument("--json", action="store_true",
                    help="machine-readable, for a gate to branch on")
    ap.add_argument("--gate", type=float, default=None, metavar="PCT",
                    help="exit 1 when the session window is at or above PCT")
    ap.add_argument("--all-windows", action="store_true",
                    help="with --gate: also gate on every weekly window")
    ap.add_argument("--fresh", action="store_true",
                    help="bypass the cache; the endpoint rate-limits, so use sparingly")
    a = ap.parse_args(argv)

    payload, src, err, age, cache_note, fp = fetch(fresh=a.fresh)
    if err:
        out = {"status": "SKIP", "reason": err, "credential_source": src,
               "account_fp": fp}
        print(json.dumps(out, indent=2) if a.json
              else "SKIP quota  %s\n     -> unreachable is not exhausted; "
                   "the run continues and says so" % err)
        return 0

    rows = limits(payload)
    if not rows:
        print(json.dumps({"status": "SKIP", "reason": "no limit rows"}, indent=2)
              if a.json else "SKIP quota  the endpoint returned no limit rows")
        return 0

    sess = session_row(rows)
    stale = src == "stale cache"
    if a.json:
        out = {"status": "STALE" if stale else "OK", "credential_source": src,
               "account_fp": fp, "age_seconds": round(age or 0.0, 1),
               "limits": rows, "session": sess}
        if cache_note:
            out["cache_note"] = cache_note
        print(json.dumps(out, indent=2))
    else:
        stamp = "" if not age else "  · %.0fs old" % age
        print("quota (source: the endpoint /usage reads · %s · account %s%s)"
              % (src, fp, stamp))
        for r in rows:
            when = ("resets in %.0f min" % r["minutes"]) if r["minutes"] is not None \
                else "no reset time"
            bar = "#" * int(r["percent"] / 5) + "." * (20 - int(r["percent"] / 5))
            print("  %-12s %5.1f%%  [%s]  %-18s %s%s"
                  % (r["kind"], r["percent"], bar, when, r["severity"],
                     "" if r["active"] else "  (inactive)"))
        if sess:
            print("  headroom in the window a run spends into: %.1f%%"
                  % (100.0 - sess["percent"]))
        if stale:
            print("  ⚠ STALE — the endpoint refused and this is the last answer it "
                  "gave. Treat every figure above as a lower bound.")
        if cache_note:
            print("  ⚠ the cache could not be written (%s); every call will go to "
                  "the network, which is what the endpoint rate-limits" % cache_note)

    if a.gate is not None and sess and sess["percent"] >= a.gate:
        msg = ("QUOTA-GATE  session window at %.1f%% (>= %.1f%%)"
               % (sess["percent"], a.gate))
        if sess["minutes"] is not None:
            msg += " · resets in %.0f min" % sess["minutes"]
        print(msg)
        return 1
    if a.gate is not None and a.all_windows:
        over = [r for r in rows if r is not sess and r["percent"] >= a.gate
                and str(r["kind"]).startswith(("weekly", "seven_day"))]
        if over:
            r = max(over, key=lambda x: x["percent"])
            msg = ("QUOTA-GATE  %s window at %.1f%% (>= %.1f%%)"
                   % (r["kind"], r["percent"], a.gate))
            if r["minutes"] is not None:
                msg += " · resets in %.0f min" % r["minutes"]
            print(msg)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
