---
name: translate-file
description: Use when the user wants to translate a file's textual content from English or Japanese into Vietnamese while preserving structure/formatting. Triggers "/ktkit:translate-file <path>", "dịch file này sang tiếng Việt". Translates ONLY prose/presentation; keeps every vie-non-trans token unchanged (technical terms, identifiers, proper nouns, module/function/component names, code, file paths, CLI commands, URLs, JSON keys, brand names) in its original language. Japanese proper nouns that stay untranslated get an English gloss in parentheses, e.g. 編集中 (Editing). Announces the exact source file and translates without a confirm gate; a missing argument is ruled on from the conversation, and only when nothing points at one file does it stop and say so. Writes <stem>_vi.<ext> next to the source; never edits the original.
argument-hint: "<path/to/source-file> — English/Japanese file; output written as <stem>_vi.<ext> beside it [--dispatch]"
user-invocable: true
---

# Translate file (EN/JP → VI) — `/ktkit:translate-file $ARGUMENTS`

Translate the **textual content** of one source file from **English or Japanese** into
**Vietnamese**, translating **only the prose and presentation** while keeping every
**vie-non-trans** token (technical terms, identifiers, proper nouns, module/function/
component names, code, file paths, CLI commands, URLs, JSON keys, brand names) exactly
as written. Write the result to `<stem>_vi.<ext>` beside the source. **Never edit the original.**

## ⛔ Hard guardrails (NEVER break)

- **Announce the source file FIRST** (Step 2), then translate — no confirm gate (per `/ktkit:self-decide`).
- **If the argument is missing or unclear** → rule per `/ktkit:self-decide` from the conversation (the file just named, opened or written) and print the ruling. Nothing in the conversation points at one file → STOP and say so: that is missing input, not a question. Never pick a file with no evidence.
- Only mutation allowed: write the single output file `<stem>_vi.<ext>` (Step 6). NEVER modify the original.
- NEVER translate/alter identifiers, code symbols, file paths, CLI commands, URLs, JSON keys, proper nouns.
- NEVER change anything inside code blocks / inline code — copy verbatim.
- Do NOT translate source-code files into Vietnamese (violates the repo "code/comments English-only" rule) — see Step 3 scope.
- This skill lives in global `~/.claude/skills/` — invoked manually only.

## Translation principles (CORE)

### Principle #1 — translate prose only; keep vie-non-trans verbatim

**TRANSLATE into natural Vietnamese**: sentences / narrative / descriptions / explanations, the
prose part of headings, prose inside table cells & list items, prose annotations.

**KEEP VERBATIM (vie-non-trans — do NOT translate, do NOT romanize, do NOT change)**:
- Technical terms / domain-spec terminology.
- Identifiers: variable / function / method / class / type / interface / enum / component / module / package names.
- API endpoint / route / HTTP verb / DTO / field / entity / column / schema / table names.
- File paths, filenames, config keys, env vars, constants.
- Code symbols, inline code `...`, and the **entire content of code blocks** (copy verbatim).
- CLI commands, flags, scripts.
- URLs / link targets (keep the URL; if the link's display text is prose, translate the display text only).
- Numbers, codes, IDs, versions, uppercase acronyms (MCD, JV, API, CI…), symbols.
- Proper nouns: person names (keep as-is, do NOT romanize unless necessary), company/product/brand names, app/feature/screen/module names when treated as proper nouns.

### Principle #2 — Japanese proper noun → keep + English gloss

- When a **Japanese** token is treated as a **proper noun in that context** (a module / state / feature /
  screen / status name, an enum value, a fixed identifier/label) → **KEEP the Japanese** and add an
  **English gloss** in parentheses immediately after.
- Format: `<日本語> (English gloss)`. Example: a module named `編集中` → write `編集中 (Editing)`.
- The gloss is **English**, not Vietnamese (it annotates the Japanese name).
- **Only when it is a proper noun.** If the same Japanese token appears as ordinary prose (not a proper
  noun), translate it straight into Vietnamese per Principle #1 — no parentheses.
- Judgment cues for "is it a proper noun?": it's a UI label / status / enum value, it's emphasized or
  backticked/quoted as a name, or it appears as a fixed identifier. When unsure and it's a business noun,
  prefer keep + gloss.

### Preserve structure & presentation
- Markdown: heading levels, bullet/number lists, table pipes, blockquotes, bold/italic, link syntax,
  frontmatter `key:` (translate a prose value, keep the key).
- Code blocks ```` ``` ````: copy verbatim, do not touch.
- Keep the same section order and paragraph correspondence as the original (do not add/remove sections).
- Preserve whitespace / indentation reasonably per the source format.

## The core in a dispatch — `--dispatch` (off by default)

Typed, this skill's core runs here, in the lead, on the session's model. With `--dispatch`, the core runs instead in the agent `agents.py resolve --slot translator` names (`general-purpose` when the roster has none) on the cell `middle.write` — the lead parses the input, writes the brief, dispatches with the `pass:` line of `models.py resolve --cell middle.write --agent-type <that agent>`, and reads back only what the core reports — exactly as references/models.md, "Running a typed skill's core in a dispatch", says. When the engine is not `claude`, the lead routes A19 first (the engine paragraph of this skill) and dispatches the Claude core only when the decision is `claude`. Inside a `/ktkit:chain` run `--dispatch` is ignored.

## Step 1 — Resolve the source file (fail-fast)

```
$ARGUMENTS = "<path/to/source-file>"
```

- Resolve to an absolute path. If **missing / empty / unclear** → rule from the conversation per the guardrail above; no evidence for one file → **STOP** and say so.
- If the path does **not exist** → STOP, report the wrong path.

## Step 2 — Announce the file (no gate)

Print one line and go straight on — ⛔ do not wait for a reply:

```
Dịch: `<resolved-path>` → `<stem>_vi.<ext>` (cạnh file gốc).
```

The only write is a new file beside the original, which is never touched, so there is nothing to confirm: a wrong file costs one deleted output.

## Step 3 — Detect type & language + scope check

| Type | Handling |
|---|---|
| Text/doc (`.md`, `.txt`, `.mdx`, `.rst`, `.adoc`, plain text) | ✅ Primary. Translate prose, keep structure. |
| Data with prose (`.csv`, `.json`, `.yaml` with prose values) | ⚠️ Translate only prose values; keep keys/schema/numbers/enums. If a value's translation would break the format, keep it verbatim and list it. |
| Source code (`.cs`, `.ts`, `.tsx`, `.py`…) | ❌ Do NOT translate to Vietnamese (repo "code/comments English-only" rule). Explain and decline. |
| Binary (`.docx`, `.xlsx`, `.pdf`, images…) | ❌ STOP. Cannot read/write text directly. For images → suggest the `translate-image` skill. |

Detect source language (EN / JP / mixed) from the content.

## Step 4 — Translate

Read the source, then produce the Vietnamese version applying Principle #1 + #2 and preserving structure.

**Engine — only when the mode is not `claude`** (`models.py show`, or `--engine` on this invocation). Translation is A19, class `spill`. First choose the output path by Step 6's rules — `<stem>_vi.<ext>`, or `<stem>_vi.<n>.<ext>` when that exists — so whoever writes it never overwrites. Write it as one task (`action: A19`, `cell: middle.write`, `parallel_group: t1`, `files: <that output path>`) in a task file under `<repo>/.claude/claude/translate-runs/<stamp>/`, and follow "The lead's procedure for one Codex line" in references/models.md, "Routing", with `--tasks` that file and `--base` its folder; the brief names the source, the output path and Principles #1–#2. A `codex` line means the role writes that output file, and Step 6 below is skipped — one writer only. A `claude` line: translate here, as below. A `wind-down`, `stop` or `invalid` line: nothing is translated — report its `reason` and stop.

## Step 5 — (reserved) — verify nothing structural was dropped

Sanity-check: same headings/sections/code blocks present; identifiers untouched.

## Step 6 — Write the output file (the only mutation)

- Filename: insert `_vi` **before the last extension**: `<stem>_vi.<ext>`, in the **same directory** as the source.
  - `readme.md` → `readme_vi.md`
  - `spec.txt` → `spec_vi.txt`
  - `a.design.md` → `a.design_vi.md`
  - no extension (`NOTES`) → `NOTES_vi`
- If `<stem>_vi.<ext>` already exists → never overwrite: write `<stem>_vi.<n>.<ext>` and say so.
- Never edit the original file.

## Step 7 — Chat summary (4–6 lines)

```
Nguồn:  <resolved-path>  (ngôn ngữ: EN | JP | mixed)
Đích:   <stem>_vi.<ext>
Giữ nguyên (vie-non-trans): {vài ví dụ đáng chú ý}
JP giữ + gloss: {số lượng / vài ví dụ 編集中 (Editing)}
```

## Edge cases

| Case | Handling |
|---|---|
| Missing arg | Rule from the conversation per `/ktkit:self-decide`; nothing points at one file → STOP and say so. |
| Path does not exist | STOP, report wrong path. |
| User names a different file afterwards | Translate that one too; the earlier output stays unless they say to delete it. |
| Binary file (docx/xlsx/pdf) | STOP; for images suggest `translate-image`. |
| Source code file | Decline VI translation (repo rule); explain. |
| Pure-English file (no JP) | Still translate EN prose → VI, keep identifiers. |
| Output `_vi` already exists | Never overwrite: write `<stem>_vi.<n>.<ext>` and say so. |
| Very large file | Translate fully, no truncation; batch internally if needed, drop nothing. |
| Ambiguous JP "is it a proper noun?" | Fixed label/status/enum/identifier → keep + gloss; prose → translate straight. When unsure on a business noun, prefer keep + gloss. |

## Reference

This skill writes its output **beside the source file**, so it is the one skill in this plugin that
needs no artifact directory: there is nothing to create under `<repo-root>/.claude/claude/` and no
preflight to run. Every other skill here follows that layout rule instead.
