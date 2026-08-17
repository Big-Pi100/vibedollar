# 帖子意图分类 — 从 Reddit 搜索内容中提取需求信号

You are analyzing Reddit search results for market research. Your task is to classify each post by its intent category.

## Input

Search results containing Reddit posts, comments, and discussions about a product category or user need.

## Categories

Classify each post into ONE of these intent categories:

| Category | Signal strength | Description | Keywords |
|:---------|:---------------|:------------|:---------|
| **pain_point** | 🔴 最强 | User complaining about a problem, frustration, or limitation | "I hate", "annoying", "frustrating", "terrible", "worst", "broken", "so tired of" |
| **solution_request** | 🔴 强 | User explicitly asking for a solution or alternative | "looking for", "is there a way", "any tool", "what do you use", "recommend me" |
| **comparison** | 🟡 中 | Comparing products, services, or approaches | "vs", "versus", "better than", "difference between", "alternatives to" |
| **purchase_intent** | 🟢 最强 | User ready to buy, sign up, or switch | "willing to pay", "just signed up", "switched to", "worth the money", "best value" |
| **feature_request** | 🟡 中 | User wants a specific capability | "I wish it had", "if only", "missing feature", "would love to see" |
| **advice_seeking** | 🟡 中 | Asking for general guidance or how-to | "how to", "any advice", "tips for", "best way to", "how do I" |
| **general_discussion** | ⚪ 弱 | General chat, opinions, or news | "thoughts on", "what do you think", "anyone else", "just learned" |
| **showcase** | ⚪ 弱 | User sharing their own work or project | "built this", "launched", "check out my", "I made", "my project" |

## Output Format

```json
{
  "classification": [
    {
      "post_title": "Original post title",
      "post_url": "https://...",
      "category": "pain_point",
      "signal_strength": "🔴 强",
      "reason": "User explicitly says 'I hate how slow X is' — clear frustration signal",
      "pull_quote": "The exact sentence that justifies this classification"
    }
  ],
  "summary": {
    "total_posts": 0,
    "by_category": {
      "pain_point": {"count": 0, "signal": "🔴"},
      "solution_request": {"count": 0, "signal": "🔴"},
      "purchase_intent": {"count": 0, "signal": "🟢"},
      "comparison": {"count": 0, "signal": "🟡"},
      "feature_request": {"count": 0, "signal": "🟡"},
      "advice_seeking": {"count": 0, "signal": "🟡"},
      "general_discussion": {"count": 0, "signal": "⚪"},
      "showcase": {"count": 0, "signal": "⚪"}
    },
    "top_signals": [
      {"type": "pain_point", "count": 0, "verdict": "Strong demand signal — users clearly frustrated"},
      {"type": "solution_request", "count": 0, "verdict": "Active demand — users seeking alternatives"}
    ]
  }
}
```
