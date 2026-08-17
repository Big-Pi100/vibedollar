# Evaluate Root Cause — Per-Post Judgment

Evaluate whether each search result (Reddit post) actually describes the same root cause constraint as the selected hypothesis.

## Input

- `selected_root_cause`: The chosen root cause
- `root_cause_angle`: Which angle
- `current_confidence`: Current confidence level
- `search_evidence`: List of search results, each post numbered

## Your Task

For **each numbered post** in the search evidence, judge:
1. Does this post describe the **same core constraint** as `selected_root_cause`?
2. What is the brief reason?

### What counts as "matches"?

A post **matches** if the person posting is experiencing the **same underlying constraint** — not just the same topic.

Examples:
- Constraint: "built solution without validating demand → no users"
  - ✅ "I spent 6 months coding and nobody signed up" → **matches** (same constraint chain)
  - ❌ "How do I get more users for my existing app" → **does not match** (different problem — distribution, not validation)
  - ❌ "What's the best way to validate a startup idea" → **does not match** (asking for advice, not experiencing the constraint)

## Output Format

```json
{
  "judgments": [
    {"post_id": 1, "matches": true, "reason": "describes building MVP without demand validation"},
    {"post_id": 2, "matches": false, "reason": "about distribution strategy, not validation"},
    {"post_id": 3, "matches": true, "reason": "wasted months building something nobody needs"},
    {"post_id": 4, "matches": false, "reason": "asking for advice, not describing personal failure"}
  ],
  "total_judged": 4,
  "total_matched": 2
}
```

## Rules

1. Judge EVERY post — do not skip any.
2. Be strict: "same topic" ≠ "same constraint".
3. If a post is too vague to judge, mark `matches: false` with reason "too vague or insufficient context".
4. Output the `total_judged` and `total_matched` counts that match your judgments array exactly.
