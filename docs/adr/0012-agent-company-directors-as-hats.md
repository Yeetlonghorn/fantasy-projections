# Directors are the CEO's hats; workers are subagents

**Superseded by ADR 0025** (agent company dropped, 2026-12-20).

Subagents start with no memory and pay tokens to catch up, so a live director layer would roughly double cost on small tasks. The CEO plays every director in the main conversation; only workers (Sonnet build, Haiku QA) run as subagents, and an Opus Quant subagent is started only for big model decisions where an independent view pays. Memory that must outlive a session lives in repo files (team files, ADRs, backlog). Budget is a set of rules the CEO enforces, not an agent.
