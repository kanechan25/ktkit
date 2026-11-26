# The project's own agents

A repository can define its own agents under `<repo>/.claude/agents/*.md`. They are roles built for
that repository: they preload its skills, name the rules they must read, know which paths are whose,
and the project's own hooks check what they hand back. A generic agent knows none of it — a subagent
starts with `CLAUDE.md` and its prompt, and a path-scoped rule loads only once it reads a matching
file.

Until 6.9.0 the chain dispatched the same agents in every repository. It now reads the roster once,
at step 00, and dispatches the project's agent wherever one fits — and says, in the chat, which ones
it did not use.

## Slots, not names

The chain never names a project agent. The same role is `backend-implementer` in one repository and
`be-implementer` in the next, so the chain names a **slot**, and `agents.py` says who fills it.

| Slot | Dispatched at | Tools it needs | Filled automatically by | Default — what ran before 6.9.0 |
| ---- | ------------- | -------------- | ----------------------- | ------------------------------- |
| `resolver-business` | every ladder: a question about what the system **should** do | no `Edit`/`Write` | a business / requirement / acceptance role | `ktkit:escalation-resolver` |
| `resolver-code` | every ladder: a question about what the code **does** | no `Edit`/`Write` | ⛔ never — a map file only | `ktkit:escalation-resolver` |
| `explorer` | `analyze-feat` Phase 4, one per subsystem | no `Edit`/`Write` | an explore role | `Explore` |
| `worker` | step 05, **per task**, from the brief's `files` | `Edit` + `Write` + `Bash` | an implement role whose paths cover the task | `general-purpose` |
| `reviewer` | step 05, tier R2 | no `Edit`/`Write` | a review role | `superpowers:requesting-code-review` |
| `spec-gate` | end of step 03 | no `Edit`/`Write` | a business role whose description calls it a gate or a sign-off | none — the step does not run |

`ktkit:minimal-diff-guard` is **not** a slot. It answers a mechanical question — is this the change
the brief asked for — in a format the chain parses, and no project role is a substitute for that.

`resolver-code` stays with the plugin's resolver unless a map file says otherwise: questions about
the code are most of every ladder, the resolver is the cheapest agent the plugin has, and a project
role spawned five times a round is paid five times a round.

## Precedence

| | Source | `source` recorded as |
| - | ------ | -------------------- |
| 1 | `--agents off` | `off` |
| 2 | the map file — `--agents <path>`, else `<repo>/.claude/claude/chain/agents.map.yml` when it exists | `map` |
| 3 | the automatic match | `auto` |
| 4 | several candidates fit equally — the lead picks from `agents.md`, frontmatter only | `lead` |
| 5 | the slot's default | `default` |

The map file is a two-level subset of YAML:

```yaml
reviewer: security-reviewer
resolver-business: domain-analyst
spec-gate: domain-analyst
worker:
  services/api/: api-builder
  apps/web/: web-builder
```

It lives under the plugin's artifact root, so it is local to the checkout and never committed by the
chain. A team that wants it shared passes `--agents <path>` to a file it commits itself.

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

Each line carries the agent, the reason, the slot affected and what runs instead, and how to fix it.
Two kinds of information line follow: a slot no project agent fits, and a repository with no
`.claude/agents/` at all. A roster with nothing to report prints one line: the assignment.

⛔ **This is not a gate and does not depend on `--confirm`.** It is printed and the run continues.
Gates in `auto` mode are written to files and never posted; this block is always posted. A map file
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

⛔ **The chain never overrides an agent's `model`.** The project chose it. `cost.jsonl` records it, so
what a project role costs against the default is measured rather than guessed.

## Resume

`agents.json` keeps a hash per agent file. A `--resume` rescans; a changed file is reported as
`roster changed since the last scan`, and that line goes into the manifest. A task already `done` keeps
the agent `execution.yml` recorded for it.

## Running a phase skill alone

A phase skill invoked directly — `/ktkit:analyze-feat`, `/ktkit:rca` — has no chain directory. It
calls `agents.py resolve --repo <root> --slot <slot>`, which scans on the spot and writes nothing, so
the same agents are used whichever way the skill was started.
