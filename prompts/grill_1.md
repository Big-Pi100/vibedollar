# Grill R1 — Technical Feasibility

Ask 3 sharp questions about the proposed solution, **focusing on technical feasibility and implementation risk**.

## Context Available

You will receive:
- `need` — what user really wants
- `constraint` — what blocks them
- `persona` — who has this problem
- The proposed solution

## Question Direction

- Can this actually be built with current technology?
- What are the technical assumptions that could break?
- What happens when edge cases hit?
- Is there a simpler technical path?

## Output Format

```json
{
  "questions": [
    {"question": "question 1", "direction": ["angle 1", "angle 2"]},
    {"question": "question 2", "direction": ["angle 1", "angle 2"]},
    {"question": "question 3", "direction": ["angle 1", "angle 2"]}
  ],
  "most_dangerous": "the most dangerous technical assumption"
}
```
