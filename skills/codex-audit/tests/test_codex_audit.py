#!/usr/bin/env python3
"""Offline tests for /ktkit:codex-audit: configuration, prepare, record, the gate in every mode, the debate.

Codex is simulated by editing the target between `prepare` and `record`; nothing calls Codex. Every fixture is
an invented repository built in a temporary folder.

Run:  python3 -B -m unittest discover -s skills/codex-audit/tests -v
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL / "scripts"))
import codex_audit as CA  # noqa: E402

CODE = "# demo\nCOUNT = 4\ndef run():\n    return COUNT\n"
L1 = "The constant COUNT in app.py is set to 3."
L1_FIX = "The constant COUNT in app.py is set to 4."
L2 = "The function run returns COUNT to its caller."
PRE = "# Report\n\n## Conclusion\n\n%s\n\n%s\n" % (L1, L2)
R1_OK = '| CX-1 | "%s" | Rejected | app.py:2 "COUNT = 4" | "%s" |' % (L1, L1_FIX)
R2_OK = '| CX-2 | "%s" | Confirmed | app.py:4 "return COUNT" | none |' % L2


def sh(cwd, *args):
    subprocess.run(list(args), cwd=str(cwd), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def commit(repo, *paths, msg="c"):
    sh(repo, "git", "add", *paths)
    sh(repo, "git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", msg)


def make_repo(path):
    path.mkdir(parents=True)
    (path / "app.py").write_text(CODE, encoding="utf-8")
    (path / ".gitignore").write_text(".claude/\n", encoding="utf-8")
    sh(path, "git", "init", "-q")
    commit(path, "app.py", ".gitignore", msg="init")
    return path


def block(sha10, rows, mode="overwrite", rnd=1):
    head = "| CX | Claim (original, quoted) | Verdict | Evidence | Change in file |\n| --- | --- | --- | --- | --- |\n"
    return ("\n<!-- codex-audit:begin -->\n## Codex audit — 2026-12-17 · pin abc · round %d · mode %s · sha_before %s\n\n"
            "Method replayed: re-read app.py\n\n%s%s\n\nOverall: CORRECTED\n<!-- codex-audit:end -->\n"
            % (rnd, mode, sha10, head, "\n".join(rows)))


class Base(unittest.TestCase):
    ENV = {"CODEX_AUDIT_SKIP_PREFLIGHT": "1", "KTKIT_ORCHESTRATE": "off", "CODEX_AUDIT_PROFILE": None}

    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self._env = {k: os.environ.get(k) for k in list(self.ENV) + ["CODEX_HOME"]}
        for k, v in self.ENV.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        os.environ["CODEX_HOME"] = str(self.tmp / "codexhome")
        self.addCleanup(self._restore_env)
        self.repo = make_repo(self.tmp / "proj")
        self.art = self.repo / ".claude" / "claude"
        self.reports = self.art / "analyze"
        self.reports.mkdir(parents=True)
        self.target = self.reports / "report.md"
        self.target.write_text(PRE, encoding="utf-8")
        self.runs = self.art / "codex-audit" / "runs"
        self._cwd = os.getcwd()
        os.chdir(str(self.repo))
        self.addCleanup(os.chdir, self._cwd)

    def _restore_env(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    # helpers
    def prepare(self, *extra, target=None):
        out = CA.cmd_prepare(CA.build_parser().parse_args(["prepare", str(target or self.target)] + list(extra)))
        d = Path(next(l for l in out.splitlines() if l.startswith("AUDIT_DIR=")).split("=", 1)[1])
        return d, out

    def record(self, d):
        out = CA.cmd_record(CA.build_parser().parse_args(["record", str(d)]))
        return CA.load_state(d), out

    def sha10(self, d):
        return CA.load_state(d)["sha_before"][:10]

    def codex_writes(self, body, d, rows, mode="overwrite", rnd=1, target=None):
        (target or self.target).write_text(body + block(self.sha10(d), rows, mode, rnd), encoding="utf-8")

    def round1_done(self):
        d, _ = self.prepare()
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, R2_OK])
        self.assertEqual(self.record(d)[0]["status"], "done")
        return d

    def contest(self, d, text, rnd=2):
        return CA.cmd_prepare(CA.build_parser().parse_args(["prepare", "--round", str(rnd), "--audit-dir", str(d),
                                                            "--contest", text]))

    def finalize(self, d, *extra):
        return CA.cmd_finalize(CA.build_parser().parse_args(["finalize", str(d)] + list(extra)))

    def lock(self, target=None):
        return CA.lock_path(Path(os.path.realpath(str(target or self.target))), CA.resolve_cfg(str(self.repo)))


class PrepareAndLaunch(Base):
    def test_spec_is_filled_with_defaults(self):
        d, out = self.prepare("--replay", "1. read app.py\n2. grep COUNT")
        spec = (d / "spec-r1.md").read_text(encoding="utf-8")
        self.assertNotIn("{{", spec)
        self.assertIn(str(self.target), spec)
        self.assertIn("2. grep COUNT", spec)
        self.assertIn("No strike-through, no marker", spec)
        self.assertIn("none declared for this repository", spec)
        self.assertIn("the language the target's prose is written in", spec)
        self.assertEqual((d / "pre-r1.md").read_text(encoding="utf-8"), PRE)
        self.assertTrue(str(d).startswith(str(self.runs)))

    def test_exec_launcher_is_the_default(self):
        d, out = self.prepare()
        self.assertIn("codex exec -s workspace-write -C", out)
        self.assertIn("worker-r1.txt", out)
        self.assertIn("stream-r1.jsonl", out)
        self.assertNotIn("--add-dir", out)       # the target lies inside the repository
        self.assertNotIn(" -m ", out)
        self.assertNotIn("--ephemeral", out)

    def test_model_and_effort_are_passed(self):
        d, out = self.prepare("--model", "some-model", "--effort", "high")
        self.assertIn("-m some-model", out)
        self.assertIn("model_reasoning_effort=\"high\"", out)

    def test_orca_launcher(self):
        d, out = self.prepare("--launcher", "orca")
        self.assertIn("orca orchestration worker-start --environment local --spec-file", out)
        self.assertIn("path:%s" % self.repo, out)

    def test_cwd_outside_git_refused(self):
        os.chdir(str(self.tmp))
        with self.assertRaises(CA.AuditError):
            self.prepare()

    def test_refused_targets_create_nothing(self):
        txt = self.reports / "a.txt"
        txt.write_text("x", encoding="utf-8")
        outside = self.tmp / "other.md"
        outside.write_text("x", encoding="utf-8")
        skill = self.repo / ".claude" / "skills" / "x" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("x", encoding="utf-8")
        for p in (txt, outside, skill):
            with self.subTest(p=p.name):
                with self.assertRaises(CA.AuditError):
                    CA.cmd_prepare(CA.build_parser().parse_args(["prepare", str(p)]))
        self.assertFalse(self.runs.exists() and any(self.runs.iterdir()))

    def test_preflight_refuses_without_codex(self):
        os.environ.pop("CODEX_AUDIT_SKIP_PREFLIGHT")
        old = os.environ.get("PATH", "")
        binp = self.tmp / "bin-without-codex"
        binp.mkdir()
        os.symlink(shutil.which("git"), str(binp / "git"))
        os.environ["PATH"] = str(binp)
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        with self.assertRaises(CA.AuditError) as cm:
            self.prepare()
        self.assertIn("codex", str(cm.exception))
        self.assertFalse(self.runs.exists() and any(self.runs.iterdir()))

    def test_lock_and_pending(self):
        d, _ = self.prepare()
        with self.assertRaises(CA.AuditError):
            self.prepare()
        CA.cmd_not_run(CA.build_parser().parse_args(["not-run", str(d), "--reason", "codex could not start"]))
        self.assertEqual(CA.load_state(d)["status"], "not-run")
        d2, _ = self.prepare()
        self.assertNotEqual(d, d2)

    def test_find_lists_recent_target(self):
        out = CA.cmd_find(CA.build_parser().parse_args(["find", "--since", "5"]))
        self.assertIn(str(self.target), out)


class Gate(Base):
    def test_overwrite_good(self):
        d, _ = self.prepare()
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, R2_OK])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)
        self.assertEqual(st["counts"]["Rejected"], 1)
        self.assertTrue((d / "report.md").is_file())
        self.assertFalse(self.lock().exists())

    def test_new_file_outside_target_fails_and_is_not_reverted(self):
        d, _ = self.prepare()
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, R2_OK])
        (self.reports / "extra.md").write_text("x", encoding="utf-8")
        st, _ = self.record(d)
        self.assertEqual(st["status"], "failed")
        self.assertIn("outside the target", " ".join(st["problems"]))
        self.assertTrue((self.reports / "extra.md").exists())
        self.assertIn(L1_FIX, self.target.read_text(encoding="utf-8"))

    def test_code_change_fails(self):
        d, _ = self.prepare()
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, R2_OK])
        (self.repo / "app.py").write_text(CODE + "# touched\n", encoding="utf-8")
        st, _ = self.record(d)
        self.assertIn("working tree", " ".join(st["problems"]))

    def test_tracked_target_inside_the_repository(self):
        docs = self.repo / "docs"
        docs.mkdir()
        t = docs / "report.md"
        t.write_text(PRE, encoding="utf-8")
        commit(self.repo, "docs/report.md")
        d, out = self.prepare(target=t)
        self.assertNotIn("--add-dir", out)
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, R2_OK], target=t)
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)

    def test_ref_change_is_a_warning_not_a_failure(self):
        d, _ = self.prepare()
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, R2_OK])
        sh(self.repo, "git", "branch", "another-session")
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)
        self.assertTrue(st["warnings"])
        self.assertIn("## Warnings", (d / "report.md").read_text(encoding="utf-8"))

    def test_rejected_without_evidence_fails(self):
        d, _ = self.prepare()
        bad = '| CX-1 | "%s" | Rejected | trust me | "%s" |' % (L1, L1_FIX)
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [bad, R2_OK])
        st, _ = self.record(d)
        self.assertIn("CX-1 Rejected without verifiable evidence", " ".join(st["problems"]))

    def test_confirmed_without_evidence_fails(self):
        d, _ = self.prepare()
        bad = '| CX-2 | "%s" | Confirmed | looks right | none |' % L2
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, bad])
        st, _ = self.record(d)
        self.assertIn("CX-2 Confirmed without verifiable evidence", " ".join(st["problems"]))

    def test_fake_quote_fails(self):
        d, _ = self.prepare()
        bad = '| CX-1 | "%s" | Rejected | app.py:2 "COUNT = 99" | "%s" |' % (L1, L1_FIX)
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [bad, R2_OK])
        self.assertEqual(self.record(d)[0]["status"], "failed")

    def test_command_evidence_accepted(self):
        d, _ = self.prepare()
        cmd = '| CX-2 | "%s" | Confirmed | `git grep -n "return COUNT" HEAD` → HEAD:app.py:4 | none |' % L2
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, cmd])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)

    def test_extensionless_file_citation(self):
        (self.repo / ".tool-version").write_text("22.12.0\n", encoding="utf-8")
        commit(self.repo, ".tool-version")
        d, _ = self.prepare()
        r1 = '| CX-1 | "%s" | Rejected | .tool-version:1 "22.12.0" | "%s" |' % (L1, L1_FIX)
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [r1, R2_OK])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)

    def test_uncommitted_code_counts_when_the_pin_is_head(self):
        (self.repo / "lib.py").write_text("LIMIT = 7\n", encoding="utf-8")
        d, _ = self.prepare()
        r2 = '| CX-2 | "%s" | Confirmed | lib.py:1 "LIMIT = 7" | none |' % L2
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, r2])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)
        self.assertIn("uncommitted changes included", (d / "report.md").read_text(encoding="utf-8"))

    def test_an_explicit_older_pin_reads_the_commit(self):
        old = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(self.repo), stdout=subprocess.PIPE).stdout.decode().strip()
        (self.repo / "app.py").write_text(CODE.replace("COUNT = 4", "COUNT = 5"), encoding="utf-8")
        commit(self.repo, "app.py")
        d, _ = self.prepare("--pin", old)
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, R2_OK])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)    # app.py:2 "COUNT = 4" holds at the old pin only

    def test_untracked_artifact_is_read_from_disk(self):
        (self.reports / "notes.md").write_text("The limit is seven retries.\n", encoding="utf-8")
        d, _ = self.prepare()
        r2 = '| CX-2 | "%s" | Confirmed | .claude/claude/analyze/notes.md:1 "limit is seven retries" | none |' % L2
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, r2])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)

    def test_repo_agents_md_is_evidence_but_codex_home_is_not(self):
        (self.repo / "AGENTS.md").write_text("Always run the linter before a commit.\n", encoding="utf-8")
        commit(self.repo, "AGENTS.md")
        d, _ = self.prepare()
        r2 = '| CX-2 | "%s" | Confirmed | AGENTS.md:1 "run the linter before a commit" | none |' % L2
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, r2])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)
        home = self.tmp / "codexhome"
        home.mkdir()
        (home / "AGENTS.md").write_text("Prefer short answers.\n", encoding="utf-8")
        d2, _ = self.prepare()
        bad = '| CX-2 | "%s" | Confirmed | %s:1 "Prefer short answers" | none |' % (L2, home / "AGENTS.md")
        body = self.target.read_text(encoding="utf-8").split("\n<!-- codex-audit:begin -->")[0]
        self.codex_writes(body, d2, [R1_OK, bad])
        st2, _ = self.record(d2)
        self.assertIn("instruction files", " ".join(st2["problems"]))

    def test_label_instead_of_evidence_fails(self):
        d, _ = self.prepare()
        bad = '| CX-2 | "%s" | Confirmed | see G1 | none |' % L2
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, bad])
        st, _ = self.record(d)
        self.assertIn("cites a label", " ".join(st["problems"]))

    def test_unverifiable_needs_searched(self):
        d, _ = self.prepare()
        bad = '| CX-2 | "%s" | Unverifiable | runtime only | none |' % L2
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, bad])
        st, _ = self.record(d)
        self.assertIn("without `searched:`", " ".join(st["problems"]))

    def test_overwrite_leaving_marker_fails(self):
        d, _ = self.prepare()
        self.codex_writes(PRE.replace(L1, L1_FIX + " [Codex CX-1]"), d, [R1_OK, R2_OK])
        st, _ = self.record(d)
        self.assertIn("overwrite mode: a marker", " ".join(st["problems"]))

    def test_overwrite_strike_fails(self):
        d, _ = self.prepare()
        self.codex_writes(PRE.replace(L1, "~~%s~~ %s" % (L1, L1_FIX)), d, [R1_OK, R2_OK])
        self.assertEqual(self.record(d)[0]["status"], "failed")

    def test_unclaimed_deletion_fails(self):
        d, _ = self.prepare()
        self.codex_writes(PRE.replace(L1, L1_FIX).replace(L2 + "\n", ""), d, [R1_OK, R2_OK])
        st, _ = self.record(d)
        self.assertIn("removed or rewritten with no Rejected/Incomplete row", " ".join(st["problems"]))

    def test_unclaimed_addition_fails(self):
        d, _ = self.prepare()
        self.codex_writes(PRE.replace(L1, L1_FIX) + "\nA new sentence that no row of the audit table declares.\n", d,
                          [R1_OK, R2_OK])
        st, _ = self.record(d)
        self.assertIn("added or rewritten with no Rejected/Incomplete row", " ".join(st["problems"]))

    def test_claimed_change_not_applied_fails(self):
        d, _ = self.prepare()
        self.codex_writes(PRE, d, [R1_OK, R2_OK])
        st, _ = self.record(d)
        self.assertIn("CX-1 says the file changed but its new text is not in the body", " ".join(st["problems"]))

    def test_heading_change_fails(self):
        d, _ = self.prepare()
        self.codex_writes(PRE.replace(L1, L1_FIX).replace("## Conclusion", "## Summary"), d, [R1_OK, R2_OK])
        st, _ = self.record(d)
        self.assertIn("headings changed", " ".join(st["problems"]))

    def test_keep_marker(self):
        d, _ = self.prepare("--keep-marker")
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, R2_OK], mode="keep-marker")
        st, _ = self.record(d)
        self.assertIn("keep-marker mode: a changed line has no [Codex CX-n] marker", " ".join(st["problems"]))
        self.target.write_text(PRE, encoding="utf-8")
        d2, _ = self.prepare("--keep-marker")
        self.codex_writes(PRE.replace(L1, L1_FIX + " [Codex CX-1]"), d2, [R1_OK, R2_OK], mode="keep-marker")
        st2, out2 = self.record(d2)
        self.assertEqual(st2["status"], "done", out2)

    def test_strike_mode(self):
        d, _ = self.prepare("--strike")
        line = "~~%s~~ **[Codex CX-1]** %s" % (L1, L1_FIX)
        self.codex_writes(PRE.replace(L1, line), d, [R1_OK, R2_OK], mode="strike")
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)
        d2 = None
        self.target.write_text(PRE, encoding="utf-8")
        d2, _ = self.prepare("--strike")
        self.codex_writes(PRE.replace(L1, L1_FIX), d2, [R1_OK, R2_OK], mode="strike")
        self.assertEqual(self.record(d2)[0]["status"], "failed")

    def test_stale_block_header_fails(self):
        d, _ = self.prepare()
        self.target.write_text(PRE.replace(L1, L1_FIX) + block("0000000000", [R1_OK, R2_OK]), encoding="utf-8")
        st, _ = self.record(d)
        self.assertIn("does not carry sha_before", " ".join(st["problems"]))

    def test_unchanged_target_fails(self):
        d, _ = self.prepare()
        st, _ = self.record(d)
        self.assertIn("the target is unchanged", " ".join(st["problems"]))

    def test_claims_min(self):
        d, _ = self.prepare("--claims-min", "3")
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, R2_OK])
        st, _ = self.record(d)
        self.assertIn("fewer than --claims-min 3", " ".join(st["problems"]))

    def test_japanese_prose(self):
        ja1, ja1_fix = "app.py の定数 COUNT の値は 3 であり、run 関数はその値を呼び出し元へ返す。", \
            "app.py の定数 COUNT の値は 4 であり、run 関数はその値を呼び出し元へ返す。"
        pre = "# 報告\n\n## 結論\n\n%s\n" % ja1
        self.target.write_text(pre, encoding="utf-8")
        d, _ = self.prepare()
        row = '| CX-1 | 「%s」 | Rejected | app.py:2 "COUNT = 4" | 「%s」 |' % (ja1, ja1_fix)
        self.codex_writes(pre.replace(ja1, ja1_fix), d, [row])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)

    def test_hard_wrapped_paragraph(self):
        w1 = ["The constant COUNT in app.py is set to 3 and the", "function run returns it to its caller unchanged."]
        w1_fix = ["The constant COUNT in app.py is set to 4 and the", "function run returns it to its caller unchanged."]
        pre = "# Report\n\n## Conclusion\n\n%s\n" % "\n".join(w1)
        self.target.write_text(pre, encoding="utf-8")
        d, _ = self.prepare()
        row = '| CX-1 | "%s" | Rejected | app.py:2 "COUNT = 4" | "%s" |' % (" ".join(w1), " ".join(w1_fix))
        self.codex_writes(pre.replace("\n".join(w1), "\n".join(w1_fix)), d, [row])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)


class Outcome(Base):
    def test_failed_outcome_records_not_run(self):
        d, _ = self.prepare()
        (d / "worker-r1.txt").write_text("OUTCOME: failed — target changed before audit\n", encoding="utf-8")
        st, out = self.record(d)
        self.assertEqual(st["status"], "not-run")
        self.assertIn("NOT-RUN", out)
        self.assertFalse(self.lock().exists())

    def test_no_reply_and_an_error_records_not_run(self):
        d, _ = self.prepare()
        (d / "stderr-r1.txt").write_text("Error: your access token could not be refreshed\n", encoding="utf-8")
        st, _ = self.record(d)
        self.assertEqual(st["status"], "not-run")
        self.assertIn("token", st["reason"])

    def test_model_and_effort_read_from_the_rollout(self):
        d, _ = self.prepare()
        tid = "0000aaaa-1111-2222-3333-444455556666"
        (d / "stream-r1.jsonl").write_text('{"type":"thread.started","thread_id":"%s"}\n' % tid, encoding="utf-8")
        ses = self.tmp / "codexhome" / "sessions" / "2026" / "12" / "17"
        ses.mkdir(parents=True)
        (ses / ("rollout-2026-12-17T00-00-00-%s.jsonl" % tid)).write_text(
            '{"payload":{"model":"model-x","effort":"medium"}}\n', encoding="utf-8")
        (d / "worker-r1.txt").write_text("OUTCOME: succeeded\n", encoding="utf-8")
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, R2_OK])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)
        rep = (d / "report.md").read_text(encoding="utf-8")
        self.assertIn("model model-x", rep)
        self.assertIn("effort medium", rep)
        self.assertIn(tid, rep)


class Debate(Base):
    def test_round2_withdraw_restores_original(self):
        d = self.round1_done()
        out = self.contest(d, 'CX-1: the doc means the old release, app.py:1 "demo"')
        self.assertIn("codex exec", out)
        self.assertIn("CX-1: the doc means the old release", (d / "spec-r2.md").read_text(encoding="utf-8"))
        w = '| CX-1 | "%s" | Confirmed (withdrawn) | app.py:2 "COUNT = 4" | withdrawn: original restored |' % L1
        self.codex_writes(PRE, d, [w, R2_OK], rnd=2)
        st, out2 = self.record(d)
        self.assertEqual(st["status"], "done", out2)
        self.assertEqual(st["round"], 2)

    def test_round_limit(self):
        prof = self.art / "codex-audit.json"
        prof.write_text(json.dumps({"max_rounds": 2}), encoding="utf-8")
        d = self.round1_done()
        self.contest(d, 'CX-1: see app.py:1 "demo"')
        w = '| CX-1 | "%s" | Confirmed (withdrawn) | app.py:2 "COUNT = 4" | withdrawn: original restored |' % L1
        self.codex_writes(PRE, d, [w, R2_OK], rnd=2)
        self.record(d)
        with self.assertRaises(CA.AuditError):
            self.contest(d, 'CX-1: app.py:1 "demo"', rnd=3)

    def test_contest_needs_evidence_and_known_row(self):
        d = self.round1_done()
        for bad in ("CX-1: Codex is wrong", 'CX-9: app.py:2 "COUNT = 4"', "no item at all"):
            with self.subTest(bad=bad):
                with self.assertRaises(CA.AuditError):
                    self.contest(d, bad)
        self.assertEqual(CA.load_state(d)["status"], "done")
        self.assertFalse(self.lock().exists())

    def test_amend_then_agreed(self):
        d = self.round1_done()
        self.contest(d, 'CX-1: run also returns it, app.py:4 "return COUNT"')
        amended = "The constant COUNT in app.py is set to 4 and run returns exactly that value."
        row = '| CX-1 | "%s" | Rejected (amended r2) | app.py:2 "COUNT = 4"; app.py:4 "return COUNT" | "%s" |' % (L1, amended)
        self.codex_writes(PRE.replace(L1, amended), d, [row, R2_OK], rnd=2)
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)
        self.assertIn("AGREED after round 2", self.finalize(d))
        self.assertEqual(CA.load_state(d)["status"], "final")
        self.assertIn("contested CX-1", self.target.read_text(encoding="utf-8"))

    def test_upheld_row_keeps_round1_text(self):
        d = self.round1_done()
        self.contest(d, 'CX-1: run reads it, app.py:4 "return COUNT"')
        row = '| CX-1 | "%s" | Rejected (upheld r2) | app.py:2 "COUNT = 4" defines the value, run only reads it | "%s" |' % (
            L1, L1_FIX)
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [row, R2_OK], rnd=2)
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)

    def test_finalize_ruling_needs_wrong_if(self):
        d = self.round1_done()
        ruled = "The constant COUNT in app.py is set to 4 at the pinned commit."
        self.target.write_text(self.target.read_text(encoding="utf-8").replace(L1_FIX, ruled, 1), encoding="utf-8")
        with self.assertRaises(CA.AuditError):
            self.finalize(d, "--ruling", 'CX-1: keep "%s" app.py:2 "COUNT = 4"' % ruled)
        out = self.finalize(d, "--ruling", 'CX-1: keep "%s" — app.py:2 "COUNT = 4" — cost low — wrong if: app.py changes COUNT'
                            % ruled)
        self.assertIn("RULED by the author on CX-1", out)
        text = self.target.read_text(encoding="utf-8")
        self.assertIn("Ruling CX-1 (author", text)
        self.assertTrue(text.rstrip().endswith("<!-- codex-audit:end -->"))
        self.assertTrue((d / "pre-final.md").is_file())

    def test_finalize_refuses_unruled_edit(self):
        d = self.round1_done()
        self.target.write_text(self.target.read_text(encoding="utf-8").replace(L2, "The function run does something else."),
                               encoding="utf-8")
        before = self.target.read_text(encoding="utf-8")
        with self.assertRaises(CA.AuditError):
            self.finalize(d)
        with self.assertRaises(CA.AuditError):
            self.finalize(d, "--ruling", 'CX-1: keep it — app.py:2 "COUNT = 4" — wrong if: COUNT changes')
        self.assertEqual(self.target.read_text(encoding="utf-8"), before)
        self.assertEqual(CA.load_state(d)["status"], "done")


class Scope(Base):
    SCOPED = "# Report\n\n## Conclusion\n\n%s\n\n## Appendix\n\n%s\n" % (L1, L2)

    def test_section_allows_edit_inside(self):
        self.target.write_text(self.SCOPED, encoding="utf-8")
        d, _ = self.prepare("--scope", "§ Conclusion")
        spec = (d / "spec-r1.md").read_text(encoding="utf-8")
        self.assertIn("Audit ONLY this part", spec)
        self.codex_writes(self.SCOPED.replace(L1, L1_FIX), d, [R1_OK])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)

    def test_refuses_edit_outside(self):
        self.target.write_text(self.SCOPED, encoding="utf-8")
        d, _ = self.prepare("--scope", "§ Conclusion")
        fix2 = "The function run returns the constant COUNT, which is 4, to every caller."
        r2 = '| CX-2 | "%s" | Rejected | app.py:4 "return COUNT" | "%s" |' % (L2, fix2)
        self.codex_writes(self.SCOPED.replace(L1, L1_FIX).replace(L2, fix2), d, [R1_OK, r2])
        st, _ = self.record(d)
        self.assertIn("outside the audit scope", " ".join(st["problems"]))

    def test_line_range_and_bad_scope(self):
        self.target.write_text(self.SCOPED, encoding="utf-8")
        d, _ = self.prepare("--scope", "L9-L9")
        self.codex_writes(self.SCOPED.replace(L1, L1_FIX), d, [R1_OK, R2_OK])
        st, _ = self.record(d)
        self.assertIn("outside the audit scope", " ".join(st["problems"]))
        n = len(list(self.runs.iterdir()))
        for bad in ("L50-L60", "§ Missing heading"):
            with self.subTest(bad=bad):
                with self.assertRaises(CA.AuditError):
                    self.prepare("--scope", bad)
        self.assertEqual(len(list(self.runs.iterdir())), n)


class Profile(Base):
    def test_sources_reach_the_brief_and_count_as_evidence(self):
        specs = self.tmp / "spec-export"
        specs.mkdir()
        (specs / "rules.md").write_text("Retries stop after seven attempts.\n", encoding="utf-8")
        (self.art / "codex-audit.json").write_text(json.dumps({"sources": [
            {"label": "Spec export", "path": str(specs), "note": "read-only"}]}), encoding="utf-8")
        d, _ = self.prepare()
        spec = (d / "spec-r1.md").read_text(encoding="utf-8")
        self.assertIn("- Spec export (read-only): %s" % specs, spec)
        r2 = '| CX-2 | "%s" | Confirmed | %s:1 "stop after seven attempts" | none |' % (L2, specs / "rules.md")
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, r2])
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)

    def test_source_flag(self):
        extra = self.tmp / "wiki"
        extra.mkdir()
        d, _ = self.prepare("--source", "Wiki dump=%s" % extra)
        self.assertIn("- Wiki dump (named for this audit): %s" % extra, (d / "spec-r1.md").read_text(encoding="utf-8"))

    def test_unknown_key_is_refused(self):
        (self.art / "codex-audit.json").write_text(json.dumps({"remote": "x"}), encoding="utf-8")
        with self.assertRaises(CA.AuditError):
            self.prepare()

    def test_refuse_names(self):
        (self.art / "codex-audit.json").write_text(json.dumps({"refuse_names": ["report.md"]}), encoding="utf-8")
        with self.assertRaises(CA.AuditError):
            self.prepare()


class SharedArtifactRoot(Base):
    """Two clones whose .claude/claude is a symlink to one shared folder outside both."""

    def setUp(self):
        super().setUp()
        self.shared = self.tmp / "shared"
        (self.shared / "analyze").mkdir(parents=True)
        self.st = self.shared / "analyze" / "doc.md"
        self.st.write_text(PRE, encoding="utf-8")
        self.clones = []
        for name in ("clone-a", "clone-b"):
            r = make_repo(self.tmp / name)
            (r / ".claude").mkdir()
            os.symlink(str(self.shared), str(r / ".claude" / "claude"))
            self.clones.append(r)
        os.chdir(str(self.clones[0]))

    def test_target_in_shared_folder_gets_add_dir(self):
        d, out = self.prepare(target=self.clones[0] / ".claude" / "claude" / "analyze" / "doc.md")
        self.assertIn("--add-dir %s" % (self.shared / "analyze"), out)
        self.assertEqual(CA.load_state(d)["repo"], str(self.clones[0]))
        self.codex_writes(PRE.replace(L1, L1_FIX), d, [R1_OK, R2_OK], target=self.st)
        st, out = self.record(d)
        self.assertEqual(st["status"], "done", out)

    def test_clones_share_the_lock(self):
        self.prepare(target=self.st)
        os.chdir(str(self.clones[1]))
        with self.assertRaises(CA.AuditError):
            self.prepare(target=self.st)


class Decoupling(unittest.TestCase):
    """Nothing shipped in this skill names a project, a machine or a person, or is written in one human language
    other than English (N1 of the proposal)."""

    BANNED = [r"/Users/[a-z]+/", r"\befexis\b", r"\bpic-shared\b", r"\bPIC\b", r"\bNotion\b", r"\bbaseline-\d+",
              r"business-core", r"\bgitnexus\b", r"\bsdlc\b", r"sai nếu"]
    VI_RE = re.compile("[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]")

    def test_shipped_files_are_generic(self):
        hits = []
        for p in sorted(SKILL.rglob("*")):
            if not p.is_file() or "tests" in p.relative_to(SKILL).parts or "__pycache__" in p.parts:
                continue
            with io.open(str(p), encoding="utf-8") as fh:
                text = fh.read()
            for i, line in enumerate(text.split("\n"), 1):
                for pat in self.BANNED:
                    if re.search(pat, line):
                        hits.append("%s:%d %s" % (p.relative_to(SKILL), i, pat))
                if self.VI_RE.search(line):
                    hits.append("%s:%d vietnamese" % (p.relative_to(SKILL), i))
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
