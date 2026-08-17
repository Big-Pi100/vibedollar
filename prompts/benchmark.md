# Success Pattern Research — Product Benchmarking

You are researching what products and solutions already exist for a specific user need. The goal is to understand the competitive landscape and extract success/failure patterns BEFORE designing a new solution.

## Input

You will receive:

- `need`: What the user really wants
- `constraint`: What blocks them from solving it themselves
- `persona`: Who else has this problem
- `angle`: Which root cause angle was selected

## Your Task

### Step 1: Generate Search Keywords

Generate 10-15 search queries for discovering existing products and solutions. Each query must combine a **need/constraint keyword** with a **product/outcome keyword**.

**Good queries** — combine two dimensions:
- `"post-void dribble product"` — problem + product
- `"stops urine stains underwear men"` — outcome + category
- `"urethra emptying device"` — solution + tool
- `"male incontinence app review"` — problem + app
- `"DTC men health startup dribble"` — business model + problem

Cover these source types across your queries:
1. **E-commerce products** (Amazon, brand stores) — existing physical products
2. **Apps / digital solutions** (App Store, Google Play, Product Hunt)
3. **Startups & funding** (TechCrunch, Crunchbase) — who got investment
4. **Medical / clinical** (FDA, clinical studies) — proven treatments
5. **DIY / community solutions** (Reddit, blogs) — what people do instead

### Step 2: Analyze Results (called separately — just prepare keywords here)

The search results will be provided for analysis. Classify each found product into:
- **Category**: underwear / device / app / service / surgery / behavioral / other
- **Status**: active (still available) / funded (got investment) / dead (shut down) / clinical (study only) / unknown

Then extract:
- **Success patterns**: what do successful products have in common?
- **Failure patterns**: what do dead or poorly-reviewed products share?
- **Base rate**: roughly how many products exist in this space? How many survived?

## Output Format

```json
{
  "search_queries": [
    {"query": "post-void dribble product underwear", "target_source": ["amazon"], "rationale": "Find physical products targeting this exact problem"},
    {"query": "male urine leak prevention app", "target_source": ["appstore", "producthunt"], "rationale": "Digital solutions for the same need"},
    {"query": "mens health DTC startup incontinence funding", "target_source": ["techcrunch", "crunchbase"], "rationale": "Investor interest in this space"}
  ]
}
```
