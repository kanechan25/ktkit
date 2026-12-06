#!/usr/bin/env python3
"""A change request arriving mid-implement must not land silently.

This is the one case where two people edit the same contract at once. The worker
is building against spec.md, plan.md and tasks.md as they were when the phase
started; the change request rewrites them. Nothing crashes. The worker finishes
something that satisfies a spec nobody approves any more, and the run reports
success -- which is worse than failing, because failing is visible.

  F1  freezing records a hash per artifact and marks the run EXECUTING
  F2  an unchanged tree is exit 0; a moved artifact is exit 3, naming it
  F3  a block without a reason is refused -- a block nobody can explain is
      indistinguishable from a crash
  F4  a resume without an affected list is refused, because a resume that
      re-runs everything discards the progress the block was protecting
  F5  re-freezing while BLOCKED is refused: it would adopt the new contract
      without anybody deciding to
  F6  the history is append-only, so what happened survives the resume
  F7  an artifact appearing or disappearing counts as drift
  F10 a versionless record with unticked hashes is read right; --adopt with no tasks.md at all
  F11 --adopt takes only the writer's newlines at the seam; extending the last frozen line is not an append
  F9  a record without digest_version is checked with raw bytes, as it was frozen
  F8  a ticked checkbox in tasks.md is progress, not drift; other edits and appends still are

F5 is the quiet one. Every other failure here is loud; that one looks like
tidying up, and it silently replaces the contract the block existed to defend.

Run:  python3 skills/chain/tests/test_contract_freeze.py
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SCRIPT = os.path.join(ROOT, "scripts", "contract_freeze.py")

failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def run(*args):
    p = subprocess.Popen([sys.executable, SCRIPT] + list(args),
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out, _ = p.communicate()
    return p.returncode, out.decode("utf-8")


def sandbox():
    d = tempfile.mkdtemp()
    base = os.path.join(d, "run")
    feat = os.path.join(d, "feat")
    os.makedirs(base)
    os.makedirs(feat)
    for name, body in (("spec.md", "spec v1\n"), ("plan.md", "plan v1\n"),
                       ("tasks.md", "tasks v1\n")):
        io.open(os.path.join(feat, name), "w", encoding="utf-8").write(body)
    return d, base, feat


def state(base):
    return json.load(io.open(os.path.join(base, "contract.json"),
                             encoding="utf-8"))


def test_f1_freezing_records_a_hash_per_artifact():
    d, base, feat = sandbox()
    try:
        rc, out = run("--base", base, "--dir", feat, "--freeze")
        check("F1 freeze exits 0", rc == 0, out)
        s = state(base)
        check("F1 the run is EXECUTING", s["state"] == "EXECUTING", s["state"])
        check("F1 all three artifacts are hashed",
              sorted(s["artifacts"]) == ["plan.md", "spec.md", "tasks.md"],
              sorted(s["artifacts"]))
        check("F1 and every hash is real, not a placeholder",
              all(v and len(v) == 64 for v in s["artifacts"].values()),
              s["artifacts"])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f2_drift_is_exit_3_and_says_which_file():
    d, base, feat = sandbox()
    try:
        run("--base", base, "--dir", feat, "--freeze")
        rc, out = run("--base", base, "--check")
        check("F2 an unchanged tree is exit 0", rc == 0, out)
        check("F2 and says so", "unchanged" in out, out)

        io.open(os.path.join(feat, "spec.md"), "w",
                encoding="utf-8").write("spec v2\n")
        rc, out = run("--base", base, "--check")
        check("F2 a moved artifact is exit 3", rc == 3, out)
        check("F2 and it is named", "spec.md" in out, out)
        check("F2 the untouched ones are not",
              "plan.md" not in out and "tasks.md" not in out, out)
        check("F2 it refuses to decide whether the drift matters",
              "do not choose a side" in out.lower(), out)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f3_a_block_needs_a_reason():
    d, base, feat = sandbox()
    try:
        run("--base", base, "--dir", feat, "--freeze")
        rc, out = run("--base", base, "--block")
        check("F3 a block with no reason is refused", rc == 2, out)
        check("F3 and it says why that matters",
              "indistinguishable from a crash" in out, out)
        rc, out = run("--base", base, "--block", "--reason", "CR arrived")
        check("F3 a block with a reason is recorded", rc == 0, out)
        check("F3 the state is BLOCKED", state(base)["state"] == "BLOCKED",
              state(base))
        check("F3 and the reason is kept",
              state(base)["reason"] == "CR arrived", state(base))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f4_a_resume_must_name_what_it_re_runs():
    d, base, feat = sandbox()
    try:
        run("--base", base, "--dir", feat, "--freeze")
        rc, out = run("--base", base, "--resume", "--affected", "T01")
        check("F4 resuming a run that is not blocked is refused",
              rc == 2 and "not-blocked" in out, out)
        run("--base", base, "--block", "--reason", "CR arrived")
        rc, out = run("--base", base, "--resume")
        check("F4 a resume with no affected list is refused", rc == 2, out)
        check("F4 and it says what that would cost",
              "discards exactly the progress" in out, out)
        rc, out = run("--base", base, "--resume", "--affected", "T03,T07")
        check("F4 a resume naming the affected tasks is allowed", rc == 0, out)
        s = state(base)
        check("F4 the state is EXECUTING again", s["state"] == "EXECUTING", s)
        check("F4 and only those tasks are recorded as affected",
              s["affected"] == ["T03", "T07"], s.get("affected"))
        rc, out = run("--base", base, "--check")
        check("F4 the resume re-froze against the amended artifacts", rc == 0,
              out)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f5_re_freezing_while_blocked_is_refused():
    d, base, feat = sandbox()
    try:
        run("--base", base, "--dir", feat, "--freeze")
        run("--base", base, "--block", "--reason", "CR arrived")
        io.open(os.path.join(feat, "spec.md"), "w",
                encoding="utf-8").write("spec v2\n")
        rc, out = run("--base", base, "--dir", feat, "--freeze")
        check("F5 freezing while BLOCKED is refused", rc == 2, out)
        check("F5 and it names what that would do",
              "without anybody deciding" in out, out)
        check("F5 the run is still BLOCKED",
              state(base)["state"] == "BLOCKED", state(base))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f6_the_history_survives_the_resume():
    d, base, feat = sandbox()
    try:
        run("--base", base, "--dir", feat, "--freeze")
        run("--base", base, "--block", "--reason", "CR: owner override")
        run("--base", base, "--resume", "--affected", "T01")
        h = state(base)["history"]
        check("F6 every event is kept", len(h) == 3, h)
        check("F6 in order", [e["event"] for e in h]
              == ["freeze", "block", "resume"], h)
        check("F6 and the resume remembers what it was blocked for",
              h[-1].get("was_blocked_for") == "CR: owner override", h[-1])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f7_an_artifact_appearing_or_vanishing_is_drift():
    d, base, feat = sandbox()
    try:
        os.remove(os.path.join(feat, "tasks.md"))
        run("--base", base, "--dir", feat, "--freeze")
        check("F7 an absent artifact is recorded as absent, not as an error",
              state(base)["artifacts"]["tasks.md"] is None, state(base))
        io.open(os.path.join(feat, "tasks.md"), "w",
                encoding="utf-8").write("tasks v1\n")
        rc, out = run("--base", base, "--check")
        check("F7 an artifact appearing counts as drift", rc == 3, out)
        check("F7 and it is reported as having been absent",
              "(absent)" in out, out)

        run("--base", base, "--block", "--reason", "x")
        run("--base", base, "--resume", "--affected", "T01")
        os.remove(os.path.join(feat, "spec.md"))
        rc, out = run("--base", base, "--check")
        check("F7 an artifact vanishing counts too", rc == 3, out)
        check("F7 and is reported as deleted", "(deleted)" in out, out)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f8_ticking_a_task_is_progress_not_drift():
    d, base, feat = sandbox()
    try:
        tasks = os.path.join(feat, "tasks.md")
        io.open(tasks, "w", encoding="utf-8").write("- [ ] T01 a\n- [ ] T02 b\n")
        run("--base", base, "--dir", feat, "--freeze")
        io.open(tasks, "w", encoding="utf-8").write("- [X] T01 a\n- [x] T02 b\n")
        rc, out = run("--base", base, "--check")
        check("F8 ticking tasks off is not drift", rc == 0, out)
        io.open(tasks, "w", encoding="utf-8").write("- [X] T01 a\n- [x] T02 b changed\n")
        rc, out = run("--base", base, "--check")
        check("F8 changing a task's text still is", rc == 3 and "tasks.md" in out, out)
        io.open(tasks, "w", encoding="utf-8").write("- [X] T01 a\n- [x] T02 b\n- [ ] T03 c\n")
        rc, out = run("--base", base, "--check")
        check("F8 an append is drift until the run adopts it", rc == 3, out)
        rc, out = run("--base", base, "--adopt")
        check("F8 a bare --adopt is refused, naming both kinds", rc == 2 and "--adopt sync" in out and "--adopt append" in out, out)
        rc, out = run("--base", base, "--adopt", "sync")
        check("F8 --adopt sync refuses an append (that is step 07's write)", rc == 3 and "tasks.md" in out, out)
        rc, out = run("--base", base, "--adopt", "append")
        check("F8 --adopt append takes the appended tasks", rc == 0, out)
        spec = os.path.join(feat, "spec.md")
        io.open(spec, "a", encoding="utf-8").write("<!-- chain:begin -->\nsynced\n<!-- chain:end -->\n")
        rc, out = run("--base", base, "--adopt", "append")
        check("F8 --adopt append refuses a sync-back block (that is step 06's write)", rc == 3 and "spec.md" in out, out)
        rc, out = run("--base", base, "--adopt", "sync")
        check("F8 --adopt sync takes the sync-back block", rc == 0, out)
        rc, out = run("--base", base, "--check")
        check("F8 after both adoptions the tree is unchanged", rc == 0, out)
        io.open(os.path.join(feat, "plan.md"), "w", encoding="utf-8").write("plan v2\n")
        rc, out = run("--base", base, "--adopt", "sync")
        check("F8 --adopt refuses an edit that is not the workflow's own", rc == 3 and "plan.md" in out, out)
        io.open(os.path.join(feat, "plan.md"), "w", encoding="utf-8").write("plan v1\n")
        io.open(spec, "a", encoding="utf-8").write("a new requirement\n")
        rc, out = run("--base", base, "--adopt", "sync")
        check("F8 --adopt sync refuses spec text outside the block", rc == 3 and "spec.md" in out, out)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f9_a_record_frozen_by_an_older_plugin_is_checked_its_way():
    d, base, feat = sandbox()
    try:
        tasks = os.path.join(feat, "tasks.md")
        io.open(tasks, "w", encoding="utf-8").write("- [X] T01 a\n")
        run("--base", base, "--dir", feat, "--freeze")
        s = state(base)
        import hashlib
        s.pop("digest_version", None)
        s.pop("core", None)
        s["artifacts"]["tasks.md"] = hashlib.sha256(open(tasks, "rb").read()).hexdigest()
        io.open(os.path.join(base, "contract.json"), "w", encoding="utf-8").write(json.dumps(s))
        rc, out = run("--base", base, "--check")
        check("F9 an old record over an unchanged file is not drift", rc == 0, out)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f10_versionless_records_of_both_shapes_and_no_tasks():
    d, base, feat = sandbox()
    try:
        tasks = os.path.join(feat, "tasks.md")
        io.open(tasks, "w", encoding="utf-8").write("- [X] T01 a\n")
        run("--base", base, "--dir", feat, "--freeze")
        s = state(base)
        s.pop("digest_version", None)
        io.open(os.path.join(base, "contract.json"), "w", encoding="utf-8").write(json.dumps(s))
        rc, out = run("--base", base, "--check")
        check("F10 a versionless record holding the unticked digest is not drift", rc == 0, out)
        os.remove(tasks)
        run("--base", base, "--block", "--reason", "x")
        run("--base", base, "--resume", "--affected", "T01")
        rc, out = run("--base", base, "--adopt", "append")
        check("F10 --adopt append with no tasks.md before or after does not crash", rc == 0, out)
        rc, out = run("--base", base, "--adopt", "sync")
        check("F10 --adopt sync with no tasks.md before or after does not crash", rc == 0, out)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f11_adopt_takes_only_the_writers_bytes():
    d, base, feat = sandbox()
    try:
        spec = os.path.join(feat, "spec.md")
        io.open(spec, "w", encoding="utf-8").write("intro\n\n<!-- chain:begin -->\nold\n<!-- chain:end -->\n   indented line\n")
        run("--base", base, "--dir", feat, "--freeze")
        io.open(spec, "w", encoding="utf-8").write("intro\n\n<!-- chain:begin -->\nnew\n<!-- chain:end -->\nindented line\n")
        rc, out = run("--base", base, "--adopt", "sync")
        check("F11 spaces removed after the block are not the writer's", rc == 3, out)
        tasks = os.path.join(feat, "tasks.md")
        d2, base2, feat2 = sandbox()
        tasks2 = os.path.join(feat2, "tasks.md")
        io.open(tasks2, "w", encoding="utf-8").write("- [ ] T01 original")
        run("--base", base2, "--dir", feat2, "--freeze")
        io.open(tasks2, "w", encoding="utf-8").write("- [ ] T01 original BUT REPLACED\n")
        rc, out = run("--base", base2, "--adopt", "append")
        check("F11 a last line extended is not an appended task", rc == 3 and "extended" in out, out)
        io.open(tasks2, "w", encoding="utf-8").write("- [ ] T01 original\n- [ ] T02 new\n")
        rc, out = run("--base", base2, "--adopt", "append")
        check("F11 a task appended after a line without a newline is adopted", rc == 0, out)
        shutil.rmtree(d2, ignore_errors=True)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    for fn in sorted(
            (v for k, v in globals().items() if k.startswith("test_")),
            key=lambda f: f.__code__.co_firstlineno):
        fn()
    print("\n%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
