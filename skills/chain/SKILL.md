---
name: chain
description: "Run a requirement through analysis, spec and plan as one closed loop instead of four hand-typed commands. Takes a requirement file or a described request, routes it to one of four lanes -- BUG, CR, NR or TRIVIAL -- runs the analysis skill, then resolves the open questions that analysis deliberately did not ask -- dispatching resolver subagents and recording every answer in an append-only ledger the later phases read instead of re-deriving. Produces the same artifacts the skills always produced, at the same paths. Stops only for what a resolver cannot settle and being wrong would be expensive. Implementation is off unless --execute is passed. --full goes further: implementation, one commit per task with a body built from the run's own files, then a pull request through /ktkit:create-pr with the run's context handed over. Trigger on /ktkit:chain <file>, or when the user wants a requirement carried to a reviewed spec without driving each step."
argument-hint: "<requirement.md | described request> [--bug|--cr|--nr|--trivial] [--feature] [--to A|B|C] [--plan yes|no] [--execute] [--full] [--pr-to <branch>] [--draft] [--lang en|ja] [--resume | --fresh] [--budget <token>] [--wind-down <pct>] [--ledger-scope run|dir] [--rounds N] [--profile 1|2] [--engine claude|codex|auto] [--transport o] [--keep-open] [--challenge] [--agents auto|off|<map-file>]"
---

# chain — one requirement in, a reviewed spec out

This skill runs no analysis of its own. It **orchestrates** six skills that already exist, and adds
the two things none of them can add alone: a record of what has already been settled, so a later
phase never re-asks it, and a single place where the run stops.

## Hard constraints

1. **The lead does not read source files.** Not the repository, not the artifacts the phases write.
   In an agentic loop the lead's context is re-sent every turn, so a file opened at step 01 is paid
   for at every step after it. The lead reads step files and gate blocks, nothing else.
2. **Every phase hands off through a file, never through this conversation.** A phase receives
   paths. It does not receive the lead's reasoning about what the previous phase found.
3. **Implementation is off** unless the user passes `--execute` or `--full`. Without either the
   chain stops after the plan, with the artifacts written and nothing applied to the repository.
   Without `--full` nothing is committed and nothing is pushed.
4. **Never create or switch a branch.** Whatever is checked out stays checked out.
5. **This skill invents no policy.** Tiers, budgets and gate format come from
   `/ktkit:escalation-ladder`. Where this file and that one disagree, that one wins.

## Arguments

```
/ktkit:chain <requirement.md | "described request">
    [--bug|--cr|--nr|--trivial]  which lane to run. Overrides everything below.
    [--feature]           an alias for --nr, kept because it is what was here before
    [--to A|B|C]          stop after this phase. Default C.
    [--plan yes|no]       skip the question at step 00
    [--execute]           run phase D as well. Default OFF.
    [--full]              --execute, then a commit per task and a PR. Default OFF.
    [--pr-to <branch>]    with --full: the PR's target. Default dev, else develop
    [--draft]             with --full: open the PR as a draft
    [--lang en|ja]        with --full: the PR's language. Default en
    [--resume | --fresh]  what to do when a previous run exists
    [--budget <token>]    optional hard ceiling on measured spend. Default: none
    [--wind-down <pct>]   wind down and pause when any session or weekly window
                          reaches this. Default 96
    [--ledger-scope run|dir]  `dir` reads sibling runs' ledgers, as leads only
    [--rounds N]          self-loop rounds per phase. Default 2
    [--agents auto|off|<map-file>]  which agents fill the slots. Default auto
```

| Flag | What it actually means |
| ---- | ---------------------- |
| `--bug` / `--cr` / `--nr` / `--trivial` | **Names the lane outright**, and nothing overrides it — not the frontmatter, not the wording of the request. Use it whenever you already know, which is most of the time. Passing two of them is an error, not a preference. `--feature` is an alias for `--nr`. |
| `--trivial` | The only lane with no analysis and no spec, so it is the only one where a wrong call produces a change nobody reviewed. It is **never** inferred — not from the frontmatter, not from the size of the diff — and its four entry conditions are all required, not weighed: see `references/lanes.md`. It also requires `--execute`: without it the lane has nothing to run, and the chain stops rather than writing an empty trace. |
| `--full` | Everything `--execute` does, then step 05 **commits each task** the moment it passes its review, and steps 08–09 hand the run to `/ktkit:create-pr`. ⛔ Refuses a run that stops early (`--to A` or `--to B`): there is nothing to commit. Checked at step 00 before anything is spent — see item 5 there. |
| `--pr-to` / `--draft` / `--lang` | Passed through to `/ktkit:create-pr` as `--to`, `--draft` and `--lang`. `--pr-to` is not `--to`: that one names the phase the chain stops after. |
| `--budget` | **Optional hard ceiling**, in tokens, on what agents actually reported in `cost.jsonl`. Not asked for and not invented: without it there is no token ceiling and the window watch alone guards the run. With it, the run winds down once measured spend **reaches** the ceiling — never because a step like the last one *might* pass it. |
| `--wind-down` | The window percentage at which the run stops starting work, finishes what is in flight, writes its checkpoint and pauses. Default **96**: the last 4% are the room for that. Watched every 100 s across the session window and every weekly window — whichever reaches it first. See *Cost* below. |
| `--ledger-scope` | `run` (default) reads only this run's ledger. `dir` also reads sibling runs' `resolved.md` in the same `prompts/<rel>/`, and reports a match as **`FOREIGN` with exit 2** — a lead for a resolver, never a conclusion. A row settled last week may be stale, and a wrong `HIT` is worse than a `MISS` because the chain cites an answer to a question nobody asked now and stops looking. |
| `--resume` | Read `manifest.md`, restart at the first row marked `missing` or `partial`. Rows marked `complete` are never re-run: their ID allocations are cited by every later row, and re-minting them repoints those citations at something else, silently. |
| `--fresh` | Start at step 00. ⛔ Deletes nothing — the previous run directory is renamed `<base>.<timestamp>/`, and the artifacts under `analyze/`, `specs/` and `pipeline/` are left alone. |
| `--profile` | the switch | `1` or `2`: the model profile for this run only, passed on to every phase skill and every labelled dispatch. Without it each step reads the switch again — `/ktkit:config`. |
| `--engine` | the switch | `claude`, `codex` or `auto`: which engine this run may route work to (references/models.md, "Routing"). `claude` routes nothing. |
| `--transport o` | off | With `codex` or `auto`: parallel writing Codex tasks go to Orca workers instead of background `codex exec` — at most four per turn. Off unless given. |
| `--keep-open` | off | With `--transport o`: keep each worker's chat open after it reports. |
| `--challenge` | off | With `codex` or `auto`: Codex challenges the spec, plan or `fix.md` before step 05 (A24). Off by default. |
| `--agents` | `auto` (default) reads the repo's `.claude/agents/*.md` and the user's `~/.claude/agents/*.md` at step 00 and dispatches the best fit for each slot — strong project match, strong user match, weak project, weak user, then the default — a map file at `<repo>/.claude/claude/chain/agents.map.yml` winning when it exists. `<map-file>` names a map file elsewhere. `off` dispatches exactly what this skill dispatched before 6.9.0. Every agent the run does not use is **reported in the chat**, whatever the mode — see step 00 item 6 and `references/agents.md`. |
| `--rounds` | Per `/ktkit:escalation-ladder`: at most 5 resolvers per round, at most 2 rounds for one question. `--rounds` moves the second number only. |

## Layout

Artifacts stay exactly where the skills already put them. The chain adds only a trace directory:

```
.claude/claude/prompts/<rel>/<base>.md            the input

.claude/claude/chain/<rel>/<base>/
    manifest.md                                    the index, and the resume instruction
    resolved.md                                    the ledger — see below
    agents.md · agents.json                        which agent fills each slot — step 00 item 6
    steps/00-route.md   01-analyze.md   02-clarify.md
          03-spec.md    04-plan.md      05-implement.md   06-syncback.md
          07-converge.md
                        ^^^^^^^^^ 04 and 07 are CR · NR only — the BUG lane has
                                  no plan phase and no tasks.md to converge
          08-handoff.md 09-pr.md                       --full only
    pr-context.md                                  --full only: what create-pr is handed

.claude/claude/analyze/<rel>/<base>.analyze.md              A
.claude/claude/specs/<rel>/<base>/spec.md                   B   CR · NR
.claude/claude/specs/<rel>/<base>/fix.md                    B   BUG
.claude/claude/specs/<rel>/<base>/plan.md · tasks.md        C   CR · NR only
.claude/claude/implemented/<rel>/<base>.implt.md            D  (only with --execute)
```

⛔ **The BUG lane writes `fix.md`, never `spec.md`, and has no phase C.** A specification says what a
system should do; a bug is a disagreement with one that already exists, and writing a second thinner
one beside it leaves the next reader unable to tell which is authoritative. There is no plan phase
either: the plan for a bug is the failing test.

`<rel>` and `<base>` mirror the input's sub-path under `prompts/`, exactly as `/ktkit:analyze-feat`
resolves them. Do not re-slugify. The artifact root `.claude/claude/` is a rule of this plugin:
`mkdir -p` what is missing, never probe for an alternative, never write outside `.claude/`.

## The ledger — why the chain is more than four commands in a row

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/ledger.py" <ledger> --lookup "<question>"
```

Each phase runs its own ladder. Left alone they re-derive the same unknowns: phase B pays a resolver
to answer what phase A already answered, and can reach a different conclusion than the artifact
above it. The ledger is the fix, and it is a file so that any agent can read it.

| Rule | Why |
| ---- | --- |
| **Look up before dispatching.** A hit means skip the spawn and cite the existing row. | A resolver costs ~6.6k tokens before it reads anything. A lookup costs nothing. |
| **Append-only.** A changed conclusion is a new row for the same ID; the old row stays. | What was believed, and when it stopped being believed, is the tracking log. |
| **A T4 row the user answered is closed.** No phase may re-open it. | Re-deciding a settled question overwrites a decision somebody made on purpose. |

`--metric` recomputes `self_resolve_ratio` from the rows. ⛔ Never report a ratio an agent asserted.

Full reference: `references/ledger.md`.

## The steps

### 00 — route

Cheap, and before anything is spent. In order:

1. **Preflight.**

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/preflight.py" \
     --groups artifacts,speckit,superpowers,testcmd,mcp --repo <root>
   ```

   Exit 1 ⇒ ⛔ **STOP**, print what is missing and the command that fixes it. Nothing has been
   spent. There is no flag that turns this into a warning: spec-kit is a prerequisite of the plugin,
   and `hooks/prereq-gate.py` has already refused to start this skill without it.

   | Row | Why the run needs it |
   | --- | -------------------- |
   | `speckit converge` | **FAIL since 5.0.0.** Step 07 is the only step that opens the delivered code and asks whether it satisfies the spec. Without it this is a pipeline, not a loop. |
   | `superpowers` | the BUG lane runs on it outright, and `05` dispatches its reviewer |
   | `test command` | **SKIP is expected**, and it means *rule once*. See the free gate in `05`. |
2. **Feature or bug?** Decided by the first of these that answers, and never by anything below it:

   | | Source | How |
   | - | ------ | -- |
   | 1 | **`--bug` / `--cr` / `--nr` / `--trivial`** | Settled. Stop here, and do not read the input to second-guess it. |
   | 2 | **Frontmatter of the input file** | `type:` matched against the vocabulary below, case-insensitively. Anything else is not a vote — fall through. |
   | 3 | **Self-decide — never ask.** | Rule through `/ktkit:self-decide`: the lane you would pick is the proposal, the strongest other lane is the alternative, and the evidence is the input's wording plus whether the behaviour it names already exists in the repository. Print the ruling and the one phrase that decided it, so a wrong lane is visible in one line and overturned by rerunning with a lane flag. |

   **The `type:` vocabulary.** Matched case-insensitively, because these values are written by
   different hands: `/ktkit:raise-issue` emits an uppercase code, `/ktkit:rca` emits a slug, and a
   person writing frontmatter by hand writes neither.

   | `type:` | Lane | Written by |
   | ------- | ---- | ---------- |
   | `BUG` | BUG | `/ktkit:raise-issue` |
   | `bug-analysis` | BUG | `/ktkit:rca` |
   | `bug` | BUG | a person, by hand |
   | `NR` | NR | `/ktkit:raise-issue` |
   | `feature` | NR | a person, by hand |
   | `CR` | CR | `/ktkit:raise-issue` |

   `CR` is its own lane and not the bug lane. `form-cr.md` defines a CR as something that **already
   exists and works as designed** but needs different behaviour — nothing is wrong, so there is no
   root cause to find, and `/ktkit:rca` would spend a whole phase looking for one.

   **TRIVIAL is not in that table, and never will be.** No `type:` value selects it, because no
   producer can know whether the four entry conditions hold — that takes reading the repository, not
   reading the request. It is reached by `--trivial` and by nothing else.

   ⛔ **A value not in that table is not a near miss to be interpreted.** It falls to row 3 and is ruled on there. `skills/chain/tests/test_route_vocab.py` keeps the table and the forms in step, in
   both directions.

   ⛔ **There is still no fourth row.** Four lanes, three sources — the vocabulary widened, the
   mechanism did not. The chain never routes itself from the prose alone. Getting this wrong is
   expensive in a way the later gates cannot catch: the wrong lane produces a plausible artifact of
   the wrong kind, and by the time that is obvious, phase 01 has been paid for.

   The reading in row 3 is a ruling with its evidence written down, never a silent guess: a report of something behaving wrongly is BUG, a request for something that does not exist yet is NR, and a request to change something that exists and works as designed is CR. Plenty of real requests are honestly between two of them; that is why row 3 debates the closest alternative before ruling, and records what would prove the ruling wrong.
3. **Does a previous run exist?** `--resume` / `--fresh` decides; neither flag ⇒ rule on it in the block below (default `--resume`: nothing it keeps is lost, while `--fresh` re-pays every complete step).
4. **Does the repository have its own runbook?** `cat <feature-dir>/runbook.ref`. Present ⇒ default
   `--plan no`; absent ⇒ default `--plan yes`.

5. **`--full` only: may this run end in a PR?** Decided now, because finding out at step 09 means
   phases A–D were paid for a PR that cannot be opened.

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/preflight.py" --groups vcs,forge --repo <root>
   git ls-remote --heads <remote> | sed 's#.*refs/heads/##' > "$TMPDIR/heads"
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/ship.py" gate --repo <root> \
     --default "$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name)" \
     [--to <pr-to>] --heads $(cat "$TMPDIR/heads")
   ```

   `<remote>` is the one whose URL names `owner/repo`, not necessarily `origin`. `ls-remote` over SSH
   is retried outside the sandbox, which denies the SSH agent socket.

   | Exit | Meaning | What happens |
   | ---- | ------- | ------------ |
   | 0 | prints `target` and `source` | record both in `steps/00-route.md` |
   | 3 | both `dev` and `develop` exist | rule on it in the block below — the evidence is which of the two recent PRs target |
   | 4 | no target, or `--pr-to` names a branch the remote lacks | ⛔ STOP, ask for `--pr-to` |
   | 5 | standing on the target or the default branch | ⛔ STOP: check out the feature branch yourself. ⛔ **The chain never creates one** — not even here, where it would be convenient |
   | 6 | dirty tree, or detached HEAD | ⛔ STOP: a per-task commit would sweep unrelated changes in. The chain's own artifacts under `.claude/claude/` do not count |

   Also read `gh_issue:` from the input's frontmatter. It is the issue every commit and the PR are
   `Part of`. Absent → no issue is linked; ⛔ never one guessed from a branch name.

6. **Which agents fill the slots?** Never a question — read, decided, and printed.

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/agents.py" scan --repo <root> --base <chain-dir> \
       [--map <map-file>] [--off]
   ```

   It reads the frontmatter of `<repo>/.claude/agents/*.md` — ⛔ the lead never opens an agent's
   body — and writes `agents.md` and `agents.json`. From here on the chain dispatches **slots**, and
   `agents.py resolve` names the agent: the project's own where one fits, the agent this skill used
   before 6.9.0 where none does. `references/agents.md` holds the slots, the precedence and the match.

   ⛔ **Print what it prints into the chat, verbatim, now** — before phase 01 spends anything — and
   again as the last thing the run reports (`agents.py report --base <chain-dir>`). It names every
   project agent the run will not use and why: `S1` no `tools` declared, `S2` no slot fits or the
   tools contradict it, `S3` the body commits, pushes or branches, `M1`/`M2` a map entry refused —
   each with what runs instead and how to fix it. An agent skipped in silence reads to the user as
   an agent in use. ⛔ **Not a gate**: it is posted, and the run carries on.

   `scan` exits 0 whatever it finds. A slot with several equal candidates is printed as such: pick
   from `agents.md` — frontmatter only — and record it with
   `agents.py pick --base <chain-dir> --slot <slot> --agent <name> --reason "<one line>"`.

Settle whatever of 2–5 is still open through `/ktkit:self-decide` — each one's default is the proposal it attacks — and print the rulings as **one block**, once, so a wrong one is overturned by rerunning with the flag. ⛔ Nothing waits for an answer. A run that passed a lane flag, `--resume`/`--fresh` and `--plan` has nothing to rule on and goes straight to 01.

Write the gate mode `auto` to `<chain-dir>/gates`, so the execute skill at 05 and a later `--resume` read the same answer. It is the only mode since 7.0.0: a `--resume` of an older run whose file still says `confirm` rewrites it to `auto`.

Record the lane **and how it was decided** in `steps/00-route.md` — `flag`, `frontmatter`, or
`asked`. When the artifacts later turn out to be the wrong kind, that one word says whether the
chain guessed or was told. Then initialise `resolved.md` and `manifest.md`.

| Lane | 01 | 03 | 04 | 05 (only with `--execute` / `--full`) |
| ---- | -- | -- | -- | -- |
| BUG | `/ktkit:rca` | `/ktkit:bug-fix-specs` | — | `/ktkit:bug-fix-execute` |
| CR | `/ktkit:cr-delta` | `/ktkit:feat-req-specs` | `/ktkit:feat-req-plan` | `/ktkit:feat-req-execute` |
| NR | `/ktkit:analyze-feat` | `/ktkit:feat-req-specs` | `/ktkit:feat-req-plan` | `/ktkit:feat-req-execute` |
| TRIVIAL | — | — | — | a test-driven change, no spec |

**CR analyses differently from NR, and that is why it is a lane.** `/ktkit:analyze-feat` starts from
nothing and asks what to build. A CR starts from a spec somebody approved and tasks somebody may
already have built, so `/ktkit:cr-delta` asks the other question — *what did we already do that this
undoes* — and answers it from this run's task-state ledger rather than by re-reading the repository.
Phases 03 and 05 are shared with NR: once the delta is known, amending a spec and applying it are the
same work.

⛔ **A CR with no approved spec to change is not a CR.** `cr-delta` stops, and the request is routed
as NR — there is nothing to subtract from, and reconstructing the old behaviour out of the code is
the expensive pass this lane exists to avoid.

**TRIVIAL has no 01 and no 03**, so `--execute` is not optional for it — see `references/lanes.md`
for the four conditions that must all hold before the lane may be named at all.

### 01 — analyse

Run the lane's analysis skill on the input. It writes `A` and, by design, **asks nothing**: its
unknowns land in a table rather than in a question. Record the path in `steps/01-analyze.md`.

⛔ **How a phase skill runs — 01, 03, 04 and 07 alike.** Each is one subagent on the cell `senior`. Write its prompt — `Run <the phase's skill> <its arguments>` (the lane's `/ktkit:<skill>` for 01, 03 and 04; `/speckit-converge` for 07), the run directory, the ledger path, the run's `--profile` when one was given, and the instruction to register and label its own dispatches with `--base <chain-dir>` — to a file, register it with the command under "Before every dispatch" (`--agent <skill> --agent-type <phase agent> --cell senior --slot phase-<NN> --task <NN> --attempt <n>`), make the printed label the prompt's first line, dispatch the phase agent as `subagent_type`, and pass what its `pass:` line says. The phase agent is `general-purpose` — unless the assignment step 00 printed names `phase → …` or `phase-<NN> → …` (only an `agents.map.yml` can: the slot is never matched automatically, references/agents.md); then it is what `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/agents.py" resolve --base <chain-dir> --slot phase-<NN>` prints, and the gate refuses any other `subagent_type`. The subagent invokes the skill with the Skill tool; the lead reads only the paths and the gate block it reports. A phase run in the lead would run on the session's model instead of its cell's.

### 02 — self-clarify

The step that makes the chain worth building. Detailed in `references/self-loop.md`; the shape is:

```
read ONLY the gate block of A            ← not the whole report
for each unsettled row:
    ledger --lookup  → HIT ⇒ skip, cite the existing row
                     → MISS ⇒ queue it
round = 1
while queue and round <= --rounds:
    take at most 5, dispatch the slot's agent — resolver-business for what the
    system SHOULD do, resolver-code for what the code DOES (agents.py resolve);
    one question per agent, all in ONE message so they run concurrently
    each returns ONE line; append it to the ledger; drop what reached T1..T3.5
    round += 1
survivors are T4. Cap at 3, merge the rest into one representative row.
ledger --metric  → below 0.70 and rounds left ⇒ loop again
                 → below 0.70 and out of rounds ⇒ say so in the step file,
                   ⛔ do not open the gate and do not call the artifact clean
upsert A's gate block:  upsert_block.py <A> --block - --marker chain
```

⛔ The lead never opens the files the resolvers read. It holds the question, the tier, and a
one-line conclusion with its citation.

A reply from a project agent goes through `agents.py check-reply --slot <slot>` before it reaches the
ledger. Exit 1 ⇒ dispatch the same question once to `ktkit:escalation-resolver` and use that answer.
⛔ Prose never enters the ledger.

### 03 — spec

Run the lane's spec skill, pointed at `A`, and **pass it the ledger path**. That skill runs its own
ladder — the chain does not run one for it — but the ledger stops it re-asking what step 02 settled.

**Then the project's spec gate, when it has one.** `agents.py resolve --base <chain-dir> --slot
spec-gate --record --key <key>` exit 1 ⇒ there is none; skip this paragraph. Otherwise register it with the same `--key <key>`, `--cell senior --slot spec-gate --agent-type <that agent>` (the label measures; the project's agent keeps its own model, R18) and dispatch that agent with `spec.md`
(or `fix.md`), the ledger path and the reply format — `APPROVE`, `REJECT: <reason> — <path:line>` or
`NEEDS-HUMAN: <question>` — checked by `check-reply --slot spec-gate`. The project declared that role a
gate, so the chain does not overrule it:

| Reply | What happens |
| ----- | ------------ |
| `APPROVE` | recorded in `steps/03-spec.md`; continue |
| `NEEDS-HUMAN` | the question becomes a T4 row of this step's gate — inside the three-row cap, not a new gate |
| `REJECT` | ⛔ **a hard stop**, like a preflight failure: there is no default to accept. Write the reason and its `path:line` into `steps/03-spec.md` and the manifest, and stop |

Its HARD STOP is **conditional here**: `--metric` clean and no OPEN row ⇒ print the ✅ and 🟡 tables
into `steps/03-spec.md` and continue. Otherwise this is the gate. See below — it is settled through `/ktkit:self-decide`, written as auto-accepted, and the run continues.

### 04 — plan

`--plan no` ⇒ skip, and say in `steps/04-plan.md` that `B` is where the chain stopped and why. With `--execute` too, step 05 runs only when the feature dir already holds `plan.md` and `tasks.md` from an earlier `/ktkit:feat-req-plan` and holds no `runbook.ref`; otherwise it stops at its precondition, naming that skill. ⛔ A `runbook.ref` has one verdict in a chain run, whichever flags it ran with: the chain hands over — `feat-req-plan` stops before writing a plan, and `feat-req-execute` stops at its runbook fork without ruling.

`--plan yes` ⇒ run `/ktkit:feat-req-plan` as a phase subagent (see 01) on the feature dir with the run directory and the run's `--profile`. It is the one path that writes `plan.md` and `tasks.md` in a run: it preflights, pins the feature directory, rules on the runbook fork, runs `/speckit-plan` and `/speckit-tasks` under its speckit guard, rules on the plan gate and runs `/speckit-analyze`, writing its rulings to `steps/04-plan.md`. If `runbook.ref` is present the chain **stops here and hands over**: this skill does not read a runbook, does not run a command taken from one, and does not call the skill that produced it.

⛔ **The pin is confirmed before `/speckit-plan` runs — 03 writing the spec is not proof it still holds.** `/ktkit:feat-req-plan`'s guard runs `speckit_pin.py --verify --dir <feature-dir> --repo <root>` and repins on exit 1, and copies a real `plan.md` to `plan.pre-speckit.md` before the template copy, which is unconditional and takes no backup. `/speckit-plan` resolves its feature directory from `.specify/feature.json` — one mutable pointer for the whole repository — and a pin aimed at an unrelated feature writes into **that** feature's directory and reports success. ⛔ Never call `/speckit-plan` here directly: a second path to a plan is how one run ends up with two.

Anything the plan reveals that contradicts the spec is **synced back** — see below.

### 05 — implement

Only with `--execute` (which `--full` implies). Runs the lane's execute skill, with the run
directory, through STEP 8.5 — converge is step 07's, which loops back here with any task it appends, so the execute skill never converges under the chain. This step owns every worker dispatch and the counting of attempts; on the BUG lane it follows `/ktkit:bug-fix-execute`'s schedule — `junior` for attempts 1 and 2, each with the guard (R3), `senior` for attempt 3, then a hard stop — which replaces the two-failure raise below. Its approval stops — a HIGH/CRITICAL blast radius, an incomplete checklist — are gates; the plan gate and the analysis findings were step 04's. They are "expensive if wrong", which is the definition of T4.
None of them stops: the skill reads `auto` from `<chain-dir>/gates`, settles each through `/ktkit:self-decide` — the gate's recommendation is the proposal it attacks — records the ruling under *Auto-accepted gates* in `steps/05-implement.md`, and continues.

**TRIVIAL has no execute skill.** It runs `superpowers:test-driven-development` directly against the
one file, under the ceiling in `references/lanes.md`: a failing test first, then the change, then
`superpowers:verification-before-completion`. There is no spec to diverge from, so the deviation
record below does not apply to it — what applies instead is the ceiling, and crossing it escalates
to CR rather than finishing.

#### ⛔ Freeze the contract before the first edit

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/contract_freeze.py" \
    --base <chain-dir> --dir <feature-dir> --freeze
```

This records a hash of `spec.md`, `plan.md` and `tasks.md` as they are now. A
change request arriving mid-phase is the one case where two people edit the same
contract at once, and nothing crashes when they do: the worker finishes something
that satisfies a spec nobody approves any more, and the run reports success.

Check before each step boundary, and before phase 06:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/contract_freeze.py" --base <chain-dir> --check
```

Exit 3 ⇒ the artifacts moved. ⛔ **Do not merge, and do not decide whether it
matters:**

```
--block --reason "contract revision: <what arrived>"     the run is BLOCKED
/ktkit:cr-delta <cr-file>                                what it reaches
--resume --affected T03,T07                              only those re-run
```

⛔ **`--resume` demands the affected list.** A resume that re-runs everything has
thrown away the progress blocking existed to protect, and the whole point of
recording `touched` per task is that the affected set is already known.

⭐ **Pass the run directory and require a deviation record.** The execute skill records every
divergence **at the moment it happens**, into `<chain-dir>/deviations.jsonl`:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/deviation.py" add \
    --base <chain-dir> --repo <root> --source "spec §4.2" \
    --said "POST /exports returns 202" --did "returns 201" \
    --why "202 needs a job queue the spec does not describe" \
    --evidence src/api/ExportController.cs:88 [--contract]
```

⛔ **The spec is not touched here.** Editing it mid-phase would stop it being a stable reference
during the very phase that reads it, would let a contract-level change land before anyone approved
it, and would leave an aborted run with a specification describing code that was rolled back — worse
than the original problem. Step 06 does the writing, at a boundary.

⭐ **Why the moment matters:** the reason is the one part nobody can reconstruct afterwards. A diff
shows that the code differs; it never shows why somebody chose that. `--why` is mandatory and the
lint refuses a row without it.

Nothing diverged? That is a **statement**, not a silence:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/deviation.py" none --base <chain-dir> --repo <root>
```

#### ⛔ The free gate runs first, and the reviewer never sees code that failed it

```
worker finishes ──► build · test · lint · typecheck        0 tokens, 0 usage
                              │
                        FAIL ─┴─ PASS
                          │        │
                   back to worker  superpowers:requesting-code-review
                                                            costs usage
```

⛔ **A reviewer must never be dispatched over code that does not compile.** Every finding it returns
is then about a file the compiler would have rejected in a second, and the run pays model usage to
be told something free. This is a cost lever and a quality lever at once, which is rare enough to be
worth stating twice.

**The command comes from the repository, never from a guess.** `preflight.py --groups testcmd` says
which file states it — `package.json` `scripts.test`, a `Makefile` `test:` target, `pyproject.toml`,
`pytest.ini`, `tox.ini`. Read that file and use what it says.

⛔ **`SKIP` means rule, once — never ask.** No file states a command ⇒ look where the repository runs its tests anyway (CI workflow files, the README, a `scripts/` runner) and settle it through `/ktkit:self-decide` in the same block as the other step-00 rulings. Write the ruling to `<chain-dir>/testcmd` and never revisit it in that run. Nothing found ⇒ write `none — searched <where>`: the free gate then claims no green for any task, and the final report says every task is unverified.
⛔ Never infer `npm test` from a `package.json` that has no test script: a green from the wrong
command is worse than no gate, because it is believed.

A failing gate sends the work back to the worker. It is not a finding, not a deviation, and not
something to note and carry forward — it is unfinished work. Add one to the task's `gate_fails` in `execution.yml` before the worker gets it back.

#### The brief, the worker, and the guard

A task is worked from a **brief**, written when the task becomes `ready` and not
before — exact paths, interfaces, acceptance, the failing test, and the verify
command. ⛔ Writing every brief up front and then having a change request kill a
third of them pays twice for the same tasks. `references/execution.md` holds the
five slots and why each one is load-bearing.

⛔ **The lead writes the brief, in both profiles.** It is the step that turns open work into closed work — a senior ruling — and it is never handed to a worker to save tokens. A brief with a slot it cannot fill is completed by the lead before any worker is dispatched; a missing slot never becomes a worker's question.

**Which cell works the task** is the task's `level`, set with its tier when the brief is written (`references/execution.md`, "Level"): senior first — it touches a contract, a schema or a migration and no senior reviewer runs after it; then middle — tier R2, its `interfaces` slot links to another task, or it spans more than one subsystem; junior — tier R0 or R1, one subsystem, all five slots filled. `level: junior` → cell `junior`, `level: middle` → `middle.write`, `level: senior` → `senior`. Record it as `level:` in `execution.yml`; a `junior` task is at least tier R1 (R3).

**Which agent works the task** is decided when the brief is written, from the brief's `files` slot:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/agents.py" resolve --base <chain-dir> \
    --slot worker --paths <the brief's files, comma-separated> --record --key <task>-a<attempt>
```

It prints `<agent>\t<source>` — the project's worker whose paths cover the task, or
`general-purpose` when none covers all of it. Exit 3 lists equal candidates: pick from `agents.md`.
Record both as `agent:` and `agent_source:` in `execution.yml`. A worker from the project brings its
own rules; the brief still adds the chain's: no commit, no push, no branch — the chain commits.

Register the worker with the same `--key <task>-a<attempt>`, `--agent-type <that agent> --cell <the level's cell> --slot worker --task <id> --attempt <n>`, and pass what its `pass:` line says, like every other dispatch — the gate then holds the dispatch to the agent the paths chose. Each attempt gets its own key, and the resolve is recorded again for it. 

#### Engine — only when the mode is not `claude`

The engine mode is `models.py show`'s, or the run's `--engine` (passed on like `--profile`); under `orchestrate off` it is `claude` whatever `--engine` says. With `claude` skip this subsection: nothing is routed, no extra command runs, and nothing below is recorded. With `codex` or `auto` (the default since 8.1.0), follow "The lead's procedure for one Codex line" in references/models.md, "Routing" — the executor preflight once at step 00, then one `route.py plan --base <chain-dir> --group <g> --wind-down <the run's> [--transport o] [--keep-open] [--challenge] …` per `parallel_group` (the run's own flags passed on), and dispatch exactly what each JSON line says. `claude` ⇒ the worker as above, with the `agent` the line names. `codex` with `transport: x` ⇒ write each line's brief to `<chain-dir>/briefs/<task>.md` and run them all with one `route.py run --base <chain-dir> --group <g> --briefs <chain-dir>/briefs --repo <root> --data "${CLAUDE_PLUGIN_DATA}"` ("One command for steps 3–6" in that procedure; add `--ignore <sha>` for each commit the lead made meanwhile), outside the Bash sandbox and in the background while the group's `claude` workers run, then step 7 for each line; `codex` with `transport: o` ⇒ "Transport `o`" in the same file, wave by wave. `done` ⇒ its last attempt passed; nothing to dispatch. A24 is a task the lead writes into `execution.yml` before the first task of step 05 when the run passes `--challenge` (`action: A24`, `of: spec.md`, `plan.md` or `fix.md`); a phase subagent never routes — a critic it needs is `/ktkit:self-decide`'s own Claude subagent. The R2 review and, on a Claude-written diff touching a contract, schema or migration, the second eye are A12 tasks decided the same way (references/models.md, "The cross layer"); `skip` ⇒ that judgement does not run. `--challenge` turns A24 on. A Codex judge's verdict goes back like the reviewer's. `hold` ⇒ the group's probe runs alone; plan the group again once it has run. `wind-down` ⇒ the wind-down. `stop` ⇒ the `senior` ceiling below. `invalid` ⇒ fix the field it names, then plan again. Write each attempt's engine and binding into its `attempts:` entry (procedure step 7), and `agent_strength:` / `agent_file:` from `agents.py resolve --json` — only in this mode.

⛔ **The lead never picks an engine and never writes a `codex exec` line `route.py` did not print** — its job is to name the action right. The free gate, the guard and the reviewer run on a Codex diff exactly as on a Claude one; the commit-and-push check before the guard is the lead's (`route.py vcs`, procedure steps 3 and 6), because the guard only sees the brief and the diff.

#### ⛔ Two failures on one cell raise the task one cell — never into the other profile

Every attempt is appended to the task's `attempts:` in `execution.yml` — its number, cell, profile and verdict (`pass`, `gate-fail`, `guard-violation`). An attempt fails when the free gate FAILs or the guard returns `VIOLATION`. The same task failing **twice on the same cell in the same profile** — counted from `attempts:`, not from the totals — is dispatched again one cell up in that profile: `junior` → `middle.write` → `senior`. Write `escalated_from: <the cell it left>` and `escalation_reason: <the two failures, one line>` into the task's `execution.yml` entry, and register the next attempt with `--cell <the new cell> --escalated-from <the cell it left> --attempt <n>`. The counters are kept: a raise is not a reset.

`senior` is the ceiling. Two failures on `senior` stop the task and the run: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/contract_freeze.py" --base <chain-dir> --block --reason "T03 failed twice on senior"`, then report it — a hard stop, like a preflight failure, with nothing to rule on. ⛔ **A run on profile 2 never borrows a cell of profile 1** (R10) — that is a spending decision the user made with the switch. The final report prints the rerun command, `/ktkit:chain <file> --resume --profile 1` (after `contract_freeze.py --base <chain-dir> --resume --affected <the task>`), when the run was on profile 2. On that rerun the task's failures count afresh on profile 1's cells, starting at its level's cell; the earlier attempts stay in `attempts:` and in the totals.

⛔ **The worker receives the brief and nothing else.** Never the conversation: a
transcript carries the decisions *and everything that lost*, and a worker that
can see a rejected option will occasionally build it.

Then, before any reviewer:

```
Agent(subagent_type: "ktkit:minimal-diff-guard")   ← brief + changed files only
                                                     registered with --cell guard; passes its `pass:` line
```

It returns `UPHELD` or `VIOLATION` with a `path:line`, and it changes nothing.
⛔ **A `VIOLATION` goes back to the worker, it is not a review finding.** Add one to the task's `guard_violations` first. Two
things downstream need a diff to mean exactly one thing: `/ktkit:cr-delta` answers
*what does this change request undo* from what each task recorded touching, and
`deviation.py` anchors every divergence to a line number. A worker that tidied
three neighbouring files has made the first a lie and moved the second's anchors.

How much review a task earns is its **tier**, assigned at routing and recorded in
`execution.yml`: R0 the free gate only, R1 adds the guard, R2 adds the reviewer
below. Same ratchet as everywhere else — raised when something surfaces, never
lowered, and never by the work being reviewed.

#### Then, and only then, the reviewer

```bash
# gate PASS, and not before
```

`agents.py resolve --base <chain-dir> --slot reviewer --record --key <key>` names the reviewer. The project's own reviewer
⇒ register it with the same `--key <key>`, `--cell senior --slot reviewer --agent-type <that agent> --task <task> --attempt <n>` and dispatch it with the brief and the changed files. Otherwise invoke
`superpowers:requesting-code-review` on the change. That skill dispatches its own reviewer and its prompt cannot carry the label, so a default R2 review is not measured per cell yet: write `review: unlabelled (superpowers)` in the task's `execution.yml` entry. This is the step that costs usage, and it
is worth it precisely because everything a compiler can answer has already been answered for free.

⛔ **Gate FAIL ⇒ this step does not run at all.** Not "runs with a note", not "runs and mentions the
failure" — a reviewer given broken code spends its attention on the breakage and returns findings
about a file that was never going to ship in that state.

Findings come back as ordinary work for the worker — add their number to the task's `review_findings` — and the free gate runs again afterwards: a change
made in response to a review is a change, and it can break the build like any other.

#### `--full`: commit the task the moment it passes

A task is committed when the last check its tier requires has passed and it is marked `done` in
`task-state.md` — not at the end of the phase. The brief, its deviations and the gate result are on
disk at that moment; by the end of the phase the reason a task was built the way it was has left
context, and the commit body is the main source `/ktkit:create-pr` writes the PR from. It never opens
the diff, so a commit that says less than the run knew is a PR that says less.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/ship.py" done --repo <root> --run <rel>/<base> --task T03
#  exit 0 ⇒ already committed (a --resume) — skip to the next task
git add -- <the task's touched paths>              # ⛔ never -A, never .
python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/ship.py" staged --repo <root> --base <chain-dir> --task T03
python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/ship.py" compose --base <chain-dir> \
  --run <rel>/<base> --task T03 --type <type> --scope <scope> --subject "<outcome>" \
  --why "<…>" --what "<…>" --verify-cmd "<the free-gate command>" [--issue <gh_issue>] \
  > <chain-dir>/steps/commits/T03.txt          # mkdir -p it first
git commit -F <chain-dir>/steps/commits/T03.txt
```

| Part | Where it comes from |
| ---- | ------------------- |
| subject | `<type>(<scope>): <outcome>`, ≤ 72 characters, English, the outcome a user would notice |
| `Why:` | the requirement the task serves, quoted from `spec.md` (or `fix.md`) and the issue. ⛔ Never written from the code |
| `What:` | the brief's **acceptance** slot, said as what now happens |
| deviations | `compose` adds every row of `deviations.jsonl` anchored in a touched file, contract-level ones marked — or says none were recorded |
| `Verified:` | the free-gate command that actually passed. ⛔ Never a command that was not run |
| `Files:` · `Spec refs:` | from the task's `done` row |
| `Part of #N` | the input's `gh_issue`, when it has one |
| `Chain-Run:` · `Chain-Task:` | the trailers `done` finds, so a resume never commits a task twice |

`compose` lints what it prints and refuses a message `create-pr` could not use: a long or
non-conventional subject, a missing section or trailer, Vietnamese prose. `staged` refuses a path the
task never touched and anything under `.claude/claude/` — **chain artifacts are never committed**.
Either refusal sends the step back; neither is overridden.

| Lane | Commits |
| ---- | ------- |
| CR · NR | one per task, `--task T03` |
| BUG | one: the fix and its regression test, `--task fix --touched <paths>`, `Why:` from `fix.md`'s root cause |
| TRIVIAL | one, `--task trivial --touched <the one file and its test>` |

Converge rounds append tasks; each is committed the same way. ⛔ Never `--amend`, never squash,
never rewrite a commit already made — a per-task history is what lets one task be reverted alone.

### 06 — sync back

⛔ **A specification that disagrees with the code is worse than no specification**: it reads as
authoritative and is quietly wrong. Somebody opens it three months later, believes it, and builds on
a shape that was never shipped. Closing that is not optional.

A bulk edit this step hands to a worker (A21) is routed like a step-05 task when the engine mode is not `claude` — see step 05, "Engine".

**1. Lint the record. A failure is a stop, not a warning.**

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/deviation.py" lint --base <chain-dir> --repo <root>
```

| Result | What you do |
| ------ | ----------- |
| `LINT … 0 unsafe` | continue |
| exit 1 | ⛔ **STOP.** A deviation anchored to a line that is not there reads as verified and is not. Fix or withdraw the row. |
| `NOT-ANSWERED` | ⛔ **STOP.** Nothing was recorded and no `--none` was declared, so nobody answered the question. Silence is not "nothing diverged". |
| `DECLARED-NONE` | continue; the block will say so, with when it was declared |
| `⚠️ contract-level` | see 3 below — **a gate, not a sync** |

Anchors are re-checked against the tree, because a `path:line` captured mid-phase drifts as the code
keeps changing. A line that moved is **re-resolved** and marked; a line that is gone is a stop.
⛔ Without that, every anchor only means "true at some point".

**2. Render once, into both files.**

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/deviation.py" render --base <chain-dir> --repo <root> \
  | python3 "${CLAUDE_PLUGIN_ROOT}/scripts/upsert_block.py" <spec.md> --block - --marker chain
```

Then adopt the block the run just wrote: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/contract_freeze.py" --base <chain-dir> --adopt sync`. It re-freezes over that block and nothing else — `plan.md` and `tasks.md` must be as frozen, ticked checkboxes aside — so the next boundary's `--check` reads only an outside edit as drift; exit 3 ⇒ something else changed — block the run as above.

The same rendered table goes into `.implt.md`. ⭐ **Neither is authored separately, so they cannot
drift, and reading `spec.md` alone is enough** — which is the point: a hand-written table in one file
and a hand-written table in the other are two authorings that can disagree.

The block sits at the end of the file; every character above it is copied through untouched, so
citations into the spec keep their line numbers. The marker is `chain`, so a `docs-review` block in
the same file is neither read nor overwritten.

```markdown
## Sai khác phát hiện lúc thi hành — <date>
| # | Nguồn | Spec nói | Thực tế | Vì sao | Bằng chứng | |
```

**3. A contract-level row is a gate.**

Implementation detail syncs on its own. A change to what the spec **promises** does not: an
acceptance criterion, an API shape, a dropped requirement. Somebody is integrating against those.

⇒ Any row marked `--contract` is settled through **`/ktkit:self-decide`** before it is written — the ruling is whether the spec may say what was built, or whether the code must go back to what the spec promised. The row is written into the block and also listed under *Auto-accepted gates* in `steps/06-syncback.md` and `manifest.md`, so a promise that changed is visible in one place rather than buried in a table. ⛔ "It could not be done" is not "it
did not need doing" — the row still says which.

⚠️ This is a **third** gate, and it does not count against the two below: it is not a question, it
is confirmation of a change that has already happened.

Conflicts found in step 04 go into the same block, by the same route.

### 07 — converge

Only with `--execute` or `--full`, and only on the CR and NR lanes. **This is the step that closes the loop.**

Every step before it compares one document with another: analysis against request, spec against
analysis, plan against spec, deviations against spec. Not one of them opens the delivered code and
asks *does this satisfy what we said it would do*. `/speckit-converge` does exactly that, and it is
the only step in the whole path that does.

```
/speckit-converge
```

It runs as a phase subagent (see 01), on the cell `senior`, with the verified feature dir in its prompt; it runs `speckit_pin.py --verify --dir <feature-dir> --repo <root>` right before each `/speckit-converge` (exit 1 ⇒ repin first) — the pointer is shared, and steps 05 and 06 ran in between. When it appended tasks, adopt them before going back to 05 — `contract_freeze.py --base <chain-dir> --adopt append` — which re-freezes only over tasks appended at the end of `tasks.md` (`spec.md` and `plan.md` must be as frozen; step 06's block was adopted with `--adopt sync` at its own boundary); anything else exits 3 and blocks the run as at any boundary. Ticking a task `[X]` is never drift. It is **append-only by its own contract** — its operating constraints say its only write is a new
`## Phase N: Convergence` section in `tasks.md`, and that it must leave the file byte-for-byte
unchanged when nothing is missing. So there is nothing to enforce here. There is something to avoid
breaking: ⛔ never edit, renumber or reorder what it appended, and never let a later step rewrite
`tasks.md` wholesale.

**The BUG lane does not run it.** It has no `tasks.md` and no plan phase; what a bug converges
against is its failing test, and `/ktkit:bug-fix-execute` already turned that green.

#### ⛔ Two rounds, and the third does not exist

```
converge ─► appended tasks ─► 05 implement ─► converge      round 1
         ─► appended tasks ─► 05 implement ─► converge      round 2
         ─► anything still missing                          ⛔ STOP
```

Round 3 is not a third attempt — it is a different problem. Work still missing after two rounds of
*find the gap, build the gap, look again* is not missing code; it is a spec that is wrong or
ambiguous, and appending more tasks is paying to chase a target that moves every time you reach it.

At the cap:

1. ⛔ **Append nothing.** The convergence section from round 2 stands as the record.
2. Write the reason into `manifest.md`: which gaps survived both rounds, what was appended each
   time, and which reading of the spec each gap implies.
3. Rule through **`/ktkit:self-decide`** on which reading of the spec section you believe is wrong or ambiguous is the right one. This is the same third-gate exemption the contract-level deviation has: it is a report of something that happened, not a question about what to do next. Name that section and the ruling in `manifest.md` under *Auto-accepted gates* and continue: the surviving gaps stay open, and `--full` carries them into `pr-context.md`.

Record the round count in the manifest as it goes. A run that shows `converge round 1 clean` cost one
call; one that reaches the cap silently, with nothing saying it did, is how a loop becomes a spiral.

### 08 — hand-off (`--full` only)

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/ship.py" context --base <chain-dir> \
  --lane <lane> --input <input> [--issue <gh_issue>] > <chain-dir>/pr-context.md
```

Built from the run's files, never from this conversation: the tasks delivered, every question the
user settled at a gate (with what they chose — the only record of a rejected option the PR may cite),
what is still open, T3.5 assumptions with their falsifiers, every deviation, and the manifest's
status column, which carries the converge result. Record the path in `steps/08-handoff.md`.

Runs after 06 and 07, so a deviation lint STOP or a converge cap stops the run **before** a PR exists.

### 09 — pull request (`--full` only)

Invoke **`/ktkit:create-pr`**:

```
/ktkit:create-pr --from <source> --to <target> --context <chain-dir>/pr-context.md
                 [--issue <gh_issue>] [--draft] [--lang en|ja]
```

`<source>` and `<target>` are what step 00's gate printed. create-pr pushes the branch with a plain
push, writes the body from the commit bodies plus the context file, opens the PR and hands it to
`/ktkit:resolve-conflict-pr`. Its own stops stand: a diverged branch is a stop. A PR already open for
the same branches is rewritten through `/ktkit:pr-writeup` instead — recorded in `steps/09-pr.md` with
its URL, and the step counts as done.

Record the PR URL, its number and the conflict result in `steps/09-pr.md` and the manifest.

## The gate

At most **two questions** in a whole run, and a clean run has none:

| When | Where |
| ---- | ----- |
| T4 survivors after step 02, or the spec skill's own T4 pool | step 03 |
| `/speckit-analyze` CRITICAL (step 04, in `/ktkit:feat-req-plan`), or blast radius HIGH/CRITICAL (step 05) | step 04 · 05 |

⭐ **A contract-level deviation is a third stop and is not counted here**, because it is not a
question: the change has already happened, and what is being asked is whether the specification may
be rewritten to say so. Only `--execute` runs can reach it.

⭐ **An intent conflict `/ktkit:resolve-conflict-pr` rules on at step 09 is not counted either**, for the same reason: the work is finished, and what is ruled is which side of a merge to keep.

Format is `/ktkit:escalation-ladder`'s three tables: ⛔ CẦN CHỐT (≤3 rows, each with a default that
is **already applied** and a recommendation), ✅ ĐÃ TỰ CHỐT, 🟡 GIẢ ĐỊNH CÓ BẰNG CHỨNG.

**Nothing waits on the user.** Every row is settled through **`/ktkit:self-decide`**: the row's default is the proposal it attacks, and the ruling replaces the default when the debate overturns it.

| Mode | The gate |
| ---- | -------- |
| `auto` — the only mode | Write the block into the step file and `manifest.md` under *Auto-accepted gates*, close each T4 row in the ledger with the ruling as its conclusion and `auto-accepted: self-decided — <one-line reason>` as its evidence, and continue. ⛔ Do not post it to the user and do not wait. |

A hard stop — preflight exit 1, the `--full` branch gate, a deviation lint failure, a third failed bug-fix attempt — has no default to rule on and stops either way; it reports what is missing, it does not ask for approval.

⛔ **An auto-accepted row is not a user decision**, and nothing downstream may call it one: its
evidence says `auto-accepted`, and `ship.py context` lists it apart from what a user decided.

## The manifest

One row per step, appended as it completes. It **is** the resume instruction.

```markdown
| Step | File | Status | Consumed by |
| ---- | ---- | ------ | ----------- |
| 00 | steps/00-route.md | complete | 01 |
| 01 | steps/01-analyze.md | complete | 02 |
| 02 | steps/02-clarify.md | partial: 3 of 5 unknowns resolved, budget reached | 03 |
```

Partial work beats work that looks complete: a step file covering half its job while reading as
finished cannot be told from a finished one, by a human or by the next phase.

## Cost — measured at every boundary, written to a file

### Step 00 — before anything is spent

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/quota.py" --gate <wind-down> --all-windows
```

A window already at the wind-down threshold — session or any weekly one — is the only reason not
to start. `SKIP` is **not** a stop: failing to read the quota is not the same as being out of it, so
the run continues and writes `quota not-checked: <reason>` into the manifest.

`--budget` is not asked for. Passed, it is a hard ceiling; absent, there is none.

### The window watch — started at step 00, alive for the whole run

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/window_watch.py" \
    --base <chain-dir> --wind-down 96 --interval 100        # run_in_background
```

Every 100 seconds it reads every session and weekly window. Below the threshold it does nothing.
The first reading at or above it trips `checkpoint.md` into `wind-down` and **exits** — and a
background command that exits wakes the lead. Restart it after a `--resume`.

⛔ **Nothing forecasts any more.** An earlier version refused to start phase D because the window
left, converted into tokens at the run's own rate, was smaller than what phases A–C had cost — with
44% of the session unspent. That rule guessed phase D's cost and stopped a run with room in it. A
half-changed repository is still worse than an unchanged one; the answer is the checkpoint below,
which makes a stop at any sub-step resumable, not a refusal to begin.

### `checkpoint.md` — one file, written as the work happens

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/checkpoint.py" mark --base <chain-dir> \
    --agent worker-T03 --task T03 --step "2/5 write the failing test" --state done \
    --next "implement the handler" --files src/a.py,tests/test_a.py
```

**One file per run**, however many agents: a section per agent, a line per milestone, every line
stamped `YYYY-MM-DD HH:MM`, the run's status in the header. Six workers with five sub-steps each
write thirty lines into one file, never six files. Writes are serialised by a lock on the run
directory.

⭐ A milestone is written **when it is reached**, not at the wind-down. If the window runs out before
the wind-down finishes, everything up to the sub-step in flight is already on disk.

Every phase, and every brief a worker receives, carries two rules (`references/execution.md`):

1. Mark each sub-step `done` the moment it is done, with what comes next.
2. ⛔ Before starting a sub-step, run `checkpoint.py status --base <chain-dir>`. Exit `3` means
   wind-down: **finish nothing new** — complete the sub-step already in hand, mark it, and return.
   Exit `4` means paused: start nothing.

### Wind-down — when the watch trips, or `--budget` is reached

1. Dispatch nothing new. Start no task, no phase, no review.
2. Wait for the agents in flight. Each finishes the sub-step it is in, marks it and returns.
3. With `--full`: commit every task that has passed its gate, through `ship.py` as usual. A task
   still `running` is **not** committed; its last milestone and touched files are in the checkpoint
   and the working tree is left as it is — never stashed, never reverted.
4. `checkpoint.py pause --base <chain-dir> --reason "<window> at <pct>%, resets <time>"
   --command "/ktkit:chain <input> --resume <the flags this run was given>"`, write
   `partial: paused at wind-down` into `manifest.md`, and print `checkpoint.py latest`.
5. Start the auto-resume in the background, and end the turn:

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/window_watch.py" \
       --base <chain-dir> --await-reset --wind-down 96 --interval 100     # run_in_background
   ```

   It sleeps until the full window resets, reads again, and once **every** session and weekly
   window is back under the threshold it sets the checkpoint to `running` and exits. That exit
   wakes the lead. A window still full after its reset — a weekly one while the session refilled —
   is waited for in turn. ⛔ It resumes on a reading, never on the clock alone.

The trip and the pause each record the window percentage, so how much of the last 4% a wind-down
actually used is measured, not assumed.

### Resume — automatic

When the `--await-reset` watch exits and `checkpoint.py status` says `running`, the lead continues
**without asking**: it runs the `Resume:` line `checkpoint.py latest` prints, restarts the window
watch, and continues each task from its last milestone — the `next:` field names the sub-step. A
`--resume` typed by hand does the same, and runs `checkpoint.py resume` first.

⚠️ This needs the Claude Code session to still be open: the wake-up is a background command
exiting in it. A closed session resumes when you type the `Resume:` line. A task left `running`
is re-briefed from its brief plus that milestone, never restarted from scratch.

### The model profile — read again at every step

At step 00 and at the start of every later step:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" record --base <chain-dir> --step <step> --repo <root> \
    --data "${CLAUDE_PLUGIN_DATA}" [--profile <the run's --profile>]
```

It appends the profile applied at that step and the cell table to `<chain-dir>/models.json` — a record, never a source: the switch is read again every time, so `/ktkit:config 2` typed in another session reaches this run at its next step. `CHANGED` ⇒ write one ledger line saying so, because the numbers before and after that step no longer compare. A `--profile` given to the run is passed on unchanged: to this command, to every phase skill the run starts, and to every `dispatch_log.py --cell` call.

### After every phase

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/cost_log.py" wave \
    --base <chain-dir> --wave 02-clarify --readings --lead \
    --row 'resolver-1,A,148200,3100,14,96' --row 'resolver-2,A,…'

python3 "${CLAUDE_PLUGIN_ROOT}/scripts/budget.py" \
    --base <chain-dir> --budget <n> --window-advisory --step 02-clarify     # only with --budget
```

`--readings` adds the two quota readings at this boundary — Claude's highest active window and Codex's, each with its state — to `cost.jsonl`, inside the same call; a phase that dispatched no agent records them with `cost_log.py readings --base <chain-dir> --boundary <step> --lead`. They are recorded, never acted on here. `--lead` adds, in the same call, one `kind: lead` row with the lead's own requests since the run's last such row — read from the session transcript by `lead_cost.py`, split into the Claude-only baseline and the requests that routed work to Codex or read its result (TB 17.1–17.2); `cost.md` shows them in their own table, never in the agents' totals. No transcript ⇒ one `LEAD-SKIP` line, and the call still succeeds.

One call per phase, not one per agent: measured on a 43-agent wave, batching is ~521 tokens against
~4,106, and tracking that consumes a noticeable share of what it tracks is not worth keeping.

The same call also ingests the labelled dispatches: `cost.jsonl` gains one `dispatch` row for each one that finished, with its cell, profile, observed model and effort and its transcript usage, and `cost.md` gains a per-cell and a per-profile table. No second command, no per-agent call.

⭐ **Record the six pipeline skills too, not only the resolvers.** `chain` dispatches
`analyze-feat` (688 lines), `feat-req-specs` (611), `rca` (372) and three more as subagents, each
loading its whole body. `cost-model.md` measures that a long body is a tax on **every** spawn — a
four-tool agent with a long body came to 23,375 tokens against 6,619 for a short one — and nobody has
ever measured what these six cost. They are the largest unmeasured term in this skill.

With `--window-advisory`, `budget.py` returns `STOP` only when measured spend has reached `--budget`;
the lookahead, the window rate and `BUDGET-UNREACHABLE` are printed as notes. On `STOP`: run the
wind-down above.

⭐ **A boundary here is worth more than in `spec-recon`**, because each phase ends on a *complete
artifact*. Stopping after phase B leaves a finished spec, not half an evidence set.

### What lands on disk

```
<chain-dir>/cost.jsonl · cost.md         what each phase and each agent cost
<chain-dir>/budget.jsonl                 the gate's verdict at every boundary
<chain-dir>/checkpoint.md                every milestone, every agent, the run's status
<chain-dir>/dispatch.jsonl · dispatch.md what each agent was sent, against what it spent
<chain-dir>/lookup.jsonl                 every ledger lookup, and what it saved
```

Three rules: **missing is missing** (an agent that reported no usage is recorded as such, and the
total names how many it excludes and calls itself a floor — never an average) · **append-only** ·
**the lead's own turns are not in the total**, and the file says so.

### Before every dispatch

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dispatch_log.py" \
    --base <chain-dir> --agent <name> --wave <phase> --payload-file <path> \
    --cell <cell> --repo <repo root> --data "${CLAUDE_PLUGIN_DATA}" [--profile <the run's --profile>] \
    --task <task id, or the question's id> --attempt <n> --slot <slot> --agent-type <the agent you dispatch> \
    [--key <key>] [--escalated-from <cell>]
```

⛔ **Every dispatch of a run names its cell, and the label opens the prompt.** `--cell` registers the dispatch under a unique key and prints one line, `ktkit-cell: <cell> key=<key> run=<chain-dir>`. Make that line the **first line** of the prompt you send, unchanged. `hooks/model-record.py` reads it when the agent finishes and records the model and effort it really ran on; without the label the dispatch stays as unmeasured as before. The cell comes from `references/models.md`: a phase skill (01, 03, 04, 07) is `senior`, a resolver `junior.find`, an explorer `middle.find`, a worker the cell of its task's `level` (`junior`, `middle.write`, `senior`), the guard `guard`, the R2 reviewer `senior`. A phase skill running as a subagent labels its own resolver dispatches the same way, with the `--base <chain-dir>` it was given. `--agent-type` is the name the Agent call sends as `subagent_type` — without it the `pass:` line cannot know the agent's tier and the gate cannot check the name. When `agents.py resolve --record --key <key>` chose the agent, register with the same `--key <key>`, so the gate compares the dispatch with that choice. The second line it prints, `pass: …`, says exactly which `model` and `effort` the Agent call carries — references/models.md, "Passing a cell's pair" — and every dispatch passes it, the step-05 worker included.

The prompt a subagent receives is composed in the dispatch call and written nowhere, and it is
re-sent on every internal turn the agent takes. On a 24-agent `spec-recon` run, three candidate
explanations for the cost were fitted and all three failed — output tokens R² 0.145, tool calls
0.421, output × calls 0.025 — leaving 166,000–262,000 per agent unexplained. This is the term that
was never measured. ⛔ It is recorded and **not** cut: cutting an unsized term is how a tool-call cap
came to be proposed on a model the data later refused.

### What the ledger lookup saved

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/ledger.py" <ledger> --cache-metric
```

Pass `--record` to every `--lookup` so this has something to count. `references/self-loop.md` lists
the lookup as one of five places the tokens are saved and gives the arithmetic — 6,619 per spawn
against one grep — but nothing counted the hits, so it was an assertion. The metric reports hits as a
**floor** on tokens not spent, labelled `[derived]`, plus the near-misses between 0.45 and 0.60 —
the only evidence for whether `--threshold` sits where it should.

## Stop if you are about to

- Dispatch anything after `checkpoint.py status` says `wind-down` or `paused`, or after `budget.py`
  returned `STOP`
- Refuse to start a phase, or stop a run, on a forecast of what it will cost — only a window that
  measured at the threshold, or a ceiling that measured spend reached, stops anything
- Write a checkpoint anywhere but the run's one `checkpoint.md`, or only at the end of a step
- Invent a `--budget`; absent means no token ceiling
- Pause without starting the `--await-reset` watch, or ask before continuing once it has resumed
- Treat a `FOREIGN` row as an answer, or let one close a row in this run's ledger
- Read a source file in the lead because it would be quicker than dispatching.
- Dispatch `general-purpose`, `Explore` or `ktkit:escalation-resolver` for a slot `agents.py resolve`
  gave to a project agent — or a project agent to a slot it did not give it.
- Open a project agent's body in the lead; the frontmatter in `agents.md` is all a choice needs.
- Leave step 00's agent block out of the chat, or hold the run on it as if it were a gate.
- Let a project agent replace `ktkit:minimal-diff-guard`, or pass a `model` to an agent a project, the user or another plugin wrote.
- Carry a phase's findings forward in conversation instead of in its step file.
- Re-run a step the manifest marks `complete`.
- Open a gate for something a resolver was never asked.
- Wait on a gate, or close one without a `/ktkit:self-decide` ruling written down.
- Record an auto-accepted row as `user answered at the gate`.
- Report a `self_resolve_ratio` that was asserted rather than recomputed.
- Continue past a speckit FAIL at step 00 by writing the artifacts some other way.
- Run phase D without `--execute` or `--full`.
- Create a branch — including to get off `dev` or `main` so that `--full` can open a PR.
- Commit with `git add -A`, commit a file under `.claude/claude/`, or amend a commit already made.
- Write a commit's `Why:` from the code instead of from the spec, or a `Verified:` command nobody ran.
- Open the PR by any route other than `/ktkit:create-pr`, or before steps 06 and 07 finished.

## References

| File | What it settles |
| ---- | --------------- |
| `references/budget.md` | the boundary gate, and every measurement behind it |
| `references/syncback.md` | recording a deviation, and the gate a contract-level one hits |
| `references/ledger.md` | The ledger's columns, the lookup threshold, and what closes a row |
| `references/self-loop.md` | Step 02 in full, and the five places the tokens are saved |
| `references/converge-loop.md` | Step 07 in full: what converge is, the two-round cap, and which lanes run it |
| `references/execution.md` | `execution.yml`, the five brief slots, the tiers, and why the batch threshold is still unwritten |
| `references/lanes.md` | the four lanes, TRIVIAL's entry conditions, and the BUG lane's boundary with SDD |
| `references/agents.md` | the slots, how the project's agents fill them, and what is reported to the chat |
