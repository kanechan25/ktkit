<!-- group: Survive | order: 62 -->
# ktkit:quota-handoff — know the account, stop before the window fills, carry on after

Tracks the subscription windows of the account **this session is signed in to right now**, in any session and on any task. It pauses the work cleanly before a window fills and carries on when the window resets — or as soon as you `/login` to an account with room.

```
/ktkit:quota-handoff [check | status | pause | resume [<checkpoint>] | off] [--at <pct>]
```

## The cases

```bash
# start tracking this session (and see the numbers)
/ktkit:quota-handoff

# just look: account, each window, reset time, age of the figure
/ktkit:quota-handoff check

# pause earlier than the default 95%
/ktkit:quota-handoff --at 90

# every account this session went through, and when each one is back
/ktkit:quota-handoff status

# stop now, before leaving or before switching account
/ktkit:quota-handoff pause
```

## Flags

| Flag | Default | When you need it |
| ---- | ------- | ---------------- |
| `--at <pct>` | `95` | Any window at or above it pauses the session. |

## What it costs

The bare call, `check`, `status` and `off` are answered by a hook: the prompt is never sent, so they cost **no tokens**. Tracking itself is hooks and a background watcher — no model turn until a window actually reaches the threshold.

## After a /login

Nothing to type. The next prompt — or the watcher, within 20 seconds, if the session is paused — sees the new account, reads its windows and carries on. The account is always read from the credential the session holds, never from a cswap slot number or an Orca profile name.

## Do not

| Anti-pattern | Why |
| ------------ | --- |
| Expecting it in a `cswap run` session right after a plugin update | Each cswap profile has its own `plugins/`. Update the plugin in that profile too. |
| Reading a paused account's old percentage as current | `status` prints how long ago it was read. Only the reset time stays true. |
