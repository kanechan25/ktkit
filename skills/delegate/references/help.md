<!-- group: Execute | order: 42 -->
# ktkit:delegate — one closed brief, routed like a chain task

Hands a single brief that is already closed to ktkit's router, outside any chain run: `route.py` decides whether Claude or Codex does it from the engine mode and both quota readings, the task runs on that engine with its cell's model and effort, the reply is checked against the role's contract, and the outcome comes back to this session.

```
/ktkit:delegate <brief-file> [--role worker|bulk-edit|resolver|translate|reviewer|critic] [--level junior|middle|senior] [--tier R0|R1|R2] [--files <a,b>] [--engine claude|codex|auto] [--profile 1|2]
```

## The cases

```bash
# a five-slot worker brief -- the router picks the engine
/ktkit:delegate .claude/claude/briefs/rename-export.md --files src/export.ts,src/export.test.ts

# one lookup question, allowed to go to Codex for this call
/ktkit:delegate question.md --role resolver --engine codex
```

## Flags

| Flag | Default | When you need it |
| ---- | ------- | ---------------- |
| `--role` | `worker` | The role contract it runs under. |
| `--level` | `junior` | The task's level, which names its cell; `senior` stays on Claude. |
| `--tier` | `R1` | How much review it earns. |
| `--files` | — | The brief's files, for ordering and the guard. |
| `--engine` | the switch | `claude`, `codex` or `auto` for this call. |
| `--profile` | the switch | `1` or `2` for this call. |

It never rewrites the brief, never picks the engine itself, and never commits or pushes; a brief with a missing slot is refused. See `/ktkit:chain` and `/ktkit:config engine`.
