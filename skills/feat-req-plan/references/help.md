<!-- group: Plan | order: 35 -->
# ktkit:feat-req-plan — an approved spec becomes a plan and tasks, checked against each other

> ⛔ **Not an entry point.** `/ktkit:chain --nr` runs this as step 04 of the NR and CR lane, with the ledger, the budget gate and step 07's convergence check that a direct run does not get. Running it directly still works and writes the same files.

Picks up where `/ktkit:feat-req-specs` stopped and stops before any code: preflight → pin the feature directory → runbook fork → `/speckit-plan` + `/speckit-tasks` → `/speckit-analyze`. Planning is a ruling the implementation treats as fact, so it is its own skill; `/ktkit:feat-req-execute` implements.

```
/ktkit:feat-req-plan [<spec-path>]
```

**Prerequisite:** a spec in the current layout, `.claude/claude/specs/<rel>/<base>/spec.md`, that you have read and approved.

## The cases

```bash
# the ordinary case: the spec was just written and approved
/ktkit:feat-req-plan

# name the spec outright when several are in flight
/ktkit:feat-req-plan .claude/claude/specs/share-links/expiry-rules/spec.md
```

## Flags

| Flag | Default | When you need it |
| ---- | ------- | ---------------- |
| `--dispatch` | Runs the skill's core in one subagent on its cell, `senior`, instead of in your session. Off by default; ignored inside `/ktkit:chain`. |

## What you get

```
.claude/claude/specs/<rel>/<base>/plan.md      how it will be built
.claude/claude/specs/<rel>/<base>/tasks.md     the ordered tasks /ktkit:feat-req-execute works
```

No code is written.

## Do not

| Anti-pattern | Why |
| ------------ | --- |
| Run it on a spec nobody read | It assumes approval. Nothing here re-opens the design. |
| Edit the spec when the analysis disagrees | A disagreement is a deviation, synced back at a boundary — never an edit mid-phase. |

## See also

`/ktkit:help feat-req-specs` — the step before. `/ktkit:help feat-req-execute` — the step after.
