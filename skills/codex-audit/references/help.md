<!-- group: Audit | order: 25 -->
# ktkit:codex-audit — Codex redoes a document's work, corrects it in place, and debates what it disputes

Codex re-verifies every conclusion of one markdown file and corrects wrong sentences in place, with evidence a script reopens. Claude adjudicates each finding; a disputed one goes into an evidence-only debate until both agree or Claude rules. A gate proves from files that Codex touched nothing else. Needs the Codex CLI; no configuration in any git repository.

```
/ktkit:codex-audit [<file.md>] [--scope "§ <heading>" | --scope L<a>-L<b>] [--no-debate] [--keep-marker | --strike]
```

```bash
/ktkit:codex-audit                                            # the file this session just wrote
/ktkit:codex-audit /abs/path/report.md --scope "§ Conclusion"  # one section (or --scope L40-L72)
/ktkit:codex-audit /abs/path/report.md --no-debate             # round 1 only
```

| Flag | Default | When you need it |
| ---- | ------- | ---------------- |
| `--scope` | whole file | One section or line range; repeatable |
| `--no-debate` | debate on | Round 1 only |
| `--replay-file` / `--replay` | written from the session | Name the steps Codex must redo |
| `--keep-marker` / `--strike` | overwrite | Keep `[Codex CX-n]` markers, or the struck-through original |
| `--pin` / `--repo` | `HEAD` of the target's repository | An older commit, or code in another repository |
| `--source` | the profile's sources | Extra read-only evidence: `--source "Spec export=/abs/dir"` |
| `--lang` / `--claims-min` | file's language / 0 | Mixed-language file / a floor on conclusions |
| `--model` / `--effort` | Codex's config | Pin the Codex model or effort |
| `--launcher` | `exec` | `orca` runs it as an Orca worker |

The skill runs `record`, `finalize` (`--ruling-file`), `not-run` (`--reason`), `find` (`--since`) and `status` (`--all`) itself.

**Guaranteed:** every Confirmed / Rejected / Incomplete row has a `path:line "quote"` the gate reopens, or a `` `command` → output ``; every changed body line belongs to a Rejected / Incomplete row; nothing else under `.claude/` or the working tree changed. **Not guaranteed:** that every conclusion was listed, that a quote means what the verdict says, writes under `/tmp`.

**Per repository:** optional `.claude/claude/codex-audit.json` adds `sources`, roots and defaults — `references/profile.md` in the skill.

**Do not** edit the target or anything under `.claude/` while an audit is pending (the gate fails it), contest a row without your own evidence (refused), or revert the file after a gate failure (reported only; `pre-r1.md` holds the original).
