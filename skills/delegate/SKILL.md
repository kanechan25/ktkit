---
name: delegate
description: "Hand one closed brief to ktkit's router outside any chain run and bring the result back to this session. `/ktkit:delegate <brief-file> [--role worker|bulk-edit|resolver|translate|reviewer|critic]` makes a one-task run, lets `route.py plan` decide whether Claude or Codex does it from the engine mode and both quota readings, runs it on that engine with the cell's model and effort, checks the reply against the role's contract, and prints the outcome. Nothing is committed or pushed."
argument-hint: "<brief-file> [--role worker|bulk-edit|resolver|translate|reviewer|critic] [--level junior|middle|senior] [--tier R0|R1|R2] [--files <a,b>] [--engine claude|codex|auto] [--profile 1|2]"
user-invocable: true
allowed-tools: Bash, Read, Agent
---

# ktkit:delegate — one closed brief, routed like a chain task

A chain run routes each task of step 05 through `scripts/route.py`. This skill gives one brief the same treatment on its own: the person, or another skill, has a brief that is already closed — the chain's five brief slots for a worker (`/ktkit:help chain`), one question and its readable paths for a resolver — and wants it done by whichever engine should do it now.

With the engine mode `claude` (`auto` is the default since 8.1.0) the router keeps the task on Claude, so this is a labelled Agent dispatch on the task's cell. The mode comes from `--engine`, else the switch (`/ktkit:config engine`).

## Steps

1. **The brief must be closed.** `delegate.py prepare` refuses a worker or bulk-edit brief missing a slot (`MISSING-SLOT`, the same check as `route.py one`) and an empty one for any role: say what is missing and stop. Do not fill it in yourself; that is the brief's author's ruling.
2. **Make the run**:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/delegate.py" prepare --brief <brief-file> --role <role> \
       [--level <level>] [--tier <tier>] [--files <the brief's files>]
   ```
   It prints `<run-dir>` — `<repo>/.claude/claude/delegate/<stamp>-<slug>/`, holding the brief and a one-task `execution.yml` (task `D1`, group `g1`).
3. **Let the router decide**:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route.py" plan --base <run-dir> --group g1 [--engine <mode>] [--profile <p>] [--challenge]
   ```
   One JSON line: `engine`, `cell`, `profile`, `model`, `effort`, `argv` for Codex, `key`, `reason`. A `critic` brief is the A24 challenge, which runs only with `--challenge` — pass it, because delegating a critic is asking for one. ⛔ Never pick the engine yourself and never write a `codex exec` line by hand — `route.py` is the only source of one (references/models.md, "Routing").
4. **Run it on that engine**:
   - Before any call that may edit files, take the evidence the guard needs: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route.py" vcs --repo <root> --snapshot` (add `--remote <r> --branch <b>` to check pushes) — keep its JSON.
   - `engine: codex` — register the call first, under the plan row's `key` and `profile`:
     ```bash
     python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dispatch_log.py" --base <run-dir> --key <the row's key> --agent ktkit-<role> --agent-type ktkit-<role> \
         --engine codex --cell <the row's cell> --profile <the row's profile> --wave delegate --task D1 --attempt <the row's attempt> \
         --slot <role> --repo <root> --data "${CLAUDE_PLUGIN_DATA}" --payload-file <run-dir>/brief.md
     ```
     Compose the Codex brief from the plan's own row — cell, profile, attempt, role file and `-o` file come from it, never from you:
     ```bash
     python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route.py" one --decision --role <role> --brief <run-dir>/brief.md \
         --task D1 --base <run-dir> --out <run-dir>/codex-brief.md
     ```
     Run the `argv` the plan printed with that file on stdin, **outside the Bash sandbox** (Codex cannot start inside it), keeping its `--json` stream in the row's `stream` file and its stderr in `<run-dir>/codex-D1.err`. Then record it — `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/cost_log.py" codex --base <run-dir> --key <the row's key> --stream <the row's stream> --exit <status>` — and let the fallback rule on the whole result: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route.py" fallback --base <run-dir> --task D1 --attempt <n> --key <key> --exit <status> --role <role> --reply-file <the row's last> --stderr-file <run-dir>/codex-D1.err` (add `--no-diff` when a writing role changed nothing). It checks the reply against the role's contract itself. When it answers `claude`, run the same brief on Claude once, as below, registered under `<key>-claude` — that is not an escalation; when it answers `paused`, the worker stopped at a checkpoint: report it.
   - `engine: claude` — register with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dispatch_log.py" --base <run-dir> --key <D1-a<the row's attempt>, or the Codex key + `-claude` after a fallback> --agent <agent> --agent-type <agent> --cell <the row's cell> --profile <the row's profile> --wave delegate --task D1 --attempt 1 --slot <role> --repo <root> --data "${CLAUDE_PLUGIN_DATA}" --payload-file <run-dir>/brief.md`, make the printed `ktkit-cell:` line the first line of the prompt, pass what its `pass:` line says, and give the agent the brief and nothing else. `<agent>` is the plan row's `agent` (`general-purpose` when it names none).
   - `engine: hold` — the plan is waiting for a probe task; with one task there is none, so plan again with `--after-probe`.
   - `engine: skip`, `stop`, `wind-down` or `invalid` — nothing is dispatched: report the row's `reason` and stop.
5. **A worker's change** — when the brief edits files, run `route.py vcs --repo <root> --since <the snapshot's head> --started <the snapshot's at>` (with `--remote`, `--branch`, `--remote-sha` from the snapshot when pushes are checked) afterwards: `VIOLATION` (a commit or a push by the worker) is reported, never kept quietly. At tier R1 and above dispatch `ktkit:minimal-diff-guard` with the brief and the changed files on the `guard` cell's pair before reporting done.
6. **Report** in three lines: the engine and why (`reason`), the reply verdict line, and the run directory. `cost_log.py render --base <run-dir>` writes the cost page; say where it is.

⛔ No commit, no push, no branch — whatever engine ran it. The brief is never rewritten on the way: the router and the role contract go around it, not into it.

## Arguments

| Argument | Default | Meaning |
| -------- | ------- | ------- |
| `<brief-file>` | — | The closed brief, used unchanged. |
| `--role` | `worker` | The role contract it runs under: `worker`, `bulk-edit`, `resolver`, `translate`, `reviewer`, `critic`. It decides the action code the router classifies. |
| `--level` | `junior` | The task's level, which names its cell (`junior`, `middle.write`, `senior`). `senior` always stays on Claude. |
| `--tier` | `R1` | How much review it earns; a `junior` task is at least `R1` (R3). |
| `--files` | — | The brief's files, comma-separated, so the router can order work and the guard can check the diff. |
| `--engine` | the switch | `claude`, `codex` or `auto` for this one call. |
| `--profile` | the switch | `1` or `2` for this one call. |
