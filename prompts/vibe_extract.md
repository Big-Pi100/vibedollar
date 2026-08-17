# VibeCoding 产品特征提取

Analyze the following product description and extract structured features.

## Output JSON

```json
{
  "product_name": "Product name or best guess",
  "tagline": "One sentence what it does",
  "category": "tool | marketplace | saas | utility | content | game | other",
  "platform": "web | ios | android | chrome_extension | cross | other",
  "target_user": "Who is the core user? One sentence",
  "core_problem": "What specific problem does it solve? One sentence",
  "need_why": "What is the underlying human need (WHY)? Not the feature, the desire beneath it",
  "is_marketplace": true/false,
  "has_both_sides": "If marketplace, describe supply and demand sides",
  "monetization_hint": "How could this make money? subscription | one-time | free | ads | affiliate | other",
  "key_differentiator": "What makes this stand out from alternatives?"
}
```
