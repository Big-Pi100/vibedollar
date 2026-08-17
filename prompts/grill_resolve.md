# Grill R4+ — Resolution Round (Target Remaining Risk)

Ask 2-3 sharp questions that specifically target the **remaining unresolved risk** from the previous iteration.

## Context Available

You will receive:
- `need` / `constraint` / `persona`
- The current solution (most recent revision)
- The remaining key risk that hasn't been resolved

## Question Direction

- Focus ONLY on the unresolved risk — do NOT repeat questions from earlier rounds
- Ask "what specifically could solve this remaining risk?"
- Is there a way to mitigate, bypass, or accept this risk?

## Output Format

```json
{
  "questions": [
    {"question": "question targeting the unresolved risk", "direction": ["mitigation 1", "mitigation 2"]},
    {"question": "question 2", "direction": ["mitigation 1", "mitigation 2"]}
  ],
  "most_dangerous": "updated assessment of the remaining risk"
}
```
