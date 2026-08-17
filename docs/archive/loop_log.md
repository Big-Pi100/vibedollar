# Loop Log
post: Guy disciplines annoying guests

## Step 1: Root Cause (WHY_QUESTION)

### system prompt
# Root Cause Analysis — Generate Need Clue Card

You are a need-discovery analyst. Analyze a user's complaint post and output a structured **need clue card**.

## Your Task

Generate 3-4 root cause hypotheses from **different angles**, select the best one, then extract structured fields for the downstream pipeline.

## Framework

**Don't just analyze from one angle.** The same problem can have multiple root causes:

```
roommate throws party without permission |
  ├─ Legal/institutional → lease law doesn't protect tenants → ❌ correct but not actionable
  ├─ Social/psychological → roommate lacks empathy, assumes "party is fun for everyone" → ✅ actionable
  ├─ Economic/power → house is in roommate's name, user has no say → ⚠️ may be correct but not actionable
  └─ Communication/skill → user doesn't know how to set boundaries → ✅ actionable
```

## Selection Criteria

Choose one hypothesis as the final root cause:
1. **Evident** — can find clues in the post or verify via search
2. **Actionable** — a solution can be designed around this root cause
3. **Not "correct but useless"** — e.g. "the law is broken" is correct but you can't change the law

## Output Fields

| Field | Meaning | Example |
|:-----|:--------|:--------|
| `need` | What does the user really want? (not surface complaint) | "to have undisturbed personal space at home" |
| `constraint` | What makes the user unable to solve this? | "roommate lacks boundary awareness and empathy, imposes social plans without consent" |
| `persona` | Who else has this same constraint? (searchable) | "people living with roommates who can't/won't set boundaries directly" |
| `angle` | Which angle the root cause belongs to | "Social/psychological" |

## Output Format

```json
{
  "hypotheses": [
    {"angle": "Legal/institutional", "root_cause": "...", "actionable": false, "evident": true, "search_keywords": ["tenant legal rights party", "lease guest policy"]},
    {"angle": "Social/psychological", "root_cause": "...", "actionable": true, "evident": true, "search_keywords": ["roommate boundary awareness", "roommate empathy"]}
  ],
  "selected": "Social/psychological",
  "need": "to have undisturbed personal space at home",
  "constraint": "roommate lacks boundary awareness and empathy, imposes social plans without consent",
  "persona": "people living with roommates who can't/won't set boundaries directly",
  "search_keywords": ["roommate boundary awareness", "roommate empathy", "shared living space conflict"]
}
```

### user input
(1531 chars)
level: 1
task: analyze this post from multiple angles and find the root cause

post:
标题: Guy disciplines annoying guests
热度: 2279 | 评论数: 8
正文: Type: HOSTED_VIDEO Domain: v.redd.it Credits: First We Feast on X https://x.com/firstwefeast/status/1174144207096864773

全部评论区 (8 条):
- [u/Jimmy_Squarefoot] This guy is ready for the party to be over.
- [u/notatechnicianyo] He probably only invited three people too. This was evidently NOT his plan for the night, and he's at his breaking point. The countdown to "EVERYBODY OUT!" Has already started.
- [u/blinkbunny182] you can hear him at the end say "i'm already regretting this/im going to regret this"
- [u/Jimmy_Squarefoot] I've been him before, or had a room mate (in a house i owned) who has a party with no previous discussion with me.
- [u/notatechnicianyo] From what I read that's actually what happened here. His roommate just sucks
- [u/[deleted] ] I didn't even see his roommate in the video ....
- [u/[deleted] ] You're assuming a lot
- [u/notatechnicianyo] Actually I was completely wrong. I did a bit of digging, and apparently he invited 0 people and just has a jackass roommate.

### WHY_QUESTION output
```json
{
  "hypotheses": [
    {
      "angle": "Social/psychological",
      "root_cause": "Roommate lacks empathy and boundary awareness, unilaterally decides to host a party without consulting the user, assuming it's fine or that the user will enjoy it too.",
      "actionable": true,
      "evident": true,
      "search_keywords": ["roommate throws party without asking", "roommate boundary violation", "roommate empathy lack"]
    },
    {
      "angle": "Communication/skill",
      "root_cause": "User does not have a clear, pre-agreed rule or mechanism with roommate about hosting guests/parties, leading to unilateral decisions and conflict.",
      "actionable": true,
      "evident": false,
      "search_keywords": ["roommate party agreement", "shared living guest rules", "how to set boundaries with roommate"]
    },
    {
      "angle": "Economic/power",
      "root_cause": "Roommate may be the leaseholder or owner, giving them a sense of entitlement to use the shared space as they wish without considering the user's preferences.",
      "actionable": false,
      "evident": true,
      "search_keywords": ["roommate leaseholder party", "roommate power imbalance", "shared house party authority"]
    },
    {
      "angle": "Legal/institutional",
      "root_cause": "Lease or housing policy does not explicitly require roommate consent for hosting parties or guests, making it difficult to enforce boundaries.",
      "actionable": false,
      "evident": false,
      "search_keywords": ["tenant party consent law", "lease guest policy roommate", "noise complaint party tenant"]
    }
  ],
  "selected": "Social/psychological",
  "need": "to have control over when and whether social gatherings happen in their shared living space",
  "constraint": "roommate unilaterally decides to host a party without any prior discussion or consent, ignoring the user's need for quiet and personal space",
  "persona": "people living with roommates who unilaterally host parties without consent and lack basic consideration for shared living boundaries",
  "search_keywords": ["roommate throws party without asking", "roommate party conflict advice", "shared living boundary violation"]
}
```

## Step 2: Search results per hypothesis

### [Communication/skill] query: how to set boundaries with roommate roommate party conflict resolution assertive communication roommate
hits: 3

## Search Results (6 results, 1540ms)

### 1. How to set boundaries with roommate
- **URL**: https://www.reddit.com/r/socialskills/comments/sy8w49/how_to_set_boundaries_with_roommate/
- I actually have roommate that pretty cool, maybe too cool; in the sense that he seems to be cool with everything and I have to be the one that sets rules. Its been two months and I want to set boundaries like having notice before having people over. 

### 2. (update) My (30f) roommate (24f) is walking all over ...
- **URL**: https://www.reddit.com/r/relationship_advice/comments/1bxhpmg/update_my_30f_roommate_24f_is_walking_all_over/
- Please help me learn how to be assertive and set boundaries with my roommate.

### 3. AITAH for being upset that my wife called the cops on ...
- **URL**: https://www.reddit.com/r/AITAH/comments/1ka3s50/aitah_for_being_upset_that_my_wife_called_the/
- This rule seems to be a huge cause of tension between my wife and I because she says I am being controlling.

### 4. Struggling to stay firm on my boundaries with my roommate
- **URL**: https://www.reddit.com/r/badroommates/comments/1aj4lf5/struggling_to_stay_firm_on_my_boundaries_with_my/
- Over the last two years I've had three roommates that I've had issues with because I don't enforce my boundaries when they cross them.

### 5. I (23F) don't know how to talk about boundaries with my...
- **URL**: https://www.reddit.com/r/badroommates/comments/vxhzeb/i_23f_dont_know_how_to_talk_about_boundaries_with/
- I've been having trouble getting the courage to talk to my roommate 24F about things that bother me. Anyone have any advice?

### 6. Just had a conversation about boundaries with my roommate
- **URL**: https://www.reddit.com/r/badroommates/comments/191sj34/just_had_a_conversation_about_boundaries_with_my/
- Update: everything turned out great. They were very receptive and we're both on the same page now.
