#!/usr/bin/env python3
"""No gate waits for the user: every one is settled through /ktkit:self-decide.

Since 7.0.0 there is no --confirm flag and no confirm-with-me skill. Every gate
still writes its block -- the ruling it applied and why -- but nothing stops on
it. The two ways this breaks are silent: a gate that still waits makes an
unattended run hang, and a ruling nobody saw recorded as a user's answer reads
later as a decision somebody made on purpose.

  F1  --confirm is gone from the hint, ## Arguments and the help page
  F2  step 00 writes `auto` to <chain-dir>/gates for 05 and --resume to read
  F3  The gate rules through self-decide, and never posts or waits
  F4  every approval gate -- 03, 05, 06 contract, 07 cap -- names self-decide
  F5  hard stops are named as outside it
  F6  feat-req-execute rules in every mode, a direct run included
  F7  an auto-accepted row is never recorded as a user's answer
  F8  nothing in the plugin still invokes the removed confirm-with-me skill

Run:  python3 skills/chain/tests/test_self_decide_gates.py
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))

CHAIN = os.path.join(ROOT, "skills", "chain", "SKILL.md")
HELP = os.path.join(ROOT, "skills", "chain", "references", "help.md")
EXEC = os.path.join(ROOT, "skills", "feat-req-execute", "SKILL.md")

failures = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def plain(path):
    text = io.open(path, encoding="utf-8").read()
    return re.sub(r"\s+", " ", text.replace("**", "").replace("`", ""))


def section(text, start, end):
    return text[text.index(start):text.index(end)]


def main():
    c = plain(CHAIN)
    hint = re.search(r"^argument-hint: (.*)$", io.open(CHAIN, encoding="utf-8").read(), re.M)
    check("F1 hint no longer names --confirm", hint and "--confirm" not in hint.group(1), "")
    args = section(c, "## Arguments", "## Layout")
    check("F1 Arguments no longer names --confirm", "--confirm" not in args, "")
    check("F1 help page no longer names --confirm", "--confirm" not in plain(HELP), "")

    route = section(c, "### 00 — route", "### 01 — analyse")
    check("F2 step 00 writes auto", "<chain-dir>/gates" in route and "auto" in route, "")
    check("F2 step 00 rules instead of asking", "/ktkit:self-decide" in route
          and "Nothing waits for an answer" in route, "")

    gate = section(c, "## The gate", "## The manifest")
    check("F3 the gate rules through self-decide", "/ktkit:self-decide" in gate, "")
    check("F3 and does not post or wait", "Do not post it to the user and do not wait" in gate, "")

    for name, start, end in (("03", "### 03 — spec", "### 04 — plan"),
                             ("05", "### 05 — implement", "#### ⛔ Freeze"),
                             ("06", "3. A contract-level row is a gate.", "### 07 — converge"),
                             ("07", "#### ⛔ Two rounds", "### 08 — hand-off")):
        check("F4 step %s names self-decide" % name,
              "/ktkit:self-decide" in section(c, start, end), "")

    check("F5 hard stops stop either way", "stops either way" in c, "")

    e = plain(EXEC)
    mode = section(e, "## Gate mode", "## Agents")
    check("F6 execute names <run-dir>/gates", "<run-dir>/gates" in mode, "")
    check("F6 a direct run rules too", "a direct run" in mode and "/ktkit:self-decide" in mode, "")
    check("F6 execute does not wait", "Do not ask and do not wait" in mode, "")
    check("F6 hard stops unchanged in execute", "stop in every mode" in mode, "")

    check("F7 auto rows are not user answers",
          "auto-accepted: self-decided" in c
          and "Record an auto-accepted row as user answered at the gate" in c, "")

    hits = []
    for top in ("skills", "references", "hooks", "agents", "scripts"):
        for dirpath, _dirs, files in os.walk(os.path.join(ROOT, top)):
            for f in files:
                if f.endswith((".md", ".py")) and f != os.path.basename(__file__):
                    p = os.path.join(dirpath, f)
                    if "ktkit:confirm-with-me" in io.open(p, encoding="utf-8").read():
                        hits.append(os.path.relpath(p, ROOT))
    check("F8 nothing invokes ktkit:confirm-with-me", not hits, hits)

    print()
    if failures:
        print("%d failure(s)" % len(failures))
        sys.exit(1)
    print("all passed")


if __name__ == "__main__":
    main()
