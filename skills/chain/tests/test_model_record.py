#!/usr/bin/env python3
"""A labelled dispatch's real model and effort reach cost.jsonl, and nothing else does.

`dispatch_log.py --cell` registers a dispatch and prints its label;
`hooks/model-record.py` records what the harness reports when that dispatch
runs and stops; `cost_log.py` turns the record and the subagent's transcript
into one `dispatch` row and a per-cell table.

  R1  registration prints the label and stores key, cell, profile and the configured pair
  R2  post + stop (in either order) give one dispatch row: observed model, observed effort, transcript usage
  R3  the stop event fires twice per subagent; the row is written once
  R4  usage is split by model and by prompt tier, with the peak prompt and the share over 100K
  R5  an unlabelled dispatch, an unregistered key, or a label naming another directory writes nothing
  R6  broken input never fails the hook, and it prints nothing
  R7  the observed model beats the agent file for an agent row; without an observation the agent file is used and said
  R8  a missing piece of evidence is listed, never filled in
  R9  cost.md gains a per-cell and a per-profile table
  R10 the hook's no-op path is fast (K7)
  R11 plugin.json registers the hook on PostToolUse(Agent) and SubagentStop
  R12 the instructions label the dispatches: chain, its resolvers, the phase skills' ladders, spec-recon, docs-review
  R13 a stop recorded before its post waits for the post; a late post is joined, not lost
  R14 a label reused on two agents gives two rows, each flagged; post and stop join on the agent id
  R15 exactly 100,000 prompt tokens is the lower tier; a partial TTL split and a request with no model are listed
  R16 two ingests at once record a dispatch once; two registrations of one key at once keep one
  R17 a key the hook cannot read, or a bad profile, is refused at registration
  R18 a terminal post whose stop never comes is recorded after a wait, saying the stop is missing
  R19 evidence that arrives after a row was written supersedes it in a new row; the richer stop wins
  R20 a transcript of another call (toolUseId differs) gives neither usage nor model; a pending dispatch blocks `observed`
  R21 a registry row that is not an object does not stop a batch, nor the next registration
  R22 a late post whose toolUseId shows the transcript was another call's supersedes even a complete row
  R23 without a transcript the Agent tool's own totals are kept, apart from the tiered usage
  R24 the per-cell table carries the registered pair and counts dispatches that ran off it
  R26 a later post with another toolUseId supersedes; alias matching; a call short of its pass line is counted
  R25 `cost_log.py compare` puts two runs side by side, cell by cell

Run:  python3 skills/chain/tests/test_model_record.py
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

# These checks exercise the cell table: orchestrate is `off` by default since 8.2.0, so they pin `tier`.
os.environ["KTKIT_ORCHESTRATE"] = "tier"

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
HOOK = os.path.join(ROOT, "hooks", "model-record.py")
DLOG = os.path.join(ROOT, "scripts", "dispatch_log.py")
COST = os.path.join(ROOT, "scripts", "cost_log.py")

failures = []
ISOLATED_CONFIG = __import__("tempfile").mkdtemp(prefix="ktkit-config-")


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        failures.append(name)


def py(script, *args, stdin=None):
    env = {k: v for k, v in os.environ.items()
           if k not in ("KTKIT_PROFILE", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_OPTION_MODEL_PROFILE")}
    env["CLAUDE_CONFIG_DIR"] = ISOLATED_CONFIG
    p = subprocess.run([sys.executable, script] + list(args), input=stdin, capture_output=True, text=True, env=env)
    return p.returncode, p.stdout, p.stderr


def register(base, repo, agent, wave, cell, payload):
    rc, out, _ = py(DLOG, "--base", base, "--agent", agent, "--wave", wave, "--cell", cell,
                    "--repo", repo, "--payload-file", payload)
    label = [l for l in out.splitlines() if l.startswith("ktkit-cell:")]
    return rc, label[0] if label else None


def transcript(path, label, requests, meta=None, ttl=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "user", "message": {"role": "user", "content": label + "\nDo the task."}}) + "\n")
        for i, (model, inp, read, write, out) in enumerate(requests):
            usage = {"input_tokens": inp, "cache_read_input_tokens": read, "cache_creation_input_tokens": write,
                     "output_tokens": out}
            if ttl:
                usage["cache_creation"] = {"ephemeral_5m_input_tokens": write, "ephemeral_1h_input_tokens": 0}
            rec = {"type": "assistant", "message": {"id": "msg_%d" % i, "model": model, "usage": usage}}
            fh.write(json.dumps(rec) + "\n")
            fh.write(json.dumps(rec) + "\n")          # the harness writes a message more than once
    if meta is not None:
        io.open(path[:-len(".jsonl")] + ".meta.json", "w").write(json.dumps(meta))


def hook(event, payload):
    p = subprocess.run([sys.executable, HOOK, event], input=json.dumps(payload) if isinstance(payload, dict) else payload,
                       capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def post(label, agent_id, model="claude-sonnet-5-5", requested=("sonnet", "medium"), status="completed"):
    return {"tool_name": "Agent", "tool_use_id": "toolu_" + agent_id,
            "tool_input": {"subagent_type": "general-purpose", "prompt": label + "\nDo the task.",
                           "model": requested[0], "effort": requested[1]},
            "tool_response": {"agentId": agent_id, "resolvedModel": model, "status": status,
                              "usage": {"input_tokens": 1, "output_tokens": 2}, "totalTokens": 3}}


def stop(agent_id, tpath, effort="medium"):
    return {"hook_event_name": "SubagentStop", "agent_id": agent_id, "agent_type": "general-purpose",
            "agent_transcript_path": tpath, "effort": {"level": effort}}


def rows(base, kind):
    p = os.path.join(base, "cost.jsonl")
    if not os.path.isfile(p):
        return []
    return [json.loads(l) for l in io.open(p, encoding="utf-8") if l.strip() and json.loads(l).get("kind") == kind]


def main():
    tmp = tempfile.mkdtemp(prefix="model-record-")
    try:
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)
        base = os.path.join(tmp, "run")
        payload = os.path.join(tmp, "payload.txt")
        io.open(payload, "w").write("the brief\n")

        # R1
        rc, label = register(base, repo, "general-purpose", "05", "junior", payload)
        reg = [json.loads(l) for l in io.open(os.path.join(base, "dispatch.jsonl"))][-1]
        check("R1 registration prints the label", rc == 0 and label and label.startswith("ktkit-cell: junior key="), label)
        check("R1 and stores key, cell, profile and configured pair",
              reg.get("key") and reg.get("cell") == "junior" and reg.get("profile") == 1
              and reg.get("configured", {}).get("model") == "sonnet", reg)
        rc2, out, _ = py(DLOG, "--base", base, "--agent", "x", "--wave", "05", "--cell", "nonsense",
                         "--payload-file", payload)
        check("R1 an unknown cell is refused", rc2 == 2 and "UNKNOWN-CELL" in out, out)

        # R2 / R3 / R4: foreground order -- stop, stop, then post
        t1 = os.path.join(tmp, "transcripts", "agent-a1.jsonl")
        transcript(t1, label, [("claude-sonnet-5-5", 2, 0, 60000, 300), ("claude-sonnet-5-5", 1, 60000, 50000, 400),
                               ("claude-sonnet-5-5", 1, 110000, 2000, 500)],
                   meta={"model": "sonnet", "effort": "medium"})
        hook("stop", stop("a1", t1))
        hook("stop", stop("a1", t1))
        hook("post", post(label, "a1"))
        rc, out, _ = py(COST, "render", "--base", base)
        d = rows(base, "dispatch")
        check("R2 one dispatch row", len(d) == 1, d)
        r = d[0] if d else {}
        check("R2 observed model from resolvedModel", (r.get("model"), r.get("model_source")) == ("claude-sonnet-5-5", "observed:resolvedModel"), r)
        check("R2 observed effort from SubagentStop", (r.get("effort"), r.get("effort_source")) == ("medium", "observed:SubagentStop"), r)
        check("R2 carries cell, profile, engine, configured and requested",
              r.get("cell") == "junior" and r.get("profile") == 1 and r.get("engine") == "claude"
              and r.get("requested") == {"model": "sonnet", "effort": "medium"}, r)
        u = r.get("usage") or {}
        check("R3 duplicated transcript records count once", u.get("requests") == 3, u)
        check("R4 peak prompt", u.get("peak_prompt") == 112001, u)
        check("R4 prompt in requests over 100K", u.get("prompt_over_100k") == 112001 + 110001, u)
        comp = (u.get("components") or {}).get("claude-sonnet-5-5", {})
        check("R4 split by prompt tier", set(comp) == {"up_to_100k", "over_100k"} and comp["up_to_100k"]["requests"] == 1, comp)
        check("R4 cache writes by TTL", comp.get("up_to_100k", {}).get("cache_write_5m") == 60000, comp)
        rc, out, _ = py(COST, "render", "--base", base)
        check("R3 rendering again adds no row", len(rows(base, "dispatch")) == 1)

        # R2 background order -- post first, then stop
        rc, label2 = register(base, repo, "general-purpose", "05", "middle.write", payload)
        t2 = os.path.join(tmp, "transcripts", "agent-a2.jsonl")
        transcript(t2, label2, [("claude-opus-5-5", 3, 0, 1000, 50)], ttl=False)
        hook("post", post(label2, "a2", model="claude-opus-5-5", requested=("opus", "medium"), status="async_launched"))
        rc, out, _ = py(COST, "render", "--base", base)
        check("R2 a launched-but-unfinished dispatch is pending, not recorded", len(rows(base, "dispatch")) == 1, rows(base, "dispatch"))
        check("R2 and the page says it is pending", "registered but not finished" in io.open(os.path.join(base, "cost.md")).read())
        hook("stop", stop("a2", t2, effort="medium"))
        py(COST, "render", "--base", base)
        d = {r["key"]: r for r in rows(base, "dispatch")}
        r2 = [r for r in d.values() if r.get("cell") == "middle.write"]
        check("R2 background: recorded once it stops", len(r2) == 1 and r2[0]["model"] == "claude-opus-5-5", d)
        check("R8 a missing TTL split is listed", r2 and any("TTL" in m for m in r2[0].get("missing", [])), r2)

        # R5
        before = io.open(os.path.join(base, "models-seen.jsonl")).read()
        hook("post", post("no label here", "a3"))
        hook("post", post("ktkit-cell: junior key=d-forged run=%s" % base, "a4"))
        other = os.path.join(tmp, "elsewhere")
        os.makedirs(other)
        hook("post", post("ktkit-cell: junior key=%s run=%s" % (reg["key"], other), "a5"))
        after = io.open(os.path.join(base, "models-seen.jsonl")).read()
        check("R5 unlabelled, unregistered or redirected dispatches write nothing",
              before == after and not os.path.exists(os.path.join(other, "models-seen.jsonl")))

        # R6
        rc, out = hook("post", "{not json")
        check("R6 broken JSON: exit 0, silent", rc == 0 and out == "", out)
        rc, out = hook("stop", {"agent_transcript_path": "/nonexistent/x.jsonl"})
        check("R6 a missing transcript: exit 0, silent", rc == 0 and out == "", out)
        rc, out = hook("post", {"tool_name": "Agent", "tool_input": None, "tool_response": "text"})
        check("R6 odd shapes: exit 0, silent", rc == 0 and out == "", out)

        # R7
        rc, out, _ = py(COST, "wave", "--base", base, "--wave", "05", "--row", "general-purpose,,1000,10,1,5",
                        "--row", "ktkit:minimal-diff-guard,,500,5,1,2", "--row", "feat-req-specs,,100,1,1,1")
        agents = {r["agent"]: r for r in rows(base, "agent")}
        gp = agents.get("general-purpose", {})
        check("R7 two different models observed for one agent in one wave: no guess",
              gp.get("model_source") == "unresolved" and gp.get("model") == "[not-an-agent]", gp)
        guard = agents.get("ktkit:minimal-diff-guard", {})
        check("R7 without an observation the agent file is used and said",
              guard.get("model_source") == "agent-file" and guard.get("model") not in (None, "[not-an-agent]"), guard)
        check("R7 a pipeline skill row says unresolved", agents.get("feat-req-specs", {}).get("model_source") == "unresolved", agents)
        rc, label3 = register(base, repo, "ktkit:escalation-resolver", "02", "junior.find", payload)
        t3 = os.path.join(tmp, "transcripts", "agent-a6.jsonl")
        transcript(t3, label3, [("claude-sonnet-5-5", 2, 0, 3000, 30)])
        hook("stop", stop("a6", t3))
        hook("post", post(label3, "a6"))
        py(COST, "wave", "--base", base, "--wave", "02", "--row", "ktkit:escalation-resolver,,3000,30,2,4")
        res = [r for r in rows(base, "agent") if r["agent"] == "ktkit:escalation-resolver"]
        check("R7 a uniquely observed agent row takes the observed model",
              res and res[-1].get("model") == "claude-sonnet-5-5" and res[-1].get("model_source") == "observed", res)

        # R8
        rc, label4 = register(base, repo, "general-purpose", "05", "senior", payload)
        hook("stop", {"agent_id": "a7", "agent_transcript_path": os.path.join(tmp, "transcripts", "agent-a7.jsonl")})
        t7 = os.path.join(tmp, "transcripts", "agent-a7.jsonl")
        transcript(t7, label4, [])
        hook("stop", {"agent_id": "a7", "agent_transcript_path": t7})
        hook("post", post(label4, "a7", model=None))
        py(COST, "render", "--base", base)
        r7 = [r for r in rows(base, "dispatch") if r.get("cell") == "senior"]
        check("R8 missing model, effort and usage are listed",
              r7 and set(["model", "effort", "no usage in the transcript"]) <= set(r7[0]["missing"])
              and r7[0]["model"] is None and r7[0]["effort"] is None, r7)

        # R9
        md = io.open(os.path.join(base, "cost.md"), encoding="utf-8").read()
        check("R9 cost.md has a per-cell table", "## Per cell" in md and "`junior`" in md, md[:300])
        check("R9 cost.md has a per-profile table", "## Per profile" in md)
        check("R9 and lists the dispatches lacking evidence", "lack part of their evidence" in md)

        # R10
        t0 = time.time()
        for _ in range(5):
            hook("post", post("unlabelled prompt", "zz"))
        per = (time.time() - t0) / 5
        check("R10 the no-op path takes under a second", per < 1.0, per)

        # R11
        manifest = json.load(io.open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"))
        hooks = manifest.get("hooks", {})
        post_cmds = [h["command"] for e in hooks.get("PostToolUse", []) if e.get("matcher") == "Agent|Task" for h in e["hooks"]]
        stop_cmds = [h["command"] for e in hooks.get("SubagentStop", []) for h in e["hooks"]]
        check("R11 PostToolUse(Agent) runs model-record.py post", any("model-record.py\" post" in c for c in post_cmds), post_cmds)
        check("R11 SubagentStop runs model-record.py stop", any("model-record.py\" stop" in c for c in stop_cmds), stop_cmds)
        # R13 / R14 / R15 / R16 / R17 / R18
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import cost_log
        b2 = os.path.join(tmp, "run2")
        rc, la = register(b2, repo, "general-purpose", "05", "junior", payload)
        ta = os.path.join(tmp, "transcripts", "agent-b1.jsonl")
        transcript(ta, la, [("claude-sonnet-5-5", 0, 100000, 0, 10), ("claude-sonnet-5-5", 1, 100000, 0, 10)])
        hook("stop", stop("b1", ta))
        cost_log.ingest(b2)
        check("R13 a stop without its post is not recorded yet", len(rows(b2, "dispatch")) == 0, rows(b2, "dispatch"))
        hook("post", post(la, "b1"))
        cost_log.ingest(b2)
        r13 = rows(b2, "dispatch")
        check("R13 the late post is joined", len(r13) == 1 and r13[0]["model"] == "claude-sonnet-5-5", r13)
        comp = (r13[0].get("usage") or {}).get("components", {}).get("claude-sonnet-5-5", {}) if r13 else {}
        check("R15 exactly 100,000 is the lower tier, 100,001 the upper",
              comp.get("up_to_100k", {}).get("requests") == 1 and comp.get("over_100k", {}).get("requests") == 1, comp)
        rc, lb = register(b2, repo, "general-purpose", "05", "junior", payload)
        for aid in ("c1", "c2"):
            tp = os.path.join(tmp, "transcripts", "agent-%s.jsonl" % aid)
            transcript(tp, lb, [(None, 1, 0, 5000, 5)], ttl=False)
            io.open(tp, "a").write(json.dumps({"type": "assistant", "message": {"id": "m-ttl", "model": "claude-sonnet-5-5",
                "usage": {"input_tokens": 1, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 50000,
                          "cache_creation": {"ephemeral_5m_input_tokens": 40000}, "output_tokens": 1}}}) + "\n")
            hook("stop", stop(aid, tp))
            hook("post", post(lb, aid))
        cost_log.ingest(b2)
        r14 = [r for r in rows(b2, "dispatch") if r.get("key") == lb.split("key=")[1].split()[0]]
        check("R14 a reused label gives one row per agent", sorted(r["agent_id"] for r in r14) == ["c1", "c2"], r14)
        check("R14 each flagged as reused", all(any("reused" in m for m in r["missing"]) for r in r14), r14)
        check("R15 a request with no model is listed", all(any("model absent" in m for m in r["missing"]) for r in r14), r14)
        check("R15 a partial TTL split is listed", all(any("TTL unknown for 15000" in m for m in r["missing"]) for r in r14), r14)
        import threading
        rc, lc = register(b2, repo, "general-purpose", "05", "junior", payload)
        tc = os.path.join(tmp, "transcripts", "agent-d1.jsonl")
        transcript(tc, lc, [("claude-sonnet-5-5", 1, 0, 10, 1)])
        hook("stop", stop("d1", tc))
        hook("post", post(lc, "d1"))
        threads = [threading.Thread(target=cost_log.ingest, args=(b2,)) for _ in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        check("R16 four ingests at once record the dispatch once",
              len([r for r in rows(b2, "dispatch") if r.get("agent_id") == "d1"]) == 1)
        outs = []
        def reg_same():
            outs.append(py(DLOG, "--base", b2, "--agent", "x", "--wave", "05", "--cell", "junior", "--key", "same-key",
                           "--repo", repo, "--payload-file", payload)[0])
        threads = [threading.Thread(target=reg_same) for _ in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        keys = [json.loads(l).get("key") for l in io.open(os.path.join(b2, "dispatch.jsonl"))]
        check("R16 one key registered once under concurrency", keys.count("same-key") == 1 and sorted(outs).count(0) == 1, (keys, outs))
        rc, out, _ = py(DLOG, "--base", b2, "--agent", "x", "--wave", "05", "--cell", "junior", "--key", "with space",
                        "--payload-file", payload)
        check("R17 a key with a space is refused", rc == 2 and "BAD-KEY" in out, out)
        rc, out, _ = py(DLOG, "--base", b2, "--agent", "x", "--wave", "05", "--cell", "junior", "--profile", "3",
                        "--payload-file", payload)
        check("R17 a bad profile is refused", rc == 2 and "BAD-PROFILE" in out, out)
        rc, ld = register(b2, repo, "general-purpose", "05", "junior", payload)
        kd = ld.split("key=")[1].split()[0]
        old_at = "2000-01-01T00:00:00"
        with io.open(os.path.join(b2, "models-seen.jsonl"), "a") as fh:
            fh.write(json.dumps({"event": "post", "key": kd, "cell": "junior", "agent_id": "e1", "status": "completed",
                                 "resolved_model": "claude-sonnet-5-5", "at": old_at}) + "\n")
        cost_log.ingest(b2)
        r18 = [r for r in rows(b2, "dispatch") if r.get("key") == kd]
        check("R18 a terminal post without a stop is recorded after the wait",
              len(r18) == 1 and "no SubagentStop event" in r18[0]["missing"], r18)

        # R19 / R20 / R21
        b3 = os.path.join(tmp, "run3")
        rc, le = register(b3, repo, "general-purpose", "07", "senior", payload)
        ke = le.split("key=")[1].split()[0]
        te = os.path.join(tmp, "transcripts", "agent-f1.jsonl")
        transcript(te, le, [("claude-opus-5-5", 1, 0, 100, 5)], meta={"toolUseId": "toolu_f1"})
        with io.open(os.path.join(b3, "models-seen.jsonl"), "a") as fh:
            fh.write(json.dumps({"event": "stop", "key": ke, "cell": "senior", "agent_id": "f1", "effort": None,
                                 "transcript": te, "at": "2000-01-01T00:00:00"}) + "\n")
        cost_log.ingest(b3)
        first = [r for r in rows(b3, "dispatch") if r.get("key") == ke]
        check("R19 a stop alone is recorded after its wait, model missing", len(first) == 1 and first[0]["model"] is None, first)
        hook("stop", stop("f1", te, effort="high"))
        hook("post", post(le, "f1", model="claude-opus-5-5"))
        cost_log.ingest(b3)
        allr = [r for r in rows(b3, "dispatch") if r.get("key") == ke]
        check("R19 the late post and the richer stop supersede it in a new row",
              len(allr) == 2 and allr[-1]["model"] == "claude-opus-5-5" and allr[-1]["effort"] == "high" and allr[-1].get("supersedes"), allr)
        md = io.open(os.path.join(b3, "cost.md"), encoding="utf-8").read() if os.path.isfile(os.path.join(b3, "cost.md")) else ""
        py(COST, "render", "--base", b3)
        md = io.open(os.path.join(b3, "cost.md"), encoding="utf-8").read()
        check("R19 the page counts the dispatch once", "| `senior` | 1 | 1 |" in md, md[md.find("## Per cell"):md.find("## Per profile")])
        rc, lm = register(b3, repo, "general-purpose", "07", "senior", payload)
        tm = os.path.join(tmp, "transcripts", "agent-g1.jsonl")
        transcript(tm, lm, [("wrong-model", 1, 0, 100, 5)], meta={"toolUseId": "toolu_other"})
        hook("stop", stop("g1", tm))
        hook("post", post(lm, "g1", model="claude-opus-5-5"))
        cost_log.ingest(b3)
        rm = [r for r in rows(b3, "dispatch") if r.get("agent_id") == "g1"]
        check("R20 a transcript of another call gives no usage", rm and rm[-1]["usage"] is None
              and any("toolUseId differs" in m for m in rm[-1]["missing"]), rm)
        rc, lp = register(b3, repo, "general-purpose", "07", "senior", payload)
        py(COST, "wave", "--base", b3, "--wave", "07", "--row", "general-purpose,,10,1,1,1")
        gp = [r for r in rows(b3, "agent") if r["agent"] == "general-purpose"]
        check("R20 a pending dispatch of the agent blocks `observed`", gp and gp[-1]["model_source"] != "observed", gp)
        with io.open(os.path.join(b3, "dispatch.jsonl"), "a") as fh:
            fh.write("[]\n")
        rc, out, err = py(COST, "render", "--base", b3)
        check("R21 a non-object registry row does not stop the batch", rc == 0, (out[-200:], err[-300:]))
        rc, l21 = register(b3, repo, "general-purpose", "07", "senior", payload)
        check("R21 a registration after a non-object row succeeds", rc == 0 and l21, rc)

        # R22 / R23 / R24
        b4 = os.path.join(tmp, "run4")
        rc, lw = register(b4, repo, "general-purpose", "07", "senior", payload)
        kw = lw.split("key=")[1].split()[0]
        tw = os.path.join(tmp, "transcripts", "agent-h1.jsonl")
        transcript(tw, lw, [("fixture-wrong", 42, 0, 0, 1)],
                   meta={"toolUseId": "toolu_elsewhere", "model": "fixture-wrong", "effort": "medium"})
        with io.open(os.path.join(b4, "models-seen.jsonl"), "a") as fh:
            fh.write(json.dumps({"event": "stop", "key": kw, "cell": "senior", "agent_id": "h1", "effort": "medium",
                                 "transcript": tw, "at": "2000-01-01T00:00:00"}) + "\n")
        cost_log.ingest(b4)
        hook("post", post(lw, "h1", model="claude-opus-5-5"))
        cost_log.ingest(b4)
        rw = [r for r in rows(b4, "dispatch") if r.get("key") == kw]
        check("R22 a late post proving the transcript was another call's supersedes a complete row",
              len(rw) == 2 and rw[-1]["model"] == "claude-opus-5-5" and rw[-1]["usage"] is None
              and rw[-1].get("supersedes"), rw)
        rc, la = register(b4, repo, "general-purpose", "07", "senior", payload)
        ka = la.split("key=")[1].split()[0]
        hook("post", post(la, "i1", model="claude-opus-5-5"))
        with io.open(os.path.join(b4, "models-seen.jsonl"), "a") as fh:
            fh.write(json.dumps({"event": "stop", "key": ka, "cell": "senior", "agent_id": "i1", "effort": "high",
                                 "transcript": os.path.join(tmp, "transcripts", "missing.jsonl"),
                                 "at": "2000-01-01T00:00:00"}) + "\n")
        cost_log.ingest(b4)
        ra = [r for r in rows(b4, "dispatch") if r.get("agent_id") == "i1"]
        check("R23 without a transcript the Agent tool's totals are kept apart",
              ra and ra[-1]["usage"] is None and (ra[-1].get("post_usage") or {}).get("total_tokens") == 3, ra)
        b5 = os.path.join(tmp, "run5")
        for aid, model in (("j1", "claude-sonnet-5-5"), ("j2", "claude-opus-5-5")):
            rc, lo = register(b5, repo, "general-purpose", "07", "senior", payload)
            to = os.path.join(tmp, "transcripts", "agent-%s.jsonl" % aid)
            transcript(to, lo, [(model, 1, 0, 0, 1)], meta={"toolUseId": "toolu_" + aid})
            hook("post", post(lo, aid, model=model, requested=("opus", "high")))
            hook("stop", stop(aid, to, effort="high"))
        py(COST, "render", "--base", b5)
        md4 = io.open(os.path.join(b5, "cost.md"), encoding="utf-8").read()
        line = [l for l in md4.splitlines() if l.startswith("| `senior` |")]
        check("R24 the per-cell table shows the registered pair and counts a dispatch off it",
              line and "opus · " in line[0] and line[0].split("|")[8].strip() == "1", line)
        io.open(os.path.join(b5, "execution.yml"), "w").write("T1:\n  gate_fails: 2\n  guard_violations: 1\n")
        rc, out, err = py(COST, "compare", "--base", b4, "--base", b5, "--label", "A", "--label", "B")
        rows_b = [l for l in out.splitlines() if l.startswith("| B | `senior`")]
        check("R25 compare puts two runs side by side, cell by cell", rc == 0 and "| A | `senior`" in out and rows_b, out)
        b6 = os.path.join(tmp, "run6")
        rc, l6 = register(b6, repo, "general-purpose", "07", "senior", payload)
        t6 = os.path.join(tmp, "transcripts", "agent-k1.jsonl")
        transcript(t6, l6, [("claude-opus-5-5", 21, 0, 0, 1)], meta={"toolUseId": "toolu_k1"})
        hook("post", post(l6, "k1", model="claude-opus-5-5"))
        hook("stop", stop("k1", t6))
        cost_log.ingest(b6)
        later = post(l6, "k1", model="claude-sonnet-5-5")
        later["tool_use_id"] = "toolu_later"
        hook("post", later)
        cost_log.ingest(b6)
        r6 = [r for r in rows(b6, "dispatch") if r.get("agent_id") == "k1"]
        check("R26 a second post with another toolUseId supersedes a complete row",
              len(r6) == 2 and r6[-1]["model"] == "claude-sonnet-5-5" and r6[-1]["usage"] is None, r6)
        check("R26 an alias matches its own ids only",
              cost_log.model_matches("claude-opus-5-5", "opus") and not cost_log.model_matches("another-opus-model", "opus"))
        check("R26 a built-in call missing a field its pass line names is counted",
              cost_log.pass_incomplete({"agent_type": "general-purpose", "requested": {"model": "opus", "effort": None}})
              and not cost_log.pass_incomplete({"agent_type": "my-agent", "requested": {}}))

        # R12
        def text(*parts):
            return io.open(os.path.join(ROOT, *parts), encoding="utf-8").read()
        chain = text("skills", "chain", "SKILL.md")
        before = chain[chain.index("### Before every dispatch"):chain.index("### What the ledger lookup saved")]
        check("R12 chain registers every dispatch with --cell", "--cell <cell>" in before and "first line" in before, before[:300])
        check("R12 and the call carries what the `pass:` line says", "`pass: …`" in before)
        check("R12 the self-clarify resolver is labelled", "--cell junior.find" in text("skills", "chain", "references", "self-loop.md"))
        for sk in ("analyze-feat", "rca", "feat-req-specs", "bug-fix-specs"):
            check("R12 %s labels its resolvers inside a chain run" % sk, "--cell junior.find" in text("skills", sk, "SKILL.md"))
        check("R12 spec-recon labels its dispatches", "--cell <cell>" in text("skills", "spec-recon", "SKILL.md"))
        check("R12 docs-review labels its dispatches", "--cell <cell>" in text("skills", "docs-review", "references", "review-team.md"))
        check("R12 analyze-feat labels its explorers", "--cell middle.find" in text("skills", "analyze-feat", "SKILL.md"))
        check("R12 escalation-ladder labels its resolvers in a chain run", "--cell junior.find" in text("skills", "escalation-ladder", "SKILL.md"))
        check("R12 self-decide labels its critic in a chain run", "--cell senior" in text("skills", "self-decide", "SKILL.md"))
        check("R12 the spec gate is labelled", "--cell senior --slot spec-gate" in chain)
        check("R12 the project reviewer is labelled, the default one declared unlabelled",
              "--cell senior --slot reviewer" in chain and "review: unlabelled (superpowers)" in chain)
        for sk in ("feat-req-execute", "bug-fix-execute"):
            check("R12 %s labels its worker under chain" % sk, "--task <id> --attempt <n>" in text("skills", sk, "SKILL.md"))
        check("R12 docs-review records each wave", "cost_log.py\" render --base <dir>/<base>" in
              text("skills", "docs-review", "references", "review-team.md"))
        check("R12 step 05 writes the counters at each result", all(k in chain for k in ("`gate_fails`", "`guard_violations`", "`review_findings`")))
        check("R12 execution.yml carries the three rework counters",
              all(k in text("skills", "chain", "references", "execution.md") for k in ("gate_fails:", "guard_violations:", "review_findings:")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print("%d failure(s)" % len(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
