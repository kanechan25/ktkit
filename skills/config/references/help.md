<!-- group: Configure | order: 85 -->
# ktkit:config — show or flip the model profile

Which model and effort each cell of work runs on, in one table, and one command to switch the whole plugin between the full-strength profile and the one notch below.

```
/ktkit:config [1 | 2] [--repo] | --repo unset | engine <claude|codex|auto> [--repo] | engine --repo unset | orchestrate <tier|share|off> [--repo] | orchestrate --repo unset | balance <pace|percent> [--repo] | balance --repo unset | selftest
```

## The cases

```bash
# what is in force, where it came from, the table, the windows, the doctor checks
/ktkit:config

# every repository and every session, from the next prompt
/ktkit:config 2

# this repository only
/ktkit:config 2 --repo

# this repository follows the switch again
/ktkit:config --repo unset

# let runs send work both engines can do to Codex while its quota is ok
/ktkit:config engine codex

# this repository: no cell table -- the session's /model and /effort, Codex's config.toml -- routing kept
/ktkit:config orchestrate share --repo

# this repository: a plain Claude session, nothing routed, no lead hook
/ktkit:config orchestrate off --repo
```

## Flags

| Flag | Default | When you need it |
| ---- | ------- | ---------------- |
| `1` / `2` | — | Flip the switch for every repository not pinned. |
| `--repo` | off | Pin this repository instead of flipping the switch. |
| `--repo unset` | — | Remove the pin. |
| `engine <mode>` | `auto` | Which engine a run may route work to: `claude`, `codex`, `auto`. With `--repo`, this repository only; `engine --repo unset` removes that pin. |
| `orchestrate <mode>` | `off` | `tier`: cell table + routing + the lead hook (each prompt you type, not a slash command, gets a short paragraph sending a prompt of two or more steps through `/ktkit:lead`). `share`: routing + the lead hook, every ktkit dispatch on the session's or Codex's own pair (an owner's agent keeps its model). `off`: a plain Claude session. Written by the skill's own command. With `--repo`, this repository only; `orchestrate --repo unset` removes that pin. |
| `balance <rule>` | `pace` | How `auto` weighs two `ok` sides: `pace` or `percent`. With `--repo`, this repository only. |
| `selftest` | — | One dispatch per Claude cell, observed pair against the table (~50k tokens each); `orchestrate tier` only. |

`--profile 1|2` and `--engine <mode>` on any ktkit skill set the table or the engine mode for that one invocation without touching the switch; under `orchestrate off` the engine stays `claude` whatever `--engine` says.

## What it costs

A profile or engine typed with the skill is written by a hook before the skill loads, `orchestrate` and `balance` by the skill's own command; the bare form runs three local scripts. No subagent, no network call beyond the quota read. The cells and the matrix: `references/models.md`. Full guide with daily cases: `skills/config/README.md`.
