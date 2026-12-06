#!/usr/bin/env python3
"""A typed skill's core runs in the lead unless --dispatch moves it into a subagent on its cell.

TB G13 (Ô ĐA-5): measured before any default changes, so the mechanism ships opt-in.

  D1  each of the nine skills names --dispatch in its hint, its body and its help page, and points at the one rule
  D2  the five senior skills dispatch on `senior` and show the lead's SKEW inline; the four others on `middle.write`
  D3  the PR skills keep every forge write with the lead -- the dispatch is draft-only, names its draft file, its brief
      holds no forge or git command; translate-file routes A19 before a Claude core
  D4  the skills G13 must not touch carry no --dispatch
  D5  no skill's frontmatter names a model, nor an effort outside the two utilities with no cell (R11)
  D6  resolve-conflict-pr hands decided hunks to the conflict-resolver slot, middle.write and senior by class
  D7  references/models.md holds the rule once, with its measurement and its decision rule

Run:  python3 skills/chain/tests/test_core_dispatch.py
"""
import glob
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
RULE = "Running a typed skill's core in a dispatch"
SENIOR = ("analyze-feat", "rca", "feat-req-specs", "bug-fix-specs", "feat-req-plan")
MIDDLE = ("raise-issue", "create-pr", "pr-writeup", "translate-file")
UNTOUCHED = ("ccompact", "ccontinue", "probe", "chain", "self-decide", "escalation-ladder")
# Utilities with no cell of their own (Ô §6.4 lists neither): `effort: low` on them is not a cell's pair
# frozen at profile 1, which is what R11 forbids. quota-handoff carried it before this build.
UTILITIES = ("config", "quota-handoff")

failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def text(*parts):
    return io.open(os.path.join(ROOT, *parts), encoding="utf-8").read()


def hint(body):
    m = re.search(r"^argument-hint: (.*)$", body, re.M)
    return m.group(1) if m else ""


def main():
    for s in SENIOR + MIDDLE:
        body = text("skills", s, "SKILL.md")
        page = text("skills", s, "references", "help.md")
        check("D1 %s: hint, body and help page name --dispatch, body points at the rule" % s,
              "--dispatch" in hint(body) and RULE in body and "--dispatch" in page)
        check("D1 %s: ignored inside a chain run" % s, "Inside a `/ktkit:chain` run `--dispatch` is ignored" in body)
    for s in SENIOR:
        body = text("skills", s, "SKILL.md")
        check("D2 %s dispatches on senior and shows the lead's SKEW inline" % s,
              "--cell senior --agent-type general-purpose" in body and "models.py\" doctor" in body and "SKEW" in body)
    for s in MIDDLE:
        check("D2 %s dispatches on middle.write" % s, "--cell middle.write" in text("skills", s, "SKILL.md"))
    for s in ("create-pr", "pr-writeup"):
        body = text("skills", s, "SKILL.md")
        check("D3 %s: only drafting moves, the pr-writer slot is used" % s,
              "every forge write" in body and "--slot pr-writer" in body)
        start = body.index("## The core in a dispatch")
        section = body[start:body.index("\n## ", start + 5)]
        brief = section[section.index("Its brief asks"):section.index("The lead writes that reply")] if "Its brief asks" in section else ""
        check("D3 %s: the dispatch is draft-only; the core replies, the lead writes the draft file" % s,
              "draft-only" in section and "the core writes nothing" in brief
              and "The lead writes that reply to `<repo-root>/.claude/claude/pr-drafts/<head branch>.draft.md`" in section,
              section[:400])
        check("D3 %s: no forge or git command inside the dispatched brief" % s,
              brief and not re.search(r"\bgh (pr|api|issue)\b|\bgit (push|commit|checkout|branch|tag)\b", brief), brief)
    tf = text("skills", "translate-file", "SKILL.md")
    check("D3 translate-file: the translator slot, A19 routed first", "--slot translator" in tf and "routes A19 first" in tf)
    for s in UNTOUCHED:
        check("D4 %s has no --dispatch" % s, "--dispatch" not in text("skills", s, "SKILL.md"))
    bad = []
    for f in glob.glob(os.path.join(ROOT, "skills", "*", "SKILL.md")):
        body = io.open(f, encoding="utf-8").read()
        fm = body.split("---", 2)[1] if body.startswith("---") else ""
        name = os.path.basename(os.path.dirname(f))
        if re.search(r"^model:", fm, re.M) or (re.search(r"^effort:", fm, re.M) and name not in UTILITIES):
            bad.append(os.path.relpath(f, ROOT))
    check("D5 no skill frontmatter names a model, nor an effort outside the cell-less utilities", not bad, bad)
    rc = text("skills", "resolve-conflict-pr", "SKILL.md")
    check("D6 resolve-conflict-pr: the conflict-resolver slot, middle.write and senior by class, git stays with the lead",
          "--slot conflict-resolver" in rc and "`middle.write` for `one-sided` and `additive`" in rc
          and "`senior` for `convergent`" in rc and "runs no git command" in rc and "--dispatch" in hint(rc))
    md = text("references", "models.md")
    check("D7 the rule is written once, off by default, with its measurement and decision rule",
          md.count("## " + RULE) == 1 and "off by default" in md and "stays inline" in md
          and "### `resolve-conflict-pr` — hunks in the `conflict-resolver` slot (A18)" in md)
    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
