<!-- group: Configure | order: 85 -->
# ktkit:config — show or flip the model profile

Which model and effort each cell of work runs on, in one table, and one command to switch the whole plugin between the full-strength profile and the one notch below.

```
/ktkit:config [1 | 2] [--repo] | --repo unset | engine <claude|codex|auto> [--repo] | engine --repo unset | selftest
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
```

## Flags

| Flag | Default | When you need it |
| ---- | ------- | ---------------- |
| `1` / `2` | — | Flip the switch for every repository not pinned. |
| `--repo` | off | Pin this repository instead of flipping the switch. |
| `--repo unset` | — | Remove the pin. |
| `engine <mode>` | `claude` | Which engine a run may route work to: `claude`, `codex`, `auto`. With `--repo`, this repository only; `engine --repo unset` removes that pin. |
| `selftest` | — | One dispatch per Claude cell, observed pair against the table (~50k tokens each). |

`--profile 1|2` and `--engine <mode>` on any ktkit skill set the table or the engine mode for that one invocation without touching the switch.

## What it costs

The typed forms are written by a hook before the skill loads; the bare form runs three local scripts. No subagent, no network call beyond the quota read. The cells and the matrix: `references/models.md`.
