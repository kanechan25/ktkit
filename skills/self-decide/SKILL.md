---
name: self-decide
description: "Use the moment you are about to ask the user to confirm, approve or choose — 'should I proceed?', 'confirm?', 'A or B?', a plan or gate waiting on a yes, or a legacy `confirm with me` marker in an old spec, plan or skill body. You already hold a proposal, or you would not be asking. Instead of asking: gather evidence, attack your own proposal against its strongest alternative, rule, record the ruling with a falsifier, and carry on. Never blocks on the user."
argument-hint: "<the decision you were about to ask about> — normally fires by itself"
---

# self-decide — rule instead of asking

A question of the form *"confirm?"* is a decision handed back. If you were about to ask it, you already have a proposal: the work is to test that proposal hard enough that you would stake the result on it, then act. The user reads the ruling afterwards; they do not wait on it.

The opposite failure is worse: deciding quietly and presenting it as settled. Every ruling here is **written down**, with what would prove it wrong.

## Trigger

- You are about to write "should I…", "do you want me to…", "confirm", "approve", "which option".
- A plan, a skill step or a workflow says to stop and wait for approval before a step.
- The literal phrase `confirm with me` appears in an old spec, plan or skill body. It no longer gates anything: treat the step it annotates as a decision for this skill.

Unknown *facts* go to `/ktkit:escalation-ladder` first — this skill is for the decision the facts feed. The ladder decides how to search; this skill decides how to rule.

## The loop (every step, in order)

1. **State the proposal.** One line: what you would have asked the user to approve, exactly — the command, the file, the option. No proposal ⇒ you have an unknown, not a decision: go to the ladder.
2. **State the stakes.** Reversible or not, inside the workspace or not, who else it touches, what it costs if wrong. This decides how high the evidence bar is (see *The bar*).
3. **Gather evidence, not opinions.** The repository, its history, the spec, a prior run, official docs — through resolver subagents per the ladder's T1–T3. ⛔ Memory is not evidence.
4. **Attack it.** Write the strongest case *against* the proposal, and at least one real alternative argued at its best — not a strawman you can knock over. For each side: the evidence that favours it.
5. **Debate on evidence.** Weigh proposal against alternative by evidence, cost-if-wrong asymmetry and reversibility — in that order. Rhetoric with no citation counts for nothing. When the stakes are high, dispatch one independent critic subagent with the question, both options and the evidence paths — ⛔ never your preference — and take its objections seriously. The critic is the agent `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/agents.py" resolve --slot critic --repo <root> --record --key <ruling id>` prints (`--base <chain-dir>` inside a chain run): a read-only critic role of the project or the user when one fits, `general-purpose` otherwise. Exit 3 lists equal candidates with their descriptions — choose one and rerun with `--choose <agent>` so the choice is recorded against the same key. Inside a chain run, register the critic before dispatching it, under the same key the agent was recorded with — `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dispatch_log.py" --base <chain-dir> --key <ruling id> --agent <name> --agent-type <the critic you dispatch> --wave <phase> --cell senior --repo <root> --data "${CLAUDE_PLUGIN_DATA}" --task <ruling id> --attempt 1 --slot critic [--profile <the run's>] --payload-file <prompt file>` — and make the `ktkit-cell:` line it prints the first line of the critic's prompt; the call carries what its `pass:` line says. With the engine mode `codex` or `auto`, and only in the lead of a run — never inside a chain phase subagent, which does not route — a ruling that is hard to reverse first goes through `route.py plan` as an A22 critic task (`variant: critic`, `irreversible: yes`; references/models.md, "The cross layer"): a `codex` line runs the critic on Codex under the `ktkit-critic` contract, given the same three things and never your preference; any other line, the Claude critic above. Outside a chain run, `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/models.py" resolve --cell senior --agent-type <the critic you dispatch> --repo <root> --data "${CLAUDE_PLUGIN_DATA}"` prints the same `pass:` line — for a project's or the user's critic add `--declared-effort <the effort agents.py resolve --json reports, or none>`.
6. **Rule.** Pick one. Record it where the calling workflow writes its artifact (step file, manifest, ledger, spec), or in your final report when there is no artifact:

   ```
   Ruling: <what you decided> — <evidence, path:line> — <alternative rejected and why> — <cost if wrong> — wrong if: <falsifier>
   ```

   ⛔ No falsifier ⇒ not a ruling but a preference. Go back to step 3.
7. **Act.** Prefer the reversible form of the action: back up, dry-run, commit before, change one file before twelve.

## The bar

| Stakes | Bar before acting |
| ------ | ----------------- |
| Reversible, inside the workspace | More evidence for than against. Act. |
| Hard to reverse, or touches shared state (a shared branch, a published artifact, a database) | Decisive evidence **and** the reversible variant first (backup, dry-run, draft). Act. |
| Irreversible, destructive, or security-sensitive, with no reversible variant | Decisive evidence. Without it, **do not run that one step**: record `Ruling: not executed — <why> — <what would unlock it>`, finish everything else, and put it at the top of the final report. ⛔ Still no question mid-run. |

The harness permission prompts and the repository's own hooks are not ktkit gates and this skill does not override them. A denied tool call is a fact to rule on, not a reason to ask.

## Report

The final message lists the rulings taken — decision, one-line reason, falsifier — so the user can overturn any of them. A ruling the user overturns is rework, visible and undoable; a session parked on a question costs their whole day.

## Never

- Ask "confirm?", "should I proceed?", "A or B?" and wait.
- Present options without picking one.
- Rule without evidence, or without a falsifier.
- Argue against a strawman so the proposal wins by default.
- Give the critic subagent your conclusion.
- Present a ruling as established fact, with nothing recorded.
- Run an irreversible step on evidence that is merely "more for than against".
