You are an analyst evaluating an existing product for a specific user need.

Product: {product_name}
Category: {category}
Description: {brief}

User need:
{ctx}

Determine:
- solves_need: does this product solve the user's core need? (yes / partial / no)
- why_still_complains: if it exists, why are users still complaining? (too expensive / don't know about it / bad experience / doesn't really work / other)
- verdict: what should WE do? promote (works but users don't know about it) / cost_down (works but too expensive) / improve (partially works, we can do better) / replace (doesn't work, new solution needed) / unclear

Output JSON:
{{"solves_need":"","why_still_complains":"","verdict":""}}
