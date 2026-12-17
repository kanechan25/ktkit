---
name: codex-audit
description: "Have Codex independently redo and audit ONE markdown file (an analysis, report, spec, proposal or doc, usually one Claude just wrote): it numbers every conclusion CX-1..n, gives each a verdict with evidence that can be reopened (path:line + quote at a pinned commit, or command → output), and corrects wrong sentences in place. Claude then adjudicates every Codex finding — accepted ones stay, disputed ones go into a debate in which each side answers only with evidence (Codex: UPHOLD / WITHDRAW / AMEND) — until both agree or Claude rules at the round limit. A gate proves from files that nothing but the target changed and that every row carries evidence. Needs the Codex CLI. Works in any git repository with no configuration; a repository may declare extra sources in .claude/claude/codex-audit.json. Triggers: '/ktkit:codex-audit [<file>]', 'have Codex audit this file', 'independent Codex review of this report', 'Codex check the conclusions in this doc'. Not for reviewing a code diff."
argument-hint: "[<file.md>] [--scope \"§ <heading>\" | --scope L<a>-L<b> …] [--no-debate] [--replay-file <path>] [--keep-marker | --strike] [--pin <sha>] [--repo <dir>] [--source <label>=<path> …] [--lang <lang>] [--claims-min N] [--model <id>] [--effort <level>] [--launcher exec|orca] | record <audit-dir> | finalize <audit-dir> [--ruling-file <path>] | not-run <audit-dir> --reason \"…\" | find [--since <minutes>] | status [--all]"
user-invocable: true
allowed-tools: Bash, Read, Write, Edit, Grep, Agent
---

# ktkit:codex-audit — a second engine redoes the work, and files prove what it touched

`CA` below is `python3 -B "${CLAUDE_PLUGIN_ROOT}/skills/codex-audit/scripts/codex_audit.py"`. The Codex brief is [references/brief.md](references/brief.md); what the gate proves is [references/gate-rules.md](references/gate-rules.md); the optional repository profile is [references/profile.md](references/profile.md).

Everything the audit writes lives under `<repo>/.claude/claude/codex-audit/` (`runs/<stamp>-<name>/` per audit, `.locks/`, `notes/`). The one file Codex edits is the target, wherever it is.

## Arguments

| Argument | Default | Meaning |
| -------- | ------- | ------- |
| `<file.md>` | see step 1 | The one markdown file to audit |
| `--scope "§ <heading>"` / `--scope L<a>-L<b>` | the whole file | Audit one section or one line range only; repeatable; fixed from round 1 |
| `--no-debate` | debate on | Report round 1 only: no adjudication, no debate |
| `--replay-file <path>` | written by you from this session | The steps the author took, for Codex to redo. `--replay "<steps>"` passes them inline |
| `--keep-marker` | `overwrite` | Corrected sentences end with ` [Codex CX-n]` |
| `--strike` | `overwrite` | Keep the original visible: `~~old~~ **[Codex CX-n]** new` |
| `--pin <sha>` | `HEAD` of the repository | The commit Codex reads code at |
| `--repo <dir>` | the target's repository, else the working directory's | The repository whose code is pinned |
| `--source <label>=<path>` | the profile's sources | Add a read-only evidence source for this audit; repeatable |
| `--lang <lang>` | the language of the target | The language corrected prose is written in |
| `--claims-min N` | 0 | Fail the gate when Codex lists fewer than N conclusions |
| `--model <id>` / `--effort <level>` | Codex's own config (under `orchestrate tier`: the senior cell) | Pin the Codex model or reasoning effort |
| `--launcher exec\|orca` | `exec` | `exec` runs `codex exec` in the background; `orca` starts an Orca worker (needs `orca`) |
| `record <audit-dir>` | — | Check Codex's result and write `report.md` |
| `finalize <audit-dir> [--ruling-file <path>]` | — | Close the debate: AGREED, or RULED on the rows in the file |
| `not-run <audit-dir> --reason "…"` | — | Record that Codex could not run and release the lock |
| `find [--since <minutes>]` | 120 minutes | Markdown files changed recently in this repository and its artifact root |
| `status [--all]` | — | List audits, pending first |

## Lead procedure

1. **Resolve the target** — one `.md`, absolute path. In order: the path the user gave; else the `.md` you yourself wrote or edited last in this session; else `CA find`, taking the newest and naming it in one line; else (the conclusions exist only in chat) write them first to `<repo>/.claude/claude/codex-audit/notes/<YYYYMMDD>-<slug>.md` and audit that. Never pass chat text as the target.
   - **Part of the file only** (the user names a section, a paragraph, a verdict, a quote): pass `--scope`. A section → `--scope "§ <exact heading text>"`. A paragraph, verdict or quoted sentence → find its line numbers yourself and pass `--scope "L<a>-L<b>"` covering the whole paragraph or table rows.
2. **Write the replay** when you wrote the file in this session: 3–7 numbered lines of what you actually did to reach its conclusions (sources read with paths, commands run, hypotheses dropped and why), in a scratch file passed as `--replay-file`. Called cold, omit it: Codex infers the method from the file and says so.
3. **Sources.** The repository's code at the pin, its artifact root and the sources of its profile are already in the brief. Add `--source <label>=<path>` only for a read-only source the file relies on that none of those cover.
4. **Prepare:** `CA prepare <file> [flags]`. It refuses before writing anything when the working directory is not in a git repository, the target is not a `.md`, lies outside the repository and its artifact root (and the profile's `target_roots`), is run state or skill files, is locked by another audit, when `codex` is not on `PATH`, when `/ktkit:quota-handoff` holds the session, or when the Codex quota is out. On refusal: tell the user the printed reason and stop; do not work around it.
5. **Launch:** run the printed line exactly, alone, with `dangerouslyDisableSandbox: true` (`codex exec` cannot start inside the Bash sandbox), and with `run_in_background: true` for `exec`. Then **end the turn**: you are woken when it exits (`exec`) or by `worker_done` (`orca`). Never poll. If the launch itself fails, `CA not-run <audit-dir> --reason "<exact error>"` and tell the user.
6. **While pending:** do not edit the target, and do not write anywhere under `<repo>/.claude/` except the audit folder, nor in the repository's working tree: the gate cannot tell your writes from Codex's and fails the audit. Do not start another audit on the target.
7. **Record** on wake: `CA record <audit-dir>` (add `--dispatch <id>` for `orca`). Exit 0 = done, 2 = failed (gate problems listed), 3 = not-run (Codex replied `OUTCOME: failed` or wrote nothing; the reason is printed), 1 = usage error. Warnings (a branch or worktree changed while pending) never fail an audit; repeat them in the report. With `--no-debate`, go to step 10.
8. **Adjudicate** every round recorded `done`. For each row Codex marked Rejected, Incomplete or Unverifiable, and each row whose verdict reads `(upheld rN)` or `(amended rN)`: open every `path:line` it cites at the pin, re-run any command evidence, then decide.
   - **ACCEPT** when the cited source says what Codex says. Codex already wrote the fix into the file; leave it.
   - **CONTEST** only with your own evidence that contradicts Codex (`path:line "quote"` found at that line, or `` `command` → output ``). A contest without evidence is refused by `prepare`; an opinion is not a contest. If you find no counter-evidence, ACCEPT.
   - Note conclusions of the file that have no CX row: the gate cannot prove completeness.
   - Write `| CX | Codex verdict | ACCEPT/CONTEST | evidence | why |` to `<audit-dir>/adjudication-r<n>.md`, and the contested items only, one per line as `CX-n: <why> <evidence>`, to `<audit-dir>/contest-r<n+1>.txt`.
9. **Debate** while something is contested and rounds remain (`max_rounds`, round 1 included, default 4): `CA prepare --round <n+1> --audit-dir <dir> --contest-file <dir>/contest-r<n+1>.txt`, launch the printed line as in step 5, end the turn, record on wake, adjudicate again. Contest a row again only with evidence you have not used yet; the same evidence twice is not a new round, it is a ruling.
10. **Finalize** — always, also when nothing was contested:
    - **Agreed** (nothing left contested): `CA finalize <audit-dir>`.
    - **Still contested at the round limit, or no new evidence left:** rule per `ktkit:self-decide`; do not ask the user. When being wrong is costly, first dispatch one independent agent — `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/agents.py" resolve --slot resolver-code --repo <root>` for a fact in code, `--slot resolver-business` for business behaviour — with only the question, both positions and the evidence paths, never your conclusion. Edit exactly the sentences of the ruled rows in the body to the ruled wording (nothing else, not the audit block), write one line per ruled row to `<audit-dir>/ruling.txt` as `CX-n: <decided, final wording quoted> — <evidence path:line "quote"> — <cost if wrong> — wrong if: <falsifier>`, then `CA finalize <audit-dir> --ruling-file <audit-dir>/ruling.txt`. It refuses, writing nothing, when a body change belongs to no ruled row, a ruling has no evidence or no `wrong if:`, or the audit block was edited.
    - **Gate failed** in some round: never revert the target or delete anything yourself. If rounds remain and the failure is Codex's (missing evidence, unclaimed edit), run the next round contesting the affected rows with the gate problem as the reason plus your evidence; otherwise report it and leave the audit `failed` for the user (restore from `pre-r<n>.md`, or accept).
11. **Report** in the conversation's language. First line: the outcome (`AGREED after round n` / `RULED on CX-…` / `Gate FAILED — <first problem>` / `NOT-RUN — <reason>`). Then a short table: CX, Codex verdict, your position, final result, one-line evidence, what changed in the file. Then every ruling with its falsifier, any warning, the Codex model and effort from `report.md`, and links to the target, `report.md`, `adjudication-r*.md` and `pre-r1.md` (absolute paths). Name conclusions with no CX row if you saw any.

## Hard rules

- Codex edits exactly the target. Pre-images, briefs, inventories, adjudication and contest files, `state.json` and `report.md` are yours, in the audit folder.
- Default mode `overwrite`: wrong sentences are replaced, no strike-through, no marker; the audit block at the end of the file and `pre-r<n>.md` keep the trace.
- Evidence decides the debate, not who wrote the sentence and not the number of rounds. You never edit the target between rounds; your only body edits are ruled rows, made right before `finalize`.
- A gate failure is reported, never auto-fixed or reverted.
- No commit, no push, no branch, no posting to any forge or channel. Codex invokes no skill.
