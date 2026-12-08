#!/usr/bin/env python3
"""Refuse a labelled dispatch whose model, effort or agent is not the one decided.

A skill names a cell; `scripts/models.py` turns it into one model and one
effort; `scripts/agents.py` names the agent for the slot. A dispatch written in
a hurry can still pass something else -- a model typed from memory, an effort
the skill did not ask for, `general-purpose` where the project has an agent. A
rule in the context does not stop that. This hook does, for ktkit's own
dispatches only: the ones whose prompt opens with the label `dispatch_log.py
--cell` printed and whose run directory registered that key for that cell
(`scripts/dispatch_label.py`). An unlabelled dispatch is never touched.

For a labelled dispatch it resolves the cell again, at the moment of the call,
from the same files every other script reads -- so a session still holding the
table from before `/ktkit:config 2` is refused with the new pair. A profile
given to the invocation with `--profile` travels in the registration and wins.

What it checks depends on whose agent runs (references/models.md, R18):

  ktkit's agents and the built-ins   `model` and `effort`, when passed, must be the cell's pair
  a project, user or other plugin's  `model` must not be passed at all -- it is the owner's choice;
  agent                              `effort` must be the cell's, and only when the agent's file
                                     declares none; when it declares one, passing any is refused
  the agent                          when the registration names the agent (`--agent-type`) or
                                     `agents.py resolve --record --key` recorded one for this
                                     dispatch, `subagent_type` must be that agent

Under orchestrate `share` (8.2.0) there is no cell pair: an effort, when passed, must be the session's
(`effort.level` of the payload); a ktkit agent whose file declares a `model:` must be passed a model (the
session's alias -- not compared, the transcript can lag a model switch, T15), one whose file declares an
`effort:` the session's effort; an owner's agent still gets neither a model nor, when its file decides it,
an effort (R18). A registration made under another mode is refused. Under `off` nothing is checked.

The first notch denies only what is present and wrong. The second notch also
refuses a missing field the agent's tier must carry. It is on for every
registration `dispatch_log.py --cell` writes (`"require": true`), because every
labelled dispatch -- the step-05 worker on its level's cell included -- carries
what its `pass:` line says; `KTKIT_GATE_REQUIRE=1` turns it on for a
registration an older run wrote without it. A field counts as passed when its
key is present, whatever its value. One dispatch is never asked for a field:
the one `superpowers:requesting-code-review` composes itself, registered under
that name on the `reviewer` slot, which no skill instruction can reach. An
agent of another owner that the run's `agents.json` does not describe gets
neither field. A registration whose profile is no longer the one in force is
refused with the instruction to register again, so the dispatch is measured on
the profile it runs on. A resumed agent (`resume`, no `subagent_type`) is left
alone.

Fail-open on everything it cannot read -- a switch file that is there but
unreadable included; fail-closed only on a mismatch it has measured. Contract: stdout carries `{"hookSpecificOutput": {"hookEventName":
"PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": ...}}`
when it refuses, and nothing otherwise.

Usage (from plugin.json):  model-gate.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

MAX_PAYLOAD = 8 * 1024 * 1024
REVIEW = "superpowers:requesting-code-review"


def deny(reason):
    json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                      "permissionDecisionReason": reason}}, sys.stdout)
    sys.stdout.write("\n")


def pair_text(want, cell):
    return "`%s` · `%s` (cell `%s`, profile %d, source %s)" % (want["model"], want["effort"], cell,
                                                              want["profile"], want.get("profile_source") or "flag")


def field(ti, name):
    """(present, value): a field counts as passed when its key is there, whatever its value."""
    return name in ti, ti.get(name)


def check(payload):
    """The reason to refuse this call, or None to let it through."""
    import dispatch_label
    import models
    ti = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    lab = dispatch_label.label_of(ti.get("prompt"))
    if not lab:
        return None
    cell, key, run = lab
    reg = dispatch_label.registration(run, key, cell)
    if not reg:
        return None
    if ti.get("resume") and not ti.get("subagent_type"):
        return None                     # a resumed agent keeps what it started with; nothing here to check
    agent = ti.get("subagent_type") or "general-purpose"
    reg_data = reg.get("data") if isinstance(reg.get("data"), str) else None
    try:
        if models.Context(reg.get("repo") or os.path.dirname(run), None, reg_data).orchestrate == "off":
            return None                 # orchestrate off: a plain session, nothing is checked (ĐA-10)
    except Exception:                   # noqa: BLE001 -- unreadable: the checks below fail open on their own
        pass

    expected = None
    rec = dispatch_label.resolved_agent(run, key)
    if rec:
        expected = rec.get("agent")
    elif reg.get("agent_type"):
        expected = reg.get("agent_type")
    # The R2 reviewer superpowers composes itself, registered as such on the reviewer slot, is the one
    # dispatch no skill instruction reaches: it runs as `general-purpose` and is never asked for fields.
    composed_elsewhere = expected == REVIEW and reg.get("slot") == "reviewer" and agent == "general-purpose"
    if expected and expected != agent and not composed_elsewhere:
        return ("ktkit gate: dispatch %s was resolved to agent `%s`, not `%s`. Dispatch `%s` (agents.py resolve "
                "decided it; `--choose` or `pick` changes it)." % (key, expected, agent, expected))
    if composed_elsewhere:
        return None

    flagged = reg.get("profile_source") == "flag"
    data = reg.get("data") if isinstance(reg.get("data"), str) else None
    if data and not dispatch_label.real_dir(data):
        return None                     # the switch it was registered against is gone: nothing to compare with
    ctx = models.Context(reg.get("repo") or os.path.dirname(run), reg.get("profile") if flagged else None, data)
    if ctx.mode_unverified:
        return None                     # the mode itself is a guess: a source that could set it is unreadable
    want = ctx.effective(cell)
    session = want["model"] == models.SESSION
    if ctx.unverified and not flagged and not session:
        return None                     # the switch is there but unreadable: the pair is a guess, not a measurement
    if reg.get("orchestrate") and reg["orchestrate"] != ctx.orchestrate:
        return ("ktkit gate: dispatch %s was registered under orchestrate %s; orchestrate is now %s (source %s). "
                "Register it again with `dispatch_log.py --cell %s` under a new --key (e.g. %s-r2) and send the new "
                "label with what its `pass:` line says." % (key, reg["orchestrate"], ctx.orchestrate,
                                                             ctx.orchestrate_source, cell, key))
    if not session and not flagged and reg.get("profile") is not None and reg.get("profile") != want["profile"]:
        return ("ktkit gate: dispatch %s was registered on profile %s; the profile in force is now %d (source %s). "
                "Register it again with `dispatch_log.py --cell %s` and send the new label with what its `pass:` "
                "line says, so the dispatch is measured on the profile it runs on."
                % (key, reg.get("profile"), want["profile"], want.get("profile_source"), cell))
    conf = reg.get("configured") if isinstance(reg.get("configured"), dict) else {}
    if conf and (conf.get("model"), conf.get("effort")) != (want["model"], want["effort"]):
        return ("ktkit gate: dispatch %s was registered with `%s` · `%s`; the cell's pair is now %s. Register it "
                "again with `dispatch_log.py --cell %s` under a new --key (e.g. %s-r2) and send the new label with "
                "what its `pass:` line says, so the dispatch is measured on the pair it runs on."
                % (key, conf.get("model"), conf.get("effort"),
                   "the session's" if session else pair_text(want, cell), cell, key))
    tier, declared = dispatch_label.agent_tier(run, agent)
    has_m, model = field(ti, "model")
    has_e, effort = field(ti, "effort")
    if session:
        return check_session(payload, ctx, key, agent, tier, declared, has_m, model, has_e, effort)
    require = os.environ.get("KTKIT_GATE_REQUIRE") == "1" or reg.get("require") is True
    pair = pair_text(want, cell)
    if tier in ("ktkit", "builtin"):
        if has_m and model != want["model"]:
            return "ktkit gate: dispatch %s passes model `%s`; the cell's pair is %s. Pass model `%s`." % (
                key, model, pair, want["model"])
        if has_e and effort != want["effort"]:
            return "ktkit gate: dispatch %s passes effort `%s`; the cell's pair is %s. Pass effort `%s`." % (
                key, effort, pair, want["effort"])
        if require and (not has_m or not has_e):
            return "ktkit gate: dispatch %s must pass model and effort of its cell: %s." % (key, pair)
        return None
    if has_m:
        return ("ktkit gate: dispatch %s passes model `%s` to `%s`, an agent its owner configured -- do not pass a "
                "model to it (R18)." % (key, model, agent))
    if declared == "unknown":
        if has_e:
            return ("ktkit gate: dispatch %s passes an effort to `%s`, which this run's agents.json does not "
                    "describe -- whether it declares one is unknown, so pass none (R18)." % (key, agent))
        return None
    if declared is not None:
        if has_e:
            return ("ktkit gate: `%s` declares `effort: %s` in its own file -- do not pass an effort to it (R18)."
                    % (agent, declared))
        return None
    if has_e and effort != want["effort"]:
        return "ktkit gate: dispatch %s passes effort `%s` to `%s`; the cell's effort is `%s` (%s)." % (
            key, effort, agent, want["effort"], pair)
    if require and not has_e:
        return "ktkit gate: dispatch %s must pass effort `%s` to `%s`, which declares none." % (
            key, want["effort"], agent)
    return None


def check_session(payload, ctx, key, agent, tier, declared, has_m, model, has_e, effort):
    """orchestrate share (8.2.0): the dispatch runs on the session's model and effort.

    The session's effort is the payload's `effort.level` (T01). The session's model is never compared: the
    newest assistant entry of the transcript can still name the model before a switch, and a nested caller's
    model is not the main session's (T15) -- it is only used to name the alias in a message, and what really
    ran is recorded by `model-record.py`. A ktkit agent whose file declares a model must be passed one (any
    alias), unless the session runs a model no alias names; one whose file declares an effort must be passed
    the caller's.
    """
    if ctx.orchestrate != "share":
        return None
    import dispatch_label
    caller = payload.get("effort").get("level") if isinstance(payload.get("effort"), dict) else None
    if tier == "owner":
        if has_m:
            return ("ktkit gate: dispatch %s passes model `%s` to `%s`, an agent its owner configured -- do not "
                    "pass a model to it (R18)." % (key, model, agent))
        if has_e and declared is not None:
            return ("ktkit gate: dispatch %s passes an effort to `%s`, whose owner %s -- pass none (R18)."
                    % (key, agent, "decides it in its file" if declared != "unknown" else
                       "this run's agents.json does not describe"))
        if has_e and caller and effort != caller:
            return ("ktkit gate: dispatch %s passes effort `%s`; under orchestrate share it runs on the session's "
                    "effort (`%s`). Pass no effort." % (key, effort, caller))
        return None
    own = dispatch_label.ktkit_agent_model(agent) if tier == "ktkit" else None
    own_effort = dispatch_label.ktkit_agent_effort(agent) if tier == "ktkit" else None
    if has_e and caller and effort != caller:
        return ("ktkit gate: dispatch %s passes effort `%s`; under orchestrate share it runs on the session's "
                "effort (`%s`). %s" % (key, effort, caller, "Pass effort `%s`." % caller if own_effort
                                       else "Pass no effort."))
    if own_effort and caller and not has_e:
        return ("ktkit gate: dispatch %s must pass effort `%s` to `%s`: its file declares `effort: %s`, and under "
                "orchestrate share it runs on the session's effort." % (key, caller, agent, own_effort))
    if own and not has_m:
        seen = dispatch_label.session_model(payload.get("transcript_path"))
        if seen and not dispatch_label.alias_of(seen):
            return None                 # the session runs a model no alias names: nothing to pass (ĐA-10 §5.3)
        return ("ktkit gate: dispatch %s must pass the alias of the model you run on (%s) to `%s`: its file declares "
                "`model: %s`, and under orchestrate share it runs on the session's model."
                % (key, dispatch_label.alias_of(seen) or "opus, sonnet, haiku or fable", agent, own))
    return None


def main():
    try:
        import dispatch_label
        payload = json.loads(dispatch_label.read_stdin(MAX_PAYLOAD) or "{}")
        if not isinstance(payload, dict) or payload.get("tool_name") not in ("Agent", "Task"):
            return 0
        reason = check(payload)
        if reason:
            deny(reason)
    except Exception:                                          # noqa: BLE001
        # Anything this hook cannot read lets the call through.
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
