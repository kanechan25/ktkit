# `/ktkit:config` — guide

`/ktkit:config` shows and sets how ktkit routes work on this machine or in the current repository. It reports the orchestration mode, engine and profile in force, where each value comes from, the cell table and the quota readings.

In 8.2.0, when no setting overrides the default, orchestration starts **off** on a fresh install and on upgrade from 8.1.0. Enable it to restore routing to Codex or apply ktkit's model and effort table. The lead reminder is silent while orchestration is off.

## Contents

- [The three modes](#the-three-modes)
- [Machine or repository](#machine-or-repository)
- [Daily cases](#daily-cases)
- [The other settings](#the-other-settings)
- [Reading `/ktkit:config`](#reading-ktkitconfig)
- [Troubleshooting](#troubleshooting)

## The three modes

`orchestrate` controls two mechanisms. **Tiering** picks a model and effort from the cell table. **Sharing** lets eligible work go to Claude or Codex. `tier` enables both mechanisms and `share` enables routing with each engine's own model defaults. `share` and `tier` also enable the lead reminder for prompts with several steps or a lot to read.

| | `off` (default) | `share` (sharing only) | `tier` (tiering, sharing included) |
|---|---|---|---|
| The lead's model | `/model`, `/effort` | `/model`, `/effort` | `/model`, `/effort` |
| Claude subagents | as in a plain session | the session's model and effort | by level × profile |
| Codex | never called | called without `-m` and `-c model_reasoning_effort`, so Codex's own `config.toml` decides | by level |
| Work split by quota | no | yes | yes |
| Levels senior / middle / junior | no | no | yes |

Details that follow from the table:

- The plugin leaves the lead's own model and effort under Claude Code's session controls. Use `/model` and `/effort` to change them in a running session.
- Under `share`, follow the `pass:` line. Built-ins and ktkit agents without a `model:` declaration, or with `inherit`, get no explicit model. A ktkit agent that declares another model gets the session's alias (`opus`, `sonnet`, `haiku`, `fable`). If the latest real assistant entry in the transcript shows a model with no alias, the gate accepts an omitted model and the agent file's model applies. The gate checks presence where required. It leaves alias selection to the caller. A ktkit agent that declares `effort:` (currently `ktkit:minimal-diff-guard`) gets the session's effort. The gate names the required level when the hook payload supplies it and the call omits it or passes a different one. An agent from the project, user or another plugin keeps the owner's model and is passed no overrides by the `share` protocol.
- Under `share`, the planner stops a task after three recorded `gate-fail` or `guard-violation` verdicts across all profiles. An unusable Codex reply can fall back to Claude within the same attempt. Under `tier`, the router counts failures on the current profile. Two failures on a cell derived from the task level can raise it to the next available cell. At the ceiling it stops.
- Under `off`, `/ktkit:lead` typed by hand prints `ORCHESTRATE-OFF` and stops. The effective routing engine stays `claude`, even with `--engine codex`.

## Machine or repository

| Command | Scope | Written to |
|---|---|---|
| `/ktkit:config orchestrate share` | repositories using the machine setting | the plugin's data directory (`config.json`) |
| `/ktkit:config orchestrate tier --repo` | the current repository, ahead of the machine setting | `<repo>/.claude/claude/models.yml` (the config command never commits it) |
| `/ktkit:config orchestrate --repo unset` | removes the repository override and lets the next applicable source decide | removes the `orchestrate` setting from `models.yml` |
| `KTKIT_ORCHESTRATE=share` in the environment of one `claude` session | that session only; wins over both | — |

Example measured on two scratch repositories: nothing set ⇒ both `off (source: default)`; `orchestrate share` ⇒ both `share (source: user)`; then `orchestrate tier --repo` inside the first ⇒ the first `tier (source: repo)`, the second still `share (source: user)`.

Another running session with a saved session record gets a notice and a short summary at its next eligible prompt when its effective mode or mode source changes. When you type a profile or engine change, the config hook can save it before the skill loads. The skill itself saves `orchestrate` and `balance` changes.

## Daily cases

### 1. Fresh install or upgrade: what is going on?

```
/ktkit:config
```

With no override, the first line starts with `Orchestrate: off (source: default)`. ktkit's skills remain available. The `pass:` line omits a model and effort, so Agent calls use ordinary Claude Code defaults and agent declarations. ktkit routes no work to Codex. The cell table applies only under `tier`, as the output says.

### 2. A work repository where quota is tight

You hit the weekly limit on Thursdays and want to use the cell table and Codex for eligible work.

```
/ktkit:config orchestrate tier --repo
```

This pins `tier` for the current repository. The next eligible chat prompt gets a reminder to use `/ktkit:lead` for several steps or a lot of reading. The skill keeps rulings with the lead and uses the cell table for dispatches. For eligible work under `engine auto` and `pace`, when both quota states are `ok` and both paces are known, the side further behind an even spend takes the item. A tie goes to Codex.

If you are still short, select the lighter profile for this repository. The profile table shows the exceptions that keep the same pair:

```
/ktkit:config 2 --repo
```

### 3. A machine that does not need to save quota

You want Claude dispatches to follow your session settings and Codex to take part of the work:

```
/ktkit:config orchestrate share
```

Set `/model fable` and `/effort high` in Claude Code. For Codex, set `model` and `model_reasoning_effort` in the active `config.toml`. ktkit passes the session alias and effort only where the `share` protocol calls for them. Agent declarations and the alias exception above still apply. Codex takes work according to the engine setting and quota. Lead lists have no levels.

### 4. One repository that must stay plain

For a repository where you want the lead reminder and Codex routing disabled while the machine setting stays `share`:

```
/ktkit:config orchestrate off --repo
```

This repository uses `off` unless a session's `KTKIT_ORCHESTRATE` overrides it. Repositories following the machine setting still use `share`.

### 5. Try a mode for one session without changing anything

Start Claude Code with the variable set for that session only:

```
KTKIT_ORCHESTRATE=share claude
```

Close the session and everything is as before. `/ktkit:config` shows `source: env` while it lasts.

### 6. Codex should get less, or more

When `engine auto` has two `ok` quota states, `pace` uses each side's percent spent minus the percent of its window elapsed. The default `tight` threshold is 70%. To use the 8.1.0 comparison for this repository:

```
/ktkit:config balance percent --repo
```
With `percent`, a fresh read-only spill goes to Codex when its usage is at least `--margin` points lower (default 10). For work in the `share` action class, a gap below the margin or a missing percent keeps the previous group's engine, with Claude as the fallback. Once the gap reaches the margin, the lower percent wins. Without both paces, `pace` uses the same comparison. The `tight` and `out` rules still apply, and an unavailable or out-of-quota Codex does not take work.

To route everything on Claude while keeping tiering in a repository already set to `tier`:

```
/ktkit:config engine claude --repo
```

### 7. Before a long task, check the session itself

```
/ktkit:config
```

Under `tier`, a `SKEW` on `lead model` or `lead effort` shows a known session value that differs from the `senior` pair. Each `SKEW` row prints the corresponding `/model` or `/effort` command. Under `share`, `SKIP lead model and effort` means the cell pair is not checked. A separate `SKEW lead model` means the known model has no supported alias. `doctor` can check the model only if it has a session record or the CLI caller supplies `--lead-model`. Without either source, the absence of `SKEW lead model` leaves the model unknown.

## The other settings

| Setting | Values | Default | What it does |
|---|---|---|---|
| `orchestrate` | `off`, `share`, `tier` | `off` | the three modes above |
| `1` / `2` (profile) | `1`, `2` | `1` | selects the column under `tier`; `guard` keeps its pair, and Claude `junior.find` holds its profile-1 pair unless the repo opens it with `unhold` |
| `engine` | `claude`, `codex`, `auto` | `auto` when orchestration is enabled | `claude` keeps work on Claude, `codex` prefers Codex for eligible work when quota permits, and `auto` compares the readings; `off` forces `claude` |
| `balance` | `pace`, `percent` | `pace` | how `auto` weighs two sides that both have room |
| `selftest` | — | — | under `tier`, dispatches six Claude cells once each, about 50,000 tokens per dispatch by the skill's estimate, and checks recorded pairs, missing fields and missing evidence; under `off` or `share`, prints a skip line |

Pin `orchestrate`, profile, `engine` or `balance` with `--repo`. Remove a pin with `/ktkit:config --repo unset` for profile, or `/ktkit:config orchestrate --repo unset`, `/ktkit:config engine --repo unset` or `/ktkit:config balance --repo unset` for the named setting. `selftest` uses the current repository's configuration.

Precedence is the supported invocation flag > environment > repository pin > machine switch > install option, where available > default. The per-key rules are:

| Setting | Highest to lowest |
|---|---|
| `orchestrate` | `KTKIT_ORCHESTRATE` > repo > machine > `off`; the script-level `--orchestrate` override is for `models.py resolve`, `models.py argv` and `route.py one` without `--decision` |
| Profile | `--profile` on a supported invocation > `KTKIT_PROFILE` > repo > machine > install option `model_profile` > `1` |
| `engine` | `--engine` on a supported invocation > `KTKIT_ENGINE` > repo > machine > install option `model_engine` > `auto`; `off` forces `claude` |
| `balance` | `route.py plan --balance` > `KTKIT_BALANCE` > repo > machine > `pace` |

## Reading `/ktkit:config`

| Line | Meaning |
|---|---|
| `Orchestrate: share (source: repo) -- … · balance: pace (source: default)` | the mode and balance rule, with their respective sources; the bare command can report `env`, `repo`, `user` or `default` for each |
| `Profile in force: 1 (source: default) · engine: auto (source: default) · repo: …` | the selected profile, effective engine and repository; under `off`, the engine is `claude (source: orchestrate off)` |
| the cell table | the `tier` table; a line above it says when it is not in force |
| `doctor` rows | `OK` passed a check, `SKEW` found a discrepancy or a possible override, `SKIP` left a check unverified or inapplicable, `INFO` gives context |
| quota lines | when the engine is `claude`, the skill shows active Claude windows from `quota.py --json`; otherwise it prints `route.py show` with one reading and state for each engine |

## Troubleshooting

| You see | Meaning | Do |
|---|---|---|
| The machine switch changed and this repo still shows `source: repo` | a repository pin wins | `/ktkit:config orchestrate --repo unset`, or set the pin itself |
| the mode says `(source: env)` | `KTKIT_ORCHESTRATE` is set for this session | start a session without it |
| `/ktkit:lead` says `ORCHESTRATE-OFF` | orchestration is off here | `/ktkit:config orchestrate tier --repo` or `/ktkit:config orchestrate share --repo`; if the source is `env`, change the session variable |
| A labelled Agent dispatch is refused with “was registered under orchestrate …” | the gate found a different mode in the registration than the current `share` or `tier` mode | register it again under a new key and use the new label and `pass:` fields |
| `route.py run` returns `not-run` and says “plan the group again” | the mode, resolved pair or configuration changed before registration, or the reason names a quota refusal or batch limit | read the reason and plan the group again; if a change is caught after registration, `claude` means rerun that item under `<key>-claude` and record the attempt before replanning |
| An eligible prompt gets no lead reminder even though `show` reports `tier` | an unreadable higher-priority `models.yml` can make that fallback result uncertain | check the configuration diagnostics printed by `/ktkit:config`; the reminder also skips slash commands, hand-backs, notifications and system reminders |
