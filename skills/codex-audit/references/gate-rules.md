# Gate rules of `codex_audit.py record`

Hooks do not run inside Codex. Every rule of the brief is therefore proven after Codex is done, from files. A failed check marks the audit `failed`, lists the problem, and changes nothing on disk: the target is never reverted by the script or by the Lead. A warning is listed in `report.md` and never fails the audit.

## Checked in every mode

| Check | How | Problem text starts with |
| --- | --- | --- |
| Nothing but the target changed | sha256 inventory, before vs after, of `<repo>/.claude/`, the artifact root, the `--add-dir` folder and the profile's `protected_roots` (new, deleted, modified files); the audit folder and the lock folder are skipped | `files changed outside the target` |
| Code untouched | digest of `git diff --binary HEAD` + untracked, non-ignored files of the pinned repository, except the target and the audit's own files | `the working tree of … changed` |
| Codex actually wrote | target differs from `pre-r<n>.md` | `the target is unchanged` |
| One audit block, at the end, for this round | markers counted; header carries `sha_before` of this round | `no codex-audit block`, `more than one`, `not at the end`, `does not carry sha_before` |
| Enough rows | CX rows ≥ max(1, `--claims-min`) | `only N CX rows` |
| Every Confirmed / Rejected / Incomplete row has evidence | `path:line "quote"` with the quote found within ±2 lines — when the pin was `HEAD` at `prepare` and still is, a repository path is read from the working tree (uncommitted changes included; the working-tree check proves it did not change while Codex ran); otherwise it is read at the pin with `git show`, and from disk only when the pin does not hold it and it lies under an evidence root; an absolute path is read from disk only under an evidence root — or `` `command` → output `` | `CX-n <verdict> without verifiable evidence` |
| Every Unverifiable row lists its searches | `searched:` present | `Unverifiable without searched:` |
| No label instead of evidence | `see G1`, `see above`, `as above` | `cites a label` |
| No instruction file as evidence | a path under Codex's home (`$CODEX_HOME`, `~/.codex`) or the user-level `~/.claude/CLAUDE.md`. A repository's own `AGENTS.md` or `CLAUDE.md` is ordinary evidence | `cites the agent's own instruction files` |
| Confirmed / Unverifiable rows change nothing | their "Change in file" is `none` (debate withdraw rows excepted) | `is Confirmed but its 'Change in file' is not none` |

## Warnings, never failures

| Check | Why it is only a warning |
| --- | --- |
| Branches, worktrees, `HEAD` or the index changed while pending | Codex cannot write `.git` under `workspace-write` (measured: `git branch` and `git commit` fail with `Operation not permitted`), so a change there is another session's |

## overwrite and keep-marker

Line diff of the body (outside the audit block and the chain block), `pre-r<n>.md` vs the target:

- Headings identical and in the same order; chain block identical.
- Every removed or rewritten line is quoted (≥ `min_overlap`, default 20, shared characters after normalising markdown, quotes and whitespace) by the Claim or Change cell of a Rejected / Incomplete row.
- Every added or rewritten line is quoted by the "Change in file" cell of a Rejected / Incomplete row, or is an original line restored by a withdraw.
- Every Rejected / Incomplete row whose Change cell is not `none` has its new text in the body (also matched across wrapped lines).
- overwrite: no `[Codex CX-n]` marker and no `~~strike~~` in changed lines.
- keep-marker: every changed line carries `[Codex CX-n]` and `n` is a Rejected / Incomplete row; no strike-through.

## strike

Every original line survives verbatim or struck through as a whole, every edit outside the block carries `[Codex CX-n]` naming a Rejected / Incomplete row, headings and the chain block unchanged.

## Scope (`--scope`)

`prepare` resolves each scope on the file as it is before round 1 and stores the nearest non-blank line before and after it that occurs exactly once in the body. An unknown heading, an ambiguous heading or a range outside the file is refused before anything is written. In every round, `record` fails with `a line outside the audit scope … changed` when a body change is not strictly between the boundaries of one scope, and with `boundary lines are no longer found once` when a boundary was edited or duplicated.

## Debate rounds (round ≥ 2)

- `prepare --round N` refuses a contest item that names a CX not in the current audit block, or that carries no verifiable evidence. Nothing is written on refusal.
- `record` of a debate round lets Codex remove lines that are not in `pre-r1.md` (its own earlier rewrites, replaced by WITHDRAW or AMEND); every original line removed still needs a row quoting it. The new text of a Rejected / Incomplete row only has to be somewhere in the body.

## `finalize`

Base = `post-r<last>.md`. Refused, with nothing written, when the last round is not `done`; the audit block differs from the base; headings or the chain block changed; a removed or rewritten body line is not quoted by the Claim or Change cell of a ruled row, or an added line is not quoted by a ruling; a ruling names an unknown CX, has no verifiable evidence, or has no `wrong if:` (or `falsifier:`).

On success it saves `pre-final.md`, inserts `Debate (author ⇄ Codex): …` and one `Ruling CX-n (author, date): …` line per ruling just before `<!-- codex-audit:end -->`, appends `## Final` to `report.md`, and sets the status `final`.

## `not-run` from `record`

When the target is unchanged and Codex's final reply starts `OUTCOME: failed`, or the `exec` launcher left no reply and an error on stderr (an expired login, for instance), `record` records `not-run` with that reason, releases the lock and exits 3.

## Not provable by the gate

- That Codex listed every conclusion of the file. The brief requires it; `--claims-min` sets a floor; the Lead compares the CX table with the file when reporting.
- That a quote supports the verdict. The gate proves the quote is really at that line, not that it means what Codex says. Contest the row in a debate round.
- Command evidence is not re-executed. Re-run any command evidence that decides a Rejected row before trusting it.
- That Codex really replayed the method. Read the "Method replayed" line.
- Writes outside the inventoried roots: `/tmp`, `$TMPDIR` and ignored folders of the repository other than `.claude/` (`node_modules`, build output) are writable by Codex and not inventoried.
