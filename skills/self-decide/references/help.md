<!-- group: Decide | order: 71 -->
# ktkit:self-decide — rule on a decision instead of asking you to confirm it

Not a skill you usually invoke. It fires whenever the work is about to ask *"confirm?"*, *"should I proceed?"* or *"A or B?"* — and whenever an old spec or plan still carries the phrase `confirm with me`. If the question was about to be asked, a proposal already exists; the skill tests it and acts.

Active for every session while this plugin is installed, via its SessionStart hook.

## The loop

```
1 proposal   what would have been asked, exactly
2 stakes     reversible? inside the workspace? cost if wrong?
3 evidence   repository, history, spec, docs — never memory
4 attack     strongest case against + one real alternative at its best
5 debate     evidence > cost asymmetry > reversibility; an independent critic when stakes are high
6 rule       Ruling: <decision> — <evidence> — <rejected> — <cost> — wrong if: <falsifier>
7 act        reversible form first: backup, dry-run, draft
```

## The bar

| Stakes | Before acting |
| ------ | ------------- |
| Reversible, in the workspace | more evidence for than against |
| Hard to reverse, shared state | decisive evidence, reversible variant first |
| Irreversible, no reversible variant | decisive evidence — otherwise that one step is not run, recorded, and reported first |

Nothing waits on you mid-run. The final report lists every ruling with its falsifier, so any of them can be overturned.

## Do not

| Anti-pattern | Why |
| ------------ | --- |
| A ruling with no falsifier | That is a preference, not a decision. |
| A strawman alternative | The proposal wins by default and nothing was tested. |
| Giving the critic your conclusion | It confirms your blind spot instead of testing it. |

## See also

`/ktkit:help escalation-ladder` — resolving the unknown facts a ruling stands on.
