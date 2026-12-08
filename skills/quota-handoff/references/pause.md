# Pause — when a window reaches the threshold

Read when a hook says `PAUSE`, or on `/ktkit:quota-handoff pause`. The session has a few percent left; spend them on stopping well.

The commands below are `python3 "<plugin root>/scripts/quota_session.py" <verb>`. The hook message that sent you here spells the full command out.

## 1. Stop opening things

Start no new step and no new subagent — the hook denies them anyway, and with them a Bash call that starts `codex exec` or `route.py run`; `route.py plan` answers `wind-down`. Let running subagents return. Finish the edit you are in the middle of only when stopping would leave a file that does not parse.

**Revert nothing.** No stash, no reset, no checkout. Half-done work stays exactly where it is.

## 2. Write the checkpoint

```
quota_session.py pause
```

It prints the checkpoint path and has already written everything a machine knows: account, each window and its reset time, branch, HEAD, the uncommitted paths. Open the file and replace the three `<fill: …>` fields under the newest `## Pause`:

| Field | Write | Limit |
| ----- | ----- | ----- |
| **Done** | What is finished and verified. One line each. | 5 lines |
| **In flight** | What was half-done, and the file it is in. | 5 lines |
| **Next** | The first thing to do on resume, as a command or one instruction. | 3 lines |

Paths relative to the repository root. No account ids, no transcript paths. This is insurance, not a report: the conversation normally survives the pause, and the three fields only have to be enough for a session that lost it.

## 3. Record it and start the watcher

```
quota_session.py paused
```

It refuses while a field is unfilled. Then start the watcher as a **background** command, with no timeout:

```
quota_session.py await
```

It costs nothing while it waits — one local credential read every 20 seconds, no network — and exits the moment the window resets or the session is signed in to an account with room. Its exit wakes this session.

## 4. Report and end the turn

Print the output of `paused` verbatim: it lists every account this session went through, when each window resets, and the two ways out — wait, or `/login` to another account.

Add one line only when it applies: the conversation is large and the wait is longer than an hour, or the user is about to switch account — the first turn afterwards re-reads the whole conversation uncached, so suggest `/compact` first. You cannot run it yourself.

Then end the turn. Do not poll, do not schedule anything, do not ask whether to continue.

## When the session wakes

| What arrives | Do |
| ------------ | -- |
| The watcher's last line starts with `RESUMED` | Continue with **Next**. No command needed. |
| A prompt carries `[ktkit quota] RESUMED` | Same. |
| `still paused` | Nothing. End the turn. |
