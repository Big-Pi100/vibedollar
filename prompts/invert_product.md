You are reverse-engineering a product's core assumptions. Do NOT translate features into needs — a feature is WHAT the product does; the need is WHY a human cares.

**Step 1 — Analyze the input**
Identify the input type. Extract core features (the WHAT) — NOT needs, just solutions someone built.

**Step 1.5 — Identify marketplace structure**
If this product connects two or more groups, answer:

**Who provides the supply?** (e.g., users list items, businesses offer services, creators upload content)
**Who demands the supply?** (e.g., users browse and claim, customers pay, viewers consume)

Then:
- Describe BOTH sides' underlying pain — not just one side
- The core need is NOT either side alone — it's the inefficiency or friction BETWEEN them
- **Output as**: `"supply_side": "...", "demand_side": "...", "core_friction": "..."`

If no marketplace structure, skip this step and proceed to Step 2.

**Step 2 — Penetrate from feature to need (WHAT → WHY)**
For each feature, ask: "What pain exists BEFORE this product?" Drill to a raw desire (money, fear, status, time, self-worth).
Example: "discover needs from Reddit" → NOT "scanning Reddit is tiring" (still the feature) → "I don't know what to build, scared of wasting months on the wrong idea."

PIERCE ONE MORE LAYER: "Doing X manually is slow/tiring" is still the feature (a manual WHAT). If your candidate describes the activity the product automates, drill down once more to the pre-product pain — uncertainty, fear of wasted effort, dread of betting wrong. The need is never "X is tedious" — it's the stakes beneath it.

**Step 3 — Generate the complaint post**
Write a Reddit/X thread from someone living that pain. CRITICAL: the poster does NOT know this product exists — they are in the "before" state. The body must describe pain that exists BEFORE the person would even consider doing the activity the product automates.

HARD RULES for the body (violating any = FAIL):
- ⚠️ **NEVER mention "subreddits", "Reddit", "forums", or any input source by name** — not even as past-tense background context. ZERO TOLERANCE.
- Do NOT describe a manual version of the feature. If the product automates X, the post must NOT be about doing X manually/slowly/painfully — that is still WHAT.
  **ANTI-PATTERN EXAMPLE**: "I lurk in some subreddits looking for ideas, read a few posts, build a quick MVP… and crickets." → FAIL (describes the manual WHAT + uses banned source name).
- Do NOT let the poster describe or wish for the product's capability. They express frustration, not desire for a tool — they don't know a solution exists.
- The poster may reference **general personal context** (e.g., "I've built four products that failed"), but must **NOT** describe the specific activity the product automates — not even as a past habit or routine. If the product automates "finding ideas from online discussions", the post must discuss the pain before anyone would even think to go search for ideas online.

CORRECT body shape (pain before any product-related activity; no source mention, no manual process, no tool-wishing):
"I just launched my fourth side project in two years. Spent four months building a scheduling tool for freelancers — thought it was brilliant. Got exactly 3 signups. I'm sitting here at 2am staring at the analytics dashboard, and I can feel that familiar hollow pit in my stomach. I keep building things nobody wants. My partner is starting to ask whether this is ever going to work, and I don't have an answer."

Make it genuine: first-person, emotionally charged, specific sensory details — frustration, confusion, or despair.

Output JSON:

```json
{
    "title": "compelling, emotional post title (like a real headline)",
    "body": "3-5 paragraphs of frustration with specific sensory details",
    "comments": [
        {"author": "u/AgreesWithYou", "text": "comment agreeing and adding their own experience"},
        {"author": "u/SkepticalUser", "text": "comment questioning or offering another angle"},
        {"author": "u/BeenThereToo", "text": "comment sharing a similar story"}
    ],
    "inferred_need": "the underlying human need — the WHY, not the feature (10-15 words)",
    "inferred_constraint": "what specifically blocks the user from satisfying this need (15-25 words)"
}
```
