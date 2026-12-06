# The execution layer

`tasks.md` says **what**. It is spec-kit's file, it is what `/speckit-converge`
appends to, and it is the one artifact a later reader treats as canonical.

How each task gets built — which mode, which executor, what review it earns — is
a different question with a different lifetime, and writing it into `tasks.md`
makes the canonical file carry decisions that change every run. So it lives
beside it.

```
<feature-dir>/tasks.md            WHAT  — canonical, append-only, speckit's
<chain-dir>/execution.yml         HOW   — this run's decisions, rewritable
```

The idea of splitting them comes from `superspec`. The dependency does not: that
repository is one author against a spec-kit that releases roughly weekly, and a
closed loop that stops when somebody else stops pushing is not closed.

## `execution.yml`

One entry per task id, and the ids are `tasks.md`'s. ⛔ Never renumber them here:
this file points at that one, and a renumbering breaks every pointer including
the ledger's.

```yaml
T03:
  mode: inline | subagent          # who does the work
  executor: worker | trivial       # which discipline it runs under
  agent: api-builder               # agents.py resolve --slot worker --paths <files>
  agent_source: auto               # map | auto | lead | default -- see references/agents.md
  tier: R0 | R1 | R2               # how much review it earns -- see below
  level: junior | middle | senior  # which cell works it -- see "Level" below
  parallel_group: g1               # tasks in one group may run concurrently
  review: minimal-diff-guard, requesting-code-review
  brief: steps/briefs/T03.md       # written when the task becomes READY
  attempts:                        # one line per attempt; the raise counts two failures on one cell in one profile
    - {n: 1, cell: junior, profile: 2, verdict: gate-fail}   # pass | gate-fail | guard-violation
  gate_fails: 0                    # free-gate FAILs on this task, every attempt counted
  guard_violations: 0              # VIOLATION verdicts of minimal-diff-guard (R1, R2 only)
  # review_findings: 2             # findings the R2 reviewer returned -- only once it has reviewed
  # escalated_from: junior         # the cell it left after two failures -- only once raised
  # escalation_reason: "gate FAIL x2: TestExpiry 500"   # one line, with the raise
```

The last three are the run's rework measure, per task, written by the lead at step 05 the moment each result comes back: `gate_fails` from the first gate run (0 until one fails), `guard_violations` once the guard has run (absent at R0, where no guard runs), and `review_findings` only once a reviewer has answered — absent means *not reviewed*, `0` means *reviewed, nothing found*. They are never reset, never estimated, and kept across a resume. The comparisons between cells at the later steps read them from here, joined to the task's dispatches by the `--task` and `--attempt` each dispatch was registered with.

⛔ **This file never contradicts `tasks.md`.** A task id present here and absent
there is a stale entry, not a new task — the chain reports it and stops rather
than executing something the canonical file does not list.

## Level — which cell works the task

Set with the tier, when the brief is written, by the lead — never by the worker that will do the task. Decide in this order and stop at the first row that holds:

| Order | The task | `level` | Cell (engine `claude`) |
| ----- | -------- | ------- | ---------------------- |
| 1 | touches a contract, a schema or a migration **and** no senior reviewer runs behind it | senior | `senior` |
| 2 | tier R2, its `interfaces` slot links it to another task, or it spans more than one subsystem | middle | `middle.write` |
| 3 | tier R0 or R1, one subsystem, all five brief slots filled | junior | `junior` |

The tier floor comes after the level: a `junior` task is at least R1 (R3, below). Same ratchet as the tier: torn between two levels, take the higher; never lowered.

⛔ **A brief missing a slot does not raise the level.** It goes back to the lead, who completes it before any worker is dispatched — a worker on any cell given a four-slot brief answers it with a question or a guess.

**Two failures on one cell, in one profile, raise the task one cell** — counted from the task's `attempts:`, not from the totals: `junior` → `middle.write` → `senior`. A failure is a free-gate FAIL or a guard `VIOLATION`. The BUG lane keeps its own schedule instead — `junior` for attempts 1 and 2, `senior` for attempt 3, then a stop. The raise writes `escalated_from` and `escalation_reason` into this file, and the next attempt is registered with `dispatch_log.py --cell <new cell> --escalated-from <old cell>`. `senior` is the ceiling: two failures there stop the run (`skills/chain/SKILL.md`, step 05). ⛔ A run on profile 2 never borrows profile 1's cells (R10); the final report prints the rerun command with `--profile 1`, and on that rerun failures count afresh on profile 1's cells.

## The brief is senior work, in both profiles

The brief turns open work into closed work: once its five slots are filled, two different workers would build the same thing. That is a ruling the worker treats as fact, so the lead writes it — in profile 1 and in profile 2 alike. ⛔ Never hand the brief to a junior or middle worker to save tokens: a wrong brief is executed faithfully, and nothing downstream checks the brief itself.

## The brief is written when the task is READY, and not before

A task's brief is the thing a worker actually reads: exact paths, the interfaces
it consumes and produces, the acceptance criterion, the test, and the command
that verifies it.

The methodology comes from `superpowers:writing-plans` — the five slots below are
its task template, and they are what makes a plan usable by somebody with no
context. What is deliberately **not** taken is its timing. That skill writes every
task's detail up front, because it is producing a plan for a human to read.

Here the detail is produced for a worker to execute, and a change request can
kill a third of the plan before the worker reaches it. Writing thirty briefs and
having twelve invalidated is paying twice for the same tasks: once to write them,
once to work out which survived.

⛔ **A brief is written when its task transitions to `ready`, from the state
`ledger.py --task-state` already records.** Not at planning time, not in a batch.

| Slot | What it holds | Why a worker cannot proceed without it |
| ---- | ------------- | -------------------------------------- |
| **files** | exact paths to create, modify (with line ranges) and test | "the export module" is four files, and a worker with fresh context cannot know which |
| **interfaces** | what this task consumes from earlier tasks, and produces for later ones — exact names and types | the worker sees only this task; this block is the only way it learns the names its neighbours use |
| **acceptance** | the one condition that makes this task done | without it, done means "I stopped" |
| **test** | the failing test to write first, and where it goes | the BUG lane's rule applies here too: a test written after the code can only confirm it |
| **verify** | the command that proves it, read from the repository | ⛔ never guessed — see the free gate in step 05 |

Five slots, all of them, every brief. A brief missing one is not a short brief,
it is a brief that will be answered with a question.

## The worker gets the brief and nothing else

⛔ **A worker never inherits the conversation.** It receives its brief, the files
that brief names, and nothing further.

Two reasons, and the second is the one people forget:

1. **Cost.** A conversation carried into every worker is paid again on every
   spawn, and it grows all run.
2. **Correctness.** A worker that can see the discussion can see the options that
   were rejected, the half-formed version of the design, and the reasoning that
   was later overturned. It will occasionally build one of them. A brief carries
   the decisions; a transcript carries the decisions *and everything that lost*.

This is `superpowers:subagent-driven-development`'s discipline, applied to the
briefs this file defines.

## Every brief carries the checkpoint rules

The run has one `checkpoint.md`, and a worker writes its milestones there itself
— the lead cannot, because by the time the worker returns the sub-step it was in
is already over. Every brief ends with these two rules, verbatim but for the
names:

```
Before each sub-step:
  python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/checkpoint.py" status --base <chain-dir>
  exit 3 (wind-down): do not start it. Return now, saying which sub-step is next.
  exit 4 (paused):    do not start it. Return now.
After each sub-step:
  python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/checkpoint.py" mark --base <chain-dir> \
      --agent <your name> --task <id> --step "<i>/<n> <what>" --state done \
      --next "<the next sub-step>" --files <paths touched so far>
```

A sub-step is the smallest unit that leaves the work resumable: a test written,
a function made to pass, a gate run. A worker never marks one it has not
finished, and never batches marks at the end — a milestone written late is one
the window can take with it.

## Tiers — how much review a task earns

Assigned at routing, written into `execution.yml`, and never raised by the worker
that would be reviewed by it.

⛔ **R3: a `junior` executor is at least R1** — it always gets the guard. R0 is for `level: middle` and `level: senior` only. The free gate proves the code compiles and the test passes; it cannot see a junior worker that tidied three neighbouring files, and the guard can.

| Tier | What it covers | Review |
| ---- | -------------- | ------ |
| **R0** | no contract, no schema, no shared state — one file, and the test already exists | the free gate only |
| **R1** | ordinary work inside one subsystem | free gate → `ktkit:minimal-diff-guard` |
| **R2** | a contract, a schema, a migration, or anything another subsystem depends on | free gate → `ktkit:minimal-diff-guard` → `superpowers:requesting-code-review` |

### The agent each tier adds

| Role | Agent | Tools | Model |
| ---- | ----- | ----- | ----- |
| minimal-diff-guard | `ktkit:minimal-diff-guard` | `Read, Grep, Glob` | sonnet |
| reviewer (R2) | `agents.py resolve --slot reviewer` — the repo's own, else `superpowers:requesting-code-review` | the agent's own | the agent's own |

The guard is never replaced by a project agent; the reviewer is, when the repository has one. The guard runs on the pinned cell `guard` — `sonnet` · `low` in both profiles, passed at the call; its frontmatter carries the same pair as the value used when nothing is passed. A project reviewer keeps the model its frontmatter declares — ktkit passes it at most the cell's effort, and only when it declares none (references/models.md, "Passing a cell's pair").

⛔ **Read-only, and it reports rather than fixes.** It answers one narrow
question — is this the change that was asked for — and it answers it before any
reviewer is dispatched, because a diff that wandered outside its brief wastes a
reviewer's whole pass on files nobody asked about. It runs at `low` effort because
the question is a comparison against a list of paths, not a judgement about code, and
every finding it makes carries a `path:line` a person can check in a second.

⛔ **The ratchet turns one way**, as it does for the three paths in
`/ktkit:analyze-feat`: torn between two tiers, take the heavier; something
surfacing mid-task that belongs to a heavier tier raises it and says so. A tier
is never lowered, and never by the work it governs.

## ⚠️ Batching: not decided, because it has not been measured

An obvious saving would be to hand several small tasks to one worker. Whether
that saves anything is **unknown**, and this file will not guess.

What is recorded: a spawn was measured at roughly 6,619 base tokens for a
three-tool agent, and a large-bodied four-tool agent at 23,375 — the cost of a
worker tracks its tool set and prompt size far more than the size of its task. If
that holds, three trivial tasks in three workers can cost more than three trivial
tasks inline, and batching would be worth having.

⛔ **No threshold is written here until `cost.jsonl` shows one.** The data needed
is already collected — `cost_log.py` records the model and the tokens per agent
per wave since 4.5.0 — so this is a measurement waiting to be read, not a design
question waiting to be argued. Writing a number now would make it look settled.

Until then: one task, one worker, and the tier decides the review.
