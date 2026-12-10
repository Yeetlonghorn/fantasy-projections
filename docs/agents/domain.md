# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

This repo is **single-context**, and its glossary is **`GLOSSARY.md`**, not `CONTEXT.md`. Wherever a skill says `CONTEXT.md`, read and update `GLOSSARY.md`. Never create a `CONTEXT.md` or `CONTEXT-MAP.md`.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root.
- **`docs/adr/`**: read ADRs that touch the area you're about to work in. New ADRs take the next number.
- **`docs/backlog.md`** for what's built and next, and any plan it links (e.g. `docs/nba-plan.md`).

## File structure

```
/
├── GLOSSARY.md
├── docs/adr/
│   ├── 0001-odds-first-projections.md
│   └── ...
└── fp/
```

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, that's a signal: either you're inventing language the project doesn't use (reconsider) or there's a real gap (note it for `/domain-modeling`).

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-0005 (freeze at kickoff), but worth reopening because…_
