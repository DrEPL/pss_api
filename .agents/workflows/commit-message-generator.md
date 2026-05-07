---
description: Smart Commit Generator
---

Analyze ALL staged changes deeply.

Generate a commit message using:

type(scope): concise summary

Then add:
- what changed
- detailed bullet points
- breaking changes
- migrations
- impacted modules
- WHY the change was made
- security implications

Rules:
- Never generate generic messages
- Mention architectural changes
- Mention security implications
- Mention API changes
- Mention database changes
- Use Conventional Commits
- Be explicit and technical

Example:

feat(auth): implement refresh token rotation

- add rotating refresh token strategy
- invalidate reused refresh tokens
- add Redis token blacklist
- update JWT middleware validation
- improve session hijacking protection