---
name: lead
description: "Run a task typed in the chat the way a lead runs a team: list what has to be done before doing any of it, give each item a level (senior, middle, junior), keep the rulings, and hand the reading, searching and mechanical work to subagents on the right model and effort or to Codex, which runs on its own quota. `/ktkit:lead <task>` writes the list to a todo.yml that `route.py plan` reads, shows the item x level x engine matrix once, runs each group (Codex lines in one `route.py run` command, Claude lines as labelled Agent calls, in the same turn), checks what comes back, and reports with the lead's own token count. Use for any prompt with two or more things to do or a lot to read -- 'find out why X happens', 'review this module', 'what changed between A and B', 'compare these two configs'. Follows `/ktkit:config orchestrate`: `tier` with levels, `share` without (every dispatch on the session's or Codex's own pair), `off` not at all."
argument-hint: "<the task, as you would type it> [--engine claude|codex|auto] [--profile 1|2] [--no-codex]"
user-invocable: true
allowed-tools: Bash, Read, Write, Edit, Grep, Glob, Agent
---

# ktkit:lead — a todo list, a level per item, and the right engine for each

You are the lead. You keep what only you can do — understanding the request, every ruling, talking to the user — and you hand off what reads a lot and returns little. The rule behind it is measured: every request you make re-sends your whole context — 294,034 tokens on average over 14 real sessions — so an item you work through with ten tool calls costs ten such requests, while a handed-off item costs you one or two plus the subagent's own, smaller context, or Codex's quota (`references/models.md`, "One command for steps 3–6"). Writing the list is a few hundred tokens of output.

The arguments are the task, verbatim. `--engine` and `--profile` go on every `route.py plan` of this run (`route.py run` takes both from the plan); `--no-codex` is `--engine claude`. No task ⇒ print `/ktkit:help lead` and stop.

## Step 1 — the run directory

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lead.py" init --repo <repo root> --task "<the task, verbatim>"
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/cost_log.py" readings --base <run-dir> --boundary start
```

The first prints the orchestration mode in force, then `<run-dir>` on the last line (`<repo>/.claude/claude/lead/<stamp>-<slug>/`, with `briefs/`); a long task goes in a file and `--task-file <file>`. The second records both quota readings before any work.

The mode (`/ktkit:config orchestrate`, 8.2.0) shapes the run:

| Mode | The list | Dispatches |
|---|---|---|
| `tier` | every item gets a level (below) | each on its cell's model and effort; Codex on its cell's |
| `share` | **no level** on any item — the router reads none | every Claude dispatch on the session's own `/model` and `/effort` (follow the `pass:` line; an owner's agent keeps its model), every Codex call on Codex's `config.toml`; the routing between them is the same; a task stops after its third failure on any profile |
| `off` | — | `init` exits 3 with `ORCHESTRATE-OFF`: print that line and stop; the prompt is answered as in a plain session |

## Step 2 — the list, before any work

Write `<run-dir>/todo.yml` from the request and what this conversation already knows. **Do not read code to write the list.** When the scope cannot be known without reading, the first item is the reading — an A25 synthesis, which can leave Claude.

One item per thing to do, in `execution.yml`'s shape (the comment at the top of the file lists the values). Item ids are letters, digits, `.`, `_`, `-`, at most 40 characters:

```yaml
T1:
  what: Restate symptom A, its trigger and what "fixed" means
  action: A04
  level: senior
  needs: conversation
  size: small
  parallel_group: g0
  mode: inline
  status: todo
  attempts: []
T2:
  what: Read logs/api.log around the first 500 and list what precedes it
  action: A25
  needs: files
  files: logs/api.log
  size: large
  parallel_group: g1
  status: todo
  attempts: []
```

**Action** — the unit the router classifies (`references/models.md`, "Actions"). The ones a chat task uses most:

| The item | Action | Level | Who |
|---|---|---|---|
| understand the request, choose a reading, decide scope | A04 | senior | you, inline |
| name a root cause, pick a design, rule on anything | A05 / A06 / A22 | senior | you, inline |
| write a brief for another item | A07 | senior | you, inline |
| find **one** fact, `path:line` back | A02 | (from the action) | router — `small` ⇒ `mode: inline` |
| read logs, command output, git history or many files and report what they show — every list of places ("every caller of X") included — with citations | A25 | (from the action) | router; Codex runs it as `analyst` |
| a survey whose answer fits one verdict and at most five cited bullets | A03 + `needs: files` | (from the action) | router; Codex runs it as `resolver` |
| change code from a closed five-slot brief (its red test in the brief's `test` slot) | A08 | junior or middle | router |
| a mechanical edit across files by one rule | A21 | junior or middle | router |
| run tests, build, lint | A10 | — | you run the command; long output ⇒ an A25 item reads it |
| a live probe, an MCP server, git refs, the forge | A20 / A16 / A17 | — | you, inline |

**Level** (`tier` only; under `share` skip this paragraph and write no `level`) — three questions, in order (`references/models.md`, "Levels"): will the next step take the result as a premise without checking it? ⇒ `senior`. Would two people given this input produce different results? ⇒ at least `middle`. Does a test, build, guard or script catch a mistake before it leaves the step? ⇒ `junior`. **Torn between two levels, take the higher.** High impact on neighbouring features is the first question answering yes. A lookup, survey or synthesis (A02, A03, A25) takes its cell from the action: give it no `level`; a harder read is A25, not a higher level. Never write `cell:` — the router derives it.

**Size** — `large` when the item will read several files, a long log or a long command output; `small` otherwise. A `small` item the router could hand off says `mode: inline`: a dispatch costs a spawn and a brief, more than a short read in your context.

**Needs** — one or more of `files`, `conversation`, `mcp`, `git`, `network`, or `none` alone. Reading local history (`git log`, `git show`, `git blame`) is `files`; `git` means changing refs or anything that writes. Anything but `files` and `none` stays with you: the class is `pin`, or say `mode: inline`.

**Writers** (A08, A13, A21) carry `files`, and under `tier` a `level`. A red test goes in its A08's `test` slot; a separate A09 needs `pairs_with: <the A08>`.

**Groups** — items that can run at the same time share a `parallel_group`; groups run in file order, and a group starts only when every item of the groups before it is `done` or `dropped`. `after: T3` names an item of an earlier group. Items that only read are independent: put them in one group so Codex and Claude run them side by side.

Then:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lead.py" check <run-dir>
```

Every `PROBLEM` line is fixed in the file and `check` runs again, until `OK`. Never work around a rule it holds. `ORCHESTRATE-OFF` (exit 3) means orchestration was turned off since `init`: print that line and stop. A plan made before the mode changed is refused by `route.py run` and `route.py one --decision` (`MODE-CHANGED`): plan the group again. `route.py run` answers `not-run` when the switch is seen before the registration, and `claude` when it is seen after it: that item reruns on Claude under `<its key>-claude`, like any fallback, and is recorded before the group is planned again.

## Step 3 — the matrix, once

Plan every group once, then print the matrix as it is:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route.py" plan --base <run-dir> --group <g> --tasks <run-dir>/todo.yml \
    --repo <repo root> --data "${CLAUDE_PLUGIN_DATA}" [--engine <mode>] [--profile <p>]
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lead.py" matrix <run-dir>
```

(the first once per group, in one Bash call). This is a preview: each group is planned again right before it runs, with the quota read again. ⛔ Never pick an engine yourself.

## Step 4 — each group, in order

1. **Plan the group again** (the same `route.py plan` command) — this plan is the one that runs.
2. **Probe first.** A line with `"probe": true` is Codex's probe (its quota could not be read); the other lines say `hold`. Write the probe's brief, run it alone with `route.py run … --only <its id>` (below), record its attempt (step 5), then plan the group again with `--after-probe` and continue with that plan.
3. **Act on each line**:
   - `inline`, `script`, `session`, or `claude` on an item you hold (`mode: inline`, a ruling, `needs` you alone have) — do it yourself, now. For `script` (A10): run the command, keep its exit status, write long output to `<run-dir>/<id>.out`; an output too long to read is a new A25 item.
   - `done` — finished on an earlier attempt or by its status: nothing to run.
   - `codex` — write the item's brief to `<run-dir>/briefs/<id>.md` (below).
   - `claude` on an item that can be handed off — register it and dispatch it as an Agent call on its cell: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dispatch_log.py" --base <run-dir> --cell <the line's cell> --profile <the line's profile> --agent <agent> --agent-type <agent> --key <id>-a<the line's attempt>-claude --task <id> --attempt <n> --wave <g> --repo <repo root> --data "${CLAUDE_PLUGIN_DATA}" --payload-file <brief>`; the printed `ktkit-cell:` line opens the prompt, and the Agent call carries what the `pass:` line says. `<agent>` is the line's `agent` (`general-purpose` when it names none).
   - `skip`, `stop`, `wind-down`, `invalid` — nothing runs: tell the user the line's `reason`; `invalid` means fix the item and plan again. A `wind-down` whose reason names `quota-handoff` means this session crossed its own threshold: start nothing more and follow the pause procedure.
4. **Run the group in one turn**: start the Codex lines with one command, outside the Bash sandbox and in the background, and make the Claude Agent calls in the same turn — except a line whose `after` names an item not yet accepted (its attempt recorded `pass`, or `status: done`): it waits, on either engine, and `route.py run` answers `not-run` for such a Codex line until you record it.
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route.py" run --base <run-dir> --group <g> --briefs <run-dir>/briefs \
       --tasks <run-dir>/todo.yml --repo <repo root> --data "${CLAUDE_PLUGIN_DATA}" [--remote origin --branch <branch>]
   ```
   Add `--remote` and `--branch` when the repository has a remote, so a writer's push is checked. One JSON line per Codex item, by `outcome`:
   - `stands` — the reply in `reply` is the result. For a writer, run the item's `verify` command yourself before you call it passed.
   - `failed` / `blocked` — a writer said its verify failed, or its brief lacked something: record `gate-fail` (or complete the brief) and plan again.
   - `claude` — dispatch the item once on Claude as above, with the verdict's `claude_cell` and `claude_agent`, under the key `<its key>-claude`. Not an escalation.
   - `violation` — the worker committed or pushed: tell the user, never keep it.
   - `paused` — record the attempt with `verdict: paused`, plan again; the new attempt's brief adds the reply's `next:` line.
   - `not-run` — by its `reason`: no brief ⇒ write it and run again with `--only <id>`; `MISSING-SLOT` ⇒ complete the brief, the same; `dispatch_log.py refused the registration` (`DUPLICATE-KEY`) ⇒ that attempt was registered before: record it and plan again for a new attempt; past the batch of 6 or a quota refusal ⇒ plan the group again (the rest goes where the new plan says); waiting for an item ⇒ run again with `--only <id>` once that item stands.
   - `already-run` — the key has a verdict: record the attempt and plan again.
5. **Record** each item in `todo.yml`: `status: done` (or `dropped` with `why:`) and an attempt line `- {n: <n>, cell: <cell>, profile: <p>, verdict: pass, engine: <engine>}` under `attempts:` (`attempts: []` becomes a list). A writer whose verify failed gets `verdict: gate-fail`; under `tier` two failures on one cell raise it on the next plan, under `share` the third failure stops it (`stop`) and the next step is yours.

## Briefs — closed, or not handed off

A brief carries everything the item needs and nothing from this conversation it does not need. If it would need half the conversation, the item is `needs: conversation` and stays with you.

| Action | The brief |
|---|---|
| A02 | one question; the paths it may read; "answer in the three-line format of `agents/escalation-resolver.md`" |
| A03 | the subsystem, the paths in scope, the one question; the answer is one verdict and at most five cited bullets |
| A25 | the paths or read-only commands, the question, the window (a time range, a commit range), "report findings, never a cause or a fix". For a Claude dispatch also paste the reply format of `codex/skills/ktkit-analyst/SKILL.md`, and check the reply with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route.py" check --role analyst < <reply file>`: not `OK`, or `BLOCKED`, ⇒ the item is not done — add what was missing and dispatch it once more, or do it inline |
| A08 | the five slots (`files`, `interfaces`, `acceptance`, `test`, `verify`) — `route.py` refuses a worker brief missing one |
| A21 | the file list, the transformation `rule`, the `verify` command (`codex/skills/ktkit-bulk-edit/SKILL.md`) |

## What comes back

- A finding is not a ruling. Before a reply decides anything, open the `path:line` (or rerun the command) it rests on. A finding whose citation does not say what it claims is dropped and said so.
- **Evidence floor for a cause.** Before an A05 ruling names a root cause, read yourself every cited line of every finding the cause rests on — not a sample. Name in the report which lines you read.
- A reply that cannot be used (wrong format, empty, `BLOCKED`) already went back to Claude through `route.py run`'s verdict; never repair it by guessing.
- New work found on the way is a new item appended to `todo.yml` (a new group), `check`ed and planned like the rest — never done silently.

## Step 6 — close

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/cost_log.py" readings --base <run-dir> --boundary end --lead
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/cost_log.py" render --base <run-dir>
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lead.py" matrix <run-dir>
```

The report answers the user's question first. After it: the final matrix (its "Ran on" column says what really ran), how many items went to Codex, to Claude subagents and stayed with you, both quota readings at start and end, the lead's own requests and tokens (`cost.md`, "The lead's own requests"; `LEAD-SKIP` means the transcript was not found and there is no lead number), and `<run-dir>`. The lead count starts at the run directory's first file, so the request that created it is not in it.

⛔ No commit, no push, no branch — the run hands work out, it never publishes it. Nothing here changes your own model or effort: only `/model` and `/effort` do, so a senior item runs on the session's pair — and under `share`, so does every ktkit Claude dispatch (an owner's agent keeps its model, R18; a session model no alias names cannot be passed, so a ktkit agent whose file declares a model other than `inherit` then runs that model — let through only once the transcript shows the session on that model, RB83).
