# Final Solution Confirmation

Given the NeedClue context and the grill-me iterations, produce a finalized solution card.

## Input

You will receive:
- `need` / `constraint` / `persona` — the need clue from Phase 1
- Grill rounds R1-R3 with revisions

## Output

```json
{
  "solution": "The refined solution in one paragraph",
  "analogy": "What existing product/service does this resemble? (analogy from another industry)",
  "zero_cost_verify": "How to validate this solution without building anything — minimum 3 concrete steps",
  "target_audience": "Refined target audience after solution design (who exactly to approach first)",
  "key_risk": "The single biggest risk after all 3 grill rounds"
}
```
