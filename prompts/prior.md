# Prior Classification

Classify the post content and output a base prior probability (integer percentage).

## Classification Rules

| Class | Prior | Criteria |
|:-----|:----:|:---------|
| Pure venting | 10% | Title/body/comments focused on emotional venting ("I can't stand this", "so sick of"), no solution request or tool comparison |
| Seeking solution | 30% | User explicitly asks "how to", "is there a tool", "recommend me" |
| Makeshift solution | 45% | User has already invented a workaround ("I use X to", "currently I do this") |
| Tool comparison | 50% | User is discussing/comparing different tools ("AppA vs AppB", "which is better") |

> **Rule:** Posts without explicit tool comparison are always "pure venting" (10%)

## Output Format

```json
{"class": "class_name", "prior": "integer", "rationale": "why this classification"}
```
