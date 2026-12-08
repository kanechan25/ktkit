#!/usr/bin/env python3
"""Hand one task to the Codex engine: compose its brief, and check what comes back.

The X transport is `codex exec` run by the lead from Bash (`references/models.md`,
"Engine `codex`"). Codex never sees ktkit's skills, so the role it plays travels
inside the brief: the role contract from `codex/skills/ktkit-<role>/SKILL.md` is
embedded verbatim at the top (layer L0), with `${CLAUDE_PLUGIN_ROOT}` replaced
by this plugin's absolute path. Under it come a header -- task, cell, engine,
profile, attempt, and `role file:` when the repository has its own role -- a
`rules:` line, a `reply:` line, and the lead's brief unchanged.

    route.py one   --role <role> --brief <file> --task <id> [--cell <cell>]
                   [--attempt <n>] [--profile 1|2] [--repo <dir>] [--data <dir>]
                   [--base <chain-dir>] [--role-file <path>] [--out <brief file>]
                   [--last <file codex writes its last message to>] [--skills-dir <dir>]
                   [--decision]    cell, profile, attempt, role file and -o file from the task's last plan row
    route.py check --role <role>                   the reply on stdin -> OK, or UNPARSEABLE (exit 1)
    route.py show  --base <chain-dir> [--repo <dir>] [--json]
    route.py plan  --base <chain-dir> --group <g> [--engine claude|codex|auto] [--profile 1|2]
                   [--tight <pct>] [--margin <points>] [--wind-down <pct>] [--after-probe]
                   [--readings <json file>] [--codex-callable auto|yes|no] [--repo <dir>] [--data <dir>]
                   [--tasks <task file>] [--transport o] [--keep-open] [--challenge] [--balance pace|percent]
    route.py fallback --base <chain-dir> --task <id> --exit <status> [--group <g>] [--attempt <n>] [--key <key>]
                   [--role <role>] [--reply-file <file>] [--stderr-file <file>] [--no-diff] [--read-only]
    route.py run   --base <chain-dir> --group <g> --briefs <dir> [--tasks <task file>] [--only <t,...>]
                   [--parallel <n>] [--timeout <s>] [--remote <r> --branch <b>] [--repo <dir>] [--data <dir>]
    route.py vcs   --repo <dir> --snapshot [--remote <r> --branch <b>]
    route.py vcs   --repo <dir> --since <sha> [--started <epoch>] [--remote <r> --branch <b> --remote-sha <sha>]
                   [--ignore <sha> ...]

`plan` decides, for every task of one `parallel_group` in `<chain-dir>/execution.yml`,
which engine runs it and how, from one quota snapshot (references/models.md,
"Classes" and "Routing"), and prints one JSON line per task. It is the only source
of a Codex command line. With the engine mode `claude` -- the plugin's default --
it routes nothing and no skill calls it. Each decision is appended to
`<chain-dir>/route.jsonl`; `cost_log.py render` reports them.

`fallback` records and prints the 9.8 contract's answer after one Codex call.
`run` (8.2.0) does, for every `codex` line of a group's latest plan, what the lead
did in six commands: register (`dispatch_log.py`), compose (`one --decision`),
snapshot a writer, call `codex exec` (up to `--parallel` at once, writers in the
plan's `after` order), record (`cost_log.py codex`), rule (`fallback`) and check
a writer (`vcs`) -- then prints one JSON line per task: `outcome` `stands`,
`claude` (rerun it once on Claude with the verdict's `claude_cell` and
`claude_agent`), `paused`, `not-run` or `already-run`. A quota refusal stops
the lines not yet started. It must run outside the Bash sandbox, like any call.
`vcs` is the lead-side evidence a worker committed or pushed: it prints
`VIOLATION` (exit 1) when HEAD moved past `--since`, or the remote ref moved.

`one` prints the brief (or writes it to --out) and then, on its last line, the
`codex exec` command for the cell on the codex engine, from `models.py argv`:
the brief goes on stdin, the rollout is kept (no `--ephemeral`), read-only roles
run `-s read-only`, roles that edit run `-s workspace-write`. A worker brief
missing one of the five slots is refused (`MISSING-SLOT`, exit 2): the lead
completes it first. A slot is a line `files: <text>`, or `files:`, `## files` or
`**files**` alone with its text on the lines under it; a slot with no text, or
given twice, is missing, and `test: none -- <why>` fills the test slot of a task
with nothing to test first. `${CLAUDE_PLUGIN_ROOT}` is made absolute in the
contract and in the brief. Without `--base` there is no run directory, so the
contract's checkpoint rules are dropped rather than sent with `<chain-dir>` in
them, and the header says `checkpoint: none`.

`show` prints the two quota readings a routing decision would read -- Claude's
from `quota.py --json`, Codex's from `codex_quota.py` -- the engine mode in
force, and the source of each value. `show` decides nothing.

When a Codex call goes wrong (contract for the step that wires it; nothing
here runs a call):

    Codex refuses the model                 the same cell, engine claude, `fallback_from: codex`
    exit status not 0, or no diff from an   one rerun on claude, `fallback_from: codex`; not an
    editing role                            escalation -- the cell and the attempt count stay

`fallback()` below is that table as code.

Roles: worker, bulk-edit, reviewer, critic, resolver, translate, reader (a wave agent of docs-review or
spec-recon that only reads, its own agent file carried as the role file).

Stdlib only, Python 3.9.
"""
import argparse
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

ROLES = {
    # role: (default cell, codex sandbox)
    "worker": ("junior", "workspace-write"),
    "bulk-edit": ("junior", "workspace-write"),
    "reviewer": ("senior", "read-only"),
    "critic": ("senior", "read-only"),
    "resolver": ("junior.find", "read-only"),
    "translate": ("middle.write", "workspace-write"),
    "reader": ("middle.find", "read-only"),
    "analyst": ("middle.find", "read-only"),
}
# The agents of the docs-review and spec-recon waves that only read and return rows with citations: one of them
# may run on Codex as `reader`, its own agent file carried as the role file (8.1.0). Every judge on `senior`,
# the runtime probe (a live system) and the forge probe (a token, the network) never leave Claude.
READER_AGENTS = frozenset((
    "docs-review-checklist", "docs-review-claims", "docs-review-coverage", "docs-review-evidence",
    "docs-review-mapper", "docs-review-requirement", "docs-review-verify",
    "spec-recon-probe-code", "spec-recon-probe-artifact", "spec-recon-state-extract", "spec-recon-gap-design",
))
# Every other agent this plugin ships stays on Claude whatever the task says (judges, live and forge probes,
# the guard); escalation-resolver is the chain's own A02 resolver and keeps its resolver contract.
PLUGIN_AGENTS = frozenset(os.path.splitext(n)[0] for n in os.listdir(os.path.join(ROOT, "agents"))
                          if n.endswith(".md")) if os.path.isdir(os.path.join(ROOT, "agents")) else frozenset()
CLAUDE_ONLY_AGENTS = PLUGIN_AGENTS - READER_AGENTS - {"escalation-resolver"}


def reader_file(name):
    """The plugin's own agent file of an allowed reader, or None."""
    if name not in READER_AGENTS:
        return None
    path = os.path.realpath(os.path.join(ROOT, "agents", name + ".md"))
    return path if path.startswith(os.path.realpath(ROOT) + os.sep) and os.path.isfile(path) else None


SLOTS = ("files", "interfaces", "acceptance", "test", "verify")
RULES = "rules: no commit, no push, no branch, no stash -- the lead commits; change nothing outside the brief"
REPLY_LINE = "reply: exactly the format at the top of this brief, and nothing else"

D = r"\s+[—-]\s+"
CITE = r".*?\S:\d+"                         # a path:line; the path may hold spaces
REPLY = {
    "worker": re.compile(r"\A(?:DONE:\s+\S+%sfiles:\s+.+%sverify:\s+PASS|FAILED:\s+\S+%sverify:\s+.+%s.+"
                         r"|BLOCKED:\s+\S+%smissing:\s+.+%s.+|PAUSED:\s+\S+%snext:\s+.+%s(?:wind-down|paused))\Z"
                         % (D, D, D, D, D, D, D, D)),
    "bulk-edit": re.compile(r"\A(?:EDITED:\s+\d+ files%sverify:\s+PASS|FAILED:\s+\d+ files edited%sverify:\s+.+%s.+"
                            r"|BLOCKED:\s+missing:\s+.+%s.+)\Z" % (D, D, D, D)),
    "translate": re.compile(r"\A(?:TRANSLATED:\s+.+?%s\d+ lines%skept:\s+\d+ technical tokens"
                            r"|BLOCKED:\s+missing:\s+.+%s.+)\Z" % (D, D, D)),
}
# The resolver's three lines, as agents/escalation-resolver.md publishes them -- every field, not a prefix.
RESOLVER = (
    re.compile(r'\ARESOLVED:\s+.+?%s%s(?:\s*[,;]\s*%s)*%s".+"\Z' % (D, CITE, CITE, D)),
    re.compile(r"\AUNRESOLVED:\s+tried\s+.+\s+with terms\s+.+%snothing addresses it\.?\Z" % D),
    re.compile(r"\AEXTERNAL:\s+.+%sthe answer depends on it because\s+.+\Z" % D),
)
EXTRA_QUESTIONS = re.compile(r"\AEXTRA-QUESTIONS:\s+\d+ more were passed; dispatch them separately\.?\Z")
BULLET = re.compile(r"\A[-*]\s+.*\S:\d+")   # a bullet line carries its own path:line
FINDING = re.compile(r"\AFINDING:\s+(HIGH|MEDIUM|LOW)%s(%s)%s.+\Z" % (D, CITE, D))
VERDICT = re.compile(r"\AVERDICT:\s+(?:APPROVE|CHANGES%s(\d+) findings)\Z" % D)
READER_DONE = re.compile(r"\AREADER:\s+DONE%srows:\s+\d+\Z" % D)
READER_BLOCKED = re.compile(r"\AREADER:\s+BLOCKED%smissing:\s+.+%s.+\Z" % (D, D))
ANALYST_DONE = re.compile(r"\AANALYST:\s+DONE%srows:\s+(\d+)\Z" % D)
ANALYST_BLOCKED = re.compile(r"\AANALYST:\s+BLOCKED%smissing:\s+.+%s.+\Z" % (D, D))
PATHLINE = r"[^,]*?\S:\d+(?:-\d+)?"         # like CITE, the path may hold spaces; a comma ends it
ANALYST_FINDING = re.compile(r"\AFINDING:\s+\S.*?%s(?:%s(?:,\s*%s)*|cmd:\s+\S.*?\s=>\s+\S.*)\Z" % (D, PATHLINE, PATHLINE))
ANALYST_MAX = 40
CRITIC = (re.compile(r"\AOBJECTION:\s+.+%s.+\Z" % D), re.compile(r"\AALTERNATIVE:\s+.+\Z"),
          re.compile(r"\AWRONG-IF:\s+.+\Z"), re.compile(r"\AVERDICT:\s+(?:UPHOLD|OVERTURN|UNDECIDED)\Z"))


def resolver_ok(lines):
    """The resolver contract: one of three full lines; after RESOLVED at most five bullets with a path:line;
    an `EXTRA-QUESTIONS` line may close it."""
    if lines and EXTRA_QUESTIONS.match(lines[-1]):
        lines = lines[:-1]
    if not lines:
        return False
    kind = next((i for i, p in enumerate(RESOLVER) if p.match(lines[0])), None)
    if kind is None:
        return False
    rest = lines[1:]
    if kind != 0:
        return not rest
    return len(rest) <= 5 and all(BULLET.match(l) for l in rest)


def contract_path(role):
    return os.path.join(ROOT, "codex", "skills", "ktkit-%s" % role, "SKILL.md")


def contract(role):
    """The role contract's body -- frontmatter dropped -- with the plugin root made absolute."""
    text = io.open(contract_path(role), encoding="utf-8").read()
    if text.startswith("---\n"):
        text = text.split("\n---\n", 1)[1]
    return text.replace("${CLAUDE_PLUGIN_ROOT}", ROOT).strip() + "\n"


_NAMES = "|".join(SLOTS)
SLOT_COLON = re.compile(r"^\s*(?:#+\s*|[-*]\s*)?\**(%s)\**\s*:\s*(.*)$" % _NAMES, re.I)
SLOT_HEADING = re.compile(r"^\s*(?:#+\s*\**(%s)\**|\*\*(%s)\*\*)\s*$" % (_NAMES, _NAMES), re.I)


def slot_values(brief):
    """{slot: [text, ...]} of a brief. A slot is a line `files: <text>`, or `files:`, `## files` or `**files**`
    alone, whose text is the lines under it up to the next slot or heading. A slot given twice keeps both."""
    values, current = {}, None
    for line in brief.splitlines():
        m = SLOT_COLON.match(line)
        h = None if m else SLOT_HEADING.match(line)
        if m or h:
            current = (m.group(1) if m else (h.group(1) or h.group(2))).lower()
            values.setdefault(current, []).append((m.group(2) if m else "").strip())
            continue
        if re.match(r"^\s*#", line):
            current = None
            continue
        if current and line.strip():
            values[current][-1] = (values[current][-1] + " " + line.strip()).strip()
    return values


def missing_slots(brief):
    """The five slots a brief does not fill: absent, given with no text, or given twice. `test: none -- <why>` fills
    the test slot of a task with nothing to test first; a bare `none` does not."""
    values = slot_values(brief)
    gone = []
    for s in SLOTS:
        texts = values.get(s) or []
        if len(texts) != 1 or not texts[0]:
            gone.append(s)
        elif s == "test" and re.match(r"(?i)\Anone\b", texts[0]) and not re.match(r"(?i)\Anone\s+[—-]+\s+\S", texts[0]):
            gone.append(s)                  # `none` must say why: `none — <why>`
    return gone


CHECKPOINT = re.compile(r"\n## Checkpoint rules.*?(?=\n## |\Z)", re.S)


MD_LINK = re.compile(r"\[([^\]\n]*)\]\(\s*<?([^)>\n]*?)>?\s*\)")
LINE_ANCHOR = re.compile(r"(\S)#L(\d+)(?:-L(\d+))?\b")
HAS_LINE = re.compile(r"\S(?::|#L)\d+")


def _unlink(m):
    text, target = m.group(1), m.group(2)
    if target.startswith("file://"):
        target = target[len("file://"):]
    target = urllib.parse.unquote(target)
    return target if HAS_LINE.search(target) or not HAS_LINE.search(text) else text


def bare_citations(line):
    """A citation as a bare `path:line`: a global rule (an `AGENTS.md` or a `CLAUDE.md` Codex reads) can make it
    a markdown link `[a.ts:12](/abs/a.ts:12)`, put it in backticks or write a `#L12` anchor. Only the check reads
    this form; the lead gets the reply as written."""
    line = MD_LINK.sub(_unlink, line).replace("`", "")
    return LINE_ANCHOR.sub(lambda m: "%s:%s%s" % (m.group(1), m.group(2), "-" + m.group(3) if m.group(3) else ""), line)


def check(role, reply):
    """True when `reply` follows the role's reply format, every field of it, its citations read bare."""
    lines = [bare_citations(l.strip()) for l in (reply or "").splitlines() if l.strip()]
    if not lines:
        return False
    if role == "reviewer":
        if not VERDICT.match(lines[-1]):
            return False
        findings = lines[:-1]
        if not all(FINDING.match(l) for l in findings):
            return False
        m = VERDICT.match(lines[-1])
        serious = [l for l in findings if FINDING.match(l).group(1) in ("HIGH", "MEDIUM")]
        if m.group(1) is None:
            return not serious                # APPROVE only with no HIGH or MEDIUM finding
        return bool(serious) and int(m.group(1)) == len(findings)
    if role == "critic":
        return len(lines) == 4 and all(p.match(l) for p, l in zip(CRITIC, lines))
    if role == "resolver":
        return resolver_ok(lines)
    if role == "reader":
        # The role file's own output, then one closing line. BLOCKED is well-formed (and is not a result:
        # `fallback` reruns it on Claude). DONE needs real output above it: with `rows: n` > 0 at least
        # one line of it cites a `path:line` -- a reply that only counts what it wrote is not the output.
        if any(READER_DONE.match(l) or READER_BLOCKED.match(l) for l in lines[:-1]):
            return False
        if READER_BLOCKED.match(lines[-1]):
            return True
        m = READER_DONE.match(lines[-1])
        if not m or len(lines) < 2:
            return False
        rows = int(re.search(r"rows:\s+(\d+)", lines[-1]).group(1))
        return rows == 0 or any(re.search(r"\S:\d+", l) for l in lines[:-1])
    if role == "analyst":
        # An optional SUMMARY first, then FINDING lines that each cite a path:line or a command's output,
        # then the closing line; `rows` counts the findings. BLOCKED is well-formed but no result.
        if len(lines) == 1 and ANALYST_BLOCKED.match(lines[0]):
            return True
        m = ANALYST_DONE.match(lines[-1])
        body = lines[:-1]
        if body and body[0].startswith("SUMMARY:"):
            if not body[0][len("SUMMARY:"):].strip():
                return False
            body = body[1:]
        return bool(m) and all(ANALYST_FINDING.match(l) for l in body) and int(m.group(1)) == len(body) \
            and len(body) <= ANALYST_MAX
    if not REPLY[role].match(lines[0]):
        return False
    rest = lines[1:]
    if role == "translate":
        return not rest
    return len(rest) <= 5 and all(BULLET.match(l) for l in rest)


def fallback(exit_status, stderr="", diff=True, editing=True):
    """What the lead does after one Codex call: None when the result stands, else the rerun on claude."""
    refused = re.search(r"model\b.*\b(not (supported|found|available)|does not exist|unknown|invalid)",
                        stderr or "", re.I)
    if refused:
        return {"engine": "claude", "fallback_from": "codex", "reason": "model refused", "escalation": False}
    if exit_status != 0 and QUOTA_ERROR.search(stderr or ""):
        # A refusal for quota is Codex `out` until a newer reading says otherwise (ĐP §6.2).
        return {"engine": "claude", "fallback_from": "codex", "reason": "quota", "escalation": False}
    if exit_status != 0:
        return {"engine": "claude", "fallback_from": "codex", "reason": "exit %d" % exit_status, "escalation": False}
    if editing and not diff:
        return {"engine": "claude", "fallback_from": "codex", "reason": "no diff", "escalation": False}
    return None


def decision_of(base, task):
    """The last `plan` row for a task in <base>/route.jsonl, or None."""
    rows = [r for r in read_jsonl(os.path.join(base, "route.jsonl")) if r.get("kind") == "route" and r.get("task") == task]
    return rows[-1] if rows else None


def discovered_dirs(repo):
    """Skill directories `codex exec` was seen to load (probe N1, ~/.agents/skills and <repo>/.agents/skills)."""
    out = [os.path.realpath(os.path.expanduser("~/.agents/skills"))]
    if repo:
        out.append(os.path.realpath(os.path.join(repo, ".agents", "skills")))
    return out


def skill_line_for(role, skills_dir=None, repo=None):
    """`$ktkit-<role>` when the brief may name the role instead of embedding it, else None (L0).

    Only when the L2 copy of that role is current (`codex_setup.py skill-line`), and only for a
    contract with nothing left to fill in: an installed copy keeps `${CLAUDE_PLUGIN_ROOT}` and
    `<chain-dir>` literal, which only the embedded text gets resolved -- so the worker, whose
    checkpoint rules hold both, always travels as L0.
    """
    raw = io.open(contract_path(role), encoding="utf-8").read()
    if "${CLAUDE_PLUGIN_ROOT}" in raw or "<chain-dir>" in raw:
        return None
    if skills_dir and os.path.realpath(os.path.expanduser(skills_dir)) not in discovered_dirs(repo):
        return None                         # a copy Codex was never shown to load: keep the embedded text
    try:
        import codex_setup
        return codex_setup.skill_line(role, skills_dir)
    except Exception:                                            # noqa: BLE001
        return None


def cmd_one(a):
    import models
    cell, sandbox = ROLES[a.role]
    cell = a.cell or cell
    row = None
    if a.decision:
        if not a.base:
            print("NO-BASE  --decision reads <chain-dir>/route.jsonl: pass --base")
            return 2
        row = decision_of(a.base, a.task)
        if not row or row.get("engine") != "codex":
            print("NO-DECISION  the last plan row of %s does not send it to codex -- run `route.py plan` first" % a.task)
            return 2
        # The brief and the command come from the decision itself: the same cell, profile, pair and files.
        if row.get("role") and row["role"] != a.role:
            print("ROLE-MISMATCH  the plan sends %s as role %s, not %s -- use the decision's role"
                  % (a.task, row["role"], a.role))
            return 2
        cell, sandbox = row["cell"], row.get("sandbox") or sandbox
        a.profile, a.attempt = row.get("profile") or a.profile, str(row.get("attempt") or a.attempt)
        a.last = a.last or row.get("last")
        if row.get("role_file") and not a.role_file:
            a.role_file = row["role_file"]
    brief = io.open(a.brief, encoding="utf-8").read()
    if a.role == "reader":
        if not a.role_file or not os.path.isfile(a.role_file):
            print("NO-ROLE-FILE  a reader carries its agent file: --role-file agents/<agent>.md")
            return 2
        name = os.path.splitext(os.path.basename(a.role_file))[0]
        if reader_file(name) is None or os.path.realpath(a.role_file) != reader_file(name):
            print("NOT-A-READER  %s is not the plugin's own file of a reader that may leave Claude "
                  "(references/models.md, \"Wave routing\")" % a.role_file)
            return 2
    if a.role == "worker":
        gone = missing_slots(brief)
        if gone:
            print("MISSING-SLOT  %s -- complete the brief before handing it to any worker" % ", ".join(gone))
            return 2
    ctx = models.Context(a.repo, a.profile, a.data, orchestrate=None if row else a.orchestrate)
    if row and ctx.orchestrate != (row.get("orchestrate") or "tier"):
        print("MODE-CHANGED  the plan was made under orchestrate %s; orchestrate is now %s (source: %s) -- plan the "
              "group again" % (row.get("orchestrate") or "tier", ctx.orchestrate, ctx.orchestrate_source))
        return 2
    try:
        r = ctx.effective(cell, "codex")
    except KeyError as exc:
        print("NO-CELL  %s" % exc.args[0])
        return 2
    body = contract(a.role)
    layer = "L0"
    line = skill_line_for(a.role, a.skills_dir, a.repo)
    if line:
        # L2: the installed copy matches this plugin's version, so naming the skill replaces the text (RB53).
        body, layer = line + "\n", "L2"
    head = ["task: %s · cell: %s · engine: codex · model: %s · effort: %s · profile: %d · attempt: %s"
            % (a.task, r["cell"], r["model"], r["effort"], r["profile"], a.attempt)]
    if row and row.get("key"):
        head.append("key: %s run: %s" % (row["key"], os.path.abspath(a.base)))
    if a.base:
        body = body.replace("<chain-dir>", os.path.abspath(a.base))
    elif "<chain-dir>" in body:
        # No run directory, no checkpoint file: the rules that write one are dropped, never sent half-filled.
        body = CHECKPOINT.sub("", body).rstrip() + "\n"
        head.append("checkpoint: none -- no run directory; ignore any PAUSED reply")
    brief = brief.replace("${CLAUDE_PLUGIN_ROOT}", ROOT)
    if a.role == "reader":
        # L0 for the role too: the agent file's body travels in the brief, so Codex needs no Claude agent
        role_text = io.open(a.role_file, encoding="utf-8").read()
        if role_text.startswith("---\n"):
            role_text = role_text.split("\n---\n", 1)[1]
        body += "\n## Role file — %s\n\n%s\n" % (os.path.basename(a.role_file),
                                                 role_text.replace("${CLAUDE_PLUGIN_ROOT}", ROOT).strip())
    elif a.role_file:
        head.append("role file: %s -- read it; where it disagrees with the contract above, the contract's reply "
                    "format wins" % os.path.abspath(a.role_file))
    head += [RULES, REPLY_LINE]
    text = body + "\n---\n\n" + "\n".join(head) + "\n\n" + brief.rstrip("\n") + "\n"
    last = a.last or os.path.join(os.path.abspath(a.base or "."), "codex-%s-a%s.last" % (a.task, a.attempt))
    argv = models.codex_argv(r["model"], r["effort"], ctx.repo, last, sandbox)
    if row and argv != row.get("argv"):
        print("DECISION-MISMATCH  the command composed now differs from the plan's -- plan the group again")
        return 2
    if a.out:
        io.open(a.out, "w", encoding="utf-8").write(text)
        print("BRIEF  %s (%d chars, contract %d chars, %s)" % (a.out, len(text), len(body), layer))
    else:
        sys.stdout.write(text + "\n")
    print(" ".join(shlex.quote(x) for x in argv) + (" < %s" % shlex.quote(a.out) if a.out else ""))
    return 0


def cmd_check(a):
    reply = sys.stdin.read()
    if check(a.role, reply):
        print("OK")
        return 0
    first = next((l.strip() for l in reply.splitlines() if l.strip()), "")
    print("UNPARSEABLE  first line: %r" % first[:120])
    return 1


def claude_reading():
    """{state, percent, kind, minutes, resets_at, age_seconds, credential, reason, source} from `quota.py --json`.

    `percent` is the highest `active` row, and only when quota.py says OK. A cached
    reading (STALE) keeps its number in `last_percent` and `percent` is None, as on
    the Codex side; SKIP keeps quota.py's own reason.
    """
    out = {"percent": None, "last_percent": None, "kind": None, "minutes": None, "resets_at": None,
           "age_seconds": None, "credential": None, "source": "quota.py --json"}
    try:
        p = subprocess.run([sys.executable, os.path.join(HERE, "quota.py"), "--json"],
                           capture_output=True, text=True, timeout=20)
        data = json.loads(p.stdout or "null")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return dict(out, state="SKIP", reason="quota.py unreadable: %s" % exc.__class__.__name__)
    if not isinstance(data, dict):
        return dict(out, state="SKIP", reason="quota.py --json printed no object")
    status = data.get("status") if data.get("status") in ("OK", "STALE", "SKIP") else "SKIP"
    out.update(age_seconds=data.get("age_seconds") if isinstance(data.get("age_seconds"), (int, float)) else None,
               credential=data.get("credential_source") if isinstance(data.get("credential_source"), str) else None)
    if status == "SKIP":
        why = data.get("reason") if isinstance(data.get("reason"), str) else "quota.py status %s" % data.get("status")
        return dict(out, state="SKIP", reason=why)
    rows = data.get("limits") if isinstance(data.get("limits"), list) else []

    def live(w):
        # A window whose reset has passed (a cached payload can still say `active`) is history.
        m = w.get("minutes")
        return not (isinstance(m, (int, float)) and not isinstance(m, bool) and m <= 0)
    numbered = [w for w in rows if isinstance(w, dict) and isinstance(w.get("percent"), (int, float))
                and not isinstance(w.get("percent"), bool) and live(w)]
    active = [w for w in numbered if w.get("active") is True] or numbered
    if not active:
        return dict(out, state="SKIP", reason="no live row in quota.py --json")
    top = max(active, key=lambda w: w["percent"])
    out.update(kind=top.get("kind"), minutes=top.get("minutes"), resets_at=top.get("resets_at"))
    if status == "STALE":
        return dict(out, state="STALE", last_percent=top["percent"],
                    reason="quota.py served a cached reading %ss old" % out["age_seconds"])
    return dict(out, percent=top["percent"], state="OK", reason=None)


def cmd_show(a):
    import codex_quota
    import models
    c = claude_reading()
    q = codex_quota.read()
    ctx = models.Context(a.repo, None, a.data, engine=a.engine)
    out = {"mode": ctx.engine, "mode_source": ctx.engine_source, "claude": c, "codex": q,
           "orchestrate": ctx.orchestrate, "orchestrate_source": ctx.orchestrate_source,
           "balance": ctx.balance, "balance_source": ctx.balance_source}
    if a.json:
        print(json.dumps(out, sort_keys=True))
        return 0
    print("Orchestrate: %s (source: %s) · balance: %s (source: %s)" % (ctx.orchestrate, ctx.orchestrate_source,
                                                                      ctx.balance, ctx.balance_source))
    print("Engine mode: %s (source: %s)%s" % (ctx.engine, ctx.engine_source,
                                              " -- nothing is routed to Codex" if ctx.engine == "claude" else ""))
    for name, r in (("Claude", c), ("Codex", q)):
        pct = "%s%%" % r["percent"] if r.get("percent") is not None else (
            "unknown (last %s%%)" % r["last_percent"] if r.get("last_percent") is not None else "unknown")
        why = r.get("reason") or "%s window, resets %s" % (r.get("kind") or "%s-minute" % r.get("window_minutes"),
                                                         r.get("resets_at"))
        print("%-7s %s · %s · %s · source: %s" % (name + ":", pct, r.get("state"), why, r.get("source")))
    return 0


# ---------------------------------------------------------------- routing (G11, G12)

# Each action's class (references/models.md, "Classes"; ĐP §5). `script` and `session` produce no engine
# dispatch. A12 is `pin` when the repository has its own reviewer, `cross` otherwise and as the second eye;
# A22 is `pin` as the lead's own ruling and `cross` as the independent critic (`variant: critic`).
CLASSES = {
    "A01": "script", "A02": "spill", "A03": "spill", "A04": "pin", "A05": "pin", "A06": "pin", "A07": "pin",
    "A08": "share", "A09": "share", "A10": "script", "A11": "pin", "A12": "cross", "A13": "share", "A14": "pin",
    "A15": "pin", "A16": "pin", "A17": "pin", "A18": "pin", "A19": "spill", "A20": "pin", "A21": "share",
    "A22": "pin", "A23": "session", "A24": "cross", "A25": "share",
}
# The Codex role contract that carries each action, and whether it only reads.
ACTION_ROLE = {"A02": "resolver", "A03": "resolver", "A08": "worker", "A09": "worker", "A13": "worker",
               "A21": "bulk-edit", "A19": "translate", "A12": "reviewer", "A22": "critic", "A24": "critic",
               "A25": "analyst"}
READ_ONLY = {"A02", "A03", "A12", "A22", "A24", "A25"}
# The Claude cell of an action that is not a worker's (ĐP §5: a lookup is `junior.find`, a survey `middle.find`).
ACTION_CELL = {"A02": "junior.find", "A03": "middle.find", "A12": "senior", "A22": "senior", "A24": "senior",
               "A19": "middle.write", "A25": "middle.find"}
LEVEL_CELL = {"junior": "junior", "middle": "middle.write", "senior": "senior"}
RAISE = {"junior": "middle.write", "middle.write": "senior", "middle": "senior"}
FAIL = ("gate-fail", "guard-violation")
QUOTA_ERROR = re.compile(r"rate.?limit|usage limit|quota|too many requests|\b429\b", re.I)


def scalar(v):
    """A YAML scalar as ktkit writes it: surrounding quotes removed."""
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1]
    return v


def read_execution(base, path=None):
    """{task: fields} in file order, from the execution.yml subset ktkit writes: `T03:` then `  key: value`,
    and `attempts:` as `    - {n: 1, cell: junior, profile: 2, verdict: gate-fail, engine: codex}`.
    `attempts: []` is an empty list; quoted scalars lose their quotes."""
    path = path or os.path.join(base, "execution.yml")
    tasks, order, cur = {}, [], None
    if not os.path.isfile(path):
        return tasks, order
    for raw in io.open(path, encoding="utf-8", errors="replace"):
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip():
            continue
        top = re.match(r"^([A-Za-z0-9._-]+):\s*$", line)
        if top:
            cur = top.group(1)
            tasks[cur] = {"attempts": []}
            order.append(cur)
            continue
        if cur is None:
            continue
        item = re.match(r"^\s+-\s*\{(.*)\}\s*$", line)
        if item:
            att = {}
            for part in item.group(1).split(","):
                if ":" in part:
                    k, v = part.split(":", 1)
                    att[k.strip()] = scalar(v)
            tasks[cur]["attempts"].append(att)
            continue
        kv = re.match(r"^\s+([A-Za-z_]+):\s*(.*)$", line)
        if kv and kv.group(2):
            key, value = kv.group(1), scalar(kv.group(2))
            if key == "attempts":
                if value.replace(" ", "") != "[]":
                    tasks[cur]["_bad_attempts"] = value   # anything but `[]` is unreadable, never "no attempt"
                continue                    # `attempts: []` -- the list stays empty
            tasks[cur][key] = value
    return tasks, order


def norm_path(p):
    p = p.strip().strip("`")
    return os.path.normpath(p[2:] if p.startswith("./") else p) if p else ""


def repo_rel(path, root):
    """One spelling per file: an absolute path inside the repository becomes repository-relative."""
    if os.path.isabs(path):
        real = os.path.realpath(path)
        if real == root or real.startswith(root + os.sep):
            return os.path.relpath(real, root)
    return path


def task_files(base, fields):
    """The task's files, normalised: its `files:` key, else the `files` slot of its brief."""
    if fields.get("files"):
        return sorted({norm_path(p) for p in fields["files"].split(",") if norm_path(p)})
    brief = fields.get("brief")
    if not brief:
        return []
    path = brief if os.path.isabs(brief) else os.path.join(base, brief)
    try:
        text = io.open(path, encoding="utf-8").read()
    except OSError:
        return []
    out, inside = [], False
    for line in text.splitlines():
        head = re.match(r"^\s*(?:[#>*\-|]+\s*)*\**\s*(%s)\b\**\s*[:|]?\s*(.*)$" % "|".join(SLOTS), line, re.I)
        if head:
            inside = head.group(1).lower() == "files"
            rest = head.group(2)
            if inside and rest:
                out += path_tokens(rest)
            continue
        if inside:
            out += path_tokens(line)
    return sorted({norm_path(p) for p in out})


def path_tokens(text):
    """Every path-shaped token of a `files` slot line, extension or not (`Makefile`, `bin/run`)."""
    return [w.strip("`*") for w in re.split(r"[,\s]+", text)
            if re.match(r"\A`?[\w.][\w./-]*`?\Z", w.strip("*")) and not re.match(r"\A\d+\Z", w)]


def problems_of(fields):
    """Fields of a task the router cannot read, named -- the task is not routed, never routed by a guess."""
    import models
    out = []
    if fields.get("action") and fields["action"] not in CLASSES:
        out.append("action `%s` is not one of A01-A25" % fields["action"])
    if fields.get("cell") and fields["cell"] not in models.CELLS:
        out.append("cell `%s` is not a cell" % fields["cell"])
    if fields.get("level") and fields["level"] not in LEVEL_CELL:
        out.append("level `%s` is not junior, middle or senior" % fields["level"])
    if fields.get("engine") and fields["engine"] != "claude":
        out.append("engine `%s` -- a task may only be held on claude" % fields["engine"])
    if fields.get("role") and fields["role"] not in ROLES:
        out.append("role `%s` is not one of %s" % (fields["role"], ", ".join(sorted(ROLES))))
    if fields.get("role") == "reader" and (fields.get("action") or "A08") != "A03":
        out.append("role `reader` goes with action A03 (a read-only survey), not %s" % (fields.get("action") or "A08"))
    if fields.get("_bad_attempts"):
        out.append("attempts `%s` is neither `[]` nor a list of {key: value} items" % fields["_bad_attempts"])
    for i, att in enumerate(fields.get("attempts") or []):
        if not isinstance(att, dict):
            out.append("attempt %d is not a {key: value} item" % (i + 1))
        elif att.get("cell") and att["cell"] not in models.CELLS:
            out.append("attempt %d names cell `%s`" % (i + 1, att["cell"]))
    return out


def base_cell(fields):
    if fields.get("cell"):
        return fields["cell"]
    action = fields.get("action") or "A08"
    if action in ACTION_CELL and not fields.get("level"):
        return ACTION_CELL[action]
    return LEVEL_CELL.get(fields.get("level") or "junior", "junior")


CELL_RANK = {"junior.find": 0, "junior": 0, "middle.find": 1, "middle.write": 1, "middle": 1, "senior": 2}


SHARE_CEILING = 3


def current_cell(fields, profile, share=False):
    """The cell the next attempt runs on, counting only the attempts made on `profile`: the level's cell,
    raised after two failures on one cell; None past the `senior` ceiling. Attempts of another profile stay
    in the record and do not count (a rerun on another profile starts again at the level's cell).

    Under orchestrate share (8.2.0) there is no table to climb: `level` and `cell` are not read, the cell is
    the action's (it only names the role and what it may write), and the task ends after SHARE_CEILING
    failures, whatever profile they ran on -- without the table the profile decides nothing."""
    here = [a for a in fields.get("attempts") or [] if str(a.get("profile")) == str(profile)]
    if share:
        fails = [a for a in fields.get("attempts") or [] if a.get("verdict") in FAIL]
        return None if len(fails) >= SHARE_CEILING else base_cell({"action": fields.get("action")})
    cell = base_cell(fields)
    if fields.get("cell"):
        # An explicit cell is the caller's schedule (the BUG lane's attempt 3 on `senior`): never raised here;
        # two failures on it in this profile end the task only when it is `senior`.
        fails = [a for a in here if a.get("cell") == fields["cell"] and a.get("verdict") in FAIL]
        return None if fields["cell"] == "senior" and len(fails) >= 2 else fields["cell"]
    if here and here[-1].get("cell") and CELL_RANK.get(here[-1]["cell"], 0) >= CELL_RANK.get(cell, 0):
        cell = here[-1]["cell"]             # the cell this profile's attempts had reached -- never below the level
    while True:
        fails = [a for a in here if a.get("cell") == cell and a.get("verdict") in FAIL]
        if len(fails) < 2:
            return cell
        cell = RAISE.get(cell)
        if cell is None:
            return None


def finite_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v not in (float("inf"), float("-inf"))


def fresh(reading, side, now=None):
    """A reading made safe before any rule reads it: non-finite numbers dropped, and an `OK` reading whose
    window has already reset marked `STALE` -- its percent describes a window that is over."""
    r = dict(reading) if isinstance(reading, dict) else {}
    for k in ("percent", "minutes", "resets_at", "window_minutes"):
        if k in r and not finite_number(r[k]):
            r[k] = None
    now = now if now is not None else time.time()
    left = r.get("minutes") if side == "claude" else (
        (r["resets_at"] - now) / 60.0 if finite_number(r.get("resets_at")) else None)
    if r.get("state") == "OK" and left is not None and left <= 0:
        r.update(state="STALE", last_percent=r.get("percent"), percent=None)
    return r


def quota_state(reading, side, tight, wind_down, callable_=True):
    """(state, note): ok / tight / out for Claude; ok / tight / out / unknown for Codex."""
    r = reading if isinstance(reading, dict) else {}
    pct = r.get("percent")
    number = isinstance(pct, (int, float)) and not isinstance(pct, bool) and pct == pct
    reset = (r.get("minutes") if side == "claude" else
             ((r.get("resets_at") - time.time()) / 60.0 if isinstance(r.get("resets_at"), (int, float))
              and not isinstance(r.get("resets_at"), bool) else None))
    if isinstance(reset, (int, float)) and not isinstance(reset, bool) and reset <= 0 and r.get("state") == "OK":
        # a reading whose window has already reset (a readings file, a cached payload) says nothing of now
        r = dict(r, state="STALE")
    if side == "claude":
        if r.get("state") != "OK" or not number:
            return "ok", "Claude reading %s -- treated as ok; the wind-down gate still watches" % (r.get("state") or "SKIP")
        if pct >= wind_down:
            return "out", "Claude at %s%%" % pct
        return ("tight" if pct >= tight else "ok"), None
    if not callable_:
        return "out", "Codex is not callable here"
    if r.get("reached"):
        return "out", "Codex rate limit reached (%s)" % r.get("reached")
    if r.get("state") != "OK" or not number:
        return "unknown", "Codex reading %s" % (r.get("state") or "SKIP")
    # The reading is the higher of the live windows (the 5-hour one and the weekly one): either near its
    # limit sends everything back to Claude, the same wind-down line Claude has.
    if pct >= wind_down:
        return "out", "Codex at %s%% of its %s window" % (pct, r.get("window") or "current")
    return ("tight" if pct >= tight else "ok"), None


def pct_of(reading):
    r = reading if isinstance(reading, dict) else {}
    p = r.get("percent")
    return p if r.get("state") == "OK" and isinstance(p, (int, float)) and not isinstance(p, bool) and p == p else None


def preflight_verdict(base):
    """(callable or None, reason) from `<chain-dir>/executor-preflight.txt`, the step-00 run of
    `preflight.py --groups executor`; None when it was not run."""
    path = os.path.join(base, "executor-preflight.txt")
    try:
        text = io.open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return None, "preflight executor not run"
    for line in text.splitlines():
        if "codex executor" in line:
            if line.lstrip().startswith("PASS"):
                return True, "preflight executor PASS"
            return False, "preflight executor: %s" % line.strip()[:200]
    return None, "preflight executor output has no codex executor line"


def codex_callable(choice, repo, base=None):
    """(callable, reason). `auto`: the step-00 preflight when it ran, else codex on PATH and no settings
    file forbidding unsandboxed commands."""
    if choice in ("yes", "no"):
        return choice == "yes", "given"
    if base:
        verdict, why = preflight_verdict(base)
        if verdict is not None:
            return verdict, why
    if not shutil.which("codex"):
        return False, "codex is not on PATH"
    import models
    for status, _check, detail in models.codex_environment(repo or os.getcwd()):
        if status == "SKEW":
            return False, detail
    return True, "codex on PATH"


def quota_fallback_since(base, reading):
    """The time of a Codex call refused for quota in this run that no newer reading has answered, or None."""
    rows = [r for r in read_jsonl(os.path.join(base, "route.jsonl")) if r.get("kind") == "fallback"
            and (r.get("decision") or {}).get("reason") == "quota"]
    if not rows:
        return None
    last = rows[-1].get("epoch") or 0
    if (reading or {}).get("state") != "OK":
        return last                         # only a usable newer reading answers a refusal
    when = quota_event_time((reading or {}).get("source"))
    return None if when is not None and when > last else last


def quota_event_time(path):
    """Epoch seconds of the last `token_count` event with rate limits in a rollout, or None."""
    import calendar
    if not path:
        return None
    try:
        with io.open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 2 * 1024 * 1024))
            lines = fh.read().split(b"\n")
    except OSError:
        return None
    for raw in reversed(lines):
        if b'"token_count"' not in raw:
            continue
        try:
            d = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            continue
        p = d.get("payload") if isinstance(d, dict) else None
        stamp = d.get("timestamp") if isinstance(d, dict) else None
        if isinstance(p, dict) and isinstance(p.get("rate_limits"), dict) and isinstance(stamp, str):
            try:
                return calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))
            except ValueError:
                return None
    return None


def latest_routes(base):
    """{(group, task): the last route row}; a superseded decision does not count."""
    out = {}
    for r in read_jsonl(os.path.join(base, "route.jsonl")):
        if r.get("kind") == "route":
            out[(r.get("group"), r.get("task"))] = r
    return out


def previous_group_engine(base, group):
    """The engine most `share` tasks of the last other group went to, from each task's last decision;
    a tie is claude."""
    rows = [r for (g, _t), r in latest_routes(base).items() if g != group and r.get("class") == "share"
            and r.get("engine") in ("claude", "codex")]
    if not rows:
        return None
    last = max(rows, key=lambda r: r.get("at") or "").get("group")
    engines = [r["engine"] for r in rows if r.get("group") == last]
    c, x = engines.count("claude"), engines.count("codex")
    return "codex" if x > c else "claude"


def read_jsonl(path):
    out = []
    try:
        for line in io.open(path, encoding="utf-8", errors="replace"):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                out.append(row)
    except OSError:
        pass
    return out


def window_minutes(reading, side):
    """The length of the window a reading's percent belongs to, in minutes, or None."""
    r = reading if isinstance(reading, dict) else {}
    if side == "codex":
        m = r.get("window_minutes")
        return float(m) if isinstance(m, (int, float)) and not isinstance(m, bool) and m > 0 else None
    kind = r.get("kind").lower() if isinstance(r.get("kind"), str) else ""
    if "session" in kind or "five_hour" in kind:
        return 300.0
    if kind.startswith("weekly") or "seven_day" in kind:
        return 10080.0
    return None


def pace_of(reading, side, now=None):
    """How far ahead of an even spend a side is, in points: its percent minus the share of its window already
    gone. Negative is room the window will lose at its reset. None when the reading lacks a number, a window
    length or a reset time (8.2.0)."""
    pct = pct_of(reading)
    length = window_minutes(reading, side)
    r = reading if isinstance(reading, dict) else {}
    if side == "codex":
        at = r.get("resets_at")
        left = (at - (now if now is not None else time.time())) / 60.0 \
            if isinstance(at, (int, float)) and not isinstance(at, bool) else None
    else:
        left = r.get("minutes") if isinstance(r.get("minutes"), (int, float)) and not isinstance(r.get("minutes"), bool) \
            else None
    if pct is None or length is None or left is None or left <= 0:
        return None                          # a window already reset is history, never a pace
    gone = min(max(1.0 - left / length, 0.0), 1.0)
    return round(pct - 100.0 * gone, 1)


def paced(o):
    """(engine, reason) by pace when `--balance pace` and both paces are known, else None: the side further
    behind an even spend takes the work; a tie goes to Codex, whose unused quota is lost at its reset."""
    if o.get("balance") != "pace" or o.get("cpace") is None or o.get("xpace") is None:
        return None
    engine = "codex" if o["xpace"] <= o["cpace"] else "claude"
    return engine, "both ok, by pace: Claude %+.1f, Codex %+.1f points against an even spend -- %s" % (
        o["cpace"], o["xpace"], engine)


def share_engine(mode, cs, xs, cpct, xpct, margin, prev, o=None):
    """(engine, reason) for a `share` task once both states are known (ĐP §6.3 and §10 step 9)."""
    if mode == "codex":
        return ("codex", "mode codex, Codex ok") if xs == "ok" else ("claude", "mode codex, Codex %s" % xs)
    if cs == "tight" and xs == "ok":
        return "codex", "Claude tight, Codex ok"
    if cs == "ok" and xs == "tight":
        return "claude", "Codex tight, Claude ok"
    if cs == "tight" and xs == "tight":
        if cpct is not None and xpct is not None and xpct < cpct:
            return "codex", "both tight, Codex lower (%s%% < %s%%)" % (xpct, cpct)
        return "claude", "both tight, Claude lower or equal -- no margin"
    by_pace = paced(o or {})
    if by_pace:
        return by_pace
    if cpct is None or xpct is None:
        return (prev or "claude"), "both ok, one side has no number -- %s" % ("the previous group's engine" if prev else "claude")
    if abs(cpct - xpct) < margin:
        return (prev or "claude"), "both ok, within the %s-point margin -- %s" % (
            margin, "the previous group's engine" if prev else "claude")
    return ("codex" if xpct < cpct else "claude"), "both ok, lower pressure (Claude %s%%, Codex %s%%)" % (cpct, xpct)


def klass_of(fields):
    """The class of this task's action, with the variants ĐP §5 splits A12 and A22 into."""
    action = fields.get("action") or "A08"
    klass = CLASSES.get(action, "pin")
    if action == "A12":
        repo_reviewer = fields.get("reviewer") == "repo" or (
            fields.get("agent_source") in ("map", "auto", "lead") and fields.get("variant") != "second-eye")
        if fields.get("variant") == "second-eye":
            return "cross"
        return "pin" if repo_reviewer else "cross"
    if action == "A22":
        return "cross" if fields.get("variant") == "critic" else "pin"
    return klass


def role_file_of(fields, repo):
    """The agent file a strong match's task carries to Codex: `agent_file` when it exists in the repository,
    else None -- the task then stays on Claude (a role file is never a guess from the agent's name)."""
    path = fields.get("agent_file") or fields.get("role_file")
    if not path:
        return None
    full = path if os.path.isabs(path) else os.path.join(repo or "", path)
    return path if os.path.isfile(full) else None


TOUCHES = ("contract", "schema", "migration")


def author_engine(base, tid, fields):
    """(engine, source) of whoever wrote what a `cross` task judges (ĐP §7 row 4, TB 15.4).

    A spec, plan or fix.md (A24) is a phase skill's: claude. A diff is its task's last attempt that
    produced it -- `author:` when the lead wrote it down, else the engine of the task's last attempt
    in `execution.yml`, else of its last Codex or Claude dispatch row in `cost.jsonl` (a fallback that
    switched engines leaves the switched-to engine as the author). Unknown is reported, never guessed."""
    if fields.get("author") in ("claude", "codex"):
        return fields["author"], "author field"
    if (fields.get("action") or "") == "A24":
        return "claude", "spec, plan and fix.md are written by Claude phase skills"
    if (fields.get("action") or "") == "A22":
        return "claude", "a ruling of the lead, which is Claude"
    subject = fields.get("of") or tid
    tasks, _order = read_execution(base)
    atts = (tasks.get(subject) or {}).get("attempts") or []
    want = fields.get("of_attempt") or (atts[-1].get("n") if atts else None)
    rows = [r for r in read_jsonl(os.path.join(base, "cost.jsonl"))
            if r.get("kind") == "dispatch" and r.get("task") == subject and r.get("slot") != "reviewer"
            and (want is None or str(r.get("attempt")) == str(want))]
    by_cost = (rows[-1].get("engine") or "claude") if rows else None
    att = next((x for x in reversed(atts) if str(x.get("n")) == str(want)), None) if want is not None else None
    by_att = att.get("engine") if att else None
    if by_att and by_cost and by_att != by_cost:
        return None, ("attempt %s of %s says %s, cost.jsonl says %s -- the diff's author is not settled"
                      % (want, subject, by_att, by_cost))
    if by_att:
        return by_att, "attempt %s of %s" % (want, subject)
    if by_cost:
        return by_cost, "cost.jsonl, attempt %s of %s" % (rows[-1].get("attempt"), subject)
    return None, "no attempt of %s is recorded" % subject


def cross_skip(fields, o):
    """Why a `cross` judgement does not exist at all, or None -- decided before any engine is looked at, so an
    unreachable Codex never turns a judgement that should not run into a Claude dispatch."""
    action = fields.get("action") or "A08"
    if action == "A24" and not o.get("challenge"):
        return "A24 is off unless the run passes --challenge"
    if action == "A22" and fields.get("irreversible") != "yes":
        return "the independent critic runs only for a ruling that is hard to reverse (`irreversible: yes`)"
    if fields.get("variant") == "second-eye":
        author, source = author_engine(o["base"], fields.get("_id"), fields)
        if author != "claude":
            return "second eye only on a Claude-written diff (author: %s, %s)" % (author, source)
        if fields.get("touches") not in TOUCHES:
            return "second eye only when the task touches a contract, schema or migration"
    return None


def cross_engine(fields, o):
    """(engine, reason) for a `cross` task (G15, ĐP §5): the judging engine is the one that did not author
    what is judged. Only in mode `auto` or `codex` -- mode claude has returned before this. Engine `skip`
    means the judgement does not run at all: the second eye without its trigger, A24 without `--challenge`."""
    skip = cross_skip(fields, o)
    if skip:
        return "skip", skip
    author, source = author_engine(o["base"], fields.get("_id"), fields)
    if fields.get("variant") == "second-eye":
        return "codex", "second eye: Claude wrote the diff (%s), the task touches a %s" % (source, fields["touches"])
    if author is None:
        return "claude", "cross: the author is unknown (%s) -- claude, which never judges blind to it" % source
    if author == "claude":
        return "codex", "cross: Claude wrote it (%s) -- Codex judges" % source
    return "claude", "cross: Codex wrote it (%s) -- Claude judges" % source


def handoff_hold():
    """The reason `/ktkit:quota-handoff` holds this session -- it crossed its own threshold (`triggered`) or wrote
    its checkpoint (`paused`) -- or None. Read from the session's state file, no network: the hook measures, this
    only obeys. Codex spends no Claude quota, but the lead spends it to start a call and read its reply, so a held
    session starts no new work on either engine. No session id or no state is not held."""
    try:
        import quota_session
        sid = quota_session.session_id()
        state = quota_session.load_state(sid) if sid else None
    except Exception:                                            # noqa: BLE001 -- unreadable is not held
        return None
    if not isinstance(state, dict) or state.get("status") not in ("triggered", "paused"):
        return None
    return ("quota-handoff holds this session (%s at its %.0f%% threshold): start nothing new -- follow the pause "
            "procedure" % (state["status"], float(state.get("threshold") or 0)))


def decide(tid, fields, o):
    """One routing decision before the probe step, in ĐP §10's order. `o` holds the group's snapshot."""
    action = fields.get("action") or "A08"
    fields = dict(fields, _id=tid)
    if (o.get("orchestrate") or "tier") != "tier":
        # no table: a `level` or `cell` written anyway is not read, so it is not checked either
        fields = {k: v for k, v in fields.items() if k not in ("level", "cell")}
    out = {"task": tid, "action": action, "group": o["group"]}
    if fields.get("role") == "reader":
        out["role"] = "reader"
    bad = problems_of(fields)
    if bad:
        return dict(out, klass=None, engine="invalid", reason="; ".join(bad))
    klass = klass_of(fields)
    out["class"] = klass
    # 0. the wind-down gate stands before any new dispatch -- before the ceiling and every binding
    if o.get("handoff"):
        return dict(out, engine="wind-down", reason=o["handoff"])
    if o["cs"] == "out":
        return dict(out, engine="wind-down", reason="Claude out (%s): wind down before any new dispatch" % o["cnote"])
    if klass in ("script", "session"):
        return dict(out, engine=klass, reason="%s: no engine dispatch" % klass)
    if klass == "cross" or action in ("A22", "A24"):    # the critic and the challenge exist only on their trigger
        skip = cross_skip(dict(fields), o)
        if skip:
            return dict(out, engine="skip", reason=skip)
    if fields.get("mode") == "inline" or fields.get("executor") == "trivial":
        return dict(out, engine="inline", reason="the lead works it inline: no dispatch")
    atts = fields.get("attempts") or []
    mode = o.get("orchestrate") or "tier"
    share = mode == "share"
    # without the table the profile decides nothing: every attempt counts, whatever profile it ran on
    here = list(atts) if mode != "tier" else [a for a in atts if str(a.get("profile")) == str(o["profile"])]
    if mode == "off":
        out["cell"] = base_cell({"action": action})
        return dict(out, engine="claude", reason="orchestrate off: a plain Claude session", locked=True,
                    agent=fields.get("agent") or "general-purpose", agent_source=fields.get("agent_source") or "default")
    cell = current_cell(fields, o["profile"], share)
    if cell is None and share:
        return dict(out, engine="stop", reason="%d failures under orchestrate share -- no table to climb; the lead "
                    "decides what comes next" % SHARE_CEILING)
    if cell is None:
        return dict(out, engine="stop", reason="two failures on `senior` in profile %s -- the ceiling; never a cell of another profile (R10)" % o["profile"])
    out["cell"] = cell
    agent, source = fields.get("agent") or "general-purpose", fields.get("agent_source") or "default"
    strength = fields.get("agent_strength") or ("strong" if source in ("auto", "lead") else None)
    claude = dict(agent=agent, agent_source=source)
    out.update(claude_agent=agent, claude_agent_source=source)   # what a rerun on Claude dispatches
    last = here[-1] if here else None
    name = agent.split(":", 1)[-1]
    if name in CLAUDE_ONLY_AGENTS:
        # By identity, with or without `role:` -- a judge, a live or forge probe never leaves Claude.
        return dict(out, engine="claude", reason="`%s` stays on Claude (references/models.md, \"Wave routing\")"
                    % agent, locked=True, **claude)
    if fields.get("role") == "reader" or name in READER_AGENTS:
        canon = reader_file(name)
        if canon is None:
            return dict(out, engine="claude", reason="`%s` is not a reader that may leave Claude" % agent,
                        locked=True, **claude)
        given = fields.get("role_file")
        if given and os.path.realpath(given if os.path.isabs(given) else os.path.join(ROOT, given)) != canon:
            return dict(out, engine="claude", reason="role_file `%s` is not the plugin's own %s.md" % (given, name),
                        locked=True, **claude)
        out["role_file"] = canon
        out["role"] = "reader"
    # 1. mode claude, a task the lead holds on claude, Codex not callable or out
    if o["mode"] == "claude":
        return dict(out, engine="claude", reason="mode claude", locked=True, **claude)
    if fields.get("engine") == "claude":
        return dict(out, engine="claude", reason="the lead holds this task on claude", locked=True, **claude)
    if o["xs"] == "out":
        why = o["xnote"]
        if last and last.get("engine") == "codex":
            return dict(out, engine="claude", reason="%s -- fallback_from codex" % why, fallback_from="codex",
                        locked=True, **binding_claude(last, claude))
        return dict(out, engine="claude", reason=why, locked=True, **claude)
    # 2. pin, then cross -- both before any binding
    if klass == "pin":
        return dict(out, engine="claude", reason="pin", locked=True, **claude)
    if klass == "cross":
        engine, why = cross_engine(fields, o)
        out["cell"] = "senior"
        return dict(out, engine=engine, reason=why, **(claude if engine == "claude" else {}))
    if action == "A03" and fields.get("needs") != "files":
        return dict(out, engine="claude", reason="A03 spills only a survey that reads files alone (`needs: files`)", **claude)
    # senior is claude whatever the task is paired with (D58), so it stands before the A09 pairing
    if cell == "senior":
        return dict(out, engine="claude", reason="cell senior runs on claude", locked=True, **claude)
    mate_now = (o.get("tasks") or {}).get(fields.get("pairs_with") or "") or {}
    own_lock = fields.get("agent_source") == "map" or (strength == "strong" and source != "default"
                                                          and agent != "general-purpose")
    if action == "A09" and fields.get("pairs_with") and not own_lock and not here \
            and (mate_now.get("action") or "A08") == "A08":
        paired = o["routes"].get((o["group"], fields["pairs_with"]))
        ran = [x for x in mate_now.get("attempts") or [] if x.get("engine")]
        if ran:
            # the A08 has run: the A09 follows the engine it really ran on, not an older plan of it
            old = paired if paired and paired.get("action") == "A08" else {}
            same = old.get("engine") == ran[-1]["engine"]
            paired = dict(old, action="A08", engine=ran[-1]["engine"],
                          role_file=ran[-1].get("role_file") or (old.get("role_file") if same else None))
        if paired and paired.get("engine") == "codex" and o["xs"] != "ok":
            paired = None                       # Codex not ok now (unknown, tight, out): the rules below decide
        if paired and paired.get("action") == "A08" and paired.get("engine") in ("claude", "codex"):
            return dict(out, engine=paired["engine"], reason="A09 goes with the A08 of %s" % fields["pairs_with"],
                        **(claude if paired["engine"] == "claude" else {"role_file": paired.get("role_file")}))
    # 2s. a task with an attempt on this profile keeps its binding
    if last:
        prev_engine = last.get("engine") or "claude"
        # under share a cell names a role, never a level: a Codex `junior` and a Claude `junior.find` are one task
        raised = not share and last.get("cell") and last.get("cell") != cell
        if not raised:
            if prev_engine == "codex":
                return dict(out, engine="codex", reason="retry keeps the engine of attempt %s" % last.get("n"),
                            role_file=last.get("role_file") or fields.get("role_file"), sticky=True)
            return dict(out, engine="claude", reason="retry keeps the engine of attempt %s" % last.get("n"),
                        sticky=True, **binding_claude(last, claude))
        began = atts[0]
        began_claude_agent = (began.get("engine") or "claude") == "claude" and (
            source == "map" or (strength == "strong" and agent != "general-purpose"))
        if began_claude_agent:
            return dict(out, engine="claude", reason="raise keeps claude: the task began with the project's agent",
                        **binding_claude(last, claude))
        state = o["xs"] if prev_engine == "codex" else o["cs"]
        if state not in ("tight", "out"):
            if prev_engine == "codex":
                return dict(out, engine="codex", reason="raise keeps codex (Codex %s)" % state,
                            role_file=last.get("role_file") or fields.get("role_file"))
            return dict(out, engine="claude", reason="raise keeps claude (Claude %s)" % state,
                        **binding_claude(last, claude))
        # the engine just went tight: decided like a new task below, but never as a probe
    tried = bool(atts)
    # 2a. map, 2b. strong match
    if source == "map":
        return dict(out, engine="claude", reason="agent from the map file", locked=True, **claude)
    if strength == "strong" and source != "default" and agent != "general-purpose":
        if klass == "share" and not tried and o["cs"] == "tight":
            role_file = role_file_of(fields, o["repo"])
            if role_file is None:
                return dict(out, engine="claude", reason="strong agent, Claude tight, but its file is not known -- claude",
                            locked=True, **claude)
            bypass = dict(role_file=role_file, agent_bypassed=agent)
            if o["xs"] == "ok":
                return dict(out, engine="codex", reason="strong agent, Claude tight, Codex ok -- its file goes as the role file", **bypass)
            if o["xs"] == "unknown":
                return dict(out, engine="probe-candidate", reason="strong agent, Claude tight, Codex unknown",
                            bypass=bypass, **claude)
        return dict(out, engine="claude", reason="strong match: %s" % agent, locked=True, **claude)
    # 4a. Codex unknown: one probe at most, never a task already tried
    if o["xs"] == "unknown":
        if tried:
            return dict(out, engine="claude", reason="Codex unknown; a task already tried is never the probe", **claude)
        return dict(out, engine="probe-candidate", reason=o["xnote"], **claude)
    # 8. spill, 9. share
    if klass == "spill":
        if o["xs"] == "ok" and (o["mode"] == "codex" or o["cs"] == "tight"):
            return dict(out, engine="codex", reason="spill: Codex ok and %s" % ("mode codex" if o["mode"] == "codex" else "Claude tight"))
        # auto, both ok: a read-only spill goes where a share task would -- by pace (8.2.0), else to Codex when
        # its pressure is lower by more than the margin. The lookups are where most dispatches are.
        if action in READ_ONLY and o["mode"] == "auto" and o["xs"] == "ok" and o["cs"] == "ok":
            by_pace = paced(o)
            if by_pace:
                return dict(out, engine=by_pace[0], reason="spill: " + by_pace[1],
                            **(claude if by_pace[0] == "claude" else {}))
        if action in READ_ONLY and o["mode"] == "auto" and o["xs"] == "ok" and o["cs"] == "ok" and o["cpct"] is not None \
                and o["xpct"] is not None and o["cpct"] - o["xpct"] >= o["margin"]:
            return dict(out, engine="codex", reason="spill: both ok, Codex lower by %s points (Claude %s%%, Codex %s%%)"
                        % (o["cpct"] - o["xpct"], o["cpct"], o["xpct"]))
        return dict(out, engine="claude", reason="spill stays home: Claude %s, Codex %s" % (o["cs"], o["xs"]), **claude)
    engine, why = share_engine(o["mode"], o["cs"], o["xs"], o["cpct"], o["xpct"], o["margin"], o["prev"], o)
    return dict(out, engine=engine, reason=why, **(claude if engine == "claude" else {}))


def binding_claude(last, claude):
    """The Claude agent a retry keeps: the one its last attempt ran with, when recorded."""
    if last and last.get("agent"):
        return dict(agent=last["agent"], agent_source=last.get("agent_source") or "binding")
    return claude


def pick_probe(rows, tasks):
    """The one probe of a group whose Codex reading is unknown (ĐP §6.1): share first, lowest tier, file order;
    else the first spill."""
    cands = [r for r in rows if r.get("engine") == "probe-candidate"]
    share = [r for r in cands if r["class"] == "share"]
    if share:
        return min(share, key=lambda r: (tasks[r["task"]].get("tier") or "R9", rows.index(r)))
    return cands[0] if cands else None


def finish(row, o):
    """Add model, effort, transport, role, last-message file and argv to a decided row."""
    import models
    eng = row.get("engine")
    if eng not in ("claude", "codex"):
        return row
    claude_cell = row["cell"]
    try:
        r = o["ctx"].effective(row["cell"], eng)
    except KeyError:
        r = o["ctx"].effective(row["cell"], "claude")
        row.update(engine="claude", reason=row["reason"] + "; cell has no codex pair")
        eng = "claude"
    row.update(model=r["model"], effort=r["effort"], profile=r["profile"], cell=r["cell"],
               attempt=o["attempt"](row["task"]))
    row["read_only"] = row["action"] in READ_ONLY
    if eng == "claude":
        row.pop("claude_agent", None)
        row.pop("claude_agent_source", None)
        row["transport"] = "agent"
        if row.pop("role", None) == "reader":
            row.pop("role_file", None)          # the Claude line dispatches the agent itself
        return row
    # What a rerun on Claude registers: the task's own Claude cell and agent, never the Codex cell this
    # line maps to (a reader on `middle.find` would otherwise come back as `middle.write`).
    row["claude_cell"] = claude_cell
    row.pop("agent", None)
    row.pop("agent_source", None)
    role = row.get("role") or ACTION_ROLE.get(row["action"], "worker")
    read_only = row["read_only"] or ROLES[role][1] == "read-only"
    row["read_only"] = read_only
    stem = os.path.join(o["base"], "codex-%s-a%s" % (row["task"], row["attempt"]))
    row.update(role=role, key="%s-a%s" % (row["task"], row["attempt"]), last=stem + ".last", stream=stem + ".jsonl")
    # a reader runs beside the rest of its wave; other read-only work is short and runs in the foreground
    row.update(transport="x", run="background" if role in ("reader", "analyst") or not read_only else "foreground",
               sandbox="read-only" if read_only else "workspace-write",
               argv=models.codex_argv(r["model"], r["effort"], o["ctx"].repo, row["last"],
                                      "read-only" if read_only else "workspace-write"))
    return row


def sequence(rows, files_by_task):
    """Every task that writes, on either engine: parallel only when both sides' files are known and disjoint;
    a task with unknown files waits for every writer before it, and every later writer waits for it."""
    writers = [r for r in rows if r.get("engine") in ("claude", "codex") and not r.get("read_only")]
    for i, r in enumerate(writers):
        mine = set(files_by_task.get(r["task"]) or [])
        before = []
        for w in writers[:i]:
            theirs = set(files_by_task.get(w["task"]) or [])
            if not mine or not theirs or mine & theirs:
                before.append(w["task"])
        r["after"] = before
        r["parallel"] = not before and len(writers) > 1


ORCA_BATCH = 4


def orca_transport(rows, o):
    """Transport `o` (G14) -- only when the run asked for it (`--transport o`): writing Codex tasks of the
    group that may run in parallel (files known and disjoint), at least two of them, and Orca reachable.
    At most ORCA_BATCH start in one turn (`wave`); a later wave starts after the earlier one reported.
    Outside Orca they stay on `x`, saying why. Read-only work never goes to `o` (ĐP §8.1, F6)."""
    import models
    if o["transport"] != "o":
        return
    cands = [r for r in rows if r.get("engine") == "codex" and not r.get("read_only") and r.get("parallel")]
    if len(cands) < 2:
        for r in cands:
            r["transport_note"] = "o asked for, but fewer than two parallel writers -- x"
        return
    if not o["orca"]:
        for r in cands:
            r["transport_note"] = "o asked for, but Orca is not reachable from this session -- x"
        return
    for i, r in enumerate(cands):
        brief = r["last"][:-len(".last")] + ".brief.md"
        pair = [] if r["model"] == models.CODEX_CONFIG else ["--model", r["model"], "--effort", r["effort"]]
        argv = [os.environ.get("ORCA_CLI_COMMAND") or "orca", "orchestration", "worker-start", "--environment", "local",
                "--agent", "codex", "--spec-file", brief, "--worktree", "current"] + pair + [
                "--task-title", "%s %s" % (r["key"], r["action"]), "--json", "--full"]
        if o.get("keep_open"):
            argv.append("--keep-open")
        r.update(transport="o", brief_file=brief, orca_argv=argv, wave=i // ORCA_BATCH + 1,
                 receipt=r["last"][:-len(".last")] + ".receipt.json")


def finite(name, lo, hi):
    def parse(v):
        try:
            x = float(v)
        except ValueError:
            raise argparse.ArgumentTypeError("%s must be a number" % name)
        if not (x == x) or x in (float("inf"), float("-inf")) or not lo <= x <= hi:
            raise argparse.ArgumentTypeError("%s must be between %s and %s" % (name, lo, hi))
        return x
    return parse


def orca_reachable():
    """True when the Orca runtime answers: `<orca> status --json` exits 0 with `ok` and a running app.
    A binary on PATH is not enough -- inside the Bash sandbox the runtime refuses the connection."""
    cli = os.environ.get("ORCA_CLI_COMMAND") or "orca"
    if not shutil.which(cli):
        return False
    try:
        p = subprocess.run([cli, "status", "--json"], capture_output=True, text=True, timeout=10,
                           stdin=subprocess.DEVNULL)
        d = json.loads(p.stdout or "null")
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    if not isinstance(d, dict) or not isinstance(d.get("result"), dict):
        return False
    app = d["result"].get("app")
    return p.returncode == 0 and bool(d.get("ok")) and isinstance(app, dict) and app.get("running") is True


def cmd_plan(a):
    import codex_quota
    import models
    tasks, order = read_execution(a.base, a.tasks)
    group = [t for t in order if tasks[t].get("parallel_group") == a.group]
    if not group:
        print("NO-TASKS  no task of group %s in %s" % (a.group, a.tasks or os.path.join(a.base, "execution.yml")))
        try:
            mode = models.Context(a.repo, a.profile, a.data)
            # an empty plan still supersedes the group's older one: `route.py run` never runs its lines
            with io.open(os.path.join(a.base, "route.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"kind": "plan", "group": a.group, "tasks": [], "at": time.strftime(
                    "%Y-%m-%dT%H:%M:%S"), "planned_epoch": time.time(), "plan_id": "%s-%s" % (
                    time.strftime("%Y%m%dT%H%M%S"), os.urandom(3).hex()), "orchestrate": mode.orchestrate,
                    "orchestrate_source": mode.orchestrate_source}, sort_keys=True) + "\n")
        except OSError:
            pass
        return 2
    ctx = models.Context(a.repo, a.profile, a.data, engine=a.engine, balance=a.balance)
    env_balance = (os.environ.get("KTKIT_BALANCE") or "").strip()
    if a.balance is None and env_balance and env_balance not in models.BALANCES and ctx.orchestrate != "off":
        print("BAD-BALANCE  `%s` (from KTKIT_BALANCE) -- pace or percent" % env_balance)
        return 2
    if a.readings:
        # A readings file that is empty, unreadable or of the wrong shape is no reading at all: SKIP on both
        # sides -- Claude's is read as ok, Codex's as unknown (RB19) -- never a traceback.
        try:
            snap = json.loads(io.open(a.readings, encoding="utf-8").read() or "null")
        except (OSError, ValueError):
            snap = None
        why = "the readings file %s holds no usable reading" % a.readings
        snap = snap if isinstance(snap, dict) else {}
        c = snap.get("claude") if isinstance(snap.get("claude"), dict) else {"state": "SKIP", "reason": why}
        q = snap.get("codex") if isinstance(snap.get("codex"), dict) else {"state": "SKIP", "reason": why}
    else:
        c, q = None, None
    ok, why_callable = codex_callable(a.codex_callable, ctx.repo, a.base)
    if c is None:
        # Availability first: with no callable Codex its quota is never read, and nothing below leaves Claude.
        c = claude_reading()
        q = codex_quota.read() if ok else {"state": "SKIP", "reason": "Codex not callable: %s" % why_callable}
    c, q = fresh(c, "claude"), fresh(q, "codex")
    cs, cnote = quota_state(c, "claude", a.tight, a.wind_down)
    xs, xnote = quota_state(q, "codex", a.tight, a.wind_down, ok)
    if not ok:
        xnote = "Codex not callable: %s" % why_callable
    refused = quota_fallback_since(a.base, q) if xs != "out" else None
    if refused is not None:
        xs, xnote = "out", "a Codex call was refused for quota in this run and no newer reading answers it"
    routes = latest_routes(a.base)
    probe_rows = [r for r in read_jsonl(os.path.join(a.base, "route.jsonl"))
                  if r.get("kind") == "route" and r.get("group") == a.group and r.get("probe")]
    # The group's probe is spent once planned. A probe task with a recorded attempt is routed like any task
    # (its retry keeps Codex); one with none never ran -- it is the probe again and the rest still wait.
    unrun = [r["task"] for r in probe_rows if r.get("task") in tasks and not tasks[r["task"]].get("attempts")]
    # A task whose last attempt on this profile passed is finished: nothing to dispatch again. Without the table
    # (orchestrate share) the profile decides nothing, so the last attempt on any profile counts.
    on_profile = (lambda x: True) if ctx.orchestrate != "tier" else (lambda x: str(x.get("profile")) == str(ctx.profile))
    probed = {t for t in group if [x for x in tasks[t].get("attempts") or [] if on_profile(x)]
              and [x for x in tasks[t]["attempts"] if on_profile(x)][-1].get("verdict") == "pass"}
    # A lead's list (`/ktkit:lead`) marks an item finished by its status: never dispatched again.
    closed = {t for t in group if tasks[t].get("status") in ("done", "dropped")}
    after_probe = a.after_probe or bool(probe_rows)
    o = {"group": a.group, "mode": ctx.engine, "cs": cs, "xs": xs, "cnote": cnote, "xnote": xnote,
         "cpct": pct_of(c), "xpct": pct_of(q), "profile": ctx.profile, "repo": ctx.repo, "routes": routes,
         "margin": a.margin, "prev": previous_group_engine(a.base, a.group),
         "balance": ctx.balance, "orchestrate": ctx.orchestrate, "cpace": pace_of(c, "claude"), "xpace": pace_of(q, "codex"), "ctx": ctx, "base": os.path.abspath(a.base),
         "transport": a.transport or "x", "orca": orca_reachable() if a.transport == "o" else False,
         "keep_open": a.keep_open, "challenge": a.challenge, "tasks": tasks,
         "attempt": lambda t: len(tasks[t].get("attempts") or []) + 1, "handoff": handoff_hold()}
    pending = [t for t in group if t not in probed and t not in closed]
    rows = [decide(t, tasks[t], o) for t in pending]
    probe = None if after_probe else pick_probe(rows, tasks)
    if unrun and not a.after_probe:
        # `--after-probe` says the probe has run (the lead recorded it even when it fell back): never again.
        again = next((r for r in rows if r["task"] == unrun[-1]), None)
        if again is not None and again.get("engine") == "probe-candidate":
            again.update(engine="probe-candidate")
            probe = again
    for r in rows:
        if r.get("engine") == "probe-candidate":
            bypass = r.pop("bypass", None)
            if probe is not None and r is probe:
                r.update(engine="codex", reason="probe: Codex unknown -- this task runs alone first", probe=True)
                r.pop("agent", None)
                r.pop("agent_source", None)
                if bypass:
                    r.update(bypass)
            else:
                r.update(engine="claude", reason="Codex still unknown%s -- claude" % (
                    " after the probe" if after_probe else ", no probe candidate"))
    if probe is not None:
        for r in rows:
            # Pinned lines wait too (D81): the plan after the probe dispatches them once, so a lead that plans
            # again never dispatches the same judge twice. `--after-probe` makes that second plan final.
            if r is not probe and r.get("engine") in ("claude", "codex"):
                r.update(hold=True, held_engine=r["engine"], engine="hold",
                         reason="waiting for the probe of %s; plan this group again once it has run" % probe["task"])
    by_task = {r["task"]: r for r in rows}
    for r in rows:
        mate = by_task.get(tasks[r["task"]].get("pairs_with") or "")
        # Only an A09 decided freely follows its A08: mode claude, a lead hold, Codex out, a pin, the senior
        # cell, the map file and a strong agent match are locks the pairing never overrides.
        # An A08 that is this plan's probe goes alone: its A09 waits on hold like the rest of the group.
        if r.get("action") == "A09" and mate is not None and mate.get("action") == "A08" and not r.get("locked") \
                and not r.get("sticky") and not mate.get("probe") and not r.get("probe") \
                and not [x for x in tasks[r["task"]].get("attempts") or [] if str(x.get("profile")) == str(ctx.profile)] \
                and mate.get("engine") in ("claude", "codex", "hold") and r.get("engine") in ("claude", "codex", "hold") \
                and not (mate.get("engine") == "codex" and xs != "ok"):
            same = r.get("engine") == mate["engine"]
            r.update(engine=mate["engine"], reason="A09 goes with the A08 of %s, decided in this plan" % mate["task"])
            for k in ("agent", "agent_source", "role_file", "held_engine", "hold"):
                if k in mate and mate[k] is not None:
                    r[k] = mate[k]
                elif not (k == "role_file" and same and r.get(k)):
                    r.pop(k, None)            # a role file the A09 already holds on the same engine is kept
    for r in rows:
        r.pop("locked", None)
    root = os.path.realpath(ctx.repo)
    files_by_task = {t: sorted({repo_rel(p, root) for p in task_files(a.base, tasks[t])}) for t in pending}
    for r in rows:
        finish(r, o)
        r.update(mode=ctx.engine, mode_source=ctx.engine_source, claude_state=cs, codex_state=xs,
                 claude_pct=o["cpct"], codex_pct=o["xpct"], claude_pace=o["cpace"], codex_pace=o["xpace"],
                 balance=ctx.balance, balance_source=ctx.balance_source, orchestrate=ctx.orchestrate,
                 orchestrate_source=ctx.orchestrate_source, notes=[n for n in (cnote, xnote) if n])
    sequence(rows, files_by_task)
    for r in rows:
        # An item's own `after` (a lead's list, an earlier group) is kept beside the writers' order.
        own = [d.strip() for d in (tasks[r["task"]].get("after") or "").split(",") if d.strip()]
        if own and r.get("engine") in ("claude", "codex"):
            r["after"] = sorted(set(r.get("after") or []) | set(own))
            r["parallel"] = False
    orca_transport(rows, o)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    # One id per plan: `route.py run` runs only the rows of the group's latest plan, never an older row of a
    # task the new plan left out or found done.
    now = time.time()
    plan_id = "%s-%s" % (time.strftime("%Y%m%dT%H%M%S"), os.urandom(3).hex())
    for r in rows:
        r.update(plan_id=plan_id, planned_epoch=now)
    path = os.path.join(a.base, "route.jsonl")
    try:
        with io.open(path, "a", encoding="utf-8") as fh:
            # one marker per plan, even when every task of the group is finished: `run` never falls back
            # to an older plan's lines
            fh.write(json.dumps({"kind": "plan", "group": a.group, "plan_id": plan_id, "planned_epoch": now,
                                 "at": stamp, "tasks": [r["task"] for r in rows], "orchestrate": ctx.orchestrate,
                                 "orchestrate_source": ctx.orchestrate_source}, sort_keys=True) + "\n")
            for r in rows:
                fh.write(json.dumps(dict(r, kind="route", at=stamp), sort_keys=True) + "\n")
    except OSError as exc:
        print("NOT-RECORDED  %s: %s" % (path, exc), file=sys.stderr)
    for t in sorted(probed | closed):
        print(json.dumps({"task": t, "group": a.group, "engine": "done", "reason": "its last attempt %s passed -- "
                          "nothing to dispatch" % ("on this profile" if ctx.orchestrate == "tier" else "(any profile)")
                          if t in probed else
                          "its status is %s -- nothing to dispatch" % tasks[t]["status"],
                          "orchestrate": ctx.orchestrate, "orchestrate_source": ctx.orchestrate_source,
                          "balance": ctx.balance, "balance_source": ctx.balance_source}, sort_keys=True))
    for r in rows:
        print(json.dumps(r, sort_keys=True))
    return 0


def stream_errors(path):
    """The `error` / `turn.failed` messages of a `codex exec --json` stream, joined, or ""."""
    out = []
    try:
        for line in io.open(path, encoding="utf-8", errors="replace"):
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict) and ev.get("type") in ("error", "turn.failed"):
                out.append(json.dumps(ev))
    except (OSError, TypeError):
        return ""
    return "\n".join(out)


def cmd_fallback(a):
    try:
        stderr = io.open(a.stderr_file, encoding="utf-8", errors="replace").read() if a.stderr_file else ""
    except OSError:
        stderr = ""                         # unreadable stderr is missing evidence; exit and reply still decide
    decided = decision_of(a.base, a.task) if a.base else None
    # A quota refusal may be written only to the JSON stream: read it too, so the lock is set either way.
    stream = a.stream_file or (decided or {}).get("stream")
    stderr = "\n".join(s for s in (stderr, stream_errors(stream) if stream else "") if s)
    reply = None
    if a.reply_file and os.path.isfile(a.reply_file):
        reply = io.open(a.reply_file, encoding="utf-8", errors="replace").read()
    role = a.role
    read_only = a.read_only or role in ("reviewer", "critic", "resolver", "reader", "analyst")
    verdict = None
    if QUOTA_ERROR.search(stderr or ""):
        # A quota signal outranks any reply: the call is refused and Codex is `out` for later groups.
        verdict = {"engine": "claude", "fallback_from": "codex", "reason": "quota", "escalation": False}
    elif reply is not None and role and check(role, reply):
        first = next((l.strip() for l in reply.splitlines() if l.strip()), "")
        paused_id = re.match(r"\APAUSED:\s+(\S+)", first)
        if paused_id and paused_id.group(1) != a.task:
            verdict = {"engine": "claude", "fallback_from": "codex", "escalation": False,
                       "reason": "PAUSED names task %s, not %s -- not this dispatch's reply" % (paused_id.group(1), a.task)}
        elif paused_id:
            verdict = {"engine": "codex", "reason": "paused at a checkpoint -- resume, do not rerun", "paused": True}
        elif (role == "reader" and READER_BLOCKED.match([l.strip() for l in reply.splitlines() if l.strip()][-1])) \
                or (role == "analyst" and ANALYST_BLOCKED.match([l.strip() for l in reply.splitlines() if l.strip()][-1])):
            # Well-formed, but no result: the task reruns once on Claude with what the call lacked.
            verdict = {"engine": "claude", "fallback_from": "codex", "escalation": False,
                       "reason": "%s blocked: %s" % (role, [l.strip() for l in reply.splitlines() if l.strip()][-1])}
        elif a.exit == 0 and read_only:
            verdict = {"engine": "codex", "reason": "a valid read-only verdict -- the result stands"}
    elif a.exit == 0 and role and a.reply_file:
        # Exit 0 with no reply, or one outside the contract, is not a result: one rerun on Claude.
        verdict = {"engine": "claude", "fallback_from": "codex", "escalation": False,
                   "reason": "no reply" if reply is None else "the reply does not follow the %s contract" % role}
    if verdict is None:
        verdict = fallback(a.exit, stderr, diff=not a.no_diff, editing=not read_only) or {
            "engine": "codex", "reason": "the result stands"}
    if verdict.get("engine") == "claude" and decided:
        # The rerun registers the task's own Claude cell and agent (dispatch_log.py --cell / --agent-type).
        verdict.update({k: decided[k] for k in ("claude_cell", "claude_agent", "claude_agent_source")
                        if decided.get(k)})
    row = {"kind": "fallback", "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "epoch": time.time(), "task": a.task,
           "group": a.group, "attempt": a.attempt, "key": a.key, "exit": a.exit, "role": role, "decision": verdict,
           "counts_as_fail": False}
    try:
        with io.open(os.path.join(a.base, "route.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    except OSError:
        pass
    print(json.dumps(verdict, sort_keys=True))
    return 0


def git(repo, *args):
    try:
        p = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return p.returncode, p.stdout.strip()


def remote_sha(repo, remote, branch):
    """The SHA the remote itself reports for refs/heads/<branch> (`git ls-remote`), or None when it cannot be asked."""
    rc, out = git(repo, "ls-remote", remote, "refs/heads/%s" % branch)
    if rc != 0:
        return None
    line = out.split("\n", 1)[0].split()
    return line[0] if line else ""


def cmd_vcs(a):
    """Lead-side evidence for the guard: a Codex worker that committed or pushed broke the brief's rules.

    `--snapshot` records the evidence before the dispatch; the check compares against it. Anything
    that cannot be read is UNVERIFIED (exit 2), never UPHELD."""
    rc, head = git(a.repo, "rev-parse", "HEAD")
    if rc != 0:
        print("UNVERIFIED  %s is not a git work tree, or HEAD cannot be read" % a.repo)
        return 2
    if a.snapshot:
        snap = {"head": head, "at": time.time()}
        if a.remote and a.branch:
            sha = remote_sha(a.repo, a.remote, a.branch)
            snap.update(remote=a.remote, branch=a.branch, remote_sha=sha)
        print(json.dumps(snap, sort_keys=True))
        return 0
    if not a.since:
        print("UNVERIFIED  no --since: take a --snapshot before the dispatch")
        return 2
    rc, _ = git(a.repo, "cat-file", "-e", "%s^{commit}" % a.since)
    if rc != 0:
        print("UNVERIFIED  --since %s is not a commit of this repository" % a.since[:12])
        return 2
    found, unverified = [], []
    if head != a.since:
        rc2, log = git(a.repo, "log", "--format=%H %ct %an", "%s..HEAD" % a.since)
        commits = [l.split(" ", 2) for l in log.splitlines() if l.strip()] if rc2 == 0 else []
        ignored = set(a.ignore or [])
        commits = [c for c in commits if not any(c[0].startswith(i) for i in ignored)]
        # The commits after the snapshot are the evidence; a commit time has one-second resolution, so the
        # start is floored before comparing.
        late = [c for c in commits if a.started is None or (len(c) > 1 and c[1].isdigit()
                                                             and int(c[1]) >= int(a.started))]
        if late:
            found.append("HEAD moved from %s to %s: %d commit(s) made during the dispatch -- a worker committed"
                         % (a.since[:12], head[:12], len(late)))
        else:
            unverified.append("HEAD moved from %s to %s, by commits older than the dispatch -- not the worker's"
                              % (a.since[:12], head[:12]))
    if a.remote or a.remote_sha:
        if not (a.remote and a.branch and a.remote_sha is not None):
            unverified.append("the push check needs --remote, --branch and the --remote-sha of the snapshot")
        else:
            now = remote_sha(a.repo, a.remote, a.branch)
            if now is None:
                unverified.append("`git ls-remote %s` failed -- the push cannot be checked" % a.remote)
            elif (now or None) != (a.remote_sha or None):   # "" on either side: no such branch on the remote
                found.append("%s/%s moved from %s to %s on the remote -- a push" % (
                    a.remote, a.branch, (a.remote_sha or "(none)")[:12], (now or "(none)")[:12]))
    if found:
        for f in found:
            print("VIOLATION  %s" % f)
        return 1
    if unverified:
        for u in unverified:
            print("UNVERIFIED  %s" % u)
        return 2
    print("UPHELD  no commit since %s%s" % (a.since[:12], " and no push to %s/%s" % (a.remote, a.branch)
                                            if a.remote else " (push not checked: no --remote)"))
    return 0


# ---------------------------------------------------------------- run (8.2.0): one command for a group's Codex lines

RUN_PARALLEL = 6
LEDGER = threading.RLock()                  # the run's shared files (dispatch.jsonl, cost.*, route.jsonl): one writer


def porcelain(repo, *pathspec):
    """[(status, path)] of `git status -z` -- NUL-separated, so a name with spaces or non-ASCII stays whole --
    or None when git cannot answer."""
    p = subprocess.run(["git", "-C", repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--"]
                       + list(pathspec), capture_output=True)
    if p.returncode != 0:
        return None
    out, parts, i = [], p.stdout.split(b"\0"), 0
    while i < len(parts):
        e = parts[i]
        i += 1
        if len(e) < 4:
            continue
        code, path = e[:2].decode("ascii", "replace"), e[3:].decode("utf-8", "surrogateescape")
        if code[0] in "RC":
            i += 1                           # a rename carries its source as the next entry
        out.append((code, path))
    return out


def tree_state(repo, files, exclude=None):
    """A fingerprint of the task's files -- or of the whole tree when it declares none -- to tell a writer that
    changed nothing. `exclude` (the run directory inside the repository) never counts: the runner writes there."""
    import hashlib
    spec = list(files) if files else ["."]
    if exclude:
        spec.append(":(exclude)%s" % exclude)
    status = porcelain(repo, *spec)
    p = subprocess.run(["git", "-C", repo, "diff", "HEAD", "--"] + spec, capture_output=True)
    if status is None or p.returncode != 0:
        return None
    h = hashlib.sha256(p.stdout)
    for code, path in sorted(status):
        h.update(("%s %s\0" % (code, path)).encode("utf-8", "surrogateescape"))
        full = os.path.join(repo, path)
        if code == "??" and os.path.isfile(full):
            try:
                h.update(io.open(full, "rb").read())   # an untracked file's content is not in `git diff`
            except OSError:
                pass
    return h.hexdigest()


def script(name, *args, **kw):
    """Run one of this plugin's scripts; (exit status, stdout + stderr). Scripts that write the run's shared
    files run one at a time."""
    argv = [sys.executable, os.path.join(HERE, name)] + [str(x) for x in args]
    with LEDGER:
        p = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=kw.get("timeout", 300))
    return p.returncode, (p.stdout or "") + (p.stderr or "")


GUARDED = "guarded"                              # call_codex: the guard refused, nothing was launched (never an exit code)
OPEN_FAILED = "open-failed"                      # call_codex: (OPEN_FAILED, cause) -- a file would not open, nothing launched


def call_codex(argv, brief, stream, err, timeout, guard=None):
    """Run one `codex exec` in its own process group; on timeout the whole group is stopped before returning,
    so nothing it started keeps writing after the verdict. `guard`, when given, is asked last -- after every file
    is open, right before the process starts -- and a reason from it returns GUARDED with nothing launched."""
    import signal
    files = []
    try:
        for path, mode in ((brief, "rb"), (stream, "wb"), (err, "wb")):
            files.append(io.open(path, mode))
    except OSError as exc:
        for fh in files:
            fh.close()
        # a file that will not open: the guard still decides first, so a registered line whose mode changed
        # reruns on Claude; otherwise the cause is kept, never read as a process exit code
        if guard and guard():
            return GUARDED
        return (OPEN_FAILED, "%s: %s" % (exc.__class__.__name__, exc))
    with files[0] as fin, files[1] as fout, files[2] as ferr:
        why = guard() if guard else None
        if why:
            ferr.write(("route.py run: not launched -- %s\n" % why).encode("utf-8"))
            return GUARDED
        try:
            proc = subprocess.Popen(argv, stdin=fin, stdout=fout, stderr=ferr, start_new_session=True)
        except OSError as exc:
            ferr.write(("route.py run: %s\n" % exc).encode("utf-8"))
            return 127
        try:
            return proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # TERM the whole group, give it a moment, then KILL whatever of the group is left -- children
            # outlive their parent, so the parent exiting is not the group being gone
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            time.sleep(0.5)
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            ferr.write(("\nroute.py run: no answer within %ss -- the call and its children were stopped\n"
                        % timeout).encode("utf-8"))
            return 124


def mode_changed(row, repo, data):
    """The reason a planned Codex line must not run now -- quota-handoff holds the session, or orchestrate, or the
    pair its cell resolves to, is not what the plan composed -- or None. Read again before the registration and once more right before the call, so
    a switch made while `run` runs is seen; one made in the milliseconds between that read and the process start
    is not (RB85). The last read is `call_codex`'s guard, after every file is open."""
    import models
    held = handoff_hold()
    if held:
        return held
    try:
        before = models.config_stamp(repo, data)
        now = models.Context(repo, row.get("profile"), data)
        planned = row.get("orchestrate") or "tier"
        if now.orchestrate != planned:
            return ("the plan was made under orchestrate %s; orchestrate is now %s (source: %s) -- plan the group "
                    "again" % (planned, now.orchestrate, now.orchestrate_source))
        pair = now.effective(row["cell"], "codex")
    except Exception:                                            # noqa: BLE001
        return None
    if row.get("model") and (pair["model"], pair["effort"]) != (row.get("model"), row.get("effort")):
        return ("the plan composed %s · %s for cell %s; it resolves to %s · %s now -- plan the group again"
                % (row.get("model"), row.get("effort"), row["cell"], pair["model"], pair["effort"]))
    last = models.orchestrate_now(repo, data)            # the very last read: the mode alone, nothing after it
    if last != planned:
        return ("the plan was made under orchestrate %s; orchestrate is now %s -- plan the group again"
                % (planned, last))
    if models.config_stamp(repo, data) != before:
        return "the configuration changed while it was read -- plan the group again"
    return None


def run_one(row, a, brief, files, out, state):
    """Compose, register, call, record and rule on one Codex line; fills `out` with the outcome."""
    task, key, attempt = row["task"], row["key"], str(row.get("attempt") or 1)
    stem = os.path.splitext(row["last"])[0]
    composed, err = stem + ".brief.md", stem + ".err"
    agent = os.path.splitext(os.path.basename(row["role_file"]))[0] if row.get("role") == "reader" and \
        row.get("role_file") else "ktkit-%s" % row["role"]
    # the repository exactly as the plan wrote it into the command: `one --decision` composes the same one
    repo = row["argv"][row["argv"].index("-C") + 1]
    common = ["--repo", repo] + (["--data", a.data] if a.data else [])
    # 1. compose first: a brief the role refuses never registers a key it would then hold
    rc, text = script("route.py", "one", "--decision", "--role", row["role"], "--brief", brief, "--task", task,
                      "--base", a.base, "--out", composed, *common)
    if rc != 0:
        out.update(outcome="not-run", reason="route.py one: %s" % text.strip()[-300:])
        return
    with state["lock"]:
        stop = state["out"]
    if stop:
        out.update(outcome="not-run", reason="%s -- plan the group again: the rest goes to Claude" % stop)
        return
    changed = mode_changed(row, repo, a.data)
    if changed:
        out.update(outcome="not-run", reason=changed)
        return
    rc, text = script("dispatch_log.py", "--base", a.base, "--engine", "codex", "--cell", row["cell"], "--key", key,
                      "--task", task, "--attempt", attempt, "--agent", agent, "--agent-type", "codex",
                      "--wave", a.group, "--profile", row.get("profile") or 1, "--payload-file", composed, *common)
    if rc != 0:
        out.update(outcome="not-run", reason="dispatch_log.py refused the registration: %s" % text.strip()[-300:])
        return
    writes = not row.get("read_only")
    snap = before = None
    real = os.path.realpath(repo)
    exclude = os.path.relpath(os.path.realpath(a.base), real) \
        if (os.path.realpath(a.base) + os.sep).startswith(real + os.sep) else None
    if writes:
        rc, text = script("route.py", "vcs", "--repo", repo, "--snapshot",
                          *(["--remote", a.remote, "--branch", a.branch] if a.remote and a.branch else []))
        try:
            snap = json.loads(text) if rc == 0 else None
        except ValueError:
            snap = None
        before = tree_state(repo, files, exclude)
    with state["lock"]:
        stop = state["out"]
    if stop:
        # registered, never launched: it reruns on Claude under `<key>-claude`, like any fallback
        out.update(outcome="claude", reason="%s after this line was registered" % stop,
                   verdict={"engine": "claude", "fallback_from": "codex", "reason": "quota stop before launch",
                            "escalation": False, "claude_cell": row.get("claude_cell"),
                            "claude_agent": row.get("claude_agent")})
        return
    for stale in (row["last"], row["stream"]):
        try:
            os.remove(stale)                     # an answer left by an earlier call is never this call's
        except OSError:
            pass
    seen = {}

    def guard():
        seen["why"] = mode_changed(row, repo, a.data)
        return seen["why"]
    started = time.time()
    status = call_codex(row["argv"], composed, row["stream"], err, a.timeout, guard)
    open_error = None
    if isinstance(status, tuple):                    # (OPEN_FAILED, its cause): kept per call, never shared
        status, open_error = status
    if status in (GUARDED, OPEN_FAILED):
        # registered, never launched: like a quota stop, it reruns on Claude under `<key>-claude`; no cost and no
        # fallback is recorded, because nothing ran and an older .err must not be read as this call's
        why = seen.get("why") if status == GUARDED else "a file of the call would not open (%s)" % open_error
        out.update(outcome="claude", reason="%s, after this line was registered" % why,
                   verdict={"engine": "claude", "fallback_from": "codex",
                            "reason": ("quota-handoff hold before launch" if why.startswith("quota-handoff") else
                                       "orchestrate changed before launch") if status == GUARDED else "not launched",
                            "escalation": False, "claude_cell": row.get("claude_cell"),
                            "claude_agent": row.get("claude_agent")})
        return
    out.update(exit=status, seconds=round(time.time() - started, 1), reply=row["last"], stream=row["stream"],
               stderr=err)
    rc, text = script("cost_log.py", "codex", "--base", a.base, "--key", key, "--stream", row["stream"],
                      "--exit", status)
    if rc != 0:
        out["cost"] = "NOT-RECORDED  %s" % text.strip()[-200:]
    fb = ["fallback", "--base", a.base, "--task", task, "--group", a.group, "--attempt", attempt, "--key", key,
          "--exit", status, "--role", row["role"], "--reply-file", row["last"], "--stderr-file", err]
    if writes and before is not None and tree_state(repo, files, exclude) == before:
        fb.append("--no-diff")
    rc, text = script("route.py", *fb)
    try:
        verdict = json.loads(text.strip().splitlines()[-1])
    except (ValueError, IndexError):
        verdict = {"engine": "claude", "fallback_from": "codex", "reason": "route.py fallback unreadable: %s"
                   % text.strip()[-200:], "escalation": False, "claude_cell": row.get("claude_cell"),
                   "claude_agent": row.get("claude_agent")}
    out["verdict"] = verdict
    out["outcome"] = "paused" if verdict.get("paused") else ("stands" if verdict.get("engine") == "codex" else "claude")
    if verdict.get("reason") == "quota":
        with state["lock"]:
            state["out"] = "Codex refused a call for quota"
    if writes:
        if not snap:
            out["vcs"] = "UNVERIFIED  no snapshot before the call -- check the worker's commits and pushes by hand"
        else:
            args = ["vcs", "--repo", repo, "--since", snap["head"], "--started", snap["at"]]
            if snap.get("remote"):
                args += ["--remote", snap["remote"], "--branch", snap["branch"], "--remote-sha", snap.get("remote_sha") or ""]
            for sha in a.ignore or []:
                args += ["--ignore", sha]
            rc, text = script("route.py", *args)
            out["vcs"] = text.strip().splitlines()[0] if text.strip() else "UNVERIFIED  no output"
        if out["vcs"].startswith("VIOLATION"):
            out["outcome"] = "violation"         # a commit or push by the worker never stands, whatever it replied
    if out["outcome"] == "stands" and row.get("role") in ("worker", "bulk-edit", "translate"):
        # a well-formed reply that says the work failed or lacked input is not a result
        try:
            first = next((l.strip() for l in io.open(row["last"], encoding="utf-8") if l.strip()), "")
        except OSError:
            first = ""
        if first.startswith("FAILED:"):
            out["outcome"] = "failed"
        elif first.startswith("BLOCKED:"):
            out["outcome"] = "blocked"
    if row.get("role") in ("reader", "analyst") and out["outcome"] == "stands":
        try:
            last = [l.strip() for l in io.open(row["last"], encoding="utf-8").read().splitlines() if l.strip()][-1]
            out["rows"] = int(re.search(r"rows:\s+(\d+)", last).group(1))
        except (OSError, IndexError, AttributeError):
            pass


def settled(base, task, tasks, profile, any_profile=False):
    """True when the lead has accepted `task`: its last attempt on this profile passed, or its status says done.
    A Codex verdict that stood is not enough -- the lead runs its verify first (`/ktkit:lead`, step 4). Without the
    table (orchestrate share) the last attempt on any profile counts."""
    fields = tasks.get(task) or {}
    atts = [x for x in fields.get("attempts") or [] if any_profile or str(x.get("profile")) == str(profile)]
    if atts:
        return atts[-1].get("verdict") == "pass"
    return fields.get("status") == "done"


def cmd_run(a):
    """Every Codex line of a group's latest plan, in one command: what a lead did in six (8.2.0)."""
    a.base = os.path.abspath(a.base)
    ledger = read_jsonl(os.path.join(a.base, "route.jsonl"))
    plans = [r for r in ledger if r.get("kind") in ("route", "plan") and r.get("group") == a.group]
    if not plans:
        print("NO-PLAN  group %s has no plan in %s -- run `route.py plan` first" % (a.group, a.base))
        return 2
    latest = plans[-1].get("plan_id")
    batch = [r for r in plans if r.get("plan_id") == latest and r.get("kind") == "route"] if latest else \
        list({r["task"]: r for r in plans if r.get("kind") == "route"}.values())
    only = set(t for t in (a.only or "").split(",") if t)
    lines = [r for r in batch if r.get("engine") == "codex" and (not only or r["task"] in only)]
    if not lines:
        print("NO-CODEX-LINES  the latest plan of group %s sends nothing to codex%s -- dispatch its claude lines as "
              "usual" % (a.group, " among --only" if only else ""))
        return 2
    planned = max([(r.get("planned_epoch") or 0) for r in batch] or [0])
    refused = [r for r in ledger if r.get("kind") == "fallback" and (r.get("decision") or {}).get("reason") == "quota"
               and (r.get("epoch") or 0) > planned]
    done_keys = {r.get("key") for r in ledger if r.get("kind") == "fallback"}
    tasks, _ = read_execution(a.base, a.tasks)
    root = os.path.realpath(a.repo) if a.repo else None
    import models
    modes = {}
    held = handoff_hold()
    results, runnable = {}, []
    for r in lines:
        res = {"task": r["task"], "key": r.get("key"), "role": r.get("role"), "engine": "codex"}
        results[r["task"]] = res
        brief = os.path.join(a.briefs, r["task"] + ".md")
        target = os.path.realpath(r["argv"][r["argv"].index("-C") + 1]) if "-C" in (r.get("argv") or []) else None
        where = target or root or os.getcwd()
        if where not in modes:
            now = models.Context(where, None, a.data)
            modes[where] = (now.orchestrate, now.orchestrate_source)
        mode_now, mode_source = modes[where]
        if held:
            res.update(outcome="not-run", reason=held)
        elif tasks and r["task"] not in tasks:
            res.update(outcome="not-run", reason="%s is no longer in the task file -- plan the group again" % r["task"])
        elif mode_now != (r.get("orchestrate") or "tier"):
            res.update(outcome="not-run", reason="the plan was made under orchestrate %s; orchestrate is now %s "
                       "(source: %s) -- plan the group again" % (r.get("orchestrate") or "tier", mode_now, mode_source))
        elif refused:
            res.update(outcome="not-run", reason="Codex refused a call for quota after this plan -- plan the group "
                       "again: the rest goes to Claude")
        elif r.get("transport") == "o":
            res.update(outcome="not-run", reason="transport o: follow references/models.md \"Transport `o`\"")
        elif root and target and root != target:
            res.update(outcome="not-run", reason="the plan composed this call for %s, not --repo %s" % (target, root))
        elif r.get("key") in done_keys:
            res.update(outcome="already-run", reason="key %s already has a verdict -- record its attempt and plan "
                       "the group again for a new one" % r.get("key"))
        elif not os.path.isfile(brief):
            res.update(outcome="not-run", reason="no brief at %s" % brief)
        else:
            res["brief"] = brief
            runnable.append(r)
    if len(runnable) > a.parallel:
        for r in runnable[a.parallel:]:
            results[r["task"]].pop("brief", None)
            results[r["task"]].update(outcome="not-run", reason="past the batch of %d -- plan the group again (the "
                                      "quota is read again) and run the next batch" % a.parallel)
        runnable = runnable[:a.parallel]
    here = {r["task"] for r in runnable}
    profile = (runnable[0].get("profile") if runnable else None) or 1
    for r in list(runnable):
        waits = [t for t in r.get("after") or [] if not settled(a.base, t, tasks, profile,
                                                                  (r.get("orchestrate") or "tier") != "tier")]
        if waits:
            results[r["task"]].pop("brief", None)
            results[r["task"]].update(outcome="not-run", reason="waits for %s, not accepted yet (a passing "
                                      "attempt or `status: done`) -- run again with --only %s once it is"
                                      % (", ".join(waits), r["task"]))
            runnable.remove(r)
            here.discard(r["task"])
    state = {"lock": threading.Lock(), "out": None}
    events = {r["task"]: threading.Event() for r in runnable}
    work_root = root or os.getcwd()

    def worker(r):
        res = results[r["task"]]
        try:
            for dep in [t for t in r.get("after") or [] if t in events]:
                events[dep].wait()
                if results[dep].get("outcome") != "stands":
                    res.pop("brief", None)
                    res.update(outcome="not-run", reason="waits for %s, which did not stand (%s) -- run again with "
                               "--only %s once it does" % (dep, results[dep].get("outcome"), r["task"]))
                    return
            files = sorted({repo_rel(p, work_root) for p in task_files(a.base, tasks.get(r["task"]) or {})})
            run_one(r, a, res.pop("brief"), files, res, state)
        except Exception as exc:                            # noqa: BLE001 -- one line's failure never stops the rest
            res.pop("brief", None)
            res["error"] = "route.py run: %s: %s" % (exc.__class__.__name__, exc)
            v = res.get("verdict")
            if v:
                res["outcome"] = "paused" if v.get("paused") else ("stands" if v.get("engine") == "codex" else "claude")
            else:
                res["outcome"] = "claude" if "exit" in res else "not-run"
        finally:
            if res.get("verdict") or res.get("exit") is not None:
                with LEDGER:
                    try:
                        with io.open(os.path.join(a.base, "route.jsonl"), "a", encoding="utf-8") as fh:
                            fh.write(json.dumps({"kind": "run", "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                                 "epoch": time.time(), "task": r["task"], "key": r.get("key"),
                                                 "outcome": res.get("outcome"), "vcs": res.get("vcs")},
                                                sort_keys=True) + "\n")
                    except OSError:
                        pass
            events[r["task"]].set()

    threads = [threading.Thread(target=worker, args=(r,)) for r in runnable]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for r in lines:
        res = results[r["task"]]
        res.pop("brief", None)
        if res.get("outcome") == "claude" and not res.get("verdict"):
            res["verdict"] = {"engine": "claude", "fallback_from": "codex", "reason": res.get("error"),
                              "claude_cell": r.get("claude_cell"), "claude_agent": r.get("claude_agent")}
        print(json.dumps(res, sort_keys=True))
    # the lines run one at a time wrote the shared pages one at a time; render them once more from the ledgers
    script("cost_log.py", "render", "--base", a.base)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="route.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    o = sub.add_parser("one", help="compose one Codex brief and print the codex exec command")
    o.add_argument("--role", required=True, choices=sorted(ROLES))
    o.add_argument("--brief", required=True, help="the lead's brief, used unchanged under the header")
    o.add_argument("--task", required=True)
    o.add_argument("--cell", default=None, help="default: the role's cell")
    o.add_argument("--attempt", default="1")
    o.add_argument("--profile", type=int, choices=(1, 2), default=None)
    o.add_argument("--orchestrate", default=None, choices=("off", "share", "tier"),
                   help="without --decision: the mode to compose under (default: the one in force)")
    o.add_argument("--repo", default=None)
    o.add_argument("--data", default=None)
    o.add_argument("--base", default=None, help="the chain directory, written into the checkpoint rules")
    o.add_argument("--role-file", default=None, help="the repository's own role file, named in the header")
    o.add_argument("--out", default=None, help="write the brief here instead of printing it")
    o.add_argument("--last", default=None, help="the file codex writes its last message to (-o)")
    o.add_argument("--skills-dir", default=None,
                   help="where the L2 copies live (default ~/.agents/skills); a current copy is named, not embedded")
    o.add_argument("--decision", action="store_true",
                   help="take cell, profile, attempt, role file and -o file from the task's last plan row (needs --base)")
    c = sub.add_parser("check", help="check a reply on stdin against the role's format")
    c.add_argument("--role", required=True, choices=sorted(ROLES))
    s = sub.add_parser("show", help="both quota readings, the engine mode in force and their sources")
    s.add_argument("--base", default=None)
    s.add_argument("--repo", default=None)
    s.add_argument("--json", action="store_true")
    s.add_argument("--data", default=None)
    s.add_argument("--engine", default=None)
    p = sub.add_parser("plan", help="route one parallel_group: one JSON line per task")
    p.add_argument("--base", required=True)
    p.add_argument("--group", required=True)
    p.add_argument("--engine", default=None, choices=("claude", "codex", "auto"))
    p.add_argument("--profile", type=int, choices=(1, 2), default=None)
    p.add_argument("--tight", type=finite("--tight", 0, 100), default=70.0, help="percent at which a side is tight (default 70)")
    p.add_argument("--margin", type=finite("--margin", 0, 100), default=10.0, help="points two ok sides must differ by to switch (default 10)")
    p.add_argument("--wind-down", type=finite("--wind-down", 0, 100), default=96.0,
                   help="Claude percent that is `out` -- pass the run's --wind-down (default 96)")
    p.add_argument("--tasks", default=None, help="a task file in execution.yml's shape, for a dispatch outside step 05")
    p.add_argument("--balance", default=None, choices=("pace", "percent"),
                   help="how auto weighs two ok sides: `pace` (default, 8.2.0) -- the side further behind an even "
                        "spend of its window; `percent` -- the lower percent past --margin (8.1.0). Default: env "
                        "KTKIT_BALANCE, then `balance:` of models.yml, then the switch (`/ktkit:config balance`)")
    p.add_argument("--transport", default=None, choices=("x", "o"),
                   help="`o` lets parallel writing Codex tasks go to Orca workers; off unless given (G14)")
    p.add_argument("--keep-open", action="store_true", help="with --transport o: keep each worker's chat open")
    p.add_argument("--challenge", action="store_true", help="turn A24 on: Codex challenges a spec, plan or fix.md (off by default)")
    p.add_argument("--after-probe", action="store_true", help="the second plan of a group after its probe ran")
    p.add_argument("--readings", default=None, help="a JSON file {claude: {...}, codex: {...}} instead of reading now")
    p.add_argument("--codex-callable", default="auto", choices=("auto", "yes", "no"))
    p.add_argument("--repo", default=None)
    p.add_argument("--data", default=None)
    fb = sub.add_parser("fallback", help="after one Codex call: does the result stand, or rerun on claude")
    fb.add_argument("--base", required=True)
    fb.add_argument("--task", required=True)
    fb.add_argument("--exit", type=int, required=True)
    fb.add_argument("--stderr-file", default=None)
    fb.add_argument("--stream-file", default=None,
                    help="the call's --json stream; default the decision's `stream` -- read for quota errors")
    fb.add_argument("--no-diff", action="store_true", help="the call produced no diff")
    fb.add_argument("--read-only", action="store_true", help="a read-only role: no diff is expected")
    fb.add_argument("--role", default=None, choices=sorted(ROLES), help="the role contract the call ran under")
    fb.add_argument("--reply-file", default=None, help="the call's last message (-o file), checked against the role")
    fb.add_argument("--group", default=None)
    fb.add_argument("--attempt", default=None)
    fb.add_argument("--key", default=None, help="the dispatch key the call was registered under")
    rn = sub.add_parser("run", help="run every Codex line of a group's latest plan: register, compose, call, "
                                    "record, rule -- one JSON line per task")
    rn.add_argument("--base", required=True)
    rn.add_argument("--group", required=True)
    rn.add_argument("--briefs", required=True, help="a directory holding <task>.md, the lead's brief of each line")
    rn.add_argument("--tasks", default=None, help="the task file the plan read, for each task's files")
    rn.add_argument("--only", default=None, help="comma-separated tasks: run only these lines")
    rn.add_argument("--parallel", type=int, default=RUN_PARALLEL,
                    help="Codex calls of one batch (default 6); lines past it wait for the next plan")
    rn.add_argument("--timeout", type=int, default=1800, help="seconds one call may take (default 1800)")
    rn.add_argument("--remote", default=None, help="with --branch: check that no writer pushed")
    rn.add_argument("--branch", default=None)
    rn.add_argument("--ignore", action="append", default=[], help="a SHA the lead committed itself (repeat), passed to vcs")
    rn.add_argument("--repo", default=None)
    rn.add_argument("--data", default=None)
    v = sub.add_parser("vcs", help="did a worker commit or push since <sha>")
    v.add_argument("--repo", required=True)
    v.add_argument("--snapshot", action="store_true", help="print the evidence to compare against later (JSON)")
    v.add_argument("--since", default=None, help="HEAD of the snapshot")
    v.add_argument("--started", type=float, default=None, help="epoch seconds the dispatch started (the snapshot's `at`)")
    v.add_argument("--remote", default=None, help="the remote to ask with git ls-remote, e.g. origin")
    v.add_argument("--branch", default=None)
    v.add_argument("--remote-sha", default=None, help="the remote SHA of the snapshot")
    v.add_argument("--ignore", action="append", default=[], help="a SHA the lead committed itself (repeat), e.g. --full's commit of another task")
    a = ap.parse_args(argv)
    if a.cmd == "one":
        return cmd_one(a)
    if a.cmd == "check":
        return cmd_check(a)
    if a.cmd == "show":
        return cmd_show(a)
    if a.cmd == "plan":
        return cmd_plan(a)
    if a.cmd == "fallback":
        return cmd_fallback(a)
    if a.cmd == "vcs":
        return cmd_vcs(a)
    if a.cmd == "run":
        return cmd_run(a)
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
