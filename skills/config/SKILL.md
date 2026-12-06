---
name: config
description: "Show or flip ktkit's model profile — which model and effort each cell of work runs on. `/ktkit:config` shows the profile in force, where it comes from, the cell table, the quota windows and anything that would make a call run on another model; `/ktkit:config 1|2` flips it for every repository and every session; `--repo` pins this repository instead; `--repo unset` removes the pin. A hook does the writing before this skill loads."
argument-hint: "[1 | 2] [--repo] | --repo unset | engine <claude|codex|auto> [--repo] | engine --repo unset | selftest"
user-invocable: true
allowed-tools: Bash
effort: low
---

# ktkit:config — the model profile, in one place

ktkit names a **cell** for every kind of work and `scripts/models.py` turns it into one model and one effort (`references/models.md`). Two profiles: `1` is the full-strength column, `2` one notch below. This skill shows which one is in force and flips it.

## What to do

The repository root is `git rev-parse --show-toplevel` from the working directory. Run the command for the invocation, print its output **verbatim**, and stop.

| Invocation | What to run |
| ---------- | ----------- |
| `/ktkit:config` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" show --repo <root> --data "${CLAUDE_PLUGIN_DATA}"`, then `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" doctor --repo <root> --data "${CLAUDE_PLUGIN_DATA}"`, then `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/quota.py" --json` — print the first two verbatim and, from the third, one line per active window: its kind and percent. Only when `show` reports an engine mode other than `claude`, replace the third with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route.py" show --repo <root> --data "${CLAUDE_PLUGIN_DATA}"`, verbatim (both quota readings, Claude's and Codex's, with their states) |
| `/ktkit:config 1` or `2` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" set <1\|2> --repo <root> --data "${CLAUDE_PLUGIN_DATA}"` |
| `/ktkit:config 1 --repo` or `2 --repo` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" set <1\|2> --repo-scope --repo <root>` |
| `/ktkit:config --repo unset` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" unset --repo-scope --repo <root>` |
| `/ktkit:config engine <claude\|codex\|auto>` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" engine <mode> --repo <root> --data "${CLAUDE_PLUGIN_DATA}"` |
| `/ktkit:config engine <mode> --repo` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" engine <mode> --repo-scope --repo <root>` |
| `/ktkit:config engine --repo unset` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" engine unset --repo-scope --repo <root>` |
| `/ktkit:config selftest` | § Self-test below |

⛔ **When the hook already applied this invocation, do not run the `set` or `unset` command again.** The hook on a typed command writes the switch before this skill loads and hands over a block `[ktkit] profile switch applied by the hook for prompt <id>`. It counts only when it is attached to the prompt that typed this very `/ktkit:config` — the last such block, after the last user line, naming the same value and scope. A block from an earlier `/ktkit:config` in the conversation is not evidence. Applied ⇒ print the table it handed over and stop. Not applied, or unsure ⇒ run the command: writing the same value again moves only the switch's `rev`, which no session reacts to, while skipping a write the hook never made leaves the switch where it was.

When `doctor` prints `SKEW` on `lead effort` or `lead model`, add the two lines that fix the session itself, because no plugin can change the model of the session that is running it: `/model <alias>` and `/effort <level>`, with the `senior` pair of the table.

## Self-test — does each cell really run on its pair

On request only, never as part of a run: it costs one dispatch per Claude cell, about 50,000 tokens each. With `<dir>` = `<root>/.claude/claude/config-selftest/<YYYYmmdd-HHMMSS>`, for each of `senior`, `middle.write`, `middle.find`, `junior`, `junior.find`, `guard`:

1. Write the prompt `Use no tool. Reply OK.` to `<dir>/<cell>.prompt` and run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dispatch_log.py" --base <dir> --agent general-purpose --agent-type general-purpose --wave selftest --cell <cell> --repo <root> --data "${CLAUDE_PLUGIN_DATA}" --task selftest --attempt 1 --slot selftest --payload-file <dir>/<cell>.prompt` — the same command and the same `pass:` line every run uses, so the test exercises the real path.
2. Dispatch `general-purpose` with exactly the fields the printed `pass:` line names, and a prompt whose first line is the printed `ktkit-cell:` line, followed by the prompt file's text.

Dispatch the six in one message. When all have returned, run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/cost_log.py" render --base <dir>` and print its "Per cell" table. Each row carries the pair the dispatch was registered with, the profile, what it really ran on, "Off the pair" and "Pass incomplete" (a call that left out a field its `pass:` line named). The test passes only with six rows — one per cell, each with 1 dispatch — and every row at 0 in "Off the pair", "Pass incomplete" and "Missing evidence", on the profile `show` reports. A cell with no row was registered but never recorded: it is listed under the table as pending, and it is a finding too.

## Arguments

| Argument | Default | Meaning |
| -------- | ------- | ------- |
| *(none)* | — | Show the profile in force, its source, the table, the quota windows and the `doctor` checks. Changes nothing. |
| `1` / `2` | — | Flip the switch: every repository not pinned, every session, from its next prompt. |
| `--repo` | off | With `1` or `2`: pin this repository instead of flipping the switch. Written to `.claude/claude/models.yml`, never committed by ktkit. |
| `--repo unset` | — | Remove this repository's pin; it follows the switch again. |
| `engine <claude\|codex\|auto>` | `claude` | Which engine a run may route work to. `claude` routes nothing; `codex` sends work both engines can do to Codex while its quota is ok; `auto` weighs both quota readings (`scripts/route.py`). With `--repo`: pin this repository; `engine --repo unset` removes the pin. Same precedence as the profile: `--engine` > `KTKIT_ENGINE` > repository > switch > the `model_engine` option > `claude`. |
| `selftest` | — | Dispatch once per Claude cell and compare the model and effort each really ran on with the table. About 50,000 tokens per cell. |

## What a switch reaches

| | Changes | Since |
| - | ------- | ----- |
| every dispatch a skill labels with a cell | its model and effort, where the skill's instructions pass them | the next call — every call reads both files again |
| a chain run already going | its next step | the step boundary |
| a dispatch already running | nothing: it keeps the pair it started with | — |
| another session | its next prompt, with a one-line notice | the next prompt |
| a project's or the user's own agent | its effort only, and only when its file declares none — its model stays the owner's | — |
| the session you are typing in | nothing: no plugin can change the running session's model | `/model` and `/effort` |
| a skill of another plugin, or a phase ktkit runs in the lead | nothing: it runs on the session's model and effort | `/model` and `/effort` |

Precedence, narrow wins: `--profile` on one invocation > env `KTKIT_PROFILE` > this repository's pin > the switch > the plugin's `model_profile` option in `/config` > `1`.

## Do not

| Anti-pattern | Why |
| ------------ | --- |
| Editing `config.json` in the plugin data directory by hand | `rev` tells other sessions that it changed; a hand edit skips it |
| Expecting `/ktkit:config 2` to change a pinned repository | the pin wins; the hook says so and prints how to remove it |
| Setting `KTKIT_PROFILE` and then using this skill | the variable outranks the switch; `show` says so |
