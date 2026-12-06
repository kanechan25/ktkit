---
name: quota-handoff
description: "Track the subscription windows of the account this session is signed in to, pause the work cleanly before a window fills, and carry on when it resets or after a /login to another account. Runs only when typed, as `/ktkit:quota-handoff [check | status | pause | resume | off]`; a hook answers the read-only verbs without a model turn."
argument-hint: "[check | status | pause | resume [<checkpoint>] | off] [--at <pct>]"
user-invocable: true
disable-model-invocation: true
allowed-tools: Bash, Read, Edit
effort: low
---

# quota-handoff — know the account, stop before the window fills, carry on after

Works in any session, on any task. There is no run directory and no input file: the job is whatever this session is doing.

The measuring is not yours to do. A script reads the credential, asks whose it is, reads the windows and decides; the plugin's hooks run it at every prompt, before every subagent and after tool calls; a background watcher waits. You are involved in exactly two moments: writing three short fields when the session pauses, and picking the work back up.

## What to do

Run exactly one command, print its output **verbatim**, and stop.

| Invocation | Command |
| ---------- | ------- |
| `/ktkit:quota-handoff` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/quota_session.py" arm` |
| `/ktkit:quota-handoff --at <pct>` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/quota_session.py" arm --at <pct>` |
| `/ktkit:quota-handoff check` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/quota_session.py" check` |
| `/ktkit:quota-handoff status` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/quota_session.py" status` |
| `/ktkit:quota-handoff off` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/quota_session.py" off` |
| `/ktkit:quota-handoff pause` | Read `${CLAUDE_PLUGIN_ROOT}/skills/quota-handoff/references/pause.md` and follow it |
| `/ktkit:quota-handoff resume [<checkpoint>]` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/quota_session.py" resume [<checkpoint>]`, then § Resume |

The first five are normally answered by the `UserPromptSubmit` hook before this file is ever loaded, at no model cost. Reaching this table for one of them means the hook was unavailable; the command gives the same answer.

## Arguments

| Argument | Default | Meaning |
| -------- | ------- | ------- |
| *(none)* | — | Measure, and start tracking this session. Calling it again re-measures. |
| `--at <pct>` | `95` | The threshold. Any window at or above it pauses the session. |
| `check` | — | Measure only: account, each window, when it resets, how old the figure is. Tracks nothing. |
| `status` | — | Every account this session went through, with its last reading and reset times. |
| `pause` | — | Pause now, without waiting for the threshold — before leaving, or before switching account. |
| `resume [<checkpoint>]` | this session's checkpoint | Measure again and, if clear, carry on. A path takes over another session's pause. |
| `off` | — | Stop tracking. |

## Rules

1. **Print the output verbatim.** No summary, no commentary, no translation.
2. **Never measure on your own initiative.** Not `check`, not `guard`, not between steps. The hooks already do it for free; a call you make costs a full model turn to learn what they would have told you.
3. **The account comes from the script, never from a label.** A cswap slot number, an Orca profile name, `cswap status` and `.claude.json` say what a profile was created as. After one `/login` they are wrong.
4. **`UNKNOWN` is not exhausted and `UNVERIFIED` is not changed.** Nothing pauses on a reading that could not be taken.
5. **Revert nothing, ever.** No stash, no reset, no checkout to tidy up. Half-done work stays where it is and is named in the checkpoint.

## When a hook says PAUSE

The message carries the path of `references/pause.md` and the command to run. Read that file then, and only then — it is not needed before.

## Resume

`resume` prints one of three things.

- **`clear to continue`** — carry on from where the session stopped. The conversation is still here; open the checkpoint only if it was compacted in between, or when taking over another session's pause.
- **a `git:` line ending in `DIFFERENT`** — the branch or HEAD moved since the pause. Rule on it before touching anything, and record the ruling.
- **`resume refused`** — a window is still at or over the threshold, or could not be read. Say so and stop; start nothing.

A resume that arrives on its own — the watcher exits, or a hook adds `RESUMED` to a prompt — needs no command: the measuring is already done. Continue with the checkpoint's **Next**.
