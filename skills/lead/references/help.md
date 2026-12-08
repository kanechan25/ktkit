<!-- group: Execute | order: 41 -->
# ktkit:lead — a task typed in the chat, run as a lead runs a team

Lists what has to be done before doing any of it, gives each item a level (under `orchestrate tier`; none under `share`), keeps the rulings in this session, and hands the reading, searching and mechanical items to subagents — on their cell's model and effort under `tier`, on the session's own pair under `share` (an owner's agent keeps its model; a ktkit agent whose file declares a `model:` other than `inherit` is passed the session's alias — a session model no alias names cannot be passed, and the gate lets that through only once the transcript shows the session on it, RB83) — or to Codex. The list is a `todo.yml` the router reads; the item × level × engine matrix is shown once; Codex items of a group run in one command beside the Claude ones.

```
/ktkit:lead <the task, as you would type it> [--engine claude|codex|auto] [--profile 1|2] [--no-codex]
```

## The cases

```bash
# find a cause: the lead keeps the diagnosis, the log and history reading goes out
/ktkit:lead find out why the export API returns 500 since yesterday's deploy

# a review across a module, Claude only for this run
/ktkit:lead review src/billing for places that round money before summing --no-codex

# what changed between two releases, on the lighter profile
/ktkit:lead what changed in auth between v2.3.0 and v2.4.1, and what could break callers --profile 2
```

## Flags

| Flag | Default | When you need it |
| ---- | ------- | ---------------- |
| `--engine` | the switch | `claude`, `codex` or `auto` for this run's plans. |
| `--profile` | the switch | `1` or `2` for this run's cells. |
| `--no-codex` | off | Same as `--engine claude`. |

A hook sends every prompt of several steps here while `/ktkit:config orchestrate` is `tier` or `share` (it is `off` by default — turn it on first); under `off` the skill says so and stops. Writes only under `<repo>/.claude/claude/lead/`; never commits or pushes; never changes the session's own model or effort. Full guide: `skills/lead/README.md`. See `/ktkit:delegate` for one brief already written, `/ktkit:chain` for a requirement that needs a spec.
