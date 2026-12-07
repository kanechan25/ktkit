---
name: codex-setup
description: "Show, and only on request install, ktkit's seven role contracts as Codex skills, so a brief handed to Codex can name its role instead of embedding it. `/ktkit:codex-setup` prints what is installed at the Codex side; `l2` copies the contracts into ~/.agents/skills (or --skills-dir); `l1` adds this repository as a Codex marketplace and installs the ktkit Codex plugin. Every write is a dry run that prints exactly what and where until --apply. Never touches ~/.codex/skills."
argument-hint: "[status | l2 [--skills-dir <dir>] [--apply] | l1 [--source <path or owner/repo>] [--apply]]"
user-invocable: true
allowed-tools: Bash
---

# ktkit:codex-setup — the role contracts at the Codex side, only when asked

Codex never sees ktkit's skills. `scripts/route.py one` therefore embeds the role contract in every brief it hands to Codex (layer L0, about 1% of a call's input — probe X3). Two layers let Codex load the contract as a skill instead:

| Layer | What it installs | How a brief names it |
| ----- | ---------------- | -------------------- |
| L2 | the seven `codex/skills/ktkit-*` directories, copied into `~/.agents/skills/` with a `.ktkit-version` file each | `$ktkit-<role>` — `$<skill>` in a `codex exec` prompt injects the skill (probe N1) |
| L1 | this repository as a Codex marketplace (`.agents/plugins/marketplace.json`) and its plugin `ktkit` (`.codex-plugin/plugin.json` → `codex/skills/`) | Codex lists it as `ktkit:<skill>`; triggering it by that name is not measured yet, so briefs keep L0 |

Run the command for the invocation and print its output **verbatim**:

| Invocation | What to run |
| ---------- | ----------- |
| `/ktkit:codex-setup` or `status` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/codex_setup.py" status` |
| `l2` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/codex_setup.py" l2 [--skills-dir <dir>]` — a dry run listing every directory it would create or overwrite |
| `l2 --apply` | the same with `--apply`: it writes |
| `l1` | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/codex_setup.py" l1 [--source <path or owner/repo>]` — prints the two `codex plugin` commands and where they write |
| `l1 --apply` | the same with `--apply`, **outside the Bash sandbox** (Codex cannot start inside it) |

⛔ **Without `--apply` nothing is written and nothing is run** — print the plan and stop. `--apply` is the user's instruction for that one call; it never carries over to another. ⛔ `~/.codex/skills/` is never a target: the script refuses it, because the hand copies there belong to the user (O15).

After an install, `models.py doctor` (and `/ktkit:config`) reports the layer: `OK` when the copies match this plugin's version, `SKEW` when they are older — run the same `--apply` again.

## Arguments

| Argument | Default | Meaning |
| -------- | ------- | ------- |
| `status` | yes | What is installed: L2 copies and their version, the L1 plugin and whether it is enabled. Changes nothing. |
| `l2` | — | Copy the seven contracts into the skills folder. A dry run without `--apply`. |
| `--skills-dir` | `~/.agents/skills` | Where `l2` copies to. |
| `l1` | — | Add this repository as a Codex marketplace and install the `ktkit` Codex plugin. A dry run without `--apply`. |
| `--source` | this repository | The marketplace source `l1` adds: a local path, or `owner/repo`. |
| `--apply` | off | Write (`l2`) or run (`l1`) what the dry run printed. |
