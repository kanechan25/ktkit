<!-- group: Configure | order: 86 -->
# ktkit:codex-setup — the role contracts as Codex skills, only when asked

Shows what ktkit installed at the Codex side, and installs the seven role contracts as Codex skills when you ask, so a brief handed to Codex can name its role instead of carrying the contract.

```
/ktkit:codex-setup [status | l2 [--skills-dir <dir>] [--apply] | l1 [--source <path or owner/repo>] [--apply]]
```

## The cases

```bash
# what is installed: the L2 copies and the L1 plugin
/ktkit:codex-setup

# copy the contracts into ~/.agents/skills (without --apply: only print what it would write)
/ktkit:codex-setup l2 --apply
```

## Flags

| Flag | Default | When you need it |
| ---- | ------- | ---------------- |
| `status` | yes | See what is installed. Changes nothing. |
| `l2` | — | Copy the contracts into the skills folder. |
| `--skills-dir` | `~/.agents/skills` | Copy somewhere else. |
| `l1` | — | Install the Codex plugin from this repository's marketplace. |
| `--source` | this repository | Add the marketplace from another path or `owner/repo`. |
| `--apply` | off | Write or run; without it every command is a dry run. Never `~/.codex/skills/`. |
