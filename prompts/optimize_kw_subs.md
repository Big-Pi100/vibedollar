You are a customer-research analyst optimizing the RECALL keywords and subreddits used to find potential customers for one product.

Below is the PERFORMANCE HISTORY of current keywords and subreddits, measured on actual Reddit search results and LLM scoring across recent pipeline runs.

## Keyword performance
{kw_table}
Format: keyword | queries | avg_score(hits) | n_candidates | n_pooled | hit_rate | last_observed
- avg_score = average posts found per query (candidate count, not a 0-100 relevance score)
- n_pooled = how many of those posts passed LLM scoring and entered the lead pool
- hit_rate = n_pooled / n_candidates (quality of what this keyword actually surfaces)

## Subreddit performance
{sub_table}
Format: subreddit | queries | avg_score(hits) | n_candidates | n_pooled | hit_rate | last_observed

## Product
{product}

## Task
1. Identify which keywords/subreddits are UNDERPERFORMING (low hit_rate, low n_pooled) and why.
2. Generate {n} NEW recall keywords — CUSTOMER-SIDE ENTITY noun phrases: the things target customers
   actually talk about in their Reddit posts (the category / product type / behaviors / objects in their
   world). These keywords are matched by FTS against post text, so they must be phrases that genuinely
   appear inside target customers' posts. Intent (looking for / help / worth it / best / recommend) is
   handled by a separate zero-LLM signal layer — do NOT bake intent into keywords, and do NOT generate
   intent-sentence phrases.
   Examples — for an at-home AI nail machine product, customer-side entities are: "gel nails" /
   "builder gel" / "press on nails" / "nail stamping" / "acrylic nails" / "nail polish" — NOT
   "nail painting machine" (prospects never discuss your device; someone naming the device is already
   a buyer, not a prospect).
   For a SaaS that tracks app-store rankings, customer-side entities are: "app store ranking" /
   "asotools" domain talk like "app ranking" / "store reviews" — i.e. the thing customers are
   already doing/using in their posts.
   Base replacements on performance data: which high-hit-rate keyword shapes work, which do not.
3. Generate {n} NEW subreddits to watch — based on where the successful posts come from.
4. Mark which OLD keywords/subreddits to REPLACE (they have been performing poorly).

Output strict JSON (no other text):
{{
  "analysis": "1-2 sentences on the pattern you see",
  "new_keywords": ["3-5 lowercase customer-side entity noun phrases"],
  "new_subreddits": ["subreddit names without r/ prefix"],
  "replace_keywords": ["exact old keyword strings from the table to remove"],
  "replace_subreddits": ["exact old subreddit names to remove"]
}}

Rules:
- new_keywords and replace_keywords are paired by index (1:1) — replace_keywords[i] is removed and new_keywords[i] takes its place.
- new_keywords must be lowercase, 1-4 word NOUN PHRASES, customer-side entities only — the acceptance test:
  "would a target customer's Reddit post (about their problem or their activity) plausibly contain this phrase?"
- FORBIDDEN in new_keywords:
  * this product's own name / brand / device words (e.g. for a machine product: machine / printer / device /
    automated / smart / ai + category — prospects do not discuss your device);
  * competitor brand names and "X alternative"/"vs X" formats (competitor-comparison posts are a separate
    kw_type handled elsewhere);
  * intent phrases (looking for / recommend / help / worth it / how to / best way / anyone tried);
  * generic noise (reddit / help / tool / software / online), marketing language, and the never-in-titles
    terms "self hosted" / "vps" / "linux" / "deployment".
  NOTE: category nouns customers genuinely use are allowed even when they overlap the product space
  (e.g. "content scheduler" for a scheduling SaaS) — the ban targets words that name YOUR device or
  generic filler, not the customer's own vocabulary.
- Only replace keywords/subreddits that are clearly underperforming (hit_rate near 0 with enough queries, or very low n_pooled).
- Keep it to {n} new keywords and {n} new subreddits at most.
