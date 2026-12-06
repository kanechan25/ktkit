---
name: feat-req-plan
description: "Use after /ktkit:feat-req-specs has written an approved spec, to turn it into plan.md and tasks.md before any code is written. Runs STEP 5.85→6.5 only: preflight, pin the feature directory, the runbook fork, /speckit-plan + /speckit-tasks, then /speckit-analyze across spec × plan × tasks. Writes no code. Hand off to /ktkit:feat-req-execute."
argument-hint: "[<approved spec.md>] — usually run by /ktkit:chain --nr as step 04 [--dispatch]"
---

# Feat-Req Plan Workflow (STEP 5.85→6.5 only)


> ⛔ **Not an entry point.** `/ktkit:chain` runs this as phase 04 of the NR and CR lane, and the chain is what carries the ledger between phases — the questions this workflow would otherwise re-derive were already settled upstream, and they are settled in a file rather than in a conversation this skill cannot see.
>
> Running it directly still works and still produces the same artifacts at the same paths. What it does not get is the ledger, the budget gate at each boundary, the deviation record, or step 07's convergence check — so a direct run answers questions twice and closes no loop.
>
> ```
> /ktkit:chain <file> --nr
> ```
>
> This banner is the whole of the deprecation for now. The skill is removed as a user-facing entry point in a later release; nothing is being taken away today.

## The core in a dispatch — `--dispatch` (off by default)

Typed, this skill's core runs here, in the lead. At the start run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" doctor --repo <root> --data "${CLAUDE_PLUGIN_DATA}"` once and show its `lead model` / `lead effort` lines when they say `SKEW`: the session is not on this core's cell, `senior`, and only `/model` and `/effort` change that. With `--dispatch`, the core runs instead in one `general-purpose` subagent on the cell `senior` — the lead parses the input, writes the brief, dispatches with the `pass:` line of `models.py resolve --cell senior --agent-type general-purpose`, and reads back only the artifact path and gate block the core reports — exactly as references/models.md, "Running a typed skill's core in a dispatch", says. Inside a `/ktkit:chain` run `--dispatch` is ignored: the chain already runs this skill as a phase subagent.

## Purpose

Turn an approved spec into **how** it will be built — `plan.md` and `tasks.md` in the feature directory — and check the three artifacts against each other before anybody writes code. Planning is senior work (a ruling the next step treats as fact), implementing a task from its brief is not, so the two live in two skills: this one plans, `/ktkit:feat-req-execute` implements. One run creates the plan once, here.

**Prerequisite**: A spec file exists under `.claude/claude/specs/` — nested in a mirrored sub-folder (`.claude/claude/specs/<rel-dir>/<base>/spec.md`) — and has been reviewed/approved. Search recursively (`.claude/claude/specs/**/spec.md`); do NOT assume a flat folder or a `feat-` prefix.

**Writes no code.** Nothing here edits a file outside the feature directory.

## Gate mode — no approval stop waits for the user

Every approval stop below is settled through `/ktkit:self-decide`, in every mode: a `/ktkit:chain` run (`<run-dir>/gates` says `auto`, the only mode since 7.0.0 — an older run's `confirm` reads as `auto`) and a direct run alike. Wherever a step below says STOP and present to the user, require explicit approval, or wait until confirmed, this section wins: the step's recommendation is the proposal, attack it against its strongest alternative, rule, and continue.

| Run | Where the ruling is written |
| --- | --------------------------- |
| under `/ktkit:chain` (`<run-dir>/gates` present) | under *Auto-accepted gates* in `<run-dir>/steps/04-plan.md` |
| a direct run (no `<run-dir>`) | in the plan summary, under *Rulings* |

⛔ Do not ask and do not wait.

The approval stops are the STEP 5.95 runbook fork (its proposal is option 1: exit and name the runbook — this skill still never reads it), the STEP 6 plan gate, and a `/speckit-analyze` CRITICAL or HIGH finding. ⛔ Nothing else changes: a preflight failure and a legacy spec stop in every mode, because there is nothing to rule on.

## 🌐 LANGUAGE GATE (Vietnamese for clarifications & assumptions)

Whenever this workflow — or any `speckit-*` skill it calls — produces **open questions, assumptions, cross-artifact inconsistencies, severity findings or recommendations**:

- **Write in Vietnamese**: every question, assumption label, rationale, severity description (CRITICAL/HIGH/MEDIUM/LOW) and recommendation shown to the user.
- **Keep in English**: file paths, function/symbol/class names, flags, API names, original error messages, code snippets, test names, and technical terms with no settled translation (e.g. "race condition", "TDD", "idempotent", "side effect").
- Applies **in reasoning as well as in the final output** shown to the user.
- Plan and task file content follows the template it came from — never translate headers or keywords.

Why: the reviewer reads in Vietnamese, so prose in Vietnamese removes friction while the identifiers stay exact.

---

## Pipeline

### STEP 5.85 — PREFLIGHT (runs before anything is spent)
> Goal: fail in one second rather than at STEP 6, after the plan has already been paid for

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/preflight.py" \
  --groups artifacts,read,speckit,mcp \
  --repo "$(git rev-parse --show-toplevel 2>/dev/null || pwd)" \
  --inputs "<the approved spec file>"
```

There is no flag that drops `speckit` from `--groups`. spec-kit is a prerequisite of this plugin, not a mode: `hooks/prereq-gate.py` refuses to start this skill without it, and this group is the in-run proof of the same fact.

⛔ **A missing half stops the run.** Never write the plan some other way on your own. Degrading silently ships something other than what was asked for, under the same name.

**Exit 1 → STOP here.** Print what is missing and how to fix it:

```
⛔ /ktkit:feat-req-plan — stopped before STEP 5.9

  ✗ .specify/ is not in this repository

  spec-kit is a prerequisite of ktkit, not a mode:

    specify init --here --force --non-interactive --integration claude
    rm -rf .claude/skills/speckit-*

  Nothing ran. No file written.
```

The `read` group is what stops the classic failure: a spec path that is wrong by one character, discovered only after `/speckit-plan` has run.

The `artifacts` group creates `<repo-root>/.claude/claude/{prompts,analyze,specs,pipeline,implemented,compacts}` when the repository does not have them. That layout is a rule of this plugin, not a discovery: never probe for an alternative, never ask, and never write outside `<repo-root>/.claude/`.

---

### STEP 5.9 — RESOLVE THE FEATURE DIR (do this before anything else)
> Goal: every speckit skill in this workflow reads and writes one directory — resolve it once, here

Locate the approved spec, then classify its layout. **This decides whether the rest of the pipeline can run at all.**

| Spec path shape | Layout | `FEATURE_DIR` |
|---|---|---|
| `.claude/claude/specs/<rel-dir>/<base>/spec.md` | **current** | `.claude/claude/specs/<rel-dir>/<base>` |
| `.claude/claude/specs/<rel-dir>/<name>.spec.md` | **legacy (pre-folder)** | none — see below |

Detection is exact: `basename == "spec.md"` ⇒ current layout, `<base>` is the parent folder's name. Anything else matching `*.spec.md` is legacy. (Legacy files always carry a `feat-` / `bug-` prefix, so they can never be a bare `spec.md`.)

**Legacy spec → STOP.** A legacy spec has no folder to hold `plan.md` / `tasks.md`, so `/speckit-plan`, `/speckit-tasks` and `/speckit-analyze` have nowhere to write. Report:

```
Spec đang ở layout cũ: <path>
Nhánh speckit (STEP 6 / 6.5) cần FEATURE_DIR nên không chạy được.
Cách tiếp: (1) viết lại spec theo layout mới qua /ktkit:feat-req-specs · (2) tự chuyển tay rồi chạy lại
```

Do **not** move, rename, or convert the file yourself — legacy specs are left untouched by design.

**Current layout → pin the feature directory.** ⛔ This is the step, not a detail of the next one:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/speckit_pin.py" \
  --dir ".claude/claude/specs/<rel-dir>/<base>" \
  --repo "$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
```

Read the reported `<old> -> <new>` out loud in the summary. `<old>` naming a different feature is the normal case, not an anomaly: `.specify/feature.json` is one mutable pointer for the whole repository, written by whichever run touched it last.

⛔ **`export` is not an alternative here.** Shell state does not cross a tool-call boundary, and every speckit script below runs in a shell the *skill* opens, later, clean. `SPECIFY_FEATURE_DIRECTORY` is first in spec-kit's resolution order and so reads like the fix, but it is unset by the time the script looks — and resolution falls through to the pin. An unpinned run does not fail loudly: it resolves the stale pointer, writes into **another feature's directory**, and reports success.

For a speckit script you invoke yourself, put the variables **inline on that command line**:

```bash
SPECIFY_FEATURE_DIRECTORY=".claude/claude/specs/<rel-dir>/<base>" \
SPECIFY_FEATURE="$(date +%Y%m%d-%H%M%S)-<slug>" \
  bash .specify/scripts/bash/check-prerequisites.sh --json --paths-only
```

`SPECIFY_FEATURE` exists solely to clear the branch-name gate. It does **not** touch git and does **not** rename any branch. Its value is throwaway; the feature directory is stable because it is pinned on disk. `<slug>` is mandatory — a bare `YYYYMMDD-HHMMSS` is rejected.

> **`$SPECIFY_FEATURE_DIRECTORY` below is a label for the resolved path, not a live variable.** Substitute the actual path — `.claude/claude/specs/<rel-dir>/<base>` — every time you read, write or `cd` anywhere. A command that leaves the `$` in it resolves to an empty prefix, which turns `$SPECIFY_FEATURE_DIRECTORY/spec.md` into `/spec.md` at the filesystem root.

---

### STEP 5.95 — RUNBOOK FORK (does this repository have its own execution runbook?)
> Goal: never plan plain speckit, silently, in a repository that already has a bespoke runbook

**Detect with one command, and do NOT parse the contents**:

```bash
cat "$SPECIFY_FEATURE_DIRECTORY/runbook.ref" 2>/dev/null   # one runbook path per line, repo-root-relative
```

- **No such file** → `MODE=generic`. Continue to STEP 6. This is the **default** for every repository without a provider.
- **File present** → the repository has its own runbook. Under `/ktkit:chain` there is nothing to rule on: the chain hands over at a runbook, so stop here, write no plan, and report `runbook: <path>` — the chain's one verdict. Run directly, rule on it — see *Gate mode*; the proposal is option 1:

```
Feature dir này đã có execution runbook: <path>
/ktkit:feat-req-plan là SDD generic (speckit) — KHÔNG hiểu convention riêng của runbook đó.
  (1) Thi hành theo runbook  → thoát skill này, mở <path> và làm theo.
  (2) Tiếp tục speckit thuần → plan.md + tasks.md.
```

**Hard boundary — this skill does NOT** read or parse the runbook's contents, run any command taken from it, or call the skill that produced it. The convention a repository uses to register its runbook is described in `/ktkit:feat-req-execute`'s appendix.

---

### STEP 6 — PLAN (call skill `/speckit-plan`, then `/speckit-tasks`)
> Goal: HOW to build it — architecture, stack, data flow — and the ordered task list

STEP 5.85 proved speckit is present -- it is a prerequisite of this plugin -- so there is no second path to choose between.

> ⚠️ **SPECKIT GUARD** — **is the pin from STEP 5.9 still on this feature?**
>
> Every skill in this branch is script-backed — `/speckit-plan` runs `setup-plan.sh`, `/speckit-tasks` runs `setup-tasks.sh`, `/speckit-analyze` runs `check-prerequisites.sh` — and they do not behave the same, so verify rather than assume:
>
> | Script | Feature directory | Branch-name gate |
> |---|---|---|
> | `setup-plan.sh`, `setup-tasks.sh` | the pin | **skipped** when the pin matches |
> | `check-prerequisites.sh` | the pin | enforced always — needs inline `SPECIFY_FEATURE` |
>
> So **`.specify/` existing is a false green**, and so is "STEP 5.9 ran": another session, or a `/speckit-specify` call in between, can have moved the pin since. Verify — it writes nothing:
> ```bash
> python3 "${CLAUDE_PLUGIN_ROOT}/scripts/speckit_pin.py" --verify \
>   --dir ".claude/claude/specs/<rel-dir>/<base>" \
>   --repo "$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
> ```
> - Exit 1 (pin points elsewhere) → repin (drop `--verify`) before any speckit call. Calling `/speckit-plan` on a wrong pin does not fail: it writes into that other feature's directory.
> - Exit 0 → proceed.
>
> ⛔ **`setup-plan.sh` copies the plan template over `plan.md` unconditionally** — no prompt, no backup, whatever was there. When `plan.md` already exists and is not a bare template (a plan written by hand, or by a previous run of this workflow), copy it aside first and say where:
> ```bash
> cp "<feature-dir>/plan.md" "<feature-dir>/plan.pre-speckit.md"
> ```
> Then decide deliberately: let speckit regenerate and merge back, or skip `/speckit-plan` for this run and write the plan yourself. Either is fine; losing the file is not.
>
> If a check still fails, do NOT write the plan by hand while still calling it a speckit run. Writing it by hand is allowed; saying nothing about it is not.

⛔ That hand-written path is an exception for one run whose `plan.md` must not be overwritten -- not a mode, and never a way past a missing speckit. When you take it, write `$SPECIFY_FEATURE_DIRECTORY/plan.md` and `.../tasks.md` yourself with the contents listed below -- the same sections, the same headings -- then continue to STEP 6.5, whose cross-artifact check is a comparison you can perform directly, and say so in the summary.

- Read `$SPECIFY_FEATURE_DIRECTORY/spec.md` to understand feature scope, architecture decision, and integration points
- Generate plan following the WHAT-WHY-HOW framework

```
/speckit-plan
```

Writes **`$SPECIFY_FEATURE_DIRECTORY/plan.md`** — beside the spec, inside the feature dir. It contains:
- Chosen architecture (from spec's architecture decision)
- Data models / API endpoints / data flow
- Surgical Change Map (exact symbols, file:line, change, side effects)
- Risk Level (LOW/MEDIUM/HIGH/CRITICAL from GitNexus blast radius)
- File-level changes (which files to create/modify)

Then run `/speckit-tasks` to produce **`$SPECIFY_FEATURE_DIRECTORY/tasks.md`** — STEP 6.5 cannot run without it, and `/ktkit:feat-req-execute` refuses to start without it.

**PLAN GATE**: Do NOT proceed to STEP 6.5 until the plan is ruled on through `/ktkit:self-decide` — see *Gate mode*. If Risk Level is HIGH/CRITICAL → the bar is decisive evidence and the reversible order of work first. Print the plan and the ruling; do not wait for a reply.

---

### STEP 6.5 — ANALYZE (call skill `/speckit-analyze`)
> Goal: catch cross-artifact gaps before implementation starts

**Pin first** — `/speckit-analyze` resolves its directory from the same shared pointer: run `speckit_pin.py --verify` (STEP 6's guard) again right before it; exit 1 ⇒ repin first.

**Precondition** — all three files must exist in `$SPECIFY_FEATURE_DIRECTORY`: `spec.md`, `plan.md`, `tasks.md`. `/speckit-analyze` runs `check-prerequisites.sh --json --require-tasks --include-tasks` and aborts otherwise; it is a cross-artifact comparison and has nothing to compare without all three. If `tasks.md` is missing, run `/speckit-tasks` first (STEP 6) — do not skip this step.

Invoke `/speckit-analyze` to validate consistency across spec × plan × tasks:
- Requirements with no tasks → coverage gap
- Tasks with no mapped requirement → scope creep risk
- Acceptance criteria not measurable → testability issue
- Constitution violations → always CRITICAL

Action by severity:
- **CRITICAL** → must be resolved before hand-off: fix the artifact, or rule through `/ktkit:self-decide` that the finding is wrong, with evidence. Record the ruling.
- **HIGH** → settle through `/ktkit:self-decide`, record the ruling, and proceed — see *Gate mode*.
- **MEDIUM / LOW** → Proceed, and write each one to `$SPECIFY_FEATURE_DIRECTORY/analyze-findings.md` — one row per finding: id, severity, what, `path:line` — so `/ktkit:feat-req-execute` reads that file into its report instead of a summary nobody kept.

Anything the plan or the analysis reveals that contradicts the spec is a deviation, not an edit: record it at once with `deviation.py add --base <run-dir, or the feature dir run directly> --repo <root> --source "spec §…" --said "<the spec>" --did "<what the plan does>" --why "<why>" --evidence <the feature dir, relative to the repository root>/plan.md:<line> [--contract]` — `--contract` when it changes a promise (an acceptance criterion, an API shape, a dropped requirement), which makes it step 06's gate rather than a note. It is the same ledger step 06 syncs back and the execute report renders. ⛔ Do not edit the spec here.

---

## Output

Under `/ktkit:chain`, write `<run-dir>/steps/04-plan.md`: the pin line, the runbook fork's result, whether `plan.md` was backed up or written by hand, the plan gate's ruling, every CRITICAL and HIGH finding with its ruling, and the MEDIUM/LOW count. A direct run prints the same summary, with its rulings under *Rulings*. Do NOT print `plan.md` or `tasks.md` in full.

Then hand off:

> "Plan xong: `$SPECIFY_FEATURE_DIRECTORY/plan.md` + `tasks.md`. Bước sau: `/ktkit:feat-req-execute`."
