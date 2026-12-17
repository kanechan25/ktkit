"""File-level checks for /ktkit:codex-audit.

Claude Code hooks do not run inside Codex, so nothing in the brief is trusted: after the Codex run the harness
proves from files that nothing but the target changed, that every edit outside the audit block is accounted for,
and that every verdict carries evidence that can be reopened.

Python 3.9, stdlib only. Imported by codex_audit.py.
"""

import hashlib
import os
import re
import subprocess

AUDIT_BEGIN = "<!-- codex-audit:begin -->"
AUDIT_END = "<!-- codex-audit:end -->"
CHAIN_RE = re.compile(r"<!-- chain:begin -->.*?<!-- chain:end -->", re.S)
CX_MARK_RE = re.compile(r"\[Codex CX-(\d+)\]")
ROW_RE = re.compile(r"^\|\s*\**CX-(\d+)\**\s*\|(.*)\|\s*$")
VERDICTS = ("Confirmed", "Rejected", "Incomplete", "Unverifiable")
# `path:line "quote"`; the path may have no extension (`Dockerfile:2`, `.node-version:1`).
CITE_RE = re.compile(r"((?:/)?[\w.-]+(?:/[\w.-]+)*):(\d+)(?:-(\d+))?\s*[\"“`'「]([^\"”`'」]{3,})[\"”`'」]")
CMD_RE = re.compile(r"`([^`]+)`\s*(?:→|->|=>|output:?|⇒)\s*\S")
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".DS_Store"}


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _entry(p):
    if os.path.islink(p):
        return "link:" + os.readlink(p)
    st = os.stat(p)
    return "%o:%s" % (st.st_mode & 0o7777, _sha(p))


def _skipped(p, skip):
    return any(p == s or p.startswith(s + os.sep) for s in skip)


def inventory(roots, skip=()):
    """{absolute path: mode + sha256 (or link target)} of every file and symlink under the roots (a root may be one
    file). `skip` lists absolute paths the Lead writes itself (the audit store, the lock folder)."""
    out = {}
    skip = tuple(os.path.realpath(x) for x in skip)
    for root in roots:
        root = os.path.realpath(root)
        if _skipped(root, skip):
            continue
        if os.path.isfile(root) or os.path.islink(root):
            out[root] = _entry(root)
            continue
        if not os.path.isdir(root):
            continue
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not _skipped(os.path.join(base, d), skip)]
            for f in files:
                p = os.path.join(base, f)
                if f in SKIP_DIRS or _skipped(p, skip):
                    continue
                if os.path.isfile(p) or os.path.islink(p):
                    out[p] = _entry(p)
            for d in list(dirs):
                p = os.path.join(base, d)
                if os.path.islink(p):
                    out[p] = _entry(p)
    return out


def changed_paths(before, after, allowed=()):
    """Paths added, removed or modified between two inventories, except the allowed ones."""
    allowed = {os.path.realpath(a) for a in allowed}
    keys = set(before) | set(after)
    return sorted(k for k in keys if before.get(k) != after.get(k) and k not in allowed)


def _outside_block(text):
    text = CHAIN_RE.sub("", text)
    if AUDIT_BEGIN in text:
        head, _, rest = text.partition(AUDIT_BEGIN)
        _, _, tail = rest.partition(AUDIT_END)
        text = head + tail
    return text


def audit_block(text):
    if AUDIT_BEGIN not in text or AUDIT_END not in text:
        return None
    return text.split(AUDIT_BEGIN, 1)[1].split(AUDIT_END, 1)[0]


def _norm(text):
    return re.sub(r"\s+", " ", text).strip()


def _under(path, root):
    root = os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def _read_cited(path, root, pin, extra_roots, worktree=False):
    """Lines of a cited file. With `worktree` (the pin is the HEAD Codex saw and the working tree is proven unchanged
    while it ran) a repository path is read from disk, uncommitted changes included. Otherwise a repository path is
    read at the pinned commit; when the pin does not hold it (an untracked or ignored file such as the artifact root)
    it is read from disk only if it lies under an evidence root. An absolute path outside the repository is read
    from disk only under an evidence root."""
    root = os.path.realpath(root) if root else None
    ap = os.path.realpath(path if os.path.isabs(path) else os.path.join(root or "", path))
    allowed_on_disk = any(_under(ap, r) for r in extra_roots or [])
    if root and _under(ap, root) and worktree:
        allowed_on_disk = True
    elif root and _under(ap, root) and pin:
        rel = os.path.relpath(ap, root)
        p = subprocess.run(["git", "-C", root, "show", "%s:%s" % (pin, rel)], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL)
        if p.returncode == 0:
            return p.stdout.decode("utf-8", "replace").splitlines()
        if not allowed_on_disk:
            return None
    elif not allowed_on_disk:
        return None
    if not os.path.isfile(ap):
        return None
    with open(ap, encoding="utf-8", errors="replace") as fh:
        return fh.read().splitlines()


def _evidence_ok(evidence, root, pin=None, extra_roots=(), worktree=False):
    """path:line + the quote found at that line (±2), or `command` → output."""
    for m in CITE_RE.finditer(evidence):
        path, a, b, quote = m.group(1), int(m.group(2)), int(m.group(3) or m.group(2)), _norm(m.group(4))
        lines = _read_cited(path, root, pin, extra_roots, worktree)
        if lines and quote and quote in _norm(" ".join(lines[max(0, a - 3):b + 2])):
            return True
    return bool(CMD_RE.search(evidence))


def check_strike(pre, post, original=""):
    """Structure of mode `strike`: every original line survives in order, verbatim or struck through as a whole, and
    every new line outside the block carries `[Codex CX-n]` naming a Rejected/Incomplete row. Row evidence is judged
    by the caller."""
    problems = []
    heads_pre = [l for l in _outside_block(pre).splitlines() if l.startswith("#")]
    heads_post = [l for l in _outside_block(post).splitlines() if l.startswith("#")]
    if heads_pre != heads_post:
        problems.append("headings changed (added, removed or reordered)")
    post_lines = _outside_block(post).splitlines()
    j = 0
    for line in _outside_block(pre).splitlines():
        if CX_MARK_RE.search(line) or not line.strip():
            continue   # Codex's own earlier edit: a debate round may remove it
        k = j
        while k < len(post_lines) and post_lines[k] != line and "~~%s~~" % line.strip() not in post_lines[k]:
            k += 1
        if k == len(post_lines):
            problems.append("an original line was removed or moved without a strike-through: %s" % mask(line.strip()))
        else:
            j = k + 1
    if CHAIN_RE.findall(pre) != CHAIN_RE.findall(post):
        problems.append("the chain block changed")
    block = audit_block(post)
    if block is None:
        return problems
    rows = {}
    for line in block.splitlines():
        m = ROW_RE.match(line.strip())
        if m:
            rows[m.group(1)] = [c.strip() for c in m.group(2).split("|")]
    pre_lines = set(_outside_block(pre).splitlines()) | set(_outside_block(original).splitlines())
    for line in _outside_block(post).splitlines():
        if line in pre_lines or not line.strip():
            continue
        m = CX_MARK_RE.search(line)
        if not m:
            problems.append("edit outside the audit block without a [Codex CX-n] marker: %s" % mask(line.strip()))
        elif m.group(1) not in rows:
            problems.append("marker CX-%s has no row in the audit block" % m.group(1))
        else:
            verdict = next((c for c in rows[m.group(1)] if c.split(" ")[0] in VERDICTS), "")
            if verdict.split(" ")[0] not in ("Rejected", "Incomplete"):
                problems.append("CX-%s changes the text but its row says %s" % (m.group(1), verdict or "no verdict"))
    return problems


def mask(text):
    """Problems are printed to the console: never echo document content, only a short fingerprint."""
    return "line sha256 %s (%d chars, content withheld)" % (hashlib.sha256(text.encode()).hexdigest()[:12], len(text))


def audit_counts(post):
    block = audit_block(post) or ""
    counts = {v: 0 for v in VERDICTS}
    for line in block.splitlines():
        m = ROW_RE.match(line.strip())
        if m:
            cells = [c.strip() for c in m.group(2).split("|")]
            for v in VERDICTS:
                if any(c == v or c.startswith(v + " ") for c in cells):
                    counts[v] += 1
                    break
    return counts
