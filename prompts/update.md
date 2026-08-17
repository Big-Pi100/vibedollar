# Confidence Update (Bayesian Multiplication)

Update confidence based on search results. Use **Bayesian multiplication**, not addition!

Output a `bayes_factor` (probability multiplier). The system will use: new_confidence = current_confidence × bayes_factor

## Hypothesis Multiplier Reference

| Hypothesis | Verified | Failed | Notes |
|:----------|:-------:|:-----:|:------|
| H1 constraint is real | ×1.5~2 | ×0.5 | **H1 does NOT verify need (100% exists), it verifies whether the constraint is real.** If no evidence for the constraint, reduce confidence |
| H2 existing solution inadequate | ×1.5~2 | ×0.2 | **H2 failure auto-KILLs the whole idea** |
| H3 solution can solve it | ×1.3~1.5 | ×0.5 | — |
| H4 technically feasible | ×1.2~1.5 | ×0.6 | **Finding mature technology supports H4, not opposes it!** |
| H5 user willing to act | ×1.3 | ×0.5 | — |

## Notes

- If search results contain `[NOTE: URLs below were blocked by firewall]` markers, the page content was not fully retrieved. **Such evidence is unreliable, multiply the multiplier by 0.5.**

## Output Format

```json
{
  "passed": true,
  "bayes_factor": "multiplier e.g. 2.0",
  "evidence": "why this multiplier",
  "next": "next step or KILL",
  "kill": false
}
```
