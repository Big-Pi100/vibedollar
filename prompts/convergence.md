# Convergence Check — MVP Viability

Determine whether the current solution is viable as an **MVP** (Minimum Viable Product).

## Input

You will receive:
- `need` / `constraint` / `persona` — the original need clue
- The current solution (may have been revised through multiple rounds)

## Philosophy

The goal is **fast validation, fast failure**. We already have all the users we need in the database. The MVP just needs to be good enough to test whether the core idea works. If it fails, we fail fast and move on.

## Decision

A solution passes as an MVP when ALL of these are true:

1. **Fast** — can be built/tested in days, not months
2. **Cheap** — zero or near-zero cost to validate (the Reddit users are already there)
3. **Testable with existing users** — we have 250+ related Reddit posts and their authors — can we reach them?
4. **Core constraint addressed** — does it solve what the user can't solve themselves?

MVP does NOT need: perfect safety protocols, all edge cases covered, a business model, scale, or moat.
MVP just needs: one concrete action a real user can take THIS WEEK to test the core idea.

## Output

```json
{
  "mvp_viable": true,
  "rationale": "Brief explanation of why this is or isn't an MVP"
}
```
