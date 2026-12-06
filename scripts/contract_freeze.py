#!/usr/bin/env python3
"""Freeze what a run is building against, so a change request cannot land silently.

A change request that arrives while `05 implement` is running is the one case
where two people are editing the same contract at once. The worker is building
against `spec.md`, `plan.md` and `tasks.md` as they were when the phase started;
the change request rewrites them. Nothing crashes. The worker finishes something
that satisfies a spec nobody has approved any more, and the run reports success.

This records the hashes of those three files at the moment the phase starts, and
compares them later:

    freeze   `<chain-dir>/contract.json`, one SHA-256 per artifact
    check    exit 0 unchanged, exit 3 drifted -- with which files and when
    adopt    re-freeze over one workflow write: `sync` (step 06's block in spec.md)
             or `append` (tasks appended by converge); anything else is exit 3
    block    the run is BLOCKED, with a reason, and nothing may resume past it
    resume   BLOCKED -> EXECUTING, and only the affected part is re-run

The idea of snapshotting the artifacts is taken from `speckit-superpowers-bridge`
and the implementation is not: that repository is one author, tens of stars, and
weeks between pushes against a spec-kit that releases roughly weekly. An idea
costs nothing to borrow. A dependency has to be maintained by whoever is on call.

`check` reports drift. It never merges, never picks a side, and never decides
whether the drift matters -- `/ktkit:cr-delta` answers that, and a person reads
the answer.

Stdlib only, Python 3.9.
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import time

FREEZE_FILE = "contract.json"

# The three artifacts a worker builds against. `tasks.md` is included even though
# `speckit-converge` appends to it on purpose: an append during implement is
# exactly the drift worth seeing, because the worker's task list grew under it.
ARTIFACTS = ("spec.md", "plan.md", "tasks.md")

# The states a run can be in. BLOCKED exists so that a run interrupted by a
# change request is distinguishable from one that failed, and from one that
# finished -- three situations with three different next steps.
STATES = ("EXECUTING", "BLOCKED", "DONE")


# A task's checkbox is progress, not contract: `/speckit-implement` ticks `[X]`
# as the phase runs, and that must never read as a change request.
CHECKBOX = re.compile(rb"^(\s*[-*]\s*)\[[ xX]\]", re.M)


# 1: the raw bytes of every artifact. 2: `tasks.md` with every checkbox unticked.
# A record carries the version it was frozen with, so a run frozen by an older
# plugin is still checked the way it was frozen.
DIGEST_VERSION = 2
SYNC_BLOCK = (b"<!-- chain:begin -->", b"<!-- chain:end -->")


def content(path, version=DIGEST_VERSION):
    """The bytes that are hashed, or None when the file does not exist."""
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        data = fh.read()
    if version >= 2 and os.path.basename(path) == "tasks.md":
        data = CHECKBOX.sub(rb"\1[ ]", data)
    return data


def digest(path, version=DIGEST_VERSION):
    """SHA-256 of a file, or None when it does not exist.

    Absence is recorded rather than treated as an error: a run frozen before
    `tasks.md` existed and checked after it appeared has drifted, and saying so
    is the point. From version 2, in `tasks.md` every checkbox is hashed as
    unticked, so ticking a task off is not drift; any other edit, an append
    included, is.
    """
    data = content(path, version)
    return hashlib.sha256(data).hexdigest() if data is not None else None


def without_sync_block(data):
    """`spec.md` without the block step 06 owns (`upsert_block.py --marker chain`)."""
    if data is None:
        return None
    i = data.find(SYNC_BLOCK[0])
    j = data.find(SYNC_BLOCK[1], i) if i != -1 else -1
    if i != -1 and j != -1:
        # The writer owns the block and the newlines that join it to the text (upsert_block.py appends it after
        # a blank line, or replaces it in place): only newlines are taken at the seam -- never a space, never a
        # character of the spec's own lines.
        data = data[:i].rstrip(b"\n") + b"\n" + data[j + len(SYNC_BLOCK[1]):].lstrip(b"\n")
    return data.rstrip(b"\n") + b"\n"


def core(feature_dir):
    """What `--adopt` compares: spec.md outside the sync-back block, and tasks.md as a prefix."""
    spec = without_sync_block(content(os.path.join(feature_dir, "spec.md")))
    tasks = content(os.path.join(feature_dir, "tasks.md"))
    return {"spec.md": hashlib.sha256(spec).hexdigest() if spec is not None else None,
            "tasks.md": {"len": len(tasks), "digest": hashlib.sha256(tasks).hexdigest()} if tasks is not None else None}


def freeze_path(base):
    return os.path.join(base, FREEZE_FILE)


def load(base):
    path = freeze_path(base)
    if not os.path.isfile(path):
        return None
    with io.open(path, encoding="utf-8") as fh:
        return json.load(fh)


def save(base, data):
    parent = os.path.dirname(os.path.abspath(freeze_path(base)))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    tmp = freeze_path(base) + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, freeze_path(base))


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def do_freeze(base, feature_dir):
    data = load(base) or {}
    if data.get("state") == "BLOCKED":
        print("FAIL blocked: this run is BLOCKED (%s). Resolve it before "
              "freezing again -- re-freezing would adopt the new contract "
              "without anybody deciding to."
              % data.get("reason", "no reason recorded"))
        return 2
    data.update({
        "feature_dir": feature_dir,
        "state": "EXECUTING",
        "frozen_at": now(),
        "digest_version": DIGEST_VERSION,
        "artifacts": dict((name, digest(os.path.join(feature_dir, name)))
                          for name in ARTIFACTS),
        "core": core(feature_dir),
    })
    data.setdefault("history", []).append(
        {"at": data["frozen_at"], "event": "freeze", "state": "EXECUTING"})
    save(base, data)
    for name in ARTIFACTS:
        d = data["artifacts"][name]
        print("%-10s %s" % (name, (d[:12] if d else "(absent)")))
    print("EXECUTING, frozen at %s" % data["frozen_at"])
    return 0


def drifted(data):
    """[(name, was, now)] for every artifact whose hash moved."""
    out = []
    version = data.get("digest_version")
    for name in ARTIFACTS:
        was = (data.get("artifacts") or {}).get(name)
        path = os.path.join(data["feature_dir"], name)
        if version is None:
            # A record without a version was written either by a plugin that hashed raw bytes, or by
            # the build that already unticked checkboxes before the version existed: either digest
            # matching the file means it has not moved.
            is_now = digest(path, 1)
            if was != is_now and was == digest(path, 2):
                is_now = was
        else:
            is_now = digest(path, version)
        if was != is_now:
            out.append((name, was, is_now))
    return out


def do_check(base):
    data = load(base)
    if data is None:
        print("FAIL not-frozen: no %s -- freeze before the phase starts, or "
              "there is nothing to compare against" % FREEZE_FILE)
        return 2
    moved = drifted(data)
    if not moved:
        print("unchanged since %s (%s)" % (data["frozen_at"], data["state"]))
        return 0
    for name, was, is_now in moved:
        print("drifted  %-10s %s -> %s"
              % (name, (was[:12] if was else "(absent)"),
                 (is_now[:12] if is_now else "(deleted)")))
    print("\nThe run is building against a contract that has changed. ⛔ Do not "
          "merge and do not choose a side here -- block the run, then ask "
          "/ktkit:cr-delta what the change reaches.")
    return 3


ADOPT_KINDS = {
    "sync": "step 06 rewrote the `chain` block of spec.md -- nothing else may differ",
    "append": "`/speckit-converge` appended tasks at the end of tasks.md -- nothing else may differ",
}


def own_writes_only(data, kind):
    """[reason] for every change that is not the one workflow write `kind` names: [] when only it happened.

    The workflow writes two things between phases, at two different boundaries:
    after step 06 (`sync`) the `chain` block of spec.md, after converge in step 07
    (`append`) tasks appended to tasks.md. Each adoption accepts its own write and
    nothing else -- not even the other one, which at that boundary did not happen.
    """
    feat = data["feature_dir"]
    version = data.get("digest_version", 1)
    frozen = data.get("artifacts") or {}
    was = data.get("core") or {}
    out = []
    if frozen.get("plan.md") != digest(os.path.join(feat, "plan.md"), version):
        out.append("plan.md changed")
    if kind == "sync":
        if was.get("spec.md") != core(feat)["spec.md"]:
            out.append("spec.md changed outside the sync-back block")
        if frozen.get("tasks.md") != digest(os.path.join(feat, "tasks.md"), version):
            out.append("tasks.md changed -- a sync-back writes spec.md only")
        return out
    if frozen.get("spec.md") != digest(os.path.join(feat, "spec.md"), version):
        out.append("spec.md changed -- converge appends to tasks.md only")
    old, cur = was.get("tasks.md"), content(os.path.join(feat, "tasks.md"))
    if (old is None) != (cur is None):
        out.append("tasks.md appeared or vanished")
    elif old is not None and (len(cur) < old["len"] or hashlib.sha256(cur[:old["len"]]).hexdigest() != old["digest"]):
        out.append("tasks.md changed before its end, not only appended to")
    elif old is not None and old["len"] and len(cur) > old["len"] and cur[old["len"] - 1:old["len"]] != b"\n" \
            and cur[old["len"]:old["len"] + 1] != b"\n":
        # The frozen file ended mid-line: text added there extends its last task, it does not append one.
        out.append("tasks.md: the last frozen line was extended, not a task appended")
    return out


def do_adopt(base, kind):
    """Re-freeze over the one workflow write `kind` names; anything else stays drift (exit 3)."""
    if kind not in ADOPT_KINDS:
        print("FAIL adopt-kind: say which write to adopt -- `--adopt sync` after step 06 (%s), or "
              "`--adopt append` after converge in step 07 (%s)" % (ADOPT_KINDS["sync"], ADOPT_KINDS["append"]))
        return 2
    data = load(base)
    if data is None:
        print("FAIL not-frozen: nothing to adopt into")
        return 2
    if data.get("state") == "BLOCKED":
        print("FAIL blocked: this run is BLOCKED (%s)" % data.get("reason", "no reason recorded"))
        return 2
    if "core" not in data:
        print("FAIL old-record: this freeze predates --adopt -- check it with --check, and freeze again only "
              "when the drift has been ruled on")
        return 2
    foreign = own_writes_only(data, kind)
    if foreign:
        for why in foreign:
            print("drifted  %s" % why)
        print("\nNot only the %s write changed. ⛔ Nothing was adopted -- block the run, then ask " % kind +
              "/ktkit:cr-delta what the change reaches.")
        return 3
    data["artifacts"] = dict((name, digest(os.path.join(data["feature_dir"], name))) for name in ARTIFACTS)
    data["digest_version"] = DIGEST_VERSION
    data["core"] = core(data["feature_dir"])
    data["frozen_at"] = now()
    data.setdefault("history", []).append({"at": data["frozen_at"], "event": "adopt-" + kind, "state": data["state"]})
    save(base, data)
    print("adopted the %s write; re-frozen at %s" % (kind, data["frozen_at"]))
    return 0


def do_block(base, reason):
    data = load(base)
    if data is None:
        print("FAIL not-frozen: nothing to block")
        return 2
    if not reason:
        print("FAIL missing-reason: a block with no reason is indistinguishable "
              "from a crash, and the next reader cannot tell whether to resume")
        return 2
    data["state"] = "BLOCKED"
    data["reason"] = reason
    data["blocked_at"] = now()
    data.setdefault("history", []).append(
        {"at": data["blocked_at"], "event": "block", "state": "BLOCKED",
         "reason": reason})
    save(base, data)
    print("BLOCKED: %s" % reason)
    return 0


def do_resume(base, affected):
    """BLOCKED -> EXECUTING, re-freezing against the amended artifacts.

    `--affected` is required and is the whole point: a resume that re-runs
    everything has thrown away the progress the block was protecting, which is
    the outcome blocking existed to prevent.
    """
    data = load(base)
    if data is None:
        print("FAIL not-frozen: nothing to resume")
        return 2
    if data.get("state") != "BLOCKED":
        print("FAIL not-blocked: state is %s, so there is nothing to resume from"
              % data.get("state"))
        return 2
    if not affected:
        print("FAIL missing-affected: name the tasks to re-run. A resume with "
              "no list re-runs everything, which discards exactly the progress "
              "the block was protecting.")
        return 2
    ids = [t.strip() for t in affected.split(",") if t.strip()]
    data["state"] = "EXECUTING"
    data["resumed_at"] = now()
    data["affected"] = ids
    data["frozen_at"] = data["resumed_at"]
    data["artifacts"] = dict((name, digest(os.path.join(data["feature_dir"], name)))
                             for name in ARTIFACTS)
    data["digest_version"] = DIGEST_VERSION
    data["core"] = core(data["feature_dir"])
    data.setdefault("history", []).append(
        {"at": data["resumed_at"], "event": "resume", "state": "EXECUTING",
         "affected": ids, "was_blocked_for": data.get("reason")})
    save(base, data)
    print("EXECUTING, re-frozen at %s" % data["resumed_at"])
    print("re-running only: %s" % ", ".join(ids))
    return 0


def do_status(base, as_json):
    data = load(base)
    if data is None:
        print("FAIL not-frozen: no %s" % FREEZE_FILE)
        return 2
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    print("state      %s" % data.get("state"))
    print("feature    %s" % data.get("feature_dir"))
    print("frozen at  %s" % data.get("frozen_at"))
    if data.get("state") == "BLOCKED":
        print("reason     %s" % data.get("reason"))
    if data.get("affected"):
        print("affected   %s" % ", ".join(data["affected"]))
    print("history    %d event(s)" % len(data.get("history") or []))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="contract_freeze.py",
        description="Record what a run is building against, and notice when it "
                    "changes underneath.")
    ap.add_argument("--base", required=True, help="the chain run directory")
    ap.add_argument("--dir", dest="feature_dir",
                    help="the feature directory holding spec.md / plan.md / "
                         "tasks.md (required with --freeze)")
    ap.add_argument("--freeze", action="store_true",
                    help="record the current hashes and mark the run EXECUTING")
    ap.add_argument("--check", action="store_true",
                    help="exit 3 if any artifact moved since the freeze")
    ap.add_argument("--block", action="store_true",
                    help="mark the run BLOCKED (needs --reason)")
    ap.add_argument("--resume", action="store_true",
                    help="BLOCKED -> EXECUTING (needs --affected)")
    ap.add_argument("--adopt", nargs="?", const="", default=None, metavar="sync|append",
                    help="re-freeze over one workflow write: `sync` after step 06 (the spec's chain block), "
                         "`append` after converge in step 07 (tasks appended at the end)")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--reason", help="why the run is blocked")
    ap.add_argument("--affected",
                    help="comma-separated task ids to re-run on resume")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if a.freeze:
        if not a.feature_dir:
            ap.error("--freeze needs --dir")
        return do_freeze(a.base, a.feature_dir)
    if a.check:
        return do_check(a.base)
    if a.adopt is not None:
        return do_adopt(a.base, a.adopt)
    if a.block:
        return do_block(a.base, a.reason)
    if a.resume:
        return do_resume(a.base, a.affected)
    if a.status:
        return do_status(a.base, a.json)
    ap.error("give one of --freeze, --check, --adopt, --block, --resume, --status")


if __name__ == "__main__":
    sys.exit(main())
