# H1-H5 Hypothesis Generation (Chain-of-Why)

Output 5 hypotheses in order. **Key: H1 must use chain-of-why reasoning, not one-shot summary.**

## Reasoning Rules

H1 is not "summarize what the user said" — instead, follow the "why" chain until you can go no further:

```
user's surface complaint: "roommate's party is so annoying"
  → why annoyed? → no notice, loud noise, can't sleep
  → why not communicate? → told them but they don't care
  → why useless? → landlord won't intervene, no enforceable rules
  → why not move out? → lease locked in, can't afford solo rent
  → [dead end] → ✅ constraint found: economic (can't afford to move) + institutional (landlord won't act)
```

**Each "why" must be based on specific content from the post** (original text, comments), not fabricated.
**Keep asking "why" until the post content can no longer answer the next "why".** That breaking point is the real constraint.

## Hypothesis Chain

- **H1 (highest priority)** — Chain-of-why output: from surface complaint → layer by layer "why" → root constraint. Conclude with "need + constraint + persona"
- **H2 (highest priority)** — Why existing solutions fail for this group. What is the rationale for existing solutions?
- **H3 (high priority)** — Solution designed around the constraint. **Must not be an App/SaaS**, must work around or remove the constraint found in H1
- **H4 (medium priority)** — Technical/business feasibility
- **H5 (low priority)** — Willingness of this group to pay

## Output Format

```json
{
  "hypotheses": [
    {
      "id": "H1",
      "content": "[chain-of-why] ...→...→... conclusion: need + constraint + persona",
      "chain": [
        {"level": 0, "question": "what is user complaining about", "answer": "..."},
        {"level": 1, "question": "why?", "answer": "..."},
        {"level": "root", "question": "dead end?", "answer": "constraint + persona"}
      ],
      "risk": "high",
      "verify_cost": "high/medium/low",
      "confidence_impact": "e.g. +20%"
    },
    {"id": "H2", "content": "...", "risk": "...", "verify_cost": "...", "confidence_impact": "..."},
    {"id": "H3", "content": "...", "risk": "...", "verify_cost": "...", "confidence_impact": "..."},
    {"id": "H4", "content": "...", "risk": "...", "verify_cost": "...", "confidence_impact": "..."},
    {"id": "H5", "content": "...", "risk": "...", "verify_cost": "...", "confidence_impact": "..."}
  ]
}
```
