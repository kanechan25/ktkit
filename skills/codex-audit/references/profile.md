# Repository profile — `<repo>/.claude/claude/codex-audit.json`

Optional. With no profile the audit uses the repository's code at the pin and its artifact root `<repo>/.claude/claude/`, and nothing else. A profile adds to those defaults; it never needs to repeat them. List keys add to the defaults, scalar keys replace them. Relative paths are relative to the repository root; `~` is expanded. An unknown key is refused, so a typo never passes silently. Keys starting with `_` are comments.

| Key | Type | Default | Use it when |
| --- | --- | --- | --- |
| `sources` | list of `{label, path, note}` | none | The repository has sources of truth outside its code: an exported spec, a wiki dump, a decision log. Each becomes one line of the brief's Sources section and an evidence root. `note` says how to read it ("read-only", "may be stale; code at the pin wins") |
| `target_roots` | list of paths | repository + artifact root | Documents live in a folder outside the repository |
| `refuse_roots` | list of paths | audit folders, `.claude/skills`, `.claude/hooks`, `.claude/agents`, run folders of other ktkit skills | A folder must never be audited (an export, generated docs) |
| `refuse_names` | list of file names | none | A run-state or ledger file name must never be audited |
| `evidence_roots` | list of paths | artifact root + sources + target roots | Codex may cite files on disk under another folder |
| `protected_roots` | list of paths | `<repo>/.claude/` + artifact root | The gate should also prove that another folder did not change |
| `default_mode` | `overwrite` \| `keep-marker` \| `strike` | `overwrite` | The repository prefers visible traces |
| `max_rounds` | integer | 4 | Allow more or fewer debate rounds (round 1 included) |
| `min_overlap` | integer | 20 | Characters a Claim or Change cell must share with the line it accounts for |
| `lang` | string | the target's language | Force one language for corrected prose |
| `launcher` | `exec` \| `orca` | `exec` | Every audit of this repository runs as an Orca worker |
| `find_since_minutes` | integer | 120 | Window of `find` |

The agent dispatched before a costly ruling is not configured here: it comes from the `resolver-code` and `resolver-business` slots of `scripts/agents.py`, which a repository maps in its own agent map file.

## Example

An invented repository whose specifications are exported to a sibling folder, with an architecture decision log inside the repository:

```json
{
  "_comment": "codex-audit profile",
  "sources": [
    {"label": "Spec export", "path": "../acme-specs/export", "note": "read-only; the newest export wins"},
    {"label": "Decision log", "path": "docs/adr", "note": "may be stale; code at the pin wins"}
  ],
  "refuse_roots": ["../acme-specs/export"],
  "refuse_names": ["run-state.yaml"],
  "default_mode": "keep-marker"
}
```
