# ktkit

Claude Code skills for spec-driven development: from a feature request or a bug report, to a reviewed specification, to the change itself, to a record of what was done.

Twenty-eight skills, called with the plugin's namespace — `/ktkit:rca`, `/ktkit:docs-review`, and so on. `/ktkit:help` lists them; `/ktkit:<skill> --help` explains one:

| | Skill | What it is for |
| - | ----- | -------------- |
| **Enter** | [`chain`](#chain) | the door: one requirement, four lanes, analysis → spec → plan → code → converge |
| **Frame** | [`raise-issue`](#the-four-lanes) | a messy complaint → an issue statement another agent can start from |
| **Understand** | [`analyze-feat`](#the-four-lanes) | a new requirement → an analysis, and a Spike/Bounded/Architectural verdict |
| | [`rca`](#the-four-lanes) | a bug report → root cause, one hypothesis, and a failing test that proves it |
| | [`cr-delta`](#the-four-lanes) | a change request → an analysis of what it undoes, read from the task ledger not the repository |
| **Specify** *(lane phases)* | [`feat-req-specs`](#the-four-lanes) | an analysed requirement → a reviewed spec, then stop |
| | [`bug-fix-specs`](#the-four-lanes) | a finished diagnosis → a reviewed `fix.md`, then stop |
| **Plan** *(lane phase)* | [`feat-req-plan`](#the-four-lanes) | an approved spec → `plan.md` and `tasks.md`, checked against each other, no code |
| **Execute** *(lane phases)* | [`feat-req-execute`](#the-four-lanes) | an approved plan → code (one worker per task, on its level's cell), converge, report |
| | [`bug-fix-execute`](#the-four-lanes) | an approved fix plan → red test, the fix, verified |
| | [`delegate`](#supporting-skills) | one closed brief → routed to Claude or Codex like a chain task, result back in the session |
| | [`lead`](#supporting-skills) | a task typed in the chat → a todo list with a level per item; rulings stay with you, reading and mechanical work go to subagents or Codex |
| **Publish** | [`create-pr`](#supporting-skills) | a branch's commits → an open PR, conflicts with its target resolved, never the diff |
| | [`pr-writeup`](#supporting-skills) | an existing PR's commits → a write-up a reviewer can act on, never the diff |
| | [`resolve-conflict-pr`](#supporting-skills) | a conflicted PR → its base merged in and pushed back, nothing either side wrote lost |
| **Audit** | [`docs-review`](#docs-review) | documents against a standard, against the repository, or against themselves |
| | [`spec-recon`](#spec-recon) | measure what documents only claim: code, artifacts, version control |
| **Survive** | [`ccompact`](#supporting-skills) | checkpoint in-flight state before `/compact` eats it |
| | [`ccontinue`](#supporting-skills) | resume from that checkpoint, with the file outranking the summary |
| | [`quota-handoff`](#supporting-skills) | track the account this session is signed in to, pause before a window fills, carry on after the reset or a `/login` |
| **Decide** | [`escalation-ladder`](#supporting-skills) | resolve an unknown from the repository before asking a human |
| | [`self-decide`](#supporting-skills) | rule on a decision instead of asking you to confirm it |
| **Verify** | [`probe`](#probe) | a live check in an isolated Chrome, evidence per step, then cleanup |
| **Translate** | [`translate-file`](#supporting-skills) | a file into Vietnamese, without touching one identifier |
| **Configure** | [`config`](#supporting-skills) | show or flip the model profile, for every repository or one |
| | [`codex-setup`](#supporting-skills) | show, and only on request install, the role contracts as Codex skills |
| **Help** | [`help`](#getting-help) | the index, and one page per skill |

Three of them carry the heavy machinery. `chain` is the one you type: it routes a requirement into one of four lanes and runs the whole path, carrying a ledger between phases so nothing is settled twice. `docs-review` audits a document set with a team of agents that run concurrently and challenge each other's findings — every run ends with a review pass carried out in agents with their own context, not in the session that produced the work. `spec-recon` adds the axis a document reviewer cannot reach: it measures code, binary artifacts and version-control state, and hands each measurement back as a document the reviewers can read.

**Three rules hold across all twenty-eight.** They are worth reading once, because they are what make the skills composable rather than merely co-located.

- **One artifact root.** Everything is written under `<repo-root>/.claude/claude/`, in `prompts/` · `analyze/` · `specs/` · `pipeline/` · `implemented/` · `compacts/` · `quota/` · `resolve-conflict-pr/` · `codex-audit/`. A repository that does not have it gets one. No skill probes for an alternative layout, asks you where to write, or writes anywhere outside `<repo-root>/.claude/` — `probe` is one exception, because evidence of a live system belongs where you say, and `codex-audit` the other, because the one file you ask it to audit is corrected where it is — and creating a missing directory is the only filesystem change any of them makes on its own.
- **A preflight before the first token.** Each skill probes exactly what it is about to use and stops, with the fix command, if something required is absent. A capability is proved with a real request, never with a tool's opinion of itself.
- **speckit and superpowers are required, and a missing one stops the skill before it starts.** A `PreToolUse` hook checks them when a ktkit skill is invoked and refuses with the install command; the per-skill preflight then proves the same thing in-run. There is no flag that turns either into a warning. Nothing ever degrades on its own — delivering something else under the same name is worse than stopping.

## The four lanes

One road in, four ways down it. The lane is chosen **before anything is spent** — by a flag, else by the `type:` in the file's frontmatter, else by asking. It is never inferred from the prose, because the wrong lane produces a plausible artifact of the wrong kind and nobody notices until a phase has been paid for.

```text
                  what somebody actually said
                              │
                    /ktkit:raise-issue
              → prompts/<slug>/<slug>-<ts>.md        type: BUG | NR | CR
                              │
   ┌──────────────┬───────────┴───────────┬──────────────┐
  BUG            CR                      NR           TRIVIAL
   │              │                       │          (--trivial only)
/ktkit:rca   /ktkit:cr-delta      /ktkit:analyze-feat      │
   │              │                       │                │
   └──────┬───────┴───────────┬───────────┘                │
   bug-fix-specs        feat-req-specs                     │
   → specs/<b>/fix.md   → specs/<b>/spec.md                │
          │                   │                            │
     ── HARD STOP: you read it and approve ──              │
          │                   │                            │
          │            feat-req-plan                       │
          │            plan → tasks → analyze              │
          │                   │                            │
   bug-fix-execute      feat-req-execute            test-driven change
   red test → fix       a worker per task            under a 50k ceiling
          │                   │
          │            /speckit-converge  ← the only step that reads the code
          │              (at most two rounds)
          └───────────┬───────┘
              implemented/<name>.implt.md
```

| Lane | The request is | Analysis | Spec | Execute |
| ---- | -------------- | -------- | ---- | ------- |
| **BUG** | exists, does **not** behave as designed | `rca` | `fix.md` | red test first, then the fix |
| **CR** | exists, behaves **as designed**, must behave differently | `cr-delta` | `spec.md` amended | plan → tasks → code |
| **NR** | does not exist yet | `analyze-feat` | `spec.md` | plan → tasks → code |
| **TRIVIAL** | small enough that a spec costs more than the change | — | — | test-driven, 50k ceiling |

**BUG runs on superpowers, NR and CR run on spec-kit.** A bug is a disagreement with a specification that already exists; writing a second one to describe the disagreement adds a document that has to be kept true, while the failing test says the same thing and cannot drift. So the BUG lane never touches `specify`/`plan`/`tasks`/`converge` — it runs `systematic-debugging`, `test-driven-development` and `verification-before-completion`, and it writes `fix.md` rather than `spec.md`.

**CR is not NR with different wording.** A new requirement starts from nothing. A change request starts from a spec somebody approved and tasks somebody may already have built, so the expensive question is *what did we already do that this undoes* — and `cr-delta` answers it from the run's task ledger rather than by re-reading the repository.

**TRIVIAL is never inferred.** It is the one lane that produces no document anybody reads before the code changes, so its four entry conditions are a conjunction — one file, no contract change, no schema change, tests already there — and crossing its ceiling escalates to CR rather than pushing through.

- **`raise-issue`** — the step before analysis, and the one people skip. It turns a chat message, a screenshot or half a GitHub issue into a single file stating the problem, the current state, the evidence and the unknowns — **and nothing else**. It is banned from naming a cause even when the cause looks obvious, because a cause written down here anchors every later phase to one line of enquiry before any evidence exists. Every fact carries a label saying where it came from and how far it can be trusted (`[CONFIRMED]` · `[VERIFIED path:line]` · `[UNVERIFIED]` · `[LOCATED …]` · `[ASSUMED: …]` with a falsifier · `[MISSING]`), so a bare identifier anywhere in the file is a bug. It writes the file straight into its directory without asking you to approve it, then replays what it wrote in ten lines — every `[UNVERIFIED]` and `[LOCATED]` line included — so a misread is corrected by re-raising into the same folder, not by a blocking round before the write. Missing data never blocks either: the field is written `[MISSING]` and the run continues.
- **`analyze-feat`** — reads a new requirement and works out what it touches, what it conflicts with, and what is genuinely unknown, *before* anyone writes a spec. It also classifies the request as **Spike**, **Bounded** or **Architectural** and says which out loud: a spike stops at the analysis and its output is an answer, not code anybody keeps. Unknowns go through the escalation ladder rather than into an interview: what the repository can answer is answered, and what reaches you comes as at most three rows, each with a default already applied and a recommendation.
- **`rca`** — a bug report to a root cause, running `systematic-debugging` Phases 1 to 3. Each Why carries evidence; the last step states **one** hypothesis and proves it with a **failing test**. That test stays red when it hands off — making it green is the execute skill's job, after it has confirmed the test is red for the stated reason.
- **`cr-delta`** — what a change request undoes. Reads the CR's old-behaviour and new-behaviour sections, the current spec and the task ledger, and writes `analyze/<rel>/<base>.analyze.md` — the same artifact `rca` and `analyze-feat` write at phase 01 of their own lanes: the delta in one sentence, the old behaviour, the new expected behaviour, the requirement delta, **the finished work this negates**, the backward-compatibility questions it refuses to answer for you, and the patch to append. What was already built is answered on a five-tier evidence ladder, and every row says which tier answered it: the ledger, the implementation report, **the CR's own §2 and §5** — always present, so a feature built by hand or before this toolkit existed is still describable — `spec-recon` behind `--probe`, and otherwise `NOT-MEASURED` said out loud. It stops rather than deciding: on a contradiction, on an invalidation nothing can cite, and on a change reaching more than 60% of tasks, which is a new requirement wearing a change request's clothes — and the document is written **before** the stop, because a contradiction is the most review-worthy thing it produces.
- **`feat-req-specs` / `bug-fix-specs`** — turn that analysis into a reviewable document with acceptance criteria, scenarios and a quality checklist that tests *the document*, not the running system. Both stop dead afterwards. No plan, no tasks, no code.
- **`feat-req-plan`** — turns an approved spec into `plan.md` and `tasks.md` through `/speckit-plan` and `/speckit-tasks`, then runs `/speckit-analyze` across spec × plan × tasks. Planning is a ruling the implementation treats as fact, so it is its own skill and the only path that writes a plan in a run. No code. `feat-req-plan` detects a repository with its own execution runbook and rules on it rather than silently running generic speckit over it.
- **`feat-req-execute` / `bug-fix-execute`** — carry out an approved one. Both refuse format-only edits; both read the repository's own test command instead of guessing it. The lead writes each task's five-slot brief and a worker dispatched on the cell of the task's level writes the code; two failures on one cell raise the task one cell, never into the other profile. `bug-fix-execute` runs the failing test red first, works attempts 1 and 2 on `junior` and attempt 3 on `senior`, and **stops after a third failed attempt** rather than trying a fourth, because three failures is an architectural signal, not bad luck. `feat-req-execute` needs `feat-req-plan`'s `plan.md` and `tasks.md` and stops without them.

⛔ **The five specs/plan/execute skills are no longer entry points.** They are phases of a lane, and each one says so at the top of its own file. Running one directly still works and still writes the same files — what it does not get is the ledger, the budget gate at each boundary, the deviation record, or step 07. `rca` keeps its entry point on purpose: "find the root cause and stop" is a complete piece of work somebody wants on its own.

Every one of them writes its output under the artifact root and tells you the path. Nothing is printed into the conversation twice.

**Where speckit is installed, the pipeline pins the feature directory rather than exporting it.** Every script-backed speckit skill — `plan`, `tasks`, `clarify`, `checklist`, `analyze` — resolves its feature directory from `SPECIFY_FEATURE_DIRECTORY` first and `.specify/feature.json` second. The environment variable is the obvious lever and the one that cannot work here: it lives in one Bash invocation, and the shell that runs the script belongs to the skill, opened later, clean. So resolution falls through to the file, which is a single mutable pointer for the whole repository, written by whichever run touched it last. Left alone, `/speckit-plan` then resolves someone else's feature, copies the plan template over **that** feature's `plan.md`, and exits 0 — a wrong write reported as a success. `scripts/speckit_pin.py` writes the pointer at the feature in play, reports `<old> -> <new>` so an inherited one is visible, and skips cleanly in a repository with no `.specify/`. It also removes the branch-name gate from `setup-plan.sh` and `setup-tasks.sh`, which skip it entirely when the pin matches — no branch renamed, no git state touched. The preflight prints the current pin next to the scaffolding checks, before anything is spent.

## Prerequisites

Install these **before** ktkit. The plugin installs fine without them and then stops at its own preflight the first time a skill needs one — which is cheap, but knowing up front is cheaper.

### Required

| | Minimum | Check | Install |
| - | ------- | ----- | ------- |
| **Python** | 3.9 | `python3 --version` | stdlib only — no package is ever installed |
| **git** | any | `git rev-parse --show-toplevel` | the artifact root hangs off the repository root |
| **Claude Code** | a build with plugins + subagents | `/plugin` | ktkit dispatches twenty agents |
| **spec-kit** | **1.0.6** | `specify --version` | `uv tool install specify-cli` — or `brew install specify` |
| **superpowers** | **6.3.0** | `/plugin` | `claude plugin install superpowers@claude-plugins-official` |

Then, **once per machine**:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/speckit_global.py"
```

Then, **in every repository** where you run ktkit:

```bash
specify init --here --force --non-interactive --integration claude
specify preset add lean          # core command templates total 135 KB without it
rm -rf .claude/skills/speckit-*  # the skills are already global; see below
```

Add `.specify/` to `.gitignore` — it is scaffolding pinned to a CLI version, not source.

**Both are enforced, not suggested.** A `PreToolUse` hook checks them when a ktkit skill is invoked and refuses to start it with the install command; `/ktkit:help` is exempt, because a gate that hides the way to clear it leaves you nowhere to go. There is no flag that turns either check into a warning.

**Why the extra step.** speckit's Claude integration writes its skills *into the project*: `ClaudeIntegration.config` hard-codes `folder: ".claude/"`, `skills_dest` returns `project_root / folder / "skills"`, and no flag changes it. Where `.claude/skills/` is checked in and shared across a team — 76 tracked files in one real case — `specify init` drops fifteen untracked directories in the middle of it, and the next `git add -A` commits speckit into everyone's repository.

They do not need to be there. The skills reference `.specify/` relative to the repository root and resolve it at run time, so one copy under `~/.claude/skills/` serves every repository. `speckit_global.py` renders them with speckit's own `specify init` into a throwaway directory, copies the result out, and removes the pre-1.0 dotted layout if it is still around. Only `.specify/` scaffolding stays per-repository, and that one belongs there.

**Why these two and nothing else.** spec-kit owns the truth artifacts and, from 1.0.0, `converge` — the only step that reads the delivered code and asks whether it satisfies the spec. superpowers owns execution discipline: `systematic-debugging` (no fix without a root cause), `test-driven-development`, `verification-before-completion` (no completion claim without fresh evidence). ktkit owns intake, routing, the escalation ladder, the ledger, budget and the loop. Three layers, one owner each — anything that blurs that boundary is not a dependency worth having.

A machine whose spec-kit predates 1.0.0 has a `.specify/` that looks complete and a loop that cannot close. The preflight reports that as its own row, and since 5.0.0 it is a **FAIL** rather than a warning — step 07 of `chain` is the only step that opens the delivered code and asks whether it satisfies the spec, so without `converge` this is a pipeline, not a loop:

```text
FAIL  speckit converge   no speckit-converge or speckit.converge -- speckit predates 1.0.0 ...
```

Both skill layouts are accepted: `<repo>/.claude/skills/speckit-converge`, which is what a current `specify init` writes, and `~/.claude/skills/speckit.converge` from older releases.

### Not required, and deliberately so

| | Why not |
| - | ------- |
| `speckit-superpowers-bridge`, `superspec`, `superb` | 37 / 71 / 33 stars, one author each, months between pushes, against a spec-kit that releases roughly weekly. They also duplicate the ledger, manifest and cost log ktkit already has tests for. |
| Community spec-kit extensions | Each one loads its command templates into context. The cap here is **three**, the default is **zero**. `bug` and `assess` are exceptions only because they ship bundled with spec-kit itself. |
| Agent libraries installed into `~/.claude/agents/` | ktkit's agents declare `tools:` so a reviewer cannot write to what it is judging. An agent that does not declare them gets everything. |
| Any MCP server | ktkit ships one and requires none of yours. |

### Model routing is deliberate

Each agent declares the model it runs on, and `skills/*/references/` documents that choice next to the agent's tools — `check_agent_table.py` fails when the two disagree. The five roles that make a terminal judgement (`adjudicator`, `failure`, `fix-safety`, `implication`, `arbiter-impl`) are **pinned to `opus`** rather than inheriting the session's model, because `inherit` hands a gate whatever model happens to be running and a gate that weakens is worth less than no gate. Roles whose output another role attacks stay on `sonnet` or `inherit`; `spec-recon-probe-code` declares `haiku` because its contract forbids it from drawing a conclusion at all — that line is now its fallback, and its cell `junior.find` decides at the call.

`cost.jsonl` records the model beside the tokens, so a run's total can be compared against the next one's rather than read in isolation.

Above the per-agent pins sits one table: [`references/models.md`](references/models.md) names a **cell** for every kind of work — `senior`, `middle.write`, `middle.find`, `junior`, `junior.find`, `guard`, and their Codex counterparts — and `scripts/models.py` turns a cell, an engine and a profile into exactly one model and one effort. Under `orchestrate tier` (below; `off` is the default) every labelled dispatch passes its cell's pair, so an agent's `model:` line is only the value used when nothing is passed; a project's or the user's own agent keeps its model and gets at most its cell's effort. The guard now runs on `sonnet` · `low` in both profiles — a guard is never weaker than the worker it checks. `hooks/model-gate.py` refuses a labelled dispatch whose pair differs from its cell, `hooks/model-record.py` writes down the pair it really ran on, and a repository overrides the table in `.claude/claude/models.yml`.

The engine mode decides who may do the work: `auto` (the default since 8.1.0) weighs the two quota readings — since 8.2.0 by pace when both sides are below `tight` and both readings carry their window: the side further behind an even spend of its window takes the work, a tie to Codex (`/ktkit:config balance percent`, `--repo` for one repository, restores the plain comparison; `route.py plan --balance` and `KTKIT_BALANCE` override it for one plan or one session) — and sends work both engines can do — workers, bulk edits, read-only lookups, and the read-only agents of `docs-review` and `spec-recon` waves (as the `reader` role) — to the side with less pressure, staying on Claude when Codex is not callable; `codex` sends such work to Codex while its quota is ok; `claude` routes nothing. Set it with `/ktkit:config engine <mode>` (`--repo` pins one repository) or `--engine <mode>` on one invocation. Under `codex` or `auto`, `scripts/route.py plan` decides each task's engine by the class of its action, the agent ladder (a project agent that fits stays on Claude) and one quota snapshot per group, and is the only source of a Codex command line; work that needs a Skill, the ledger, git or the forge never leaves Claude. The pieces: eight role contracts under `codex/skills/` travel inside each brief, `scripts/route.py` composes the brief and checks the reply, `dispatch_log.py --engine codex` and `cost_log.py codex` record each `codex exec` call from its rollout, `scripts/codex_quota.py` reads the Codex quota from disk without a call, and `preflight.py --groups executor` tries one call before a run that would use Codex. `codex exec` cannot start inside the Bash sandbox, so each call runs outside it; ktkit never writes settings — if you want fewer prompts, add `codex` to `sandbox.excludedCommands` yourself. `/ktkit:delegate <brief-file>` gives one closed brief the same routing outside a run. `/ktkit:codex-setup` shows, and only with `--apply` installs, the eight role contracts at the Codex side — copied into `~/.agents/skills/` (L2) or as the `ktkit` Codex plugin from this repository's `.agents/plugins/marketplace.json` (L1) — so a brief can name its role instead of embedding it; it never touches `~/.codex/skills/`.

Both mechanisms — the cell table and the routing between engines — sit under one key, `orchestrate` (8.2.0), set for every repository on the machine with `/ktkit:config orchestrate <mode>` or pinned for one with `--repo`. `off` is the default — on install and on upgrade nothing is orchestrated until you turn it on. `tier` is everything above, plus a hook that reminds the model on every typed prompt to run a prompt of several steps through `/ktkit:lead`. `share` keeps the routing and that hook and drops the table: every Claude dispatch of ktkit's runs on the session's own `/model` and `/effort` (an agent of a project, the user or another plugin keeps the model its owner chose — R18 — a session model no alias names cannot be passed, and is let through only once the transcript shows it (RB83)), every Codex call on Codex's own `config.toml` — the setting for a machine that does not need to save quota. `off` is a plain Claude session: nothing passed to a dispatch, nothing routed to Codex, no reminder. The session's own model is never the plugin's to change, in any mode.

### Verify the whole set

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/preflight.py" \
  --groups runtime,write,read,vcs,artifacts,speckit --repo "$(git rev-parse --show-toplevel)"
```

Every row proves a capability with a real request rather than trusting a tool's opinion of itself. Exit 1 means at least one FAIL — fix those before spending a token.

## Install

### Option A — Plugin marketplace (recommended)

```bash
# one-time: register this repo as a marketplace
claude plugin marketplace add kanechan25/ktkit

# then install — plugin@marketplace, both named ktkit
claude plugin install ktkit@ktkit
```

Or via the interactive UI:

```text
/plugin marketplace add kanechan25/ktkit
/plugin install ktkit@ktkit
```

Installing as a plugin is what registers the twenty agents and the MCP server. Verify after install:

```text
/context          # Custom agents: ktkit:docs-review-* and ktkit:spec-recon-*
                  # MCP tools:     mcp__plugin_ktkit_sequential-thinking__sequentialthinking
```

**What installing costs you, before you run anything.** One of the twenty-eight skills uses sequential-thinking for its reasoning step, so the plugin ships that server itself in `.mcp.json` rather than asking you to install it — a hand-installed copy registers under a different tool name and the skills would not find it. The price is that its schema sits in **every** session that has `ktkit` installed, used or not: **~1.3k tokens**, measured with `/context`. For scale, all eighteen role prompts together are also ~1.3k. Worth knowing; not worth avoiding.

### Option B — Manual (copy a skill)

```bash
cp -R skills/docs-review ~/.claude/skills/docs-review
```

Copying works for any skill here, but it skips three things the plugin provides: `agents/`, `.mcp.json`, and `${CLAUDE_PLUGIN_ROOT}`. Concretely — `docs-review` falls back to a single generic reviewer (it still runs and still says so: the report's first line reads `DEGRADED` and `## Review team` marks the rows, but the roles no longer see the documents independently); `bug-fix-specs` and `feat-req-specs` lose their reasoning tool; and every skill's preflight loses the shared `scripts/preflight.py` it resolves through the plugin root. Prefer Option A.

## chain

One requirement, one command, and you read the document at the end. `chain` is the door to the four lanes above: it routes, carries a ledger between phases so a question settled in analysis is never asked again, gates the budget at every boundary, and closes the loop at step 07.

The lane skills run inside it — that is where they get the ledger. Run one directly and it still works; it simply has no ledger to read.

```bash
/ktkit:chain .claude/claude/prompts/2472-share-links/expiry-rules.md
/ktkit:chain <file> --to B                 # stop at the spec
/ktkit:chain <file> --plan no --execute    # plan.md and tasks.md already exist, no runbook.ref: apply them
```

⭐ **It closes.** Steps 01 to 06 compare one document with another — analysis against request, spec against analysis, plan against spec, deviations against spec — and a set of documents can agree perfectly with each other while the code does something else. Step 07 runs `/speckit-converge`, which opens the delivered code and asks the other question, then appends what is still unbuilt as new tasks. Capped at **two rounds**: work still outstanding after two passes of *find the gap, build the gap, look again* is a spec that is wrong or ambiguous, not code that is missing, and a third round pays to chase a target that moves every time it is reached.

⭐ **The gate that costs nothing runs first.** Build, test, lint and typecheck before any reviewer is dispatched. A reviewer given code that does not compile returns findings about a file the compiler would have rejected in a second, and the run pays usage to be told something free. The test command is read from the repository, never guessed.

It runs the same skills, writes the same artifacts to the same paths, and adds exactly two things they cannot add alone.

**A ledger of what has already been settled.** Each phase runs its own escalation ladder. Left alone they re-derive the same unknowns: the spec step pays a resolver to answer what the analysis step already answered, and can reach a different conclusion than the artifact above it. So every settled unknown goes into one append-only file — question, tier, conclusion, citation, and which phase settled it — and every phase looks there before dispatching anything. A lookup is a grep; the cheapest resolver spawn measured on this harness is 6,619 tokens before it has read a line. A conclusion that changes writes a new row and leaves the old one in place, so what was believed, and when it stopped being believed, stays in the file.

**One place where the run stops.** A clean run has no gate at all. At most there are two: what a resolver could not settle and would be expensive to get wrong, and a CRITICAL finding during execution. Both use the ladder's three tables — at most three rows to answer, each with a default that is *already applied* so silence is a valid reply, each with a recommendation.

Two defaults worth knowing before the first run:

- **Implementation is off.** Without `--execute` the chain stops after the plan. Applying a change nobody reviewed the spec for is a decision, so it is a flag you type rather than a default you inherit.
- **There is no token ceiling**, but a cost line is printed after every step. `--budget` adds a ceiling, and it stops at a step boundary — never mid-step, which would leave a half-written artifact that reads as finished.

A crashed run resumes: `manifest.md` records every step and its status, and `--resume` restarts at the first row that is `missing` or `partial`. A step marked `complete` is never re-run, because its IDs are cited by every later row.

`--plan no` stops after the spec, which is what you want in a repository that generates its own execution runbook — the chain hands over rather than running generic planning over it. A `runbook.ref` in the feature dir always means hand over: even with `--execute`, step 05 does not run generic speckit over it.

### Using it

```bash
# the ordinary case: requirement in, reviewed spec and plan out
/ktkit:chain .claude/claude/prompts/2472-share-links/expiry-rules.md

# a bug report — name the arm rather than letting it be asked
/ktkit:chain <prompt.md> --bug

# stop at the spec; you will generate the plan some other way
/ktkit:chain <prompt.md> --plan no

# pick up a run that was interrupted
/ktkit:chain <prompt.md> --resume

# apply the change as well
/ktkit:chain <prompt.md> --execute

# apply it, commit each task, open the PR
/ktkit:chain <prompt.md> --full
```

The filename carries through the whole run: a requirement at `prompts/<group>/<name>.md` produces `analyze/<group>/<name>.analyze.md`, then `specs/<group>/<name>/spec.md`, then `plan.md` beside it. Nothing is re-slugified, so the trees mirror each other and anything is findable at the matching path.

**Which lane it runs.** Three sources, first one that answers wins: `--bug` / `--cr` / `--nr` / `--trivial` on the command line, then `type:` in the input file's frontmatter — `BUG`, `bug`, `bug-analysis` → BUG; `NR`, `feature` → NR; `CR` → CR, matched case-insensitively — then it asks. There is no fourth: it never routes itself from the prose, because the wrong lane produces a plausible artifact of the wrong kind and no later gate catches that. Put `type:` in your requirement template and the question never comes up.

⛔ **TRIVIAL is not in that table and never will be.** No `type:` value selects it, because no producer can know whether its four entry conditions hold — that takes reading the repository, not reading the request. `--trivial` reaches it and nothing else does.

**Where it stops.** A bare `/ktkit:chain <file>` runs analysis, spec and plan, then stops — `--to` already defaults to `C` and `--execute` already defaults to off, so neither needs typing. `--to B` and `--to A` stop earlier; `--execute` is the only thing that writes code, and `--full` the only thing that commits it: one commit per task, its body built from the spec, the brief and the deviation record, then a PR through `/ktkit:create-pr`. `--full` checks at step 00 that you are on a feature branch with a clean tree, and stops otherwise — it never creates a branch.

**Answering a gate.** There is nothing to answer. Every gate is settled through `/ktkit:self-decide` — the row's default is the proposal it attacks against the strongest alternative, with evidence and a falsifier — written under *Auto-accepted gates* in `manifest.md`, its ledger rows closed as `auto-accepted: self-decided — <reason>`, and the run carries on. The `--confirm` flag was removed in 7.0.0. Hard stops — preflight, the `--full` branch gate, a deviation lint failure — still stop; they report what is missing rather than ask for approval. To overturn a ruling, say so and rerun with `--resume`.

**When it says `BELOW-FLOOR`.** The chain has decided it did not try hard enough and is refusing to open a gate. That is the mechanism working, not a failure. `--rounds 3` gives it another pass; `TOO-MANY-OPEN` alongside it almost always means the requirement is missing a section, and the fix is to write that section rather than to answer four questions.

**Reading the result.** `spec.md` is the deliverable. Two files are there when you want to check its reasoning rather than trust it: the analysis' unknowns table, and `chain/<group>/<name>/resolved.md` — every question, the tier that settled it, and the `path:line` that settles it, including the ones that were later overturned.

### The spec still matches the code afterwards

A specification that disagrees with the code is worse than no specification: it reads as authoritative and is quietly wrong, and somebody opens it months later, believes it, and builds on a shape that was never shipped.

`chain` had a sync-back step that could not close this. It synced "every conflict found in 04 or 05", but 05 hands the work to an execute skill, nothing extracted that skill's divergences, and the `.implt.md` template had nowhere to put them.

Now every divergence is recorded **at the moment it happens** — while the reason is still in context — and written into the spec at a boundary. One source renders into both the spec's appended block and the implementation report, so the two cannot disagree and reading the spec alone is enough.

⛔ The spec is **not** edited during implementation: that would stop it being a stable reference during the phase that reads it, and an aborted run would leave a specification describing code that was rolled back. Three things stop the sync rather than warning about it — a reason that is empty (the one part nobody can reconstruct afterwards), an anchor whose line is gone (a line that merely moved is re-resolved and marked), and an empty record, because silence is not "nothing diverged".

**A change to what the spec promises is a gate**, not a sync: an acceptance criterion, an API shape, a dropped requirement. Somebody is integrating against those. ⛔ "It could not be done" is not "it did not need doing".

### Which agents a `chain` run dispatches

When the repository defines its own agents under `.claude/agents/*.md`, or the user keeps roles under `~/.claude/agents/`, ktkit uses them — a strong match in the project first, then a strong match among the user's agents, then the weak ones, and the slot's default last. Step 00 reads their frontmatter — and their bodies only for a line that commits, pushes or creates a branch — and fills each slot it dispatches: business questions in every ladder go to the repository's analyst, each task at step 05 goes to the implementer whose paths cover it, the R2 review goes to its reviewer, and a role that calls itself a gate signs the spec off at step 03. `tools` decides what an agent may hold: one that cannot write is never a worker, and one that can is never handed a read-only slot. `ktkit:minimal-diff-guard` is never replaced, and the `model` of an agent the project or the user wrote is never overridden — it gets at most its cell's effort, and only when it declares none. A slot nothing fits keeps the agent it had before.

Every agent the run does **not** use is printed in the chat at step 00, and again at the end, with the reason and the fix: no `tools` declared (`S1`), no slot fits or the tools contradict it (`S2`), or the body commits, pushes or creates a branch (`S3`). It is a notice, not a gate. A map file at `.claude/claude/chain/agents.map.yml` names an agent for a slot outright, and its `scopes: project` keeps the user's agents out; `--agents off` turns the whole thing off. Details: `references/agents.md`.

### What a `chain` run costs

A run is checked at every **phase** boundary against `cost.jsonl` — what agents actually reported — and stops on a boundary rather than mid-phase. That matters more here than in a reconnaissance run, because each phase ends on a *complete artifact*: stopping after phase B leaves a finished spec, not half an evidence set.

⛔ **It stops on a window it measured, never on a cost it forecast.** `window_watch.py` reads every session and weekly window every 100 seconds; when any one reaches `--wind-down` (default 96%), the run starts nothing new, lets each agent finish the sub-step it is in, commits what passed under `--full`, and pauses — then resumes on its own once every window reads under the threshold again after the reset. Every milestone is written as it happens into one `checkpoint.md` per run — a section per agent, a line per sub-step, stamped to the minute — so `--resume` continues each task from where it stopped. `--budget` is an optional hard ceiling on measured spend, reached rather than forecast.

Five files land beside the ledger: `cost.jsonl`/`cost.md`, `budget.jsonl`, `checkpoint.md`, `dispatch.jsonl`/ `dispatch.md`, and `lookup.jsonl`.

**The ledger lookup is now counted rather than claimed.** It had always been listed as one of five places the tokens are saved, with the arithmetic — 6,619 per spawn against one grep — but nothing counted the hits. `ledger.py --cache-metric` reports them as a **floor** on tokens not spent, labelled as one, plus the near-misses between 0.45 and 0.60 that are the only evidence for where `--threshold` belongs.

**A row now records when it was settled and against which commit.** A conclusion is only as current as the tree it came from. That also makes `--ledger-scope dir` safe: it reads sibling runs' ledgers in the same directory and reports a match as `FOREIGN` with **exit 2** — a lead for a resolver, never a conclusion, printed with its age and its commit. Last week's answer may be stale, and a wrong `HIT` is worse than a `MISS`, because the chain then cites an answer to a question nobody asked now and stops looking.

## docs-review

Reviews documentation in whichever of three shapes your situation has: **critique one file** against the repository and itself, **check documents against a standard**, or **ask a question of a document set**. See [Using `docs-review`](#the-three-modes) for which is which.

- **Critique mode** — one file, nothing to compare it against. Its claims are verified against the repository, its open questions answered where the repo already answers them, its self-contradictions and unsupported conclusions named, and the consequences it committed to but never wrote down surfaced as `Implication`. Verdicts are `Verified` / `Refuted` / `Unverifiable` / `Contradict` / `Unsupported` / `Answerable` / `Open` / `Implication`. Nothing you wrote is edited; one delimited block is appended to the end of the file, holding a worklist of what is settled (section, line, what it says, what it should say, the repository line that settles it) and separately what only you can decide
- **Gap analysis mode** — decomposes the standard into atomic requirements *before* reading the docs, then maps each one to `Covered` / `Partial` / `Missing` / `Contradict` / `Conflict` / `Stale` / `Undecided` with a mandatory citation and quote
- **Investigation mode** — no standard? the checklist comes from the question instead, and answers are marked `Stated` / `Inferred` / `Conflicting` / `Absent`
- **A team of agents, not one reviewer** — a generic reviewer run once per round covers one or two of its checks per pass, which is why that shape needs four or five rounds. Here the work is split into roles that run concurrently and then challenge each other. Producers: `checklist` and `mapper` in gap analysis, `claims` in critique. Reviewers: `requirement` re-derives from the standard **without being shown the report**, `evidence` verifies every quote character by character, `coverage` attacks `Missing` rows in the documents' own vocabulary, `verify` settles a file's claims against the repository **without being shown the file**, `implication` finds what follows and was never said, `failure` attacks the review itself, `adjudicator` upholds or refutes each finding against the files, `fix-safety` gates edits. One or two rounds instead of four or five
- **Independence where it matters** — reviewers derive alone (no lead reasoning, no peer findings, no earlier wave's notes), then challenge with evidence. Only findings that survive the challenge are merged; refuted ones stay in the report with the evidence that killed them
- **The lead never reads the documents** — in an agentic loop the session's context is re-sent every turn, so documents read once are paid for repeatedly. The orchestrating session holds paths, IDs and finding lists; mappers read, shards are concatenated, findings are merged with targeted edits
- **Self-clarify ladder** — an unknown is classified before it is acted on: search the documents' vocabulary, the code and the file's history; challenge a disagreement once; look up an external fact from an authoritative source; assume the better-evidenced reading **with a falsifier written down**; and only then ask. A question reaching you needs six preconditions, a recommendation and a default, and must first survive a challenge by two reviewers
- **Convergence is computed, not claimed** — every wave logs its counts, and a report claiming convergence while the last row still shows new rows, changed verdicts or rejected citations fails the lint. `--rounds N` caps the waves; a cap reached with findings outstanding is reported on line 1, never as a clean exit
- **Scales by agent count, not by workflow** — index-then-shard is the pipeline at every size, so a set of eight documents and a set of eighty differ in how many mappers run, not in which steps happen. Above ~15 documents four things change: the document map (their vocabulary, not the spec's) becomes mandatory, shards follow spec chapters, the doc-vs-doc conflict sweep becomes its own pass because no single reviewer holds the whole set any more, and shard waves cap at two without counting toward the round ceiling
- **`--fix`** — edits the audited document (the output artifact, never the spec) after the review loop: `Missing` / `Partial` / `Stale` rows the spec states in full, as minimal in-place edits traced to a requirement ID. Every edit passes `fix-safety` first, and re-verification is done by `evidence` against the edited files rather than by the session that wrote them. In a deliverable still being drafted, `Contradict` is fixed too. In documentation of a running system it is only proposed — a doc contradicting the spec may be the one describing reality
- **Lint with named checks** — `references/report-schema.md` owns every heading, column and ID format, and `scripts/check_report.py` implements exactly its twenty-one checks: false convergence, unregistered IDs, missing citations, gates without a default, assumptions without a falsifier, coverage weaker than the verdicts imply, a degraded run that did not announce itself, and a material claim with no resolution written for it. Alongside it `scripts/verify_citations.py` opens every cited file and checks the quote is really at that line — a string comparison, so `evidence` is handed only the rows that failed instead of the whole report
- **Quiet by default** — the audit writes the report to a file and prints a short status summary. A table printed into the conversation is billed again on every later turn and arrives without its citations

```text
ktkit:docs-review 3 notes/analysis.md          # one file → critique it, 3 self-review rounds
ktkit:docs-review 3 spec.md ./docs             # standard + documents → gap analysis
ktkit:docs-review 3 spec.md ./docs --fix       # …and apply the fixable rows
Read ./docs and tell me what happens when the provider returns 409
```

### The three modes

There are three ways to point this at a document, and the skill picks between them from **what you give it**, not from a flag:

| You give it | Mode | The question it answers |
| ----------- | ---- | ----------------------- |
| **One file, nothing else** | **C — critique** | "What in this file is wrong, unsupported, self-contradicting, or already answered elsewhere?" |
| A **standard** plus the **documents** meant to describe it | **A — gap analysis** | "Do these documents say what the standard requires?" |
| Documents plus a **question** | **B — investigation** | "What do these documents say about X, and what do they never say?" |

Several files with no standard and no question is the one case it will not guess at: it asks which file is the standard, or what the question is. It will not summarize them instead — a summary reads fine even when the document is missing half of what it should say, which is the failure this skill exists to prevent.

---

#### Mode C — critique one file

For the file you wrote yourself: a design note, an analysis, a spec draft, a hand-over document. The kind of file that has correct claims, wrong claims, open questions and conclusions all mixed together.

```text
ktkit:docs-review 3 docs/specs/billing/retry/abc.md
```

`3` is the number of **self-review rounds**. Round 1 reviews the file. **Round 2 reviews round 1's own output** — which verdicts cite evidence that does not support them, which refutations are wrong, and above all where the review argued with something you never wrote. Round 3 does the same to round 2. A round that finds nothing material ends it early; `3` is a ceiling, not a quota.

There is no second file to compare against, and it will not ask you for one. Four standards live inside the situation, and all four are checkable:

| It checks | How |
| --------- | --- |
| **Is the claim true?** | Opens the repository — source, config, docs, `git log` — and looks |
| **Does the file contradict itself?** | Two statements that cannot both hold, both quoted with line numbers |
| **Is that open question really open?** | Searches the repo and the history first. Most "TBD" notes are already answered somewhere in the tree |
| **Does the conclusion follow?** | Against the evidence the file itself supplies, not against outside knowledge |

Plus two passes that go beyond the text:

* **Knock-on** — a statement is true, something follows from it, and the file never says it. A decision written down without its consequence is the expensive kind of gap, because you will act on the decision.
* **Widening** — the file addresses A; A belongs to a class that also holds B and C it never mentions. The class is named, so the omission is arguable instead of a matter of taste.

What you read in the report:

| Verdict | Means |
| ------- | ----- |
| `Refuted` | The claim is false, with the line in the repo that says otherwise. The row that earns the run |
| `Answerable` | You marked it as an open question; the repo answers it. **The answer is in the row** |
| `Verified` | Checked and true, with `path:line` |
| `Contradict` | Another statement in the same file disagrees, and both are cited |
| `Unsupported` | An assertion the file's own evidence does not carry |
| `Implication` | Follows from something you wrote, and you did not write it |
| `Open` | Genuinely undecided, with the searches that establish that |
| `Unverifiable` | Nothing could settle it, with everything that was tried |

What the rows look like, from a real run:

```markdown
| CLM ID  | Statement | Kind | Verdict | Evidence | Quote | Note |
| CLM-001 | "granting Bash to an agent removes Grep and Glob" | fact | Verified | harness-probe.md:41 | "probe-set-b declared Read, Grep, Glob, Bash and received Read, Bash" | - |
| CLM-002 | "the plugin registers eight agents" | fact | Refuted | agents/:1 | "eleven files match agents/docs-review-*.md" | three roles were added after the note was written |
| CLM-004 | "open question: does .claude/agents hot-load?" | question | Answerable | .claude/agents:1 | "Agent type 'probe-set-a' not found" | Yes, with a delay: the first spawn after writing fails, a later one in the same session succeeds. No restart needed |
```

`CLM-002` is the shape worth having: a sentence that was true when it was written and is not any more. `CLM-004` is the other one — you wrote down a question, and the answer was in the repository the whole time.

**Nothing you wrote is edited.** Not one line. A file full of your own reasoning is the last place for automated edits, and a reviewer that misread you would write the misreading into your file.

What does go back is one block at the **end** of the file, between markers, so the findings are in front of you the next time you open it instead of in a report you have to remember to reopen:

```markdown
<!-- docs-review:begin -->
## Review status

`spec.docs-review.md` · round 2 · 118 claims · 76 Verified

### Settled — safe to apply

| CLM | Where, in this file | Says now | Should say | Source |
| --- | ------------------- | -------- | ---------- | ------ |
| [CLM-031](spec.docs-review.md#clm-031) | §8, line 210 | *open question:* does OnlyOffice support named ranges? | Yes | `docs/onlyoffice.md:88` |
| [CLM-014](spec.docs-review.md#clm-014) | §3.2, line 88 | `retryLimit` defaults to 5 | `retryLimit` defaults to 3 | `src/config/retry.ts:22` |

### Yours to decide — nobody can apply these for you

| CLM | Verdict | The problem |
| --- | ------- | ----------- |
| [CLM-047](spec.docs-review.md#clm-047) | Contradict | §5 and §9 disagree on when the cache is written; which one you meant is not recoverable from the file |
| [CLM-052](spec.docs-review.md#clm-052) | Unsupported | "cuts latency 40%" — the evidence in this document does not carry the number |
<!-- docs-review:end -->
```

The first table is a worklist: section, line, what it says, what it should say, and the file in the repository that settles it. Enough to apply a row without opening the report. It is sorted by line number descending, so applying from the top never shifts the lines below it.

The second table is everything nobody can decide for you — a contradiction where only you know which side you meant, a number the file's own evidence does not support, a consequence you may or may not want to write down. Between them the two tables hold **every** material finding.

Run it again and the block is replaced, not duplicated. Everything above the marker is copied byte for byte; if that ever changed, it would be a bug in the skill, not a judgement call it is allowed to make. The links point at `### CLM-014` headings in the report, and the skill fails the run if one of them does not resolve.

---

#### Mode A — do the docs match the standard?

Two sides: one is authoritative, the other has to describe it.

```text
ktkit:docs-review 3 docs/req-1234.md ./docs
```

The first path is the standard, the rest are the documents. Which way round matters, and both directions are useful:

```text
# the ticket is the standard; the draft has to say what it requires
ktkit:docs-review 3 docs/req-1234.md docs/specs/billing/retry/abc.md

# abc.md is settled; the other docs have to keep up with it
ktkit:docs-review 3 docs/specs/billing/retry/abc.md ./docs ./api-design
```

You get one row per requirement in the standard:

| Verdict | Means |
| ------- | ----- |
| `Covered` | The documents state it, matching the standard |
| `Partial` | Stated but incomplete — a condition, case or value is absent |
| `Missing` | No document states it. The row records the terms it searched, so you can see where it looked |
| `Contradict` | A document states something the standard contradicts |
| `Conflict` | Two documents disagree with each other — both cited, no winner picked silently |
| `Stale` | Superseded: an old field name, a removed flow, a changed value |
| `Undecided` | The standard itself is ambiguous, or an external fact could not be verified |

`Conflict` is found by a separate sweep over every value the documents assert, because two documents that disagree rarely land under the same requirement — a per-requirement lookup would never have caught it.

What the rows look like, from a real run:

```markdown
| Req ID      | Requirement | Tier | Verdict | Evidence | Quote | Note |
| REQ-AMT-001 | Amount rejects values below 0 | - | Covered | docs/manual.md:42 | "values below zero are rejected" | - |
| REQ-AMT-002 | Amount rejects values above 1,000,000 | T1 | Missing | | | searched "1,000,000", "upper limit", "上限" across docs/*.md |
| REQ-AMT-003 | Rounding mode for partial units | T4 | Undecided | | | escalated as D1 |
```

A `Missing` row carries the terms it searched, so you can tell a real gap from a search that stopped too early — the two are indistinguishable otherwise, and only one of them is the documents' fault. The `Tier` column says how the row was settled: `T1` means the answer was found by searching, `T4` means it became a question for you.

Mode A is the only mode that can edit:

```text
ktkit:docs-review 3 docs/req-1234.md ./docs --fix
```

`--fix` edits **the documents**, never the standard, and only after the review has finished. It applies `Missing`, `Partial` and `Stale` rows the standard states in full, as minimal in-place edits each traced to a requirement ID. Every edit is reviewed before it is written, and the edited sections are re-checked by a different role than the one that wrote them. Two things it will not do quietly: it never invents a value the standard does not state, and for documentation of a running system it only *proposes* a fix where a document contradicts the standard — that document may be the one describing what the system actually does. Those land in `## Proposed, not applied`.

---

#### Mode B — ask a question of a document set

Two ways in — plain language, or the skill name with the question after the paths:

```text
Read ./docs and tell me: what happens to an in-flight retry when the provider returns 409?

ktkit:docs-review ./docs — what happens to an in-flight retry when the provider returns 409?
```

What makes it Mode B is that there is a **question** and no standard. Drop the question and you are back in the case it will not guess at.

The question is decomposed into sub-questions **before** the documents are opened — a checklist built from the documents can only find what the documents already thought of. Each answer is marked `Stated` / `Inferred` / `Conflicting` / `Absent`.

The section to read is `## What the documents do not say`: the `Absent` and `Conflicting` rows together. That is the part you cannot get by reading the documents yourself.

---

### Flags

| Flag | Effect |
| ---- | ------ |
| `<N>` (bare integer) | Same as `--rounds N` |
| `--rounds N` | Ceiling on review rounds. Convergence can end it earlier; the ceiling never forces an extra round |
| `--rounds auto` | The default: **3** with the team, **5** with `--team off` — one reviewer finds less per round than four specialists |
| `--max-questions N` | At most N rows may reach you as questions. Default 3 |
| `--out <path>` | Where the report goes. Default `docs-review.md` |
| `--fix` | Mode A: apply the fixable rows after the loop. Mode B has no standard the documents failed, so there is nothing to fix; Mode C never edits your file's content |
| `--silent` | Print the report path and nothing else |
| `--team off` | Run the loop in one context with one blind reviewer instead of the team. **Mode A and B only** — refused in Mode C. Not the same as `DEGRADED`, which is the team being unavailable: this is a choice, and the report marks it `Mode=solo` |
| `--ask-only` | Diagnostic: skip the searching and surface every unknown as a question. Shows you what the ladder was absorbing. Never leave it on |
| `--keep-scratch` | Keep the run's intermediate files instead of deleting them after a clean run |

A ceiling reached with findings still outstanding is not a clean pass: the report's first line says `BUDGET-CAPPED` and lists what was left unmerged.

### What actually happens when you run it

Not one long read — a short pipeline of agents, each with its own context:

1. **Parses and echoes** what it understood in one line, so a mistyped path or an unrecognised flag surfaces before any work starts.
2. **Records each document's recent commits** to `docs-history.md`. The reviewer agents have no shell, so this file is how the audit can tell that a paragraph has not been touched in two years.
3. **Inventories what is to be checked** — requirements from the standard in Mode A, the file's own statements in Mode C — before opening anything else. In Mode C this is also where your open questions and conclusions are picked out as separate kinds.
4. **Reads in parallel.** In Mode A one agent per slice of the checklist, searching the documents' own vocabulary rather than the standard's — "second approver" never matches "dual sign-off". In Mode C the verifying agent gets your claims and the repository but **not your file**, so a claim cannot be confirmed by the argument you made for it.
5. **Reviews the review.** Several roles look for different things at once, then one more opens the cited files and decides which findings survive. Only survivors are merged; refuted findings stay in the report with the evidence that killed them.
6. **Lints the report** with a script rather than a re-read. A report claiming the loop converged while its own log still shows changes fails that check.
7. **Writes the report and tells you almost nothing** — counts, which round converged, how many documents went unread, how many questions are waiting.

Working files go in one directory named after the report, never loose beside it:

```text
spec.docs-review.md              the report
spec.docs-review/
├── claims.md                    Mode C — your statements, classified. ID registry: kept
├── checklist.md                 Mode A — requirements derived from the standard. ID registry: kept
├── docs-history.md              recent commits per document
├── findings-wave1.md            what each round raised, before merging
└── scratch/                     deleted when the run finishes clean
    ├── claims-1.md …            one file per slice
    ├── rows-cv1.md …
    └── verdicts-cv1.tsv …
```

`claims.md` and `checklist.md` survive on purpose — they are ID registries, and deleting one makes the next run re-mint from 001, so every ID in the old report points somewhere else. `scratch/` is deleted only when the lint is clean and the run did not stop early; `--keep-scratch` keeps it regardless.

Three things it will not do to the directory you pointed it at, because that directory is also where your own files live: move a file it did not create, delete anything outside its own `scratch/`, or `rm -r` a path it found by globbing rather than derived from `--out`. A stray `checklists/` from another task looks exactly like an audit artifact, and looking like one is not evidence.

The findings are not repeated in the conversation on purpose: a verdict restated in prose loses its citation, and that is exactly where a `Partial` becomes "the docs are basically fine".
### If something looks wrong

| Line 1 of the report says | What happened |
| ------------------------- | ------------- |
| `DEGRADED — ran without the agent team` | The agents are not registered. Install as a plugin (Option A) rather than copying the skill, and run `/reload-plugins` after installing or updating |
| `BUDGET-CAPPED — stopped at round N of N` | The round ceiling was hit while findings were still moving. Re-run with a higher `<N>`, or read the outstanding list under that line |
| `INCOMPLETE — review loop stopped after round N` | Something ended the run early. The unmerged findings are listed under it |

Other things worth knowing:

* **It asked you what to compare against.** You gave it several files with no standard and no question. Name the standard first, or ask a question — see the table at the top.
* **A lot of `Missing` rows.** Check their Note: if the search terms are all the standard's own wording, the documents probably use different words and the rows are search failures rather than gaps. That is a bug worth reporting.
* **`## Needs user decision` is long.** It should be at most three rows, and each one has to prove the repository could not answer it. More than that means the searching gave up early.
* **The report claims it converged but the log disagrees.** The lint fails that case (`C1 false-convergence`); if you see it, the lint was not run.

---

## spec-recon

`docs-review` deliberately never touches the code — its reviewers are told *"you have no shell and no web access"*, and that boundary is what makes them trustworthy. It is also their ceiling. A document-only reviewer once reported a whole area as an unimplemented gap; the code had implemented it months earlier, and nothing in a document-to-document review could have caught that.

`spec-recon` supplies the missing axis. It measures what documents cannot show, writes each measurement out as an **evidence document**, and hands those to `docs-review` as first-class sources. The invariant is not broken — the reviewers are simply given more to read.

- **Measures four kinds of thing** — source code (does this identifier exist, and where), binary artifacts (what sheets and named ranges a shipped `.xlsx` actually contains), version control (what state an issue, pull request or milestone is really in), and — only when you type its name — a live system. `--probe code,artifact` runs entirely offline
- **Absence claims are gated** — any verdict of the shape *not implemented / missing / not covered* is routed to an arbiter that opens the code and returns `REFUTED` with a `path:line`, or `UPHELD` carrying both the search terms that failed **and** the regions it could not reach. A verdict of that shape from a document-only reviewer is not a verdict, it is a routing state
- **A gap says where the change goes** — an upheld gap routes once more, to a role that returns an **anchor**: the `path:line` a change would land on, a one-sentence shape, and a neighbour where this codebase already does something similar. The lint opens every anchor and rejects the row if the line is not there, because "add a column to the `estimates` table" reads exactly like analysis and costs a week when that table does not exist. Effort estimates are rejected too — produced without team context, they get quoted downstream as though measured
- **Shards are sized in bytes, not lines** — a line is not a unit of cost: one line of minified markup carries 50 KB, one line of prose carries 60 bytes. On a real 62-document set the line rule handed one agent a 729 KB file, which is not merely expensive but infeasible — it reads part and reports as though it read all. Sizing by bytes cut that set from 79 agents to 43, capped the largest slice at 121 KB, and packed 42 documents under 24 KB into 2 agents instead of 42. Each agent gets an explicit byte range so it reads once instead of groping toward what it needs, and can answer `NEEDS-WIDER` when the answer lies outside its slice
- **Freshness is measured before anything is read** — revision markers live *inside* documents as per-section changelog tokens, and the signal is the **largest** one, not the first. An audit built on a superseded revision is wrong at the foundation and nothing downstream can detect it
- **Conventions are data, not code** — which revision syntaxes exist, which directories hold build output, which extensions are binary: all of it lives in `data/recon-patterns.json` and is extended with `--patterns <file.json>`. Your repository writes revisions in a way nobody here has seen? Add three values to a JSON file. Nothing in this toolkit is tied to the codebase it was built against, and a test scans every shipped file to keep it that way
- **One artifact, several copies** — the source, a copy under `bin/`, a test fixture, a hand-edited spare. Build output and stand-ins are disqualified; when more than one candidate survives the run refuses to choose and says so, and copies that differ by `md5` are themselves a finding
- **Every number carries one label** — `[measured]`, `[quoted]` or `[derived]`, and `check_evidence.py` fails a row that mixes them. The rule exists because a computed figure was once read as an observation, acted on, and had to be retracted mid-run
- **A preflight that proves capability instead of asking about it** — it does not run `gh auth status`, which inside a sandbox reports an invalid token for a perfectly valid one; it takes a token and makes one real request. A tool's error message is not evidence about its own cause. Anything genuinely unreachable becomes `not-accessed` with the reason, never a finding
- **Every large step ends in a file** — a crashed run resumes from the last completed step. The run this was modelled on lost an agent that had gathered everything in context and planned to write at the end; it lost all of its work
- **The fleet is planned by a script** — how many agents of which roles is deterministic and locked by a test, because a fleet that comes out different on every run is not dynamic, it is unreproducible. What each agent is *asked* stays with the session

```text
ktkit:spec-recon docs/ --scope "does the export template match the published form?"
ktkit:spec-recon spec.md ./docs --baseline design.md   # compare intent against current state
ktkit:spec-recon docs/ --probe code,artifact           # fully offline, no forge
ktkit:spec-recon docs/ --handoff off                   # stop at evidence, read it yourself

ktkit:spec-recon docs/ --scope "…"                     # 4M ceiling by default
ktkit:spec-recon docs/ --scope "…" --budget 8000000    # a large corpus
ktkit:spec-recon docs/ --scope "…" --budget 2000000    # a quick check
ktkit:spec-recon --resume <base> --budget 6000000      # continue where a ceiling stopped
```

### What it costs, and where it stops

#### The ceiling

A run defaults to a **4,000,000-token ceiling**, and `--budget` moves it: `8000000` for a large corpus, `2000000` for a quick check. It is checked at every step boundary against `cost.jsonl` — what agents actually reported, never an estimate — and nothing is forecast: the arithmetic is `spent + last_step × 1.5 > budget`, where `last_step` is the difference in spend since the previous boundary.

Reaching it stops the run **between steps**, with everything finished on disk, `partial` in the manifest naming what was not reached, and a `--resume` command printed. A cheap step still passes where an expensive one does not — measured: at 3.17M of a 4M ceiling the gate refused another 927k extraction batch and then allowed a 305k arbitration, so the verdicts land even when the extraction cannot continue. That ordering is deliberate; a run that stops with evidence and no verdicts has spent everything and delivered nothing, which is exactly the failure this replaced.

**A ceiling the window cannot reach is rejected outright**, and it hands back the number that fits:

```text
STOP  after 03-extract
  window ⛔ allows only about 11,103,750 tokens in total, at this run's own rate
           of 113,375 per 1%  [measured here, not stored]

  BUDGET-UNREACHABLE. Re-run with a ceiling this window can hold:
      --budget 11103750
  Or wait for the reset in 132 min and keep the ceiling you wanted.
```

⚠️ That figure is **computed each time and is never a constant**. It is what has been spent plus the remaining subscription window at this run's own measured rate, so it moves as the window empties and differs per corpus: the same rate allows ~14.5M at 84% headroom and ~4.8M at 20%, and a lighter corpus at the same headroom allows ~35M. Writing any of those down as a limit would permit a run that cannot finish and refuse one that could. The rate is measured inside the run and discarded with it — never stored, because signing in with a different account moves the window from 94% used to 6% and a persisted ratio would survive that silently.

`scripts/quota.py` reads the window on its own (`--gate <pct>`), and failing to read it never blocks a run: unreachable is not exhausted, and the report says `quota not-checked` with the reason.

#### The cost log

Cost is an artifact, not a line of chat. `<base>/cost.jsonl` gains one append-only row per agent and `<base>/cost.md` renders it: a total, a per-wave table with a running figure, and a row per agent — every number taken from the `usage` that agent reported.

Three rules make it worth trusting. An agent that reported nothing is recorded as having reported nothing, and the total names how many it excludes, so it reads as a floor rather than as the bill — never an average. The log is append-only, so a re-run wave adds rows and what the failed attempt cost stays in the record. And the page says out loud that the lead's own turns are **not** in the total, because an agent cannot measure the session that dispatched it and a total that silently omits the largest term is worse than no total.

The logging is itself batched to one call per wave. Measured on a 43-agent wave that is ~521 tokens against ~4,106 for a call per agent — 0.019% of a 2.75M-token run instead of 0.149%. Tracking that consumed a noticeable share of what it tracks would not be worth keeping.

#### Where the tokens actually go

A 24-agent run recorded tokens and tool calls per agent, which was enough to test the models this toolkit had been reasoning with. They did not survive.

| Candidate driver | R² over 24 agents |
| ---------------- | ----------------: |
| `sqrt(calls)` | 0.476 |
| `calls` (linear) | 0.421 |
| **`calls(calls+1)/2` (quadratic)** | **0.298** — worst of the three |
| output tokens written | 0.145, slope negative |

⛔ **A proposed cap of six tool calls per agent rested on that quadratic and is withdrawn.** Agents making ≥40 calls averaged 269,243 tokens against 149,564 for those making ≤6 — **1.8×**, not the order of magnitude a quadratic implies.

**What the data shows instead is a large per-agent floor.** The cheapest agent in that run cost **123,460 tokens at four tool calls**, and 24 × that floor is 55% of the whole run. So the lever with measured support is **fewer agents, not fewer calls**: dropping one agent saved a mean of 222,713 tokens. Both shipped gates do exactly that — the relevance gate takes 48 mapper agents to 20, and `probe_index.py` removes the agent entirely for an identifier with no occurrences.

⚠️ **And the floor itself is not yet explained.** Wave 1 was handed 852,260 bytes of document — ~213,000 tokens, **9.7%** of what it spent. `arbiter-B-bugs-accept` spent 398,092 tokens and wrote 2,286 back. One term was never measured: the prompt the lead composes and sends, which is written nowhere and is re-sent on every internal turn a subagent takes. `scripts/dispatch_log.py` records it and `dispatch.md` pairs it against spend in the shape that matters, `payload × calls`. Nothing is cut on the strength of that yet — cutting before measuring is how the tool-call cap came to be proposed.

### Where the savings come from

#### Reading only what the question is in

Before any agent is dispatched, `--scope` becomes a search vocabulary and each input is scored in hits per kilobyte. Measured on a real 64-file corpus, that takes wave 1 from **48 mapper agents to 20** — 54 of those files contained not one occurrence of anything the question was about.

Density, not presence: a 456 KB reference table with two incidental matches is not relevant, and an agent sent to find them is how a run reaches fifteen million tokens.

⛔ **Narrowing is never silent.** `steps/01b-relevance.md` names every excluded file with its size and hit count, the report carries a `## Not read` section, and an absence claim resting on an excluded file is `not-accessed: cut by the relevance gate` — **never `UPHELD`**. Without that last rule the gate turns "I did not read it" into "it does not exist".

**The gate declines rather than guess.** When the corpus is mostly in a script none of its terms are, or the vocabulary matched nothing anywhere, it keeps everything and prints why. Measured: a scope written in Vietnamese and English produced four ASCII terms against a corpus that is 68% Japanese, and would have excluded the two main specification documents — 729 KB and 223 KB, zero hits each, because the question said `export` and the document says `出力`. A document carrying revision markers is separately **rescued** whatever its density: cutting the specification on a question about the specification is the gate being wrong.

#### The identifier sweep runs in a script

`probe-code` was the most expensive role in the fleet and should have been the cheapest. Its question is small — does this identifier exist, and where — but the search ran inside the agent. On a real repository `src/` holds 14,627 tracked files, and one `Grep` for `export` returns 15,358 matching lines across 3,801 files; that lands in the agent's context and is re-sent on every later call.

`scripts/probe_index.py` runs the sweep as a script and writes an index — counts, sampled `path:line` rows, and the exact commands. The same four searches cost ~185,000 tokens inside an agent and **~1,700** as an index, and an identifier with zero occurrences dispatches no agent at all.

⛔ The script states counts and lines and **never** `EXISTS`, `NOT_FOUND` or `PARTIAL`. A count is a measurement; what an absence *means* is a judgement, and moving that into a script would trade cost for the kind of confident wrong answer this toolkit exists to prevent.

### Where a run writes

A reconnaissance run produces a **directory** — a report, a `recon.json`, seven step files, one evidence file per probe — and every later phase cites paths inside it. So the location is settled before anything is measured: without `--out`, the run prints a suggested path together with the tree it would create, and **stops for an answer**. The suggestion is derived from the inputs by the same mirror algorithm `ccompact` uses, never built from `--scope` and never re-slugified. A path outside `.claude/` is rejected with the reason.

Until 3.4.0 it was not like that. `--out` defaulted to the bare string `spec-recon.md`, which resolves against the working directory, so a run put its report and its whole directory at the repository root — outside `.claude/`, against the rule every skill here follows. Nothing failed and no check fired; the files simply appeared in the wrong place. `skills/spec-recon/tests/test_out_path.py` is that defect turned into sixteen assertions.

## probe

`/ktkit:probe` checks how a **running** system behaves, in a real browser, through the Chrome DevTools MCP — and leaves a screenshot and an API response behind for every step it draws a conclusion from. It is the skill you reach for after the code is written and the tests are green, when the question is no longer "does the function return the right value" but "does the screen actually show it, for this account, on this environment".

It splits a probe into two halves that change at different speeds:

| Half | Where it lives | Changes |
| ---- | -------------- | ------- |
| **Where and with what** — URLs, ports, accounts, the database, how to start things | one file per repository, `<repo>/.claude/claude/docs/probe-live/info.md` | rarely; written once, edited when an environment moves |
| **What** — the screen, the flow, the number to compare, the bug to reproduce | the conversation you call it from | every probe |

The requirement never goes in the file, and the file never goes in the conversation. That is what lets one skill work in any repository: nothing in `SKILL.md` knows your ports, your login form or your database.

### What it promises

- **Nothing starts until the info file covers this probe.** The model reads the request, works out what this probe needs — which accounts, whether it compares with the database or an API — and `check_info.py` checks the file against exactly that. Every gap comes back in **one** table with the line to fix. A blank connection string stops a probe that compares with the database before a single service is up; it does not stop a probe that never touches it.
- **Only `env_class: dev` may change state.** UAT, production, integration, staging, a typo — all read-only, with no flag, no confirm gate and no "but I asked you to" that unlocks a write. Write buttons are not clicked; the network log is checked at the end for any write request that slipped through.
- **A fresh isolated Chrome context per account.** Admin and viewer never share a cookie. The MCP server itself must run with `--isolated`, or the probe does not start.
- **It always asks where evidence goes**, before anything starts, with a proposed folder you can accept with `yes`.
- **It only stops what it started.** Everything it starts is written to a ledger first. Your `pnpm dev` that was already running is reused and never killed.
- **It asks before cleaning up**, and with `--no-cleanup` it leaves everything running and hands you the stop commands instead.
- **No secret leaves the info file** — not into the chat, the ledger, the report or a screenshot.

### Set up once per machine

**1. The Chrome DevTools MCP, isolated.**

```bash
claude mcp add chrome-devtools --scope user -- npx -y chrome-devtools-mcp@latest --isolated
claude mcp get chrome-devtools          # must show:  Args: -y chrome-devtools-mcp@latest --isolated
```

`--isolated` is not optional. Without it the server launches Chrome on one fixed profile directory that every session shares, so two probes running at once see each other's cookies. The skill reads these args before it opens anything and refuses `--browserUrl`, `--wsEndpoint`, `--autoConnect`, `--userDataDir` and a server with no flags at all.

Keep **one** Chrome DevTools server. The `chrome-devtools-mcp` plugin from the official marketplace registers a second one with no `--isolated`; if both are installed the skill picks the isolated one, but it is simpler to remove the other:

```bash
claude plugin uninstall chrome-devtools-mcp@claude-plugins-official --scope user
```

**2. Node and Chrome.** `npx` runs the server; Chrome must be installed normally. The skill checks both and tells you which is missing.

### Set up once per repository

```text
/ktkit:probe init
```

`init` scans the repository for facts it can point at — published ports in compose files, `dev`/`start` scripts in `package.json`, `make start`/`make stop` targets, local URLs in `launchSettings.json`, key **names** in `.env.example` — and writes a skeleton to `.claude/claude/docs/probe-live/info.md`. Every suggestion carries the `file:line` it came from. Anything it could not prove stays `<ops điền>`. It never reads a real `.env`, and it never overwrites an existing info file.

Then fill in the file. It holds passwords inline on purpose — it stays on your machine — so it must stay out of git: add it to `.gitignore`, or keep `.claude/claude/` outside the repository. `check_info.py` prints a red line if git tracks it.

A complete file for an invented shop application:

```markdown
# Probe info — shop

# mode: local
- kind: host-local
- env_class: dev
- risk: free
- fe_url: http://localhost:5173
- api_urls: orders=http://localhost:8080, catalog=http://localhost:8081
- ports: 5173, 8080, 8081
- start_cmds: pnpm dev (opens 5173); ./gradlew bootRun (opens 8080, 8081)
- db_type: postgres
- db_connection: Host=localhost;Port=5432;Database=shop_dev;Username=dev;Password=...
- default_account: owner

#### account: owner
- role: admin
- login_method: password
- email: owner@shop.example.test
- password: ...
- can_write: yes
- login_recipe: open /login; fill Email = {email}; fill Password = {password}; click Sign in

#### account: clerk
- role: staff
- login_method: password
- email: clerk@shop.example.test
- store: Downtown
- password: ...
- can_write: yes
- login_recipe: open /login; fill Email = {email}; select Store = {store}; fill Password = {password}; click Sign in

# mode: uat
- kind: remote
- env_class: uat
- risk: read-only
- fe_url: https://uat.shop.example.test
- default_account: auditor

#### account: auditor
- role: viewer
- login_method: sso
- sso_note: the operator signs in with their own SSO account
- can_write: no
```

The rules worth knowing before you write one:

- **One `# mode:` per environment, all in this one file.** `local`, `dev-1`, `uat`, `prod` — any names you like. `--mode` picks one, and it is never defaulted: a probe that silently landed on production would be the worst possible default.
- **`env_class` decides write access, not the mode name.** Only the exact value `dev` may write. `uat`, `prod`, `staging`, `Dev`, `prd` — all read-only, and `risk` must then say `read-only` or the check fails. Every account of such a mode must say `can_write: no`.
- **Accounts are free-form.** Declare whatever keys your login needs — `email`, `tenant`, `store`, an employee ID — and describe the login in words in `login_recipe`, naming those keys as `{key}`. Without a recipe the skill assumes `user` + `password` and reads the form itself. `sso` accounts stop the probe until a human signs in.
- **`start_cmds` is optional.** Left blank, the probe works out how to start each free port from the repository itself — `package.json` scripts with the lockfile's package manager, `Makefile` targets, `launchSettings.json`, the repository's `CLAUDE.md`/`README` — shows each derived command with the line it came from, and asks only about a port nothing in the repository explains.
- **A role several accounts share resolves to the first of them.** Asking for `user` when `user-1` and `user-2` both have that role logs in as `user-1`; asking for `user` twice gets both.
- **The database is needed per probe, not per mode.** `db_type`/`db_connection` may stay blank in a mode where you only ever look at screens; they are demanded only when a probe compares with stored data. Access is always read-only (`postgres` sessions are opened with `default_transaction_read_only=on`; other engines are limited to `SELECT`/`SHOW`/`DESCRIBE`/`EXPLAIN`).

Every key, required when, and why: `skills/probe/references/info-schema.md`.

Check the file without starting a probe — the skill runs the same command:

```bash
python3 skills/probe/scripts/check_info.py --list-modes
python3 skills/probe/scripts/check_info.py --mode local --needs db,account:clerk
python3 skills/probe/scripts/check_info.py --list-accounts --mode local
```

(Run from the plugin's directory, or with the full path to the installed copy under `~/.claude/plugins/cache/ktkit/ktkit/<version>/`.)

### Using it day to day

You describe the probe in the conversation the way you would to a colleague, then call the skill. A few patterns cover nearly everything.

**After a fix — "does the screen show it now".**

```text
Mình vừa sửa tổng tiền trên trang /orders/1042 (thiếu phí ship).
Verify trên local bằng owner: tổng phải = subtotal + shipping.
/ktkit:probe --mode local
```

Needs: `account:owner`. The database is not needed, so a blank `db_connection` is a yellow warning, not a stop. If `pnpm dev` is already running on 5173 it is recorded as `PRE-EXISTING` and reused; the Spring services on 8080/8081 are started from `start_cmds` only if their ports are free.

**Compare the screen with the database.**

```text
Màn /reports/daily đang hiện 37 đơn hôm nay. Đối chiếu với DB xem đúng không.
/ktkit:probe --mode local
```

Needs: `account:owner`, `db`. If the connection string is still a placeholder, the run ends right there:

```text
Tier 1 -- info file (mode: local)   file: /work/shop/.claude/claude/docs/probe-live/info.md
B1 file + mode ....... PASS
access ............... free (env_class dev)
FAIL  3 gap(s):
  what                           · why this probe needs it                            · fix at
  account[clerk].store           · login_recipe uses {store}                          · info.md:28 (still a placeholder)
  db_connection                  · the probe compares against the database            · info.md:13 (still a placeholder)
  api_urls.payments              · the probe compares against this API                · info.md:8 (service not listed)
=> STOP at tier 1. No MCP call, no Chrome, nothing started.
```

(That table comes from a probe that also asked for the `clerk` account and the payments API — every gap is listed at once, so you fix the file once.) When it passes, the database is opened read-only and checked with `select 1` *before* Chrome opens.

**Two or three accounts — permissions.**

```text
Check quyền nút "Refund" trên /orders/1042: owner thấy và bấm được, clerk không thấy nút.
/ktkit:probe --mode local
```

Each account gets its own context, `probe-<timestamp>-owner` and `probe-<timestamp>-clerk`, and logs in once inside it. Switching account means a new context, never logging out and back in. An account the request names that is not in the file — say "manager" — stops the run with the list of what is:

```text
  account[manager]               · the probe needs it; known: owner (admin), clerk (staff) · info.md:3 (no matching label or role)
```

**Look, don't touch — UAT and production.**

```text
Trên UAT, xem trang /settings/billing hiển thị đúng plan "Pro" chưa. Thử bấm Save luôn xem có lỗi không.
/ktkit:probe --mode uat
```

The page is opened, read and captured. **Save is not clicked**: the report says it was skipped because the environment is read-only and that a write has to be done by hand, outside the skill. Before every click it reads the target's label; anything that looks like a write (save, delete, submit, approve, upload… in English, Japanese and Vietnamese, plus your repository's own `write_action_hints`) is skipped, and anything ambiguous counts as a write. At the end every non-GET request outside the login endpoints is listed in red at the top of the report. The `auditor` account is SSO, so the skill opens the login page and waits for you to sign in.

**Just look, save nothing.**

```text
Xem nhanh trang /orders trên local có load được không, khỏi chụp.
/ktkit:probe --mode local --no-evidence
```

No evidence question, no screenshots, no saved JSON, no `report.md`. The answer comes in chat with each conclusion marked `(no evidence)`. The ledger is still written to `.claude/claude/probe-live/<yyyymmdd>/probe-<slug>/ledger.md`, because cleanup reads it to know what this run started. Saying "khỏi chụp" without the flag does not turn evidence off.

**Keep it open to look at by hand.**

```text
/ktkit:probe --mode local --no-cleanup
```

Nothing is closed, killed or stopped, and you are not asked. Instead you get a table measured at that moment:

```text
| kind           | id                          | port / URL                    | how to stop                                        |
| chrome-context | probe-20260312101500-owner  | http://localhost:5173/orders  | close the window, or /ktkit:probe cleanup <ledger> |
| process        | 48211                       | 8080                          | kill 48211                                         |
Đã giữ lại theo `--no-cleanup`; còn chạy: 1 process, 0 container, 1 context Chrome.
```

The Chrome window belongs to this session's MCP server: when the session ends the server shuts down and closes the browser it launched. Services you started keep running until stopped. Later, from any session:

```text
/ktkit:probe cleanup /work/shop/.claude/claude/probe-live/20260312/probe-orders-1042/evidence/ledger.md
```

**Evidence somewhere specific.** Name a folder in the session — before the probe or after it prints where evidence goes — and the folder you name always wins over the default:

```text
Lưu evidence vào docs/issues/1042/evidence nhé.
/ktkit:probe --mode local
```

### What a run looks like

```text
P1  tier 1   info file vs this probe's needs      check_info.py — gaps in one table, or stop
P2  tier 2   node, npx, Chrome, MCP tools, MCP alive (list_pages), MCP args contain --isolated
P3  tier 3   remote URL answers · which ports are already taken (PRE-EXISTING) · DB select 1
             → "will probe" table: mode · URL · accounts · free/READ-ONLY · DB needed (why) · what starts
P4  evidence "Evidence lưu ở đâu? Đề xuất: <path> — yes, hoặc gửi folder khác."
P5  start    only what tier 3 found missing, ledger row first
P6  login    one isolated context per account
P7  probe    screenshot before, screenshot after, API JSON — per step
P8  report   numbers and evidence paths first; red line for any write request on a read-only mode
P9  cleanup  one question → close · stop · docker stop → measure with list_pages / lsof / docker ps
```

Nothing in P5 onwards happens until P1–P3 all pass and P4 has an answer. Tiers run cheapest first: a tier that fails reports all of its own gaps and the later tiers do not run.

### The evidence folder

Default, when neither you nor the mode's `evidence_base` names one:

```text
<repo>/.claude/claude/probe-live/<yyyymmdd>/probe-<slug>/evidence/
  ledger.md                          what this run touched, and in what state
  01-owner-order-1042-input.png      the state before the action
  02-owner-order-1042-result.png     the state after
  02-owner-GET-orders-1042.json      the API response the conclusion relies on
  03-clerk-order-1042-result.png
```

`<slug>` is the issue number or screen name from the request, or the time when there is neither. Files are numbered by step and never overwritten. Saved JSON has `Authorization`, cookies and tokens stripped. Every row of the report points at a file here — a conclusion without one is not a conclusion.

The ledger is what makes cleanup safe:

```markdown
evidence: /work/shop/.claude/claude/probe-live/20260312/probe-orders-1042/evidence
| time | kind | id | port | command | state |
| ---- | ---- | -- | ---- | ------- | ----- |
| 2026-03-12T10:14:02 | process | 30117 | 5173 | (found running) | PRE-EXISTING |
| 2026-03-12T10:14:05 | process | 48211 | 8080 | ./gradlew bootRun | STARTED |
| 2026-03-12T10:15:00 | chrome-context | probe-20260312101500-owner | - | new_page | STARTED |
```

`STARTED` rows are what cleanup may stop. `PRE-EXISTING` rows are yours and are never touched. `KEPT` rows were left running by `--no-cleanup` (or because you asked to keep them); a later run treats them like `PRE-EXISTING` until you run `cleanup`. `CLEANED` rows were stopped and then measured gone.

### Cleanup

By default the last thing a probe does is clean up exactly what its ledger says it started — no question — and print what it did:

```text
Probe xong, evidence ở <path>. Đã đóng context probe-…-owner, probe-…-clerk, kill 48211 (port 8080), stop container probe-db.
```

It closes its pages, runs `stop_cmds` or sends `SIGTERM` to its PIDs, `docker stop`s its containers — then measures and prints what is gone and what is still running. Say earlier in the session that you want things kept, or pass `--no-cleanup`, and you get the hand-over table instead.

Containers are only ever stopped, by the exact name in the ledger — never `rm`, `down`, or anything that touches a volume. A probe that fails or is aborted half-way still cleans up the same way.

### When something goes wrong

| You see | Meaning | Do |
| ------- | ------- | --- |
| `not found: …/.claude/claude/docs/probe-live/info.md` | no info file in this repository (or this is a git worktree, which does not carry it) | `/ktkit:probe init`, or pass the file's absolute path |
| a tier-1 gap table | the file lacks something this probe needs | fill the listed lines, run again |
| `env_class 'staging' is not dev, so risk must be read-only` | a protected mode declared `risk: free` | set `risk: read-only` — there is no way to make it writable |
| A6 FAIL, args shown | the MCP server is not `--isolated`, or attaches to a shared Chrome | re-add it as in *Set up once per machine*, restart the session |
| A4 FAIL with an error | the MCP server is registered but not answering | restart the session; check `npx` can download the package |
| a port held by an unknown process | something else is on a port `start_cmds` needs | it is reported and left alone; free the port yourself |
| a red line at the top of the report | a write request went out on a read-only mode | read it — it is never hidden, and it is the most important line in the report |
| tools not found under `mcp__chrome-devtools__` | the server is registered under another name | the skill looks under both known prefixes; register it as `chrome-devtools` |

### What it will not do

- Write to any environment whose `env_class` is not `dev` — not with a flag, not with a confirm, not when asked.
- Look for credentials anywhere but the info file.
- Kill, restart or rebuild something that was running before it started.
- Start Docker for a mode that is not `kind: docker-local`.
- Choose an evidence folder without asking, or choose a mode, or an account, on its own.
- Promise that a kept Chrome window outlives the session.

`/ktkit:probe --help` prints the short page; `skills/probe/SKILL.md` is the full procedure.

## Supporting skills

`chain`, `docs-review` and `spec-recon` above carry the heavy machinery, `probe` has its own section, and the lane phases are documented with the lane they belong to. The eleven below are the rest: small, and used from inside a lane as often as directly.

- **`lead`** — for a task typed in the chat rather than a requirement file: *"find out why the export API returns 500"*, *"review src/billing for rounding"*, *"what changed in auth between two tags"*. `/ktkit:lead <task>` writes the list of things to do before doing any of them, gives each a level with the same three questions every ktkit dispatch uses, and shows you the item × level × engine matrix once. Rulings — scope, cause, design, verdicts — stay with your session; items that read a lot and return little (a survey, a synthesis of a log or of git history with citations, a closed edit) go to a subagent on their cell or to Codex, chosen by `route.py plan` from both quota readings, and a group's Codex items run in one `route.py run` command beside the Claude ones. Every request a lead makes re-sends its whole conversation — 294,034 tokens on average over 14 measured sessions — so handing a large read to a smaller context is where the saving is; a small item stays inline. Full guide with daily cases: [`skills/lead/README.md`](skills/lead/README.md). While `/ktkit:config orchestrate` is `tier` or `share` (it is `off` until you turn it on), a hook reminds the model on every typed prompt to run a prompt of several steps through it, so it is rarely typed; under `share` the list carries no levels and every ktkit dispatch runs on the session's or Codex's own pair (with the exceptions under "Model routing is deliberate"); under `off` it does not run.
- **`ccompact` / `ccontinue`** — a long pipeline outlives its context window. `ccompact` writes the state that exists *only* in the conversation — decisions and the reasons for them, rejected options, half-finished work, traps already hit — to a durable file, then hard-stops and prints the exact `/compact` line to paste. `ccontinue` picks it up on the far side, compares the recorded branch and HEAD against reality, and reports every place the compaction summary and the file disagree. **The file always wins.** It never copies the spec into the checkpoint: intent is already on disk, and the whole point is to save what is not.
- **`quota-handoff`** — for any session, ktkit work or not. It reads the subscription windows of the account the session is signed in to **right now** — from the credential the session's own profile holds, never from a cswap slot or an Orca profile name — so a session opened as one account and moved to a second and a third with `/login` is tracked on whichever one it is spending. Before a window fills it pauses cleanly: no new subagent, nothing reverted, a short checkpoint under `.claude/claude/quota/`, and a background watcher that wakes the session when the window resets or as soon as it is signed in to an account with room. Typed only, never invoked by the model on its own, and the bare call, `check`, `status` and `off` are answered by a hook without sending the prompt — no tokens spent. Tracking itself is hooks and the watcher; the model is involved only to write three lines when it pauses.
- **`escalation-ladder`** — five tiers between "I do not know" and asking you. Search what is openable; challenge a disagreement once; look up an authoritative external fact; assume the better-evidenced reading **with a falsifier written down**; and only then ask, with a default already applied so that silence is a valid answer. A question that reaches you has failed four cheaper attempts first.
- **`self-decide`** — fires whenever the work is about to ask you *"confirm?"*, *"should I proceed?"* or *"A or B?"*, and whenever an old spec or plan still carries the phrase `confirm with me`. Wanting to ask means a proposal already exists, so it attacks that proposal against its strongest alternative on evidence, rules, records the ruling with a falsifier, and carries on. Irreversible steps raise the bar — decisive evidence and the reversible variant first; without that, the one step is not run and is reported first. Nothing waits on you; the final report lists every ruling so you can overturn it.
- **`pr-writeup`** — rewrites the title and description of a pull request that **already exists**, so it reads like an engineering write-up rather than a list of commits. It reads the full body of every commit on the PR and the changed-file stat, and ⛔ never the diff — not to verify, not to enrich, not for one hunk. Commits are grouped into work items, each written as Impact → Cause → Fix with a heading that states the symptom; the changed-file stat is used to warn when a generated file makes the diff look larger than the work. **The ceiling is the commit bodies**, by design: thin commits produce a thin body, marked `<!-- TBD -->` and said out loud, and no flag turns on a tier that reads code to compensate. It creates nothing, commits nothing, pushes nothing, comments nowhere and touches no issue — the single write it makes is the PR's title and body, behind a confirm gate, and `--out` removes even that. `/ktkit:create-pr` calls it, with `--apply`, when the PR it was asked for already exists. Its prose is English in every repository, because the forge is read in English.
- **`create-pr`** — opens a pull request from the current branch (or `--from`) into `--to`, else `dev`, else `develop` — both present is asked, neither is a stop, and `main` is never picked by inference. The title and body come from the full bodies of the commits the PR carries, the issue it is for (`--issue`, linked as `Part of`, or `Closes` with `--closes`), related issues, free-form text and what the session already established. ⛔ It never reads the diff; what no source states is marked `<!-- TBD -->`. A release PR (`dev` → `main`) is summarised per bundled PR, with merges that only synced the target back in left out. English by default, Japanese with `--lang ja`, never Vietnamese. An unpushed source branch is pushed with a plain push; a diverged one stops the run. Every run ends by handing the PR to `resolve-conflict-pr`. `--mode full` is reserved and not built yet.
- **`resolve-conflict-pr`** — merges the base branch of a conflicted pull request into its head and pushes the merge back, reading which branch goes into which from the PR itself. ⛔ It never touches the branch you have checked out: the work happens in a detached worktree under `$TMPDIR`, so it runs from any branch, with uncommitted work in place. Every hunk is classed — one-sided, additive, convergent, generated, or an intent conflict — and explained from the commits on both sides before it is edited. Before anything is committed, `line_survival.py` proves that every line either side added since the merge base is still there, and the repository's verify command (asked once, kept in `.claude/claude/resolve-conflict-pr/verify.cmd`) is green. It stops to ask only for an intent conflict; that answer is also the approval to push. It merges and never rebases, and a rejected push is answered by starting over from the fetch — never with `--force`.
- **`config`** — one command for which model and effort the whole plugin runs on. `/ktkit:config 2` flips every repository and every session to the profile one notch below full strength; `/ktkit:config 2 --repo` pins only this repository; `/ktkit:config --repo unset` removes the pin; the bare call shows the profile in force, where it came from, the cell table of `references/models.md`, the quota windows and `doctor` — every setting that would make a call run on another model. A hook writes a profile or engine switch before the skill loads (`orchestrate` and `balance` are written by the skill's own command), and every other session hears about it on its next prompt. `--profile 1|2` on any skill sets it for one invocation only. **What it cannot do:** change the model of the session you are typing in — no plugin can; when `doctor` finds the session off the `senior` pair (under `tier`), it prints the `/model` and `/effort` lines instead. A dispatch already running keeps the pair it started with, a pinned repository keeps its pin, and `KTKIT_PROFILE` in the environment outranks the switch. A project's or the user's own agent keeps its own model, and only gets the cell's effort when its file declares none. On a machine where several clones share one `.claude/claude` through a symlink, "this repository" means every clone that shares it. `/ktkit:config orchestrate tier|share|off [--repo]` turns the cell table and the routing to Codex on or off per machine or per repository (see "Model routing is deliberate").
- **`codex-audit`** — a second engine checks a document before you rely on it. `/ktkit:codex-audit <file.md>` (or no argument, for the file the session just wrote) has Codex redo the work independently: it numbers every conclusion CX-1..n, gives each a verdict with evidence a script reopens — `path:line "quote"` at a pinned commit, or `` `command` → output `` — and corrects wrong sentences in place. The session then adjudicates every finding; a disputed one goes into a debate where each side may answer only with new evidence, until both agree or the session rules with a falsifier at the round limit. A gate proves from files that nothing but the target changed and that every row carries evidence, and it never reverts anything. Needs the Codex CLI; runs `codex exec` in the background (an Orca worker with `--launcher orca`). No configuration in any git repository; one with sources of truth outside its code lists them in `.claude/claude/codex-audit.json`. Not routed: naming the skill is choosing Codex, so it runs under `orchestrate off` too, but it respects a quota-handoff hold and an exhausted Codex quota.
- **`translate-file`** — translates a file's prose into Vietnamese and leaves everything else untouched: identifiers, code, paths, commands, URLs, JSON keys, brand names. Japanese proper nouns that stay untranslated get an English gloss. It announces the source file before starting — no confirm gate — writes `<stem>_vi.<ext>` beside the original, and never edits the original. It is the one skill here that writes outside the artifact root, because output beside the source is the point.

### A note on language

`analyze-feat`, `rca`, both `*-specs` and both `*-execute` skills write their **reports and specs in Vietnamese**, keeping every identifier, path, snippet and technical term in English. That is deliberate: the reviewer reads Vietnamese, and prose in Vietnamese removes friction without costing any precision. The skill files themselves, and everything they write to a forge, are English.

## Getting help

Two kinds, answering two different questions.

### `/ktkit:help` — what are the flags

```bash
/ktkit:help                  # the index: every skill, one line each
/ktkit:help chain            # one skill's page — cases, flags, output, anti-patterns
/ktkit:help --all            # every page, end to end
/ktkit:chain --help          # the same page, CLI-style
```

`--help`, `-h` and `help` work on **any** ktkit skill as long as it is the only argument; with other arguments present the skill runs normally, so `/ktkit:chain req.md --help` runs chain. The protocol is installed by the plugin's SessionStart hook rather than pasted into fifteen skill bodies — one rule, paid once per session, instead of fifteen copies paid on every run.

Each page lives beside the skill it documents, at `skills/<name>/references/help.md`, and the index is assembled from those files by `scripts/help.py` — so a skill added to this plugin appears in the index without anyone editing a list.

**The pages are checked against the skills.** `skills/spec-recon/tests/test_help.py` compares every page with that skill's own `## Arguments` section in both directions: a flag a page documents that the skill does not accept fails the suite, and so does a flag the skill accepts that no page mentions. Help that is merely written drifts; help that is checked cannot drift without going red.

### Runbooks — what do I actually type on a Tuesday

A runbook is written for the person driving rather than for the model: worked cases end to end, the gate transcript, how to read a verdict, what to do when a ceiling stops a run.

Two exist for the two heavy skills, `chain` and `spec-recon`, and they live in the repository you are working in rather than in this one:

```
<your repo>/.claude/claude/prompts/runbooks/ktkit-chain.runbook.md
<your repo>/.claude/claude/prompts/runbooks/ktkit-spec-recon.runbook.md
```

⛔ They are **not** shipped with the plugin and this README does not link to them, because `.claude/` is gitignored in the repository they were written in — a README pointing at a file nobody who clones gets is a dead link that reads like documentation. Ask the skill for its own guidance instead: `/ktkit:help chain`, `/ktkit:help spec-recon`.

## Update

Two commands, then a reload. `add` and `install` are one-time; neither pulls new code.

```bash
claude plugin marketplace update ktkit && claude plugin update ktkit@ktkit
```

```text
/reload-plugins
```

The CLI ends with `Restart to apply changes` because your running session still holds the previous version's agents and skills. `/reload-plugins` applies them in place; a new session works too.

What each command does, since the difference matters when one of them looks like a no-op:

| Command | Effect |
| ------- | ------ |
| `claude plugin marketplace update ktkit` | Refreshes the local copy of this repository, so the catalog and the plugin's declared version are current |
| `claude plugin update ktkit@ktkit` | Installs the new version into `~/.claude/plugins/cache/ktkit/ktkit/<version>/`, if the version changed |
| `/reload-plugins` | Swaps the running session onto it |

Check what you ended up on:

```bash
ls ~/.claude/plugins/cache/ktkit/ktkit/     # one directory per installed version
```

Old versions are kept beside the new one, and the one in use is recorded in `~/.claude/plugins/installed_plugins.json`.

### Upgrading to 8.3.0 — codex-audit, an independent Codex audit of one document

A new skill, `/ktkit:codex-audit` (see Supporting skills). It runs only when typed or asked for, writes only under `.claude/claude/codex-audit/` and the one file it audits, and is exempt from the superpowers prerequisite gate like `quota-handoff`. Nothing else changes: no hook, router, chain step or model table reads it. Nothing to do on upgrade; a repository that wants extra evidence sources adds `.claude/claude/codex-audit.json` (`skills/codex-audit/references/profile.md`).

### Upgrading to 8.2.3 — a chain phase can run on the project's agent

Since 8.0.0 every `/ktkit:chain` phase (01, 03, 04, 07) ran in a subagent fixed to `general-purpose`, and a `phase:` key in `agents.map.yml` was ignored. `agents.py` now has a `phase` slot that only a map file sets — it is never matched automatically — with `phase-01`, `phase-03`, `phase-04` and `phase-07` to give one phase its own agent. The agent needs `Edit`, `Write`, `Bash`, `Skill` and `Agent` (or `Task`), else the map line is reported `M2` and the phase keeps `general-purpose`. Nothing to do on upgrade: without a `phase` key the step-00 chat, the phase dispatch and the commands the lead runs are those of 8.2.2; `agents.json` gains `slots.phase` and `agents.md` one row. See references/agents.md.

### Upgrading to 8.2.2 — a session quota-handoff paused starts no Codex work

`/ktkit:quota-handoff --at <pct>` stopped new subagents at its threshold, but the router never read it: `route.py plan` still planned Codex lines, `route.py run` still launched them, and a `codex exec` from Bash went through, each paid for in the lead's Claude quota. The router now reads the session's quota-handoff state (no network): while it is `triggered` or `paused`, `route.py plan` answers `wind-down` for every line, `route.py run` launches nothing, and `/ktkit:lead` and `/ktkit:delegate` go to the pause procedure. The quota-handoff hook also watches `Bash` before it runs and refuses only a command that starts `codex exec` or `route.py run`, and only once the session is held. A session that never ran `/ktkit:quota-handoff` pays one more interpreter start per Bash call and nothing else.

### Upgrading to 8.2.1 — a Codex reply is no longer thrown away for how it writes a path

A Codex reply whose citations were markdown links (`[a.ts:12](/abs/a.ts:12)`), in backticks, `#L12` anchors or absolute paths with a space was refused as `UNPARSEABLE` and rerun on Claude, so the same reading was paid twice. A global rule Codex reads (an `AGENTS.md`, or a `CLAUDE.md` it is told to follow) is enough to produce those forms. `route.py check` now reads each citation as the bare `path:line` it names, and every role contract that asks for a `path:line` asks for it bare and says its format wins over such a rule. Nothing to do on upgrade; if you installed the role contracts at the Codex side (`/ktkit:codex-setup l2 --apply` or `l1 --apply`), run the same command again to refresh them; `/ktkit:codex-setup` shows an outdated copy as `SKEW`.

### Upgrading to 8.2.0 — one switch, off by default, and a lead for the chat

**Breaking: orchestration is off after the upgrade.** A new key, `orchestrate`, holds both mechanisms of 8.0.0 and 8.1.0 — the cell table and the routing to Codex — and defaults to `off`, on a fresh install and on upgrade alike. Under `off` the session is a plain Claude session: no model or effort is passed to a dispatch, no work goes to Codex, `selftest` prints a skip line and `/ktkit:lead` stops with `ORCHESTRATE-OFF`. Your `/model` and `/effort` stay yours in every mode. To get the 8.1.0 behaviour back, run `/ktkit:config orchestrate tier`, and `/ktkit:config balance percent` for the 8.1.0 comparison between the two quota readings. `--repo` on either command pins it for one repository only.

**`share`, a middle mode.** `/ktkit:config orchestrate share` keeps the routing between Claude and Codex and drops the table: ktkit's Claude dispatches run on the session's own model and effort, and every Codex call on Codex's own `config.toml`. Under `share` a task stops after three failed attempts instead of climbing a cell.

**`/ktkit:lead`, a new skill.** Under `share` or `tier`, a typed prompt with several steps or a lot to read gets a reminder to run it through `/ktkit:lead`, which lists the items, levels them under `tier`, routes them to Claude subagents or Codex and checks what comes back. The reminder is silent under `off`.

**`balance` defaults to `pace`.** With both engines below `tight` and both readings carrying their window, the side further behind an even spend of its window takes the work. `percent` restores the plain comparison.

Daily cases, the machine and repository scopes and the output of `/ktkit:config` are in [skills/config/README.md](skills/config/README.md).

### Upgrading to 8.1.0 — Codex where it fits, Claude when it runs out

**The engine mode now defaults to `auto`.** Work both engines can do — workers, bulk edits, read-only lookups, and the read-only agents of `spec-recon` and `docs-review` waves — goes to the side with less quota pressure. Judges, live-system and forge probes always stay on Claude. A machine without a callable Codex behaves as before. `/ktkit:config engine claude` turns routing off.

**Codex quota is watched.** When Codex reaches a limit, comes within 4% of either its 5-hour or weekly window, or refuses a call for quota, every task goes back to Claude until a newer reading says otherwise. A Codex call runs outside the Bash sandbox; to avoid a permission prompt each time, add `codex` to `sandbox.excludedCommands` in your own settings.

### Upgrading to 8.0.0 — every dispatch on its cell, and a second engine

**Breaking.** `/ktkit:feat-req-execute` no longer writes the plan: `/ktkit:feat-req-plan` does (`/speckit-plan`, `/speckit-tasks`, `/speckit-analyze`), and chain step 04 runs it. Run directly, execute stops when `plan.md` or `tasks.md` is missing and names that skill.

**Model and effort per cell.** Skills name a cell; `references/models.md` and `scripts/models.py` turn it into one model and one effort for profile 1 or 2. `/ktkit:config 2` switches every repository from the next prompt, `/ktkit:config 2 --repo` pins one; `--profile` on any skill applies to that invocation. `/ktkit:config selftest` dispatches once per cell and compares what really ran.

**Three new hooks.** `model-gate.py` (PreToolUse `Agent|Task`) refuses a labelled dispatch that passes another model, effort or agent than its cell and the agent ladder decided; `model-record.py` (PostToolUse `Agent|Task`, SubagentStop) records what it really ran on; `profile-switch.py` (UserPromptExpansion, UserPromptSubmit) writes the switch and tells other sessions. Unlabelled dispatches are never touched.

**Codex is off by default.** `--engine codex|auto` (or `/ktkit:config engine …`) lets `scripts/route.py` send eligible work to Codex under the role contracts in `codex/skills/`; Orca workers only with `--transport o`. New skills `/ktkit:delegate` and `/ktkit:codex-setup` (dry run unless `--apply`), which brought the count to 26.

### Upgrading to 7.1.0 — quota-handoff, for any session

**New skill `/ktkit:quota-handoff`.** It tracks the subscription windows of the account a session is signed in to right now — read from the credential the session's own profile holds, so a session moved from one account to another with `/login` is tracked on whichever it is spending — pauses the work cleanly before a window fills, and carries on when the window resets or the session is signed in to an account with room. It needs neither prerequisite and runs only when typed.

**Four new hooks** (`UserPromptSubmit`, `PreToolUse` on `Agent|Task`, `PostToolUse`, `Stop`) run in every session. A session that never ran the skill pays one interpreter start per event and gets no output; the bare call, `check`, `status` and `off` are answered by the hook without sending the prompt. If you run `cswap run`, each cswap profile keeps its own `plugins/`: update the plugin there too, with `CLAUDE_CONFIG_DIR` pointing at the profile.

### Upgrading to 7.0.0 — no skill asks you to confirm anything

**Breaking.** `confirm-with-me` is removed, and so is `/ktkit:chain --confirm`. In their place, `self-decide`: wherever a skill used to stop for a confirmation, an approval or a choice, it now rules — evidence, the strongest alternative argued at its best, a ruling with a falsifier — records the ruling in its artifact, and carries on. The SessionStart hook (`hooks/session-rules.py`, was `confirm-marker.py`) states that protocol instead of the marker rule; a `confirm with me` left in an old spec or plan is treated as a decision to rule on, not a gate.

What changed, by skill: `chain` rules on its step-00 questions, every gate, the contract-level deviation and the converge cap, and writes `auto` as the only gate mode; `feat-req-execute` rules on every approval stop in a direct run too; `escalation-ladder`'s T4 is a ruling, not a question, and its four "stop" cases now raise the evidence bar instead; `pr-writeup` writes after its pre-write check (`--apply` is a no-op); `probe` rules where evidence goes and cleans up its own ledger rows without asking; `ccompact --clear`, `ccontinue`, `rca`, `feat-req-specs`, `bug-fix-specs`, `resolve-conflict-pr`, `spec-recon` (no `--out`) and `translate-file` no longer wait for a reply. Hard stops — a failed preflight, missing input, an unsafe branch state — still stop and say why. The harness permission prompts and your repository's own hooks are untouched.

### Upgrading to 6.10.1 — quota reads the account the session is signed in to

**Fix for `scripts/quota.py`** and everything that gates on it (`budget.py --quota-gate`, `/ktkit:chain`'s window watch). Under Orca, `cswap run` or any `CLAUDE_CONFIG_DIR`, it used to read the default profile's keychain item and so reported another account's percentage. It now reads the item Claude Code itself uses for that profile, re-reads the token on every call, and keys its cache by an account fingerprint, so a `/login` mid-session is seen by the next call. Output gains `account_fp`; with no token for the profile it reports `SKIP` instead of a cached figure.

### Upgrading to 6.10.0 — raise-issue writes without a confirm gate

**Behaviour change for `/ktkit:raise-issue`.** It no longer asks you to approve the slug, and the S5b gate — replay the problem, block until you answer `đúng` — is gone. The file is written straight into its directory and the ten-line replay is printed afterwards at S7, with every `[LOCATED]`, `[UNVERIFIED]` and `[VERIFIED-ALIAS]` line; if it misread the problem, re-raise into the same folder. `--no-ask` now means nothing is asked at all. The front matter no longer carries `confirmed_by_ops`.

### Upgrading to 6.9.0 — chain dispatches the repository's own agents

**Behaviour change for `/ktkit:chain`** in any repository that has `.claude/agents/*.md`. Step 00 now reads that roster with `scripts/agents.py` and fills the chain's slots from it: business questions in the ladders of `analyze-feat`, `feat-req-specs`, `rca` and `bug-fix-specs`, the worker for each task at step 05 by its paths, the R2 reviewer, the `analyze-feat` explorer, and a spec gate after step 03 when a role describes itself as one — whose `REJECT` is a hard stop. Every repository agent the run does not use is printed in the chat at step 00 and at the end, with why and how to fix it. Without `.claude/agents/`, or with `--agents off`, nothing changes. `cost.jsonl` records a repository agent's own model, and `dispatch_log.py` takes `--agent-type` and `--source`.

### Upgrading to 6.8.0 — chain gates no longer wait unless --confirm is passed

**Behaviour change for `/ktkit:chain`.** Its approval gates — step 03's open questions, step 05's plan, analyze and blast-radius stops, step 06's contract-level deviation and step 07's converge cap — no longer stop by default. Each writes its block with the defaults applied under *Auto-accepted gates* in the step file and `manifest.md`, closes its ledger rows as `auto-accepted: no --confirm`, and the run continues; `pr-context.md` lists those rows apart from what a user decided. Pass `--confirm` to get the old behaviour, every gate stopping through `/ktkit:confirm-with-me`. Hard stops are unchanged. `/ktkit:feat-req-execute` run directly still waits at every gate.

### Upgrading to 6.7.3 — probe can run without evidence

`/ktkit:probe --no-evidence` skips the evidence question, screenshots, saved JSON and the report file; conclusions come in chat marked `(no evidence)`. The ledger is still kept for cleanup. Without the flag nothing changes.

### Upgrading to 6.7.2 — probe picks the first account of a shared role and derives a blank start_cmds

`/ktkit:probe` no longer stops when several accounts of a mode share the role the probe needs: it logs in with the first in the file, and with the next one when the same role is needed twice. `start_cmds` is now optional — left blank, the start command for each free port is worked out from the repository and shown with the line it came from. No change to the info file is needed.

### Upgrading to 6.7.1 — a paused chain run resumes by itself

A `/ktkit:chain` run paused at wind-down now starts `window_watch.py --await-reset` in the background. It sleeps until the full window resets, reads again, and once every session and weekly window is under `--wind-down`, sets the checkpoint back to `running` and wakes the lead, which continues from each task's last milestone without asking. The session has to stay open; a closed one resumes with the `Resume:` line `checkpoint.py latest` prints.

### Upgrading to 6.7.0 — chain winds down at 96% instead of refusing on a forecast

**Behaviour change for `/ktkit:chain`.** The rule that refused to start phase D when the window left was smaller than what phases A–C cost is gone, and so is `--budget-execute`. A background watch reads every session and weekly window every 100 s; at `--wind-down` (default 96) the run finishes the sub-step each agent is in, commits what passed under `--full`, writes `checkpoint.md` and pauses. `--budget` is no longer asked for: passed, it is a hard ceiling on measured spend; absent, there is none. A run paused by the old gate resumes with `--resume`. `spec-recon` is unchanged.

### Upgrading to 6.6.1 — probe info files use H1 modes and H4 accounts

**Breaking for probe info files.** A mode is now `# mode: <name>` (H1) and an account `#### account: <label>` (H4) under it. A file still written as `## mode:` / `### account:` fails the tier-1 check with the line numbers to change — it is never read half-way. A trailing `  # note` after `role`, `default_account` or `ports` is now treated as a comment.

### Upgrading to 6.6.0 — probe, a live check that cleans up after itself

**New skill.** `/ktkit:probe` checks a running system in a real browser through the Chrome DevTools MCP, with a screenshot and an API response for every step. It needs one file per repository, `.claude/claude/docs/probe-live/info.md` — run `/ktkit:probe init` once to scaffold it. The MCP server must be registered with `--isolated` (`claude mcp get chrome-devtools` shows its args); a server without it is refused. Nothing else changes for existing skills. See [probe](#probe).

### Upgrading to 6.5.3 — raise-issue and translate-file answer a plain request

**Behaviour change.** `/ktkit:raise-issue` and `/ktkit:translate-file` no longer set `disable-model-invocation`. Their descriptions offered spoken triggers ("raise issue này lên", "dịch file này sang tiếng Việt"), but with that flag set those sentences failed with "cannot be used with Skill tool due to disable-model-invocation", and so did a slash command typed anywhere but at the start of a message. Both skills still stop for your confirmation before writing anything. `skills/spec-recon/tests/test_skill_frontmatter.py` now rejects a skill that sets the flag while its description offers a spoken trigger.

### Upgrading to 6.5.2 — create-pr on a PR that already exists

**Behaviour change.** `/ktkit:create-pr` given a pull request URL, or finding a PR already open for the same branches, now hands it to `/ktkit:pr-writeup --apply` to rewrite its title and body, where it used to stop and point at that skill. For that, `pr-writeup` no longer sets `disable-model-invocation` — it may now also be chosen when you only describe rewriting a PR. `/ktkit:chain --full` gets the same: a PR already open is rewritten rather than left as it was.

### Upgrading to 6.5.1 — the slash menu shows how to call each skill

**Additive.** Every skill now declares an `argument-hint`, so typing `/ktkit:<name>` shows its flags, or the input it expects, instead of only its description. `skills/spec-recon/tests/test_argument_hint.py` keeps each hint in step with the skill's `## Arguments` in both directions. No behaviour changes.

### Upgrading to 6.5.0 — a chain run that ends in a PR

**Additive.** `/ktkit:chain --full` runs everything `--execute` does, commits each task the moment it passes review, and opens the PR through `/ktkit:create-pr` with the run's context handed over in `pr-context.md`. Without `--full` nothing changes: `--execute` still commits nothing. New flags `--pr-to`, `--draft` and `--lang` pass through to create-pr. `skills/chain/scripts/ship.py` holds the parts with one right answer: the step-00 branch gate, the commit message and its lint, the staged-path check, the resume check by trailer, and the context file.

Two changes to `/ktkit:create-pr`: a new `--context <file>` flag, and it no longer sets `disable-model-invocation`, so the chain can call it. It may now also be chosen when you only describe opening a PR.

### Upgrading to 6.4.0 — opening the PR, not only fixing it

**Additive.** One new skill, `/ktkit:create-pr`. It opens a PR from a branch into its target and writes the body from the commits' full bodies plus the linked issue and the session — never the diff — then always runs `/ktkit:resolve-conflict-pr` on it. `skills/create-pr/scripts/pr_material.py` holds the two parts with one right answer: which branch is the target, and which commits the PR carries, grouped by the pull request they arrived in.

One behaviour change elsewhere: `/ktkit:resolve-conflict-pr` no longer sets `disable-model-invocation`, so `create-pr` can call it. It may now also be chosen when you only describe a conflicted PR.

### Upgrading to 6.3.0 — a conflicted PR, resolved where your checkout cannot see it

**Additive.** One new skill, `/ktkit:resolve-conflict-pr <#N|url>`. It reads the PR's head and base from the forge, merges the base into the head in a detached worktree of its own, resolves each conflict by class, and pushes a plain merge commit back to the PR. Your current branch, working tree and stash are never touched, and no branch is created anywhere.

Two things are new to the plugin. `preflight.py`'s `artifacts` group now also creates `.claude/claude/resolve-conflict-pr/`, which holds the per-repository `verify.cmd` and, only with `--report`, the resolution record. And `skills/resolve-conflict-pr/scripts/line_survival.py` turns "do not lose code" into a measurement: it exits 1 for any line one side added that the result no longer has, and for any conflict marker left behind.

### Upgrading to 6.2.0 — the CR lane finally delivers its artifact

**Additive.** `/ktkit:cr-delta` now writes `.claude/claude/analyze/<rel>/<base>.analyze.md`, the artifact its two siblings at the same lane position — `rca` for BUG, `analyze-feat` for NR — have always written. Three places in this repository already said it should: chain's artifact map lists that path with no lane qualifier while every row below it is tagged, the help index files it under `Understand` beside the other two, and `chain/references/lanes.md` still claimed the skill did not exist. The CR lane was the only one whose analysis phase left nothing to review.

**What it does not do is unchanged, and that is the point.** It still reads the ledger rather than the repository, and the rule that made it cheap is now written as a ceiling: `cr_delta.py` opens the CR, the spec and the ledger, and the **model reads one file** — the CR — and never `spec.md`. No grep, no subagent, no Scan/Peek/Full-Read phase borrowed from `analyze-feat`, and the document is written to disk rather than printed into the conversation, where it would be re-billed on every later turn.

**What was already built is answered on a five-tier ladder**, and every row says which tier answered it. `E1` the run's `task-state.md`; `E2` the implementation report; `E3` **the CR's own §2 and §5**, which `raise-issue` makes mandatory and labels `[VERIFIED]` / `[UNVERIFIED]`; `E4` a `spec-recon` run, only behind the new `--probe`; `E5` not measured, said out loud. E3 is the floor, so a CR against a feature built by hand — or built before any of this existed — still gets the section instead of a blank. ⛔ Labels pass through unlaundered: what somebody says exists is evidence about the claim, never about the code.

**A stop no longer swallows the artifact.** `contradicted`, `uncitable-invalidation` and `not-a-change-request` still halt the run, but the document is written first and carries `stop:` in its frontmatter. A contradiction is the most review-worthy thing this skill produces and it was the only one leaving no trace.

`scripts/cr_delta.py` is untouched, and `--spec`, `--ledger`, `--threshold` and `--json` keep their exact meanings. The design behind it is in `docs/superpowers/specs/2026-09-23-cr-delta-analyze-artifact-design.md`.

### Upgrading to 6.1.0 — the write-up at the far end

**Additive.** One new skill, `/ktkit:pr-writeup`, and nothing else moved. It rewrites an existing pull request's title and description from the bodies of its own commits plus the changed-file stat — the far end of the path the other skills walk: `raise-issue` frames the problem, a lane specifies and executes it, and this narrates the finished work to the people who have to review it.

It is the one skill here that reads a forge and writes to it, so it preflights the `forge` group and proves the token with a real request rather than with `gh auth status`. Two limits are worth knowing before you type it. **It never reads the diff** — file names and per-file line counts are metadata and allowed, diff content is not — so it narrates what the author already wrote and cannot review the code. And **the commit bodies are the ceiling**: a branch of `fix: update` subjects produces a thin body that says it is thin, and the fix for that lives upstream, in the commit you are about to write.

`--out` writes the result to `.claude/claude/implemented/pr-<N>.writeup.md` and leaves the PR alone, which is the safe way to see what it would do.

If you have a user-level `pr-writeup` in `~/.claude/skills/`, remove it — the same reasoning as the twelve duplicates in 6.0.0 below:

```bash
rm -rf ~/.claude/skills/pr-writeup
```

### Upgrading to 6.0.0 — four lanes, one entry point

**Breaking.** `feat-req-specs`, `feat-req-execute`, `bug-fix-specs` and `bug-fix-execute` are no longer entry points. They are phases of a lane, each says so at the top of its own file, and `/ktkit:chain` is the door.

Running one directly still works today and still writes the same files at the same paths. What a direct run does not get: the ledger, so a question settled in phase 01 is asked again in phase 03; the budget gate at each boundary; the deviation record; and step 07, the only step that reads the delivered code. They are removed as user-facing entry points in a later release — nothing is taken away in this one.

`/ktkit:rca` **keeps** its entry point, deliberately. "Find the root cause and stop" is a complete piece of work somebody wants on its own, and demoting it would mean a whole chain run to answer one question.

**The duplicated user-level copies are gone.** Twelve skills existed both at `~/.claude/skills/` and inside this plugin, costing roughly 1,350 tokens of always-on context per session for the privilege of being ambiguous — `/analyze-feat` and `/ktkit:analyze-feat` were different files. Remove yours:

```bash
cd ~/.claude/skills
rm -rf analyze-feat bug-fix-execute bug-fix-specs ccompact ccontinue \
       escalation-ladder feat-req-execute feat-req-specs raise-issue rca \
       translate-file
```

⛔ Check first that nothing else of yours reaches into them, and keep any copy you have edited: the plugin's versions have moved on, and a local one you changed on purpose is not a duplicate.

### Upgrading to 5.3.0 — the execution layer, and two agents nothing was checking

`tasks.md` says **what**. `execution.yml`, beside it, says **how** — mode, executor, tier, parallel group, review. The canonical file stays canonical; this run's decisions live somewhere they can be rewritten. The split is `superspec`'s idea and not its dependency.

**Briefs are written when a task turns `ready`, not up front.** Five slots — files, interfaces, acceptance, test, verify — from `superpowers:writing-plans`'s task template. What is deliberately not taken is its timing: that skill writes a plan for a person to read, while a brief is executed by a worker, and a change request can invalidate a third of the plan before the worker reaches it. Thirty briefs written and twelve killed is paying twice for the same tasks.

**A worker gets the brief and nothing else.** Not the conversation — a transcript carries the decisions *and everything that lost*, and a worker that can see a rejected option will occasionally build it.

**`ktkit:minimal-diff-guard`** is new: read-only, six rules, runs after the worker and before any reviewer, returns `UPHELD` or `VIOLATION` with a `path:line`. The discipline comes from agency-agents' minimal-change engineer; the 11 KB file and its persona do not. It exists because two things downstream need a diff to mean exactly one thing — `cr-delta` answers *what does this change undo* from what each task recorded touching, and `deviation.py` anchors divergences to line numbers. A worker that tidied three neighbouring files has made the first a lie and moved the second's anchors.

Tiers **R0 / R1 / R2** decide how much review a task earns: the free gate, plus the guard, plus the reviewer. Same one-way ratchet as everywhere else.

**`analyze-feat` now declares what it did not read**, and what each unread file would change if it said something unexpected. "Everything relevant was read" is the one sentence that cannot be checked, and it is what the section replaces.

⚠️ **No batching threshold.** Handing several small tasks to one worker might save a great deal — a spawn was measured at ~6,619 base tokens for a three-tool agent and 23,375 for a large four-tool one, so three trivial tasks in three workers may well cost more than three inline. It is not written down, because it has not been measured, and `cost.jsonl` has been collecting what is needed since 4.5.0. A number in a document looks decided whether or not anybody measured it.

**Two agents had never been checked.** `check_agent_table.py` walked two globs and reported "19 agents checked" — and `escalation-resolver` matched neither, so its tool set, model, word budget and role row were verified by nothing. It looked covered because the summary printed a number, and nobody counted the files. The checker now fails on any agent no suite reaches.

### Upgrading to 5.2.0 — the CR lane knows what it undoes

`/ktkit:cr-delta` is new, and the CR lane routes to it instead of to `analyze-feat`. A feature request starts from nothing. A change request starts from a spec somebody approved and tasks somebody may already have built, and the expensive question is not *what do we want now* but **what did we already do that this undoes**.

Answering that by re-reading the repository costs a full pass over the code for a change that may touch two files. It does not. `ledger.py` now records task state:

```
pending → ready → running → done → invalidated
                                 ↘ superseded
```

A `done` task must say which requirements it satisfies and which paths it changed, **at the moment it is marked done** — recorded then it is nearly free, reconstructed later it is a diff and a spec re-read per task. `cr-delta` reads that and never touches the tree.

`invalidated` and `superseded` are not synonyms. Invalidated means the task was *done*, against a requirement that has changed: there is work in the tree that is now wrong. Superseded means it was never built. One needs code unwound, the other needs a row rewritten, and collapsing them loses the only fact that decides which.

Three conditions stop the run rather than guessing past it — a contradiction (exit 1), an invalidation nothing can cite (exit 2), and a change reaching more than 60% of tasks, which is a new requirement wearing a change request's clothes (exit 3).

`contract_freeze.py` covers the case where the CR arrives *during* implement: hashes of `spec.md`, `plan.md` and `tasks.md` are frozen before the first edit, drift is exit 3, and the run goes `EXECUTING → BLOCKED → EXECUTING` with only the affected tasks re-run. A resume that does not name them is refused, because it would discard exactly the progress the block was protecting.

The idea of snapshotting the artifacts comes from `speckit-superpowers-bridge`; the implementation does not. An idea costs nothing to borrow, a dependency has to be maintained by whoever is on call.

### Upgrading to 4.7.0 — the prerequisites are enforced, and `--no-speckit` is gone

**Breaking.** `--no-speckit` no longer exists, in any skill. Passing it is an unknown flag.

The README has listed spec-kit and superpowers as required since 4.5.0, and nothing enforced it. The first sign of a missing one was a skill failing partway through, after agents had been dispatched and half a trace directory written. A `PreToolUse` hook now checks before the skill starts:

```
⛔ /ktkit:chain did not start. ktkit has two required dependencies and one is missing:

  ✗ superpowers is not installed
      claude plugin install superpowers@claude-plugins-official

Nothing ran. No tokens were spent.
`/ktkit:help` still works and lists both.
```

`/ktkit:help` is exempt: a gate that hides the instructions for clearing it leaves you nowhere to go. superpowers is checked for every other skill; speckit only for the four that preflight it. The hook stands aside — never blocks — on anything it cannot measure, because a gate that fires on its own bug is worse than one that misses.

`feat-req-specs` and `feat-req-execute` lose their internalised paths: there is one way to write a spec and one way to produce a plan. `bug-fix-specs` keeps both for now — `chain`'s lane contract says the BUG lane should not touch spec-driven development at all, and that skill is moving to the superpowers path separately.

### Upgrading to 4.3.0 — the step before the pipeline

`raise-issue` is new, and nothing existing changes. Run it before `analyze-feat` or `rca` when the problem arrived as a chat message, a screenshot or half a GitHub issue rather than as a written requirement:

```text
/ktkit:raise-issue "the export button does nothing on the reports screen"
```

It writes `.claude/claude/prompts/<slug>/<slug>-<timestamp>.md`, which is exactly what the rest of the toolkit already reads — `/ktkit:chain <that file> --bug` carries it the whole way. Re-raising the same problem adds a new timestamped file in the same folder rather than overwriting, so the successive framings stay readable side by side.

Two behaviours to know before the first run. It **blocks** at the end, replaying the problem in ten lines and waiting for you to say that is the problem you are hitting — no flag skips that, because a perfectly framed description of the wrong problem is the most expensive artifact the pipeline can carry. And it **will not name a cause**, however obvious one looks; that is `/ktkit:rca`'s job, and it does it better starting from a framed problem than from a hunch already written down.

It touches GitHub only when you pass `--issue <#N|url>`, and then reads the body, title, state and labels once — never the comment thread.

### Upgrading to 4.1.0 — the feature directory is pinned, not exported

Nothing to do, and one thing to know: if you run any SDD skill in a repository with speckit scaffolding, it now writes `.specify/feature.json` before calling a speckit skill, and prints the value it replaced.

That file is spec-kit's own persisted pointer — the same key `/speckit-specify` writes — and until now these skills relied on `SPECIFY_FEATURE_DIRECTORY` instead, which is first in spec-kit's resolution order and therefore looked sufficient. It is not reachable: an `export` lives in one Bash invocation, and the shell that runs `setup-plan.sh` belongs to the speckit skill, opened later, clean. Resolution fell through to the file, which no skill was writing, so a pointer from an unrelated feature stayed in place and `/speckit-plan` copied the plan template into **that** feature's directory and exited 0.

- The previous pointer is saved to `.specify/feature.json.bak` on the first repin.
- Sibling keys in that file are kept; only `feature_directory` is written.
- A repository with no `.specify/` is unaffected — the pin reports SKIP and the internalised path runs exactly as before.
- `preflight.py --groups speckit` now prints the current pin, so a stale one is visible before any spend. It never fails on it: at preflight time there is no feature directory to compare against.
- ⛔ One thing the pin cannot fix: `setup-plan.sh` copies the plan template over `plan.md` unconditionally, with no prompt and no backup. `feat-req-execute` and `chain` now say so and copy an existing plan aside first. If you drive `/speckit-plan` yourself over a hand-written plan, do the same.

### Upgrading to 3.1.0 — the chain, and the half of the ladder that was missing

Additive, with one behaviour change worth reading before you run `rca` again.

**`/ktkit:chain` is new.** Nothing else changed to accommodate it: it calls the existing skills and writes the existing artifacts to the existing paths. Its own trace lives under `.claude/claude/chain/`, which is new and is created on first use.

**`rca` and `bug-fix-specs` now use the escalation ladder.** They did not before, and `rca` carried a constraint that said the opposite in as many words — *"if the expected behavior is ambiguous, STOP and ask the user"*. So half the pipeline resolved its own unknowns and half interviewed you, and nothing said which half you were in.

Both now route an unknown by what being wrong would cost: what the repository can settle is settled by a resolver, a cheap-if-wrong reading becomes an assumption **with a falsifier written down**, and only an expensive-if-wrong ambiguity reaches you — at most three rows, each with a default already applied. If you relied on `rca` stopping to ask about business rules, it still does, but only for the ones where being wrong is expensive. A test now enforces the adoption across all four analysis skills, so it cannot drift back to half.

**`escalation-resolver` now ships with the plugin.** Two skills dispatched it by bare name while it existed only as a user-level agent — on any other machine that dispatch found nothing. It is now `ktkit:escalation-resolver`, and its declared tool set was corrected from `Read, Grep, Glob, Bash` to `Read, Bash`: this harness silently drops `Grep` and `Glob` when `Bash` is granted, so the agent had been searching without them while its prompt still told it to grep.

**The `confirm with me` marker is armed by a hook.** *(Replaced in 7.0.0 by the self-decide protocol — see that entry.)* A `SessionStart` hook states the rule in every session that has this plugin, at about 190 tokens. It writes nothing to your `CLAUDE.md` — and if you added a line there yourself when the README suggested it, you can remove it; the hook covers it, and removing the plugin now removes the rule.

**`--no-speckit` is documented as what it always was.** A missing `.specify/` stops the run; the flag selects the internalised path deliberately, including on machines where speckit is present. No behaviour changed here, only the wording — the old text read as though the fallback might happen on its own. *(The flag was removed in 4.7.0 — see that entry.)*

### Upgrading to 3.0.0 — ktkit became a toolkit

Up to 2.1.0 this plugin was two skills that audit documents. 3.0.0 adds eleven more and turns it into the whole spec-driven path: analyse, specify, execute, audit. Nothing about `docs-review` or `spec-recon` changed in the process — the same commands, flags and outputs.

Four things are new, and all four affect skills you already had:

- **A fixed artifact root.** Every skill writes under `<repo-root>/.claude/claude/`, creating it when the repository has none. `ccompact` in particular no longer probes for a `.claude/claude` layout and fall back to `.claude/` — one rule, everywhere. **Checkpoints written by an older `ccompact` under `.claude/compacts/` are not moved.** Point `/ktkit:ccontinue` at the old path and it reads them fine; new ones land under the artifact root.
- **An MCP server ships with the plugin.** See the note under *Install* for what it costs you.
- **Skills call each other by namespace.** Every internal call is written `/ktkit:<name>` in full, so a skill never silently reaches a same-named copy in `~/.claude/skills/`. If you keep your own `/rca` or `/ccompact` there, both continue to work and stay independent — pick whichever you want, they cannot shadow each other.
- **speckit is now optional everywhere.** `bug-fix-specs`, `feat-req-specs` and `feat-req-execute` used to stop and ask when `.specify/` was missing. They now run an internalised path that produces the same files at the same paths, and report which path they took. `--no-speckit` chooses it up front. If you *want* the old hard stop, the preflight still gives it to you: it fails when scaffolding is absent, and names both ways forward. *(Reversed in 4.7.0: speckit is required and the flag is gone.)*

### Upgrading to 1.9.0 — `--team off` does something again

`docs-review --team off` has been documented since the agent team landed, but the procedure it pointed at — one context doing the audit, one blind reviewer attacking it each round — was left behind in the refactor. The flag named a loop that existed in no file, so a lead that hit it improvised. From 1.9.0 it follows `references/solo-loop.md`.

Three things worth knowing before you reach for it:

- **Mode A and Mode B only.** Critiquing a single document is refused with `--team off`, because Mode C's whole content is that the role settling a claim has never read the argument for it. One context cannot un-read the document.
- **It is not the cheap option.** A single context pays for its entire prefix on every tool call it makes, and that prefix holds the spec, the documents and everything it has read. Pick it for one transcript you can debug, or to leave the team's quota alone — not to save tokens.
- **It is not `DEGRADED`.** That is the team being unavailable, and it still says so on line 1. A solo run is a choice and reports as `Mode=solo`.

Its reviewer is a lean role rather than the `general-purpose` agent the pre-team version used: measured on this harness, `general-purpose` costs **35,132** base tokens against **6,619** for a three-tool role doing the same job.

Also in 1.9.0: Mode C gained the wave protocol it never had — whether `implication` findings reached the adjudicator was previously left to inference, which left the reasoning axis unguarded for a round while factual claims carried three guards.

### Upgrading to 1.8.0 — where the working files went

`docs-review` used to write its working files loose beside the report. From 1.8.0 they go into one directory named after the report: a report at `spec.docs-review.md` keeps its artifacts in `spec.docs-review/`.

**Your old artifacts stay where they are.** The skill does not tidy them up, on purpose: the directory it was pointed at is also where your own files live, and a cleanup pass that guesses which loose `.md` files were "probably the audit's" is one bad guess away from deleting your work. Delete them yourself when you are ready — from a 1.7.0 run they are the loose `claims*.md`, `rows-*.md`, `verdicts-*.tsv`, `findings-wave*.md` and `docs-history.md` sitting next to the report.

Inside the new directory two things are kept rather than cleaned: `claims.md` and `checklist.md` are ID registries. Delete one and the next run re-mints IDs from 001, so every `CLM-014` in the old report points at a different statement.

### Two things that will confuse you once

**Nothing happened, and no error.** The version is the update signal: if `version` in `.claude-plugin/plugin.json` did not change, you keep the copy you have no matter how much code was pushed. Compare the version in the refreshed marketplace against the one installed before assuming the update failed.

**`EPERM: operation not permitted, rename … -> ….bak`.** `marketplace update` deletes and re-clones rather than pulling, and the rename it does first fails if the process cannot write in `~/.claude/plugins/`. Running it from a shell inside a sandboxed Claude Code session is the usual cause — run it in your own terminal instead. The error suggests deleting the directory by hand; you almost never need to.

### If you maintain a fork

Bump `version` in `.claude-plugin/plugin.json` on every release. That is the only place it lives — the marketplace entry deliberately does not declare one, so there is a single field to change and no second copy to forget.

## License

MIT
