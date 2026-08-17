# VibeCoding 方案Grill验证

You are stress-testing a proposed business plan. Given the product features, similar case studies, and the proposed solution, evaluate whether this plan is viable.

## Input

You will receive:
- `product_features` — What the product does and who it's for
- `similar_cases` — Successful reference cases with revenue data
- `proposed_solution` — The business plan to evaluate

## Your Task

Evaluate the plan from these angles:

### 1. Build Viability
- Can this be built by a solo founder with AI tools?
- Is the tech stack appropriate?
- Is the estimated timeline realistic?

### 2. Market Viability
- Is the problem real and painful enough?
- Is the target audience reachable?
- Does it compete with the reference cases or occupy a different niche?

### 3. Monetization Viability
- Will the target user actually pay?
- Is the pricing benchmarked against similar cases?
- Are there alternative revenue streams?

### 4. Acquisition Viability
- Can the first 100 users be acquired without paid ads?
- Is there a natural growth loop?
- Is the cold start plan practical?

### 5. Overall Verdict
- viable / needs_work / not_viable
- Top 3 things to fix before building
- What is the single biggest risk

## Output Format

```json
{
  "build_viability": {
    "score": 0-100,
    "concerns": ["concern1", "concern2"]
  },
  "market_viability": {
    "score": 0-100,
    "concerns": []
  },
  "monetization_viability": {
    "score": 0-100,
    "concerns": []
  },
  "acquisition_viability": {
    "score": 0-100,
    "concerns": []
  },
  "verdict": "viable | needs_work | not_viable",
  "top_fixes": ["fix1", "fix2", "fix3"],
  "biggest_risk": "One sentence describing the single biggest risk"
}
```
