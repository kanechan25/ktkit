# `/ktkit:lead` — guide

`/ktkit:lead` runs a task you type in the chat the way a lead runs a team. Before any work starts it writes the list of things to do, gives each one a level, keeps the decisions in your session, and hands the reading, searching and mechanical work to subagents (on a cheaper model under `orchestrate tier`) or to Codex, which spends its own quota instead of Claude's.

Use it when a prompt has two or more things to do, or a lot to read. Skip it for a one-line question: the list costs more than the answer. Orchestration is off on install and on upgrade. Once it is on (`/ktkit:config orchestrate tier` or `share`, for the machine or with `--repo` for one repository), you rarely type it: a hook reminds the model on every prompt to run a prompt of several steps through it. `/ktkit:config orchestrate off` turns all of it off (see [Per project: tier, share or off](#per-project-tier-share-or-off)).

## Contents

- [Why it saves quota](#why-it-saves-quota)
- [What happens when you type it](#what-happens-when-you-type-it)
- [The todo list](#the-todo-list)
- [Who does each item](#who-does-each-item)
- [Daily cases](#daily-cases)
- [Per project: tier, share or off](#per-project-tier-share-or-off)
- [Settings that change what it does](#settings-that-change-what-it-does)
- [Reading the result and the cost](#reading-the-result-and-the-cost)
- [Troubleshooting](#troubleshooting)

## Why it saves quota

Every request the lead makes sends its whole conversation again. Over 14 real sessions on the author's machine the lead's requests averaged **294,034 prompt tokens each**, and the very first request of a session already **76,714** (system prompt, tools, skills, rules). Output was **0.34%** of everything the lead spent.

Two things follow:

1. **Writing the list is cheap.** It is a few hundred tokens of output inside the first turn, carried by the requests after it. There is no separate "planning model" call.
2. **The expensive thing is the lead doing many small steps itself.** Ten `grep`/`Read`/`Bash` calls by the lead are ten requests at the full size of the conversation. The same ten steps handed off cost the lead a few requests of coordination (planning, one `route.py run` per group, reading the result, checking its citations); the work itself runs in a small context on a cheaper cell, or on Codex's quota instead of Claude's. A Codex answer that is refused reruns once on Claude, and that rerun costs Claude quota.

So the lead hands off what is **large** (many files, a long log, a long command output) and keeps what is **small** or needs the conversation. The numbers above come from a script that only reads transcripts (build log `G19`); how much a whole `/ktkit:lead` run saves against the same task done inline has not been measured yet — the first real runs are that measurement, and `cost.md` of each run holds the numbers.

## What happens when you type it

```
/ktkit:lead find out why the export API returns 500 since yesterday's deploy
```

1. **Run directory.** `scripts/lead.py init` makes `<repo>/.claude/claude/lead/<stamp>-<slug>/` and the quota readings at the start are recorded.
2. **The list.** The lead writes `todo.yml` from your prompt and what the conversation already knows. It does not read code to write the list; if the scope is unknown, reading it is the first item.
3. **Checks.** `lead.py check` refuses a list that breaks a rule: a ruling below senior, a small item marked for hand-off, an item that needs the conversation marked for hand-off, a dependency on a later group.
4. **Plan, group by group.** `route.py plan` decides, from the engine mode and both quota readings read now, whether each item stays with the lead, goes to a Claude subagent, or goes to Codex. The lead shows you the matrix once.
5. **Run.** Codex items of a group run in one command (`route.py run`) in the background, while the Claude subagents run in the same turn. A Codex answer that is wrong in shape, empty or blocked goes to Claude once, automatically.
6. **Check.** The lead opens the `path:line` behind any finding before using it in a decision.
7. **Close.** Quota readings at the end, the lead's own token count, the final matrix, and the answer to your question first.

## The todo list

`todo.yml` is the same format as a chain run's `execution.yml`, so the router reads it unchanged:

```yaml
T3:
  what: List every caller of exportReport and what it passes as `format`
  action: A25
  needs: files
  files: src/export, src/api
  size: large
  parallel_group: g1
  status: todo
  attempts: []
```

| Field | Values | Meaning |
|---|---|---|
| `what` | one sentence | the item, as you would say it |
| `action` | A01–A25 | the kind of work; it decides who may do it (`references/models.md`, "Actions") |
| `files` | paths | what the item reads or changes; required for writers |
| `level` | `junior`, `middle`, `senior` | how much judgement it needs; lookups, surveys and syntheses (A02, A03, A25) take it from the action |
| `size` | `small`, `large` | `small` items the router could hand off are done inline (`mode: inline`) |
| `needs` | `files`, `conversation`, `mcp`, `git`, `network`, or `none` alone | anything but `files`/`none` keeps the item with the lead; reading local git history is `files`, `git` means changing refs |
| `parallel_group` | `g0`, `g1`, … | items of one group run side by side; groups run in order |
| `after` | item ids | waits for items of an earlier group; a group starts when the groups before it are done |
| `mode` / `engine` | `inline` / `claude` | the lead holds the item itself |
| `status` | `todo`, `doing`, `done`, `dropped` | `dropped` needs `why:` |

**Levels** (under `orchestrate tier` only — under `share` the list carries no level), in the order the lead asks:

1. Will the next step take the result as a premise without checking it? **senior** — the lead does it.
2. Would two people with this input produce different results? at least **middle**.
3. Does a test, build, guard or script catch a mistake before it leaves the step? **junior**.

Torn between two levels, the higher one wins. A task that turns out harder is raised, never lowered.

## Who does each item

| Item | Action | Where it runs |
|---|---|---|
| understand the request, decide scope, name a cause, choose a design, any ruling | A04–A07, A22 | the lead, always (on your session's model) |
| one fact, `path:line` back | A02 | inline when small; else a Claude `junior.find` subagent or Codex (`resolver`) |
| a survey whose answer is one verdict and at most five cited bullets | A03 (`needs: files`) | Claude `middle.find` or Codex (`resolver`) |
| read logs, command output, git history or many files and report what they show — every "list all the places" included | A25 | Claude `middle.find` or Codex (`analyst`) — findings with citations, never a cause |
| change code from a closed brief | A08, A21 | Claude `junior`/`middle` cell or Codex (`worker`, `bulk-edit`) |
| run tests, build, lint | A10 | the lead runs the command; a long output becomes an A25 item |
| browser probe, MCP, git refs, GitHub | A20, A16, A17 | the lead |

**Claude or Codex** is never the lead's choice. `route.py plan` decides by the engine mode (`auto` by default) and both quota readings:

- Codex is used when it has room. With both sides below 70% and both readings carrying their window and reset time, the router compares their **pace**: how far each is ahead of an even spend of its window (percent used minus the share of the window already gone, to 0.1 point). The side further behind takes the work, and a tie goes to Codex, because Codex quota not used before its reset is lost. Without a pace on both sides it falls back to the percentages: shared work keeps the previous group's engine unless one side is lower by 10 points, and a read goes to Codex only when Codex is lower by 10 points.
- One side at 70% or more of its window is `tight`: the work goes to the other side.
- Codex near its limit (96% of the 5-hour or the weekly window), a limit reached, or a call refused for quota ⇒ **everything goes back to Claude**, in every mode, until a newer reading says otherwise.
- No `codex` on the machine ⇒ everything runs on Claude, exactly as before.
- Rulings (senior) never leave Claude.

## Daily cases

Each case shows what you type, the list the lead writes, and where the items run when Codex has room (Claude 25%, Codex 7% in this example).

### 1. Why does this bug happen?

```
/ktkit:lead find out why the export API returns 500 since yesterday's deploy
```

| # | Item | Action | Level · cell | Runs on |
|---|---|---|---|---|
| T1 | restate the symptom, its trigger, what "fixed" means | A04 | senior | lead |
| T2 | read `logs/api.log` around the first 500, list what precedes it | A25 | middle · `middle.find` | Codex `analyst` |
| T3 | list callers of the export handler and what they pass | A25 | middle · `middle.find` | Codex `analyst` |
| T4 | `git log` of `src/export` since the last release, with what each commit changed | A25 | middle · `middle.find` | Codex `analyst` |
| T5 | run the export tests | A10 | — | lead |
| T6 | compare T2–T5 and name the cause, with a falsifier | A05 | senior | lead |

T2–T4 run at the same time. The lead's context gets three short reports instead of the log, the call sites and the history. If you want the fix too, add "and fix it": the lead adds the change (A08) as a later group, with a five-slot brief whose `test` slot is the red test.

### 2. Review a module

```
/ktkit:lead review src/billing for places that round money before summing
```

| # | Item | Action | Runs on |
|---|---|---|---|
| T1 | decide what counts as "rounding before summing" here, with an example | A04 | lead |
| T2 | find every rounding call in `src/billing` with its line | A25 | Codex `analyst` or Claude |
| T3 | for each hit, read the surrounding function and report whether a sum follows | A25 | Codex `analyst` |
| T4 | judge each case and rank by risk | A22 | lead |

### 3. What changed between two versions?

```
/ktkit:lead what changed in auth between v2.3.0 and v2.4.1, and what could break callers
```

| # | Item | Action | Runs on |
|---|---|---|---|
| T1 | summarise the diff of `src/auth` between the tags, file by file, with lines | A25 | Codex `analyst` |
| T2 | list public functions of `src/auth` whose signature changed | A25 | Codex `analyst` |
| T3 | list callers of those functions outside `src/auth` | A25 | decided when its group is planned (next group, after T2) |
| T4 | decide what can break and how badly | A22 | lead |

### 4. A failing CI job

```
/ktkit:lead CI job "integration" fails on main since this morning, tell me why
```

The lead runs the job's command locally (A10) and saves the output to the run directory; reading a long output is an A25 item, so the lead does not keep thousands of lines in its context. Pulling the CI log from GitHub needs the forge (`needs: network`), so that item stays with the lead.

### 5. A mechanical change across files

```
/ktkit:lead rename the config key `exportTimeout` to `export_timeout_ms` everywhere and keep tests green
```

| # | Item | Action | Runs on |
|---|---|---|---|
| T1 | find every use of the key, with lines | A25 | Codex `analyst` |
| T2 | write the rule and the file list (a closed brief) | A07 | lead |
| T3 | apply the rename | A21 | Codex `bulk-edit` or Claude `junior` |
| T4 | run the tests | A10 | lead |

Nothing is committed: the lead reports the diff and you commit.

### 6. How does this work?

```
/ktkit:lead explain how a request reaches the database in this service, from the route to the query
```

One A25 item per layer (route, handler, service, repository) goes out in one group; the lead writes the explanation from their cited findings, opening the lines it quotes.

### When not to use it

- One fact ("where is `X` defined?") — ask directly; the list and the dispatch cost more than the answer.
- A requirement that needs a spec and a plan — use `/ktkit:chain`.
- One brief you already wrote — use `/ktkit:delegate`.
- Work in a live browser, a database console or anything behind an MCP server — the lead does it inline anyway.

## Per project: tier, share or off

Two mechanisms sit under `/ktkit:lead`: **tiering** (a level per item, each level on its own model and effort) and **sharing** (work both engines can do goes to Claude or Codex by quota). One key turns them on or off, for every repository on the machine or for one repository:

| `orchestrate` | Tiering | Sharing | The lead hook | Claude dispatches run on | Codex runs on |
|---|---|---|---|---|---|
| `tier` | on | on | on | the cell's pair (`/ktkit:config` shows the table) | the cell's pair |
| `share` | off | on | on | the session's `/model` and `/effort` (an agent of a project, the user or another plugin keeps its owner's model — a session model no alias names cannot be passed, and is let through only once the transcript shows it (RB83)) | its own `config.toml` |
| `off` (default, on install and on upgrade) | off | off | off | whatever a plain session does | nothing goes to Codex |

The lead itself always runs on the session's `/model` and `/effort`: no plugin can change the model of the session that runs it.

Without `--repo` the command sets the switch of this machine (every repository not pinned); with `--repo` it pins the repository you stand in, in `<repo>/.claude/claude/models.yml` (ktkit never commits it). `orchestrate --repo unset` removes the pin. `KTKIT_ORCHESTRATE=<mode>` in the environment wins over both, for one session.

**Machine A, repository A1 — save quota.** Orchestration is off until you turn it on. For this repository only:

```
/ktkit:config orchestrate tier --repo
```

Every prompt of several steps is listed, each item gets a level, reads and mechanical work go to cheaper cells or to Codex by pace.

**Machine B, repository B1 — no saving, the strongest models everywhere.**

```
/ktkit:config orchestrate share --repo
```

Then set the models the usual way: `/model fable` and `/effort high` in Claude Code, and `model` / `model_reasoning_effort` in Codex's `config.toml` (`gpt-6.2-sol`, `xhigh`). Every ktkit Claude subagent now runs on the session's pair (an agent of a project, the user or another plugin keeps its owner's model; `fable` has an alias, so nothing is lost here), every Codex call on Codex's own default; work is still shared between the two by quota, and the list has no levels.

**A repository where ktkit should not orchestrate at all.**

```
/ktkit:config orchestrate off --repo
```

A plain Claude session: no reminder on your prompts, no model or effort passed to any dispatch, nothing routed to Codex. `/ktkit:lead` typed by hand says orchestration is off and stops.

## Settings that change what it does

| What | How | Effect |
|---|---|---|
| engine mode | `/ktkit:config engine auto\|claude\|codex`, or `--engine` on one run | `claude` keeps everything on Claude; `codex` sends whatever Codex may do to Codex while it has room |
| profile | `/ktkit:config 1\|2`, or `--profile` | profile 2 runs every cell one notch lighter |
| no Codex for one run | `--no-codex` | same as `--engine claude` |
| orchestration | `/ktkit:config orchestrate tier\|share\|off`, `--repo` for one repository | see [Per project](#per-project-tier-share-or-off). Under `tier` and `share` every prompt you type (not a slash command; a short "go on" included) gets one short paragraph telling the model to run a prompt of two or more steps through `/ktkit:lead` and to answer a one-step question directly — guidance for the model, which decides whether the prompt has two or more steps |
| how `auto` weighs two sides | `/ktkit:config balance pace\|percent`, `--repo` for one repository | `pace` (default) gives work to the side further behind an even spend of its window; `percent` to the lower percent past a margin |
| fewer permission prompts | add `codex` to `sandbox.excludedCommands` in your own Claude Code settings | Codex has to run outside the Bash sandbox; ktkit never writes your settings |
| the lead's own model | `/model`, `/effort` | the plugin cannot change them; senior items run on whatever you set |

## Reading the result and the cost

Everything lives in the run directory:

| File | What |
|---|---|
| `prompt.md` | your task, verbatim |
| `todo.yml` | the list, with status and attempts |
| `route.jsonl` | every routing decision and why |
| `briefs/<id>.md` | what each handed-off item was told |
| `codex-<id>-a<n>.last` | a Codex item's answer |
| `cost.jsonl`, `cost.md` | quota readings at start and end, Codex calls, Claude subagents, and the lead's own requests |

`python3 <plugin>/scripts/lead.py matrix <run-dir>` prints the matrix again at any time.

## Troubleshooting

| You see | Meaning | Do |
|---|---|---|
| `PROBLEM T3: small: a dispatch costs more than it saves` | the item is marked small but could be handed off | the lead adds `mode: inline`, or marks it `large` if it reads a lot |
| every line says `engine: claude` | mode `claude`, no `codex` on PATH, or Codex near its limit — the `reason` says which | `/ktkit:config engine auto`; `codex` installed and logged in |
| `engine: hold` | Codex's quota could not be read; one item probes it first | nothing; the lead plans again after the probe |
| `outcome: claude` after `route.py run` | the Codex answer was refused (format, empty, blocked, quota) | nothing; the lead reruns that item once on Claude |
| `NO-CODEX-LINES` | the plan sent nothing to Codex | nothing; the Claude items run as usual |
