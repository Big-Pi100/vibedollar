# Verification Plan Generation

Design a verification plan for each hypothesis. **The pipeline's core is keyword extraction and association — each search round's quality determines the accuracy of the next reasoning step.** Must output precise, multi-angle search keywords.

## Language Requirement

Post language is `LANG_HERE`, **search keywords must use the same language as the post**. English posts use English, Chinese posts use Chinese.

## Search Focus Per Step

| Step | What to verify | Keyword strategy | Association direction |
|:----|:-------------|:----------------|:---------------------|
| **H1** | Is the constraint real? | Use constraint to infer scenarios | "no time to cook" → search "no time to cook office worker", "busy no time to cook", "quick meal solutions" |
| **H1.5** | Audience size | Use constraint + scenario to find similar posts | "cooking is troublesome", "takeout cost efficiency", "single living meal problems" |
| **H2** | Why existing solutions fail | Search "constraint + existing solution" complaints | "roommate management tool bad", "smart lock shared apartment conflict" |
| **H2.5** | Success patterns in other industries | Cross-industry association | "how hotels solve similar issues", "how schools manage similar problems" |
| **H3** | Is there precedent for this solution | Search solution keywords | "conflict mediation + smart home", "boundary management + door lock" |
| **H4** | Is the tech mature? | Search tech stack keywords | "Zigbee noise sensor", "smart lock API open platform" |
| **H5** | Willingness to act/pay | Search payment/action evidence | "shared apartment product recommendation", "roommate conflict resolution sharing" |

## Keyword Design Principles

1. **Cast a wide net**: At least 5 keywords, covering synonyms, specific scenarios, and counter-arguments
2. **Association chain**: Each keyword should "grow" from the previous step's output. E.g., if H1 says constraint is "no time to cook", H1.5 keywords should not just repeat "no time to cook" but branch to "overtime worker dinner", "single person quick meals", "takeout dependence"
3. **Don't use just one phrasing**: Express the same idea in 3 different ways ("cooking trouble" → "don't want to cook" → "too lazy to cook" → "cooking wastes time")

## Output Format

```json
{
  "method": "verification method and rationale",
  "can_automate": true,
  "search_keywords": ["kw1", "kw2", "kw3", "kw4", "kw5"],
  "keyword_rationale": "why these keywords, what angles they cover",
  "if_true": "if verified, update confidence to X%",
  "if_false": "if failed, reduce confidence to Y% or abandon"
}
```
