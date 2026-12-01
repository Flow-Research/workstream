---
name: antigravity-reviewer-dispatch
description: Dispatch Workstream's canonical internal engineering reviewers in Antigravity/Gemini sessions using subagents or workflows while preserving Codex compatibility and the shared reviewer evidence protocol.
---

# Antigravity Reviewer Dispatch

Use this skill in Antigravity/Gemini sessions whenever `AGENTS.md`,
`task-chunk-loop`, or `.ci/reviewer-evidence/REVIEWER_MATRIX.md` calls for
internal engineering reviewer tracks.

This skill is the Antigravity runtime counterpart to `.codex/agents/*.toml`.
It reuses the exact same canonical reviewer IDs, shared evidence protocol, and
specialty skills without modifying `.codex/`.

## Canonical Reviewer Map

`.ci/reviewer-evidence/REVIEWER_MATRIX.md` is the single canonical registry.
Use only its canonical IDs and matching specialty skills:

| Canonical ID | Specialty skill |
|---|---|
| `architecture` | `.agents/skills/architecture-review/SKILL.md` |
| `ci_integrity` | `.agents/skills/ci-integrity-review/SKILL.md` |
| `documentation` | `.agents/skills/docs-review/SKILL.md` |
| `product_ops` | `.agents/skills/product-ops-review/SKILL.md` |
| `qa` | `.agents/skills/qa-review/SKILL.md` |
| `reuse_dedup` | `.agents/skills/reuse-dedup-review/SKILL.md` |
| `security` | `.agents/skills/security-review/SKILL.md` |
| `senior_engineering` | `.agents/skills/senior-engineer-review/SKILL.md` |
| `test_delta` | `.agents/skills/test-delta-review/SKILL.md` |

Select **only** the tracks actually touched by the change's impact cone
(typically 1–3 tracks; never run all 9 by default):

| What the change touches | Select track(s) | Default reviewer model tier |
|---|---|---|
| Docs, `README`, `AGENTS.md`, process/guides | `documentation` | `flash_lite` (editorial/links) or `flash` |
| Behavior, API contracts, edge cases, tests | `qa`, `test_delta` | `flash` |
| CI workflows, scripts, gates, test runners | `ci_integrity` | `flash` (`pro` for privileged/gate changes) |
| Product lifecycle, review/revision, awards, ops | `product_ops` | `flash` |
| Shared helpers, abstractions, multi-owner cleanup | `reuse_dedup`, `senior_engineering` | `flash` |
| Auth, permissions, tenant isolation, payments, untrusted input | `security` | `flash` (L2) or `pro`/`inherit` (L0/L1) |
| Public ports, schemas, migrations, module boundaries, ADRs | `architecture` | `flash` (L2) or `pro`/`inherit` (L0/L1) |

One bounded assignment may cover closely related tracks (e.g., `qa` +
`test_delta`, or `documentation` + `ci_integrity` on small process PRs) as long
as it explicitly applies each named skill and reports each track's findings
separately without inventing a second independent review.

## Lead Preparation (Before Fanout)

1. Run shared deterministic checks and tests once and capture their results.
2. Freeze a clean candidate commit (or isolated clean worktree if unrelated local
   changes must be preserved).
3. Run `python3 scripts/review_target.py` for the intended base and head to
   verify cleanliness before fanout.
4. Prepare a bounded handoff packet per reviewer containing only:
   - repository path and pinned base/head refs
   - current Commitrail change record path
   - owned impact cone (changed files + relevant unchanged owners/specs)
   - bounded prior finding IDs to replay (if any)
   - shared command/test evidence summary
   Do not forward the entire parent conversation transcript.

## Subagent Dispatch Mechanics

### 1-2 Reviewer Tracks (`define_subagent` + `invoke_subagent`)

Define a specialty reviewer type (once per conversation) and invoke it in
parallel for the selected tracks:

- **Model (cost-aware tiering):** use cheaper/lighter Gemini tiers for
  reviewers instead of burning the lead's heavy model on every review:
  - Default to `Model: "flash"` for standard reviewer tracks.
  - Use `Model: "flash_lite"` for lightweight editorial/link `documentation`
    or narrow sanity checks.
  - Escalate to `Model: "pro"` (or `"inherit"`) only for high-risk L0/L1
    `security`, `architecture`, or complex multi-owner reviews.
  - Always honor an explicit user model override if provided.
- **Tool boundary:**
  - For documentation or pure static-inspection tracks that do not need shell
    execution, use `EnableWriteTools: false`, `EnableSubagentTools: false`,
    `EnableMCPTools: false` (or the built-in read-only `research` subagent) and
    supply the lead's start/end `python3 scripts/review_target.py` snapshot.
  - For tracks that must execute `python3 scripts/review_target.py` or run a
    discriminating test/falsification probe directly, enable command execution
    with `EnableWriteTools: true`, `EnableSubagentTools: false`,
    `EnableMCPTools: false`, keep the explicit no-edit prohibition in the
    system prompt, and verify `git status --porcelain` remains clean after the
    reviewer completes.
- **Canonical reviewer system prompt** (mirrors `.codex/agents/*-reviewer.toml`):

```text
You are a read-only <role> reviewer. Read and follow
.agents/skills/reviewer-evidence-protocol/SKILL.md, then
.agents/skills/<skill-name>/SKILL.md.
The shared protocol owns target, evidence, freshness, and verdict mechanics;
the specialty skill owns the review questions. Review only the assigned impact
cone and relevant unchanged owners. Do not edit files, write GitHub comments,
resolve threads, or spawn additional agents. Return findings to the lead.
```

### 3+ Reviewer Tracks (`run_workflow`)

When fanning out across three or more independent reviewer tracks, use
Antigravity's built-in `run-workflow` skill (when available in the runtime) to
run a parallel workflow (`parallel(...)`) where each branch invokes one reviewer
specialty with its bounded handoff packet, then collects all receipts before
batching repairs.

## Collection, Replay, and Closure

1. Wait for all dispatched reviewer subagents to finish before modifying the
   candidate target. Do not mutate files underneath running reviewers.
2. Batch valid repairs for Critical/High findings and resolve or explicitly
   disposition all other valid findings.
3. After freezing a new candidate SHA, replay only the affected tracks
   (including formerly passing tracks whose evidence was invalidated), supplying
   the delta and prior finding IDs. Never relabel an old verdict with a new SHA.
4. Confirm all reviewer subagents have finished (or close any lingering
   subagent sessions via `manage_subagents`) before reporting completion.
5. Summarize each required reviewer's exact head, verdict, proof boundary,
   proof strength, execution custody, discriminating probe, and uncertainty in
   the PR trust bundle without copying private session receipts into Git.
