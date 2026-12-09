# Model cells — which model and effort each dispatch runs on

Every dispatch a ktkit skill makes names a **cell**, never a model. A cell is one row of the matrix below: a level of work (senior, middle, junior) on one engine (`claude` or `codex`). `scripts/models.py` turns a cell into the exact model and effort, and nothing else in the plugin is allowed to choose them.

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" resolve --cell junior --repo .
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" show    --repo .
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" doctor  --repo .
```

Until a skill reads this table, nothing changes: the table exists so that every later step reads the same one.

## Levels — decided by the task, not by the skill

| Level | Input | Output | Who catches a mistake | Cell |
|---|---|---|---|---|
| **Senior** | open: still ambiguous, a reading has to be chosen | a **ruling** the next step treats as fact (lane, root cause, spec, plan, brief, ruling, review verdict) | nobody — a wrong ruling spreads silently into every later step | `senior` |
| **Middle** | half closed: a clear question, a clear search scope | a synthesis with citations, in a contract's format | a senior role or a script that reads it back | `middle.find` or `middle.write` (claude), `middle` (codex) |
| **Junior** | fully closed: a brief with all five slots, or a mapping table | an artifact a machine can check (build, test, lint, guard, commit lint) | the free gate (no model at all) and the guard (one dispatch on the pinned `guard` cell) | `junior` (brief-driven work) or `junior.find` (one closed lookup); the diff guard is the pinned cell `guard` |
| **Script** | — | — | an exit code | no model: `preflight.py`, `ledger.py`, `cost_log.py`, `budget.py`, `agents.py`, `ship.py`, `cr_delta.py`, `deviation.py`, `contract_freeze.py`, `help.py`, `models.py` |

Three questions place a task, in this order:

1. Will the next step use the result as a premise without checking it again? Yes ⇒ **senior**.
2. Is the input complete enough that two different people would produce the same result? No ⇒ at least **middle**.
3. Does a machine gate (test, build, guard, script) catch a mistake before it leaves this step? Yes ⇒ **junior**.

**One-way ratchet**, like tier R0–R2 in `skills/chain/references/execution.md`: torn between two levels, take the higher; a task that turns out harder is raised, and the lead — never the executor doing the task — decides the raise and records it; a task is never lowered.

`find` or `write`: output that is *a cited list for another role to judge* is `find`; output that *a person or a later step uses verbatim* (a PR body, a translation, a resolved hunk, a delta document) is `write`.

## The matrix

Two **profiles**: profile 1 is the full-strength column, profile 2 one notch below it. One profile applies to every dispatch of one invocation.

| Cell | Engine | Profile 1 — model · effort | Profile 2 — model · effort |
|---|---|---|---|
| `senior` | claude | `opus` · `high` | `opus` · `medium` |
| `senior` | codex | `gpt-6.2-sol` · `xhigh` | `gpt-6.2-sol` · `high` |
| `middle.write` | claude | `opus` · `medium` | `opus` · `low` |
| `middle.find` | claude | `sonnet` · `high` | `sonnet` · `medium` |
| `middle` | codex | `gpt-6.2-sol` · `high` | `gpt-6.2-sol` · `medium` |
| `junior` | claude | `sonnet` · `medium` | `sonnet` · `low` |
| `junior.find` | claude | `sonnet` · `medium` | `haiku` · `high` |
| `junior` | codex | `gpt-6.2-sol` · `medium` | `gpt-6.1-terra` · `high` |
| `guard` (pinned, outside the profiles) | claude | `sonnet` · `low` | `sonnet` · `low` |

- **Profile 2 follows three rules.** `senior`, `middle.write`, `middle.find` and `junior` on claude, and `senior` and `middle` on codex, keep the model and drop effort one notch on `xhigh > high > medium > low`. `junior.find` on claude and `junior` on codex drop one model class and run at `high`. `guard` is pinned: one pair for both profiles, and an override of its profile-2 entry is reported and not applied.
- **"Not stronger" between the profiles** compares the pair (model class, effort), model class first: claude `opus` > `sonnet` > `haiku`; codex `gpt-6.2-sol` > `gpt-6.1-terra`. The test suite holds every profile-2 cell to this.
- **Engine names map.** A claude-only cell asked for on codex resolves to the codex cell of the same level: `middle.write` and `middle.find` ⇒ `middle`, `junior.find` ⇒ `junior`. A claude worker at middle level uses `middle.write`. `guard` has no codex cell.
- **Hold.** Until the build step that opens it, `junior.find` · claude · profile 2 resolves to its effective profile-1 pair, and `show` and `doctor` say so on one line. The declared pair stays in the table; the hold only changes what is resolved. An override of the held entry in `models.yml` is reported and not applied — the hold exists so that nothing runs that cell before its baseline — unless that repository opens it for itself with a top-level `unhold: junior.find.claude.2`, which a trial repository does (see "Trials"). Lifting it for everyone is one line in `scripts/models.py` (`HOLD`), taken only when the numbers of a trial allow it.

## Overrides — `<repo>/.claude/claude/models.yml`

The defaults live in `scripts/models.py`. A repository overrides any part of them in `<repo>/.claude/claude/models.yml`, in the same two-level YAML subset `agents.py` parses for its map file:

```yaml
# <repo>/.claude/claude/models.yml
profile: 2
junior:
  claude.2: haiku high
```

A key is `<engine>.<profile>`, a value is `<model> <effort>`; a claude model is one of the aliases the Agent tool accepts (`haiku`, `sonnet`, `opus`, `fable`), a codex model has the shape `gpt-<version>-<name>` and `doctor` checks it against the account. A cell the file does not mention keeps its default. Every line that cannot be applied — an unknown cell or key, a value that is not `<model> <effort>`, a line that is not `key: value`, an indented line under a broken header — is reported by `show` and `doctor` with its line number and ignored; a key set twice is reported and the last valid value wins.

## Trials — changing a cell only on numbers

A cell changes for everyone only after a trial on the same briefs shows equal quality at a lower spend per task passed, every attempt counted (R19). A trial runs in a repository of its own, never in the plugin's defaults:

| Trial | In the trial repository's `models.yml` | Control |
|---|---|---|
| worker on Haiku (profile 2) | `junior:` / `claude.2: haiku high` | the default `sonnet` · `low` |
| lookup on Haiku (profile 2) | `unhold: junior.find.claude.2`, then `junior.find:` / `claude.2: haiku high` (and a second run with `haiku medium`) | profile 1's `sonnet` · `medium` |

Run the same briefs once per arm, each run in its own run directory, then `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/cost_log.py" compare --base <arm A> --base <arm B> --label A --label B`: per cell and profile, the dispatches, tasks, attempts, raises, prompt and output tokens, prompt per task, and the three rework counters of each run's `execution.yml`. It concludes nothing; quality is judged from each task's own result (gate, guard, review, the resolver's `UNRESOLVED` / `UNPARSEABLE`, the probe's `EXISTS` / `NOT_FOUND` / `PARTIAL`). A trial of `autoCompactWindow` on the probe agent edits that agent's file in the trial copy only.

## Which profile applies — precedence

Narrow scope wins.

| # | Source | Scope |
|---|---|---|
| 1 | `--profile <1\|2>` on the command line | one invocation |
| 2 | env `KTKIT_PROFILE` | one process |
| 3 | `profile:` in `<repo>/.claude/claude/models.yml` | this repository |
| 4 | the switch, `<plugin data>/config.json` (`/ktkit:config 1\|2`) | every repository on the machine |
| 5 | the plugin's `model_profile` option (`/config`) | set at install |
| 6 | the plugin default | `1` |

`resolve` and `show` print which source decided.

## Orchestrate — tier, share or off (8.2.0)

One key decides whether the matrix above and the routing between Claude and Codex apply at all. Precedence, narrow wins: `--orchestrate` on `models.py resolve`, `models.py argv` and `route.py one` (printing only) > env `KTKIT_ORCHESTRATE` > `orchestrate:` in `models.yml` > the switch (`/ktkit:config orchestrate <mode>`) > `off` (the default on install and on upgrade).

| Mode | The matrix | Routing (`engine`) | Claude dispatch | Codex call | Lead hook and `/ktkit:lead` |
|---|---|---|---|---|---|
| `tier` | applies | as set (`auto` by default) | its cell's pair | its cell's pair | on; items carry a `level` |
| `share` | not read | as set | the session's model and effort: the `pass:` line passes nothing, except the session's alias to a ktkit agent whose file declares a `model:` other than `inherit` (T14), and the session's effort to one that declares an `effort:`; an owner's agent keeps its model (R18) | `codex exec` without `-m` and without the effort: Codex's `config.toml` (T16) | on; no `level`, no cell climbing, a task stops after three failures |
| `off` | not read | forced to `claude`; `route.py plan` answers `claude` (`orchestrate off`) for every dispatch line, keeping only `script`, `session`, `inline`, `skip` and `wind-down` lines | nothing passed, nothing checked | none: `route.py run` refuses a plan made under another mode (`not-run` before the registration, `claude` under `<key>-claude` after it), executor preflight makes no call | off; `lead.py init` and `check` exit 3 |

`models.py` gives the pair `session` (Claude) or `config` (Codex) under `share` and `off` (`Context.effective`, which `models.py resolve`, `models.py argv`, `dispatch_log.py`, the gate and `route.py` use); `Context.resolve` keeps returning the matrix, which `show` prints with a line saying it is not in force. Under `share` the gate (`hooks/model-gate.py`) refuses an effort other than the payload's `effort.level`, a ktkit agent declaring a model that is passed none (unless the transcript already shows the session on a model no alias names, RB83), a ktkit agent declaring an effort that is not passed the session's, and a model or effort passed to an owner's agent that decides it itself (R18). It never compares the model passed with the session's: the transcript's newest assistant entry can still name the model before a switch, and a nested caller runs its own model (T15) — what really ran is recorded by `model-record.py`. A registration made under one mode is refused under another (register again under a new key), like a changed pair; `route.py run` and `route.py one --decision` refuse a plan made under another mode. Without the table the profile decides nothing: a task's attempts on every profile count, for its binding, its three-failure stop and whether it passed. `balance:` (`pace` / `percent`) is pinned the same way (`/ktkit:config balance`), below `route.py plan --balance` and `KTKIT_BALANCE`.

## Actions — the unit a dispatch is routed by

The same action appears in many skills, so routing is by action, not by skill.

| # | Action | Level | Cell · engine | Condition for handing it off | Appears in |
|---|---|---|---|---|---|
| A01 | preflight, ledger, cost, budget, freeze | — | script | — | every skill |
| A02 | look up **one** fact in the repository, return `file:line` | Junior | `junior.find` · claude | one question, the paths it may read, a three-line format | the ladder of every phase skill |
| A03 | survey one subsystem | Middle | `middle.find` · claude | a clear path scope | `analyze-feat` Phase 5 |
| A04 | classify / route: lane, path, tier unknown, tier R0–R2, level | Senior | `senior` · claude | — | `chain` 00, `analyze-feat` 0d, ladder |
| A05 | diagnose a root cause | Senior | `senior` · claude | — | `rca` |
| A06 | design, write a spec, write a plan | Senior | `senior` · claude | — | `feat-req-specs`, `bug-fix-specs`, `feat-req-plan` |
| A07 | write the five-slot brief of one task | Senior | `senior` · claude | the task is `ready`; the lead writes it in both profiles | `chain` 05, `feat-req-execute` 7, `bug-fix-execute` 5 |
| A08 | implement one task from its brief | Junior; Middle when the task is `level: middle`; Senior when `level: senior` | `junior`, `middle` or `senior` · claude or codex (`senior` is always claude) | a five-slot brief, tier ≤ R1 or a senior reviewer behind it | `chain` 05, `feat-req-execute` 7, `bug-fix-execute` 5 |
| A09 | write a red test from a specified case | Junior | `junior` · claude or codex | the case and the file are in the brief | the brief's `test` slot |
| A10 | free gate: build · test · lint · typecheck | — | the repository's commands | — | `chain` 05 |
| A11 | guard the scope of a diff | Junior | `guard` (pinned) | — | `minimal-diff-guard` |
| A12 | R2 code review | Senior | `senior` · claude; second eye: `senior` · codex | the gate passed | `chain` 05 |
| A13 | fix after a finding or a gate FAIL | Junior → Senior | the cell of the previous attempt; a second FAIL raises one cell | the finding has a `path:line` | `chain` 05 |
| A14 | record a deviation | Junior | script lint | `--why` is mandatory | the execute skills |
| A15 | rule on a `--contract` deviation, converge | Senior | `senior` · claude | — | `chain` 06–07 |
| A16 | write a commit message + lint | Junior / — | `ship.py` | — | `chain --full` |
| A17 | write a PR title and body | Middle | `middle.write` · claude | from commit bodies only, never the diff | `create-pr`, `pr-writeup` |
| A18 | resolve a mechanical conflict · an intent conflict | Middle · Senior | `middle.write` · `senior`, claude | hunks classified first | `resolve-conflict-pr` |
| A19 | translate a document | Middle | `middle.write` · claude | — | `translate-file` |
| A20 | live probe with evidence | Middle | `middle.find` · claude, in the session | needs MCP | `probe` |
| A21 | mechanical bulk edit: rename, sync docs, format to a rule | Junior; Middle when the scope is large | `junior` or `middle` · codex or claude | a file list, a transformation rule, a verify command | Fix mode, sync back |
| A22 | a ruling in the user's place + an independent challenge | Senior | ruling: `senior` · claude; critic: `senior` · codex when the ruling is hard to reverse | the critic never receives the lead's conclusion | `self-decide` |
| A23 | checkpoint / resume a conversation | bound to the session | — | cannot be handed off | `ccompact`, `ccontinue` |
| A24 | independently challenge a senior artifact (spec, plan, `fix.md`) before it is executed — off by default | Senior | `senior` · codex | the artifact is a file; only a verdict and `path:line` come back | before step 05, before `bug-fix-execute` |
| A25 | synthesise with citations what a log, a command's output, several files or git history show — findings, never a cause or a fix (8.2.0) | Middle | `middle.find` · claude, `middle` · codex | the paths or commands and one question; the lead reads the cited lines before it rules | `lead` |

The engine column says which engine *can* do the action. Which engine does it on a given call is the router's decision, recorded in the class table below once it exists.

## Engine constraints

| # | The task | Engine |
|---|---|---|
| K1 | needs a tool of the Claude session: the Skill tool (`/speckit-*`, superpowers), the Agent tool (nested dispatch), a connected MCP server | `claude` |
| K2 | needs the running conversation itself | the lead (A23) |
| K3 | writes the ledger or runs a plugin script | `claude`; `codex` only when the brief replaced plugin paths with absolute ones and asks for no ledger write |
| K4 | changes a git ref or writes to the forge (commit, push, PR) | `claude` + script; a Codex brief forbids all of these |
| K5 | closed input (a five-slot brief, or a file list and a question), output is a file in the workspace or a verdict | both; `codex` qualifies |
| K6 | needs an eye independent of whoever made the ruling | `codex` preferred, a different model family; the benefit is unmeasured |

## Engine `codex` — the X transport

A Codex call is `codex exec` run by the lead from Bash, outside the Bash sandbox (inside it Codex cannot start: `Operation not permitted`). Since 8.1.0 the engine mode defaults to `auto`: work both engines can do goes to the side with less quota pressure, and without a callable Codex (not installed, not on PATH, the executor preflight `SKIP`) every task stays on Claude. `/ktkit:config engine claude` turns routing off.

| Piece | What it does |
|---|---|
| `codex/skills/ktkit-<role>/SKILL.md` | eight role contracts — `worker`, `bulk-edit`, `reviewer`, `critic`, `resolver`, `translate`, `reader` (8.1.0, a wave agent of docs-review or spec-recon), `analyst` (8.2.0, A25: findings with citations, read-only) — each under 60 lines, reply format first. Codex never loads them as skills: they travel inside the brief, unless an installed L2 copy matches this version and the contract has nothing to fill in — then the brief names `$ktkit-<role>` (`/ktkit:codex-setup`) |
| `scripts/route.py one` | the brief: the role contract verbatim at the top (L0, plugin paths made absolute), a header with task, cell, engine, model, effort, profile, attempt and an optional `role file:`, a `rules:` and a `reply:` line, then the lead's brief unchanged; a worker brief missing a slot is refused. Last line: the `codex exec` command of the cell (`models.py argv`) — brief on stdin, `--json`, `-o`, no `--ephemeral` |
| `scripts/route.py check --role <role>` | the reply against the role's format; the resolver's is the same three lines as `agents/escalation-resolver.md` |
| `dispatch_log.py --engine codex` | registers the call under a key, with the codex pair; no hook involved |
| `cost_log.py codex --key <key> --stream <json file>` | `thread_id` from the stream ⇒ `$CODEX_HOME/sessions/**/rollout-*-<thread_id>.jsonl` ⇒ the `turn_context` model and effort, the last `token_count` usage and rate limits. The row says `engine: codex`, `transport: x`; `cost.md` lists Codex calls in a table of their own, never in the Claude totals |
| `preflight.py --groups executor` | one minimal read-only call under the resolver contract, only once a codex mode is chosen; any problem is `SKIP` and every task stays on `claude` |
| `models.py doctor` | `CODEX_HOME`, a stale `~/.codex`, hand copies under `~/.codex/skills/`, every codex model of the table in the account's `models_cache.json`, and `sandbox.allowUnsandboxedCommands`; ktkit never writes settings — a user who wants fewer prompts adds `codex` to `sandbox.excludedCommands` |

When a call goes wrong — the contract the switch will carry out (`route.fallback`):

| What happened | What the lead does |
|---|---|
| Codex refuses the model | the same cell on `claude`, recorded `fallback_from: codex` |
| exit status not 0, or an editing role produced no diff | one rerun on `claude`, `fallback_from: codex`; not an escalation — the cell and the attempt count stay |

Quota: `scripts/codex_quota.py` reads the last `token_count` of the newest rollout (`OK`, `STALE` once its window has reset, `SKIP` with nothing to read); `route.py show` prints it beside Claude's (`quota.py --json`, highest active row) with the source of each; `cost_log.py wave --readings` records the pair at each boundary inside the one per-phase call.

## Seen by skill

| Skill | Cell of its core | Cells of the dispatches inside it |
|---|---|---|
| `analyze-feat`, `rca`, `feat-req-specs`, `bug-fix-specs`, `feat-req-plan` | `senior` | resolver `junior.find`; explorer `middle.find` |
| `cr-delta` | `middle.write`; its three stops `senior` | — |
| `feat-req-execute`, `bug-fix-execute` | worker by the task's `level`: `junior`, `middle.write` or `senior` | brief and converge `senior`; guard `guard`; R2 reviewer `senior` |
| `raise-issue`, `create-pr`, `pr-writeup`, `translate-file` | `middle.write` | — |
| `resolve-conflict-pr` | `middle.write` | `convergent` / `intent` hunks: `senior` |
| `probe` | `middle.find`, in the session | — |
| `docs-review`, `spec-recon` | the lead | the five `opus` agents → `senior`; the nine `sonnet` agents → `middle.find`; `spec-recon-probe-code` → `junior.find` |
| `chain` | the lead, bound to the session, expected at `senior` | every cell |
| `lead` | the lead, bound to the session; its rulings are `senior` | A02 `junior.find`, A03 and A25 `middle.find`, A08/A21 by the item's `level`; Codex by `route.py plan` (8.2.0). Under `orchestrate share` every one of them on the session's or Codex's own pair |
| `self-decide`, `escalation-ladder` | inside the lead | critic `senior`; resolver (`ktkit:escalation-resolver`) `junior.find` |
| `ccompact`, `ccontinue` | bound to the session | no dispatch |
| `help` | — | — |

The four agents placed last, with the three questions above: `docs-review-checklist` and `docs-review-requirement` produce a cited list another role attacks — `middle.find`; `spec-recon-gap-design` returns an anchor that `check_report.py` opens and checks — `middle.find`; `docs-review-solo-reviewer` is the only reviewer when the team is off, and its verdicts are acted on unchecked — `senior`.

## Escalation, inside one profile

- The same task failing twice on one cell (a free-gate FAIL or a guard `VIOLATION`) is dispatched again one cell up **in the same profile**: `junior` → `middle` → `senior`, recorded as `escalated_from` + `escalation_reason` in `execution.yml` and `--escalated-from` on the registration. An escalated `senior` cell always runs on `claude`, because it records its reason in the ledger (K3). A claude worker at middle level uses `middle.write`.
- In profile 2 the worker's first raise is `sonnet` · `low` → `opus` · `low` (claude) and `gpt-6.1-terra` · `high` → `gpt-6.2-sol` · `medium` (codex).
- `bug-fix-execute` has its own count: attempts 1 and 2 run on `junior`, attempt 3 on `senior`, and a third failure stops the run as it always has (`skills/bug-fix-execute/SKILL.md`, "there is no fourth").
- A resolver does not climb cells: it returns `UNRESOLVED` to its caller, and the ladder decides the next step.
- **Never cross into profile 1 on its own while running profile 2.** At the ceiling — a chain task failing twice on `senior`, or `bug-fix-execute`'s third failure — the run stops and the final report prints the command to rerun with `--profile 1`.

## Passing a cell's pair — the one rule every dispatch follows

**Inside a run** (a chain run, a `spec-recon` or `docs-review` run — anything with a run directory), register the dispatch with `scripts/dispatch_log.py --cell <cell> --agent-type <the agent dispatched> --data <plugin data>` — `--agent-type` always, since it decides the agent's tier and the name the gate checks, and the same `--key` that `agents.py resolve --record --key` used when the ladder chose the agent. It prints two lines: the `ktkit-cell:` label, which opens the prompt, and a `pass:` line, which says exactly what the Agent call carries:

| `pass:` says | The Agent call gets | When |
|---|---|---|
| `model=<m> effort=<e>` | `model: <m>`, `effort: <e>` | ktkit's own agents and the built-ins (`general-purpose`, `Explore`, `Plan`, `statusline-setup`) |
| `effort=<e> (no model …)` | `effort: <e>` only | an agent a project, the user or another plugin wrote, whose file declares no `effort:` |
| `nothing (…)` | neither | such an agent that declares its own `effort:` — or one whose file was not read (absent from the run's `agents.json`, no `--declared-effort`): its tier is unknown, so nothing is passed and the gate requires nothing |

**Run directly**, with no run directory, run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" resolve --cell <cell> --agent-type <the agent dispatched> --repo <root> --data "${CLAUDE_PLUGIN_DATA}"`; it prints the same `pass:` line from the same code. For an agent a project, the user or another plugin wrote, add `--declared-effort <e>` with the `effort` that `agents.py resolve --json` reports for it, or `none` — otherwise its tier is unknown and the line passes nothing. Pass them as written: the Agent tool sets `effort` only when an instruction asks for it explicitly, and this is that instruction. A `--profile` given to the invocation is passed on to both commands. `hooks/model-gate.py` refuses a labelled dispatch whose pair differs from the cell's.

## Running a typed skill's core in a dispatch — `--dispatch`

A skill typed by the user runs its core in the lead, on the session's model and effort — whatever the user set with `/model` and `/effort`, not its cell. `--dispatch` moves the core into one subagent on its cell instead. It is **off by default** until a measurement shows a skill is cheaper dispatched (below): a dispatch pays a spawn and re-sends its brief on every internal turn, and a long core in a fresh context may cost more than the same core inline.

| Skill | Cell of the core | Agent of the dispatch |
|---|---|---|
| `analyze-feat`, `rca`, `feat-req-specs`, `bug-fix-specs`, `feat-req-plan` | `senior` | `general-purpose` |
| `create-pr`, `pr-writeup` | `middle.write` | the `pr-writer` slot (`agents.py resolve --slot pr-writer`), else `general-purpose` |
| `translate-file` | `middle.write` | the `translator` slot, else `general-purpose` |
| `raise-issue` | `middle.write` | `general-purpose` (no slot fits) |

With `--dispatch`, the lead:

1. parses the input and nothing more — it reads no source file the core will read;
2. writes the core's brief to a file under `<repo>/.claude/claude/dispatch/<skill>-<YYYYmmdd-HHMMSS>.md`: the skill to run (`Run /ktkit:<skill> <the same arguments, without --dispatch>`), the input path, the repository root, and the run's `--profile` / `--engine` when given;
3. prints the pair with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" resolve --cell <the core's cell> --agent-type <the agent> --repo <root> --data "${CLAUDE_PLUGIN_DATA}"` (add `--declared-effort` for a slot's project agent, as "Passing a cell's pair" says) and dispatches that agent with the brief, carrying what the `pass:` line says;
4. reads back only what the core reports — the path of the artifact it wrote and its gate block — and shows it.

The subagent invokes the skill with the Skill tool and runs it to its end, gates included (`/ktkit:self-decide` rules them there) — except `create-pr` and `pr-writeup`, whose dispatch is draft-only: the brief asks the core for the title and body in its reply and names no step of the skill, the `pr-writer` slot is read-only, and the lead writes the draft file and runs the skill's steps after it. What stays with the lead in every case: every forge write and every git ref (`create-pr`, `pr-writeup` — the core only drafts the title and body, and the lead posts them), and the engine decision for `translate-file` (when the engine is not `claude`, the lead routes A19 first and dispatches the Claude core only when the decision is `claude`). Inside a `/ktkit:chain` run `--dispatch` is ignored: the chain already runs these skills as phase subagents. Never on `ccompact`, `ccontinue`, `probe`, the chain's lead, `self-decide` or the tiering of `escalation-ladder`; and never as `model:` / `effort:` in a skill's frontmatter (R11).

**Inline, the default**: a skill whose core is `senior` runs `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" doctor --repo <root> --data "${CLAUDE_PLUGIN_DATA}"` once at its start and shows its `lead model` / `lead effort` lines when they say `SKEW` — the session is not on the core's cell, and only `/model` and `/effort` change that. `doctor` compares the lead with `senior` only, so the four `middle.write` skills have no such line yet.

**Measuring before switching a default** (TB 13.1): run the same input twice in a trial repository — once inline, once with `--dispatch` — and compare the subagent and lead tokens of the two runs (the dispatched core is labelled when a run directory exists; `cost_log.py compare` reads two run directories; a typed inline run is read from its transcript totals). A skill that costs more dispatched for the same artifact stays inline; one that costs less, at equal quality, may get `--dispatch` as its default in a later release, with `--inline` to keep the core in the lead.

### `resolve-conflict-pr` — hunks in the `conflict-resolver` slot (A18)

The lead keeps the worktree, the classification, the rulings of `intent` hunks (`/ktkit:self-decide`), the three gates and every git and forge write. A hunk whose resolution is already decided — `one-sided` and `additive` (mechanical) on `middle.write`; `convergent`, and an `intent` hunk after its ruling, on `senior` — may go to the agent `agents.py resolve --slot conflict-resolver` names, one hunk per brief: the file, the three versions, the class, the resolution and the commits behind each side; it edits that file in the worktree and runs no git command. `generated` hunks stay with the lead, which runs the package manager's own command. This happens when the repository's roster has its own conflict-resolver agent, or when the user passes `--dispatch`; otherwise the lead resolves every hunk itself, as before.

## Labelling a dispatch — how the real model and effort are measured

Before a dispatch, `scripts/dispatch_log.py --cell <cell>` registers it in the run's `dispatch.jsonl` under a unique key, with the cell, the profile in force and the configured pair, and prints one line:

```
ktkit-cell: junior key=d-20261206T101502-3fa9 run=/abs/path/to/chain-dir
```

That line opens the agent's prompt. `hooks/model-record.py` (`PostToolUse` on the Agent tool, and `SubagentStop`) finds it — in the prompt, or in the first line of the subagent's transcript — and appends the observed `resolvedModel` and `effort.level` to `<run>/models-seen.jsonl`, but only when the run directory already holds that key; nothing else is ever written. `scripts/cost_log.py` turns each finished dispatch into one `dispatch` row of `cost.jsonl`, adds the transcript's usage split by model and prompt tier, and renders a per-cell and a per-profile table in `cost.md`. A piece of evidence the harness did not give is listed as missing.

## Harness facts this table relies on

Measured on Claude Code 2.1.332 in headless runs (`claude -p`; two for T00–T13, three more for T14–T15 in G24) with a probe plugin loaded through `--plugin-dir`, outside the Bash sandbox; a result holds for that version and that mode until measured again. T09 and T12 are documentation only.

| # | Question | Result |
|---|---|---|
| T00 | does `--plugin-dir` load a plugin over an installed one of the same name | yes — the directory's plugin replaces the installed one for that session, hooks included |
| T01 | does the `PreToolUse` payload of the Agent tool carry `tool_input.effort` | yes when the call passes it; an omitted `model` or `effort` is an absent key. The payload's own `effort.level` is the caller's level, not the dispatch's |
| T02 | can `updatedInput` set `model` / `effort` of an Agent call | yes, both; in `auto` permission mode it makes the other tool calls of the same turn fail with "another call in this response was changed after auto mode reviewed it" |
| T03 | is `effort.level` in `SubagentStop` the invocation's value | yes; `SubagentStop` fires twice per subagent |
| T04 | is `tool_response.resolvedModel` present in `PostToolUse` | yes, foreground (`completed`, with `usage`) and background (`async_launched`, no `usage`); a background dispatch's usage comes from its transcript |
| T05 | which model does the `opus` alias select | `claude-opus-5-5` |
| T06 | can a hook write into `${CLAUDE_PLUGIN_DATA}` and into the working directory | yes, both; for a `--plugin-dir` plugin the data directory is `<name>-inline` |
| T07 | does `UserPromptExpansion` fire for a plugin skill | yes; `command_name` is `<plugin>:<skill>`, `command_args` is the whole argument string, `additionalContext` reaches the model |
| T08 | the Skill tool's argument field | `tool_input.args`, a string, next to `tool_input.skill` |
| T09 | where user agents live when `CLAUDE_CONFIG_DIR` is set | not documented, not measured — when it points somewhere other than `~/.claude`, `agents.py` skips the user scope and says so |
| T10 | do the tool hooks fire for a dispatch made by a subagent | yes, with the calling subagent's `agent_id` and `agent_type`; `tool_use_id` joins `PreToolUse`, `PostToolUse` and the child transcript's meta file |
| T11 | does a subagent see `SessionStart` context | no, in the run measured |
| T12 | what `options` of a `userConfig` entry does; does an update prompt for a new entry | `options` restricts a string to a list shown as a picker in `/config` (documented); prompting on update is not documented and not measured; an option nobody set exported no `CLAUDE_PLUGIN_OPTION_*` variable to a hook |
| T13 | does `UserPromptSubmit` stdout reach the model, with `session_id` in the payload | yes, both; the hook also fires for every subagent hand-back message |
| T14 | which effort does an Agent call that passes none run at (8.2.0) | the session's `/effort` when the subagent runs on the session's model (omitted model, an agent file without `model:`, or the session's alias passed); `medium` in all four calls measured on another model. Sessions `opus` · `high` and `sonnet` · `low`, five calls each, agents without an `effort:` line |
| T15 | can a `PreToolUse` hook read the session's model (8.2.0) | the payload has `transcript_path`, no model field; the transcript's latest `assistant` entry carries `message.model`. That entry is the previous one: before the first assistant message it is absent, and right after a model switch it still named the old model — it named the new one once an assistant entry of the new model had been written (measured Agent call → Agent call; a nested caller's model is not in it) |
| T16 | which pair does `codex exec` run without `-m` and `-c model_reasoning_effort` (8.2.0) | in the one run measured (Codex CLI 0.173.0), the pair of `$CODEX_HOME/config.toml`: `gpt-6.2-sol` · `xhigh` in both the file and the rollout's `turn_context` |

A subagent transcript's meta file (`subagents/agent-<id>.meta.json`) records `model`, `effort`, `toolUseId`, `parentAgentId` and `spawnDepth` of the call. `SessionStart` carried no `model` field in headless runs.

## Slots

A dispatch names a slot; `scripts/agents.py` names the agent that fills it — the project's, the user's, another plugin's through a map file, ktkit's, or a built-in. `references/agents.md` describes the ladder.

| Slot | Actions | Writes | Default |
|---|---|---|---|
| `resolver-business` | A02 for what the system should do | no | `ktkit:escalation-resolver` |
| `resolver-code` | A02 for what the code does | no | `ktkit:escalation-resolver` (map file only) |
| `explorer` | A03 | no | `Explore` |
| `worker` | A08, A09, A13 — per task, from its paths | `Edit` + `Write` + `Bash` | `general-purpose` |
| `reviewer` | A12 | no | `superpowers:requesting-code-review` (a skill) |
| `spec-gate` | sign-off before planning | no | none — the step is skipped |
| `critic` | A22, A24 | no | `general-purpose` |
| `bulk-editor` | A21 | `Edit` + `Write` + `Bash` | `general-purpose` |
| `translator` | A19 | `Write` | `general-purpose` |
| `conflict-resolver` | A18 | `Edit` + `Write` | `general-purpose` |
| `pr-writer` | A17 | no | `general-purpose` |
| `phase` | `chain` 01, 03, 04, 07 — the lane's phase skill; `phase-01` … `phase-07` override it for one phase | `Edit` + `Write` + `Bash` + `Skill` + `Agent` | `general-purpose` (map file only) |

`ktkit:minimal-diff-guard` (A11) is not a slot: no project role replaces it.

## Dispatch inventory

Every place ktkit dispatches an agent today, the slot it resolves, the cell it is meant to run on, and who makes the call. Every dispatch in it now passes its cell's pair through its `pass:` line (only the effort, or nothing, to an agent its owner configured — R18). "Model when nothing is passed" is the fallback the agent would run on without that line: the session's model, or what its own file declares.

| Skill · step | What is dispatched | Slot today | Cell | Model when nothing is passed | Called by |
|---|---|---|---|---|---|
| `chain` 01, 03, 04, 07 — the lane's phase skill (04 is `/ktkit:feat-req-plan`, 07 `/speckit-converge`) | one subagent per phase, which runs the skill with the Skill tool (`skills/chain/SKILL.md`, 01, "How a phase skill runs") | `phase-<NN>` | `senior` | the session's | the chain's lead |
| `chain` 02 — self-clarify, one per question | resolver | `resolver-business` / `resolver-code` | `junior.find` | the session's (the resolver declares none) | the chain's lead |
| `chain` 02 — after `check-reply` exit 1 | the same question once more to `ktkit:escalation-resolver` | — (fixed fallback) | `junior.find` | the session's | the chain's lead |
| `chain` end of 03 — the project's spec gate | the project agent | `spec-gate` | `senior` (labelled for measurement; a project agent keeps its own model, R18) | the agent's own | the chain's lead |
| `chain` 05 — one worker per task | worker | `worker` | the task's `level`: `junior`, `middle.write`, `senior`; one cell up after two failures | the session's | the chain's lead |
| `chain` 05 — after the free gate | `ktkit:minimal-diff-guard` | — (fixed) | `guard` | `sonnet` · `low` (its file and its cell) | the chain's lead |
| `chain` 05 — tier R2 | reviewer | `reviewer` | `senior` | the project agent's own; the default goes through `superpowers:requesting-code-review`, whose own dispatch cannot carry the label — unmeasured per cell until it can | the chain's lead |
| `chain` 06 sync back | the lead's own work | not a dispatch | `middle.write` (`senior` when a deviation is ruled `--contract`) | the session's | — |
| `chain` 08 hand-off | `ship.py context` | not a dispatch | — (script) | — | — |
| `chain` 09 PR | `/ktkit:create-pr` through the Skill tool | not a dispatch | `middle.write` | the session's | — |
| `config selftest` — one per Claude cell | `general-purpose` (`skills/config/SKILL.md`, "Self-test") | — | each of the six Claude cells | the cell's pair, passed | the skill's lead |
| `analyze-feat` Phase 1 and its ladder rule — T1 searches | resolver, one question per call | `resolver-business` / `resolver-code` | `junior.find` | the session's, or the phase subagent's inside `chain` | the skill |
| `analyze-feat` Phase 5 — opt-in survey | explorer, one per subsystem | `explorer` | `middle.find` | the session's (`Explore`) | the skill |
| `rca` Step 3.5 T1 searches and its ladder rule | resolver | `resolver-business` / `resolver-code` | `junior.find` | the session's | the skill |
| `feat-req-specs` STEP 3 T1 searches and its ladder rule | resolver | `resolver-business` / `resolver-code` | `junior.find` | the session's | the skill |
| `bug-fix-specs` STEP 4.6 T1 searches and its ladder rule | resolver | `resolver-business` / `resolver-code` | `junior.find` | the session's | the skill |
| `escalation-ladder` T1 — one resolver per unknown | resolver | `resolver-business` | `junior.find` | the session's | the session's lead |
| `feat-req-execute` STEP 7 | worker per task (run directly: `general-purpose`); R2 reviewer under `chain` | `worker`, `reviewer` | the task's `level` / `senior` | the session's | the skill — under `chain`, the chain's step 05 instead |
| `bug-fix-execute` STEP 5 | worker (run directly: `general-purpose`) | `worker` | `junior` (attempt 3 `senior`) | the session's | the skill |
| `self-decide` step 5 — high stakes only | independent critic | `critic` | `senior` | the session's (`general-purpose`) | the session's lead |
| `docs-review` team mode — mappers, then the reviewer waves, then the adjudicator | its own agents (`references/review-team.md`) | — | `adjudicator`, `failure`, `fix-safety`, `implication` `senior`; `checklist`, `claims`, `coverage`, `evidence`, `mapper`, `requirement`, `verify` `middle.find` | each agent's own file | the skill's lead |
| `docs-review` critique mode | claims, implication, verify, failure, adjudicator (`references/critique-mode.md`) | — | as above | each agent's own file | the skill's lead |
| `docs-review` solo loop (`--team off`) | `solo-reviewer` (`references/solo-loop.md`) | — | `senior` | inherits | the skill's lead |
| `docs-review` fix mode | `fix-safety` before any edit (`references/fix-mode.md`) | — | `senior` | `opus` | the skill's lead |
| `docs-review` fix mode — after the edits | `evidence` re-checks the citations of the edited documents (`references/fix-mode.md`) | — | `middle.find` | `sonnet` | the skill's lead |
| `spec-recon` wave 1 — extract and probes | `docs-review-mapper` (document extraction), `state-extract`, `probe-artifact`, `probe-code`, `probe-vcs` (and `probe-runtime` only when named) | — | `probe-code` `junior.find`; the rest `middle.find` | `haiku` for `probe-code`, `sonnet` for the rest | the skill's lead |
| `spec-recon` review waves | `docs-review-coverage`, `docs-review-failure`, `docs-review-requirement` | — | `middle.find`; `senior`; `middle.find` | `sonnet`; `opus`; inherits | the skill's lead |
| `spec-recon` later waves — evidence, arbiter, gap design | `docs-review-evidence`, `spec-recon-arbiter-impl`, `spec-recon-gap-design` | — | `middle.find`; `senior`; `middle.find` | `sonnet`; `opus`; `inherit` | the skill's lead |
| typed `analyze-feat`, `rca`, `feat-req-specs`, `bug-fix-specs`, `feat-req-plan` with `--dispatch` | the skill's core ("Running a typed skill's core in a dispatch") | — | `senior` | the session's | the skill's lead |
| typed `create-pr`, `pr-writeup`, `translate-file`, `raise-issue` with `--dispatch` | the skill's core — drafting only for the PR skills | `pr-writer`, `translator`, — | `middle.write` | the session's | the skill's lead |
| `resolve-conflict-pr` — a decided hunk, when the roster has a conflict-resolver or with `--dispatch` | `conflict-resolver` | `conflict-resolver` | `middle.write` for `one-sided` / `additive`; `senior` for `convergent` and ruled `intent` | the session's | the skill's lead |

The 5 `opus` and 9 `sonnet` agents of the per-skill table above are counted across `docs-review` and `spec-recon` together.

## Classes

Which engine may do each action (ĐP §5). The class is decided before the quota is read, and a lead may only tighten it towards Claude, never loosen it. `scripts/route.py` holds the same table (`CLASSES`), and a test keeps the two equal.

| Class | Meaning | Can the quota move it? |
|---|---|---|
| `pin` | only Claude does it right — it needs a Skill, the ledger, the conversation, git or the forge (K1–K4) | no |
| `cross` | a judgement, made by the engine that did not write what is judged (K6) | no; off until the cross layer is built, so Claude |
| `share` | both engines do it from one closed brief (K5) | yes — this is what the router weighs |
| `spill` | Claude's work, spilled to Codex only when Claude is tight (or the mode is `codex`) | yes, one way |
| `script` · `session` | no engine dispatch at all | — |

| Action | What | Class | Condition |
|---|---|---|---|
| A01 | preflight, ledger, cost, budget, freeze | `script` | — |
| A02 | look up one fact | `spill` | only when the lead calls the resolver (step 02); a resolver a phase skill calls is always Claude. Spilled: `x`, read-only, never `o` |
| A03 | survey one subsystem | `spill` | only when reading files is enough (no GitNexus) and the lead calls it. Spilled: `x`, read-only, never `o` |
| A04 | classify, route, tier, level | `pin` | — |
| A05 | root cause | `pin` | — |
| A06 | spec, plan | `pin` | — |
| A07 | brief | `pin` | — |
| A08 | implement one task from its brief | `share` | five-slot brief; `senior` level or a raise to `senior` stays on Claude |
| A09 | red test | `share` | the same engine as the task's A08 |
| A10 | free gate | `script` | — |
| A11 | guard | `pin` | the plugin's agent, right after the free gate |
| A12 | R2 review | `cross` | `pin` when the repository has its own reviewer; second eye only for a Claude diff that touches a contract, schema or migration |
| A13 | fix after a finding or a gate FAIL | `share` | retries keep the engine (route.py, "Routing") |
| A14 | record a deviation | `pin` | — |
| A15 | rule on a contract deviation, converge | `pin` | — |
| A16 | commit | `pin` | — |
| A17 | PR title and body | `pin` | forge and git refs (K4) |
| A18 | resolve a conflict | `pin` | git refs (K4) |
| A19 | translate a document | `spill` | file in, file out |
| A20 | live probe | `pin` | needs the Chrome DevTools MCP |
| A21 | bulk edit | `share` | — |
| A22 | a ruling in the user's place | `pin` | its independent critic is `cross`, only for a ruling hard to reverse |
| A23 | checkpoint, resume | `session` | — |
| A24 | challenge a spec, plan or `fix.md` before it runs | `cross` | off by default |
| A25 | synthesise with citations | `share` | read-only; Codex runs it under the `analyst` contract (`-s read-only`); a finding is never a ruling — the lead checks its cited lines (8.2.0) |

## Routing — `route.py plan`

With the engine mode `claude` nothing below sends work to Codex: `route.py plan` answers `claude` for every line (`/ktkit:lead` still plans its list, to get the same per-line answers), and the chain skips this section. With `codex` or `auto` (the default since 8.1.0), the lead runs one `route.py plan` per `parallel_group` and dispatches exactly what each JSON line says; it never picks an engine itself, and `route.py` is the only source of a Codex command line. One quota snapshot serves the whole group. The order, from ĐP §10:

| Step | Rule |
|---|---|
| 0 | `/ktkit:quota-handoff` holds the session (its state is `triggered` or `paused`, read from the state file, no network) or Claude `out` (at or above the run's `--wind-down`, default 96) ⇒ wind down before any new dispatch — before the ceiling and every binding; `route.py run` launches nothing while the session is held, and the hook refuses a Bash call that starts `codex exec` or `route.py run` |
| 1 | mode `claude`, a task the lead holds on Claude (`engine: claude`), Codex not callable (the step-00 executor preflight said so, or no `codex`), or Codex `out` (rate limit reached, or a call refused for quota that no newer reading answers) ⇒ Claude; `mode: inline` or `executor: trivial` ⇒ no dispatch |
| 2 | `pin` ⇒ Claude; `cross` ⇒ the cross rule (G15), never a binding; A03 spills only with `needs: files`; a `senior` cell ⇒ Claude |
| 2s | a task with an attempt **on the profile in force** keeps that attempt's engine, agent or role file on an ordinary retry; a raise keeps the engine unless that engine just went `tight` or `out`, and a task that began with the project's agent on Claude stays there. A rerun on another profile starts again at the level's cell |
| 2a | the map file named the agent ⇒ Claude with it |
| 2b | a strong match ⇒ Claude with it — except a first-attempt `share` while Claude is `tight`: Codex `ok` ⇒ Codex with the agent's file (`agent_file`, which must exist) as the role file and `agent_bypassed`; Codex `unknown` ⇒ a probe candidate carrying both |
| 4a | Codex `unknown` ⇒ one probe per group (`share` first, lowest tier, file order; else the first `spill`; never a task already tried) runs alone on `x`; **every other task of the group** is `hold`; planning the group again routes only what has not run, with no second probe, and sends what is still unresolved to Claude |
| 8 | `spill` ⇒ Codex when Codex is `ok` and the mode is `codex` or Claude is `tight`; in `auto` with both `ok`, a read-only spill (A02, A03) follows the balance below — by pace when both paces are known (8.2.0), else Codex when Claude's percent is higher than Codex's by at least `--margin` points (8.1.0) |
| 9 | `share`: mode `codex` ⇒ Codex while it is `ok`; `auto` ⇒ ĐP §6.3 — one side `tight` ⇒ the other; both `tight` ⇒ the lower percent, a tie ⇒ Claude; both `ok` ⇒ **by pace** (`--balance pace`, the default since 8.2.0) when both readings carry a window and a reset: the side further behind an even spend of its window takes the work, a tie goes to Codex; otherwise (or with `--balance percent`) within `--margin` (default 10) points ⇒ the previous group's engine (its tasks' last decisions; an even split is Claude), else the lower percent |

States: `tight` from `--tight` (default 70) percent; a Claude reading of `SKIP` or `STALE` counts as `ok`, with a note; a Codex reading that is not `OK` is `unknown`. Codex is `out` — every task back on Claude, in every mode — when it is not callable, when its rollout says a limit was reached, when its reading (the higher of the live 5-hour and weekly windows, `scripts/codex_quota.py`) is at `--wind-down` (default 96) or above, or after a call was refused for quota until a newer quota event; `route.py plan` reads it again for every group, so a run switches mid-way. **Pace** (8.2.0): a side's percent minus the share of its window already gone — Claude's window from its reading's `kind` (`session`/`five_hour` 300 minutes, `weekly*`/`seven_day` 10,080) and `minutes` to its reset, Codex's from `window_minutes` and `resets_at`. Negative means quota the window will lose at its reset unused. Rounded to 0.1 point; when both sides are `ok` and both paces are known, the side with the lower pace takes `share` work and read-only spills (A02, A03), and a tie goes to Codex. A window whose reset has passed gives no pace (and a reading whose window has reset counts as not read). Without both paces the 8.1.0 rules hold: `share` within the margin keeps the previous group's engine, a read-only spill goes to Codex only when its percent is lower by the margin. `--balance` is a flag of `route.py plan`; `KTKIT_BALANCE` sets it through the environment, and a value other than `pace` or `percent` is refused (`BAD-BALANCE`). `route.py plan` prints `claude_pace` and `codex_pace`; `--balance percent` (or `KTKIT_BALANCE=percent`) restores the 8.1.0 comparison. Pace never moves work off a `tight` or `out` side's rules: it only decides between two `ok` sides. Neither 70 nor 10 has a measurement behind it, nor does pace. A task field the router cannot read (a bad cell, action or attempt) makes that line `invalid`, naming the field.

Transport: a read-only role runs `x` in the foreground with `-s read-only` — a wave reader and an A25 `analyst` in the background, beside the rest of their group; a writing role runs `x` in the background (probe X2); `o` (an Orca worker) only when the run asks for it (G14). Every writing task of a group, on either engine, runs in parallel only when its files and the other's are known and disjoint; otherwise it waits for the tasks listed under `after`. Paths are compared normalised. A09 (the failing test) is written by the A08 worker inside the same dispatch, so it never has a decision of its own; a separate A09 line with `pairs_with: <task>` follows that task's engine.

### The lead's procedure for one Codex line — written once, every routed skill follows it

1. **Before the run** (step 00, only when the mode is not `claude` and `command -v codex` finds it; without it skip this procedure — every task stays on Claude): `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/preflight.py" --groups executor --repo <root> --out <run dir> [--profile <the run's>] > <run dir>/executor-preflight.txt`, outside the Bash sandbox. It reads the Codex quota first: a limit reached or a reading at 96% or more is `SKIP` with no model call. `route.py plan` reads that file: `SKIP` keeps every task on Claude with its reason, said once in the chat.
2. **Plan**: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route.py" plan --base <run dir> --group <g> [--tasks <task file>] [--engine <mode>] [--profile <p>] --wind-down <the run's> --repo <root> --data "${CLAUDE_PLUGIN_DATA}"`. Outside step 05 (a step-02 question, a step-06 batch, a translation, a docs fix), write the work as one task in a task file of `execution.yml`'s shape — `action:`, `parallel_group:`, `level:` or `cell:`, `files:` — and pass it with `--tasks`; never route by hand.
**One command for steps 3–6 (8.2.0).** Write each Codex line's brief to `<briefs dir>/<task>.md`, then run, outside the Bash sandbox and in the background while the group's `claude` lines are dispatched in the same turn: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route.py" run --base <run dir> --group <g> --briefs <briefs dir> [--tasks <task file>] [--remote <r> --branch <b>] [--ignore <sha> …] --repo <root> --data "${CLAUDE_PLUGIN_DATA}"`. It takes the `codex` lines of the group's **latest** plan only (every plan carries a `plan_id`), at most `--parallel` (6) of them — the rest answer `not-run` until the group is planned again, so the quota is read again between batches. For each line it composes the brief (`one --decision`; a brief the role refuses is `not-run` and registers nothing), registers it (`dispatch_log.py --engine codex --agent ktkit-<role>`, or the reader's agent name, `--wave <g>`), snapshots a writer, runs the plan's `argv` in its own process group (stopped whole after `--timeout`, default 1800 s; an answer file left by an earlier call is removed first), records the cost, rules with `fallback` (adding `--no-diff` when a writer's files did not change), and checks a writer with `vcs`. A line whose `after` names a task runs only once that task is accepted — its last attempt on this profile passed, or its `status` is `done` — never on a bare Codex verdict, so a lead verifies a writer before the next one builds on it. A group planned with no task left writes an empty plan that supersedes the old one. It prints one JSON line per task — `outcome`: `stands` (the reply in `reply` is the result), `claude` (rerun it once on Claude, registered under `<key>-claude` with the verdict's `claude_cell` and `claude_agent`), `paused` (resume it), `failed` / `blocked` (a writer replied `FAILED:` / `BLOCKED:`: record a gate failure, or complete the brief), `violation` (the worker committed or pushed: never kept), `not-run` (its `reason`: no brief, past the batch, waiting for a task that has not stood yet — run again with `--only` once it has — or a quota refusal after this plan: plan again, the rest goes to Claude) or `already-run` (the key has a verdict: record the attempt and plan again) — then renders `cost.md` once. The lead then writes step 7. Each of the steps below is what `run` does, and remains the way to run one line by hand. Every lead request re-sends the lead's whole context — a session's first request averaged 76,714 tokens and every request 294,034, over 14 measured sessions (`build-log/probes/g19-m0-lead-baseline.txt`) — so one command per group instead of six per line is the cheaper path.

3. **Snapshot** before a writing task: `route.py vcs --repo <root> --snapshot [--remote <remote> --branch <branch>]`, kept for step 6.
4. **Register, compose, run**: `dispatch_log.py --base <run dir> --engine codex --cell <the line's cell> --key <the line's key> --task <id> --attempt <the line's attempt> --agent codex --agent-type codex --repo <root> --data "${CLAUDE_PLUGIN_DATA}" [--profile <p>] --payload-file <brief>`; `route.py one --role <the line's role> --brief <the lead's brief> --task <id> --base <run dir> --decision --repo <root> --data "${CLAUDE_PLUGIN_DATA}" --out <brief file>` composes the brief and prints the same command as the plan (`DECISION-MISMATCH` ⇒ plan again); run that command as written, outside the Bash sandbox, saving its `--json` output to the line's `stream` — in the background when the line says `"run": "background"`, after the tasks it lists under `after`.
5. **Record**: `cost_log.py codex --base <run dir> --key <the line's key> --stream <the line's stream> --exit <status>`, then `route.py fallback --base <run dir> --task <id> --group <g> --attempt <n> --key <key> --exit <status> --role <role> --reply-file <the line's last> [--stderr-file <stderr>] [--no-diff]`: it answers whether the result stands, the task reruns once on Claude (not an escalation, not a failed attempt; register that call under `<key>-claude`, the same task and attempt), or the worker paused at a checkpoint (resume it). No reply, or a reply outside the contract, is a rerun. A refusal for quota keeps Codex `out` for the next groups, until a newer quota event.
6. **Check**: for a writing task, `route.py vcs --repo <root> --since <snapshot head> --started <snapshot at> [--remote <r> --branch <b> --remote-sha <snapshot remote_sha>] [--ignore <each SHA the lead committed meanwhile>]` before the guard — `VIOLATION` counts like the guard's, `UNVERIFIED` is reported and the guard still runs. The free gate, the guard and the reviewer run on a Codex diff exactly as on a Claude one.
7. **Write the attempt** into the task's `attempts:` — `n`, `cell`, `profile`, `verdict`, `engine`, and `agent`, `agent_source` or `role_file` — so a retry keeps its binding. `agent_strength` and `agent_file` come from `agents.py resolve --json` (`strength`, `file`) and are recorded only when the mode is not `claude`.

### Wave routing — the read-only agents of docs-review and spec-recon (8.1.0)

The agents of a `docs-review` or `spec-recon` wave that only read and return rows with citations may run on Codex as the `reader` role: `docs-review-checklist`, `docs-review-claims`, `docs-review-coverage`, `docs-review-evidence`, `docs-review-mapper`, `docs-review-requirement`, `docs-review-verify`, `spec-recon-gap-design`, `spec-recon-probe-artifact`, `spec-recon-probe-code`, `spec-recon-state-extract` (`scripts/route.py`, `READER_AGENTS`). Every judge on `senior` — `docs-review-adjudicator`, `-failure`, `-fix-safety`, `-implication`, `-solo-reviewer`, `spec-recon-arbiter-impl` — and the two probes that reach outside the repository, `spec-recon-probe-runtime` (a live system) and `spec-recon-probe-vcs` (a forge token, the network), never leave Claude.

1. **Where it applies**: before the first dispatch of every wave that holds a routable agent — `spec-recon`'s fleet (state-extract, probe-artifact, probe-code), its review waves (the reused `docs-review-*` readers), `gap-design` after the arbiter; every `docs-review` mode that dispatches a team. No `codex` on PATH (`command -v codex` fails) ⇒ skip this section: the wave runs exactly as before.
2. **Task file, once per wave**: one task per agent — `action: A03`, `needs: files`, `agent: ktkit:<agent>`, `cell: <the agent's cell from the role table>`, `files: <the slice it reads>`, `parallel_group: w<n>`, and a task id unique across the run: `w<n>-<agent>-<slice>` (keys and the `last`/`stream` paths derive from it). `role_file` may be left out: the router fills in the plugin's own `agents/<agent>.md` and refuses any other file. Then one `route.py plan --base <run dir> --group w<n> --tasks <file> …` (step 2 above). An agent outside the list above is `claude` by its name alone, with or without `role: reader`.
3. **Codex `unknown`**: the plan sends one probe and holds the rest (pinned judges included, D81). Run the probe, write its result into the task file as an attempt (`attempts: [{n: 1, cell: <cell>, profile: <p>, verdict: pass|gate-fail, engine: codex}]`, or `engine: claude` after a fallback), then plan the wave again with `--after-probe`: the probe is never sent twice, and a reading still unknown sends the rest to Claude.
4. **`claude` lines** are dispatched exactly as before: the Agent call to the agent, labelled, carrying its `pass:` line.
5. **`codex` lines**: write each line's brief to `<briefs dir>/<task id>.md` and run them all with `route.py run --base <run dir> --group w<n> --briefs <briefs dir> --tasks <file> …` (the procedure above, "One command"); by hand: register with `dispatch_log.py --base <run dir> --engine codex --wave <n> --agent <the agent's name, e.g. docs-review-mapper> --agent-type codex --cell <the line's cell> --key <the line's key> --task <id> --attempt <n> --repo <root> --data "${CLAUDE_PLUGIN_DATA}" --payload-file <brief>`, then `route.py one --role reader --decision …`. The lead's brief is the dispatch block the Claude agent would get — the run directory, the slice, the index or input paths the agent file says to read first (probe G18: a brief without the run's code index came back `READER: BLOCKED`) — with its `Return:` line replaced by the reader reply: the agent's own output in full, then `READER: DONE — rows: <n>`. The brief carries the generic `ktkit-reader` contract and the agent file's body (L0) and runs `-s read-only`, in the background beside the rest of the wave. Where the agent writes a file, Codex puts the file's content in the reply and the lead writes it to the same path, after `route.py check --role reader` passed — Codex never writes. At most 6 Codex lines run at once; a larger wave is planned again before each further batch of 6, so the quota is read again between batches.
6. **Fallback**: `route.py fallback --role reader` reruns the agent once on Claude for a reply outside the contract, `READER: BLOCKED` (with the missing input added to the brief), a non-zero exit, or a quota refusal found in stderr or in the `--json` stream (which also keeps Codex `out` for later waves). The verdict carries `claude_cell` and `claude_agent`: register the rerun with those (`dispatch_log.py --cell <claude_cell> --agent-type <claude_agent>`), never with the Codex line's cell.
7. The wave's cost stays one `cost_log.py` command; the Codex calls add their `cost_log.py codex` rows, and `budget.py --budget` counts their tokens in the run's ceiling, shown apart. With the engine mode `claude` none of this runs.

### The cross layer — a judge of the other family (G15)

Only in mode `auto` or `codex`, and only while Codex is callable; otherwise every judgement stays on Claude as before. `route.py plan` decides a judging task like any other, from its task-file fields; `cross` is never bound by a retry. The author is whoever wrote what is judged — `author:` when the lead wrote it down, else the engine of the judged task's last attempt (`of: <task>`), else its last dispatch row in `cost.jsonl`; a spec, plan or `fix.md` is Claude's, a ruling is the lead's (Claude).

| Judgement | Task fields | Who judges |
|---|---|---|
| A12, the repository has its own reviewer | `action: A12`, `reviewer: repo` (or the agent from the ladder) | that reviewer, on Claude — `pin` |
| A12, the second eye | `action: A12`, `variant: second-eye`, `touches: contract\|schema\|migration`, `of: <task>` | Codex · `senior`, read-only — only on a Claude-written diff; otherwise `skip` |
| A12, no reviewer of the repository's | `action: A12`, `of: <task>` | Codex · `senior` on a Claude-written diff, Claude · `senior` on a Codex-written one |
| A22, the independent critic | `action: A22`, `variant: critic`, `irreversible: yes` | Codex · `senior`; without `irreversible: yes`, `skip`; given the question, both options and the evidence paths, never the lead's conclusion |
| A24, challenge a spec, plan or `fix.md` | `action: A24` | Codex · `senior`, only when the run passes `--challenge`; otherwise `skip` |

A Codex judge runs `codex exec -s read-only` under the `ktkit-reviewer` or `ktkit-critic` contract (probe X7: `codex review` answers in prose with no verdict line, `build-log` G15). A critic inside a phase subagent, in mode `claude`, or with Codex not callable is the independent Claude subagent `/ktkit:self-decide` already dispatches.

### Transport `o` — Orca workers (only with `--transport o`)

Off unless the run passes `--transport o`; `route.py plan` never chooses it alone. With it, the writing Codex tasks of a group that may run in parallel (files known and disjoint, at least two) carry `"transport": "o"`, an `orca_argv`, a `brief_file`, a `receipt` path and a `wave`; Orca not reachable — `<orca> status --json` does not answer `ok` with a running app, as inside the Bash sandbox — keeps them on `x` with a `transport_note`. Pass `--transport o` (and `--keep-open`) to `route.py plan` itself. The quota the plan read is the lead's Codex account; the probe O2 found the worker on the same `CODEX_HOME` on this machine (`build-log/probes/g14-o1-o2-orca-worker.txt`), and a worker's rollout under another home is recorded as `missing`. Read-only work never goes to `o`. For each wave (at most four workers):

1. Compose every brief with `route.py one … --decision --out <the line's brief_file>` and register each call as in step 4 above.
2. Start the whole wave from one shell command — each line's `orca_argv`, its output saved to the line's `receipt` — outside the Bash sandbox (every `orca` command that reaches the runtime needs it; `runtime_access_denied` ⇒ run it outside). A failed start: do only what the CLI printed; that task is not in the wave.
3. Before the turn ends, write one checkpoint per started worker: `python3 "${CLAUDE_PLUGIN_ROOT}/skills/chain/scripts/checkpoint.py" mark --base <run dir> --agent lead --task <id> --step "05 wave <n> on Orca, run <run id>, key <key>, dispatch <the receipt's dispatchId>" --state started --next "worker_done of <dispatchId>"`. Then **end the turn**. Never poll; never `orca open`.
4. Orca wakes the lead with each `worker_done`: match it to its task by the `dispatchId` in the checkpoint and the receipt (a mail for a dispatch already marked `done` is a repeat: ignore it). Run `cost_log.py orca --base <run dir> --key <key> --receipt <the line's receipt>` (model and effort as launched, and as the worker's rollout observed them, found by the brief's `key:` line as a whole line of the user message). Write the mail's body to the line's `last` file, then `route.py fallback --base <run dir> --task <id> --group <g> --attempt <n> --key <key> --exit <0 when the outcome is succeeded, else 1> --role <the line's role> --reply-file <the line's last> [--no-diff]` — the role is the plan line's (`worker`, `bulk-edit` or `translate`), never assumed, then steps 6–7 above on that task only, and mark its checkpoint `--state done`. A gate runs only on a task whose worker reported.
5. The next wave starts only when every task of this wave is marked `done` or `stopped`. A worker that stopped without `worker_done`: no mail, no retry — mark it `stopped`; it goes into the final report.
6. `--keep-open` keeps each worker's chat open; `ask` and `reply` exist only on `o`.
