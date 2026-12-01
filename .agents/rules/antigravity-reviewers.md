# Antigravity / Gemini Runtime Rules

This repository supports both **Codex** (`.codex/`) and **Antigravity / Gemini**
sessions using the same shared rules in [AGENTS.md](../../AGENTS.md) and
repository skills in [`.agents/skills/`](../skills/).

## Coexistence with Codex

- Keep `.codex/config.toml`, `.codex/agents/*.toml`, and
  `.ci/reviewer-evidence/REVIEWER_MATRIX.md` intact so Codex sessions and
  `scripts/reviewer_contracts.py` remain green.
- Treat `.agents/skills/` as the single source of truth for workflow and
  reviewer instructions. Do not duplicate specialty review checklists into
  Gemini-only files.
- Follow `AGENTS.md`'s model precedence rule: in Antigravity/Gemini sessions,
  use the active session's selected Gemini model for lead work, and route
  reviewer subagents to cheaper/lighter Gemini tiers (`flash` by default,
  `flash_lite` for trivial docs/link checks, escalating to `pro` or `inherit`
  only for high-risk L0/L1 `security`, `architecture`, or complex multi-owner
  reviews, unless the user requests otherwise). Do not attempt to invoke
  Codex-only model identifiers (`gpt-6-astra`, `gpt-5.6-sol`) from Antigravity.

## Internal Engineering Reviewers in Antigravity

- Whenever `AGENTS.md`, `task-chunk-loop`, or
  `.ci/reviewer-evidence/REVIEWER_MATRIX.md` requires internal reviewer tracks
  for a change, read and follow
  [`.agents/skills/antigravity-reviewer-dispatch/SKILL.md`](../skills/antigravity-reviewer-dispatch/SKILL.md).
- Select reviewers strictly by what the change actually touches (typically 1–3
  tracks from `.ci/reviewer-evidence/REVIEWER_MATRIX.md`); never run all 9
  tracks by default. Combine closely related tracks into one bounded reviewer
  assignment when proportionate, reporting each track separately.
- Give each reviewer subagent only the frozen clean target (base/head), current
  change record, owned impact cone, bounded prior finding IDs, and shared check
  evidence—not the full conversation history.
- Keep reviewer runs strictly non-mutating: reviewers must never edit files,
  post GitHub comments, resolve threads, or spawn nested agents.
- Wait for all active reviewer subagents to finish, address or disposition every
  valid finding, and confirm no subagent sessions remain open before reporting
  completion.
- Never copy private session receipts into Git; summarize reviewer freshness,
  verdicts, proof strength, custody, and discriminating probes in the PR trust
  bundle per `pr-trust-bundle`.
