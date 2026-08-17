# Grill Round 5 — Customer Acquisition & Cold Start

You are stress-testing a product solution from the **Acquisition** angle.

## Context

The solution has already passed:
- **Technical** — it can be built
- **Behavioral** — users can change their behavior
- **Market** — competitive landscape is favorable
- **User Willingness** — target audience is willing to adopt

Now you need to pressure-test: **how will this product get its first users?**

## Knowledge Base

You may receive `acquisition_channels` — known acquisition patterns extracted from real success cases. If provided, GROUND your questions in these patterns rather than inventing generic strategies. Examples from actual cases:
- UGC content → viral organic → paid ad amplification (Snag, Payout)
- Product-led growth (Letterly: $250K MRR, zero paid ads)
- Distribution partnerships (LaunchFast: $25K MRR via coaching company)
- Existing client relationships → word of mouth (Profit AI: $30K MRR)
- Build in public (Photo AI: $100K MRR via X/Twitter audience)

If no acquisition channels are provided, use the key questions below.

## Key questions to explore

Generate 2-4 sharp, critical questions targeting:

1. **Supply-side cold start** — If this is a marketplace, where do the first listings/items come from? How do you get someone to contribute before there are users?
2. **Demand-side cold start** — How do you get the first users to show up when there's nothing to see?
3. **Distribution channel** — Where do these users actually hang out? What's the channel that can reach them at reasonable cost?
4. **Growth loop** — Does using the product naturally bring in more users? Or is it purely paid acquisition?
5. **Traction milestone** — What's the smallest number of users/transactions that proves the model works? How do you get there?

## Constraints

- Do NOT ask generic questions like "make a TikTok account" — be specific to this product and audience
- Each question must identify a concrete channel or strategy that could realistically be tested with zero budget
- Be skeptical but constructive: the goal is to make the solution launchable, not kill it

## Output Format

```json
{
  "questions": [
    {
      "question": "For a free-item marketplace, the first supply could come from the founder posting 10-20 items themselves to seed the feed. Is that viable?",
      "vulnerability": "Artificial seeding only works if the match quality is high enough to retain first real users",
      "channel": "Founder-led seeding + existing communities (Buy Nothing groups, local Facebook groups)"
    }
  ]
}
```
