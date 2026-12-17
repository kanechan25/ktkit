#!/usr/bin/env python3
"""/ktkit:codex-audit -- an independent Codex audit of one markdown file, with a gate proven from files.

Python 3.9, stdlib only. Subcommands:
  find      markdown files changed recently in this repository and its artifact root (input candidates)
  prepare   round 1: pin the code, save the pre-image and an inventory, take the lock, write the Codex brief and
            print the one launch line. Round >= 2 (`--round N --audit-dir --contest-file`): a debate round in which
            the author contests Codex rows with its own evidence and Codex answers UPHOLD / WITHDRAW / AMEND
  record    after Codex is done: prove nothing but the target changed, run the gate, write report.md
  finalize  close the debate: AGREED, or RULED by the author on rows still contested
  not-run   record that Codex could not run (exact reason) and release the lock
  status    list audits (pending first)

Nothing here is specific to one repository. Defaults come from the repository the command runs in; a repository
may add sources and roots in `<repo>/.claude/claude/codex-audit.json` (see references/profile.md).
Console output never echoes document text; report.md (a local file) does.
"""

import argparse
import datetime as dt
import difflib
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
PLUGIN = SKILL.parent.parent
sys.path.insert(0, str(HERE))
import audit_gate as G  # noqa: E402

BRIEF = SKILL / "references" / "brief.md"
PROFILE_REL = os.path.join(".claude", "claude", "codex-audit.json")
MODES = ("overwrite", "keep-marker", "strike")
LAUNCHERS = ("exec", "orca")
VERDICTS = G.VERDICTS
VERDICT_RE = re.compile(r"^\W*(Confirmed|Rejected|Incomplete|Unverifiable)\b")
NONE_RE = re.compile(r"^\W*(none|n/a|-|—)?\W*$", re.I)
WITHDRAW_RE = re.compile(r"withdraw", re.I)
CX_MARK_RE = G.CX_MARK_RE
STRIKE_RE = re.compile(r"~~[^~]+~~")
PLACEHOLDER_RE = re.compile(r"\{\{[A-Z_]+\}\}")
LABEL_RE = re.compile(r"\bas above\b|\bsee above\b|\b(?:see|cf\.)\s+[A-Z]{1,4}-?\d+\b", re.I)
FALSIFIER_RE = re.compile(r"\b(?:wrong if|falsifier)\s*:", re.I)
PROFILE_KEYS = ("sources", "target_roots", "refuse_roots", "refuse_names", "evidence_roots", "protected_roots",
                "default_mode", "max_rounds", "min_overlap", "lang", "launcher", "find_since_minutes")
DEFAULT_LANG = "the language the target's prose is written in"
QUOTA_OUT_PCT = 96   # the threshold preflight.py treats as out


class AuditError(Exception):
    pass


# ----------------------------------------------------------------------------- basics
def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p) -> str:
    return sha256_bytes(Path(p).read_bytes())


def real(p) -> str:
    return os.path.realpath(str(p))


def under(path, root) -> bool:
    p, r = real(path), real(root)
    return p == r or p.startswith(r + os.sep)


def git(root, *args, check=False) -> str:
    p = subprocess.run(["git", "-C", str(root)] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and p.returncode != 0:
        raise AuditError("git %s failed: %s" % (" ".join(args), p.stderr.decode("utf-8", "replace").strip()[:300]))
    return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else ""


def toplevel(path) -> str:
    d = str(path) if os.path.isdir(str(path)) else os.path.dirname(str(path))
    if not d or not os.path.isdir(d):
        return ""
    out = git(d, "rev-parse", "--show-toplevel").strip()
    return real(out) if out else ""


def mask(text: str) -> str:
    return G.mask(text)


def norm(text: str) -> str:
    text = re.sub(r"[*_~`|>#\"“”'’‘「」『』«»]", " ", text)
    text = re.sub(r"^\s*(?:[-+]|\d+\.)\s+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def overlap(a: str, b: str, k: int) -> bool:
    """True when a and b share a run of at least min(k, len(a)) characters after normalisation."""
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    need = min(k, len(na))
    m = difflib.SequenceMatcher(None, na, nb, autojunk=False).find_longest_match(0, len(na), 0, len(nb))
    return m.size >= need


def codex_homes() -> list:
    out = []
    for h in (os.environ.get("CODEX_HOME"), os.path.expanduser("~/.codex")):
        if h and real(h) not in out:
            out.append(real(h))
    return out


# ----------------------------------------------------------------------------- configuration
def cwd_repo(flag=None) -> str:
    if flag:
        top = toplevel(os.path.abspath(flag))
        if not top:
            raise AuditError("--repo %s is not inside a git repository" % flag)
        return top
    top = toplevel(os.getcwd())
    if not top:
        raise AuditError("%s is not inside a git repository: ktkit needs one (or pass --repo <dir>)" % os.getcwd())
    return top


def load_profile(repo: str) -> dict:
    path = os.environ.get("CODEX_AUDIT_PROFILE") or os.path.join(repo, PROFILE_REL)
    if not os.path.isfile(path):
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except ValueError as exc:
        raise AuditError("profile %s is not valid JSON: %s" % (path, exc))
    if not isinstance(data, dict):
        raise AuditError("profile %s must be a JSON object" % path)
    unknown = sorted(k for k in data if k not in PROFILE_KEYS and not k.startswith("_"))
    if unknown:
        raise AuditError("profile %s has unknown keys %s (known: %s)" % (path, ", ".join(unknown), ", ".join(PROFILE_KEYS)))
    return data


def resolve_cfg(repo: str) -> dict:
    """Defaults from the repository, then the repository's own profile. List keys add to the defaults."""
    prof = load_profile(repo)
    art = real(os.path.join(repo, ".claude", "claude"))
    store = os.path.join(art, "codex-audit")

    def paths(key):
        v = prof.get(key) or []
        if not isinstance(v, list):
            raise AuditError("profile key %s must be a list" % key)
        return [real(p if os.path.isabs(os.path.expanduser(p)) else os.path.join(repo, p)) for p in
                (os.path.expanduser(x) for x in v)]

    sources = []
    for s in prof.get("sources") or []:
        if not isinstance(s, dict) or not s.get("label") or not s.get("path"):
            raise AuditError("each profile source needs a label and a path")
        p = os.path.expanduser(s["path"])
        sources.append({"label": s["label"], "path": real(p if os.path.isabs(p) else os.path.join(repo, p)),
                        "note": s.get("note") or ""})
    mode = prof.get("default_mode") or "overwrite"
    launcher = prof.get("launcher") or "exec"
    if mode not in MODES:
        raise AuditError("profile default_mode %r is not one of %s" % (mode, ", ".join(MODES)))
    if launcher not in LAUNCHERS:
        raise AuditError("profile launcher %r is not one of %s" % (launcher, ", ".join(LAUNCHERS)))

    def uniq(xs):
        out = []
        for x in xs:
            if x not in out:
                out.append(x)
        return out

    extra_targets = paths("target_roots")
    return {
        "repo": repo,
        "artifact_root": art,
        "audit_store": store,
        "runs": os.path.join(store, "runs"),
        "lock_dir": os.path.join(store, ".locks"),
        "notes": os.path.join(store, "notes"),
        "target_roots": uniq([repo, art] + extra_targets),
        "refuse_roots": uniq([os.path.join(store, "runs"), os.path.join(store, ".locks"),
                              real(os.path.join(repo, ".claude", "skills")), real(os.path.join(repo, ".claude", "hooks")),
                              real(os.path.join(repo, ".claude", "agents")), os.path.join(art, "lead"),
                              os.path.join(art, "delegate"), os.path.join(art, "chain")] + paths("refuse_roots")),
        "refuse_names": list(prof.get("refuse_names") or []),
        "refuse_dir_names": [".git", "node_modules"],
        "evidence_roots": uniq([art] + [s["path"] for s in sources] + paths("evidence_roots") + extra_targets),
        "protected_roots": uniq([real(os.path.join(repo, ".claude")), art] + paths("protected_roots")),
        "sources": sources,
        "default_mode": mode,
        "launcher": launcher,
        "lang": prof.get("lang") or DEFAULT_LANG,
        "max_rounds": int(prof.get("max_rounds") or 4),
        "min_overlap": int(prof.get("min_overlap") or 20),
        "find_since_minutes": int(prof.get("find_since_minutes") or 120),
    }


# ----------------------------------------------------------------------------- target and repository
def resolve_target(raw: str, cwd, c: dict) -> Path:
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = Path(cwd) / p
    t = Path(real(p))
    if not t.is_file():
        raise AuditError("target not found: %s" % raw)
    if t.suffix.lower() != ".md":
        raise AuditError("target must be a .md file: %s" % t)
    if not any(under(t, r) for r in c["target_roots"]):
        raise AuditError("target %s is outside this repository and its artifact root (%s); add its folder to "
                         "target_roots in %s" % (t, ", ".join(c["target_roots"]), PROFILE_REL))
    for r in c["refuse_roots"]:
        if under(t, r):
            raise AuditError("target %s is under %s, which is not audited (run state, skill files or a refused root)"
                             % (t, r))
    if t.name in c["refuse_names"]:
        raise AuditError("%s is a refused file name in %s" % (t.name, PROFILE_REL))
    if set(t.parts[:-1]) & set(c["refuse_dir_names"]):
        raise AuditError("target %s is inside a refused folder (%s)" % (t, ", ".join(c["refuse_dir_names"])))
    return t


def pin_repo_for(target: Path, flag, repo: str) -> str:
    if flag:
        return repo
    return toplevel(str(target)) or repo


# ----------------------------------------------------------------------------- state captured around the run
def clone_digest(repo: str, exclude=()) -> str:
    """Tracked changes and untracked files of the repository, except the target itself and the audit's own files
    (both change by design while the audit runs)."""
    rels = [os.path.relpath(real(x), real(repo)) for x in exclude if under(x, repo)]
    spec = ["--", "."] + [":(exclude)%s" % r for r in rels] if rels else []
    parts = [git(repo, "diff", "--binary", "HEAD", *spec)]
    for f in sorted(x for x in git(repo, "ls-files", "--others", "--exclude-standard", "-z").split("\0") if x):
        fp = Path(repo) / f
        if any(under(fp, x) for x in exclude):
            continue
        parts.append("%s %s" % (f, sha256_file(fp) if fp.is_file() else "-"))
    return sha256_bytes("\n".join(parts).encode())


def digest_excludes(st: dict) -> list:
    c = st["cfg"]
    return [st["target"], c["runs"], c["lock_dir"]]


def refs_digest(repo: str) -> str:
    return sha256_bytes("\n".join([git(repo, "branch", "--list"), git(repo, "worktree", "list"),
                                   git(repo, "rev-parse", "HEAD"), git(repo, "diff", "--cached", "--binary")]).encode())


def lock_path(target: Path, c: dict) -> Path:
    d = Path(c["lock_dir"])
    return d / (hashlib.sha1(real(target).encode()).hexdigest() + ".lock")


def take_lock(target: Path, c: dict, owner: str) -> None:
    lk = lock_path(target, c)
    lk.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(lk), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise AuditError("%s is locked by another Codex audit (%s); record or not-run it first"
                         % (target, lk.read_text(encoding="utf-8", errors="replace").strip()))
    os.write(fd, ("codex-audit %s %s\n" % (owner, now())).encode())
    os.close(fd)


def release_lock(target: Path, c: dict) -> None:
    lk = lock_path(target, c)
    if lk.exists():
        lk.unlink()


def load_state(audit_dir) -> dict:
    p = Path(audit_dir) / "state.json"
    if not p.is_file():
        raise AuditError("no state.json in %s" % audit_dir)
    return json.loads(p.read_text(encoding="utf-8"))


def save_state(audit_dir, st: dict) -> None:
    (Path(audit_dir) / "state.json").write_text(json.dumps(st, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def all_states(c: dict) -> list:
    runs = Path(c["runs"])
    out = []
    if runs.is_dir():
        for d in sorted(runs.iterdir()):
            if (d / "state.json").is_file():
                try:
                    out.append((d, json.loads((d / "state.json").read_text(encoding="utf-8"))))
                except ValueError:
                    continue
    return out


# ----------------------------------------------------------------------------- preflight: Codex, quota, model
def _plugin_import(name):
    scripts = str(PLUGIN / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    return __import__(name)


def preflight(launcher: str) -> None:
    """Refuse before anything is written when Codex cannot run now. CODEX_AUDIT_SKIP_PREFLIGHT=1 skips it (tests)."""
    if os.environ.get("CODEX_AUDIT_SKIP_PREFLIGHT") == "1":
        return
    if not shutil.which("codex"):
        raise AuditError("not run: `codex` is not on PATH -- install and log in to the Codex CLI first")
    if launcher == "orca" and not shutil.which("orca"):
        raise AuditError("not run: --launcher orca but `orca` is not on PATH -- use the default launcher")
    try:
        hold = _plugin_import("route").handoff_hold()
    except Exception:                                            # noqa: BLE001 -- unreadable is not held
        hold = None
    if hold:
        raise AuditError("not run: %s" % hold)
    try:
        q = _plugin_import("codex_quota").read()
    except Exception:                                            # noqa: BLE001 -- no reading is not out
        q = {}
    if q.get("reached") or (isinstance(q.get("percent"), (int, float)) and q["percent"] >= QUOTA_OUT_PCT):
        raise AuditError("not run: Codex quota %s (%s) -- out" % (q.get("reached") or "%s%%" % q.get("percent"),
                                                                  q.get("source") or "rollout"))


def model_pair(repo: str, model, effort):
    """--model/--effort as given; else, under `orchestrate tier`, the senior cell on the codex engine; else none
    (Codex's own config.toml decides)."""
    if model or effort:
        return model, effort
    try:
        models = _plugin_import("models")
        if models.orchestrate_now(repo) != "tier":
            return None, None
        r = models.Context(repo).effective("senior", "codex")
        return r.get("model"), r.get("effort")
    except Exception:                                            # noqa: BLE001 -- no reading: Codex decides
        return None, None


# ----------------------------------------------------------------------------- brief
MODE_RULES = {
    "overwrite": ("Delete the wrong sentence and write the corrected sentence in its place. No strike-through, no marker: "
                  "the body must read as if it had been right from the start; the audit block is the only record.",
                  "as a plain line with no marker"),
    "keep-marker": ("Delete the wrong sentence and write the corrected sentence in its place, ending it with ` [Codex CX-n]` "
                    "(n = its row). No strike-through.",
                    "ending it with ` [Codex CX-n]`"),
    "strike": ("Keep the original visible: `~~<original sentence>~~ **[Codex CX-n]** <corrected sentence>` on the same line.",
               "starting it with `**[Codex CX-n]**`"),
}


def fill_spec(**kv) -> str:
    t = BRIEF.read_text(encoding="utf-8")
    body = t.split("```markdown\n", 1)[1].rsplit("\n```", 1)[0]
    for k, v in kv.items():
        body = body.replace("{{%s}}" % k, str(v))
    left = sorted(set(PLACEHOLDER_RE.findall(body)))
    if left:
        raise AuditError("brief placeholders left unfilled: %s" % ", ".join(left))
    return body + "\n"


def sources_text(sources: list) -> str:
    if not sources:
        return "- none declared for this repository"
    return "\n".join("- %s%s: %s" % (s["label"], " (%s)" % s["note"] if s.get("note") else "", s["path"]) for s in sources)


SCOPE_LINES_RE = re.compile(r"^L?(\d+)\s*-\s*L?(\d+)$", re.I)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")


def resolve_scope(spec: str, text: str) -> dict:
    """`L12-L40` (file line numbers) or `§ <heading>` (one section, down to the next heading of the same or a higher
    level). Stored as two anchor lines just outside the range that are unique in the body: Codex may not edit them,
    so the range is found again in every round even after edits inside it."""
    lines, raw = text.splitlines(), spec.strip()
    m = SCOPE_LINES_RE.match(raw)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if not 1 <= a <= b <= len(lines):
            raise AuditError("--scope %s is outside the file (1-%d)" % (raw, len(lines)))
        label = "lines %d-%d" % (a, b)
    else:
        q = raw.lstrip("§").strip().lstrip("#").strip().lower()
        heads = [(i, HEADING_RE.match(l)) for i, l in enumerate(lines) if HEADING_RE.match(l)]
        hits = [(i, h) for i, h in heads if h.group(2).lower() == q] or [(i, h) for i, h in heads if q and q in h.group(2).lower()]
        if len(hits) != 1:
            raise AuditError("--scope %s matches %d headings; give the exact heading text or a line range L<a>-L<b>"
                             % (raw, len(hits)))
        i, h = hits[0]
        lvl = len(h.group(1))
        j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith(G.AUDIT_BEGIN)
                  or (HEADING_RE.match(lines[k]) and len(HEADING_RE.match(lines[k]).group(1)) <= lvl)), len(lines))
        a, b, label = i + 1, j, "section %s" % lines[i].strip()
    body = G._outside_block(text).splitlines()

    def anchor(idxs):
        return next((lines[k] for k in idxs if lines[k].strip() and body.count(lines[k]) == 1), None)

    return {"spec": raw, "label": label, "lines": [a, b], "before": anchor(range(a - 2, -1, -1)),
            "after": anchor(range(b, len(lines)))}


def scope_text(scopes) -> str:
    if not scopes:
        return "The whole file."
    parts = []
    for s in scopes:
        edge = []
        if s["before"]:
            edge.append("starts after the line `%s`" % s["before"].strip()[:80].replace("`", "'"))
        if s["after"]:
            edge.append("ends before the line `%s`" % s["after"].strip()[:80].replace("`", "'"))
        parts.append("- %s of the file as it was before round 1 (%s)" % (s["label"], ", ".join(edge) or "the whole body"))
    return ("Audit ONLY this part of the file:\n%s\nRead the rest of the file as context only. Number CX rows only for "
            "conclusions inside the scope, and edit no line outside it, including those boundary lines (the harness rejects "
            "the audit otherwise). The audit block at the end of the file is still required." % "\n".join(parts))


def check_scope(pre: str, post: str, scopes: list) -> list:
    """Every body change of this round lies strictly between the anchors of one scope."""
    if not scopes:
        return []
    a, b = G._outside_block(pre).splitlines(), G._outside_block(post).splitlines()
    spans, problems = [], []
    for s in scopes:
        ia = a.index(s["before"]) if s["before"] in a else (-1 if s["before"] is None else None)
        ib = a.index(s["after"]) if s["after"] in a else (len(a) if s["after"] is None else None)
        if ia is None or ib is None or (s["before"] and a.count(s["before"]) != 1) or (s["after"] and a.count(s["after"]) != 1):
            problems.append("scope %s: its boundary lines are no longer found once in the body (edited or duplicated)" % s["label"])
            continue
        spans.append((ia, ib))
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal" and not any(i1 > ia and i2 <= ib for ia, ib in spans):
            moved = [x for x in a[i1:i2] + b[j1:j2] if x.strip()]
            if moved:
                problems.append("a line outside the audit scope (%s) changed: %s"
                                % ("; ".join(s["label"] for s in scopes), mask(moved[0].strip())))
    return problems


def add_dir_for(st: dict):
    """The folder Codex must be allowed to write when the target lies outside the pinned repository."""
    t = st["target"]
    return None if under(t, st["repo"]) else os.path.dirname(t)


def launch_line(st: dict, spec: Path) -> str:
    rnd, d = st["round"], Path(st["audit_dir"])
    if st["launcher"] == "orca":
        return "orca orchestration worker-start --environment local --spec-file %s --worktree %s --agent codex" % (
            shlex.quote(str(spec)), shlex.quote("path:%s" % st["repo"]))
    argv = ["codex", "exec"]
    if st.get("model"):
        argv += ["-m", st["model"]]
    if st.get("effort"):
        argv += ["-c", 'model_reasoning_effort="%s"' % st["effort"]]
    argv += ["-s", "workspace-write", "-C", st["repo"]]
    if add_dir_for(st):
        argv += ["--add-dir", add_dir_for(st)]
    argv += ["--skip-git-repo-check", "--json", "-o", str(d / ("worker-r%d.txt" % rnd)), "-"]
    return "%s < %s > %s 2> %s" % (" ".join(shlex.quote(x) for x in argv), shlex.quote(str(spec)),
                                   shlex.quote(str(d / ("stream-r%d.jsonl" % rnd))),
                                   shlex.quote(str(d / ("stderr-r%d.txt" % rnd))))


# ----------------------------------------------------------------------------- commands
def cmd_find(a) -> str:
    c = resolve_cfg(cwd_repo(a.repo))
    since_min = int(a.since or c["find_since_minutes"])
    since = dt.datetime.now().timestamp() - 60 * since_min
    seen = {}
    for f in git(c["repo"], "ls-files", "-m", "-o", "--exclude-standard", "-z").split("\0"):
        if f.endswith(".md"):
            seen[real(Path(c["repo"]) / f)] = 1
    for root in c["target_roots"]:
        if root == c["repo"] or not os.path.isdir(root):
            continue
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__")
                       and not any(under(os.path.join(base, d), r) for r in c["refuse_roots"])]
            for f in files:
                if f.endswith(".md"):
                    seen[real(os.path.join(base, f))] = 1
    rows = []
    for p in seen:
        try:
            m = os.path.getmtime(p)
        except OSError:
            continue
        if m < since:
            continue
        try:
            resolve_target(p, "/", c)
        except AuditError:
            continue
        rows.append((m, p))
    rows.sort(reverse=True)
    if not rows:
        return "no .md changed in this repository or its artifact root in the last %d minutes" % since_min
    return "\n".join("%s  %s" % (dt.datetime.fromtimestamp(m).strftime("%Y-%m-%d %H:%M"), p) for m, p in rows[: int(a.limit)])


def contest_problems(contest: str, target: Path, st: dict) -> None:
    """Debate rounds: the author contests a Codex row only with its own evidence, on a row that exists."""
    items = split_items(contest)
    if not items:
        raise AuditError("--contest has no item of the form \"CX-n: <why> <evidence>\"")
    rows = parse_rows(G.audit_block(target.read_text(encoding="utf-8", errors="replace")) or "")
    bad = []
    for cx, body in items:
        if cx not in rows:
            bad.append("CX-%s is not a row of the current audit block" % cx)
        elif not evidence_ok(body, st):
            bad.append("CX-%s contested without verifiable evidence (path:line \"quote\" found at that line, or `command` → output)"
                       % cx)
    if bad:
        raise AuditError("contest refused: " + "; ".join(bad))


def cmd_prepare(a) -> str:
    rnd = int(a.round or 1)
    if rnd == 1:
        if a.audit_dir:
            raise AuditError("--audit-dir is for --round 2 and later; round 1 creates a new audit folder")
        if not a.target:
            raise AuditError("prepare needs the target file (the user's path, the file just written, or `find`)")
        repo = cwd_repo(a.repo)
        c = resolve_cfg(repo)
        target = resolve_target(a.target, os.getcwd(), c)
        mode = a.mode or c["default_mode"]
        launcher = a.launcher or c["launcher"]
        for d, st0 in all_states(c):
            if st0.get("target") == str(target) and st0.get("status") == "pending":
                raise AuditError("an audit of this target is still pending in %s: record or not-run it first" % d)
        if lock_path(target, c).exists():
            raise AuditError("%s is locked by another Codex audit (%s); record or not-run it first"
                             % (target, lock_path(target, c).read_text(encoding="utf-8", errors="replace").strip()))
        pin_repo = pin_repo_for(target, a.repo, repo)
        pin = a.pin or git(pin_repo, "rev-parse", "HEAD", check=True).strip()
        if not git(pin_repo, "rev-parse", "--verify", "--quiet", "%s^{commit}" % pin).strip():
            raise AuditError("pin %s is not a commit in %s" % (pin, pin_repo))
        pin = git(pin_repo, "rev-parse", "%s^{commit}" % pin).strip()
        pin_is_head = pin == git(pin_repo, "rev-parse", "HEAD").strip()
        scopes = [resolve_scope(s, target.read_text(encoding="utf-8", errors="replace")) for s in (a.scope or [])]
        sources = list(c["sources"])
        for s in a.source or []:
            if "=" not in s:
                raise AuditError("--source takes <label>=<path>, got %r" % s)
            label, path = s.split("=", 1)
            p = os.path.expanduser(path.strip())
            p = real(p if os.path.isabs(p) else os.path.join(os.getcwd(), p))
            if not os.path.exists(p):
                raise AuditError("--source %s: %s does not exist" % (label, p))
            sources.append({"label": label.strip(), "path": p, "note": "named for this audit"})
            if p not in c["evidence_roots"]:
                c["evidence_roots"].append(p)
        preflight(launcher)
        model, effort = model_pair(pin_repo, a.model, a.effort)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", target.stem)[:60].strip("-") or "doc"
        runs = Path(c["runs"])
        runs.mkdir(parents=True, exist_ok=True)
        audit_dir, n = runs / ("%s-%s" % (stamp, slug)), 1
        while True:
            try:
                audit_dir.mkdir()
                break
            except FileExistsError:
                n += 1
                audit_dir = runs / ("%s-%s-%d" % (stamp, slug, n))
        c["sources"] = sources
        st = {"target": str(target), "repo": pin_repo, "pin": pin, "mode": mode, "lang": a.lang or c["lang"],
              "launcher": launcher, "model": model, "effort": effort, "audit_dir": str(audit_dir),
              "claims_min": int(a.claims_min or 0), "rounds": [], "created": now(), "round": 0, "status": "new",
              "debate": not a.no_debate, "scope": scopes, "cfg": c, "pin_is_head": pin_is_head}
    else:
        if not a.audit_dir:
            raise AuditError("--round %d needs --audit-dir <folder of round 1>" % rnd)
        audit_dir = Path(a.audit_dir).resolve()
        st = load_state(audit_dir)
        c = st["cfg"]
        if rnd > int(c["max_rounds"]):
            raise AuditError("max %s rounds: rule on what is still contested (finalize --ruling-file), do not loop again"
                             % c["max_rounds"])
        if st.get("status") not in ("done", "failed"):
            raise AuditError("round %s needs round %s recorded (status is %s)" % (rnd, rnd - 1, st.get("status")))
        if st.get("round") != rnd - 1:
            raise AuditError("this audit is at round %s; next round is %s" % (st.get("round"), st.get("round", 0) + 1))
        if a.scope:
            raise AuditError("--scope is fixed in round 1; debate rounds keep it")
        if a.contest_file:
            a.contest = Path(a.contest_file).read_text(encoding="utf-8")
        if not a.contest:
            raise AuditError("--round %d needs --contest \"CX-n: why + evidence; CX-m: …\" (or --contest-file)" % rnd)
        target = Path(st["target"])
        contest_problems(a.contest, target, st)
        if a.launcher:
            st["launcher"] = a.launcher
        preflight(st["launcher"])
    pre = audit_dir / ("pre-r%d.md" % rnd)
    pre.write_bytes(target.read_bytes())
    sha_before = sha256_file(pre)
    replay = a.replay or ""
    if a.replay_file:
        replay = Path(a.replay_file).read_text(encoding="utf-8")
    if rnd > 1 and not replay:
        replay = (st["rounds"][0].get("replay") if st["rounds"] else "") or ""
    st["round"] = rnd
    rule, add_rule = MODE_RULES[st["mode"]]
    spec_text = fill_spec(
        ROUND=rnd, MODE=st["mode"], TARGET_ABS_PATH=st["target"], LANG=st["lang"], SHA_BEFORE=sha_before,
        SHA_BEFORE_SHORT=sha_before[:10], PIN_SHA=st["pin"], PIN_SHA_SHORT=st["pin"][:10], REPO_ROOT=st["repo"],
        SOURCES=sources_text(c["sources"]), EVIDENCE_ROOTS=", ".join(c["evidence_roots"]),
        CODEX_HOME=" or ".join(codex_homes()), REPLAY_STEPS=replay.strip() or "not given", MODE_RULE=rule,
        MODE_ADD_RULE=add_rule, SCOPE=scope_text(st.get("scope")), DATE=dt.date.today().isoformat(),
        CONTESTED=(a.contest or "none (round 1)"), CLAIMS_MIN=max(1, st["claims_min"]))
    spec = audit_dir / ("spec-r%d.md" % rnd)
    spec.write_text(spec_text, encoding="utf-8")
    take_lock(target, c, audit_dir.name)
    try:
        roots = list(c["protected_roots"]) + ([add_dir_for(st)] if add_dir_for(st) else [])
        inv = G.inventory(roots, [c["runs"], c["lock_dir"]])
        (audit_dir / ("inventory-before-r%d.json" % rnd)).write_text(json.dumps(inv, sort_keys=True), encoding="utf-8")
        st.update(status="pending", sha_before=sha_before, clone_digest=clone_digest(st["repo"], digest_excludes(st)),
                  refs_digest=refs_digest(st["repo"]), prepared=now(), protected=roots)
        st["rounds"].append({"round": rnd, "prepared": st["prepared"], "sha_before": sha_before, "replay": replay.strip(),
                             "contest": a.contest or None, "launcher": st["launcher"]})
        save_state(audit_dir, st)
    except Exception:
        release_lock(target, c)
        raise
    how = ("Run this line alone, outside the Bash sandbox and in the background, then end the turn (you are woken "
           "when it exits; do not poll, do not edit the target):" if st["launcher"] == "exec" else
           "Run this line alone, outside the Bash sandbox, then end the turn (Orca wakes you with worker_done):")
    return "\n".join([
        "AUDIT_DIR=%s" % audit_dir,
        "target %s · mode %s · round %d · pin %s · launcher %s · model %s · effort %s" % (
            target, st["mode"], rnd, st["pin"][:10], st["launcher"], st.get("model") or "codex default",
            st.get("effort") or "codex default"),
        how,
        launch_line(st, spec),
        "Then: python3 -B %s record %s" % (Path(__file__).resolve(), audit_dir),
    ])


def parse_rows(block: str) -> dict:
    rows = {}
    for line in (block or "").splitlines():
        m = G.ROW_RE.match(line.strip())
        if not m:
            continue
        cells = [x.strip() for x in m.group(2).split("|")]
        vi = next((i for i, x in enumerate(cells) if VERDICT_RE.match(x)), None)
        if vi is None or len(cells) < vi + 3:
            rows[m.group(1)] = {"verdict": None, "claim": "", "evidence": "", "change": "", "raw": line}
            continue
        rows[m.group(1)] = {"verdict": VERDICT_RE.match(cells[vi]).group(1), "verdict_cell": cells[vi],
                            "claim": " | ".join(cells[:vi]), "evidence": " | ".join(cells[vi + 1:-1]),
                            "change": cells[-1], "raw": line}
    return rows


CONTEST_SPLIT_RE = re.compile(r"(?=(?<![\w-])CX-\d+\s*:)")
CONTEST_ID_RE = re.compile(r"^CX-(\d+)\s*:\s*(.*)$", re.S)
PATH_TOKEN_RE = re.compile(r"(~?/[^\s\"'`|:“”]+)")


def split_items(text: str) -> list:
    """'CX-3: why … ; CX-5: why …' (or one item per line) → [(id, body)]. Text before the first CX-n is ignored."""
    items = []
    for part in CONTEST_SPLIT_RE.split(text or ""):
        m = CONTEST_ID_RE.match(part.strip())
        if m:
            items.append((m.group(1), m.group(2).strip().rstrip(";").strip()))
    return items


def worktree_mode(st: dict) -> bool:
    """The pin was HEAD when the audit was prepared and HEAD is still the pin: Codex read the working tree, and the
    gate proves the working tree did not change while it ran, so citations are read from disk."""
    return bool(st.get("pin_is_head")) and git(st["repo"], "rev-parse", "HEAD").strip() == st["pin"]


def evidence_ok(evidence: str, st: dict) -> bool:
    return G._evidence_ok(evidence, st["repo"], st["pin"], st["cfg"]["evidence_roots"], worktree_mode(st))


def cites_instruction_file(evidence: str) -> bool:
    """True when the evidence points into the agent's own instruction files (Codex's home, the user-level
    CLAUDE.md). A repository's own AGENTS.md or CLAUDE.md is evidence like any other file."""
    homes = codex_homes()
    user_claude = real(os.path.expanduser("~/.claude/CLAUDE.md"))
    for m in PATH_TOKEN_RE.finditer(evidence):
        p = real(os.path.expanduser(m.group(1)))
        if p == user_claude or any(p == h or p.startswith(h + os.sep) for h in homes):
            return True
    return False


def check_rows(post: str, st: dict) -> list:
    """Row rules common to every mode: Confirmed rows need evidence too."""
    problems = []
    block = G.audit_block(post)
    if block is None:
        return ["no codex-audit block (%s … %s) at the end of the target" % (G.AUDIT_BEGIN, G.AUDIT_END)]
    if post.count(G.AUDIT_BEGIN) != 1 or post.count(G.AUDIT_END) != 1:
        problems.append("more than one codex-audit block")
    if not post.rstrip().endswith(G.AUDIT_END):
        problems.append("the codex-audit block is not at the end of the file")
    head = next((l for l in block.splitlines() if l.strip()), "")
    if st["sha_before"][:10] not in head:
        problems.append("the block header does not carry sha_before %s: the block is stale or was not written for this round"
                        % st["sha_before"][:10])
    rows = parse_rows(block)
    if not rows:
        return problems + ["the codex-audit block has no CX row"]
    if len(rows) < max(1, int(st.get("claims_min") or 0)):
        problems.append("only %d CX rows, fewer than --claims-min %s" % (len(rows), st.get("claims_min")))
    roots = st["cfg"]["evidence_roots"]
    for cx, r in sorted(rows.items(), key=lambda kv: int(kv[0])):
        v = r["verdict"]
        if v is None:
            problems.append("CX-%s has no verdict (%s) or too few cells" % (cx, " | ".join(VERDICTS)))
            continue
        ev = r["evidence"]
        if LABEL_RE.search(ev):
            problems.append("CX-%s cites a label defined elsewhere instead of evidence" % cx)
        if cites_instruction_file(ev):
            problems.append("CX-%s cites the agent's own instruction files as evidence" % cx)
        if v in ("Confirmed", "Rejected", "Incomplete"):
            if not evidence_ok(ev, st):
                problems.append("CX-%s %s without verifiable evidence (path:line \"quote\" found at that line, or `command` → output)"
                                % (cx, v))
        elif not re.search(r"searched\s*:", ev, re.I):
            problems.append("CX-%s Unverifiable without `searched:` (paths, patterns, commands tried)" % cx)
        changed = not NONE_RE.match(r["change"] or "")
        if changed and v in ("Confirmed", "Unverifiable") and not WITHDRAW_RE.search(r["raw"]):
            problems.append("CX-%s is %s but its 'Change in file' is not none" % (cx, v))
    return problems


def check_overwrite(pre: str, post: str, original: str, mode: str, k: int, rnd: int = 1) -> list:
    """overwrite / keep-marker: every changed body line is accounted for by a Rejected/Incomplete row whose quotes
    match it (removed line ↔ Claim, new line ↔ Change in file); nothing else moved."""
    problems = []
    rows = parse_rows(G.audit_block(post) or "")
    a_body, b_body = G._outside_block(pre), G._outside_block(post)
    if [l for l in a_body.splitlines() if l.startswith("#")] != [l for l in b_body.splitlines() if l.startswith("#")]:
        problems.append("headings changed (added, removed, renamed or reordered)")
    if G.CHAIN_RE.findall(pre) != G.CHAIN_RE.findall(post):
        problems.append("the chain block changed")
    fixing = {cx: r for cx, r in rows.items() if r["verdict"] in ("Rejected", "Incomplete") or WITHDRAW_RE.search(r["raw"])}
    orig_lines = set(G._outside_block(original).splitlines())
    withdrawn = rnd > 1 or any(WITHDRAW_RE.search(r["raw"]) for r in rows.values())
    a, b = a_body.splitlines(), b_body.splitlines()
    added_all = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        for line in (x for x in a[i1:i2] if x.strip()):
            if withdrawn and line not in orig_lines:
                continue   # a debate round removes Codex's own earlier rewrite
            if not any(overlap(line, r["claim"], k) or overlap(line, r["change"], k) for r in fixing.values()):
                problems.append("a line was removed or rewritten with no Rejected/Incomplete row quoting it: %s" % mask(line.strip()))
        for line in (x for x in b[j1:j2] if x.strip()):
            added_all.append(line)
            restored = line in orig_lines
            if not restored and not any(overlap(line, r["change"], k) for r in fixing.values() if not NONE_RE.match(r["change"])):
                problems.append("a line was added or rewritten with no Rejected/Incomplete row whose 'Change in file' quotes it: %s"
                                % mask(line.strip()))
            marks = CX_MARK_RE.findall(line)
            if mode == "overwrite" and not restored and (marks or STRIKE_RE.search(line)):
                problems.append("overwrite mode: a marker or strike-through was left in the body: %s" % mask(line.strip()))
            if mode == "keep-marker" and not restored:
                if not marks:
                    problems.append("keep-marker mode: a changed line has no [Codex CX-n] marker: %s" % mask(line.strip()))
                elif any(m not in fixing for m in marks):
                    problems.append("keep-marker mode: marker CX-%s has no Rejected/Incomplete row" % ",".join(m for m in marks if m not in fixing))
                if STRIKE_RE.search(line):
                    problems.append("keep-marker mode: strike-through is not allowed: %s" % mask(line.strip()))
    pool = added_all if rnd == 1 else [x for x in b if x.strip()]
    pool_text = "\n".join(pool)
    for cx, r in sorted(fixing.items(), key=lambda kv: int(kv[0])):
        if NONE_RE.match(r["change"] or "") or WITHDRAW_RE.search(r["change"] or ""):
            continue
        # a corrected sentence may span several physical lines in a wrapped file: also match against them joined
        if not any(overlap(r["change"], line, k) or overlap(line, r["change"], k) for line in pool) and \
                not overlap(r["change"], " ".join(pool_text.split()), k):
            problems.append("CX-%s says the file changed but its new text is not in the body" % cx)
    return problems


def debate_lines(st: dict) -> list:
    out = []
    for r in st.get("rounds") or []:
        if r.get("contest"):
            out.append("- Round %s — the author contested (Codex answers UPHOLD / WITHDRAW / AMEND), status %s:"
                       % (r["round"], r.get("status") or "pending"))
            out += ["  - CX-%s: %s" % (cx, " ".join(body.split())) for cx, body in split_items(r["contest"])]
    fin = st.get("final")
    if fin:
        out.append("- Final (%s): %s" % (fin.get("at"), fin.get("outcome")))
        out += ["  - Ruling CX-%s: %s" % (cx, " ".join(body.split())) for cx, body in fin.get("rulings") or []]
    return out or ["- no debate round yet (the author has not contested any row)"]


def render_report(st: dict, problems: list, warnings: list, counts: dict, pre: str, post: str) -> str:
    block = G.audit_block(post) or "(no audit block)"
    diff = "\n".join(difflib.unified_diff(G._outside_block(pre).splitlines(), G._outside_block(post).splitlines(),
                                          "pre-r%d.md" % st["round"], Path(st["target"]).name, lineterm="", n=1))
    eng = st.get("engine") or {}
    lines = [
        "# Codex audit report — %s" % Path(st["target"]).name,
        "",
        "- Target: %s" % st["target"],
        "- Status: **%s** · round %d · mode %s · launcher %s" % (st["status"], st["round"], st["mode"], st["launcher"]),
        "- Codex: model %s · effort %s · thread %s" % (eng.get("model") or st.get("model") or "unknown",
                                                     eng.get("effort") or st.get("effort") or "unknown",
                                                     eng.get("thread_id") or st.get("dispatch") or "-"),
        "- Pin: %s in %s%s" % (st["pin"], st["repo"], " (HEAD: working tree read, uncommitted changes included)"
                               if st.get("pin_is_head") else ""),
        "- sha256: %s → %s" % (st["sha_before"][:12], (st.get("sha_after") or "-")[:12]),
        "- Verdicts: %s" % " · ".join("%s %d" % (k, counts.get(k, 0)) for k in VERDICTS),
        "- Pre-image: %s" % (Path(st["audit_dir"]) / ("pre-r%d.md" % st["round"])),
        "",
        "## Gate problems",
        "",
    ]
    lines += ["- %s" % p for p in problems] or ["- none"]
    lines += ["", "## Warnings", ""] + (["- %s" % w for w in warnings] or ["- none"])
    lines += ["", "## Debate log (author ⇄ Codex)", ""] + debate_lines(st)
    lines += ["", "## Audit block (copied from the target)", "", block.strip(), "", "## Body diff (outside the audit block)", "",
              "```diff", diff or "(no body change)", "```", ""]
    return "\n".join(lines)


def engine_facts(audit_dir: Path, rnd: int) -> dict:
    """thread_id from the --json stream, then model and effort from that thread's rollout, wherever Codex wrote it."""
    facts = {}
    stream = audit_dir / ("stream-r%d.jsonl" % rnd)
    if stream.is_file():
        m = re.search(r'"thread_id"\s*:\s*"([^"]+)"', stream.read_text(encoding="utf-8", errors="replace"))
        if m:
            facts["thread_id"] = m.group(1)
    tid = facts.get("thread_id")
    if tid:
        for home in codex_homes():
            hits = glob.glob(os.path.join(home, "sessions", "**", "rollout-*%s*.jsonl" % tid), recursive=True)
            if hits:
                text = Path(hits[0]).read_text(encoding="utf-8", errors="replace")
                for key in ("model", "effort"):
                    km = re.search(r'"%s"\s*:\s*"([^"]+)"' % key, text)
                    if km:
                        facts[key] = km.group(1)
                facts["rollout"] = hits[0]
                break
    return facts


def worker_outcome(audit_dir: Path, rnd: int):
    """(first line of Codex's final reply, the last stderr line) for the exec launcher; either may be ''."""
    reply = audit_dir / ("worker-r%d.txt" % rnd)
    err = audit_dir / ("stderr-r%d.txt" % rnd)
    first = ""
    if reply.is_file():
        first = next((l.strip() for l in reply.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()), "")
    last_err = ""
    if err.is_file():
        tail = [l.strip() for l in err.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
        errs = [l for l in tail if re.search(r"error|failed|denied|not permitted|login|token", l, re.I)]
        last_err = (errs or tail or [""])[-1][:300]
    return first, last_err


def cmd_record(a) -> str:
    audit_dir = Path(a.audit_dir).resolve()
    st = load_state(audit_dir)
    c = st["cfg"]
    if st.get("status") != "pending":
        raise AuditError("nothing pending in %s (status %s)" % (audit_dir, st.get("status")))
    target = Path(st["target"])
    rnd = st["round"]
    pre = (audit_dir / ("pre-r%d.md" % rnd)).read_text(encoding="utf-8", errors="replace")
    post = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
    st["engine"] = engine_facts(audit_dir, rnd)
    if a.dispatch:
        st["dispatch"] = a.dispatch
    first, last_err = worker_outcome(audit_dir, rnd)
    if post == pre and (first.upper().startswith("OUTCOME: FAILED") or (st["launcher"] == "exec" and not first and last_err)):
        reason = first if first else "codex exec wrote no reply; stderr: %s" % last_err
        st.update(status="not-run", reason=reason, recorded=now())
        st["rounds"][-1].update(status="not-run", reason=reason, recorded=st["recorded"])
        save_state(audit_dir, st)
        release_lock(target, c)
        return "Codex audit round %d NOT-RUN · %s" % (rnd, reason)
    before = json.loads((audit_dir / ("inventory-before-r%d.json" % rnd)).read_text(encoding="utf-8"))
    after = G.inventory(st.get("protected") or c["protected_roots"], [c["runs"], c["lock_dir"]])
    (audit_dir / ("inventory-after-r%d.json" % rnd)).write_text(json.dumps(after, sort_keys=True), encoding="utf-8")
    problems, warnings = [], []
    outside = G.changed_paths(before, after, [str(target)])
    if outside:
        problems.append("files changed outside the target (not reverted; the gate cannot tell who wrote them): %s"
                        % ", ".join(outside[:15]))
    if clone_digest(st["repo"], digest_excludes(st)) != st["clone_digest"]:
        problems.append("the working tree of %s changed while Codex ran (Codex must not touch code; not reverted)"
                        % st["repo"])
    if refs_digest(st["repo"]) != st["refs_digest"]:
        warnings.append("branches, worktrees, HEAD or the index of %s changed while the audit was pending: Codex cannot "
                        "write .git in workspace-write, so this is most likely another session" % st["repo"])
    if not target.is_file():
        problems.append("the target no longer exists")
    original = (audit_dir / "pre-r1.md").read_text(encoding="utf-8", errors="replace")
    if post == pre:
        problems.append("the target is unchanged: Codex wrote no audit block")
    problems += check_rows(post, st)
    problems += check_scope(pre, post, st.get("scope") or [])
    if st["mode"] == "strike":
        problems += G.check_strike(pre, post, original)
    else:
        problems += check_overwrite(pre, post, original, st["mode"], int(c["min_overlap"]), rnd)
    uniq = []
    for p in problems:
        if p not in uniq:
            uniq.append(p)
    counts = G.audit_counts(post) if post else {}
    (audit_dir / ("post-r%d.md" % rnd)).write_text(post, encoding="utf-8")
    st.update(status="failed" if uniq else "done", problems=uniq, warnings=warnings, counts=counts,
              sha_after=sha256_file(target) if target.is_file() else None, recorded=now())
    st["rounds"][-1].update(status=st["status"], recorded=st["recorded"], sha_after=st["sha_after"], counts=counts,
                            problems=uniq, warnings=warnings, engine=st["engine"], outcome=first)
    report = render_report(st, uniq, warnings, counts, pre, post)
    (audit_dir / "report.md").write_text(report, encoding="utf-8")
    (audit_dir / ("report-r%d.md" % rnd)).write_text(report, encoding="utf-8")
    save_state(audit_dir, st)
    release_lock(target, c)
    head = "Codex audit round %d %s · %s" % (rnd, st["status"].upper(), " · ".join("%s %d" % (k, counts.get(k, 0)) for k in VERDICTS))
    overall = next((l.strip() for l in (G.audit_block(post) or "").splitlines() if l.strip().startswith("Overall:")), "Overall: -")
    out = [head, overall.split("(")[0].strip(), "report: %s" % (audit_dir / "report.md")]
    if uniq:
        out.append("Gate problems (the target was NOT reverted; report them, do not fix or revert):")
        out += ["  - %s" % p for p in uniq]
    if warnings:
        out += ["Warnings:"] + ["  - %s" % w for w in warnings]
    return "\n".join(out)


def cmd_not_run(a) -> str:
    audit_dir = Path(a.audit_dir).resolve()
    st = load_state(audit_dir)
    if st.get("status") != "pending":
        raise AuditError("nothing pending in %s (status %s)" % (audit_dir, st.get("status")))
    if not a.reason:
        raise AuditError("not-run needs --reason (the exact error or why Codex could not run)")
    st.update(status="not-run", reason=a.reason, recorded=now())
    st["rounds"][-1].update(status="not-run", reason=a.reason, recorded=st["recorded"])
    save_state(audit_dir, st)
    release_lock(Path(st["target"]), st["cfg"])
    return "recorded not-run for %s: %s" % (st["target"], a.reason)


def cmd_finalize(a) -> str:
    """Close the debate. Without a ruling: the author accepted every row of the last round (AGREED). With
    --ruling-file: the author rules on rows still contested, may edit exactly those sentences in the body, and
    finalize proves every body change belongs to a ruled row before writing the Debate lines into the audit block."""
    audit_dir = Path(a.audit_dir).resolve()
    st = load_state(audit_dir)
    c = st["cfg"]
    if st.get("status") != "done":
        raise AuditError("finalize needs the last round recorded as done (status is %s): run another round or restore"
                         % st.get("status"))
    target, rnd, k = Path(st["target"]), st["round"], int(c["min_overlap"])
    base = (audit_dir / ("post-r%d.md" % rnd)).read_text(encoding="utf-8")
    cur = target.read_text(encoding="utf-8", errors="replace")
    text = Path(a.ruling_file).read_text(encoding="utf-8") if a.ruling_file else (a.ruling or "")
    rulings = split_items(text)
    if text.strip() and not rulings:
        raise AuditError("the ruling has no item of the form \"CX-n: decided — evidence — cost if wrong — wrong if: <falsifier>\"")
    rows = parse_rows(G.audit_block(base) or "")
    problems = []
    for cx, body in rulings:
        if cx not in rows:
            problems.append("ruling CX-%s is not a row of the audit block" % cx)
        if not evidence_ok(body, st):
            problems.append("ruling CX-%s has no verifiable evidence (path:line \"quote\" or `command` → output)" % cx)
        if not FALSIFIER_RE.search(body):
            problems.append("ruling CX-%s has no falsifier (\"wrong if: …\")" % cx)
    if (G.audit_block(cur) or "") != (G.audit_block(base) or ""):
        problems.append("the audit block was edited after the last round: only finalize writes into it")
    a_body, b_body = G._outside_block(base), G._outside_block(cur)
    if [l for l in a_body.splitlines() if l.startswith("#")] != [l for l in b_body.splitlines() if l.startswith("#")]:
        problems.append("headings changed after the last round")
    if G.CHAIN_RE.findall(base) != G.CHAIN_RE.findall(cur):
        problems.append("the chain block changed after the last round")
    ruled = [(rows[cx], body) for cx, body in rulings if cx in rows]
    x, y = a_body.splitlines(), b_body.splitlines()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        for line in (s for s in x[i1:i2] if s.strip()):
            if not any(overlap(line, r["claim"], k) or overlap(line, r["change"], k) for r, _ in ruled):
                problems.append("a line was removed or rewritten after the last round with no ruled CX quoting it: %s"
                                % mask(line.strip()))
        for line in (s for s in y[j1:j2] if s.strip()):
            if not any(overlap(line, body, k) or overlap(line, r["claim"], k) for r, body in ruled):
                problems.append("a line was added after the last round that no ruling quotes: %s" % mask(line.strip()))
    if problems:
        raise AuditError("finalize refused (nothing written): " + "; ".join(problems))
    contested = sorted({cx for r in st["rounds"] if r.get("contest") for cx, _ in split_items(r["contest"])}, key=int)
    outcome = ("RULED by the author on %s after round %d" % (", ".join("CX-%s" % cx for cx, _ in rulings), rnd) if rulings
               else "AGREED after round %d" % rnd)
    add = ["", "Debate (author ⇄ Codex): rounds %d · contested %s · %s" % (
        rnd, ", ".join("CX-%s" % x for x in contested) or "none", outcome)]
    add += ["Ruling CX-%s (author, %s): %s" % (cx, dt.date.today().isoformat(), " ".join(body.split())) for cx, body in rulings]
    (audit_dir / "pre-final.md").write_text(cur, encoding="utf-8")
    i = cur.rfind(G.AUDIT_END)
    target.write_text(cur[:i].rstrip("\n") + "\n" + "\n".join(add) + "\n" + cur[i:], encoding="utf-8")
    st.update(status="final", sha_final=sha256_file(target),
              final={"at": now(), "outcome": outcome, "rulings": rulings, "contested": contested})
    rep = audit_dir / "report.md"
    old = rep.read_text(encoding="utf-8") if rep.is_file() else ""
    rep.write_text(old.rstrip("\n") + "\n\n## Final\n\n- Status: **final** · %s\n" % outcome
                   + "".join("- Ruling CX-%s: %s\n" % (cx, " ".join(b.split())) for cx, b in rulings)
                   + "- Pre-image of the final edit: %s\n" % (audit_dir / "pre-final.md"), encoding="utf-8")
    save_state(audit_dir, st)
    return "Codex audit FINAL · %s\nreport: %s" % (outcome, rep)


def cmd_status(a) -> str:
    c = resolve_cfg(cwd_repo(a.repo))
    rows = all_states(c)
    if not a.all:
        rows = [x for x in rows if x[1].get("status") == "pending"] + [x for x in rows if x[1].get("status") != "pending"][-5:]
    if not rows:
        return "no audits in %s" % c["runs"]
    return "\n".join("%-8s r%s %-11s %s  %s" % (st.get("status"), st.get("round"), st.get("mode"), d, st.get("target"))
                     for d, st in rows)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="codex_audit.py", description="Independent Codex audit of one markdown file")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find", help="list .md files changed recently in this repository and its artifact root")
    f.add_argument("--since", help="minutes (default 120, or find_since_minutes of the profile)")
    f.add_argument("--limit", default=10)
    f.add_argument("--repo")
    pr = sub.add_parser("prepare", help="pin, snapshot, lock and write the Codex brief")
    pr.add_argument("target", nargs="?")
    pr.add_argument("--mode", choices=MODES)
    pr.add_argument("--keep-marker", dest="mode", action="store_const", const="keep-marker")
    pr.add_argument("--strike", dest="mode", action="store_const", const="strike")
    pr.add_argument("--replay")
    pr.add_argument("--replay-file")
    pr.add_argument("--pin")
    pr.add_argument("--repo")
    pr.add_argument("--source", action="append", help="<label>=<path>, repeatable")
    pr.add_argument("--lang")
    pr.add_argument("--claims-min", type=int, default=0)
    pr.add_argument("--model")
    pr.add_argument("--effort")
    pr.add_argument("--round", type=int, default=1)
    pr.add_argument("--audit-dir")
    pr.add_argument("--contest")
    pr.add_argument("--contest-file")
    pr.add_argument("--scope", action="append", help="'L12-L40' or '§ <heading>' (repeatable; round 1 only)")
    pr.add_argument("--no-debate", action="store_true", help="report round 1 only; no adjudication or debate")
    pr.add_argument("--launcher", choices=LAUNCHERS)
    rc = sub.add_parser("record", help="check Codex's result and write report.md")
    rc.add_argument("audit_dir")
    rc.add_argument("--dispatch", help="the Orca dispatch id, when the launcher is orca")
    nr = sub.add_parser("not-run", help="record that Codex could not run")
    nr.add_argument("audit_dir")
    nr.add_argument("--reason")
    fz = sub.add_parser("finalize", help="close the debate (AGREED, or RULED with --ruling-file)")
    fz.add_argument("audit_dir")
    fz.add_argument("--ruling")
    fz.add_argument("--ruling-file")
    s = sub.add_parser("status", help="list audits")
    s.add_argument("--all", action="store_true")
    s.add_argument("--repo")
    return p


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    try:
        out = {"find": cmd_find, "prepare": cmd_prepare, "record": cmd_record, "not-run": cmd_not_run, "status": cmd_status,
               "finalize": cmd_finalize}[a.cmd](a)
    except AuditError as e:
        print("codex-audit: %s" % e, file=sys.stderr)
        return 1
    print(out)
    if a.cmd == "record" and "FAILED" in out.splitlines()[0]:
        return 2
    if a.cmd == "record" and "NOT-RUN" in out.splitlines()[0]:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
