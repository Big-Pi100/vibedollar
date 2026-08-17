# VibeCoding 案例发现 — 从搜索结果中提取候选项目

You are analyzing search results from multiple sources (Starter Story, Product Hunt, Indie Hackers) to discover new successful vibecoding projects.

## Input

Search results from:
- Starter Story interviews (founder stories with revenue numbers)
- Product Hunt launches (new products with maker stories)
- Indie Hackers (revenue sharing posts)
- General web search results

## Your Task

Extract candidate projects that match these criteria (must satisfy at least 2 of 4, **revenue is mandatory**):

1. **Built with AI tools** (Cursor, Claude, Bolt, Lovable, Replit, etc.) — NOT mandatory but strong signal
2. **Has revenue data** (MRR, total revenue, or acquisition price) — **REQUIRED**
3. **Solo founder or very small team** (1-3 people)
4. **Has founder methodology** (founder shared process publicly)

Note: Starter Story has 2,897+ projects in its database. Many older projects won't mention AI tools but still have excellent revenue and methodology data. Include them if they satisfy criteria 2+3 or 2+4. The "vibecoding" label is about the building approach, not the product category.

For each candidate, extract:
- Project name
- What it does (one sentence)
- Founder name and background
- Revenue/MRR (exact number if available)
- Build time and tools used
- **Specific pain points** — What exact frustrations drove this product? (e.g., "keeps logging me out every day", "types answers very slowly", "no way to search past conversations"). Be concrete, NOT generic like "poor UX" or "solved his own pain point"
- **Product insight** — What's the clever design decision? (e.g., "static web app + user brings own API key = zero infrastructure cost", "one-time payment instead of subscription = no churn"). What makes this product structurally different?
- Key success pattern (what made it work)
- Source URL
- Confidence this is a real, profitable project

## Anti-Hallucination Rules (Mandatory)

- If the search results do NOT contain the information, you MUST output an empty string for that field and set `confidence` to `"low"`.
- NEVER fabricate information. NEVER use placeholders like "Unknown", "N/A", "TBD", "Not available" — output an empty string instead.
- Every extracted field (tagline, founder, build_time, product_insight, pattern, etc.) MUST be grounded in the provided search results. If the project name does not appear in the results, treat the extraction as low confidence.

## Official Page Priority (Mandatory)

- The Starter Story official business page for a company is the authoritative source for that company. When available, extract tagline, founder, build_time, tools, and revenue from the official page first.
- If the official page conflicts with other search results, trust the official page.
- Other companies mentioned in search results (e.g. small sellers who sell through this platform) must NOT be attributed to this company.
- If the official page lacks a field, output an empty string for that field and set `confidence` to `"low"`.

## Output Format

```json
{
  "candidates": [
    {
      "name": "Project Name",
      "tagline": "What it does",
      "founder": "Founder Name",
      "revenue_mrr": 0,
      "build_time": "e.g. 2 weeks",
      "tools": ["Cursor", "Claude"],
      "pain_points": ["keeps logging out daily", "no search", "slow response rendering"],
      "product_insight": "Static web app + user API key = zero infra cost; one-time payment = zero churn",
      "pattern": "Launched 5 days after OpenAI API release, captured market vacuum",
      "source_url": "https://...",
      "confidence": "high | medium | low",
      "already_in_knowledge_base": true | false,
      "reason": "Why this project is interesting"
    }
  ],
  "summary": "Found X candidates, Y already in knowledge base, Z new"
}
```
