#!/usr/bin/env python3
"""Flip the model profile from the prompt, and tell every session when it changed.

`/ktkit:config 1|2` flips the profile for every repository; `/ktkit:config 2
--repo` pins this repository instead; `/ktkit:config --repo unset` removes the
pin. The writing is done here, in the `UserPromptExpansion` hook, before the
skill body is ever loaded: a hook can write the plugin data directory
(`references/models.md`, "Harness facts", T06), and a Bash call from the skill
would cost a model turn and, outside the sandbox, a permission prompt. What the
hook did -- or why it could not -- is handed to the skill as context, marked
with this invocation's prompt id, so the skill only shows it.

`--profile 1|2` on any other `/ktkit:<skill>` changes nothing on disk: the hook
prints the table for that invocation, and the skill passes the same flag on.
The flag is read the way argparse reads it: `--profile 2` or `--profile=2`, the
last one wins, nothing after `--`.

The second job runs on `UserPromptSubmit`: a session that last saw one table
learns, on its next prompt, that another session switched the profile or that
this repository's table changed. What each session saw is kept in
`<plugin data>/sessions/<session id>.json`. A subagent's hand-back, a background
notification, and the quota-handoff commands its own hook answers without the
model are skipped, so nothing is consumed by a prompt the model never reads.

Contract: fail-open and quiet, and bounded: stdin is read with a deadline, git
gets two seconds. Anything unreadable exits 0; only a real change, or a real
`/ktkit:config`, produces output.

Usage (from plugin.json):  profile-switch.py expansion | submit
"""
import json
import os
import select
import shlex
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

SKIP_PREFIXES = ("<agent-message", "<task-notification", "<system-reminder", "/ktkit:quota-handoff", "/ktkit:config")
DEADLINE = 1.0


def read_stdin(limit=4 * 1024 * 1024, deadline=DEADLINE):
    """Everything on stdin until EOF, `limit` bytes, or `deadline` seconds -- whichever comes first."""
    if sys.stdin.isatty():
        return ""
    fd, chunks, size, end = sys.stdin.fileno(), [], 0, time.time() + deadline
    while size < limit:
        left = end - time.time()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            break
        chunk = os.read(fd, min(65536, limit - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks).decode("utf-8", "replace")


def repo_of(payload):
    import models
    return models.repo_root(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd())


def remember(data, sid, fingerprint):
    import models
    path = models.session_path(data, sid)
    if path:
        rec = models.read_session(data, sid) or {}
        rec.update(fingerprint)
        rec["seen_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        models.atomic_write(path, json.dumps(rec, sort_keys=True) + "\n")


def touch(path, every=3600):
    """Mark a session record as active, at most once an hour."""
    try:
        if time.time() - os.path.getmtime(path) > every:
            os.utime(path, None)
    except OSError:
        pass


def prune(data):
    """Drop session records unseen for a week, at most once a day, whichever session runs it."""
    d = os.path.join(data, "sessions")
    stamp = os.path.join(d, ".pruned")
    try:
        if os.path.isfile(stamp) and time.time() - os.path.getmtime(stamp) < 86400:
            return
        os.makedirs(d, exist_ok=True)
        cutoff = time.time() - 7 * 86400
        for name in os.listdir(d):
            p = os.path.join(d, name)
            if name.endswith(".json") and os.path.getmtime(p) < cutoff:
                os.remove(p)
        open(stamp, "w").close()
    except OSError:
        pass


def context(text):
    json.dump({"hookSpecificOutput": {"hookEventName": "UserPromptExpansion", "additionalContext": text}}, sys.stdout)
    sys.stdout.write("\n")


def on_expansion(p):
    import models
    name = p.get("command_name") or ""
    if not name.startswith("ktkit:"):
        return
    raw = p.get("command_args") or ""
    try:
        args = shlex.split(raw)
    except ValueError:
        if name == "ktkit:config" or "--profile" in raw or "--engine" in raw:
            context("[ktkit] `%s` has an unbalanced quote; nothing was changed. Retype it." % raw)
        return
    repo = repo_of(p)
    data = models.data_dir()
    tag = "prompt %s" % (p.get("prompt_id") or "?")
    if name == "ktkit:config":
        lines = []
        try:
            if args and args[0] in ("1", "2") and (len(args) == 1 or args[1:] == ["--repo"]):
                value = int(args[0])
                if args[1:] == ["--repo"]:
                    path = models.set_repo_profile(repo, value)
                    lines.append("profile %d pinned for this repository (%s)" % (value, path))
                elif not data:
                    context("[ktkit] the hook found no plugin data directory, so it wrote nothing (%s). "
                            "Run the `set` command of the skill." % tag)
                    return
                else:
                    path, rev = models.set_user_profile(data, value)
                    lines.append("switch set to profile %d for every repository (%s, rev %d)" % (value, path, rev))
                    pinned = models.Context(repo, None, data).repo_profile
                    if pinned is not None and models.parse_profile(pinned) not in (None, value):
                        lines.append("⚠ this repository is pinned to profile %s and does NOT change. "
                                     "`/ktkit:config --repo unset` removes the pin; `/ktkit:config %d --repo` pins it to %d"
                                     % (pinned, value, value))
            elif args == ["--repo", "unset"]:
                path = models.set_repo_profile(repo, None)
                lines.append("this repository's pin removed (%s); it follows the switch again" % path)
            elif args[:1] == ["engine"] and args[1:] in (["--repo", "unset"], ["unset", "--repo"]):
                path = models.set_repo_engine(repo, None)
                lines.append("this repository's engine pin removed (%s); it follows the switch again" % path)
            elif args[:1] == ["engine"] and len(args) in (2, 3) and models.parse_engine(args[1]) \
                    and (len(args) == 2 or args[2] == "--repo"):
                if len(args) == 3:
                    path = models.set_repo_engine(repo, args[1])
                    lines.append("engine %s pinned for this repository (%s)" % (args[1], path))
                elif not data:
                    context("[ktkit] the hook found no plugin data directory, so it wrote nothing (%s). "
                            "Run the `engine` command of the skill." % tag)
                    return
                else:
                    path, rev = models.set_user_engine(data, args[1])
                    lines.append("switch set to engine %s for every repository (%s, rev %d)" % (args[1], path, rev))
                    pinned = models.Context(repo, None, data).repo_engine
                    if pinned is not None and pinned != args[1]:
                        lines.append("⚠ this repository is pinned to engine %s and does NOT change. "
                                     "`/ktkit:config engine --repo unset` removes the pin" % pinned)
            else:
                return                      # bare, selftest, or anything else: the skill handles it
        except OSError as exc:
            context("[ktkit] the hook could not write the switch (%s): %s. Nothing changed; run the skill's "
                    "command to see the error, or fix the directory's permissions." % (tag, exc))
            return
        ctx = models.Context(repo, None, data)
        try:
            remember(data, p.get("session_id"), ctx.fingerprint())
        except OSError:
            pass                            # the switch is written; only this session's note is missing
        context("[ktkit] profile switch applied by the hook for %s — do not write it again:\n- %s\n%s"
                % (tag, "\n- ".join(lines), models.brief(ctx)))
        return
    text = models.flag_context(args, repo, data)
    if text:
        context(text)



def on_submit(p):
    import models
    prompt = p.get("prompt") or ""
    if not isinstance(prompt, str) or prompt.lstrip().startswith(SKIP_PREFIXES):
        return
    data = models.data_dir()
    sid = p.get("session_id")
    if not data or not models.session_path(data, sid):
        return
    touch(models.session_path(data, sid))  # this session is active: never pruned by its own prompt
    prune(data)
    ctx = models.Context(repo_of(p), None, data)
    now = ctx.fingerprint()
    seen = models.read_session(data, sid)
    if seen is None or any(k not in seen for k in now):
        remember(data, sid, now)            # first prompt, or a record from an older version: start from here
        return
    if all(seen.get(k) == now[k] for k in ("profile", "source", "repo_table", "engine", "engine_source",
                                           "orchestrate", "orchestrate_source")):
        return                              # the table in force is the same, whatever was rewritten
    remember(data, sid, now)
    if (seen.get("orchestrate"), seen.get("orchestrate_source")) != (now["orchestrate"], now["orchestrate_source"]):
        what = "now orchestrate %s (source: %s)" % (ctx.orchestrate, ctx.orchestrate_source)
    elif (seen.get("profile"), seen.get("source")) != (now["profile"], now["source"]):
        what = "now profile %d (source: %s)" % (ctx.profile, ctx.profile_source)
    elif (seen.get("engine"), seen.get("engine_source")) != (now["engine"], now["engine_source"]):
        what = "now engine %s (source: %s)" % (ctx.engine, ctx.engine_source)
    else:
        what = "this repository's table changed; still profile %d (source: %s)" % (ctx.profile, ctx.profile_source)
    sys.stdout.write("[ktkit] The model table changed since this session last read it: %s.\n%s" % (what, models.brief(ctx)))


def main():
    try:
        payload = json.loads(read_stdin() or "{}")
        if not isinstance(payload, dict):
            return 0
        event = sys.argv[1] if len(sys.argv) > 1 else ""
        if event == "expansion":
            on_expansion(payload)
        elif event == "submit":
            on_submit(payload)
    except Exception:                                          # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
