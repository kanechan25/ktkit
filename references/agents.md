# The project's own agents

A repository can define its own agents under `<repo>/.claude/agents/*.md`. They are roles built for
that repository: they preload its skills, name the rules they must read, know which paths are whose,
and the project's own hooks check what they hand back. A generic agent knows none of it — a subagent
starts with `CLAUDE.md` and its prompt, and a path-scoped rule loads only once it reads a matching
file.

Until 6.9.0 the chain dispatched the same agents in every repository. It now reads the roster once, at step 00, and dispatches the project's agent wherever one fits — and says, in the chat, which ones it did not use.

The same reasoning reaches past the repository. A user who keeps roles for every repository under `~/.claude/agents/` has built them for a reason, and a dispatch that skips them for `general-purpose` throws that away. So the roster has two scopes — the project's agents and the user's — and one ladder decides between them. Every ktkit dispatch that names a slot uses it, inside a chain run or not.

## Slots, not names

The chain never names a project agent. The same role is `backend-implementer` in one repository and
`be-implementer` in the next, so the chain names a **slot**, and `agents.py` says who fills it.

| Slot | Dispatched at | Tools it needs | Filled automatically by | Default — what ran before 6.9.0 |
| ---- | ------------- | -------------- | ----------------------- | ------------------------------- |
| `resolver-business` | every ladder: a question about what the system **should** do | no `Edit`/`Write` | a business / requirement / acceptance role | `ktkit:escalation-resolver` |
| `resolver-code` | every ladder: a question about what the code **does** | no `Edit`/`Write` | ⛔ never — a map file only | `ktkit:escalation-resolver` |
| `explorer` | `analyze-feat` Phase 5, one per subsystem | no `Edit`/`Write` | an explore role | `Explore` |
| `worker` | step 05, **per task**, from the brief's `files` | `Edit` + `Write` + `Bash` | an implement role whose paths cover the task | `general-purpose` |
| `reviewer` | step 05, tier R2 | no `Edit`/`Write` | a review role | `superpowers:requesting-code-review` |
| `spec-gate` | end of step 03 | no `Edit`/`Write` | a business role whose description calls it a gate or a sign-off | none — the step does not run |
| `critic` | `self-decide` step 5, and a challenge of a senior artifact | no `Edit`/`Write` | a critic / devil's-advocate / red-team role | `general-purpose` |
| `bulk-editor` | a mechanical edit across many files | `Edit` + `Write` + `Bash` | a bulk-edit / codemod role | `general-purpose` |
| `translator` | translating a document into a file | `Write` | a translation / localisation role | `general-purpose` |
| `conflict-resolver` | the hunks of a merge conflict | `Edit` + `Write` | a merge-conflict role | `general-purpose` |
| `pr-writer` | a pull request's title and body | no `Edit`/`Write` | a pull-request / release-notes role | `general-purpose` |
| `phase` | `/ktkit:chain` 01, 03, 04 and 07 — the subagent that runs the lane's phase skill | `Edit` + `Write` + `Bash` + `Skill` + `Agent` (`Task` counts as `Agent`) | ⛔ never — a map file only | `general-purpose` |

`ktkit:minimal-diff-guard` is **not** a slot. It answers a mechanical question — is this the change
the brief asked for — in a format the chain parses, and no project role is a substitute for that.

`resolver-code` stays with the plugin's resolver unless a map file says otherwise: questions about
the code are most of every ladder, the resolver is the cheapest agent the plugin has, and a project
role spawned five times a round is paid five times a round.

`phase` is never matched automatically either: from 8.0.0 every phase runs in a subagent, and a repository that never wrote a map must keep running it on `general-purpose` exactly as before, whatever roles its agents describe. A map file gives it to a project agent that carries the project's sources of truth and the hooks keyed on its role. The keys `phase-01`, `phase-03`, `phase-04` and `phase-07` give one phase its own agent; a phase without its own key uses `phase`. An agent the map gives a phase is used, not reported `S2`: the slot has no role for its description to match. A run whose step-00 assignment names no `phase` agent dispatches `general-purpose` exactly as 8.2.2 did, with no extra command; one that names it resolves it with `agents.py resolve --base <chain-dir> --slot phase-<NN>` and registers the dispatch with `--agent-type <that agent>`, so `hooks/model-gate.py` refuses `general-purpose` in its place and treats it as any agent its owner wrote — no `model`, the cell's effort only when its file declares none.

## Precedence

| | Source | `source` recorded as |
| - | ------ | -------------------- |
| 1 | `--agents off` | `off` |
| 2 | the map file — `--agents <path>`, else `<repo>/.claude/claude/chain/agents.map.yml` when it exists | `map` |
| 3 | the automatic match, over both scopes — the ladder below | `auto` |
| 4 | several candidates fit equally — the lead picks from `agents.md`, frontmatter only | `lead` |
| 5 | the slot's default | `default` |

The automatic match ranks every agent that passed the hard filters:

| Rank | Candidate |
| ---- | --------- |
| 1 | a **strong** match in the project |
| 2 | a **strong** match in the user's `~/.claude/agents/` |
| 3 | a **weak** match in the project |
| 4 | a **weak** match in the user's agents |
| 5 | the slot's default |

*Strong* means the description states the slot's role in its own words — or, for a worker, names a path or a layer that covers every production file of the task. *Weak* means the role came from the agent's name alone, or the worker names no path and so covers any path weakly. A nearer scope wins only between equals: a project frontend role does not take a backend task from a user backend role that names the path. Two candidates sharing the top rank are the lead's choice, as before.

**Where agents are read from.** Project agents: every `.claude/agents/` from the working directory up to the repository root, the nearest file winning a duplicate name. User agents: `~/.claude/agents/`. A project agent shadows a user agent of the same name — Claude Code itself loads only the nearer one — and the shadowed file is named in the chat. When `CLAUDE_CONFIG_DIR` points somewhere other than `~/.claude`, the user scope is skipped and the chat says why: where Claude Code keeps user agents then is not documented, and dispatching a name Claude Code did not load fails. An agent of another plugin is used only when a map file names it as `<plugin>:<agent>`, and only after its file is found in that plugin's install.

The map file is a two-level subset of YAML:

```yaml
reviewer: security-reviewer
resolver-business: domain-analyst
spec-gate: domain-analyst
phase: domain-writer
phase-07: plan-converger
worker:
  services/api/: api-builder
  apps/web/: web-builder
```

It lives under the plugin's artifact root, so it is local to the checkout and never committed by the
chain. A team that wants it shared passes `--agents <path>` to a file it commits itself.

`scopes: project` keeps the user's agents out of a repository; `scopes: project, user` is the default. `--agents off` still turns everything off.

## How the automatic match decides

**Frontmatter only.** `name`, `description`, `tools`, `model`. The lead never opens an agent's body
— that would put a whole role's prompt into the context every later turn re-sends. `agents.py` reads
the body for one thing only, mechanically: a line that runs `git commit`, `git push`, `gh pr …` or
creates a branch, and does not forbid it.

**`tools` is a hard filter; the description only votes.** An agent that cannot write is never a
worker. An agent that can write is never handed a read-only slot, because a reviewer that edits what
it reviews is no longer independent of it. The description decides the role: the terms in it, the
agent's name, and its "Does not …" sentences removed first — "does not answer business questions" is
not a business role.

**A worker is chosen per task, from the task's paths.** A path named in the description
(`under services/api`) covers that prefix; a layer word (`backend`, `frontend`, `infrastructure`,
`terraform`, `workflows`, `docker` …) covers a path with a segment containing it; an agent naming
neither covers anything, weakly. Test files do not vote — nearly every brief has one, and a test
under `tests/unit/` says nothing about which layer the task is in. A task no single agent covers goes
to `general-purpose`, because a backend role given a frontend file edits it without the rules that
file needs.

## ⚠️ What is reported to the chat — always

An agent skipped in silence reads to the user as an agent in use. So every skip is printed in the
chat at step 00, before phase 01 spends anything, and again in the run's final report:

| Code | Case | Why it is not used automatically |
| ---- | ---- | -------------------------------- |
| `S1` | frontmatter declares no `tools` | the harness then grants every tool, so nothing says whether the agent writes or only reads |
| `S2` | the description matches no slot, or matches one the declared tools contradict | a role the chain cannot place, or cannot place safely |
| `S3` | the body runs `git commit` / `git push` / `gh pr …` / creates a branch | the chain commits each task itself and never creates a branch |
| `M1` | the map file names an agent that does not exist | — |
| `M2` | the map file gives a slot to an agent whose declared tools contradict it | a read-only worker fails on its first edit |

Each line carries the agent, the reason, the slot affected and what runs instead, and how to fix it. The user's agents are reported one line per code instead — every agent named with the slot it would have filled — because a global roster is shared by every repository and mostly holds roles ktkit has no slot for.
Two kinds of information line follow: a slot no project agent fits, and a repository with no
`.claude/agents/` at all. A roster with nothing to report prints one line: the assignment.

⛔ **This is not a gate.** It is printed and the run continues.
Gates are written to files and never posted; this block is always posted. A map file
may name an `S1` or `S3` agent — that is the way to use one — and the user who wrote it has accepted
what the warning said.

## The brief still carries the chain's contract

A project agent brings the project's rules; the brief brings the run's. Every dispatch to a slot
filled from the roster carries the same contract the default agent would have had:

| Slot | What the brief adds | What happens when it is broken |
| ---- | ------------------- | ------------------------------ |
| `resolver-*` | the question, the paths it may read, the three-line reply format — ⛔ never the lead's reasoning or a candidate answer | `agents.py check-reply` exit 1 ⇒ `UNPARSEABLE`: dispatch the same question once to `ktkit:escalation-resolver` and record both in `dispatch.jsonl`. ⛔ Prose never enters the ledger |
| `worker` | the five brief slots, the two checkpoint rules, and: no commit, no push, no branch | a commit the worker made is a `VIOLATION` for `minimal-diff-guard`, back to the worker |
| `reviewer` | the brief and the changed files, after the free gate and the guard | findings go back to the worker, as with the default reviewer |
| `spec-gate` | `spec.md`, the ledger path, the reply format `APPROVE` / `REJECT: <reason> — <path:line>` / `NEEDS-HUMAN: <question>` | see step 03 in `skills/chain/SKILL.md` |

⛔ **The chain never overrides the `model` of an agent the project, the user or another plugin wrote.** Its owner chose it; ktkit passes it at most its cell's effort, and only when its file declares none. ktkit's own agents and the built-ins run on their cell's pair (references/models.md, "Passing a cell's pair"). `cost.jsonl` records it, so
what a project role costs against the default is measured rather than guessed.

## Resume

`agents.json` keeps a hash per agent file. A `--resume` rescans; a changed file is reported as
`roster changed since the last scan`, and that line goes into the manifest. A task already `done` keeps
the agent `execution.yml` recorded for it.

## A task outside every slot

`agents.py match --task "<one line>" --paths <files> --needs read|write` returns at most three agents that passed the hard filters, best first, with their scope and strength. The lead dispatches one of them, or says in one line why none fits and uses the default. `resolve --json` returns the chosen agent with its scope, `model` and `effort` from its frontmatter; `resolve --record --key <dispatch>` appends the decision to `<chain-dir>/agents-resolved.jsonl`, so a later check can compare what ran against what was resolved for that dispatch.

## Running a phase skill alone

A phase skill invoked directly — `/ktkit:analyze-feat`, `/ktkit:rca` — has no chain directory. It
calls `agents.py resolve --repo <root> --slot <slot>`, which scans on the spot and writes nothing, so
the same agents are used whichever way the skill was started. It has no `phase` slot: it already runs where it was invoked.
