<!-- group: Execute | order: 40 -->
# ktkit:feat-req-execute — an approved plan becomes code and a record, one worker per task

> ⛔ **Not an entry point.** `/ktkit:chain --nr --execute` runs this as part of the NR and CR lane, with the ledger, the budget gate and step 07's convergence check that a direct run does not get. Running it directly still works and writes the same files.

Picks up where `/ktkit:feat-req-plan` stopped. It does **not** re-investigate, re-design or re-plan: the spec, `plan.md` and `tasks.md` are assumed approved. Implement — each task by a worker dispatched with a five-slot brief, on the cell its level names, raised one cell after two failures — → verify → converge → document.

```
/ktkit:feat-req-execute [<spec-path>]
```

**Prerequisite:** a spec under `.claude/claude/specs/` that you have read and approved, with `plan.md` and `tasks.md` beside it from `/ktkit:feat-req-plan`. Either missing ⇒ it stops and names that skill.

## The cases

```bash
# the ordinary case: the plan was just written
/ktkit:feat-req-execute

# name the spec outright when several are in flight
/ktkit:feat-req-execute .claude/claude/specs/share-links/expiry-rules/spec.md

```

## Flags

| Flag | Default | When you need it |
| ---- | ------- | ---------------- |

## What you get

The change itself, plus:

```
.claude/claude/implemented/<rel>/<base>.implt.md      what was built, and what was verified
```

## Do not

| Anti-pattern | Why |
| ------------ | --- |
| Run it on a spec nobody read | It assumes approval. Nothing here re-opens the design. |
| Expect it to reconsider the spec | It carries the spec out. Disagreement belongs in the spec phase. |

## See also

`/ktkit:help feat-req-plan` — the step before. `/ktkit:help chain` with `--execute` — both, in one
line.
